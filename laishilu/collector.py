"""collector：前台窗口采集 + 空闲/锁屏/睡眠处理 + 后台游戏运行扫描。

会话状态机（每个 tick 一次）：
  paused  -> 不采集
  locked  -> 结束当前会话，不采集
  idle>=阈值 -> 结束当前会话，把空闲部分记入 idle_sec（不计活跃）；恢复输入后开新会话
  active  -> 同一 (pid, 进程名, 窗口标题, 应用名, 游戏名) 持续则延长；否则结束旧会话、开新会话
  睡眠/休眠（tick 间隔异常大）-> 上一段截到上次 tick 时刻，醒来后开新会话

落库时机：
  - 新会话立即 INSERT（切窗口后立刻能在库里看到）
  - 每 flush_interval_sec 秒 UPDATE 一次进行中的会话 / 游戏运行
  - 切换窗口、空闲、锁屏、暂停、退出时立即收尾
"""
from __future__ import annotations

import logging
import os
import threading

from . import __app_name__, win32
from .catalog import Resolved

log = logging.getLogger("laishilu.collector")


class RealBackend:
    """真实 Win32 后端；测试里可替换成 FakeBackend。"""

    def is_locked(self) -> bool:
        return win32.is_session_locked()

    def get_idle_seconds(self) -> float:
        return win32.get_idle_seconds()

    def get_foreground_info(self) -> win32.ForegroundInfo:
        return win32.get_foreground_info()

    def list_processes(self) -> list[tuple[int, str, str]]:
        return win32.list_processes()


class Collector:
    def __init__(self, config, clock, storage, catalog, backend=None):
        self.config = config
        self.clock = clock
        self.storage = storage
        self.catalog = catalog
        self.backend = backend or RealBackend()
        self.poll_interval = float(config.get("poll_interval_sec", 5))
        self.flush_interval = float(config.get("flush_interval_sec", 30))
        self.idle_threshold = float(config.get("idle_threshold_sec", 300))
        self.game_scan_enabled = bool(config.get("game_scan_enabled", True))
        self.game_scan_interval = float(config.get("game_scan_interval_sec", 10))
        self.max_title = int(config.get("max_window_title_len", 200))

        self._lock = threading.RLock()
        self.session: dict | None = None
        self.paused = False
        self.stopped = False
        self.game_runs: dict[int, dict] = {}      # pid -> 运行中的游戏
        self._idle = False
        self._locked = False
        self._last_tick: int | None = None
        self._active_prev: int | None = None
        self._fg_game_pid: int | None = None
        self._last_flush = 0
        self._last_game_scan = 0
        self._path_seen: dict[str, str] = {}   # 进程名 -> 已落库的 exe 路径（主界面取图标用）

    # ------------------------------------------------------------ 状态查询
    @property
    def is_idle(self) -> bool:
        return self._idle

    @property
    def is_locked(self) -> bool:
        return self._locked

    # ------------------------------------------------------------ 主循环 tick
    def tick(self, now: int | None = None) -> None:
        with self._lock:
            now = int(now if now is not None else self.clock.now())
            if self.stopped or self.paused:
                self._last_tick = now
                return
            prev = self._last_tick
            self._last_tick = now
            gap_limit = max(self.poll_interval * 3, 20)
            if prev is not None and (now - prev) > gap_limit:
                # 睡眠/休眠：上一段截到 prev，醒来重新开始
                self._close_session(prev)
                self._close_all_game_runs(prev)
                self._idle = False
                self._locked = False
                self._active_prev = None
                self._fg_game_pid = None
                prev = None

            try:
                locked = bool(self.backend.is_locked())
            except Exception:  # noqa: BLE001
                locked = False
            if locked:
                self._close_session(now)
                self._locked = True
                self._active_prev = None
                self._fg_game_pid = None
                self._scan_games_if_due(now)
                self._maybe_flush(now)
                return
            self._locked = False

            try:
                idle_age = float(self.backend.get_idle_seconds())
            except Exception:  # noqa: BLE001
                idle_age = 0.0
            if idle_age >= self.idle_threshold:
                if self.session is not None:
                    self._close_session(now, idle_age=idle_age)
                self._idle = True
                self._active_prev = None
                self._fg_game_pid = None
                self._scan_games_if_due(now)
                self._maybe_flush(now)
                return
            self._idle = False

            fg = self.backend.get_foreground_info()
            # 记住「进程名 -> exe 路径」，主界面排行榜用它在本地取软件图标（仅本地保存，不上传）
            if fg.process_name and fg.exe_path and self._path_seen.get(fg.process_name) != fg.exe_path:
                try:
                    self.storage.set_app_path(fg.process_name, fg.exe_path, now)
                    self._path_seen[fg.process_name] = fg.exe_path
                except Exception:  # noqa: BLE001
                    log.exception("record app path failed")
            if int(fg.pid or 0) == os.getpid():
                # 「来时路」自身：照常记录（供主界面左下角「来时路自身」时长），
                # 但用固定身份，所有统计 / 排行榜 / 最近记录 / 报告都通过 report.NOT_SELF_SQL 整体排除
                res = Resolved(app_name=__app_name__, category="other", track=True)
            else:
                res = self.catalog.resolve(fg.process_name, fg.exe_path, fg.window_title, fg.class_name, fg.pid)
            if not res.track:
                self._close_session(now)
                self._active_prev = None
                self._fg_game_pid = None
            else:
                title = (fg.window_title or "")[: self.max_title]
                # 会话身份不含窗口标题：同一进程同一应用内标题变化（视频进度、未读数等）只更新标题，不拆会话
                key = (int(fg.pid), fg.process_name, res.app_name, res.game_name or "")
                if self.session is not None and self.session["key"] == key:
                    if title != self.session.get("title"):
                        self.session["title"] = title
                        self.storage.update_event_title(self.session["id"], title)
                else:
                    self._close_session(now)
                    self._start_session(now, fg, title, res, key)

                if res.game_name:
                    pid_i = int(fg.pid)
                    run = self.game_runs.get(pid_i)
                    if run is None:
                        run = self._open_game_run(now, pid_i, fg.process_name, fg.exe_path,
                                                  res.game_name, res.platform or "")
                    # 只有上一次活跃 tick 的前台也是同一个游戏，才把这段间隔计入前台时长
                    if (self._fg_game_pid == pid_i and prev is not None and self._active_prev is not None
                            and (now - self._active_prev) <= gap_limit):
                        run["foreground_sec"] += max(0, now - self._active_prev)
                    self._fg_game_pid = pid_i
                else:
                    self._fg_game_pid = None
                self._active_prev = now

            self._scan_games_if_due(now)
            self._maybe_flush(now)

    # ------------------------------------------------------------ 会话
    def _start_session(self, now: int, fg, title: str, res, key: tuple) -> None:
        event_id = self.storage.create_event(
            app_name=res.app_name, process_name=fg.process_name, pid=int(fg.pid or 0),
            window_title=title, start_ts=now, category=res.category, game_name=res.game_name)
        self.session = {
            "id": event_id, "key": key, "start_ts": now, "title": title,
            "process_name": fg.process_name, "app_name": res.app_name,
            "category": res.category, "game_name": res.game_name,
        }

    def _close_session(self, now: int, idle_age: float = 0.0) -> None:
        s = self.session
        if s is None:
            return
        self.session = None
        start = int(s["start_ts"])
        end = max(start, int(now))
        span = end - start
        idle_part = 0
        if idle_age and idle_age > 0:
            idle_part = min(span, int(idle_age))
        duration = max(0, span - idle_part)
        self.storage.update_event(s["id"], end_ts=end, duration_sec=duration, idle_sec=idle_part)

    # ------------------------------------------------------------ 游戏运行
    def _open_game_run(self, now: int, pid: int, process_name: str, exe_path: str,
                       game_name: str, platform: str) -> dict:
        run_id = self.storage.create_game_run(
            process_name=process_name, pid=int(pid), game_name=game_name,
            platform=platform, exe_path=exe_path, start_ts=now)
        run = {
            "id": run_id, "process_name": process_name, "game_name": game_name,
            "platform": platform, "exe_path": exe_path, "start_ts": now, "foreground_sec": 0,
        }
        self.game_runs[int(pid)] = run
        return run

    def _close_game_run(self, pid: int, now: int) -> None:
        run = self.game_runs.pop(pid, None)
        if run is None:
            return
        start = int(run["start_ts"])
        end = max(start, int(now))
        self.storage.update_game_run(run["id"], end_ts=end, running_sec=end - start,
                                     foreground_sec=int(run["foreground_sec"]))

    def _close_all_game_runs(self, now: int) -> None:
        for pid in list(self.game_runs):
            self._close_game_run(pid, now)

    def _scan_games_if_due(self, now: int) -> None:
        if self.game_scan_enabled and (now - self._last_game_scan) >= self.game_scan_interval:
            self._scan_games(now)

    def _scan_games(self, now: int) -> None:
        self._last_game_scan = now
        try:
            procs = self.backend.list_processes()
        except Exception:  # noqa: BLE001
            return
        alive: dict[int, tuple[str, str, str, str]] = {}
        for pid, name, path in procs:
            pid_i = int(pid)
            g = self.catalog.resolve_game(name, path)
            if g:
                alive[pid_i] = (name, path, g[0], g[1] or "")
        for pid in list(self.game_runs):
            run = self.game_runs[pid]
            info = alive.get(pid)
            if info is None or info[0].lower() != run["process_name"].lower():
                self._close_game_run(pid, now)
        for pid, (name, path, game_name, platform) in alive.items():
            if pid not in self.game_runs:
                self._open_game_run(now, pid, name, path, game_name, platform)

    # ------------------------------------------------------------ flush / pause / stop
    def _maybe_flush(self, now: int) -> None:
        if (now - self._last_flush) >= self.flush_interval:
            self.flush(now)

    def flush(self, now: int | None = None) -> None:
        with self._lock:
            now = int(now if now is not None else self.clock.now())
            self._last_flush = now
            s = self.session
            if s is not None:
                start = int(s["start_ts"])
                end = max(start, now)
                self.storage.update_event(s["id"], end_ts=end, duration_sec=end - start, idle_sec=0)
            for pid, run in self.game_runs.items():
                start = int(run["start_ts"])
                end = max(start, now)
                self.storage.update_game_run(run["id"], end_ts=end, running_sec=end - start,
                                             foreground_sec=int(run["foreground_sec"]))

    def pause(self, now: int | None = None) -> None:
        with self._lock:
            if self.paused:
                return
            now = int(now if now is not None else self.clock.now())
            self._close_session(now)
            self._close_all_game_runs(now)
            self.paused = True
            self._active_prev = None
            self._fg_game_pid = None
            self._last_tick = now
            self.storage.set_meta("paused", "1")

    def resume(self, now: int | None = None) -> None:
        with self._lock:
            if not self.paused or self.stopped:
                return
            now = int(now if now is not None else self.clock.now())
            self.paused = False
            self._last_tick = now
            self._active_prev = None
            self._fg_game_pid = None
            self._last_flush = now
            self._last_game_scan = now
            self.storage.set_meta("paused", "0")

    def stop(self, now: int | None = None) -> None:
        with self._lock:
            self.stopped = True
            now = int(now if now is not None else self.clock.now())
            self._close_session(now)
            self._close_all_game_runs(now)
            self._active_prev = None
            self._fg_game_pid = None
