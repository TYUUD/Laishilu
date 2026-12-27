"""app：把各模块组装成常驻服务，并作为命令行入口。

用法：
  pythonw run.py                 # 正常启动（托盘 + 后台采集 + 打开主界面）
  python  run.py --background    # 只在托盘安静运行，不打开主界面（开机自启用）
  python  run.py --no-tray       # 无托盘调试（Ctrl+C 退出）
  python  run.py --tick-once     # 采集一次 + 执行一次调度后退出（调试/验收用）
  python  run.py --data-dir D    # 指定数据目录（默认 %LOCALAPPDATA%\\Laishilu）
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import sys
import threading
import time
from pathlib import Path

from . import __version__
from . import win32
from . import catalog as _catalog
from .catalog import Catalog
from .collector import Collector
from .config import Config
from .scheduler import Scheduler
from .storage import Storage
from .timesync import TimeSync

log = logging.getLogger("laishilu")

MUTEX_NAME = "Local\\Laishilu_SingleInstance"


def setup_logging(config: Config) -> None:
    level = getattr(logging, str(config.get("log_level", "INFO")).upper(), logging.INFO)
    root = logging.getLogger("laishilu")
    root.setLevel(level)
    if root.handlers:
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        fh = logging.handlers.RotatingFileHandler(
            str(config.logs_dir / "laishilu.log"),
            maxBytes=int(config.get("log_max_bytes", 1048576)),
            backupCount=int(config.get("log_backup_count", 5)), encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except Exception:  # noqa: BLE001
        pass
    if sys.stderr is not None and sys.stderr.isatty():
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


class LaishiluApp:
    """常驻服务，后台执行采集、调度以及定期校时和识别库同步。"""

    def __init__(self, config: Config, backend=None):
        self.config = config
        self.storage = Storage(config.db_path, config)
        self.timesync = TimeSync(db_path=config.db_path, config=config)
        self.catalog = Catalog(config, db_path=config.db_path, storage=self.storage)
        self.collector = Collector(config, self.timesync, self.storage, self.catalog, backend=backend)
        self.scheduler = Scheduler(config, self.timesync, self.storage)
        self._stop = threading.Event()
        self._service_thread: threading.Thread | None = None
        self._sync_thread: threading.Thread | None = None
        self._shutdown_lock = threading.Lock()
        self._shutdown_done = False
        self._started = False
        self._dashboard = None
        if self.storage.get_meta("paused") == "1":
            self.collector.paused = True
        self._migrate_builtin_categories()

    def _migrate_builtin_categories(self) -> None:
        """一次性回填：内置名单改名 / 改分类后（如「办公」→「生产力」、新增 WorkBuddy），
        把历史上仍记为「其他」的对应软件记录归到新分类，避免排行榜与分类占比对不上。
        用户手动重命名过的进程（catalog_entries）不动；只跑一次，结果记在 meta。"""
        flag = "builtin_category_sync_v2"
        try:
            if self.storage.get_meta(flag) == "1":
                return
            rules = {proc.lower(): cat for proc, (_name, cat) in _catalog.BUILTIN_APPS.items()
                     if cat and cat != "other" and proc.lower() not in self.catalog.entries}
            changed = self.storage.reclassify_builtin(rules)
            self.storage.set_meta(flag, "1")
            if changed:
                log.info("内置名单分类回填：%d 条历史记录", changed)
        except Exception:  # noqa: BLE001
            log.exception("内置分类回填失败")

    # ------------------------------------------------------------ 控制
    @property
    def is_paused(self) -> bool:
        return bool(self.collector.paused)

    def pause(self) -> None:
        self.collector.pause()

    def resume(self) -> None:
        self.collector.resume()

    def latest_report(self) -> Path | None:
        reports = []
        try:
            reports = sorted(self.config.reports_dir.glob("*.html"),
                             key=lambda p: (p.stat().st_mtime, p.name), reverse=True)
        except OSError:
            pass
        return reports[0] if reports else None

    def open_report(self) -> Path | None:
        """打开最新年度报告；还没有报告时先尝试补生成，再退化为打开数据目录。"""
        path = self.latest_report()
        if path is None:
            try:
                self.scheduler.tick(force=True)
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed while opening report")
            path = self.latest_report()
        if path is None:
            self.open_data_dir()
            return None
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            log.exception("failed to open report: %s", path)
        return path

    def open_data_dir(self) -> None:
        try:
            os.startfile(str(self.config.data_dir))  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            log.exception("failed to open data dir")

    def reset_data(self) -> Path | None:
        """重置数据：把当前记录归档为一份新存档（只读），然后开始一份新的空记录。"""
        was_paused = self.collector.paused
        if not was_paused:
            self.collector.pause()  # 先收尾当前会话，让进行中的记录也进存档
        try:
            path = self.storage.archive_and_reset(self.config.archive_dir, self.timesync.now())
        finally:
            if not was_paused:
                self.collector.resume()
        log.info("data reset, archive saved to: %s", path)
        return path

    def open_dashboard(self, view: str | None = None) -> None:
        """打开软件内主界面（展示已记录的数据）；已在打开状态则刷新并带到前台。"""
        from .dashboard_ui import DashboardWindow
        if self._dashboard is None:
            self._dashboard = DashboardWindow(self, self.storage, now_fn=self.timesync.now,
                                              config=self.config)
        self._dashboard.open(view=view)

    def open_settings(self) -> None:
        """打开主界面并切到设置页（同一窗口内，右上角可返回主页面）。"""
        self.open_dashboard(view="settings")

    # ------------------------------------------------------------ 生命周期
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._stop.clear()
        self._service_thread = threading.Thread(target=self._service_loop, name="ut-service", daemon=True)
        self._sync_thread = threading.Thread(target=self._background_sync, name="ut-sync", daemon=True)
        self._service_thread.start()
        self._sync_thread.start()

    def _background_sync(self) -> None:
        """可中断地定期检查联网校时和识别库同步。

        ``maybe_sync`` / ``Catalog.sync`` 自己负责判断是否到期。线程只做轻量的
        周期检查，并使用 ``Event.wait``，所以退出时不会被长时间 sleep 卡住。
        两项同步彼此隔离，单项失败不会阻断下一轮。
        """
        while not self._stop.is_set():
            try:
                result = self.timesync.maybe_sync()
                if result is not None:
                    log.info("time sync: ok=%s source=%s offset=%.2fs",
                             result.ok, result.source, result.offset_sec)
            except Exception:  # noqa: BLE001
                log.exception("time sync failed")
            if self._stop.is_set():
                break
            try:
                summary = self.catalog.sync(now=self.timesync.now())
                if summary is not None:
                    log.info("catalog sync: %s", summary.get("detail"))
            except Exception:  # noqa: BLE001
                log.exception("catalog sync failed")
            try:
                delay = float(self.config.get("sync_check_interval_sec", 300) or 300)
            except (TypeError, ValueError):
                delay = 300.0
            delay = min(3600.0, max(5.0, delay))
            if self._stop.wait(delay):
                break

    def _service_loop(self) -> None:
        last_sched = 0.0
        while not self._stop.is_set():
            started = time.monotonic()
            try:
                self.collector.tick()
            except Exception:  # noqa: BLE001
                log.exception("collector tick failed")
            try:
                if time.monotonic() - last_sched >= 10.0:
                    last_sched = time.monotonic()
                    self.scheduler.tick(self.timesync.now())
            except Exception:  # noqa: BLE001
                log.exception("scheduler tick failed")
            remain = self.collector.poll_interval - (time.monotonic() - started)
            self._stop.wait(max(0.05, remain))

    def shutdown(self) -> None:
        with self._shutdown_lock:
            if self._shutdown_done:
                return
            self._shutdown_done = True
        self._stop.set()
        if self._dashboard is not None:
            try:
                self._dashboard.request_close()
            except Exception:  # noqa: BLE001
                log.exception("close dashboard failed")
        try:
            self.collector.stop()
        except Exception:  # noqa: BLE001
            log.exception("collector stop failed")
        me = threading.current_thread()
        for t in (self._service_thread, self._sync_thread):
            if t is not None and t.is_alive() and t is not me:
                t.join(timeout=3.0)
        try:
            self.storage.close()
        except Exception:  # noqa: BLE001
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="来时路", description="来时路 - 本机电脑使用习惯记录与年度总结")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认 %%LOCALAPPDATA%%\\Laishilu）")
    parser.add_argument("--no-tray", action="store_true", help="不显示托盘图标，前台运行（Ctrl+C 退出）")
    parser.add_argument("--background", action="store_true", help="启动后不打开主界面，只在托盘安静运行（开机自启用）")
    parser.add_argument("--tick-once", action="store_true", help="采集一次并执行一次调度后退出")
    parser.add_argument("--version", action="version", version=f"来时路 {__version__}")
    parser.add_argument("--install-autostart", action="store_true", help="注册开机自启（HKCU Run，无需管理员）")
    parser.add_argument("--uninstall-autostart", action="store_true", help="取消开机自启")
    parser.add_argument("--autostart-status", action="store_true", help="查看开机自启注册状态")
    args = parser.parse_args(argv)

    if args.install_autostart or args.uninstall_autostart or args.autostart_status:
        from .install import Autostart, build_command
        auto = Autostart()
        if args.autostart_status:
            cur = auto.status()
            print(cur if cur else "未注册开机自启")
            return 0
        if args.uninstall_autostart:
            auto.uninstall()
            print("已移除开机自启")
            return 0
        cmd = build_command()
        auto.install(cmd)
        print("已注册开机自启：", cmd)
        return 0

    config = Config(args.data_dir)
    setup_logging(config)
    # 声明 DPI 感知（尽量早，在任何窗口创建之前）：高 DPI 屏幕下界面保持清晰
    from .dashboard_ui import enable_dpi_awareness
    enable_dpi_awareness()

    if args.tick_once:
        app = LaishiluApp(config)
        try:
            app.collector.tick()
            app.collector.flush()
            app.scheduler.tick(force=True)
        finally:
            app.shutdown()
        return 0

    mutex = None
    if not args.no_tray:
        mutex = win32.acquire_single_instance(MUTEX_NAME)
        if mutex is None:
            # 已有实例在运行：不再起第二个，只把它的主界面带到前台
            try:
                from .tray import activate_existing
                activate_existing()
            except Exception:  # noqa: BLE001
                log.exception("activate existing instance failed")
            log.info("another Laishilu instance is already running, activate its dashboard and exit")
            return 0

    app = LaishiluApp(config)
    if not args.no_tray:
        # 首次启动先询问是否开启开机自启（默认按钮为「否」），绝不自动开启；之后可在托盘「设置…」修改
        from .settings_ui import maybe_prompt_autostart
        maybe_prompt_autostart(app.storage)
    app.start()
    try:
        if args.no_tray:
            while True:
                time.sleep(1.0)
        else:
            from .tray import TrayApp
            tray = TrayApp(app)
            if not args.background:
                # 手动启动：直接把主界面带到前台，看到已记录的数据；开机自启带 --background，安静待在托盘
                try:
                    app.open_dashboard()
                except Exception:  # noqa: BLE001
                    log.exception("open dashboard at startup failed")
            tray.run()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
