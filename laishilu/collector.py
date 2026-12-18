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
"""
from __future__ import annotations

import logging
import os
import threading
import time

from . import __app_name__, win32
from .catalog import Resolved

log = logging.getLogger("laishilu.collector")

SELF_PROCESS_NAMES = ("来时路.exe", "laishilu.exe")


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
        self._active_prev: int | None = None
        self._fg_game_pid: int | None = None
        self._last_flush = 0
        self._last_game_scan = 0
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
                now = int(self.clock.now())
            except Exception:  # noqa: BLE001
                now = int(time.time())
            if old_app_name:
                self._close_bg_mark(str(old_app_name), now)
            if new_app_name:
                self._close_bg_mark(str(new_app_name), now)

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
                # 睡眠/休眠：上一段截到 prev，醒来重新开始（睡眠期间不算开启）
                self._close_session(prev)
                self._close_idle_mark(prev)
                self._close_all_bg_marks(prev)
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
                if not self._locked:
                    # 进入锁屏：前台软件仍在开着 → 记一段挂机区间（从此刻开始，直到解锁）
                    if self._idle_mark is None and self.session is not None:
                        self._begin_idle_mark(now, idle_age=None)
                    self._close_session(now)
                self._locked = True
                self._active_prev = None
                self._fg_game_pid = None
                self._scan_processes_if_due(now)
                self._maybe_flush(now)
                return
            self._locked = False

            try:
                idle_age = float(self.backend.get_idle_seconds())
            except Exception:  # noqa: BLE001
                idle_age = 0.0
            if idle_age >= self.idle_threshold:
                if not self._idle:
                    if self.session is not None:
                        self._begin_idle_mark(now, idle_age=idle_age)
                    self._idle = True
                self._active_prev = None
                self._fg_game_pid = None
                self._scan_processes_if_due(now)
                self._maybe_flush(now)
                return
            self._idle = False
            # 离开空闲 / 锁屏：挂机区间收尾（此刻恢复输入或解锁）
            self._close_idle_mark(now)

            fg = self.backend.get_foreground_info()
            if int(fg.pid or 0) == os.getpid():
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
                self._remember_path(fg.process_name, fg.exe_path, now)
            # 这个软件回到前台了：结束它的后台区间（按软件合并，多个进程共用一条）
            self._close_bg_mark(res.app_name, now)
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

            self._scan_processes_if_due(now)
            self._maybe_flush(now)

    # ------------------------------------------------------------ 会话
    def _start_session(self, now: int, fg, title: str, res, key: tuple) -> None:
        event_id = self.storage.create_event(
            app_name=res.app_name, process_name=fg.process_name, pid=int(fg.pid or 0),
            window_title=title, start_ts=now, category=res.category, game_name=res.game_name)
        self.session = {
            "id": event_id, "key": key, "start_ts": now, "title": title,
            "pid": int(fg.pid or 0),
            "process_name": fg.process_name, "app_name": res.app_name,
            "category": res.category, "game_name": res.game_name,
        }
        if self._known_apps is not None:
            self._known_apps.add(res.app_name)

    def _close_session_at(self, end: int) -> None:
        s = self.session
        if s is None:
            return
        self.session = None
        start = int(s["start_ts"])
        end = max(start, int(end))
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
                   category: str, start_ts: int | None = None) -> dict:
        st = int(start_ts if start_ts is not None else now)
        st = min(st, int(now))
        mid = self.storage.create_mark(app_name, process_name, int(pid or 0), st, kind,
                                       category or "other")
        if st < int(now):
            self.storage.update_mark(mid, now)
        return {"id": mid, "app_name": app_name, "process_name": process_name,
                "pid": int(pid or 0), "category": category or "other",
                "start_ts": st, "kind": kind}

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
        if not self._can_mark(s.get("app_name", ""), s.get("process_name", ""), s.get("game_name")):
            self._close_session(now)
            return
        start = int(s["start_ts"])
        if idle_age is not None and idle_age > 0:
            split = max(start, min(int(now), int(now) - int(idle_age)))
        else:
            split = int(now)
        self._close_session_at(split)
        self._idle_mark = self._open_mark(
            "idle", now, s.get("app_name", ""), s.get("process_name", ""),
            int(s.get("pid", 0)), s.get("category", "other"), start_ts=split)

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
    def _open_game_run(self, now: int, pid: int, process_name: str, exe_path: str,
                       game_name: str, platform: str) -> dict:
        self._add_game_dir(exe_path)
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

        # 3) 游戏运行（与之前一致）
        for pid in list(self.game_runs):
            run = self.game_runs[pid]
            info = alive_games.get(pid)
            if info is None or info[0].lower() != run["process_name"].lower():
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
            if ak in self._bg_marks:
                continue
            # 代表进程：优先有可见窗口的那个（名称 / 图标更贴近用户看到的程序）
            rep = None
            for nm_i, _p, pids in procs_map.values():
                if any(pid in visible for pid in pids):
                    rep = (nm_i, pids[0])
                    break
            if rep is None:
                nm_i, _p, pids = sorted(procs_map.values(), key=lambda v: str(v[0]).lower())[0]
                rep = (nm_i, pids[0])
            if not self._can_mark(ent["app_name"], rep[0], None):
                continue
            self._bg_marks[ak] = self._open_mark("background", now, ent["app_name"],
                                                 rep[0], rep[1], ent["category"])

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
            if self._idle_mark is not None:
                self._close_mark(self._idle_mark, now)
            for m in self._bg_marks.values():
                self._close_mark(m, now)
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
            self._close_idle_mark(now)
            self._close_all_bg_marks(now)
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
            self._close_idle_mark(now)
            self._close_all_bg_marks(now)
            self._close_all_game_runs(now)
            self._active_prev = None
            self._fg_game_pid = None
