"""collector：前台窗口采集 + 空闲/锁屏/睡眠处理 + 后台进程扫描（游戏运行 + 软件开启标记）。

会话状态机（每个 tick 一次）：
  paused  -> 不采集
  locked  -> 结束当前会话，把前台软件记为「挂机」区间（软件仍开着）；不采集活跃
  idle>=阈值 -> 结束当前会话（活跃截到空闲开始时），把前台软件记为「挂机」区间；恢复输入后开新会话
  active  -> 同一 (pid, 进程名, 窗口标题, 应用名, 游戏名) 持续则延长；否则结束旧会话、开新会话
  睡眠/休眠（tick 间隔异常大）-> 上一段截到上次 tick 时刻，醒来后开新会话

「使用时长」只统计前台且未空闲的时间（usage_events）；「开启时长」= 使用时长 + 挂机区间 + 后台区间。
挂机 / 后台区间记在 usage_marks（kind: idle / background），只算开启，不算使用：
  - idle       : 前台软件因空闲或锁屏而没在用，但软件仍开着
  - background : 软件进程仍在运行，但当前不是前台在用的软件（每 10 秒扫描一次进程，包含常驻托盘软件）
                 同一软件的多个进程（如启动器的 HYP.exe / HYPHelper.exe）合并成一条区间，不会重复计时。
                 只给「用户认得」的软件记：曾经进过前台的软件（usage_events 里有记录），或当前有可见窗口的软件；
                 驱动服务 / 系统组件 / 后台辅助进程（如 storedesktopextension.exe、win32-x64.exe、crashpad_handler.exe）不记；
                 装在已知游戏安装目录里的组件（内嵌浏览器 / 反作弊 / 崩溃上报等，如星穹铁道的 ZFGameBrowser.exe）
                 算游戏的一部分，前台和后台都不单独记录。
  游戏的后台运行继续由 game_runs 记录（running_sec / foreground_sec），不再重复写标记。

落库时机：
  - 新会话 / 新标记区间立即 INSERT（切窗口后立刻能在库里看到）
  - 每 flush_interval_sec 秒 UPDATE 一次进行中的会话 / 标记区间 / 游戏运行
  - 切换窗口、空闲、锁屏、暂停、退出时立即收尾

时间基准（长稳关键）：
  - 所有「经过了多久」由 timesync/clock 的单调时钟（Windows 上 QPC，包含睡眠时间）计算；
    Windows 墙上时间（Unix 时间戳）只用于记录事件日期时间和报告分组。
  - 系统时间 / NTP offset 小幅变化直接跟随；大幅跳变（向前或向后）时保持所有进行中区间
    （会话 / 挂机 / 后台标记 / 游戏运行）已累计时长不变，只把它们的起止时间整体平移到新时间轴，
    不触发睡眠判定、不产生负时长或重叠区间。
  - 睡眠 / 休眠由单调时钟间隔 > gap_limit 判定，醒来后各区间截到上次 tick 并重新开始。
  - 游戏前台时长统一由「游戏前台会话的活跃时长」结算（会话关闭 / 空闲截断 / 锁屏 / 暂停 / 退出 /
    进程退出时结算最后一个时间片），usage_events 与 game_runs.foreground_sec 口径一致。
"""
from __future__ import annotations

import logging
import os
import threading
import time

from . import __app_name__, win32
from .catalog import Resolved, is_generic_process

log = logging.getLogger("laishilu.collector")

SELF_PROCESS_NAMES = ("来时路.exe", "laishilu.exe")
# 墙上时间与单调时钟推演值相差超过该阈值才视为系统时间 / 校时跳变（覆盖整数秒取整误差，1 秒回拨也会被识别）
CLOCK_JUMP_TOLERANCE_SEC = 0.75
API_FAILURES_PER_WARN = 12   # 连续失败时，每 12 次最多打一条 warning，避免刷日志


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

    def visible_window_pids(self) -> set[int]:
        return win32.visible_window_pids()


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
        self._last_tick_mono: float | None = None
        self._last_wall_f: float | None = None
        self._last_flush = 0
        self._last_game_scan = 0
        # 连续逻辑时钟（墙上时间 + 单调时钟推演），处理系统时间 / 校时跳变
        self._tb_ready = False
        self._tb_wall_f = 0.0
        self._tb_mono: float | None = None
        self._tb_now_f = 0.0
        self._api_fail: dict[str, int] = {}
        self._path_seen: dict[str, str] = {}   # 进程名 -> 已落库的 exe 路径（主界面取图标用）
        # 挂机 / 后台区间标记（只算开启时长，不算使用时长）
        self._idle_mark: dict | None = None
        self._bg_marks: dict[str, dict] = {}   # 应用名(小写) -> 后台标记区间（同一软件多个进程合并为一条）
        self._proc_resolve: dict[tuple[str, str], object | None] = {}  # (进程名, 路径) -> Resolved / None
        self._known_apps: set[str] | None = None   # 进过前台的软件名（懒加载；后台区间只给这些软件记）
        self._game_dirs: set[str] | None = None    # 已知游戏安装目录（小写、以 \ 结尾；目录内的组件不单独统计）

    # ------------------------------------------------------------ 状态查询
    @property
    def is_idle(self) -> bool:
        return self._idle

    @property
    def is_locked(self) -> bool:
        return self._locked

    def invalidate_caches(self, old_app_name: str | None = None, new_app_name: str | None = None) -> None:
        """识别名单被用户改名后调用：清掉进程解析缓存，并结束改名软件可能残留的旧后台区间。"""
        with self._lock:
            self._proc_resolve.clear()
            if self._known_apps is not None and new_app_name:
                self._known_apps.add(str(new_app_name))
            try:
                now = self._sync_clock(rebase=True)
            except Exception:  # noqa: BLE001
                now = int(time.time())
            if old_app_name:
                self._close_bg_mark(str(old_app_name), now)
            if new_app_name:
                self._close_bg_mark(str(new_app_name), now)

    # ------------------------------------------------------------ 时间基准
    def _clock_wall(self, explicit=None) -> float:
        if explicit is not None:
            return float(explicit)
        fn = getattr(self.clock, "now_float", None)
        if callable(fn):
            return float(fn())
        return float(self.clock.now())

    def _clock_mono(self) -> float | None:
        fn = getattr(self.clock, "monotonic", None)
        if callable(fn):
            try:
                return float(fn())
            except Exception:  # noqa: BLE001
                return None
        return None

    def _mono_for(self, wall_f: float, explicit) -> float | None:
        """取单调时钟；调用方显式传入 now（测试 / 工具）且与 clock 自身墙钟不一致时，按显式时间偏移。"""
        mono = self._clock_mono()
        if mono is not None and explicit is not None:
            try:
                clock_wall = float(self.clock.now())
            except Exception:  # noqa: BLE001
                clock_wall = None
            if clock_wall is not None and abs(wall_f - clock_wall) > 0.5:
                mono += (wall_f - clock_wall)
        return mono

    @staticmethod
    def _delta_int(dev: float) -> int:
        return int(round(dev))

    def _shift_bookkeeping(self, delta: int) -> None:
        """时间轴平移时同步平移内部计时用的墙上时间戳（单调时钟基准不动）。"""
        if not delta:
            return
        for attr in ("_last_tick", "_last_flush", "_last_game_scan"):
            v = getattr(self, attr, None)
            if v is not None:
                setattr(self, attr, int(v) + int(delta))

    def _rebase_open_intervals(self, delta: int, new_now: int) -> None:
        """系统时间 / 校时大幅跳变：把所有进行中的区间平移到新时间轴，保持已累计时长不变。"""
        if not delta:
            return
        new_now = int(new_now)

        def _shift_span(start_ts: int) -> tuple[int, int]:
            st = int(start_ts) + int(delta)
            end = max(st, new_now)
            return st, end

        s = self.session
        if s is not None:
            st, end = _shift_span(s["start_ts"])
            s["start_ts"] = st
            try:
                self.storage.rebase_event(s["id"], st, end, end - st)
            except Exception:  # noqa: BLE001
                log.exception("rebase active session failed")

        if self._idle_mark is not None:
            m = self._idle_mark
            st, end = _shift_span(m["start_ts"])
            m["start_ts"] = st
            try:
                self.storage.rebase_mark(m["id"], st, end)
            except Exception:  # noqa: BLE001
                log.exception("rebase idle mark failed")

        for m in self._bg_marks.values():
            st, end = _shift_span(m["start_ts"])
            m["start_ts"] = st
            try:
                self.storage.rebase_mark(m["id"], st, end)
            except Exception:  # noqa: BLE001
                log.exception("rebase background mark failed")

        for run in self.game_runs.values():
            st, end = _shift_span(run["start_ts"])
            run["start_ts"] = st
            op = run.get("fg_open_since")
            if op is not None:
                op = int(op) + int(delta)
                run["fg_open_since"] = op
            running = end - st
            fg = int(run.get("foreground_sec", 0))
            if op is not None:
                fg += max(0, new_now - op)
            fg = max(0, min(fg, running))
            try:
                self.storage.rebase_game_run(run["id"], st, end, running, fg)
            except Exception:  # noqa: BLE001
                log.exception("rebase game run failed")

    def _sync_clock(self, wall=None, mono=None, rebase: bool = True) -> int:
        """推进连续逻辑时钟并返回当前 Unix 时间戳（秒）。

        正常时跟随墙上时间（日期时间准确）；经过时长由单调时钟推演，墙上时间发生大幅跳变
        （系统改时间 / 校时 offset 变化）时，平移进行中的区间以保持时长，并让后续记录对齐新墙钟。
        """
        wall_f = self._clock_wall(wall)
        if mono is None:
            mono = self._mono_for(wall_f, wall)
        if not self._tb_ready:
            self._tb_ready = True
            self._tb_wall_f = wall_f
            self._tb_mono = mono
            self._tb_now_f = wall_f
            return int(wall_f)
        dm: float | None = None
        if mono is not None and self._tb_mono is not None:
            dm = max(0.0, float(mono) - float(self._tb_mono))
        if dm is None:
            # 没有单调时钟的极端兜底：沿用旧墙上时间差（无法感知系统时间跳变）
            expected = self._tb_now_f + (wall_f - self._tb_wall_f)
        else:
            expected = self._tb_now_f + dm
        dev = wall_f - expected
        delta = 0
        if abs(dev) > CLOCK_JUMP_TOLERANCE_SEC:
            delta = self._delta_int(dev)
            if delta and rebase:
                self._rebase_open_intervals(delta, int(wall_f))
            if delta:
                self._shift_bookkeeping(delta)
        self._tb_wall_f = wall_f
        self._tb_mono = mono
        self._tb_now_f = wall_f
        return int(wall_f)

    def _note_api_failure(self, key: str, exc: Exception) -> None:
        n = int(self._api_fail.get(key, 0)) + 1
        self._api_fail[key] = n
        if n == 1 or n % API_FAILURES_PER_WARN == 0:
            log.warning("%s failed (consecutive=%d), unknown state treated as not-active: %s: %s",
                        key, n, type(exc).__name__, exc)

    def _clear_api_failure(self, key: str) -> None:
        self._api_fail.pop(key, None)

    def _handle_unknown_active(self, now: int) -> None:
        """空闲 / 锁屏 API 不可用：状态未知时保守处理——结束当前活跃会话（不把未知时间算成使用），
        但继续进程扫描与落库，接口恢复后自动开始新会话。"""
        if self.session is not None:
            self._close_session_at(now)

    # ------------------------------------------------------------ 主循环 tick
    def tick(self, now: int | None = None) -> None:
        with self._lock:
            wall_f = self._clock_wall(now)
            mono = self._mono_for(wall_f, now)
            if self.stopped or self.paused:
                self._sync_clock(wall_f, mono, rebase=False)
                self._last_tick = int(wall_f)
                self._last_tick_mono = mono
                self._last_wall_f = wall_f
                return
            gap_limit = max(self.poll_interval * 3, 20)
            sleep_gap = False
            if self._last_tick is not None:
                if mono is not None and self._last_tick_mono is not None:
                    # Windows 上单调时钟（QPC）包含睡眠时间；睡眠/休眠回来间隔会远大于轮询周期
                    sleep_gap = (float(mono) - float(self._last_tick_mono)) > gap_limit
                elif self._last_wall_f is not None:
                    sleep_gap = (wall_f - float(self._last_wall_f)) > gap_limit
            if sleep_gap:
                # 睡眠/休眠：上一段截到上次 tick，醒来重新开始（睡眠期间不算开启）
                prev = int(self._last_tick)
                self._close_session(prev)
                self._close_idle_mark(prev)
                self._close_all_bg_marks(prev)
                self._close_all_game_runs(prev)
                self._idle = False
                self._locked = False
                self._last_tick = None
                self._sync_clock(wall_f, mono, rebase=False)
            else:
                # 正常推进；系统时间 / 校时大幅跳变时在这里平移进行中的区间（时长不变）
                self._sync_clock(wall_f, mono, rebase=True)

            now_i = int(wall_f)
            self._last_tick = now_i
            self._last_tick_mono = mono
            self._last_wall_f = wall_f

            try:
                locked = bool(self.backend.is_locked())
            except Exception as exc:  # noqa: BLE001
                self._note_api_failure("is_locked", exc)
                self._handle_unknown_active(now_i)
                self._scan_processes_if_due(now_i)
                self._maybe_flush(now_i)
                return
            self._clear_api_failure("is_locked")
            if locked:
                if not self._locked:
                    # 进入锁屏：前台软件仍在开着 → 记一段挂机区间（从此刻开始，直到解锁）
                    if self._idle_mark is None and self.session is not None:
                        self._begin_idle_mark(now_i, idle_age=None)
                    self._close_session(now_i)
                self._locked = True
                self._scan_processes_if_due(now_i)
                self._maybe_flush(now_i)
                return
            self._locked = False

            try:
                idle_age = max(0.0, float(self.backend.get_idle_seconds()))
            except Exception as exc:  # noqa: BLE001
                self._note_api_failure("get_idle_seconds", exc)
                self._handle_unknown_active(now_i)
                self._scan_processes_if_due(now_i)
                self._maybe_flush(now_i)
                return
            self._clear_api_failure("get_idle_seconds")
            if idle_age >= self.idle_threshold:
                if not self._idle:
                    if self.session is not None:
                        self._begin_idle_mark(now_i, idle_age=idle_age)
                    self._idle = True
                self._scan_processes_if_due(now_i)
                self._maybe_flush(now_i)
                return
            self._idle = False
            # 离开空闲 / 锁屏：挂机区间收尾（此刻恢复输入或解锁）
            self._close_idle_mark(now_i)

            fg = self.backend.get_foreground_info()
            pid_i = int(fg.pid or 0)
            previous = self.game_runs.get(pid_i)
            if previous and self._game_process_changed(previous, fg.process_name, fg.exe_path):
                # 前台轮询可能先于进程扫描发现 PID 被复用。先结算旧游戏，避免把
                # 新会话挂在旧运行记录上，又在下一次扫描时把新会话一起关闭。
                self._close_game_run(pid_i, now_i)
            if pid_i == os.getpid():
                # 「来时路」自身：照常记录（供主界面左下角「来时路自身」时长），
                # 但用固定身份，所有统计 / 排行榜 / 最近记录 / 报告都通过 report.NOT_SELF_SQL 整体排除
                res = Resolved(app_name=__app_name__, category="other", track=True)
            else:
                res = self.catalog.resolve(fg.process_name, fg.exe_path, fg.window_title, fg.class_name, fg.pid)
                if res.track and self._is_game_component(res, fg.process_name, fg.exe_path):
                    # 游戏安装目录里的辅助组件（如星穹铁道的 ZFGameBrowser.exe）算游戏的一部分，不算独立软件
                    res = Resolved(app_name=res.app_name, track=False)
            if res.track:
                # 记住「进程名 -> exe 路径」，主界面用它在本地取软件图标（仅本地保存，不上传）
                self._remember_path(fg.process_name, fg.exe_path, now_i)
            # 这个软件回到前台了：结束它的后台区间（按软件合并，多个进程共用一条）
            self._close_bg_mark(res.app_name, now_i)
            if not res.track:
                self._close_session(now_i)
            else:
                title = (fg.window_title or "")[: self.max_title]
                # 会话身份不含窗口标题：同一进程同一应用内标题变化（视频进度、未读数等）只更新标题，不拆会话
                key = (int(fg.pid), fg.process_name, fg.exe_path, res.app_name, res.game_name or "")
                new_session = False
                if self.session is not None and self.session["key"] == key:
                    if title != self.session.get("title"):
                        self.session["title"] = title
                        self.storage.update_event_title(self.session["id"], title)
                else:
                    self._close_session(now_i)
                    self._start_session(now_i, fg, title, res, key)
                    new_session = True

                if res.game_name:
                    run = self.game_runs.get(pid_i)
                    if run is None:
                        run = self._open_game_run(now_i, pid_i, fg.process_name, fg.exe_path,
                                                  res.game_name, res.platform or "")
                    if run.get("fg_open_since") is None:
                        # 前台会话开始时（或同会话中途重建运行记录时）挂上前台时间片，
                        # 之后统一由会话收尾 / flush 结算，保证与 usage_events 口径一致
                        s = self.session
                        if new_session and s is not None:
                            run["fg_open_since"] = int(s["start_ts"])
                        else:
                            run["fg_open_since"] = int(now_i)

            self._scan_processes_if_due(now_i)
            self._maybe_flush(now_i)

    # ------------------------------------------------------------ 会话
    def _start_session(self, now: int, fg, title: str, res, key: tuple) -> None:
        event_id = self.storage.create_event(
            app_name=res.app_name, process_name=fg.process_name, pid=int(fg.pid or 0),
            window_title=title, start_ts=now, category=res.category, game_name=res.game_name,
            exe_path=fg.exe_path)
        self.session = {
            "id": event_id, "key": key, "start_ts": now, "title": title,
            "pid": int(fg.pid or 0),
            "process_name": fg.process_name, "app_name": res.app_name, "exe_path": fg.exe_path,
            "category": res.category, "game_name": res.game_name,
        }
        if self._known_apps is not None:
            self._known_apps.add(res.app_name)

    def _settle_run_fg(self, run: dict, end: int) -> None:
        """把游戏运行记录上尚未结算的前台时间片截到 end（只结算一次）。"""
        op = run.get("fg_open_since")
        if op is None:
            return
        run["foreground_sec"] = int(run.get("foreground_sec", 0)) + max(0, int(end) - int(op))
        run["fg_open_since"] = None

    def _close_session_at(self, end: int) -> None:
        s = self.session
        if s is None:
            return
        self.session = None
        start = int(s["start_ts"])
        end = max(start, int(end))
        if s.get("game_name"):
            run = self.game_runs.get(int(s.get("pid", 0) or 0))
            if run is not None and run.get("fg_open_since") is not None:
                # 游戏前台时间与 usage_events 同一端点结算：会话结束/截断时同时截断前台时间片
                self._settle_run_fg(run, end)
        self.storage.update_event(s["id"], end_ts=end, duration_sec=end - start, idle_sec=0)

    def _close_session(self, now: int, idle_age: float = 0.0) -> None:
        self._close_session_at(now)

    # ------------------------------------------------------------ 挂机 / 后台区间标记
    @staticmethod
    def _can_mark(app_name: str, process_name: str, game_name) -> bool:
        """游戏走 game_runs（running_sec），「来时路」自身不参与统计，都不写 usage_marks。"""
        if game_name:
            return False
        p = str(process_name or "").lower()
        if p in SELF_PROCESS_NAMES or str(app_name or "").startswith("来时路"):
            return False
        return True

    def _open_mark(self, kind: str, now: int, app_name: str, process_name: str, pid: int,
                   category: str, start_ts: int | None = None, exe_path: str = "") -> dict:
        st = int(start_ts if start_ts is not None else now)
        st = min(st, int(now))
        mid = self.storage.create_mark(app_name, process_name, int(pid or 0), st, kind,
                                       category or "other", exe_path=exe_path)
        if st < int(now):
            self.storage.update_mark(mid, now)
        return {"id": mid, "app_name": app_name, "process_name": process_name,
                "pid": int(pid or 0), "category": category or "other",
                "start_ts": st, "kind": kind, "exe_path": exe_path}

    def _close_mark(self, mark: dict, now: int) -> None:
        try:
            self.storage.update_mark(mark["id"], max(int(mark["start_ts"]), int(now)))
        except Exception:  # noqa: BLE001
            log.exception("close usage mark failed")

    def _begin_idle_mark(self, now: int, idle_age: float | None) -> None:
        """前台会话进入挂机 / 锁屏：结束活跃会话（活跃只算到空闲开始），为这个软件记一段 idle 区间。

        idle_age 为当前已空闲秒数（由 GetLastInputInfo 给出）：空闲实际从 now - idle_age 开始，
        所以活跃会话截到那一刻，挂机区间也从那一刻开始，两者无缝衔接。锁屏没有 idle_age 时从 now 开始。
        """
        s = self.session
        if s is None:
            return
        start = int(s["start_ts"])
        if idle_age is not None and idle_age > 0:
            split = max(start, min(int(now), int(now) - int(idle_age)))
        else:
            split = int(now)
        if not self._can_mark(s.get("app_name", ""), s.get("process_name", ""), s.get("game_name")):
            # 游戏不写挂机区间（进程开启由 game_runs.running_sec 记录），但活跃会话同样必须
            # 截到真正的空闲起点，并同步结算最后一个前台时间片（不能把空闲算成游玩/使用）
            self._close_session_at(split)
            return
        self._close_session_at(split)
        self._idle_mark = self._open_mark(
            "idle", now, s.get("app_name", ""), s.get("process_name", ""),
            int(s.get("pid", 0)), s.get("category", "other"), start_ts=split,
            exe_path=s.get("exe_path", ""))

    def _close_idle_mark(self, now: int) -> None:
        m = self._idle_mark
        self._idle_mark = None
        if m is not None:
            self._close_mark(m, now)

    @staticmethod
    def _app_key(app_name) -> str:
        return str(app_name or "").strip().lower()

    def _close_bg_key(self, key: str, now: int) -> None:
        m = self._bg_marks.pop(key, None)
        if m is not None:
            self._close_mark(m, now)

    def _close_bg_mark(self, app_name: str, now: int) -> None:
        """结束某个软件的后台区间（按软件名，同一软件的多个进程共用一条）。"""
        if self._bg_marks:
            self._close_bg_key(self._app_key(app_name), now)

    def _close_all_bg_marks(self, now: int) -> None:
        for key in list(self._bg_marks):
            self._close_bg_key(key, now)

    # ------------------------------------------------------------ 游戏运行 / 后台进程扫描
    @staticmethod
    def _game_process_changed(run: dict, process_name: str, exe_path: str) -> bool:
        """仅在新采样提供了不同的进程名或路径时，才判定相同 PID 已换了进程。"""
        if process_name and process_name.lower() != run["process_name"].lower():
            return True
        return bool(exe_path and os.path.normcase(exe_path) != os.path.normcase(run["exe_path"] or ""))

    def _open_game_run(self, now: int, pid: int, process_name: str, exe_path: str,
                       game_name: str, platform: str) -> dict:
        self._add_game_dir(exe_path)
        run_id = self.storage.create_game_run(
            process_name=process_name, pid=int(pid), game_name=game_name,
            platform=platform, exe_path=exe_path, start_ts=now)
        run = {
            "id": run_id, "process_name": process_name, "game_name": game_name,
            "platform": platform, "exe_path": exe_path, "start_ts": int(now),
            "foreground_sec": 0, "fg_open_since": None,
        }
        self.game_runs[int(pid)] = run
        return run

    def _close_game_run(self, pid: int, now: int) -> None:
        run = self.game_runs.get(pid)
        if run is None:
            return
        now = int(now)
        # 进程退出时若仍挂着前台时间片：先结算最后一个时间片；当前会话正是该游戏则同步收尾会话
        if run.get("fg_open_since") is not None:
            self._settle_run_fg(run, now)
            s = self.session
            if (s is not None and int(s.get("pid", 0) or 0) == int(pid)
                    and s.get("game_name")):
                self._close_session_at(now)
        self.game_runs.pop(pid, None)
        start = int(run["start_ts"])
        end = max(start, now)
        fg = max(0, min(int(run.get("foreground_sec", 0)), end - start))
        self.storage.update_game_run(run["id"], end_ts=end, running_sec=end - start,
                                     foreground_sec=fg)

    def _close_all_game_runs(self, now: int) -> None:
        for pid in list(self.game_runs):
            self._close_game_run(pid, now)

    def _scan_processes_if_due(self, now: int) -> None:
        if self.game_scan_enabled and (now - self._last_game_scan) >= self.game_scan_interval:
            self._scan_processes(now)

    def _resolve_proc(self, name: str, path: str):
        ck = (name.lower(), (path or "").lower())
        if ck in self._proc_resolve:
            return self._proc_resolve[ck]
        try:
            res = self.catalog.resolve(name, path, "", "", 0)
        except Exception:  # noqa: BLE001
            res = None
        self._proc_resolve[ck] = res
        return res

    def _known_app_names(self) -> set[str]:
        """进过前台的软件名集合（首次扫描时从库里读一次，之后随新会话增量更新）。"""
        if self._known_apps is None:
            try:
                self._known_apps = set(self.storage.known_app_names())
            except Exception:  # noqa: BLE001
                self._known_apps = set()
        return self._known_apps

    def _visible_pids(self) -> set[int]:
        fn = getattr(self.backend, "visible_window_pids", None)
        if fn is None:
            return set()
        try:
            return set(fn() or ())
        except Exception:  # noqa: BLE001
            return set()

    # ------------------------------------------------------------ 路径 / 游戏目录 / 组件判定
    def _remember_path(self, process_name: str, exe_path: str, now: int) -> None:
        """记住「进程名 -> exe 路径」，主界面用它在本地取软件图标（同一进程只写一次）。"""
        if not process_name or not exe_path or self._path_seen.get(process_name) == exe_path:
            return
        try:
            self.storage.set_app_path(process_name, exe_path, now)
            self._path_seen[process_name] = exe_path
        except Exception:  # noqa: BLE001
            log.exception("record app path failed")

    def _game_dirs_map(self) -> set[str]:
        """已知游戏安装目录集合（首次用时从 game_runs 历史加载，之后增量加入）。"""
        if self._game_dirs is None:
            self._game_dirs = set()
            try:
                for p in self.storage.game_exe_paths():
                    self._add_game_dir(p)
            except Exception:  # noqa: BLE001
                log.exception("load game dirs failed")
        return self._game_dirs

    def _add_game_dir(self, exe_path: str) -> None:
        d = os.path.dirname(str(exe_path or "").replace("/", "\\")).rstrip("\\").lower()
        if not d:
            return
        parts = [x for x in d.split("\\") if x]
        if len(parts) < 2:   # 盘符根目录 / 过浅的目录太宽泛，不当作游戏目录
            return
        self._game_dirs_map().add(d + "\\")

    def _in_game_dir(self, exe_path: str) -> bool:
        low = str(exe_path or "").replace("/", "\\").lower()
        if not low:
            return False
        return any(low.startswith(d) for d in self._game_dirs_map())

    def _is_game_component(self, res, process_name: str, exe_path: str) -> bool:
        """位于已知游戏安装目录内、且识别不出独立身份的进程（内嵌浏览器 / 反作弊 / 崩溃上报等）。"""
        if getattr(res, "game_name", None):
            return False
        nm = str(process_name or "").lower()
        an = str(getattr(res, "app_name", "") or "").lower()
        if an and an not in (nm, os.path.splitext(nm)[0]):
            return False   # 有独立身份（名单 / 版本信息里的软件名）就照常统计
        return self._in_game_dir(exe_path)

    # ------------------------------------------------------------ 后台进程扫描
    def _scan_processes(self, now: int) -> None:
        """扫描进程：1) 游戏运行记录 game_runs；2) 运行中软件的后台区间（同一软件的多个进程合并成一条）。"""
        self._last_game_scan = now
        try:
            raw = self.backend.list_processes()
        except Exception:  # noqa: BLE001
            return
        procs: list[tuple[int, str, str]] = []
        raw_names: set[str] = set()
        for item in raw:
            try:
                pid_i, nm, path = int(item[0]), str(item[1] or ""), str(item[2] or "")
            except Exception:  # noqa: BLE001
                continue
            if not nm:
                continue
            procs.append((pid_i, nm, path))
            raw_names.add(nm.lower())
        self_pid = os.getpid()

        # 1) 正在运行的游戏（同时把它们的安装目录加入游戏目录集合）
        alive_games: dict[int, tuple[str, str, str, str]] = {}
        for pid_i, nm, path in procs:
            if pid_i == self_pid:
                continue
            g = self.catalog.resolve_game(nm, path)
            if g:
                alive_games[pid_i] = (nm, path, g[0], g[1] or "")
                self._add_game_dir(path)

        # 2) 运行中的软件：按「应用名」合并，同一软件的多个进程（如 HYP.exe / HYPHelper.exe）只算一个
        alive_apps: dict[str, dict] = {}   # 应用名(小写) -> {"app_name", "category", "procs": {进程名(小写): (进程名, 路径, [pid...])}}
        for pid_i, nm, path in procs:
            if pid_i == self_pid or pid_i in alive_games:
                continue
            if not path:
                # 拿不到路径的系统进程不可靠，不参与后台开启统计
                continue
            res = self._resolve_proc(nm, path)
            if res is None or not getattr(res, "track", False) or getattr(res, "game_name", None):
                continue
            if self._is_game_component(res, nm, path):
                continue
            ak = self._app_key(res.app_name)
            ent = alive_apps.get(ak)
            if ent is None:
                ent = {"app_name": res.app_name,
                       "category": getattr(res, "category", None) or "other", "procs": {}}
                alive_apps[ak] = ent
            slot = ent["procs"].get(nm.lower())
            if slot is None:
                ent["procs"][nm.lower()] = (nm, path, [pid_i])
            else:
                slot[2].append(pid_i)
                if is_generic_process(nm) and slot[1].lower() != path.lower():
                    # 同名多路径同时运行时，合并区间没有唯一的可重命名目标。
                    ent["procs"][nm.lower()] = (nm, "", slot[2])

        # 3) 游戏运行（与之前一致）
        for pid in list(self.game_runs):
            run = self.game_runs[pid]
            info = alive_games.get(pid)
            if info is None or self._game_process_changed(run, info[0], info[1]):
                self._close_game_run(pid, now)
        for pid, (name, path, game_name, platform) in alive_games.items():
            if pid not in self.game_runs:
                self._open_game_run(now, pid, name, path, game_name, platform)

        # 4) 挂机区间：对应进程已经退出就收尾
        im = self._idle_mark
        if im is not None and str(im.get("process_name", "")).lower() not in raw_names:
            self._close_idle_mark(now)

        # 5) 后台区间：软件彻底退出（没有任何进程在跑）就收尾
        for ak in list(self._bg_marks):
            if ak not in alive_apps:
                self._close_bg_key(ak, now)

        # 6) 仍在运行、但既不是当前前台会话、也不是挂机区间对应的软件 → 记后台开启区间（每个软件一条）
        #    只给用户认得的软件记：进过前台（用过的软件，如 QQ / 微信 / 浏览器）或当前有可见窗口；
        #    驱动服务、系统组件、后台辅助进程（从没在前台出现过、也没有窗口）一律不记
        fg_app = self._app_key(self.session.get("app_name", "")) if self.session else ""
        idle_app = self._app_key(im.get("app_name", "")) if im is not None else ""
        known = self._known_app_names()
        visible = self._visible_pids()
        for ak, ent in alive_apps.items():
            if ak == fg_app or ak == idle_app:
                # 前台正在用 / 前台挂机：属于使用或挂机区间，不是后台
                if ak in self._bg_marks:
                    self._close_bg_key(ak, now)
                continue
            procs_map = ent["procs"]
            if ent["app_name"] not in known and not any(
                    pid in visible for _nm, _p, pids in procs_map.values() for pid in pids):
                continue
            # 记下这个软件各进程的 exe 路径（主界面最近记录 / 排行榜按进程名取图标，辅助进程也能找到）
            for nm_i, path_i, _pids in procs_map.values():
                self._remember_path(nm_i, path_i, now)
            # 代表进程：优先有可见窗口的那个（名称 / 图标更贴近用户看到的程序）
            rep = None
            for nm_i, _p, pids in procs_map.values():
                if any(pid in visible for pid in pids):
                    rep = (nm_i, pids[0], _p)
                    break
            if rep is None:
                nm_i, _p, pids = sorted(procs_map.values(), key=lambda v: str(v[0]).lower())[0]
                rep = (nm_i, pids[0], _p)
            if ak in self._bg_marks:
                old = self._bg_marks[ak]
                if not (is_generic_process(rep[0]) or is_generic_process(old["process_name"])):
                    continue
                if old["exe_path"] == rep[2] and old["process_name"] == rep[0]:
                    continue
                self._close_bg_key(ak, now)
            if not self._can_mark(ent["app_name"], rep[0], None):
                continue
            self._bg_marks[ak] = self._open_mark("background", now, ent["app_name"],
                                                 rep[0], rep[1], ent["category"], exe_path=rep[2])

    # ------------------------------------------------------------ flush / pause / stop
    def _run_totals(self, run: dict, now: int) -> tuple[int, int, int]:
        """返回 (end_ts, running_sec, foreground_sec)：前台含当前未闭合时间片，且不超过运行时长。"""
        start = int(run["start_ts"])
        end = max(start, int(now))
        running = end - start
        fg = int(run.get("foreground_sec", 0))
        op = run.get("fg_open_since")
        if op is not None:
            fg += max(0, end - int(op))
        fg = max(0, min(fg, running))
        return end, running, fg

    def _maybe_flush(self, now: int) -> None:
        # 跨日首轮调度前推进所有进行中的区间，避免快照/预览漏掉午夜前的尾段。
        if (now - self._last_flush >= self.flush_interval
                or time.localtime(now)[:3] != time.localtime(self._last_flush)[:3]):
            self._flush_at(now)

    def _flush_at(self, now: int) -> None:
        now = int(now)
        self._last_flush = now
        s = self.session
        if s is not None:
            start = int(s["start_ts"])
            end = max(start, now)
            self.storage.update_event(s["id"], end_ts=end, duration_sec=end - start, idle_sec=0)
        if self._idle_mark is not None:
            self._close_mark(self._idle_mark, now)
        for m in self._bg_marks.values():
            self._close_mark(m, now)
        for _pid, run in self.game_runs.items():
            end, running, fg = self._run_totals(run, now)
            self.storage.update_game_run(run["id"], end_ts=end, running_sec=running,
                                         foreground_sec=fg)

    def flush(self, now: int | None = None) -> None:
        with self._lock:
            now = self._sync_clock(now)
            self._flush_at(now)

    def pause(self, now: int | None = None) -> None:
        with self._lock:
            if self.paused:
                return
            now = self._sync_clock(now)
            self._close_session(now)
            self._close_idle_mark(now)
            self._close_all_bg_marks(now)
            self._close_all_game_runs(now)
            self.paused = True
            self._last_tick = now
            self._last_tick_mono = self._clock_mono()
            self._last_wall_f = self._tb_wall_f
            self.storage.set_meta("paused", "1")

    def resume(self, now: int | None = None) -> None:
        with self._lock:
            if not self.paused or self.stopped:
                return
            now = self._sync_clock(now, rebase=False)
            self.paused = False
            self._last_tick = now
            self._last_tick_mono = self._clock_mono()
            self._last_wall_f = self._tb_wall_f
            self._last_flush = now
            self._last_game_scan = now
            self.storage.set_meta("paused", "0")

    def stop(self, now: int | None = None) -> None:
        with self._lock:
            self.stopped = True
            now = self._sync_clock(now)
            self._close_session(now)
            self._close_idle_mark(now)
            self._close_all_bg_marks(now)
            self._close_all_game_runs(now)
            self._last_tick = now
            self._last_tick_mono = self._clock_mono()
            self._last_wall_f = self._tb_wall_f
