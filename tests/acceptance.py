"""T8 验收脚本：逐条跑 FR-01 ~ FR-25。

运行：python tests/acceptance.py
结果写入项目根目录 acceptance_report.md。
"""
from __future__ import annotations

import ast
import ctypes
import gzip
import json
import os
import shutil
import sqlite3
import stat
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from laishilu import catalog as catmod  # noqa: E402
from laishilu import db, report, seed, win32  # noqa: E402
from laishilu.app import LaishiluApp  # noqa: E402
from laishilu.catalog import Catalog  # noqa: E402
from laishilu.collector import Collector  # noqa: E402
from laishilu.config import CATEGORIES, Config  # noqa: E402
from laishilu.install import RUN_KEY, Autostart, build_command  # noqa: E402
from laishilu.scheduler import Scheduler, final_filename, local_ts, preview_filename  # noqa: E402
from laishilu.storage import Storage  # noqa: E402
from laishilu.timesync import TimeSync  # noqa: E402


# ================================================================ 测试替身
class FakeClock:
    def __init__(self, t: int):
        self.t = int(t)
        self.mono: float | None = None   # None 时单调时钟跟随 t；测试时间跳变时可单独设置

    def now(self) -> int:
        return self.t

    def monotonic(self) -> float:
        return float(self.t if self.mono is None else self.mono)


class FakeBackend:
    def __init__(self):
        self.locked = False
        self.idle = 0.0
        self.fg = win32.ForegroundInfo(
            pid=100, process_name="Code.exe", exe_path=r"C:\Apps\Code.exe",
            window_title="main.py - VS Code", class_name="Chrome_WidgetWin_1")
        self.procs: list[tuple[int, str, str]] = [(100, "Code.exe", r"C:\Apps\Code.exe")]
        self.visible_pids: set[int] = set()   # 拥有可见顶层窗口的 PID（后台区间白名单之一）

    def is_locked(self):
        return self.locked

    def get_idle_seconds(self):
        return self.idle

    def get_foreground_info(self):
        return self.fg

    def list_processes(self):
        return list(self.procs)

    def visible_window_pids(self):
        return set(self.visible_pids)


class Env:
    pass


def make_env(**overrides) -> Env:
    tmp = tempfile.TemporaryDirectory(prefix="ut_test_")
    unittest.addModuleCleanup(tmp.cleanup)
    d = tmp.name
    cfg = Config(data_dir=d)
    for k, v in overrides.items():
        cfg.set(k, v)
    st = Storage(cfg.db_path, cfg)
    unittest.addModuleCleanup(st.close)
    cat = Catalog(cfg, db_path=cfg.db_path, scan_platforms=False)
    clk = FakeClock(local_ts(2026, 3, 2, 10, 0, 0))
    be = FakeBackend()
    col = Collector(cfg, clk, st, cat, backend=be)
    env = Env()
    env.dir, env.cfg, env.st, env.cat, env.clock, env.be, env.col = d, cfg, st, cat, clk, be, col
    return env


def rows(conn, sql, args=()):
    return [tuple(r) for r in conn.execute(sql, args).fetchall()]


def expected_from_events(events, start, end):
    evs = [e for e in events if start <= e["start_ts"] < end]
    out = {
        "active_sec": sum(e["duration_sec"] for e in evs),
        "idle_sec": sum(e["idle_sec"] for e in evs),
        "sessions": len(evs),
        "app_count": len({e["app_name"] for e in evs if not e["game_name"]}),
        "game_count": len({e["game_name"] for e in evs if e["game_name"]}),
        "game_sec": sum(e["duration_sec"] for e in evs if e["game_name"]),
        "active_days": len({datetime.fromtimestamp(e["start_ts"]).date() for e in evs}),
    }
    monthly, hourly, weekday = [0] * 12, [0] * 24, [0] * 7
    for e in evs:
        dt = datetime.fromtimestamp(e["start_ts"])
        monthly[dt.month - 1] += e["duration_sec"]
        # 按样本的每一秒累计参考值（样本中的跨小时会话全程活跃）。
        for i in range(e["duration_sec"]):
            hourly[(dt + timedelta(seconds=i)).hour] += 1
        weekday[dt.weekday()] += e["duration_sec"]
    out["monthly"], out["hourly"], out["weekday"] = monthly, hourly, weekday
    return out


# ================================================================ 验收用例

def open_dashboard_in_thread(win):
    """在后台线程打开主界面并跑消息循环；返回 (thread, tid_list)。"""
    tid: list[int] = []
    ready = threading.Event()

    def run():
        tid.append(ctypes.windll.kernel32.GetCurrentThreadId())
        win.open()
        ready.set()
        msg = ctypes.wintypes.MSG()
        while ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            ctypes.windll.user32.TranslateMessage(ctypes.byref(msg))
            ctypes.windll.user32.DispatchMessageW(ctypes.byref(msg))

    th = threading.Thread(target=run, daemon=True)
    th.start()
    ready.wait(3)
    return th, tid


def click_dashboard_action(win, hwnd, action, wait=None, timeout=4.0):
    """等自绘按钮出现后点击其中心；wait 为等待的布尔条件（可选）。"""
    hit = {}
    for _ in range(120):
        hit = {a: (x, y, w, h) for x, y, w, h, a in win._hit_buttons}
        if action in hit:
            break
        time.sleep(0.05)
    if action not in hit:
        raise AssertionError(f"未找到按钮 {action}: {sorted(hit)}")
    x, y, w, h = hit[action]
    sc = win._dpi_scale or 1.0
    mx, my = int(round((x + w / 2) * sc)), int(round((y + h / 2) * sc))
    ctypes.windll.user32.PostMessageW(hwnd, 0x0202, 0, (my << 16) | mx)
    if wait is not None:
        end = time.time() + timeout
        while time.time() < end and not wait():
            time.sleep(0.05)
        return wait()
    time.sleep(0.25)
    return True


def close_dashboard_in_thread(win, th, tid, timeout=3.0):
    if win.hwnd:
        ctypes.windll.user32.PostMessageW(win.hwnd, 0x0010, 0, 0)  # WM_CLOSE
        for _ in range(80):
            if win.hwnd is None:
                break
            time.sleep(0.05)
    if tid:
        ctypes.windll.user32.PostThreadMessageW(tid[0], 0x0012, 0, 0)  # WM_QUIT
    th.join(timeout=timeout)


class AcceptanceTests(unittest.TestCase):
    maxDiff = None

    # ---------------------------------------------------------- FR-01
    def test_fr01_autostart(self):
        self.assertEqual(RUN_KEY, r"Software\Microsoft\Windows\CurrentVersion\Run")
        cmd = build_command(ROOT)
        self.assertIn("run.py", cmd)
        self.assertIn("pythonw.exe", cmd.lower())  # 无控制台窗口
        self.assertNotIn("python.exe\"", cmd.lower().replace("pythonw.exe\"", ""))
        self.assertIn("--background", cmd)  # 开机自启不弹主界面，安静待在托盘
        # 用假后端验证 安装/查询/卸载 往返
        backend: dict = {}
        auto = Autostart(backend=backend)
        self.assertIsNone(auto.status())
        auto.install(cmd)
        self.assertEqual(auto.status(), cmd)
        self.assertIn("Laishilu", backend)
        auto.uninstall()
        self.assertIsNone(auto.status())
        # 源码层面：只写 HKCU，不碰 HKLM
        src = (ROOT / "laishilu" / "install.py").read_text(encoding="utf-8")
        self.assertIn("HKEY_CURRENT_USER", src)
        self.assertNotIn("HKEY_LOCAL_MACHINE", src)

    # ---------------------------------------------------------- FR-02
    def test_fr02_timesync(self):
        env = make_env()
        dbp = env.cfg.db_path
        from laishilu import timesync as tsmod
        real_ntp, real_https = tsmod.ntp_query, tsmod.https_time_query
        try:
            # 1) NTP 成功
            tsmod.ntp_query = lambda s, timeout=5: 12.5
            ts = TimeSync(dbp, ntp_servers=["ntp.test"], https_urls=["https://time.test"], timeout=0.2)
            r = ts.sync()
            self.assertTrue(r.ok)
            self.assertTrue(r.source.startswith("ntp:"))
            self.assertAlmostEqual(ts.now() - int(time.time()), 12.5, delta=1.5)
            # 2) NTP 全失败 -> HTTPS 兜底
            def ntp_fail(*a, **k):
                raise OSError("udp blocked")
            tsmod.ntp_query = ntp_fail
            tsmod.https_time_query = lambda u, timeout=5: -3.0
            r = ts.sync()
            self.assertTrue(r.ok)
            self.assertTrue(r.source.startswith("https:"))
            self.assertAlmostEqual(ts.offset_sec, -3.0, places=6)
            # 3) 全失败 -> 回退本机时钟，不抛异常
            def https_fail(*a, **k):
                raise OSError("offline")
            tsmod.https_time_query = https_fail
            r = ts.sync()
            self.assertFalse(r.ok)
            self.assertEqual(r.source, "local")
            self.assertEqual(ts.offset_sec, 0.0)
            self.assertAlmostEqual(ts.now() - int(time.time()), 0, delta=1.5)
            # 持久化 + 重新加载
            conn = db.connect(dbp)
            self.assertEqual(db.meta_get(conn, "clock_source"), "local")
            log = rows(conn, "SELECT source, ok, offset_sec FROM sync_log WHERE kind='time' ORDER BY id")
            self.assertEqual([x[0] for x in log], ["ntp:ntp.test", "https:https://time.test", "local"])
            self.assertEqual([x[1] for x in log], [1, 1, 0])
            conn.close()
            ts2 = TimeSync(dbp)
            self.assertEqual(ts2.source, "local")
            # 未到间隔不重复同步
            self.assertIsNone(ts2.maybe_sync())
        finally:
            tsmod.ntp_query, tsmod.https_time_query = real_ntp, real_https

    # ---------------------------------------------------------- FR-03
    def test_fr03_foreground_polling(self):
        env = make_env(poll_interval_sec=5)
        self.assertLessEqual(env.cfg.get("poll_interval_sec"), 10)
        t0 = env.clock.t
        env.col.tick(t0)
        for i in range(1, 5):
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        # 切窗口：一个轮询周期（5s ≤ 10s）内落库
        env.be.fg = win32.ForegroundInfo(
            pid=200, process_name="WeChat.exe", exe_path=r"C:\Program Files\Tencent\WeChat\WeChat.exe",
            window_title="微信", class_name="WeChatMainWndForPC")
        env.clock.t = t0 + 25
        env.col.tick(env.clock.t)
        evs = rows(env.st.conn, "SELECT app_name, process_name, window_title, start_ts, end_ts, duration_sec, category FROM usage_events ORDER BY id")
        self.assertEqual(len(evs), 2)
        self.assertEqual(evs[0][:3], ("Visual Studio Code", "Code.exe", "main.py - VS Code"))
        self.assertEqual(evs[0][3:6], (t0, t0 + 25, 25))  # 旧会话收尾
        self.assertEqual(evs[1][:3], ("微信", "WeChat.exe", "微信"))  # 新会话立即入库
        self.assertEqual(evs[1][3], t0 + 25)
        self.assertEqual(evs[1][6], "communication")

        # 「来时路」自身窗口在前台：照常记录（供左下角「来时路自身」时长），
        # 但固定身份为「来时路」，所有统计 / 排行榜 / 最近记录都排除
        from laishilu.dashboard_ui import build_dashboard_data
        env2 = make_env()
        env2.be.fg = win32.ForegroundInfo(
            pid=os.getpid(), process_name="来时路.exe", exe_path=r"C:\Apps\来时路.exe",
            window_title="来时路", class_name="LaishiluDashboardWnd")
        env2.be.procs = [(os.getpid(), "来时路.exe", r"C:\Apps\来时路.exe")]  # 自身进程不记后台开启
        t1 = env2.clock.t
        env2.col.tick(t1)
        for i in range(1, 5):
            env2.clock.t = t1 + i * 5
            env2.col.tick(env2.clock.t)
        env2.col.stop(env2.clock.t)
        ev = rows(env2.st.conn, "SELECT app_name, process_name, start_ts, end_ts, duration_sec, category FROM usage_events")
        self.assertEqual(ev, [("来时路", "来时路.exe", t1, t1 + 20, 20, "other")])
        got = build_dashboard_data(env2.st.conn, t1 - 3600, t1 + 3600)
        self.assertEqual(got["self_usage"]["active_sec"], 20)
        self.assertEqual(got["self_usage"]["sessions"], 1)
        self.assertEqual(got["kpis"]["active_sec"], 0)
        self.assertNotIn("来时路", [a["app_name"] for a in got["top_apps"]])
        self.assertEqual(got["recent"], [])

    # ---------------------------------------------------------- FR-04
    def test_fr04_idle_not_active(self):
        env = make_env()
        t0 = env.clock.t
        env.col.tick(t0)
        for i in range(1, 13):  # 活跃 60s
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        # 空闲阈值 300s：5s 步进涨到 300（此前空闲不足阈值，仍算活跃）
        for i in range(1, 61):
            env.clock.t = t0 + 60 + i * 5
            env.be.idle = i * 5.0
            env.col.tick(env.clock.t)
        self.assertTrue(env.col.is_idle)
        # 使用时长只算到真正开始空闲的时刻（t0+60）：活跃 60s，结束时间截到 t0+60，不再把空闲算进会话
        evs = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec, idle_sec FROM usage_events")
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0], (t0, t0 + 60, 60, 0))
        # 但软件仍开着：记一段「挂机」区间（t0+60 起），不算使用、只算开启
        marks = rows(env.st.conn, "SELECT app_name, kind, start_ts, end_ts FROM usage_marks")
        self.assertEqual(marks, [("Visual Studio Code", "idle", t0 + 60, t0 + 360)])
        # 继续空闲 60s：不产生新会话，挂机区间继续延长；进程仍在，不会新建后台区间
        for i in range(12):
            env.clock.t += 5
            env.be.idle += 5
            env.col.tick(env.clock.t)
        self.assertEqual(env.st.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 1)
        marks = rows(env.st.conn, "SELECT kind, start_ts, end_ts FROM usage_marks ORDER BY id")
        self.assertEqual(len(marks), 1)
        self.assertEqual(marks[0][:2], ("idle", t0 + 60))
        self.assertEqual(marks[0][2], t0 + 420)
        # 恢复输入：挂机区间收尾，开新会话并正常计时
        env.be.idle = 0.0
        env.clock.t += 5
        env.col.tick(env.clock.t)
        resume_ts = env.clock.t
        for _ in range(7):  # +35s
            env.clock.t += 5
            env.col.tick(env.clock.t)
        env.col.flush()
        evs = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec, idle_sec FROM usage_events ORDER BY id")
        self.assertEqual(len(evs), 2)
        self.assertEqual(evs[1][0], resume_ts)
        self.assertEqual(evs[1][2], 35)
        self.assertEqual(evs[1][3], 0)
        marks = rows(env.st.conn, "SELECT kind, start_ts, end_ts FROM usage_marks ORDER BY id")
        self.assertEqual(marks, [("idle", t0 + 60, resume_ts)])
        # 开启时长 = 使用 60 + 挂机 365 + 使用 35 = 460；使用时长仍只有 95
        from laishilu.dashboard_ui import build_dashboard_data
        got = build_dashboard_data(env.st.conn, t0 - 3600, t0 + 3600)
        self.assertEqual(got["kpis"]["active_sec"], 95)
        self.assertEqual(got["kpis"]["idle_sec"], 365)
        code = [a for a in got["top_apps"] if a["app_name"] == "Visual Studio Code"][0]
        self.assertEqual((code["active_sec"], code["open_sec"], code["idle_sec"], code["background_sec"]),
                         (95, 460, 365, 0))
        # 最近记录里挂机区间单独成行（kind=idle，带区间时长），不算在使用会话里
        self.assertEqual([r["kind"] for r in got["recent"]], ["active", "idle", "active"])
        self.assertEqual(got["recent"][1]["duration_sec"], 365)
        self.assertEqual(got["recent"][1]["category"], "work",
                         "挂机 / 后台最近记录必须带分类，绘制时不能因缺字段白屏")

        # 后台运行：不在前台但仍在运行的软件 → background 区间，只算开启不算使用；
        # 只给「用户认得」的软件记：① 以前进过前台的软件（微信，历史里有记录）；
        # ② 当前有可见窗口的软件（QQ，pid 300 在可见窗口集合里）；
        # 从没在前台出现过、也没有可见窗口的系统组件 / 后台辅助进程（noisedesktopextension.exe 等）不记
        env2 = make_env(game_scan_interval_sec=10, flush_interval_sec=30)
        old_id = env2.st.create_event("微信", "WeChat.exe", 5200, "微信", b_pre := env2.clock.t - 7200,
                                      "communication")
        env2.st.update_event(old_id, b_pre + 100, 100, 0)
        env2.be.procs = [
            (100, "Code.exe", r"C:\Apps\Code.exe"),
            (200, "WeChat.exe", r"C:\Program Files\Tencent\WeChat\WeChat.exe"),
            (300, "QQ.exe", r"C:\Program Files\Tencent\QQNT\QQ.exe"),
            (400, "noisedesktopextension.exe", r"C:\Program Files\WindowsApps\StoreDesktopExtension\noisedesktopextension.exe"),
            (401, "noisehelper.exe", r"C:\Program Files\Vendor\Helper\noisehelper.exe"),
        ]
        env2.be.visible_pids = {300}
        b0 = env2.clock.t
        env2.col.tick(b0)
        for i in range(1, 7):  # 30s
            env2.clock.t = b0 + i * 5
            env2.col.tick(env2.clock.t)
        env2.col.stop(env2.clock.t)
        evs2 = rows(env2.st.conn, "SELECT app_name, duration_sec FROM usage_events WHERE start_ts >= ?", (b0,))
        self.assertEqual(evs2, [("Visual Studio Code", 30)])
        marks2 = rows(env2.st.conn, "SELECT app_name, kind, start_ts, end_ts FROM usage_marks ORDER BY id")
        self.assertEqual(marks2, [("微信", "background", b0, b0 + 30), ("QQ", "background", b0, b0 + 30)])
        got2 = build_dashboard_data(env2.st.conn, b0 - 3600, b0 + 3600)
        self.assertEqual(got2["kpis"]["active_sec"], 30)
        self.assertEqual(got2["kpis"]["background_sec"], 60)
        self.assertIn("background", [r["kind"] for r in got2["recent"]])
        self.assertTrue(all("category" in r for r in got2["recent"]),
                        "后台最近记录必须提供 category 字段")
        # 微信只有后台开启、没有前台使用 → 不进「软件使用排行」；系统辅助进程不出现在任何地方
        self.assertEqual([a["app_name"] for a in got2["top_apps"]], ["Visual Studio Code"])
        shown = [r["app_name"] for r in got2["recent"]]
        self.assertNotIn("noisedesktopextension.exe", shown)
        self.assertEqual({m[0] for m in marks2}, {"微信", "QQ"})

        # 同一软件的多个进程（米哈游启动器：HYP.exe / HYPHelper.exe / HYSafeMode.exe）合并成一条后台区间，
        # 不重复计时、也不能在最近记录里出现多条重名行；同时记下各进程 exe 路径（辅助进程也能取到图标）
        # 游戏安装目录里的组件（星穹铁道的 ZFGameBrowser.exe）算游戏的一部分：前台 / 后台都不单独记录
        env3 = make_env(game_scan_interval_sec=10, flush_interval_sec=30)
        env3.cat._merge_entries({"HYP.exe": "米哈游启动器", "HYPHelper.exe": "米哈游启动器",
                                 "HYSafeMode.exe": "米哈游启动器"}, source="test", persist=False)
        env3.be.fg = win32.ForegroundInfo(
            pid=600, process_name="explorer.exe", exe_path=r"C:\Windows\explorer.exe",
            window_title="", class_name="Progman")
        env3.be.procs = [
            (600, "explorer.exe", r"C:\Windows\explorer.exe"),
            (610, "HYP.exe", r"F:\miHoYo Launcher\1.20.1.392\HYP.exe"),
            (611, "HYPHelper.exe", r"F:\miHoYo Launcher\1.20.1.392\HYPHelper.exe"),
            (612, "HYSafeMode.exe", r"F:\miHoYo Launcher\1.20.1.392\HYSafeMode.exe"),
            (620, "StarRail.exe", r"F:\Games\Star Rail Game\StarRail.exe"),
            (621, "ZFGameBrowser.exe",
             r"F:\Games\Star Rail Game\StarRail_Data\Plugins\x86_64\ZFGameBrowser.exe"),
        ]
        env3.be.visible_pids = {610, 621}
        c0 = env3.clock.t
        env3.col.tick(c0)
        for i in range(1, 7):  # 30s
            env3.clock.t = c0 + i * 5
            env3.col.tick(env3.clock.t)
        marks3 = rows(env3.st.conn, "SELECT app_name, process_name, kind, start_ts, end_ts "
                                    "FROM usage_marks WHERE kind='background' ORDER BY id")
        # 三个进程 → 一条区间，代表进程取有可见窗口的 HYP.exe
        self.assertEqual(marks3, [("米哈游启动器", "HYP.exe", "background", c0, c0 + 30)])
        # 游戏的辅助组件即使有可见窗口、即使切到前台也不单独记录
        env3.be.fg = win32.ForegroundInfo(
            pid=621, process_name="ZFGameBrowser.exe",
            exe_path=r"F:\Games\Star Rail Game\StarRail_Data\Plugins\x86_64\ZFGameBrowser.exe",
            window_title="", class_name="Chrome_WidgetWin_1")
        for i in range(7, 9):  # +10s 在「前台」
            env3.clock.t = c0 + i * 5
            env3.col.tick(env3.clock.t)
        env3.col.stop(env3.clock.t)
        self.assertEqual(rows(env3.st.conn, "SELECT COUNT(*) FROM usage_events WHERE process_name='ZFGameBrowser.exe'")[0][0], 0)
        self.assertEqual(rows(env3.st.conn, "SELECT COUNT(*) FROM usage_marks WHERE process_name='ZFGameBrowser.exe'")[0][0], 0)
        # 启动器仍只有那一条后台区间（zf 没插进来，也没拆成多条）
        self.assertEqual(rows(env3.st.conn, "SELECT DISTINCT app_name FROM usage_marks"), [("米哈游启动器",)])
        # 辅助进程的 exe 路径已落库：主界面可按进程名取到图标
        paths3 = env3.st.app_paths()
        for nm_i in ("hyp.exe", "hyphelper.exe", "hysafemode.exe"):
            self.assertIn(nm_i, paths3)
        self.assertNotIn("zfgamebrowser.exe", paths3)
        # 后台区间只计一条（30s + 切到游戏组件后的 10s = 40s，不是三个进程叠加的 120s）
        got3 = build_dashboard_data(env3.st.conn, c0 - 3600, c0 + 3600)
        self.assertEqual(got3["kpis"]["background_sec"], 40)
        self.assertEqual(got3["kpis"]["active_sec"], 0)

    # ---------------------------------------------------------- FR-05
    def test_fr05_lock_and_sleep(self):
        env = make_env()
        t0 = env.clock.t
        env.col.tick(t0)
        for i in range(1, 7):  # 活跃 30s
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        # 锁屏 30s：结束会话，不新增
        env.be.locked = True
        for i in range(1, 7):
            env.clock.t = t0 + 30 + i * 5
            env.col.tick(env.clock.t)
        self.assertTrue(env.col.is_locked)
        evs = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events")
        self.assertEqual(len(evs), 1)
        # 锁屏在 t0+35 的 tick 被检测到，会话在检测时刻收尾（误差 ≤ 1 个轮询周期）
        self.assertEqual(evs[0], (t0, t0 + 35, 35))
        # 解锁：开新会话
        env.be.locked = False
        env.clock.t = t0 + 65
        env.col.tick(env.clock.t)
        unlock_ts = env.clock.t
        for i in range(1, 3):  # +10s
            env.clock.t = unlock_ts + i * 5
            env.col.tick(env.clock.t)
        # 睡眠/休眠：时钟跳变 +120s，上一段截到上次 tick，不把睡眠算进活跃
        last_tick = env.clock.t
        env.clock.t = last_tick + 120
        env.col.tick(env.clock.t)
        wake_ts = env.clock.t
        evs = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events ORDER BY id")
        self.assertEqual(len(evs), 3)
        self.assertEqual(evs[1], (unlock_ts, last_tick, last_tick - unlock_ts))
        self.assertEqual(evs[2][0], wake_ts)   # 醒来后开新会话
        self.assertEqual(evs[2][2], 0)

    # ---------------------------------------------------------- FR-06
    def test_fr06_game_identification(self):
        env = make_env(game_scan_interval_sec=10, flush_interval_sec=30)
        be = env.be
        cs2 = win32.ForegroundInfo(
            pid=300, process_name="cs2.exe",
            exe_path=r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe",
            window_title="Counter-Strike 2", class_name="Valve001")
        ys = win32.ForegroundInfo(
            pid=400, process_name="YuanShen.exe", exe_path=r"D:\Genshin Impact\Game\YuanShen.exe",
            window_title="原神", class_name="UnityWndClass")
        note = win32.ForegroundInfo(
            pid=500, process_name="notepad.exe", exe_path=r"C:\Windows\System32\notepad.exe",
            window_title="无标题 - 记事本", class_name="Notepad")
        be.procs = [(300, "cs2.exe", cs2.exe_path), (400, "YuanShen.exe", ys.exe_path),
                    (500, "notepad.exe", note.exe_path)]
        be.fg = cs2
        t0 = env.clock.t
        env.col.tick(t0)
        for i in range(1, 7):  # cs2 前台 30s
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        be.fg = note
        for i in range(7, 12):  # notepad 前台 25s（到 t0+60）
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        # 游戏进程退出 -> 下一次扫描（t0+60）收尾
        be.procs = [(500, "notepad.exe", note.exe_path)]
        env.col.tick(t0 + 60)
        env.col.stop(t0 + 65)
        evs = rows(env.st.conn, "SELECT app_name, process_name, start_ts, end_ts, duration_sec, category, game_name FROM usage_events ORDER BY id")
        self.assertEqual(evs[0][0], "Counter-Strike 2")
        self.assertEqual(evs[0][4], 35)  # 切换在 t0+35 的 tick 被检测到
        self.assertEqual(evs[0][5], "game")
        self.assertEqual(evs[0][6], "Counter-Strike 2")
        self.assertEqual(evs[1][0], "记事本")
        self.assertEqual(evs[1][5], "other")
        self.assertEqual(evs[1][4], 30)  # t0+35 -> t0+65
        runs = rows(env.st.conn, "SELECT process_name, game_name, platform, start_ts, end_ts, running_sec, foreground_sec FROM game_runs ORDER BY process_name")
        by_name = {r[0]: r for r in runs}
        self.assertEqual(set(by_name), {"cs2.exe", "YuanShen.exe"})
        self.assertEqual(by_name["cs2.exe"][2], "Steam")
        # 游戏前台与使用会话统一口径：cs2 会话 35s（t0→t0+35），运行记录前台也是 35s，总运行 60s
        self.assertEqual(by_name["cs2.exe"][3:7], (t0, t0 + 60, 60, 35))
        self.assertEqual(by_name["YuanShen.exe"][2], "独立")
        self.assertEqual(by_name["YuanShen.exe"][3:7], (t0, t0 + 60, 60, 0))  # 纯后台运行
        # 数据一致性：game_runs 前台 == usage_events 游戏会话之和；前台+后台 == 总运行
        rep_g = report.build_report_data(env.st.conn, t0 - 3600, t0 + 3600)
        cs2_rep = next(g for g in rep_g["games"] if g["game_name"] == "Counter-Strike 2")
        self.assertEqual(cs2_rep["foreground_sec"], 35)
        self.assertEqual(cs2_rep["foreground_sec"] + cs2_rep["background_sec"], cs2_rep["running_sec"])
        self.assertEqual(cs2_rep["running_sec"], 60)
        # 自定义 games.json + 启动器不算游戏
        env.cfg.games_path.write_text(json.dumps({"MyGame.exe": {"name": "我的自定义游戏", "platform": "Steam"}}, ensure_ascii=False), encoding="utf-8")
        cat = Catalog(env.cfg, scan_platforms=False)
        self.assertEqual(cat.resolve_game("MyGame.exe", r"E:\Games\MyGame.exe"), ("我的自定义游戏", "Steam"))
        self.assertIsNone(cat.resolve_game("steam.exe", r"D:\Steam\steam.exe"))
        r = cat.resolve("cs2.exe", cs2.exe_path, "Counter-Strike 2", "Valve001")
        self.assertEqual((r.category, r.game_name, r.platform, r.track), ("game", "Counter-Strike 2", "Steam", True))

    # ---------------------------------------------------------- FR-07
    def test_fr07_daily_backup(self):
        env = make_env(backup_retention=14, backup_gzip=True)
        seed.seed_sample(env.st.conn)
        env.st.conn.commit()
        now = local_ts(2026, 3, 2, 12, 0)
        b1 = env.st.daily_backup(now)
        self.assertIsNotNone(b1)
        self.assertTrue(b1.exists() and b1.name.endswith(".db.gz"))
        self.assertIsNone(env.st.daily_backup(now + 3600))  # 当天第二次跳过
        # 恢复验证：解压后行数与内容一致
        raw = gzip.open(b1, "rb").read()
        restore = Path(env.dir) / "restore.db"
        restore.write_bytes(raw)
        rc = sqlite3.connect(restore)
        self.assertEqual(rc.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 6)
        self.assertEqual(rc.execute("SELECT SUM(duration_sec) FROM usage_events").fetchone()[0], 14400)
        self.assertEqual(rc.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        rc.close()
        # 轮转：连续 20 天，只保留最近 14 份
        for i in range(1, 20):
            env.st.daily_backup(now + i * 86400, force=True)
        backups = env.st.list_backups()
        self.assertEqual(len(backups), 14)
        self.assertEqual(backups[0].name, "usage-2026-03-08.db.gz")
        self.assertEqual(backups[-1].name, "usage-2026-03-21.db.gz")
        self.assertEqual([p for p in Path(env.cfg.backups_dir).glob(".tmp-*")], [])

    # ---------------------------------------------------------- FR-08
    def test_fr08_annual_archive(self):
        env = make_env()
        seed.seed_sample(env.st.conn)
        env.st.conn.commit()
        now = local_ts(2027, 1, 1, 0, 4)
        arc = env.st.annual_archive(2026, now=now)
        self.assertIsNotNone(arc)
        self.assertEqual(arc.name, "usage_2026.db")
        self.assertTrue(arc.exists())
        self.assertFalse(bool(os.stat(arc).st_mode & stat.S_IWRITE))  # 只读
        rc = sqlite3.connect(f"file:{arc.as_posix()}?mode=ro", uri=True)
        self.assertEqual(rc.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 6)
        self.assertEqual(rc.execute("SELECT COUNT(*) FROM game_runs").fetchone()[0], 2)
        self.assertEqual(rc.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        rc.close()
        mtime = arc.stat().st_mtime_ns
        arc2 = env.st.annual_archive(2026, now=now + 999)  # 已存在：不覆盖
        self.assertEqual(arc2, arc)
        self.assertEqual(arc.stat().st_mtime_ns, mtime)
        self.assertEqual(env.st.get_meta("archived_year_2026"), str(arc))
        self.assertEqual(env.st.conn.execute("SELECT COUNT(*) FROM sync_log WHERE kind='archive'").fetchone()[0], 1)
        # 主库不受影响，仍可写
        eid = env.st.create_event("微信", "WeChat.exe", 1, "微信", now + 10, "communication")
        env.st.update_event(eid, now + 20, 10, 0)
        self.assertEqual(env.st.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 7)

    # ---------------------------------------------------------- FR-09
    def test_fr09_scheduler_year_end(self):
        env = make_env()
        seed.seed_sample(env.st.conn)
        # 12/31 当天的一条记录：预览版不应包含，完整版应包含
        eid = env.st.create_event("Google Chrome", "chrome.exe", 1, "年终盘点",
                                  local_ts(2026, 12, 31, 10, 0), "browsing")
        env.st.update_event(eid, local_ts(2026, 12, 31, 11, 0), 3600, 0)
        env.st.conn.commit()
        sch = Scheduler(env.cfg, env.clock, env.st)
        reports_dir, archive_dir = Path(env.cfg.reports_dir), Path(env.cfg.archive_dir)

        # 年中：不生成报告
        self.assertEqual([p.name for p in reports_dir.glob("*.html")], [])
        sch.tick(local_ts(2026, 6, 1, 12, 0), force=True)
        self.assertEqual([p.name for p in reports_dir.glob("*.html")], [])
        self.assertEqual(env.st.get_meta("last_seen_year"), "2026")

        # 12/31 00:00 -> 预览版（截至 12/30）
        a = sch.tick(local_ts(2026, 12, 31, 0, 0), force=True)
        self.assertIn(f"report_preview:{preview_filename(2026)}", a)
        preview = reports_dir / preview_filename(2026)
        self.assertTrue(preview.exists())
        self.assertFalse((reports_dir / final_filename(2026)).exists())
        self.assertEqual(list(archive_dir.glob("*.db")), [])
        p_html = preview.read_text(encoding="utf-8")
        self.assertIn("截至 12-30", p_html)
        self.assertIn("4 小时 0 分钟", p_html)      # 只含 1/1–12/30 的 4 小时
        self.assertNotIn("5 小时 0 分钟", p_html)

        # 12/31 12:00 -> 不重复生成
        self.assertEqual(sch.tick(local_ts(2026, 12, 31, 12, 0), force=True), [])

        # 1/1 00:04 -> 跨年归档已生成，完整版还没到点
        a = sch.tick(local_ts(2027, 1, 1, 0, 4), force=True)
        self.assertIn("archive:usage_2026.db", a)
        self.assertTrue((archive_dir / "usage_2026.db").exists())
        self.assertFalse((reports_dir / final_filename(2026)).exists())

        # 1/1 00:05 -> 完整版（含 12/31）
        a = sch.tick(local_ts(2027, 1, 1, 0, 5), force=True)
        self.assertIn(f"report_final:{final_filename(2026)}", a)
        final = reports_dir / final_filename(2026)
        self.assertTrue(final.exists())
        f_html = final.read_text(encoding="utf-8")
        self.assertIn("5 小时 0 分钟", f_html)
        self.assertNotIn("截至 12-30", f_html)

        # 绝不覆盖已有年度报告
        final.write_text("KEEP-ME", encoding="utf-8")
        sch.tick(local_ts(2027, 1, 2, 9, 0), force=True)
        self.assertEqual(final.read_text(encoding="utf-8"), "KEEP-ME")

        # 补生成：跨年时关机，3 月才开机
        env2 = make_env()
        seed.seed_sample(env2.st.conn)
        env2.st.conn.commit()
        env2.st.set_meta("last_seen_year", "2026")
        sch2 = Scheduler(env2.cfg, env2.clock, env2.st)
        a = sch2.tick(local_ts(2027, 3, 15, 10, 0), force=True)
        self.assertIn("archive:usage_2026.db", a)
        self.assertIn(f"report_preview:{preview_filename(2026)}", a)
        self.assertIn(f"report_final:{final_filename(2026)}", a)
        self.assertTrue((Path(env2.cfg.archive_dir) / "usage_2026.db").exists())
        self.assertTrue((Path(env2.cfg.reports_dir) / preview_filename(2026)).exists())
        self.assertTrue((Path(env2.cfg.reports_dir) / final_filename(2026)).exists())

    # ---------------------------------------------------------- FR-10
    def test_fr10_report_aggregation(self):
        env = make_env()
        seed.seed_sample(env.st.conn)
        env.st.conn.commit()
        start, end = local_ts(2026, 1, 1), local_ts(2027, 1, 1)
        data = report.build_report_data(env.st.conn, start, end)
        exp = expected_from_events(seed.SAMPLE_EVENTS, start, end)
        k = data["kpis"]
        for key in ("active_sec", "idle_sec", "sessions", "app_count", "game_count", "game_sec", "active_days"):
            self.assertEqual(k[key], exp[key], key)
        self.assertEqual(data["monthly"], exp["monthly"])
        self.assertEqual(data["hourly"], exp["hourly"])
        self.assertEqual(data["weekday"], exp["weekday"])
        self.assertEqual([a["app_name"] for a in data["top_apps"]],
                         ["Visual Studio Code", "Google Chrome", "微信", "MysteryTool.exe"])
        self.assertEqual({c["category"]: c["active_sec"] for c in data["categories"]},
                         {"game": 7500, "work": 3000, "browsing": 2400, "communication": 900, "other": 600})
        games = {g["game_name"]: g for g in data["games"]}
        self.assertEqual((games["Counter-Strike 2"]["foreground_sec"], games["Counter-Strike 2"]["background_sec"],
                          games["Counter-Strike 2"]["platform"]), (4800, 600, "Steam"))
        self.assertEqual((games["原神"]["foreground_sec"], games["原神"]["background_sec"],
                          games["原神"]["platform"]), (2700, 1500, "独立"))
        self.assertEqual(data["unknown"][0]["process_name"], "MysteryTool.exe")

        out1 = report.generate_report(env.st.conn, 2026, start, end, Path(env.cfg.reports_dir) / "年度总结_2026.html",
                                      generated_ts=local_ts(2027, 1, 1, 0, 5),
                                      clock_info={"source": "ntp:ntp.aliyun.com", "offset_sec": 0.42})
        html = out1.read_text(encoding="utf-8")
        for needle in ("2026 年度电脑使用报告", "Visual Studio Code", "Counter-Strike 2", "Steam",
                       "MysteryTool.exe", "原神", "4 小时 0 分钟", "ntp:ntp.aliyun.com"):
            self.assertIn(needle, html, needle)
        self.assertNotIn("http://", html)   # 单文件、无外链
        self.assertNotIn("https://", html)
        self.assertNotIn("<script", html)
        # 不覆盖：第二次另存
        out2 = report.generate_report(env.st.conn, 2026, start, end, out1, generated_ts=local_ts(2027, 1, 1, 0, 6))
        self.assertNotEqual(out1, out2)
        self.assertIn("_重生成_", out2.name)
        self.assertNotIn("_重生成_", out1.name)
        self.assertTrue(out1.exists() and out2.exists())

    # ---------------------------------------------------------- FR-11
    def test_fr11_tray_and_pause(self):
        env = make_env(idle_threshold_sec=300)
        app = LaishiluApp(env.cfg, backend=env.be)
        try:
            app.collector.tick()
            n1 = app.storage.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
            self.assertEqual(n1, 1)
            app.pause()
            self.assertTrue(app.is_paused)
            self.assertEqual(app.storage.get_meta("paused"), "1")
            app.collector.tick()
            self.assertEqual(app.storage.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 1)  # 暂停期间不落库
            app.resume()
            self.assertFalse(app.is_paused)
            self.assertEqual(app.storage.get_meta("paused"), "0")
            app.collector.tick()
            self.assertEqual(app.storage.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 2)  # 恢复后继续记录
            # 打开报告：指向最新报告
            fake_report = Path(env.cfg.reports_dir) / "年度总结_2026.html"
            fake_report.write_text("<html>demo</html>", encoding="utf-8")
            opened = []
            orig_startfile = getattr(os, "startfile", None)
            os.startfile = lambda p: opened.append(str(p))  # type: ignore[attr-defined]
            try:
                got = app.open_report()
                self.assertEqual(got, fake_report)
                self.assertEqual(opened, [str(fake_report)])
                app.open_data_dir()
                self.assertEqual(opened[-1], str(env.cfg.data_dir))
            finally:
                if orig_startfile is not None:
                    os.startfile = orig_startfile  # type: ignore[attr-defined]
        finally:
            app.shutdown()

        # 托盘：真实创建隐藏窗口 + 托盘图标，投递菜单命令验证动作路由
        from laishilu.tray import (ID_EXIT, ID_OPEN_DIR, ID_OPEN_REPORT, ID_PAUSE, ID_SETTINGS,
                                   ID_SHOW_DASHBOARD, TRAY_CLASS_NAME, WM_COMMAND, WM_LBUTTONUP,
                                   WM_TRAYICON, TrayApp, activate_existing, user32)

        class FakeController:
            def __init__(self):
                self.is_paused = False
                self.calls: list[str] = []

            def open_dashboard(self):
                self.calls.append("open_dashboard")

            def pause(self):
                self.calls.append("pause"); self.is_paused = True

            def resume(self):
                self.calls.append("resume"); self.is_paused = False

            def open_report(self):
                self.calls.append("open_report")

            def open_data_dir(self):
                self.calls.append("open_dir")

            def open_settings(self):
                self.calls.append("open_settings")

            def shutdown(self):
                self.calls.append("shutdown")

        ctl = FakeController()
        tray = TrayApp(ctl)
        th = threading.Thread(target=tray.run, daemon=True)
        th.start()
        for _ in range(80):
            if tray.hwnd and (tray._icon_added or tray._icon_retry_timer):
                break
            time.sleep(0.05)
        self.assertTrue(tray.hwnd, "托盘窗口创建失败")
        # 某些无 Explorer 的自动化桌面会拒绝 NIM_ADD。此时仍应确认失败被
        # 转成消息循环定时重试，而不是阻塞或让托盘线程退出。
        if not tray._icon_added:
            self.assertTrue(tray._icon_retry_timer, "托盘图标失败后应安排非阻塞重试")
        # 再次启动 exe → activate_existing 通知已在运行的实例打开主界面（有真实实例占用窗口类时跳过）
        if user32.FindWindowW(TRAY_CLASS_NAME, None) == tray.hwnd:
            self.assertTrue(activate_existing())
            time.sleep(0.15)
            self.assertEqual(ctl.calls, ["open_dashboard"])
            ctl.calls.clear()
        # 托盘图标左键单击 → 打开主界面（不是直接开报告）
        user32.PostMessageW(tray.hwnd, WM_TRAYICON, 0, WM_LBUTTONUP)
        time.sleep(0.15)
        self.assertEqual(ctl.calls, ["open_dashboard"])
        ctl.calls.clear()
        for cmd in (ID_SHOW_DASHBOARD, ID_PAUSE, ID_PAUSE, ID_OPEN_REPORT, ID_OPEN_DIR, ID_SETTINGS, ID_EXIT):
            user32.PostMessageW(tray.hwnd, WM_COMMAND, cmd, 0)
            time.sleep(0.15)
        th.join(timeout=3)
        self.assertFalse(th.is_alive(), "托盘消息循环未退出")
        self.assertEqual(ctl.calls, ["open_dashboard", "pause", "resume", "open_report", "open_dir",
                                     "open_settings", "shutdown"])


    # ---------------------------------------------------------- FR-14
    def test_fr14_autostart_prompt_and_settings(self):
        from laishilu import settings_ui
        from laishilu.settings_ui import HINT_OFF, HINT_ON, user32

        # 1) 不再全自动注册；首次启动只询问一次，且默认按钮为「否」
        app_src = (ROOT / "laishilu" / "app.py").read_text(encoding="utf-8")
        self.assertIn("maybe_prompt_autostart", app_src)
        self.assertNotIn("ensure_installed", app_src)
        ui_src = (ROOT / "laishilu" / "settings_ui.py").read_text(encoding="utf-8")
        self.assertIn("MB_YESNO", ui_src)
        self.assertIn("MB_DEFBUTTON2", ui_src)

        # 2) 首次询问：选「是」→ 注册；不重复询问
        env = make_env()
        backend: dict = {}
        asked: list[str] = []
        orig_prompt, orig_build = settings_ui.prompt_autostart, settings_ui.build_command
        settings_ui.prompt_autostart = lambda: (asked.append("ask") or True)
        settings_ui.build_command = lambda *a, **k: '"C:/fake/来时路.exe"'
        try:
            auto = Autostart(backend=backend)
            self.assertTrue(settings_ui.maybe_prompt_autostart(env.st, autostart=auto))
            self.assertEqual(asked, ["ask"])
            self.assertEqual(backend.get("Laishilu"), '"C:/fake/来时路.exe"')
            self.assertEqual(env.st.get_meta("autostart_prompted"), "1")
            self.assertIsNone(settings_ui.maybe_prompt_autostart(env.st, autostart=auto))
            self.assertEqual(asked, ["ask"], "已询问过不应再次弹窗")

            # 3) 首次询问：选「否」→ 不注册（并且清掉任何旧项）
            env2 = make_env()
            backend2: dict = {"Laishilu": "old"}
            settings_ui.prompt_autostart = lambda: False
            self.assertFalse(settings_ui.maybe_prompt_autostart(env2.st, autostart=Autostart(backend=backend2)))
            self.assertNotIn("Laishilu", backend2)
            self.assertEqual(env2.st.get_meta("autostart_prompted"), "1")

            # 4) 设置页整合在主界面窗口内（不单独开窗口）：点「设置」切入、右上角返回、开关立即生效
            from laishilu.dashboard_ui import DashboardWindow
            backend3: dict = {}

            class Ctl:
                is_paused = False
                collector = None

                def open_report(self):
                    pass

                def open_data_dir(self):
                    pass

            win = DashboardWindow(Ctl(), env2.st, now_fn=env2.clock.now, config=env2.cfg,
                                  autostart=Autostart(backend=backend3))
            th, tid = open_dashboard_in_thread(win)
            try:
                hwnd = win.hwnd
                self.assertTrue(hwnd, "主界面窗口创建失败")
                self.assertEqual(win.view, "dashboard")
                self.assertTrue(click_dashboard_action(win, hwnd, "settings",
                                                       wait=lambda: win.view == "settings"))
                for _ in range(80):
                    if win.settings_texts:
                        break
                    time.sleep(0.05)
                # 仍是同一个主界面窗口（不是新开窗口）
                self.assertFalse(user32.FindWindowW("LaishiluSettingsWnd", None))
                self.assertEqual(win.settings_texts["autostart_hint"], HINT_OFF)
                self.assertEqual(win._autostart_checked, False)
                # 勾选 → 立即注册开机自启并切换提示
                self.assertTrue(click_dashboard_action(
                    win, hwnd, "autostart",
                    wait=lambda: win._autostart_checked and backend3.get("Laishilu") == '"C:/fake/来时路.exe"'))
                for _ in range(80):
                    if win.settings_texts.get("autostart_hint") == HINT_ON:
                        break
                    time.sleep(0.05)
                self.assertEqual(win.settings_texts["autostart_hint"], HINT_ON)
                self.assertEqual(backend3.get("Laishilu"), '"C:/fake/来时路.exe"')
                self.assertEqual(env2.st.get_meta("autostart_prompted"), "1")
                # 取消勾选 → 移除开机自启并切回提示
                self.assertTrue(click_dashboard_action(
                    win, hwnd, "autostart",
                    wait=lambda: (not win._autostart_checked) and "Laishilu" not in backend3))
                for _ in range(80):
                    if win.settings_texts.get("autostart_hint") == HINT_OFF:
                        break
                    time.sleep(0.05)
                self.assertEqual(win.settings_texts["autostart_hint"], HINT_OFF)
                # 右上角「返回主页面」→ 回到数据页
                self.assertTrue(click_dashboard_action(win, hwnd, "back",
                                                       wait=lambda: win.view == "dashboard"))
            finally:
                close_dashboard_in_thread(win, th, tid)
        finally:
            settings_ui.prompt_autostart, settings_ui.build_command = orig_prompt, orig_build

    # ---------------------------------------------------------- FR-15
    def test_fr15_dashboard_window(self):
        import ctypes.wintypes as wt
        from laishilu.dashboard_ui import (DEFAULT_H, DEFAULT_W, MIN_H, MIN_W, DashboardWindow,
                                           build_dashboard_data, compute_layout, fmt_short,
                                           range_bounds, user32 as u32)
        u32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
        u32.GetWindowTextW.restype = ctypes.c_int
        u32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
        u32.GetWindowLongW.restype = ctypes.c_long
        u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
        u32.GetWindowRect.restype = wt.BOOL
        u32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wt.BOOL]
        u32.MoveWindow.restype = wt.BOOL

        # 1) 时间范围边界（本地时区）
        now = local_ts(2026, 12, 17, 23, 3, 0)  # 周四
        self.assertEqual(range_bounds("today", now), (local_ts(2026, 12, 17), local_ts(2026, 12, 18)))
        self.assertEqual(range_bounds("week", now), (local_ts(2026, 12, 14), local_ts(2026, 12, 21)))
        self.assertEqual(range_bounds("month", now), (local_ts(2026, 12, 1), local_ts(2027, 1, 1)))
        self.assertEqual(range_bounds("year", now), (local_ts(2026, 1, 1), local_ts(2027, 1, 1)))
        self.assertEqual(fmt_short(0), "0 秒")
        self.assertEqual(fmt_short(40), "40 秒")
        self.assertEqual(fmt_short(60), "1 分钟")
        self.assertEqual(fmt_short(3600), "1 小时")
        self.assertEqual(fmt_short(3 * 3600 + 20 * 60), "3 小时 20 分")

        # 2) 数据聚合与年度报告一致，最近记录按时间倒序截断
        env = make_env()
        seed.seed_sample(env.st.conn)
        # 混入一条「来时路」自身的记录：不应进入任何统计 / 排行榜 / 最近记录，只在角落单独统计
        env.st.conn.execute(
            "INSERT INTO usage_events(app_name, process_name, pid, window_title, start_ts, end_ts, "
            "duration_sec, idle_sec, category, game_name) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("来时路 - 电脑使用习惯记录与年度总结", "来时路.exe", 1, "来时路",
             local_ts(2026, 12, 17, 22, 0, 0), local_ts(2026, 12, 17, 22, 5, 0), 300, 0, "other", None))
        env.st.conn.commit()
        start, end = range_bounds("year", env.clock.t)
        got = build_dashboard_data(env.st.conn, start, end, recent_limit=4)
        exp = report.build_report_data(env.st.conn, start, end)
        self.assertEqual(got["kpis"], exp["kpis"])
        self.assertEqual(got["top_apps"], exp["top_apps"])
        self.assertEqual(got["categories"], exp["categories"])
        self.assertEqual(got["hourly"], exp["hourly"])
        exp_recent = rows(env.st.conn,
                          "SELECT app_name, start_ts FROM usage_events WHERE start_ts >= ? AND start_ts < ? "
                          "AND app_name NOT LIKE '来时路%' "
                          "ORDER BY start_ts DESC, id DESC LIMIT 4", (start, end))
        self.assertEqual([(r["app_name"], r["start_ts"]) for r in got["recent"]], exp_recent)
        self.assertEqual(len(got["recent"]), 4)
        # 自身被排除：不在软件排行 / 最近记录 / 分类统计里，只在 self_usage 里单独给出
        self.assertNotIn("来时路", [a["app_name"] for a in got["top_apps"]])
        self.assertNotIn("来时路", [r["app_name"] for r in got["recent"]])
        self.assertEqual(got["self_usage"]["active_sec"], 300)
        self.assertEqual(got["self_usage"]["sessions"], 1)
        self.assertEqual(sum(c["active_sec"] for c in got["categories"]),
                         got["kpis"]["active_sec"])
        # 独立游戏排行榜：只含游戏、按前台时长降序，不混进软件排行
        self.assertEqual([g["game_name"] for g in got["games"]], ["Counter-Strike 2", "原神"])
        self.assertEqual(got["games"][0]["foreground_sec"], 4800)
        self.assertNotIn("Counter-Strike 2", [a["app_name"] for a in got["top_apps"]])

        # 2.5) 自适应布局：宽屏两行 / 紧凑三行，卡片都在客户区内且互不重叠
        def _overlap(a, b):
            return (a[0] < b[0] + b[2] and b[0] < a[0] + a[2]
                    and a[1] < b[1] + b[3] and b[1] < a[1] + a[3])

        keys = ("apps", "games", "categories", "hourly", "recent")
        for (lw, lh), wide in (((DEFAULT_W, DEFAULT_H), True), ((MIN_W, MIN_H), False),
                               ((1800, 1000), True)):
            lay = compute_layout(lw, lh)
            self.assertEqual(lay["wide"], wide, f"{lw}x{lh}")
            rects = [lay[k] for k in keys] + list(lay["kpis"])
            for (x, y, rw, rh) in rects:
                self.assertGreaterEqual(x, -0.01)
                self.assertGreaterEqual(y, -0.01)
                self.assertLessEqual(x + rw, lw + 0.01, f"{lw}x{lh} 超出右边界")
                self.assertLessEqual(y + rh, lh + 0.01, f"{lw}x{lh} 超出下边界")
                self.assertGreater(rw, 40)
                self.assertGreater(rh, 80)
            for i in range(len(rects)):
                for j in range(i + 1, len(rects)):
                    self.assertFalse(_overlap(rects[i], rects[j]), f"卡片重叠 {lw}x{lh}: {i},{j}")
        lay_w = compute_layout(DEFAULT_W, DEFAULT_H)
        lay_c = compute_layout(MIN_W, MIN_H)
        # 宽屏：软件排行与游戏排行并排（同 y、左软件右游戏）；紧凑：最近记录通栏
        self.assertAlmostEqual(lay_w["apps"][1], lay_w["games"][1])
        self.assertLess(lay_w["apps"][0], lay_w["games"][0])
        self.assertAlmostEqual(lay_c["recent"][2], MIN_W - 48)
        self.assertLess(lay_c["apps"][3], lay_w["apps"][3])
        # 超大窗口内容区限宽并居中
        lay_big = compute_layout(2560, 1369)
        self.assertLessEqual(lay_big["content_w"], 1440 + 0.01)
        self.assertGreater(lay_big["x0"], 100)

        # 2.6) 名额：软件 / 游戏榜各 15，最近记录 50；完全重复的最近记录合并；重命名加入识别名单并回填历史
        from laishilu.dashboard_ui import RECENT_LIMIT, TOP_APPS as TOP_N
        self.assertEqual(RECENT_LIMIT, 50)
        self.assertEqual(TOP_N, 15)
        envd = make_env()
        dbase = envd.clock.t - 100000
        ev_sql = ("INSERT INTO usage_events(app_name, process_name, pid, window_title, start_ts, end_ts, "
                  "duration_sec, idle_sec, category, game_name) VALUES (?,?,?,?,?,?,?,?,?,?)")
        for i in range(20):
            app = f"App{i:02d}.exe"
            envd.st.conn.execute(ev_sql, (app, app, 1000 + i, "", dbase + i * 100, dbase + i * 100 + 50,
                                          50, 0, "other", None))
        for i in range(60):
            app = f"Recent{i:02d}.exe"
            envd.st.conn.execute(ev_sql, (app, app, 2000 + i, "", dbase + i * 100 + 10,
                                          dbase + i * 100 + 40, 30, 0, "other", None))
        dup_t = envd.clock.t - 500
        for _ in range(2):   # 完全重复：同软件、同类型、同起止时间
            envd.st.conn.execute(ev_sql, ("DupApp.exe", "DupApp.exe", 3000, "", dup_t, dup_t + 30,
                                          30, 0, "other", None))
        envd.st.conn.execute(ev_sql, ("DupOther.exe", "DupOther.exe", 3001, "", dup_t, dup_t + 30,
                                      30, 0, "other", None))
        envd.st.conn.commit()
        dstart, dend = range_bounds("year", envd.clock.t)
        dd = build_dashboard_data(envd.st.conn, dstart, dend)
        self.assertEqual(len(dd["top_apps"]), 15, "软件使用排行最多 15 条")
        self.assertEqual(len(dd["recent"]), 50, "最近记录最多 50 条")
        rkeys = [(r["app_name"], r["kind"], r["start_ts"], r["end_ts"]) for r in dd["recent"]]
        self.assertEqual(len(rkeys), len(set(rkeys)), "最近记录不应含完全重复的条目")
        self.assertEqual(sum(1 for r in dd["recent"] if r["app_name"] == "DupApp.exe"), 1)
        self.assertEqual(sum(1 for r in dd["recent"] if r["app_name"] == "DupOther.exe"), 1)

        # 重命名：星布谷地（PetitPlanet.exe）标为游戏 → 自定义识别条目 + 历史事件 / 标记回填 + 后续采集识别为游戏
        envr = make_env()
        p_path = r"F:\miHoYo Launcher\games\PetitPlanet Game\PetitPlanet.exe"
        p0 = envr.clock.t - 300
        envr.st.conn.execute(ev_sql, ("petitplanet.exe", "PetitPlanet.exe", 4321, "", p0, p0 + 40,
                                      40, 0, "other", None))
        envr.st.conn.execute(
            "INSERT INTO usage_marks(app_name, process_name, pid, start_ts, end_ts, kind, category, game_name) "
            "VALUES (?,?,?,?,?,?,?,?)",
            ("petitplanet.exe", "PetitPlanet.exe", 4321, p0 + 60, p0 + 120, "background", "other", None))
        envr.st.conn.commit()
        envr.cat.set_custom_entry("PetitPlanet.exe", "星布谷地", True)
        envr.st.reclassify_process("PetitPlanet.exe", "星布谷地", True)
        r_game = envr.cat.resolve("PetitPlanet.exe", p_path)
        self.assertEqual((r_game.app_name, r_game.category, r_game.game_name),
                         ("星布谷地", "game", "星布谷地"))
        self.assertTrue(r_game.track)
        cent = envr.st.conn.execute(
            "SELECT app_name, category, game_name, source FROM catalog_entries "
            "WHERE process_name='petitplanet.exe'").fetchone()
        self.assertEqual(tuple(cent), ("星布谷地", "game", "星布谷地", "user"))
        self.assertEqual(tuple(envr.st.conn.execute(
            "SELECT app_name, category, game_name FROM usage_events WHERE process_name='PetitPlanet.exe'").fetchone()),
            ("星布谷地", "game", "星布谷地"))
        self.assertEqual(tuple(envr.st.conn.execute(
            "SELECT app_name, category, game_name FROM usage_marks WHERE process_name='PetitPlanet.exe'").fetchone()),
            ("星布谷地", "game", "星布谷地"))
        rstart, rend = range_bounds("year", envr.clock.t)
        dr = build_dashboard_data(envr.st.conn, rstart, rend)
        self.assertIn("星布谷地", [g["game_name"] for g in dr["games"]], "重命名后应进入游戏排行榜")
        self.assertNotIn("petitplanet.exe", [a["app_name"] for a in dr["top_apps"]], "不再算作软件")
        self.assertEqual(dr["recent"][0]["app_name"], "星布谷地")
        # 后续前台采集直接识别为游戏并写入 game_runs
        envr.be.fg = win32.ForegroundInfo(pid=4321, process_name="PetitPlanet.exe", exe_path=p_path,
                                          window_title="星布谷地", class_name="UnityWndClass")
        envr.be.procs = [(4321, "PetitPlanet.exe", p_path)]
        envr.col.tick(envr.clock.t)
        self.assertEqual(rows(envr.st.conn, "SELECT game_name, process_name FROM game_runs"),
                         [("星布谷地", "PetitPlanet.exe")])
        envr.col.stop(envr.clock.t)
        # 重命名为软件：只改显示名与分类，历史记录回填，不进游戏榜
        envr.st.conn.execute(ev_sql, ("mystery.exe", "Mystery.exe", 5555, "", p0, p0 + 20,
                                      20, 0, "other", None))
        envr.st.conn.commit()
        envr.cat.set_custom_entry("Mystery.exe", "我的小工具", False, category="work")
        envr.st.reclassify_process("Mystery.exe", "我的小工具", False, category="work")
        r_app = envr.cat.resolve("Mystery.exe", r"D:\Tools\Mystery.exe")
        self.assertEqual((r_app.app_name, r_app.category, r_app.game_name), ("我的小工具", "work", None))
        dr2 = build_dashboard_data(envr.st.conn, rstart, rend)
        self.assertIn("我的小工具", [a["app_name"] for a in dr2["top_apps"]])

        # 分类标签：WorkBuddy 与 PS / AI 等归「生产力」(work)；重命名可新建自定义标签并保存、跨次可见
        self.assertEqual(CATEGORIES.get("work"), "生产力")
        r_wb = envr.cat.resolve("WorkBuddy-app.exe", r"C:\Program Files\WorkBuddy\WorkBuddy-app.exe")
        self.assertEqual((r_wb.app_name, r_wb.category), ("WorkBuddy", "work"))
        r_ps = envr.cat.resolve("Photoshop.exe", r"C:\Program Files\Adobe\Photoshop\Photoshop.exe")
        r_ai = envr.cat.resolve("Illustrator.exe", r"C:\Program Files\Adobe\Illustrator\Illustrator.exe")
        self.assertEqual((r_ps.app_name, r_ps.category), ("Adobe Photoshop", "work"))
        self.assertEqual((r_ai.app_name, r_ai.category), ("Adobe Illustrator", "work"))
        tag1 = envr.st.add_custom_category("设计")
        self.assertTrue(tag1, "应能新建自定义标签")
        self.assertEqual((tag1["key"], tag1["name"]), ("u1", "设计"))
        self.assertTrue(str(tag1["color"]).startswith("#") and len(tag1["color"]) == 7)
        self.assertEqual(envr.st.add_custom_category("设计")["key"], "u1", "同名标签应复用，不重复创建")
        self.assertEqual(envr.st.add_custom_category("生产力")["key"], "work", "与内置标签同名时复用内置标签")
        self.assertEqual(envr.st.custom_categories(), [tag1], "自定义标签应保存在数据库里")
        u1 = tag1["key"]
        envr.cat.set_custom_entry("Mystery.exe", "我的小工具", False, category=u1)
        envr.st.reclassify_process("Mystery.exe", "我的小工具", False, category=u1)
        r_app2 = envr.cat.resolve("Mystery.exe", r"D:\Tools\Mystery.exe")
        self.assertEqual((r_app2.app_name, r_app2.category, r_app2.game_name), ("我的小工具", u1, None))
        rep_c = report.build_report_data(envr.st.conn, rstart, rend)
        self.assertEqual(rep_c["cat_labels"].get(u1), "设计")
        self.assertEqual(rep_c["cat_colors"].get(u1), tag1["color"])
        self.assertIn("设计", report.render_html(rep_c, 2026), "年度报告应显示自定义标签名称")
        # 内置名单改了分类（办公→生产力、新增 WorkBuddy）后，历史上归在「其他」的对应记录应一次性回填
        envr.st.create_event("WorkBuddy", "WorkBuddy-app.exe", 0, "WorkBuddy", rstart + 5, category="other")
        envr.st.create_event("Adobe Photoshop", "Photoshop.exe", 0, "Photoshop", rstart + 6, category="other")
        envr.st.create_event("某未知程序", "mystery2.exe", 0, "x", rstart + 7, category="other")
        n_fill = envr.st.reclassify_builtin({"workbuddy-app.exe": "work", "photoshop.exe": "work"})
        self.assertGreaterEqual(n_fill, 2, "内置分类回填应更新历史记录")
        cats_after = dict(envr.st.read(lambda c: c.execute(
            "SELECT process_name, category FROM usage_events WHERE process_name IN "
            "('WorkBuddy-app.exe', 'Photoshop.exe', 'mystery2.exe')").fetchall()))
        self.assertEqual(cats_after.get("WorkBuddy-app.exe"), "work")
        self.assertEqual(cats_after.get("Photoshop.exe"), "work")
        self.assertEqual(cats_after.get("mystery2.exe"), "other", "不在内置名单里的进程不受影响")
        app_src = (ROOT / "laishilu" / "app.py").read_text(encoding="utf-8")
        self.assertIn("reclassify_builtin", app_src, "启动时应执行一次性内置分类回填")
        self.assertIn("builtin_category_sync_v2", app_src, "回填只跑一次")
        # 同一软件多个进程（主程序 + 辅助进程共用显示名）：只改标签 / 改名时，按进程名 + 旧显示名一起迁移历史记录
        envr.st.create_event("米哈游启动器", "HYP.exe", 0, "miHoYo", rstart + 10, category="other")
        envr.st.create_event("米哈游启动器", "HYPHelper.exe", 0, "miHoYo", rstart + 11, category="other")
        envr.st.create_mark("米哈游启动器", "HYPHelper.exe", 0, rstart + 12, "background", category="other")
        pnames = envr.st.process_names_for_app("米哈游启动器")
        self.assertIn("hyp.exe", pnames)
        self.assertIn("hyphelper.exe", pnames)
        envr.st.reclassify_process("HYP.exe", "米哈游启动器", False, category="entertainment",
                                   old_name="米哈游启动器")
        rows_m = envr.st.read(lambda c: c.execute(
            "SELECT 'e' AS t, process_name, category FROM usage_events WHERE app_name = '米哈游启动器' "
            "UNION ALL SELECT 'm', process_name, category FROM usage_marks WHERE app_name = '米哈游启动器'").fetchall())
        self.assertTrue(rows_m and all(r[2] == "entertainment" for r in rows_m),
                        "只改标签时同一软件不同进程的历史记录都应迁移到新标签")
        self.assertEqual({r[1] for r in rows_m}, {"HYP.exe", "HYPHelper.exe"})
        # 主界面真实绘制必须覆盖挂机 / 后台最近记录，避免缺少 category 时整帧白屏。
        bg_id = env.st.create_mark("后台测试", "bg-test.exe", 9090, rstart + 12,
                                   "background", category="other")
        env.st.update_mark(bg_id, rstart + 42)

        # 3) 主界面窗口：真实创建、切时间段、点底部按钮、关闭
        class Ctl:
            def __init__(self):
                self.is_paused = False
                self.calls: list[str] = []

            def open_report(self):
                self.calls.append("open_report")

            def open_data_dir(self):
                self.calls.append("open_dir")

            def open_settings(self):
                self.calls.append("open_settings")

        ctl = Ctl()
        ctl.catalog = env.cat
        ctl.collector = env.col
        win = DashboardWindow(ctl, env.st, now_fn=lambda: env.clock.t)
        tid: list[int] = []
        ready = threading.Event()

        def run():
            tid.append(ctypes.windll.kernel32.GetCurrentThreadId())
            win.open()
            ready.set()
            msg = wt.MSG()
            while ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                ctypes.windll.user32.TranslateMessage(ctypes.byref(msg))
                ctypes.windll.user32.DispatchMessageW(ctypes.byref(msg))

        th = threading.Thread(target=run, daemon=True)
        th.start()
        self.assertTrue(ready.wait(3), "主界面线程未启动")
        hwnd = None
        for _ in range(100):
            hwnd = win.hwnd
            if hwnd:
                break
            time.sleep(0.05)
        self.assertTrue(hwnd, "主界面窗口创建失败")
        self.assertTrue(u32.IsWindow(hwnd))
        buf = ctypes.create_unicode_buffer(128)
        u32.GetWindowTextW(hwnd, buf, 128)
        self.assertEqual(buf.value, "来时路 · 使用记录")
        self.assertEqual(win.range_key, "today")

        # 可拖拽缩放 / 最大化：窗口样式包含 WS_THICKFRAME 与 WS_MAXIMIZEBOX
        style = u32.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF
        self.assertTrue(style & 0x00040000, "窗口应可拖拽缩放")
        self.assertTrue(style & 0x00010000, "窗口应可最大化")

        # 等首次绘制拿到分段命中区域，点击第 4 个分段「今年」→ 切换区间并刷新数据
        for _ in range(80):
            if len(win._tab_rects) == 4:
                break
            time.sleep(0.05)
        self.assertEqual([t[4] for t in win._tab_rects], ["today", "week", "month", "year"])
        sc = win._dpi_scale or 1.0
        tab_x, tab_y, tab_w, tab_h, _ = win._tab_rects[3]
        mx, my = int(round((tab_x + tab_w / 2) * sc)), int(round((tab_y + tab_h / 2) * sc))
        u32.PostMessageW(hwnd, 0x0202, 0, (my << 16) | mx)  # WM_LBUTTONUP
        for _ in range(80):
            if win.range_key == "year" and win.data and win.data["kpis"]["sessions"] == exp["kpis"]["sessions"]:
                break
            time.sleep(0.05)
        self.assertEqual(win.range_key, "year")
        self.assertEqual(win.data["kpis"]["sessions"], exp["kpis"]["sessions"])
        self.assertEqual(len(win.data["recent"]), 7)
        for _ in range(80):
            if win._frame_valid:
                break
            time.sleep(0.05)

        # 底部按钮：等一次绘制拿到命中区域；「打开年度报告」已移除，保留「刷新」「数据目录」「设置」
        for _ in range(80):
            if len(win._hit_buttons) >= 3:
                break
            time.sleep(0.05)
        btn = {a: (x, y, w, h) for x, y, w, h, a in win._hit_buttons}
        self.assertEqual(set(btn), {"refresh", "dir", "settings"})
        # 离屏双缓冲：整帧画到内存位图后一次 BitBlt 上屏，位图尺寸 = 客户区物理像素
        self.assertTrue(win._bb_dc, "应使用离屏双缓冲绘制")
        crc = wt.RECT()
        u32.GetClientRect(hwnd, ctypes.byref(crc))
        self.assertEqual(win._bb_size, (crc.right - crc.left, crc.bottom - crc.top))
        self.assertTrue(win._frame_valid, "含后台记录的首次整帧绘制应完成，不能留下白屏")
        bx, by, bw, bh = btn["dir"]
        bmx = int(round((bx + bw / 2) * sc))
        bmy = int(round((by + bh / 2) * sc))
        u32.PostMessageW(hwnd, 0x0202, 0, (bmy << 16) | bmx)
        for _ in range(60):
            if "open_dir" in ctl.calls:
                break
            time.sleep(0.05)
        self.assertEqual(ctl.calls, ["open_dir"])
        # 数据没有变化时，定时刷新不触发重绘（不会每 5 秒闪一下）
        paints = win._paint_count
        u32.PostMessageW(hwnd, 0x0113, 1, 0)  # WM_TIMER, TIMER_REFRESH
        time.sleep(0.35)
        self.assertEqual(win._paint_count, paints, "数据未变化时定时器不应触发重绘")

        # 手动刷新按钮：有新数据时点一下立即刷新，只重绘受影响的面板（不整窗重画）
        env.st.conn.execute(
            "INSERT INTO usage_events(app_name, process_name, pid, window_title, start_ts, end_ts, "
            "duration_sec, idle_sec, category, game_name) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("刷新测试应用", "RefreshCheck.exe", 999, "", env.clock.t - 1200, env.clock.t - 1140,
             60, 0, "other", None))
        env.st.conn.commit()
        before_sessions = win.data["kpis"]["sessions"]
        pr0, pc0 = win._panel_redraws, win._paint_count
        bx, by, bw, bh = btn["refresh"]
        u32.PostMessageW(hwnd, 0x0202, 0,
                         (int(round((by + bh / 2) * sc)) << 16) | int(round((bx + bw / 2) * sc)))
        for _ in range(120):
            if (win.data and win.data["kpis"]["sessions"] == before_sessions + 1
                    and win._panel_redraws > pr0):
                break
            time.sleep(0.05)
        self.assertEqual(win.data["kpis"]["sessions"], before_sessions + 1)
        self.assertGreater(win._panel_redraws, pr0, "手动刷新应重绘受影响的面板")
        self.assertEqual(win._paint_count, pc0, "局部重绘不应整窗重画")

        # 在后台只记录不刷新；切回前台立刻刷新一次（WM_ACTIVATE）
        u32.PostMessageW(hwnd, 0x0006, 0, 0)  # WM_ACTIVATE, WA_INACTIVE
        for _ in range(40):
            if win._is_foreground is False:
                break
            time.sleep(0.05)
        self.assertFalse(win._is_foreground)
        cur_sessions = win.data["kpis"]["sessions"]
        env.st.conn.execute(
            "INSERT INTO usage_events(app_name, process_name, pid, window_title, start_ts, end_ts, "
            "duration_sec, idle_sec, category, game_name) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("后台新增应用", "BgOnly.exe", 998, "", env.clock.t - 600, env.clock.t - 540,
             60, 0, "other", None))
        env.st.conn.commit()
        u32.PostMessageW(hwnd, 0x0113, 1, 0)  # 后台时的定时器
        time.sleep(0.4)
        self.assertEqual(win.data["kpis"]["sessions"], cur_sessions, "后台时不应刷新界面")
        u32.PostMessageW(hwnd, 0x0006, 1, 0)  # WM_ACTIVATE, WA_ACTIVE → 立刻刷新
        for _ in range(80):
            if win.data and win.data["kpis"]["sessions"] == cur_sessions + 1:
                break
            time.sleep(0.05)
        self.assertEqual(win.data["kpis"]["sessions"], cur_sessions + 1, "切回前台应立刻刷新数据")
        self.assertTrue(win._is_foreground)
        # 恢复前台后，等窗口中任何挂起的重绘完成再继续
        time.sleep(0.15)

        # 新功能：卡片悬停灰底（无动效）、右键重命名加入识别名单、最近记录滚轮 / 拖动滚动条
        from laishilu import dashboard_ui as ui_mod
        u32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
        u32.ClientToScreen.restype = wt.BOOL
        pp_t = local_ts(2026, 12, 20, 12, 0, 0)
        env.st.conn.execute(
            "INSERT INTO usage_events(app_name, process_name, pid, window_title, start_ts, end_ts, "
            "duration_sec, idle_sec, category, game_name) VALUES (?,?,?,?,?,?,?,?,?,?)",
            ("petitplanet.exe", "PetitPlanet.exe", 4321, "", pp_t, pp_t + 60, 60, 0, "other", None))
        env.st.conn.commit()
        env.st.write_seq = int(getattr(env.st, "write_seq", 0)) + 1
        u32.PostMessageW(hwnd, 0x0113, 1, 0)
        for _ in range(120):
            if win.data and any(r.get("process_name") == "PetitPlanet.exe" for r in win.data["recent"]):
                break
            time.sleep(0.05)
        self.assertTrue(any(r.get("process_name") == "PetitPlanet.exe" for r in win.data["recent"]))
        for _ in range(80):
            row = next((r for r in win._hit_rows.get("recent", [])
                        if r[5].get("process_name") == "PetitPlanet.exe"), None)
            if row:
                break
            time.sleep(0.05)
        self.assertTrue(row, "最近记录应生成可点击的卡片命中区域")
        rx, ry, rw, rh = row[0], row[1], row[2], row[3]
        pmx = int(round((rx + rw / 2) * sc))
        pmy = int(round((ry + rh / 2) * sc))
        pr_hover = win._panel_redraws
        u32.PostMessageW(hwnd, 0x0200, 0, (pmy << 16) | pmx)  # WM_MOUSEMOVE 悬停到该卡片
        for _ in range(80):
            if win._row_hover == ("recent", row[4]) and win._panel_redraws > pr_hover:
                break
            time.sleep(0.05)
        self.assertEqual(win._row_hover, ("recent", row[4]), "鼠标悬停卡片应记录悬停行（仅静态灰底）")
        self.assertGreater(win._panel_redraws, pr_hover)
        # 右键卡片 → 重命名弹窗选择「游戏」标签 → 写入识别名单并回填历史
        calls: list = []
        orig_prompt = ui_mod._rename_ui.prompt_rename

        def fake_prompt(parent, initial="", tags=None, selected=None, title="", font_scale=None):
            calls.append((initial, selected, [t.get("key") for t in (tags or [])],
                          [t.get("name") for t in (tags or [])], font_scale))
            return {"name": "星布谷地", "tag": "game", "new_tags": []}

        ui_mod._rename_ui.prompt_rename = fake_prompt
        try:
            u32.PostMessageW(hwnd, 0x0205, 0, (pmy << 16) | pmx)  # WM_RBUTTONUP
            for _ in range(120):
                if win.data and any(g.get("game_name") == "星布谷地" for g in win.data["games"]):
                    break
                time.sleep(0.05)
        finally:
            ui_mod._rename_ui.prompt_rename = orig_prompt
        self.assertTrue(calls, "右键卡片应打开重命名弹窗")
        self.assertEqual(calls[0][0], "petitplanet.exe", "最近记录卡片默认按软件选项打开重命名")
        self.assertEqual(calls[0][1], "other", "未识别软件的当前标签应是 other")
        self.assertIn("work", calls[0][2], "重命名弹窗应列出全部内置标签")
        self.assertIn("生产力", calls[0][3], "work 标签展示名应为「生产力」")
        self.assertEqual(calls[0][4], win._fs, "重命名弹窗应使用主界面当前字体档位")
        self.assertIn("星布谷地", [g["game_name"] for g in win.data["games"]], "重命名后应进入游戏排行榜")
        self.assertNotIn("petitplanet.exe", [a["app_name"] for a in win.data["top_apps"]])
        self.assertEqual(win.data["recent"][0]["app_name"], "星布谷地")
        r_pp = env.cat.resolve("PetitPlanet.exe", r"F:\miHoYo Launcher\games\PetitPlanet Game\PetitPlanet.exe")
        self.assertEqual((r_pp.app_name, r_pp.category, r_pp.game_name), ("星布谷地", "game", "星布谷地"))
        self.assertEqual(rows(env.st.conn, "SELECT app_name, category, game_name FROM catalog_entries "
                                         "WHERE process_name='petitplanet.exe'"),
                         [("星布谷地", "game", "星布谷地")])
        # 滚动条：最近记录超出可见行数时出现；滚轮滚动；滑块可拖动
        for _ in range(80):
            if win._scroll_info.get("recent", {}).get("max", 0) >= 1 and win._hit_scrollbars.get("recent"):
                break
            time.sleep(0.05)
        self.assertGreaterEqual(win._scroll_info["recent"]["max"], 1, "最近记录应出现滚动条")
        lr = win._layout["recent"]
        pcx = int(round((lr[0] + lr[2] / 2) * sc))
        pcy = int(round((lr[1] + lr[3] / 2) * sc))
        spt = wt.POINT(pcx, pcy)
        u32.ClientToScreen(hwnd, ctypes.byref(spt))
        s0 = win._scroll["recent"]
        u32.PostMessageW(hwnd, 0x020A, ((-120) & 0xFFFF) << 16,
                         ((spt.y & 0xFFFF) << 16) | (spt.x & 0xFFFF))  # WM_MOUSEWHEEL 向下
        for _ in range(80):
            if win._scroll["recent"] > s0:
                break
            time.sleep(0.05)
        self.assertGreater(win._scroll["recent"], s0, "滚轮应能向下滚动最近记录")
        info = win._hit_scrollbars.get("recent")
        self.assertTrue(info, "滚动条滑块应可命中")
        sb_cx = int(round((info["x"] + info["w"] / 2) * sc))
        sb_y0 = int(round((info["thumb_y"] + info["thumb_h"] / 2) * sc))
        sb_y1 = int(round(info["y"] * sc))   # 拖到轨道最上方 → 回到顶部
        target = 0
        u32.PostMessageW(hwnd, 0x0201, 1, (sb_y0 << 16) | sb_cx)   # WM_LBUTTONDOWN
        u32.PostMessageW(hwnd, 0x0200, 1, (sb_y1 << 16) | sb_cx)   # WM_MOUSEMOVE 拖动
        u32.PostMessageW(hwnd, 0x0202, 0, (sb_y1 << 16) | sb_cx)   # WM_LBUTTONUP
        for _ in range(80):
            if win._scroll["recent"] == target:
                break
            time.sleep(0.05)
        self.assertEqual(win._scroll["recent"], target, "拖动滚动条滑块应能回到顶部")
        time.sleep(0.15)

        # 重命名时选择 / 新建标签：新标签保存到数据库，下一次重命名能看到并预选当前标签
        def recent_row_of(name):
            for _ in range(80):
                for r in win._hit_rows.get("recent", []):
                    if r[5].get("app_name") == name:
                        return r
                time.sleep(0.05)
            return None

        def right_click_row(row):
            cx = int(round((row[0] + row[2] / 2) * sc))
            cy = int(round((row[1] + row[3] / 2) * sc))
            u32.PostMessageW(hwnd, 0x0205, 0, (cy << 16) | cx)

        tag_calls: list = []

        def fake_new_tag(parent, initial="", tags=None, selected=None, title="", font_scale=None):
            tag_calls.append((selected, [(t.get("key"), t.get("name")) for t in (tags or [])]))
            return {"name": "星布谷地", "tag": "new:1",
                    "new_tags": [{"key": "new:1", "name": "设计标签"}]}

        ui_mod._rename_ui.prompt_rename = fake_new_tag
        try:
            rr = recent_row_of("星布谷地")
            self.assertTrue(rr, "改名后的星布谷地应仍在最近记录里")
            right_click_row(rr)
            for _ in range(120):
                if win._custom_tags:
                    break
                time.sleep(0.05)
        finally:
            ui_mod._rename_ui.prompt_rename = orig_prompt
        self.assertEqual(len(win._custom_tags), 1, "新建的标签应保存到数据库并出现在内存列表")
        custom_tag = win._custom_tags[0]
        self.assertEqual(custom_tag["name"], "设计标签")
        self.assertEqual(win._cat_name(custom_tag["key"]), "设计标签")
        self.assertEqual(win._cat_rgb(custom_tag["key"]), ui_mod._rgb(custom_tag["color"]))
        self.assertEqual(rows(env.st.conn, "SELECT app_name, category, game_name FROM catalog_entries "
                                         "WHERE process_name='petitplanet.exe'"),
                         [("星布谷地", custom_tag["key"], None)],
                         "选择自定义标签后应写入识别名单并取消游戏归类")
        self.assertNotIn("星布谷地", [g["game_name"] for g in win.data["games"]])
        rr2 = None
        for _ in range(120):
            rr2 = recent_row_of("星布谷地")
            if rr2 and rr2[5].get("category") == custom_tag["key"]:
                break
            time.sleep(0.05)
        self.assertEqual(rr2[5].get("category"), custom_tag["key"])
        # 第二次右键重命名：弹窗的标签列表里应能看到上次新建的标签，并预选当前标签
        def fake_restore_game(parent, initial="", tags=None, selected=None, title="", font_scale=None):
            tag_calls.append((selected, [(t.get("key"), t.get("name")) for t in (tags or [])]))
            return {"name": "星布谷地", "tag": "game", "new_tags": []}

        ui_mod._rename_ui.prompt_rename = fake_restore_game
        try:
            right_click_row(rr2)
            for _ in range(120):
                if any(g.get("game_name") == "星布谷地" for g in win.data["games"]):
                    break
                time.sleep(0.05)
        finally:
            ui_mod._rename_ui.prompt_rename = orig_prompt
        self.assertEqual(tag_calls[1][0], custom_tag["key"], "再次重命名时应预选当前标签")
        self.assertIn((custom_tag["key"], "设计标签"), tag_calls[1][1],
                      "再次重命名时应能看到之前新建的标签")
        self.assertIn("星布谷地", [g["game_name"] for g in win.data["games"]])
        time.sleep(0.15)

        # 拖拽缩放：缩小到最小尺寸附近 → 切到紧凑布局；恢复原尺寸 → 回到宽屏布局
        rc = wt.RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(rc))
        mw, mh = win._min_track_size()
        u32.MoveWindow(hwnd, rc.left, rc.top, mw + 120, mh + 120, True)
        for _ in range(80):
            if win._layout and win._layout.get("wide") is False:
                break
            time.sleep(0.05)
        self.assertFalse(win._layout.get("wide"), "缩小窗口后应切换为紧凑布局")
        self.assertTrue(u32.IsWindow(hwnd))
        for _ in range(80):
            if win._frame_valid:
                break
            time.sleep(0.05)
        self.assertTrue(win._frame_valid, "缩小窗口后应重新生成完整离屏帧")
        u32.MoveWindow(hwnd, rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top, True)
        for _ in range(80):
            if win._layout.get("wide") is True:
                break
            time.sleep(0.05)
        self.assertTrue(win._layout.get("wide"), "放大窗口后应恢复宽屏布局")
        for _ in range(80):
            if win._frame_valid:
                break
            time.sleep(0.05)
        self.assertTrue(win._frame_valid, "恢复窗口尺寸后应重新生成完整离屏帧")

        # 暂停状态下重绘不报错
        ctl.is_paused = True
        u32.InvalidateRect(hwnd, None, False)
        time.sleep(0.2)
        self.assertTrue(u32.IsWindow(hwnd))

        # 关闭窗口：窗口销毁但托盘消息循环不受影响（不 PostQuitMessage）
        u32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        for _ in range(80):
            if win.hwnd is None:
                break
            time.sleep(0.05)
        self.assertIsNone(win.hwnd)
        ctypes.windll.user32.PostThreadMessageW(tid[0], 0x0012, 0, 0)  # WM_QUIT
        th.join(timeout=3)
        self.assertFalse(th.is_alive(), "主界面线程未退出")

        # 3.5) 跨零点刷新 + 写版本号竞态回归（「过 12 点一分钟不刷新」）：
        #  a. 窗口开着跨过 0 点，下一次定时 tick 必须切到新的一天并重查数据；
        #  b. 查询拿到快照 (seq=S) 之后、界面记 quick_sig 之前采集线程又写入一笔 (seq=S+1)：
        #     旧实现把 S+1 当成「已读」→ 后续 tick 全部跳过，要等下一次写入（落库周期约 30s）才补上；
        #     现在 quick_sig 记的是快照的 S，下一次 tick 必须把新数据查出来。
        envm = make_env()
        ctl2 = Ctl()
        ctl2.catalog, ctl2.collector = envm.cat, envm.col
        envm.clock.t = local_ts(2026, 12, 20, 23, 59, 50)
        e_m = envm.st.create_event("Microsoft Edge", "msedge.exe", 1, "x",
                                   local_ts(2026, 12, 20, 23, 0, 0), category="browsing")
        envm.st.update_event(e_m, local_ts(2026, 12, 20, 23, 10, 0), 600, 0)
        win_m = DashboardWindow(ctl2, envm.st, now_fn=lambda: envm.clock.t)
        thm, tidm = open_dashboard_in_thread(win_m)
        time.sleep(0.35)
        hwnd_m = win_m.hwnd
        self.assertEqual(win_m.start_ts, local_ts(2026, 12, 20))
        self.assertEqual(win_m.data["kpis"]["active_sec"], 600)
        envm.clock.t = local_ts(2026, 12, 21, 0, 0, 3)
        u32.PostMessageW(hwnd_m, 0x0113, 1, 0)   # WM_TIMER, TIMER_REFRESH
        for _ in range(80):
            if win_m.start_ts == local_ts(2026, 12, 21):
                break
            time.sleep(0.05)
        self.assertEqual(win_m.start_ts, local_ts(2026, 12, 21), "跨零点后定时刷新应切到新的一天")
        self.assertEqual(win_m.data["kpis"]["active_sec"], 0, "新的一天从 0 开始")
        e_n = envm.st.create_event("WorkBuddy", "WorkBuddy-app.exe", 2, "WorkBuddy",
                                   local_ts(2026, 12, 21, 0, 0, 10), category="work")
        envm.st.update_event(e_n, local_ts(2026, 12, 21, 0, 1, 10), 60, 0)
        envm.clock.t = local_ts(2026, 12, 21, 0, 0, 8)
        u32.PostMessageW(hwnd_m, 0x0113, 1, 0)
        for _ in range(80):
            if win_m.data["kpis"]["active_sec"] == 60:
                break
            time.sleep(0.05)
        self.assertEqual(win_m.data["kpis"]["active_sec"], 60, "新一天的数据应随下一次定时刷新显示")

        e_p = envm.st.create_event("Python", "python.exe", 3, "py",
                                   local_ts(2026, 12, 21, 0, 0, 20), category="other")
        envm.st.update_event(e_p, local_ts(2026, 12, 21, 0, 1, 20), 60, 0)
        orig_snap = envm.st.read_snapshot
        raced: list[int] = []

        def racing_snapshot(fn):
            seq, snap = orig_snap(fn)
            if not raced:   # 快照刚返回、refresh() 还没记 quick_sig 时，采集线程又写入一笔
                raced.append(1)
                e_q = envm.st.create_event("QQ", "QQ.exe", 4, "QQ",
                                           local_ts(2026, 12, 21, 0, 1, 30), category="communication")
                envm.st.update_event(e_q, local_ts(2026, 12, 21, 0, 2, 30), 60, 0)
            return seq, snap

        envm.st.read_snapshot = racing_snapshot
        try:
            envm.clock.t = local_ts(2026, 12, 21, 0, 1, 15)
            u32.PostMessageW(hwnd_m, 0x0113, 1, 0)   # 这一拍因 Python 写入而 refresh，快照里没有 QQ
            for _ in range(80):
                if win_m.data["kpis"]["active_sec"] == 120:
                    break
                time.sleep(0.05)
            self.assertEqual(win_m.data["kpis"]["active_sec"], 120)
            self.assertTrue(raced, "应已在快照之后注入一笔竞态写入")
            # 不再有新的写入；仅靠下一次定时 tick 就必须看到 QQ（旧实现会一直跳过）
            envm.clock.t = local_ts(2026, 12, 21, 0, 1, 20)
            u32.PostMessageW(hwnd_m, 0x0113, 1, 0)
            for _ in range(80):
                if win_m.data["kpis"]["active_sec"] == 180:
                    break
                time.sleep(0.05)
            self.assertEqual(win_m.data["kpis"]["active_sec"], 180,
                             "快照之后落库的写入必须在下一个定时刷新就被看到（不能被版本号吞掉）")
        finally:
            envm.st.read_snapshot = orig_snap
        close_dashboard_in_thread(win_m, thm, tidm)

        # 4) 手动启动带主界面、自启带 --background；采集器识别自身进程并记为「来时路」（统计里排除）
        app_src = (ROOT / "laishilu" / "app.py").read_text(encoding="utf-8")
        self.assertIn("--background", app_src)
        self.assertIn("open_dashboard", app_src)
        self.assertIn("activate_existing", app_src)
        col_src = (ROOT / "laishilu" / "collector.py").read_text(encoding="utf-8")
        self.assertIn("os.getpid()", col_src)
        ui_src = (ROOT / "laishilu" / "dashboard_ui.py").read_text(encoding="utf-8")
        self.assertIn("enable_dpi_awareness", app_src)
        self.assertIn("SetProcessDpiAwarenessContext", ui_src)
        self.assertIn("游戏排行榜", ui_src)
        # 渲染：GDI+ 矢量抗锯齿（无超采样位图缩回）+ GDI ClearType 文本 + 内置思源黑体
        self.assertNotIn("HALFTONE", ui_src)
        self.assertNotIn("StretchBlt", ui_src)
        self.assertIn("gdiplus", ui_src)
        self.assertIn("CLEARTYPE_QUALITY", ui_src)
        self.assertIn("ensure_fonts", ui_src)
        # 视觉：浅灰纯色底 + 白色圆角卡片（无渐变背景 / 柔光 / 玻璃），柱状图与回退徽标保留渐变
        self.assertIn("fill_round_rect_grad", ui_src)
        self.assertIn("_backdrop", ui_src)
        self.assertIn("C_BG = ", ui_src)
        self.assertNotIn("fill_radial_glow", ui_src)
        self.assertNotIn("C_GLASS", ui_src)
        self.assertNotIn("C_BG_FROM", ui_src)
        self.assertNotIn("_sheet(", ui_src)
        # 离屏双缓冲（整帧 BitBlt 上屏）+ 多显示器 DPI 变化处理；主界面不再有「打开年度报告」按钮（托盘保留）
        self.assertIn("CreateCompatibleDC", ui_src)
        self.assertIn("BitBlt", ui_src)
        self.assertIn("WM_DPICHANGED", ui_src)
        self.assertNotIn("打开年度报告", ui_src)
        self.assertIn("打开年度报告", (ROOT / "laishilu" / "tray.py").read_text(encoding="utf-8"))
        gp_src = (ROOT / "laishilu" / "gdiplus.py").read_text(encoding="utf-8")
        self.assertIn("GdipSetSmoothingMode", gp_src)
        self.assertIn("GdipFillPath", gp_src)
        self.assertIn("GdipDrawLines", gp_src)
        self.assertIn("GdipCreateLineBrush", gp_src)
        self.assertNotIn("GdipCreatePathGradientFromPath", gp_src)
        fonts_src = (ROOT / "laishilu" / "fonts.py").read_text(encoding="utf-8")
        self.assertIn("AddFontResourceExW", fonts_src)
        self.assertIn("Laishilu Sans", fonts_src)
        for fn in ("LaishiluSans-Regular.otf", "LaishiluSans-Medium.otf",
                   "LaishiluSans-Bold.otf", "OFL.txt"):
            self.assertTrue((ROOT / "laishilu" / "fonts" / fn).is_file(), f"缺少内置字体文件 {fn}")
        from laishilu.fonts import ensure_fonts
        self.assertEqual(ensure_fonts(), "Laishilu Sans")
        # 设置页在主界面窗口内：窗口类只有 LaishiluDashboardWnd，不再有独立设置窗口类
        self.assertNotIn("LaishiluSettingsWnd", ui_src)
        self.assertIn("返回主页面", ui_src)
        # 排行榜 / 最近记录行首显示软件真实图标（exe 内嵌图标 → GDI+ 位图，按原图形状直接绘制，不裁剪不加框），
        # 取不到退回名称首字徽标；排行榜不再画进度条，只展示图标、名称、分类/平台标签与时长
        self.assertIn("_rank_icon", ui_src)
        # 清单行（排行榜 / 最近记录）：每行一张独立的白色小卡片（白底 + 细描边 + 圆角 + 行间留白），
        # 卡片内两行文字（上方名称、下方分类/平台标签或时间），右侧时长；真实图标按原图形状显示；
        # 悬停动效（胶囊浮起 / 投影 / 让位）已整体取消
        self.assertIn("C_ROW_BG", ui_src)
        self.assertIn("C_ROW_BORDER", ui_src)
        self.assertIn("RANK_ROW_GAP", ui_src)
        self.assertIn("RECENT_ROW_GAP", ui_src)
        self.assertIn("_row_card(", ui_src)
        self.assertIn("_row_texts(", ui_src)
        for gone in ("SH_LAYERS", "_float_pill", "_float_shadow", "_pill_shadow",
                     "_row_rects", "_hover_row", "_row_anim", "TIMER_ANIM",
                     "C_ROW_DIVIDER", "C_FLOAT_SHADOW",
                     "def _mix(", "make_pill_shadow", "draw_bitmap_alpha"):
            self.assertNotIn(gone, ui_src, f"悬停动效残留：{gone}")
        # 静态悬停（仅背景略灰，无动效）、滚动、右键重命名、柔和阴影
        self.assertIn("C_ROW_HOVER", ui_src)
        self.assertIn("_row_hover", ui_src)
        self.assertIn("WM_MOUSEWHEEL", ui_src)
        self.assertIn("_scrollbar", ui_src)
        self.assertIn("_apply_rename", ui_src)
        self.assertIn("SOFT_SHADOW_LAYERS", ui_src)
        self.assertTrue((ROOT / "laishilu" / "rename_ui.py").is_file(), "缺少重命名弹窗模块")
        self.assertTrue((ROOT / "laishilu" / "taxonomy.py").is_file(), "缺少分类 / 自定义标签模块")
        self.assertIn("_custom_tags", ui_src)
        self.assertIn("_cat_name(", ui_src)
        self.assertIn("prompt_rename", ui_src)
        ren_src = (ROOT / "laishilu" / "rename_ui.py").read_text(encoding="utf-8")
        for token in ("＋ 新建标签", "新建标签", "C_ACCENT", "WM_CTLCOLOREDIT", "new_tags"):
            self.assertIn(token, ren_src, f"重命名弹窗缺少卡片风格 / 标签选择实现：{token}")
        tax_src = (ROOT / "laishilu" / "taxonomy.py").read_text(encoding="utf-8")
        self.assertIn("custom_categories", tax_src)
        # 柔和阴影：预混不透明颜色（不是半透明叠加），避免局部重绘时越叠越黑
        self.assertIn("_shadow_mix", ui_src)
        self.assertNotIn("(15, 23, 42, alpha)", ui_src)
        self.assertIn("_gp.draw_bitmap", ui_src)
        self.assertNotIn("draw_bitmap_round", ui_src)
        self.assertIn("GdipDrawImageRectI", gp_src)
        self.assertNotIn("GdipSetClipPath", gp_src)
        self.assertNotIn("GdipCreateBitmapFromScan0", gp_src)
        self.assertNotIn("GdipSetImageAttributesColorMatrix", gp_src)
        self.assertNotIn("make_pill_shadow", gp_src)
        self.assertNotIn("draw_bitmap_alpha", gp_src)
        self.assertNotIn("bar_x", ui_src)
        self.assertIn("GdipCreateBitmapFromHICON", gp_src)
        icons_src = (ROOT / "laishilu" / "icons.py").read_text(encoding="utf-8")
        self.assertIn("PrivateExtractIconsW", icons_src)
        from laishilu import icons as icons_mod
        probe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "explorer.exe")
        probe_bmp = icons_mod.load_bitmap(probe)
        self.assertTrue(probe_bmp, "应从 exe 提取到图标位图")
        icons_mod.dispose_bitmap(probe_bmp)
        env.st.set_app_path("probe.exe", probe)
        self.assertEqual(env.st.app_paths().get("probe.exe"), probe)

    # ---------------------------------------------------------- FR-12
    def test_fr12_compliance(self):
        pkg = ROOT / "laishilu"
        stdlib = set(getattr(sys, "stdlib_module_names", set()))
        local = {p.stem for p in pkg.glob("*.py")} | {"laishilu"}
        banned = ("SetSystemTime", "GetSaveFileName", "asksaveasfilename", "filedialog",
                  "requireAdministrator", "runas", "ShellExecute")
        for py in sorted(pkg.glob("*.py")):
            src = py.read_text(encoding="utf-8")
            tree = ast.parse(src)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertIn(top, stdlib | local, f"{py.name} 引入非标准库依赖: {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0 and node.module:
                        top = node.module.split(".")[0]
                        self.assertIn(top, stdlib | local, f"{py.name} 引入非标准库依赖: {node.module}")
            for token in banned:
                self.assertNotIn(token, src, f"{py.name} 出现禁止项: {token}")
            if "HKEY_LOCAL_MACHINE" in src:
                # 唯一允许读 HKLM 的地方是 icons.py 只读枚举 App Paths 找软件图标：绝不允许写注册表
                self.assertEqual(py.name, "icons.py", f"{py.name} 不应访问 HKLM")
                for write_tok in ("SetValue", "CreateKey", "KEY_SET_VALUE", "KEY_WRITE", "DeleteKey"):
                    self.assertNotIn(write_tok, src, f"{py.name} 读 HKLM 时不得写注册表: {write_tok}")
        # 自启只写 HKCU（前面已断言 install.py 无 HKLM）
        self.assertIn("HKEY_CURRENT_USER", (pkg / "install.py").read_text(encoding="utf-8"))
        # 上传只发生在 catalog.http_post_json，且载荷只含 client + processes（见 FR-13）
        uploaders = [p.name for p in pkg.glob("*.py") if "http_post_json(" in p.read_text(encoding="utf-8")]
        self.assertEqual(uploaders, ["catalog.py"])

    # ---------------------------------------------------------- FR-13
    def test_fr13_catalog_sync(self):
        env = make_env()
        seed.seed_sample(env.st.conn)
        env.st.conn.commit()
        env.st.close()
        env.cfg.set("catalog_url", "https://catalog.test/entries.json")
        env.cfg.set("lookup_url", "https://lookup.test/resolve")
        env.cfg.set("catalog_sync_interval_days", 30)
        calls = {"get": [], "post": []}
        real_get, real_post = catmod.http_get_json, catmod.http_post_json

        def fake_get(url, timeout=10.0):
            calls["get"].append(url)
            return {"entries": {"MysteryTool.exe": {"name": "神秘工具", "category": "work"}}}

        def fake_post(url, payload, timeout=10.0):
            calls["post"].append(json.loads(json.dumps(payload)))
            return {"results": {"legacy.exe": {"name": "老工具", "category": "other"}}}

        catmod.http_get_json, catmod.http_post_json = fake_get, fake_post
        try:
            cat = Catalog(env.cfg, db_path=env.cfg.db_path, scan_platforms=False)
            now = local_ts(2026, 3, 2, 10, 0)
            r = cat.sync(now=now)
            self.assertTrue(r["ok"])
            self.assertEqual(r["downloaded"], 1)
            self.assertEqual(r["uploaded"], 1)
            self.assertEqual(calls["get"], ["https://catalog.test/entries.json"])
            # 上传请求体只含去重后的进程名：无窗口标题、无时长、无路径
            self.assertEqual(len(calls["post"]), 1)
            payload = calls["post"][0]
            self.assertEqual(set(payload), {"client", "processes"})
            self.assertEqual(payload["processes"], ["MysteryTool.exe"])
            body = json.dumps(payload, ensure_ascii=False)
            for forbidden in ("Python 3.11 文档", "window_title", "duration", "exe_path", "C:\\", "微信"):
                self.assertNotIn(forbidden, body)
            # 历史回填 + 目录入库
            conn = db.connect(env.cfg.db_path)
            self.assertEqual(rows(conn, "SELECT app_name, category FROM usage_events WHERE process_name='MysteryTool.exe'"),
                             [("神秘工具", "work")])
            self.assertEqual(rows(conn, "SELECT app_name, category, source FROM catalog_entries WHERE process_name='mysterytool.exe'"),
                             [("神秘工具", "work", "remote")])
            self.assertEqual(rows(conn, "SELECT app_name, source FROM catalog_entries WHERE process_name='legacy.exe'"),
                             [("老工具", "lookup")])
            self.assertEqual(rows(conn, "SELECT kind, ok, source FROM sync_log WHERE kind='catalog'"), [("catalog", 1, "remote")])
            conn.close()
            # 29 天内不重复同步；满 30 天再次同步
            self.assertIsNone(cat.sync(now=now + 29 * 86400))
            self.assertEqual(len(calls["get"]), 1)
            r2 = cat.sync(now=now + 30 * 86400)
            self.assertIsNotNone(r2)
            self.assertEqual(len(calls["get"]), 2)
            self.assertEqual(len(calls["post"]), 1)  # 已无未识别进程，不再上传
            # 断网：静默失败、记录 sync_log、不抛异常
            def boom(*a, **k):
                raise OSError("offline")
            catmod.http_get_json = boom
            r3 = cat.sync(now=now + 61 * 86400)
            self.assertIsNotNone(r3)
            self.assertFalse(r3["ok"])
            conn = db.connect(env.cfg.db_path)
            self.assertEqual(conn.execute("SELECT ok FROM sync_log WHERE kind='catalog' ORDER BY id DESC LIMIT 1").fetchone()[0], 0)
            conn.close()
        finally:
            catmod.http_get_json, catmod.http_post_json = real_get, real_post

        # 共享 Storage 时，网络请求必须在锁外，回填通知必须在锁内完成。
        shared = make_env()
        eid = shared.st.create_event("mystery.exe", "mystery.exe", 7, "", shared.clock.t)
        shared.st.update_event(eid, shared.clock.t + 10, 10)
        shared.cfg.set("catalog_url", "https://catalog.test/shared.json")

        class ProbeLock:
            def __init__(self):
                self._lock = threading.RLock()
                self.depth = 0

            def __enter__(self):
                self._lock.acquire()
                self.depth += 1
                return self

            def __exit__(self, exc_type, exc, tb):
                self.depth -= 1
                self._lock.release()

        probe = ProbeLock()
        shared.st._lock = probe
        sync_cat = Catalog(shared.cfg, db_path=shared.cfg.db_path,
                           scan_platforms=False, storage=shared.st)
        seen_depth: list[tuple[str, int]] = []
        old_get = catmod.http_get_json
        old_bump = shared.st._bump

        def shared_get(url, timeout=10.0):
            seen_depth.append(("network", probe.depth))
            return {"entries": {"mystery.exe": {"name": "神秘工具", "category": "work"}}}

        def shared_bump():
            seen_depth.append(("bump", probe.depth))
            old_bump()

        catmod.http_get_json = shared_get
        shared.st._bump = shared_bump
        try:
            result = sync_cat.sync(now=shared.clock.t, force=True)
            self.assertTrue(result["ok"])
            self.assertIn(("network", 0), seen_depth)
            self.assertIn(("bump", 1), seen_depth)
        finally:
            catmod.http_get_json = old_get
            shared.st._bump = old_bump

        # 本地识别：版本信息兜底、资源管理器、系统组件排除、系统工具放行
        cat = Catalog(env.cfg, scan_platforms=False)
        orig_ver = win32.get_file_version_strings
        win32.get_file_version_strings = lambda p: {"FileDescription": "超级工具"} if p.lower().endswith("super.exe") else {}
        try:
            r = cat.resolve("super.exe", r"C:\Tools\super.exe", "Super", "x")
            self.assertEqual((r.track, r.app_name), (True, "超级工具"))
        finally:
            win32.get_file_version_strings = orig_ver
        self.assertFalse(cat.resolve("explorer.exe", r"C:\Windows\explorer.exe", "Program Manager", "Progman").track)
        self.assertTrue(cat.resolve("explorer.exe", r"C:\Windows\explorer.exe", "下载 - 文件资源管理器", "CabinetWClass").track)
        self.assertFalse(cat.resolve("SearchHost.exe", r"C:\Windows\SystemApps\SearchHost.exe", "搜索", "x").track)
        self.assertFalse(cat.resolve("svchost.exe", r"C:\Windows\System32\svchost.exe", "服务", "x").track)
        self.assertTrue(cat.resolve("notepad.exe", r"C:\Windows\System32\notepad.exe", "无标题 - 记事本", "Notepad").track)
        self.assertEqual(cat.resolve("WeChat.exe", "", "微信", "x").app_name, "微信")
        self.assertEqual(cat.resolve("unknownthing.exe", r"D:\Tools\unknownthing.exe", "x", "x").app_name, "unknownthing.exe")


    # ---------------------------------------------------------- FR-16
    def test_fr16_settings_data_archive_reset(self):
        import ctypes.wintypes as wt
        from laishilu import settings_ui
        from laishilu.settings_ui import user32

        # 1) 存档目录：默认在数据目录下的 archive（不在安装目录），可在设置里自定义
        env = make_env()
        self.assertEqual(env.cfg.archive_dir, Path(env.dir) / "archive")
        custom = os.path.join(env.dir, "my_archives")
        env.cfg.set("archive_dir", custom)
        env.cfg.save()
        cfg2 = Config(env.dir)
        self.assertEqual(cfg2.archive_dir, Path(custom))
        self.assertTrue(cfg2.archive_dir.exists())

        # 2) 归档并重置：旧数据进入只读新存档，当前库清空，设置类 meta 保留
        seed.seed_sample(env.st.conn)
        env.st.set_meta("autostart_prompted", "1")
        env.st.set_meta("last_seen_year", "2026")
        n_events = env.st.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
        self.assertGreater(n_events, 0)
        now = local_ts(2026, 12, 17, 23, 30, 0)
        target = env.st.next_reset_archive(env.cfg.archive_dir, now)
        self.assertEqual(target.name, "usage_reset_20261217-233000.db")
        got = env.st.archive_and_reset(env.cfg.archive_dir, now)
        self.assertEqual(got, target)
        self.assertTrue(got.exists())
        self.assertEqual(got.stat().st_mode & stat.S_IWRITE, 0, "新存档应为只读")
        conn = sqlite3.connect(str(got))
        conn.row_factory = sqlite3.Row
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], n_events)
        conn.close()
        self.assertEqual(env.st.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 0)
        self.assertEqual(env.st.conn.execute("SELECT COUNT(*) FROM game_runs").fetchone()[0], 0)
        self.assertEqual(env.st.get_meta("autostart_prompted"), "1")
        self.assertEqual(env.st.get_meta("last_reset_archive"), str(got))
        self.assertIsNone(env.st.get_meta("last_seen_year"))
        again = env.st.next_reset_archive(env.cfg.archive_dir, now)
        self.assertEqual(again.name, "usage_reset_20261217-233000_2.db", "同名时间戳不覆盖")

        # 3) 设置页（整合在主界面窗口内）：数据位置/存档位置显示、打开文件夹、更改存档位置、重置数据
        from laishilu.dashboard_ui import DashboardWindow
        env2 = make_env()
        seed.seed_sample(env2.st.conn)
        env2.st.set_meta("autostart_prompted", "1")
        backend: dict = {}
        opened: list[str] = []
        prompts: list[str] = []
        infos: list[str] = []
        new_arch = os.path.join(env2.dir, "archives_new")
        orig_startfile = os.startfile
        orig_choose = settings_ui._choose_folder
        orig_yesno = settings_ui._msg_yes_no
        orig_info = settings_ui._msg_info
        os.startfile = lambda p, *a, **k: opened.append(str(p))
        settings_ui._choose_folder = lambda parent, title, initial=None: new_arch
        settings_ui._msg_yes_no = lambda text, title, parent=None: (prompts.append(text) or True)
        settings_ui._msg_info = lambda text, title, parent=None: infos.append(text)

        class Ctl:
            is_paused = False
            collector = None

            def open_report(self):
                pass

            def open_data_dir(self):
                pass

        win = DashboardWindow(Ctl(), env2.st, now_fn=env2.clock.now, config=env2.cfg,
                              autostart=Autostart(backend=backend))
        th, tid = open_dashboard_in_thread(win)
        try:
            hwnd = win.hwnd
            self.assertTrue(hwnd, "主界面窗口创建失败")
            # 进入设置页（同一窗口内）
            self.assertTrue(click_dashboard_action(win, hwnd, "settings",
                                                   wait=lambda: win.view == "settings"))
            for _ in range(80):
                if win.settings_texts:
                    break
                time.sleep(0.05)
            self.assertEqual(win.settings_texts["data_path"], str(env2.cfg.data_dir))
            self.assertEqual(win.settings_texts["archive_path"], str(env2.cfg.archive_dir))
            self.assertFalse(user32.FindWindowW("LaishiluSettingsWnd", None), "不应再单独打开设置窗口")
            # 打开数据文件夹
            self.assertTrue(click_dashboard_action(win, hwnd, "open_data",
                                                   wait=lambda: len(opened) == 1))
            self.assertEqual(opened, [str(env2.cfg.data_dir)])
            # 更改存档位置 → 立即保存到 config
            self.assertTrue(click_dashboard_action(
                win, hwnd, "change_archive",
                wait=lambda: win._archive_dir == Path(new_arch) and str(env2.cfg.get("archive_dir")) == new_arch))
            for _ in range(80):
                if win.settings_texts.get("archive_path") == new_arch:
                    break
                time.sleep(0.05)
            self.assertEqual(win.settings_texts["archive_path"], new_arch)
            self.assertEqual(Config(env2.dir).archive_dir, Path(new_arch))
            # 重置数据：确认提示里给出新存档的完整路径；确认后旧记录归档、当前库清空
            n_before = env2.st.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0]
            self.assertGreater(n_before, 0)
            self.assertTrue(click_dashboard_action(
                win, hwnd, "reset",
                wait=lambda: len(prompts) == 1 and len(infos) == 1))
            self.assertIn("新的存档", prompts[0])
            self.assertIn(new_arch, prompts[0])
            self.assertIn("usage_reset_", prompts[0])
            self.assertEqual(env2.st.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 0)
            archive_file = win.last_archive_path
            self.assertTrue(archive_file and archive_file.exists())
            self.assertTrue(str(archive_file).startswith(new_arch))
            self.assertIn(str(archive_file), infos[0])
            self.assertEqual(env2.cfg.get("archive_dir"), new_arch)
            self.assertEqual(Config(env2.dir).archive_dir, Path(new_arch))
            self.assertEqual(win.data["kpis"]["sessions"], 0, "重置后主界面数据应刷新为空")
            # 字体大小：默认「中」（比原始字号放大两档；原「中」档已降为新「小」），设置页可切 小 / 中 / 大 并立即保存
            from laishilu.dashboard_ui import FONT_SIZE_SCALE
            self.assertEqual(win._font_size, "medium")
            self.assertEqual(win.settings_texts.get("font_size"), "medium")
            self.assertAlmostEqual(win._fs, FONT_SIZE_SCALE["medium"])
            self.assertEqual(FONT_SIZE_SCALE["small"], 1.12)
            self.assertEqual(FONT_SIZE_SCALE["medium"], 1.24)
            self.assertEqual(FONT_SIZE_SCALE["large"], 1.36)
            self.assertLess(FONT_SIZE_SCALE["small"], FONT_SIZE_SCALE["medium"])
            self.assertLess(FONT_SIZE_SCALE["medium"], FONT_SIZE_SCALE["large"])
            self.assertTrue(click_dashboard_action(win, hwnd, "font:large",
                                                   wait=lambda: win._font_size == "large"))
            self.assertAlmostEqual(win._fs, FONT_SIZE_SCALE["large"])
            self.assertEqual(env2.cfg.get("ui_font_size"), "large")
            self.assertEqual(Config(env2.dir).get("ui_font_size"), "large")
            for _ in range(80):
                if win.settings_texts.get("font_size") == "large":
                    break
                time.sleep(0.05)
            self.assertEqual(win.settings_texts.get("font_size"), "large")
            self.assertTrue(click_dashboard_action(win, hwnd, "font:small",
                                                   wait=lambda: win._font_size == "small"))
            self.assertAlmostEqual(win._fs, FONT_SIZE_SCALE["small"])
            self.assertEqual(Config(env2.dir).get("ui_font_size"), "small")
            self.assertTrue(click_dashboard_action(win, hwnd, "font:medium",
                                                   wait=lambda: win._font_size == "medium"))
            self.assertAlmostEqual(win._fs, FONT_SIZE_SCALE["medium"])
            self.assertEqual(Config(env2.dir).get("ui_font_size"), "medium")
            # 返回主页面
            self.assertTrue(click_dashboard_action(win, hwnd, "back",
                                                   wait=lambda: win.view == "dashboard"))
        finally:
            close_dashboard_in_thread(win, th, tid)
            os.startfile = orig_startfile
            settings_ui._choose_folder = orig_choose
            settings_ui._msg_yes_no = orig_yesno
            settings_ui._msg_info = orig_info

        # 4) app.reset_data：暂停采集收尾当前会话 → 归档并清空 → 恢复采集
        cfg3 = Config(os.path.join(env.dir, "appdata"))
        app3 = LaishiluApp(cfg3)
        seed.seed_sample(app3.storage.conn)
        app3.storage.conn.commit()
        app3.collector.paused = False
        p3 = app3.reset_data()
        self.assertTrue(p3 and p3.exists())
        self.assertTrue(str(p3).startswith(str(cfg3.archive_dir)))
        self.assertFalse(app3.collector.paused)
        self.assertEqual(app3.storage.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 0)
        app3.shutdown()



    # ---------------------------------------------------------- FR-17
    def test_fr17_time_accounting_and_resilience(self):
        """时间统计准确性（游戏空闲/切换/锁屏/暂停、时钟跳变、校时偏移）与 Windows API 异常容错。"""
        cs2_path = r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe"
        note_path = r"C:\Windows\System32\notepad.exe"
        cs2 = win32.ForegroundInfo(pid=300, process_name="cs2.exe", exe_path=cs2_path,
                                   window_title="Counter-Strike 2", class_name="Valve001")
        note = win32.ForegroundInfo(pid=500, process_name="notepad.exe", exe_path=note_path,
                                    window_title="无标题 - 记事本", class_name="Notepad")

        def game_env(**overrides):
            e = make_env(game_scan_interval_sec=10, flush_interval_sec=30, **overrides)
            e.be.procs = [(300, "cs2.exe", cs2_path), (500, "notepad.exe", note_path)]
            e.be.fg = cs2
            return e

        def game_rows(e):
            return rows(e.st.conn,
                        "SELECT start_ts, end_ts, duration_sec, game_name FROM usage_events "
                        "WHERE game_name IS NOT NULL ORDER BY id")

        def run_rows(e):
            return rows(e.st.conn,
                        "SELECT start_ts, end_ts, running_sec, foreground_sec FROM game_runs ORDER BY id")

        def assert_game_consistent(e, label, start=None, end=None):
            evs = game_rows(e)
            runs = run_rows(e)
            fg_events = sum(int(r[2] or 0) for r in evs)
            fg_runs = sum(int(r[3] or 0) for r in runs)
            run_sec = sum(int(r[2] or 0) for r in runs)
            self.assertEqual(fg_events, fg_runs, f"{label}: usage_events 与 game_runs 前台时间应一致")
            for r in runs:
                st, et, rs, fg = (int(r[0]), int(r[1]), int(r[2]), int(r[3]))
                self.assertGreaterEqual(fg, 0, f"{label}: 前台时间不能为负")
                self.assertLessEqual(fg, rs, f"{label}: 前台不能超过总运行")
                self.assertEqual(rs, et - st, f"{label}: running_sec 应等于起止时间差")
            self.assertLessEqual(fg_events, run_sec + 1, f"{label}: 游戏前台不能超过游戏总运行时间")
            if evs or runs:
                lo = start if start is not None else min([int(r[0]) for r in evs + runs]) - 60
                hi = end if end is not None else max([int(r[1]) for r in evs + runs]) + 60
                d = report.build_report_data(e.st.conn, lo, hi)
                for g in d["games"]:
                    self.assertGreaterEqual(g["foreground_sec"], 0, label)
                    self.assertLessEqual(g["foreground_sec"], g["running_sec"], f"{label}: 报表前台<=运行")
                    self.assertEqual(g["foreground_sec"] + g["background_sec"], g["running_sec"],
                                     f"{label}: 报表前台+后台==总运行")

        # 1) 游戏前台进入空闲：活跃/前台截到真正空闲起点，空闲不计入游玩；进程仍运行计开启
        env = game_env(idle_threshold_sec=3)
        t0 = env.clock.t
        for i in range(4):  # t0..t0+15 活跃
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        env.be.idle = 5.0   # t0+20 时已空闲 5s → 真正空闲起点 t0+15
        env.clock.t = t0 + 20
        env.col.tick(env.clock.t)
        self.assertTrue(env.col.is_idle)
        self.assertEqual(game_rows(env), [(t0, t0 + 15, 15, "Counter-Strike 2")],
                         "游戏进入空闲应截到真正空闲起点，不能把空闲算成游玩")
        self.assertEqual(rows(env.st.conn, "SELECT COUNT(*) FROM usage_marks")[0][0], 0,
                         "游戏不写挂机标记（开启由 game_runs 记录）")
        env.col.flush(t0 + 20)
        self.assertEqual(run_rows(env), [(t0, t0 + 20, 20, 15)],
                         "空闲时游戏进程仍运行：running_sec 继续，foreground_sec 只到空闲起点")
        # 继续空闲再恢复游玩
        env.clock.t = t0 + 25
        env.be.idle = 10.0
        env.col.tick(env.clock.t)
        env.clock.t = t0 + 30
        env.be.idle = 0.0
        env.col.tick(env.clock.t)
        env.clock.t = t0 + 35
        env.col.tick(env.clock.t)
        env.clock.t = t0 + 40
        env.col.stop(env.clock.t)
        self.assertEqual([r[2] for r in game_rows(env)], [15, 10], "空闲后恢复应开新会话")
        self.assertEqual(sum(r[2] for r in run_rows(env)), 40)
        self.assertEqual(sum(r[3] for r in run_rows(env)), 25)
        assert_game_consistent(env, "游戏空闲")
        d = report.build_report_data(env.st.conn, t0 - 60, t0 + 120)
        g = next(x for x in d["games"] if x["game_name"] == "Counter-Strike 2")
        self.assertEqual((g["foreground_sec"], g["background_sec"], g["running_sec"]), (25, 15, 40))

        # 2) 游戏切换到其他软件：最后一个前台时间片正确结算（35s 会话 == 35s 前台）
        env = game_env()
        t0 = env.clock.t
        for i in range(7):  # t0..t0+30 cs2 前台
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        env.be.fg = note
        for i in range(7, 11):  # t0+35..t0+50 notepad（切换在 t0+35 检测到 → cs2 35s）
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        env.col.stop(t0 + 55)
        self.assertEqual(game_rows(env)[0][2], 35)
        self.assertEqual(run_rows(env)[0], (t0, t0 + 55, 55, 35))
        assert_game_consistent(env, "游戏切软件")

        # 3) 游戏进入锁屏：不再累计前台；解锁后继续；无挂机标记
        env = game_env()
        t0 = env.clock.t
        for i in range(4):  # t0..t0+15
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        env.be.locked = True
        env.clock.t = t0 + 20
        env.col.tick(env.clock.t)
        self.assertEqual(len(game_rows(env)), 1)
        self.assertEqual(game_rows(env)[0][2], 20, "锁屏检测时刻收尾最后一个前台时间片")
        for i in range(5, 7):  # 锁屏期间 +25/+30
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
        self.assertEqual(len(game_rows(env)), 1, "锁屏期间不应新增前台会话")
        env.col.flush(t0 + 30)
        self.assertEqual(run_rows(env), [(t0, t0 + 30, 30, 20)], "锁屏不累计前台游玩，但进程仍运行")
        self.assertEqual(rows(env.st.conn, "SELECT COUNT(*) FROM usage_marks")[0][0], 0)
        env.be.locked = False
        env.clock.t = t0 + 35
        env.col.tick(env.clock.t)
        env.clock.t = t0 + 40
        env.col.tick(env.clock.t)
        env.col.stop(t0 + 45)
        self.assertEqual([r[2] for r in game_rows(env)], [20, 10])
        self.assertEqual(run_rows(env)[0], (t0, t0 + 45, 45, 30))
        assert_game_consistent(env, "游戏锁屏")

        # 4) 暂停 / 恢复 / 退出：重复 flush 不重复累计，最后一个时间片只结算一次，区间不重叠
        env = game_env()
        t0 = env.clock.t
        for i in range(5):  # t0..t0+20
            env.clock.t = t0 + i * 5
            env.col.tick(env.clock.t)
            env.col.flush(env.clock.t)   # 多次 flush 不得重复累计前台
        self.assertEqual(game_rows(env), [(t0, t0 + 20, 20, "Counter-Strike 2")])
        self.assertEqual(run_rows(env), [(t0, t0 + 20, 20, 20)])
        env.clock.t = t0 + 25
        env.col.pause()
        env.col.pause()   # 幂等
        env.col.flush(t0 + 25)
        env.clock.t = t0 + 25
        env.col.flush(t0 + 25)
        self.assertEqual(game_rows(env), [(t0, t0 + 25, 25, "Counter-Strike 2")])
        self.assertEqual(run_rows(env), [(t0, t0 + 25, 25, 25)])
        env.clock.t = t0 + 35
        env.col.resume()
        for i in (35, 40):
            env.clock.t = t0 + i
            env.col.tick(env.clock.t)
        env.clock.t = t0 + 45
        env.col.stop()
        evs = game_rows(env)
        self.assertEqual([(r[0], r[1], r[2]) for r in evs], [(t0, t0 + 25, 25), (t0 + 35, t0 + 45, 10)])
        self.assertEqual([(r[0], r[1], r[2], r[3]) for r in run_rows(env)],
                         [(t0, t0 + 25, 25, 25), (t0 + 35, t0 + 45, 10, 10)])
        for a, b in zip(evs, evs[1:]):
            self.assertLessEqual(a[1], b[0], "会话区间不能重叠")
        assert_game_consistent(env, "暂停恢复")

        # 5) 系统时钟向后调整：已累计使用时间不减少，后续计时继续
        env = make_env()
        clock = env.clock
        clock.mono = float(clock.t)
        t0 = clock.t
        env.col.tick()
        for _ in range(6):
            clock.t += 5
            clock.mono += 5
            env.col.tick()
        env.col.flush()
        ev = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events")[0]
        self.assertEqual(ev[2], 30)
        last_dur = 30
        # 真实经过 5s，墙上时间却突然回拨 1 小时
        clock.mono += 5
        clock.t = clock.t + 5 - 3600
        env.col.tick()
        env.col.flush()
        ev = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events")[0]
        self.assertGreaterEqual(ev[2], last_dur, "时钟回拨后已累计时长不能减少")
        self.assertEqual(ev[2], 35)
        self.assertEqual(ev[1] - ev[0], ev[2])
        last_dur = ev[2]
        for _ in range(3):
            clock.mono += 5
            clock.t += 5
            env.col.tick()
            cur = rows(env.st.conn, "SELECT duration_sec FROM usage_events")[0][0]
            self.assertGreaterEqual(cur, last_dur)
            last_dur = cur
        env.col.stop()
        ev = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events")
        self.assertEqual(len(ev), 1, "时钟回拨不能错误拆分会话")
        self.assertEqual(ev[0], (t0 - 3600, t0 - 3600 + 50, 50))
        self.assertEqual(env.st.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0], 1)

        # 6) 系统时钟向前调整：不误判为睡眠/普通活跃；后台区间也不被拉长
        env = make_env()
        env.be.procs = [(100, "Code.exe", r"C:\Apps\Code.exe"),
                        (200, "WeChat.exe", r"C:\Program Files\Tencent\WeChat\WeChat.exe")]
        env.be.visible_pids = {200}
        clock = env.clock
        clock.mono = float(clock.t)
        t0 = clock.t
        env.col.tick()
        for _ in range(3):
            clock.t += 5
            clock.mono += 5
            env.col.tick()
        # 真实只过了 5s，墙钟向前跳 1 小时
        clock.t += 3605
        clock.mono += 5
        env.col.tick()
        evs = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events")
        self.assertEqual(len(evs), 1, "墙上时间向前跳变不能被当成睡眠而拆分会话")
        self.assertEqual(evs[0][2], 20, "向前跳变不能把 1 小时算成活跃")
        for _ in range(2):
            clock.t += 5
            clock.mono += 5
            env.col.tick()
        env.col.stop()
        evs = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events")
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0][2], 30)
        self.assertEqual(evs[0][1] - evs[0][0], 30)
        marks = rows(env.st.conn, "SELECT app_name, start_ts, end_ts FROM usage_marks WHERE kind='background'")
        self.assertEqual(len(marks), 1)
        self.assertEqual(marks[0][0], "微信")
        self.assertEqual(marks[0][2] - marks[0][1], 30, "后台区间也不能把时钟跳变算成开启时间")
        from laishilu.dashboard_ui import build_dashboard_data
        got = build_dashboard_data(env.st.conn, t0 - 3600, t0 + 7200)
        self.assertEqual(got["kpis"]["active_sec"], 30)
        self.assertEqual(got["kpis"]["background_sec"], 30)

        # 7) TimeSync 校时偏移正向/反向大幅变化：会话不拆、时长不失真
        env = make_env()
        wall = [float(env.clock.t)]
        mono = [float(env.clock.t)]
        ts = TimeSync(local_now=lambda: wall[0], monotonic_now=lambda: mono[0])
        env.col = Collector(env.cfg, ts, env.st, env.cat, backend=env.be)
        col = env.col
        col.tick()
        for _ in range(3):
            wall[0] += 5
            mono[0] += 5
            col.tick()
        ts._offset += 3600.0          # 模拟网络校时：offset 正向大幅调整
        wall[0] += 5
        mono[0] += 5
        col.tick()
        ts._offset -= 7200.0          # 反向大幅调整
        wall[0] += 5
        mono[0] += 5
        col.tick()
        col.stop()
        evs = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events")
        self.assertEqual(len(evs), 1, "校时偏移变化不能把进行中的会话当成睡眠拆分")
        self.assertEqual(evs[0][2], 25, "会话时长只按真实经过时间累计")
        self.assertEqual(evs[0][1] - evs[0][0], 25)
        self.assertEqual(ts.monotonic(), mono[0])

        # 8) Windows 空闲 API 异常：不能伪装成「刚操作过」而持续计为活跃；恢复后自动继续
        env = make_env()
        t0 = env.clock.t
        calls = {"idle": 0}

        def flaky_idle():
            calls["idle"] += 1
            if 2 <= calls["idle"] <= 10:   # 连续 9 次读取失败
                raise OSError("GetLastInputInfo failed")
            return 0.0

        env.be.get_idle_seconds = flaky_idle
        env.col.tick(t0)
        with self.assertLogs("laishilu.collector", level="WARNING") as cm:
            env.clock.t = t0 + 5
            env.col.tick(env.clock.t)   # 失败：未知状态保守收尾当前活跃会话
            for k in range(2, 8):       # 持续失败约 30s
                env.clock.t = t0 + k * 5
                env.col.tick(env.clock.t)
        self.assertTrue(any("get_idle_seconds" in m for m in cm.output), "API 失败应写入 warning 日志")
        env.col.flush(t0 + 40)
        evs = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events ORDER BY id")
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0][2], 5, "接口失败期间不能继续累计活跃时间")
        # 持续失败期间进程扫描 / 落库不停止：继续 tick 到接口恢复
        for k in (8, 9):
            env.clock.t = t0 + k * 5
            env.col.tick(env.clock.t)
        env.clock.t = t0 + 55
        env.col.tick(env.clock.t)       # 第 11 次成功 → 恢复采集，新会话
        env.clock.t = t0 + 60
        env.col.stop()
        evs = rows(env.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events ORDER BY id")
        self.assertEqual([(r[0], r[1], r[2]) for r in evs],
                         [(t0, t0 + 5, 5), (t0 + 55, t0 + 60, 5)],
                         "单次/持续接口故障不能导致采集器停止，恢复后应正常新开会话")
        # 锁屏 API 异常同样不默认视为未锁屏/活跃，且不伪造挂机标记
        env2 = make_env()
        t0 = env2.clock.t
        st2 = {"n": 0}

        def flaky_lock():
            st2["n"] += 1
            if st2["n"] == 2:
                raise OSError("OpenInputDesktop failed")
            return False

        env2.be.is_locked = flaky_lock
        env2.col.tick(t0)
        with self.assertLogs("laishilu.collector", level="WARNING") as cm2:
            env2.clock.t = t0 + 5
            env2.col.tick(env2.clock.t)
        self.assertTrue(any("is_locked" in m for m in cm2.output))
        env2.clock.t = t0 + 10
        env2.col.tick(env2.clock.t)
        env2.clock.t = t0 + 15
        env2.col.stop()
        evs2 = rows(env2.st.conn, "SELECT start_ts, end_ts, duration_sec FROM usage_events ORDER BY id")
        self.assertEqual([(r[0], r[1], r[2]) for r in evs2], [(t0, t0 + 5, 5), (t0 + 10, t0 + 15, 5)])
        self.assertEqual(rows(env2.st.conn, "SELECT COUNT(*) FROM usage_marks")[0][0], 0,
                         "API 异常不能伪造挂机标记")
        self.assertFalse(env2.col.is_locked)

        # 9) 报表口径：旧数据 game_runs 前台 < usage_events 前台时也不能出现 前台+后台 > 总运行
        env3 = make_env()
        t3 = env3.clock.t
        eid = env3.st.create_event("Counter-Strike 2", "cs2.exe", 300, "CS2", t3, category="game",
                                   game_name="Counter-Strike 2")
        env3.st.update_event(eid, t3 + 35, 35, 0)
        rid = env3.st.create_game_run("cs2.exe", 300, "Counter-Strike 2", "Steam", cs2_path, t3)
        env3.st.update_game_run(rid, t3 + 60, 60, 30)   # 旧口径遗留：前台 30 != 会话 35
        d3 = report.build_report_data(env3.st.conn, t3 - 60, t3 + 120)
        g3 = next(x for x in d3["games"] if x["game_name"] == "Counter-Strike 2")
        self.assertEqual((g3["foreground_sec"], g3["background_sec"], g3["running_sec"]), (35, 25, 60))
        self.assertEqual(g3["foreground_sec"] + g3["background_sec"], g3["running_sec"])

    # ---------------------------------------------------------- FR-18
    def test_fr18_custom_entry_path_scope(self):
        """用户自定义重命名：通用进程名（launcher.exe 等）只按 exe 路径生效，不误伤同名程序。"""
        env = make_env()
        tlou = r"F:\The Last of Us™ Part I\The Last of Us Part I\launcher.exe"
        mihoyo = r"F:\miHoYo Launcher\launcher.exe"
        # 模拟旧版本遗留：launcher.exe 被写成全局自定义条目（所有同名程序都会被认成 TLOU）
        conn = db.connect(env.cfg.db_path)
        conn.execute(
            "INSERT INTO catalog_entries(process_name, app_name, category, game_name, platform, source, updated_at) "
            "VALUES('launcher.exe','The Last of Us™ Part I','game','The Last of Us™ Part I','独立','user',0)")
        conn.commit()
        conn.close()
        cat = Catalog(env.cfg, db_path=env.cfg.db_path, scan_platforms=False)
        self.assertEqual(cat.resolve_game("launcher.exe", mihoyo), ("The Last of Us™ Part I", "独立"))
        self.assertTrue(catmod.is_generic_process("Launcher.exe"))

        # 清理旧全局规则失败时，不能只保存新路径规则或提前更改内存中的识别结果。
        env.st.conn.execute("CREATE TRIGGER fail_cleanup BEFORE DELETE ON catalog_entries "
                            "BEGIN SELECT RAISE(ABORT, 'cleanup failed'); END")
        try:
            with self.assertLogs("laishilu.catalog", level="ERROR"):
                self.assertEqual(cat.set_custom_entry("launcher.exe", "新规则", True, exe_path=tlou), 0)
            self.assertIsNone(env.st.get_meta("user_path_rules"))
            self.assertNotIn(tlou.lower(), cat.path_entries)
            self.assertIn("launcher.exe", cat.entries)
        finally:
            env.st.conn.execute("DROP TRIGGER fail_cleanup")

        # 按路径重命名（通用名）：只对 TLOU 的 launcher.exe 生效，并清掉遗留的全局条目
        n = cat.set_custom_entry("launcher.exe", "The Last of Us™ Part I", True, "game", exe_path=tlou)
        self.assertEqual(n, 1)
        self.assertEqual(cat.resolve_game("launcher.exe", tlou), ("The Last of Us™ Part I", "独立"))
        self.assertIsNone(cat.resolve_game("launcher.exe", mihoyo), "同名不同路径的启动器不应被认成游戏")
        self.assertEqual(cat.resolve_game("launcher.exe", tlou.replace("launcher.exe", "other.exe")), None)

        # 米哈游启动器 launcher.exe 不再命中游戏映射，走版本信息显示为软件「米哈游启动器」
        orig_ver = win32.get_file_version_strings
        win32.get_file_version_strings = lambda p: (
            {"FileDescription": "米哈游启动器", "ProductName": "米哈游启动器"}
            if p.lower().endswith("launcher.exe") else {})
        try:
            r = cat.resolve("launcher.exe", mihoyo, "米哈游启动器", "x")
            self.assertEqual((r.app_name, r.category, r.game_name), ("米哈游启动器", "other", None))
            # 通用名标成软件：同样只限路径
            self.assertEqual(cat.set_custom_entry("game.exe", "某软件", False, "work", exe_path=r"D:\Tools\game.exe"), 1)
            r2 = cat.resolve("game.exe", r"D:\Tools\game.exe", "某软件", "x")
            self.assertEqual((r2.app_name, r2.category), ("某软件", "work"))
            r3 = cat.resolve("game.exe", r"D:\Other\game.exe", "game.exe", "x")
            self.assertNotEqual(r3.app_name, "某软件", "其他路径的同名进程不应被误改名")
        finally:
            win32.get_file_version_strings = orig_ver

        # 持久化：全局表无 launcher.exe，meta.user_path_rules 存路径规则；重开 Catalog 仍生效
        conn = db.connect(env.cfg.db_path)
        self.assertEqual(rows(conn, "SELECT COUNT(*) FROM catalog_entries WHERE process_name='launcher.exe'"), [(0,)])
        rules = json.loads(db.meta_get(conn, "user_path_rules") or "{}")
        conn.close()
        self.assertEqual(len(rules), 2)
        self.assertIn(tlou.lower(), rules)
        cat2 = Catalog(env.cfg, db_path=env.cfg.db_path, scan_platforms=False)
        self.assertEqual(cat2.resolve_game("launcher.exe", tlou), ("The Last of Us™ Part I", "独立"))
        self.assertIsNone(cat2.resolve_game("launcher.exe", mihoyo))

        # 通用名未提供 exe 路径：拒绝写入，不回落为全局映射（避免再次污染）
        self.assertEqual(cat2.set_custom_entry("launcher.exe", "别的名字", False), 0)
        self.assertIsNone(cat2.entries.get("launcher.exe"))
        # 非通用进程名仍按进程名全局生效（原有行为不变）
        self.assertEqual(cat2.set_custom_entry("tlou-i.exe", "The Last of Us™ Part I", True, "game"), 1)
        self.assertEqual(cat2.resolve_game("tlou-i.exe", r"F:\X\tlou-i.exe"), ("The Last of Us™ Part I", "独立"))
        # 游戏榜的重命名目标必须由前台事件和运行记录共同确认。
        from laishilu.dashboard_ui import DashboardWindow, build_dashboard_data
        env.catalog = cat2
        win = DashboardWindow(env, env.st, now_fn=env.clock.now)
        t = env.clock.t
        for i, path in enumerate((tlou, mihoyo)):
            eid = env.st.create_event("同名", "launcher.exe", 10 + i, "", t + 10 * i,
                                      "game", "同名", exe_path=path)
            env.st.update_event(eid, t + 10 * (i + 1), 10)
        rid = env.st.create_game_run("launcher.exe", 10, "同名", "", tlou, t)
        env.st.update_game_run(rid, t + 10, 10, 10)
        env.st.set_app_path("launcher.exe", tlou, t + 20)
        single = build_dashboard_data(env.st.conn, t, t + 10)["games"][0]
        self.assertEqual(single["exe_path"], tlou)
        mixed = build_dashboard_data(env.st.conn, t, t + 20)
        self.assertEqual(mixed["games"][0]["exe_path"], "")
        self.assertFalse(win._apply_rename("launcher.exe", "错误改名", "game", old_name="同名"))
        target = mixed["recent"][0]
        self.assertEqual(target["exe_path"], mihoyo)
        self.assertTrue(win._apply_rename("launcher.exe", "启动器", "work", old_name="同名",
                                          exe_path=target["exe_path"]))
        self.assertEqual(rows(env.st.conn, "SELECT app_name FROM usage_events ORDER BY id"),
                         [("同名",), ("启动器",)])
        self.assertEqual(rows(env.st.conn, "SELECT game_name FROM game_runs"), [("同名",)])
        self.assertEqual(cat2.resolve("launcher.exe", mihoyo).app_name, "启动器")
        self.assertNotIn("launcher.exe", cat2.entries)

        # 软件榜合并了前台与后台，不能把另一条路径的开启时间归给唯一的重命名目标。
        mid = env.st.create_mark("启动器", "launcher.exe", 10, t, "background", exe_path=tlou)
        env.st.update_mark(mid, t + 10)
        app = build_dashboard_data(env.st.conn, t, t + 20)["top_apps"][0]
        self.assertEqual((app["open_sec"], app["exe_path"]), (20, ""))

        with self.subTest("v2 只读快照与数据库升级"):
            self._check_v2_upgrade()
        with self.subTest("两次进程扫描之间同名游戏复用 PID"):
            self._check_reused_game_pid()

    def _check_reused_game_pid(self):
        env = make_env(game_scan_interval_sec=10)
        t = env.clock.t
        first, second = r"D:\One\game.exe", r"D:\Two\game.exe"
        pid = os.getpid() + 1
        for name, path in (("甲", first), ("乙", second)):
            self.assertTrue(env.cat.set_custom_entry("game.exe", name, True, exe_path=path))
        for offset, path in ((0, first), (5, second), (10, second), (15, second)):
            env.clock.t = t + offset
            env.be.fg = win32.ForegroundInfo(pid=pid, process_name="game.exe", exe_path=path,
                                             window_title="game", class_name="Game")
            env.be.procs = [(pid, "game.exe", path)]
            env.col.tick(env.clock.t)
        env.col.stop(t + 20)
        self.assertEqual(rows(env.st.conn, "SELECT game_name, duration_sec FROM usage_events ORDER BY id"),
                         [("甲", 5), ("乙", 15)])
        self.assertEqual(rows(env.st.conn, "SELECT game_name, running_sec, foreground_sec "
                                         "FROM game_runs ORDER BY id"), [("甲", 5, 5), ("乙", 15, 15)])

    def _check_v2_upgrade(self):
        from laishilu.dashboard_ui import build_dashboard_data
        env = make_env()
        t = env.clock.t
        eid = env.st.create_event("旧软件", "launcher.exe", 1, "", t)
        env.st.update_event(eid, t + 10, 10)
        mid = env.st.create_mark("旧软件", "launcher.exe", 1, t + 10, "idle")
        env.st.update_mark(mid, t + 15)
        env.st.set_app_path("launcher.exe", r"D:\New\launcher.exe", t + 15)
        env.st.set_meta("schema_version", "2")
        env.st.close()
        path = env.cfg.db_path
        tables = ("usage_events", "usage_marks")
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("PRAGMA journal_mode=DELETE")
            for table in tables:
                conn.execute(f"ALTER TABLE {table} DROP COLUMN exe_path")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            data = build_dashboard_data(conn, t, t + 20)
            self.assertEqual(data["top_apps"][0]["open_sec"], 15)
            self.assertEqual([r["exe_path"] for r in data["recent"]], ["", ""])
            self.assertEqual(db.meta_get(conn, "schema_version"), "2")
            self.assertTrue(all(not db.has_exe_path(conn, table) for table in tables))
        for _ in range(2):
            with closing(db.init_db(path)) as conn:
                self.assertEqual(db.meta_get(conn, "schema_version"), "3")
                for table in tables:
                    self.assertEqual(rows(conn, f"SELECT app_name, exe_path FROM {table}"), [("旧软件", None)])
                self.assertEqual(report.build_report_data(conn, t, t + 20)["top_apps"][0]["open_sec"], 15)

    # ---------------------------------------------------------- FR-19
    def test_fr19_archive_retry(self):
        env = make_env(backup_enabled=False)
        self.addCleanup(env.st.close)
        env.st.set_meta("last_seen_year", "2025")
        now = local_ts(2027, 1, 1, 0, 6)
        real = env.st.annual_archive

        def fail_second(year, now):
            if year == 2026:
                raise OSError("archive drive offline")
            return real(year, now=now)

        scheduler = Scheduler(env.cfg, env.clock, env.st)
        with patch.object(env.st, "annual_archive", fail_second):
            with self.assertLogs("laishilu.scheduler", level="ERROR"):
                scheduler.tick(now)
        first = env.cfg.archive_dir / "usage_2025.db"
        stamp = first.stat().st_mtime_ns
        self.assertEqual(env.st.get_meta("last_seen_year"), "2026")
        scheduler = Scheduler(env.cfg, env.clock, env.st)
        with patch.object(env.st, "annual_archive", return_value=None):
            with self.assertLogs("laishilu.scheduler", level="ERROR"):
                scheduler.tick(now + 20)
        self.assertEqual(env.st.get_meta("last_seen_year"), "2026")
        self.assertIn("archive:usage_2026.db", scheduler.tick(now + 40))
        self.assertEqual(env.st.get_meta("last_seen_year"), "2027")
        self.assertEqual(first.stat().st_mtime_ns, stamp)
        self.assertFalse(scheduler.tick(now + 60))


    def test_fr20_cross_day(self):
        from laishilu.dashboard_ui import build_dashboard_data
        env = make_env(flush_interval_sec=300)
        st = env.st
        t = local_ts(2027, 1, 1)
        env.col.tick(t - 5)
        env.col.tick(t + 5)
        self.assertEqual(st.conn.execute("SELECT duration_sec FROM usage_events").fetchone()[0], 10)
        env.col.stop(t + 5)
        eid = st.create_event("游戏甲", "demo.exe", 3, "", t - 50, "game", "游戏甲")
        st.update_event(eid, t + 10, 60)
        rid = st.create_game_run("demo.exe", 3, "游戏甲", "Steam", "", t - 80)
        st.update_game_run(rid, t + 120, 200, 60)
        mark = st.create_mark("微信", "wechat.exe", 4, t - 30, "idle")
        st.update_mark(mark, t + 10)
        me = st.create_event("来时路", "来时路.exe", 5, "", t - 7)
        st.update_event(me, t + 13, 20)
        a, b, full = [build_dashboard_data(st.conn, lo, hi)
                      for lo, hi in [(t - 100, t), (t, t + 120), (t - 100, t + 120)]]
        self.assertEqual([d["kpis"]["active_sec"] for d in (a, b, full)], [55, 15, 70])
        self.assertEqual([d["kpis"]["idle_sec"] for d in (a, b, full)], [30, 10, 40])
        self.assertEqual([d["self_usage"]["active_sec"] for d in (a, b, full)], [7, 13, 20])
        self.assertEqual(full["monthly"][11], 55)
        self.assertEqual(full["monthly"][0], 15)
        self.assertEqual(full["kpis"]["active_days"], 2)
        self.assertEqual(full["kpis"]["peak_day_sec"], 55)
        self.assertEqual(full["hourly"][23], 55)
        self.assertEqual(full["hourly"][0], 15)
        self.assertEqual(sum(full["weekday"]), 70)
        self.assertEqual([d["games"][0]["launches"] for d in (a, b, full)], [1, 0, 1])
        self.assertEqual([d["games"][0]["running_sec"] for d in (a, b, full)], [80, 120, 200])
        self.assertEqual([d["games"][0]["foreground_sec"] for d in (a, b, full)], [50, 10, 60])
        self.assertEqual(len(b["recent"]), 3)
        self.assertTrue(all(r["start_ts"] == t for r in b["recent"]))
        self.assertEqual(sum(r["duration_sec"] for r in b["recent"]), 25)
        later = build_dashboard_data(st.conn, t + 10, t + 60)
        self.assertEqual(later["recent"], [])
        self.assertEqual(later["games"][0]["foreground_sec"], 0)
        self.assertEqual(later["games"][0]["background_sec"], 50)
        old = st.create_event("旧版", "old.exe", 6, "", t - 7)
        st.update_event(old, t + 10, 11, 6)
        pieces = [report.build_report_data(st.conn, lo, hi)["kpis"]
                  for lo, hi in [(t - 100, t), (t, t + 120)]]
        self.assertEqual(sum(p["active_sec"] for p in pieces), 81)
        self.assertEqual(sum(p["idle_sec"] for p in pieces), 46)

        # 旧数据只有整段累计值。先截查询区间、再按小时分组时，不能重复取整。
        legacy = make_env().st
        eid = legacy.create_event("旧版", "old.exe", 6, "", t - 3)
        legacy.update_event(eid, t + 2, 2, 3)
        partial = report.build_report_data(legacy.conn, t - 1, t + 2)
        self.assertEqual(partial["monthly"][11], 1)
        self.assertEqual(partial["monthly"][0], 1)
        self.assertEqual((partial["hourly"][23], partial["hourly"][0]), (1, 1))
        self.assertEqual(partial["kpis"]["active_days"], 2)


    def test_fr21_game_ranking(self):
        from laishilu.dashboard_ui import DashboardWindow
        env = make_env()
        t = env.clock.t
        for name, fg, total in (("仅后台", 0, 600), ("实际游玩", 10, 30)):
            rid = env.st.create_game_run("g.exe", 3, name, "", "", t)
            env.st.update_game_run(rid, t + total, total, fg)
            if fg:
                eid = env.st.create_event(name, "g.exe", 3, "", t, "game", name)
                env.st.update_event(eid, t + fg, fg)
        win = DashboardWindow(env, env.st, now_fn=env.clock.now)
        win.refresh()
        win._layout = {"games": ()}
        captured = []
        win._rank_rows = lambda dc, panel, rect, items, *a, **kw: captured.extend(
            (g["name"], kw["value_key"](g), kw["open_key"](g)) for g in items)
        win._draw_games(None)
        self.assertEqual(captured, [("实际游玩", 10, 30), ("仅后台", 0, 600)])
        self.assertEqual(win.data["kpis"]["game_sec"], 10)


    def test_fr22_title_privacy(self):
        """进程名缺失时仍记录，但窗口标题不能成为展示名。"""
        from laishilu.dashboard_ui import build_dashboard_data
        env = make_env()
        secret = "机密文档 - 客户名单 - https://private.example"
        resolved = env.cat.resolve("", "", secret, "DocumentWindow")
        self.assertTrue(resolved.track)
        self.assertNotEqual(resolved.app_name, secret)
        self.assertEqual(resolved.app_name, "未识别应用")
        eid = env.st.create_event(secret, "", 42, secret, env.clock.t)
        env.st.update_event(eid, env.clock.t + 60, 60)
        data = report.build_report_data(env.st.conn, env.clock.t - 1, env.clock.t + 120)
        dash = build_dashboard_data(env.st.conn, env.clock.t - 1, env.clock.t + 120)
        rendered = report.render_html(data, 2026, generated_ts=env.clock.t)
        for obj in (data, dash):
            self.assertNotIn(secret, json.dumps(obj, ensure_ascii=False))
        self.assertNotIn(secret, rendered)
        self.assertEqual(dash["recent"][0]["app_name"], "未识别应用")
        eid = env.st.create_event("来时路笔记.txt", "", 43, "", env.clock.t + 60)
        env.st.update_event(eid, env.clock.t + 80, 20)
        mid = env.st.create_mark("来时路笔记.txt", "", 43, env.clock.t + 80, "idle")
        env.st.update_mark(mid, env.clock.t + 90)
        dash = build_dashboard_data(env.st.conn, env.clock.t, env.clock.t + 120)
        self.assertEqual(dash["kpis"]["app_count"], 1)
        self.assertEqual([(a["app_name"], a["active_sec"], a["open_sec"]) for a in dash["top_apps"]],
                         [("未识别应用", 80, 90)])
        self.assertEqual(sum(dash["hourly"]), 80)
        self.assertNotIn("来时路笔记.txt", json.dumps(dash, ensure_ascii=False))


    def test_fr23_periodic_sync(self):
        """后台同步线程会重复检查，等待可由停止事件中断。"""
        env = make_env()
        app = LaishiluApp(env.cfg, backend=env.be)
        calls = {"time": 0, "catalog": 0}
        delays = []

        class FakeStop:
            rounds = 0

            def is_set(self):
                return False

            def wait(self, delay):
                delays.append(delay)
                self.rounds += 1
                return self.rounds >= 2

        class FakeTime:
            def maybe_sync(self):
                calls["time"] += 1
                return None

            def now(self):
                return env.clock.t

        class FakeCatalog:
            def sync(self, now=None):
                calls["catalog"] += 1
                return None

        app._stop = FakeStop()
        app.timesync = FakeTime()
        app.catalog = FakeCatalog()
        app.config.set("sync_check_interval_sec", 5)
        try:
            app._background_sync()
            self.assertEqual(calls, {"time": 2, "catalog": 2})
            self.assertEqual(delays, [5.0, 5.0])
            # 校时期间收到停止请求时，不得再开始一次联网目录同步。
            app._stop = threading.Event()
            with patch.object(app.timesync, "maybe_sync", side_effect=app._stop.set):
                app._background_sync()
            self.assertEqual(calls["catalog"], 2)
        finally:
            app.storage.close()


    def test_fr24_tray_retry(self):
        """托盘图标失败时使用非阻塞定时器重试，退出时清理定时器。"""
        from laishilu import tray
        app = tray.TrayApp(None)
        app.hwnd = 123
        timer = tray.TRAY_ICON_RETRY_TIMER
        with (patch.object(tray.shell32, "Shell_NotifyIconW", side_effect=[0, 0, 1, 0]) as notify,
              patch.object(tray.user32, "SetTimer", return_value=1) as start,
              patch.object(tray.user32, "KillTimer", return_value=1) as cancel,
              patch.object(tray.user32, "PostQuitMessage") as quit_loop,
              self.assertLogs("laishilu.tray", level="WARNING")):
            app._add_icon()
            self.assertFalse(app._icon_added)
            app._on_message(app.hwnd, tray.WM_TIMER, timer, 0)
            self.assertFalse(app._icon_added)
            start.assert_called_once_with(app.hwnd, timer, tray.TRAY_ICON_RETRY_MS, None)
            cancel.assert_not_called()
            app._on_message(app.hwnd, tray.WM_TIMER, timer, 0)
            self.assertTrue(app._icon_added)
            cancel.assert_called_once_with(app.hwnd, timer)
            self.assertEqual(app._icon_retry_timer, 0)

            # Explorer 重启时旧图标失效。重新注册若失败，退出应撤销新定时器。
            app._on_message(app.hwnd, app._taskbar_created, 0, 0)
            self.assertFalse(app._icon_added)
            self.assertEqual(start.call_count, 2)
            app._on_message(app.hwnd, tray.WM_DESTROY, 0, 0)
            quit_loop.assert_called_once_with(0)
            self.assertEqual(cancel.call_count, 2)
            self.assertEqual(app._icon_retry_timer, 0)
            # KillTimer 不会清空已排队的 WM_TIMER。
            app._on_message(app.hwnd, tray.WM_TIMER, timer, 0)
            self.assertEqual([c.args[0] for c in notify.call_args_list], [tray.NIM_ADD] * 4)


    def test_fr25_warm_paper_visual_style(self):
        """视觉改版集中在主题常量，暖纸色底与品牌标记不改变数据交互。"""
        from laishilu import dashboard_ui

        self.assertEqual(dashboard_ui.UI_STYLE_NAME, "warm-paper")
        self.assertEqual(dashboard_ui.C_BG, (248, 246, 241))
        self.assertEqual(dashboard_ui.C_ACCENT, (211, 96, 55))
        self.assertEqual(dashboard_ui.C_GRAD_BLUE_B, (35, 108, 108))
        self.assertNotEqual(dashboard_ui.C_BG, (245, 246, 248))
        self.assertGreaterEqual(dashboard_ui.C_CARD[0], dashboard_ui.C_BG[0])
        self.assertLess(sum(dashboard_ui.C_ACCENT), sum(dashboard_ui.C_CARD))
        src = (ROOT / "laishilu" / "dashboard_ui.py").read_text(encoding="utf-8")
        self.assertIn('self._text(dc, x0, 10, 30, 30, "来"', src)


# ================================================================ 报告输出
FR_META = {
    "test_fr01_autostart": ("FR-01", "开机自启：HKCU Run，pythonw 无窗口，无需管理员"),
    "test_fr02_timesync": ("FR-02", "联网校时：NTP 优先 → HTTPS 兜底 → 本机时钟回退"),
    "test_fr03_foreground_polling": ("FR-03", "前台窗口采集：切窗口 10 秒内落库"),
    "test_fr04_idle_not_active": ("FR-04", "空闲/后台标记：不计使用时长但记开启时长（空闲 5 分钟起标挂机区间；后台只给用过的或有可见窗口的软件标后台区间，同一软件多个进程合并为一条，无窗口的陌生系统组件 / 辅助进程不记，游戏安装目录内的辅助组件不单独记；恢复后开新会话）"),
    "test_fr05_lock_and_sleep": ("FR-05", "锁屏/睡眠：不产生活跃时长，醒后重新开始"),
    "test_fr06_game_identification": ("FR-06", "游戏识别：前台/后台/平台/自定义映射，启动器不算游戏"),
    "test_fr07_daily_backup": ("FR-07", "每日 gzip 备份 + 恢复校验 + 14 份轮转"),
    "test_fr08_annual_archive": ("FR-08", "年度归档快照：完整、只读、不覆盖"),
    "test_fr09_scheduler_year_end": ("FR-09", "跨年：12/31 预览、1/1 完整版、补生成、不覆盖已有报告"),
    "test_fr10_report_aggregation": ("FR-10", "报告：SQL 聚合与手算一致，单文件 HTML 无外链"),
    "test_fr11_tray_and_pause": ("FR-11", "托盘：暂停/恢复不落库，打开报告/数据目录，退出"),
    "test_fr12_compliance": ("FR-12", "红线：仅标准库、无保存弹窗、无管理员、无改系统时间"),
    "test_fr13_catalog_sync": ("FR-13", "识别库：30 天同步、上传体只含进程名、历史回填、断网静默"),
    "test_fr14_autostart_prompt_and_settings": ("FR-14", "开机自启：首次弹窗询问（默认「否」）、不自动开启、设置界面开关与提示"),
    "test_fr15_dashboard_window": ("FR-15", "主界面：展示已记录数据、今日/本周/本月/今年切换、按钮（刷新/数据目录/设置）、前后台刷新（后台只记录不刷新，切前台立即刷新）、跨零点定时刷新切到新的一天、写版本号与数据同快照（查询后落库的写入下一次刷新就能看到）、手动刷新、挂机/后台标记行、开启时长、单实例唤起；"
                                           "可拖拽缩放 + 自适应布局 + GDI+ 矢量抗锯齿 + 内置思源黑体；离屏双缓冲不闪烁、帧缓存只重绘变化面板；"
                                           "排除自身（角落展示）；独立游戏排行榜"),
    "test_fr16_settings_data_archive_reset": ("FR-16", "设置页（整合在主界面窗口内，右上角返回）：显示当前数据位置并可打开文件夹；"
                                                        "存档位置可更改；重置数据先提示新存档路径，确认后归档为只读新存档并开始新记录；"
                                                        "字体大小可调（小/中/大，默认中 = 整体放大一档，立即生效并保存）"),
    "test_fr17_time_accounting_and_resilience": ("FR-17", "时间统计准确性与异常容错：游戏空闲/切窗口/锁屏/暂停恢复时前台时间片统一结算、"
                                                           "usage_events 与 game_runs 口径一致、前台+后台==总运行；系统时钟前后跳变与校时偏移不减少/不虚增时长；"
                                                           "空闲/锁屏 API 失败保守处理并记日志，不停止采集"),
    "test_fr18_custom_entry_path_scope": ("FR-18", "自定义重命名按路径限定：通用进程名（launcher.exe / game.exe 等）"
                                                         "只对具体 exe 路径生效，不写全局进程名映射、不按进程名回填历史，"
                                                         "同名不同路径的程序互不误认；非通用进程名保持原全局识别行为"),
    "test_fr19_archive_retry": ("FR-19", "年度归档失败后逐年重试，跨重启续传且不覆盖已完成的存档"),
    "test_fr20_cross_day": ("FR-20", "跨日月年按交集计时，游戏不重复计启动，旧记录分段不丢秒"),
    "test_fr21_game_ranking": ("FR-21", "游戏榜按前台时长排名，纯后台游戏显示使用 0 秒"),
    "test_fr22_title_privacy": ("FR-22", "进程名缺失时以通用标签记录，窗口标题不进入主界面或年度报告"),
    "test_fr23_periodic_sync": ("FR-23", "后台校时与识别库同步定期检查，停止时可中断等待"),
    "test_fr24_tray_retry": ("FR-24", "托盘图标添加失败后非阻塞重试，成功或退出时清理定时器"),
    "test_fr25_warm_paper_visual_style": ("FR-25", "主界面视觉主题：暖纸色背景、深墨文字、珊瑚橙主强调、青绿色辅助色与矢量品牌标记"),
}


def run_acceptance() -> unittest.TestResult:
    suite = unittest.TestLoader().loadTestsFromTestCase(AcceptanceTests)
    runner = unittest.TextTestRunner(verbosity=2, stream=sys.stdout)
    result = runner.run(suite)
    # subTest 的 id 会在方法名后附加说明，失败仍属于对应的 FR。
    failed = {t.id().split(" ", 1)[0].rsplit(".", 1)[-1] for t, _ in result.failures + result.errors}
    skipped = {t.id().split(" ", 1)[0].rsplit(".", 1)[-1] for t, _ in result.skipped}
    lines = ["# 验收结果（FR-01 ~ FR-25）", "",
             f"- 运行时间：{datetime.now():%Y-%m-%d %H:%M:%S}",
             f"- Python：{sys.version.split()[0]}",
             f"- 结果：{sum(1 for n in FR_META if n not in failed and n not in skipped)}/{len(FR_META)} 通过",
             "", "| FR | 验收内容 | 结果 |", "|---|---|---|"]
    for name, (fid, desc) in FR_META.items():
        status = "FAIL" if name in failed else ("SKIP" if name in skipped else "PASS")
        lines.append(f"| {fid} | {desc} | {status} |")
    if result.failures or result.errors:
        lines += ["", "## 失败详情", ""]
        for test, tb in result.failures + result.errors:
            lines.append(f"### {test.id().split('.')[-1]}")
            lines.append("```")
            lines.append(tb.strip()[-3000:])
            lines.append("```")
    (ROOT / "acceptance_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n验收结果已写入 {ROOT / 'acceptance_report.md'}")
    return result


if __name__ == "__main__":
    res = run_acceptance()
    sys.exit(0 if res.wasSuccessful() else 1)
