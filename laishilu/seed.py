"""示例/演示数据。

- SAMPLE_EVENTS / SAMPLE_GAME_RUNS：给聚合 SQL 与验收脚本做参照的几条假数据。
- seed_sample(conn)：写入上面几条假数据。
- seed_demo_year(conn, year)：生成一整年的演示数据（确定性随机），用于本地预览报告效果。
"""
from __future__ import annotations

import random
import sqlite3
from datetime import datetime, timedelta


def _ts(y: int, mo: int, d: int, h: int = 0, mi: int = 0, s: int = 0) -> int:
    return int(datetime(y, mo, d, h, mi, s).timestamp())


# 参照用假数据（2026 年）
SAMPLE_EVENTS = [
    # 周一上午：VS Code 工作 50 分钟
    dict(app_name="Visual Studio Code", process_name="Code.exe", pid=4100, window_title="collector.py - laishilu - Visual Studio Code",
         start_ts=_ts(2026, 1, 5, 9, 0, 0), end_ts=_ts(2026, 1, 5, 9, 50, 0), duration_sec=3000, idle_sec=0, category="work", game_name=None),
    # 微信聊天 15 分钟
    dict(app_name="微信", process_name="WeChat.exe", pid=5200, window_title="微信",
         start_ts=_ts(2026, 1, 5, 9, 50, 0), end_ts=_ts(2026, 1, 5, 10, 5, 0), duration_sec=900, idle_sec=0, category="communication", game_name=None),
    # Chrome 浏览 40 分钟，其中 5 分钟空闲
    dict(app_name="Google Chrome", process_name="chrome.exe", pid=6300, window_title="Python 3.11 文档",
         start_ts=_ts(2026, 1, 5, 10, 5, 0), end_ts=_ts(2026, 1, 5, 10, 50, 0), duration_sec=2400, idle_sec=300, category="browsing", game_name=None),
    # 晚上 CS2 游戏 1 小时 20 分钟
    dict(app_name="Counter-Strike 2", process_name="cs2.exe", pid=7400, window_title="Counter-Strike 2",
         start_ts=_ts(2026, 1, 5, 20, 0, 0), end_ts=_ts(2026, 1, 5, 21, 20, 0), duration_sec=4800, idle_sec=0, category="game", game_name="Counter-Strike 2"),
    # 原神 45 分钟
    dict(app_name="原神", process_name="YuanShen.exe", pid=8500, window_title="原神",
         start_ts=_ts(2026, 1, 6, 21, 0, 0), end_ts=_ts(2026, 1, 6, 21, 45, 0), duration_sec=2700, idle_sec=0, category="game", game_name="原神"),
    # 未识别进程（等待 catalog 同步后回填）
    dict(app_name="MysteryTool.exe", process_name="MysteryTool.exe", pid=9600, window_title="MysteryTool",
         start_ts=_ts(2026, 1, 6, 14, 0, 0), end_ts=_ts(2026, 1, 6, 14, 10, 0), duration_sec=600, idle_sec=0, category="other", game_name=None),
]

SAMPLE_GAME_RUNS = [
    dict(process_name="cs2.exe", pid=7400, game_name="Counter-Strike 2", platform="Steam",
         exe_path=r"D:\SteamLibrary\steamapps\common\Counter-Strike Global Offensive\game\bin\win64\cs2.exe",
         start_ts=_ts(2026, 1, 5, 19, 55, 0), end_ts=_ts(2026, 1, 5, 21, 25, 0), running_sec=5400, foreground_sec=4800),
    dict(process_name="YuanShen.exe", pid=8500, game_name="原神", platform="独立",
         exe_path=r"D:\Genshin Impact\Game\YuanShen.exe",
         start_ts=_ts(2026, 1, 6, 20, 40, 0), end_ts=_ts(2026, 1, 6, 21, 50, 0), running_sec=4200, foreground_sec=2700),
]

_EVENT_COLS = ("app_name", "process_name", "pid", "window_title", "start_ts", "end_ts",
               "duration_sec", "idle_sec", "category", "game_name")
_GAME_COLS = ("process_name", "pid", "game_name", "platform", "exe_path",
              "start_ts", "end_ts", "running_sec", "foreground_sec")


def seed_sample(conn: sqlite3.Connection) -> None:
    """写入 SAMPLE_EVENTS / SAMPLE_GAME_RUNS（调用方负责 commit）。"""
    conn.executemany(
        f"INSERT INTO usage_events({','.join(_EVENT_COLS)}) VALUES({','.join('?' * len(_EVENT_COLS))})",
        [tuple(e[c] for c in _EVENT_COLS) for e in SAMPLE_EVENTS],
    )
    conn.executemany(
        f"INSERT INTO game_runs({','.join(_GAME_COLS)}) VALUES({','.join('?' * len(_GAME_COLS))})",
        [tuple(g[c] for c in _GAME_COLS) for g in SAMPLE_GAME_RUNS],
    )


# 演示年度用的软件池：(app_name, process_name, category, weight, min_min, max_min)
_DEMO_APPS = [
    ("Visual Studio Code", "Code.exe", "work", 9, 15, 120),
    ("Google Chrome", "chrome.exe", "browsing", 10, 5, 60),
    ("微信", "WeChat.exe", "communication", 10, 2, 30),
    ("QQ", "QQ.exe", "communication", 4, 3, 25),
    ("Microsoft Word", "WINWORD.EXE", "work", 4, 10, 60),
    ("WPS Office", "wps.exe", "work", 4, 8, 50),
    ("Microsoft Excel", "EXCEL.EXE", "work", 3, 8, 45),
    ("Microsoft Edge", "msedge.exe", "browsing", 3, 5, 40),
    ("网易云音乐", "cloudmusic.exe", "entertainment", 4, 10, 60),
    ("PotPlayer", "PotPlayerMini64.exe", "entertainment", 3, 15, 90),
    ("哔哩哔哩", "bilibili.exe", "entertainment", 3, 10, 50),
    ("Steam", "steam.exe", "entertainment", 3, 2, 15),
    ("文件资源管理器", "explorer.exe", "other", 3, 1, 10),
    ("记事本", "notepad.exe", "other", 2, 2, 15),
    ("MysteryTool.exe", "MysteryTool.exe", "other", 1, 3, 10),
]

# 演示年度用的游戏池：(game_name, process_name, platform, weight, min_min, max_min)
_DEMO_GAMES = [
    ("Counter-Strike 2", "cs2.exe", "Steam", 6, 30, 120),
    ("原神", "YuanShen.exe", "独立", 5, 20, 90),
    ("英雄联盟", "League of Legends.exe", "WeGame", 4, 25, 80),
    ("黑神话：悟空", "b1-Win64-Shipping.exe", "Steam", 2, 30, 100),
    ("永劫无间", "NarakaBladepoint.exe", "Steam", 3, 20, 70),
]


def seed_demo_year(conn: sqlite3.Connection, year: int = 2026, seed: int = 7) -> int:
    """生成一整年的演示数据，返回写入的 usage_events 行数。调用方负责 commit。"""
    rng = random.Random(seed)
    events: list[tuple] = []
    games: list[tuple] = []
    start_day = datetime(year, 1, 1)
    end_day = datetime(year + 1, 1, 1)
    day = start_day
    while day < end_day:
        # 约 85% 的日子会开机使用；周末略少
        p_active = 0.80 if day.weekday() >= 5 else 0.90
        if rng.random() > p_active:
            day += timedelta(days=1)
            continue
        # 当天的时间线：从 8:00~10:00 之间开始，到 22:30 前结束
        cursor = day + timedelta(hours=rng.uniform(8.0, 10.5))
        day_end = day + timedelta(hours=22.5)
        n_sessions = rng.randint(4, 11)
        apps = [a for a in _DEMO_APPS if a[1] != "explorer.exe"]
        weights = [a[3] for a in apps]
        for _ in range(n_sessions):
            if cursor >= day_end:
                break
            app = rng.choices(apps, weights=weights, k=1)[0]
            app_name, proc, cat, _w, lo, hi = app
            dur_min = rng.uniform(lo, hi)
            dur = int(dur_min * 60)
            if cursor + timedelta(seconds=dur) > day_end:
                dur = int((day_end - cursor).total_seconds())
            if dur < 60:
                break
            start_ts = int(cursor.timestamp())
            end_ts = start_ts + dur
            idle = int(dur * 0.05) if rng.random() < 0.15 else 0
            events.append((app_name, proc, rng.randint(2000, 9000), app_name, start_ts, end_ts,
                           dur - idle, idle, cat, None))
            cursor += timedelta(seconds=dur + rng.randint(120, 900))
        # 晚上可能玩游戏
        if rng.random() < (0.42 if day.weekday() >= 4 else 0.25):
            g = rng.choices(_DEMO_GAMES, weights=[x[3] for x in _DEMO_GAMES], k=1)[0]
            game_name, proc, platform, _w, lo, hi = g
            dur = int(rng.uniform(lo, hi) * 60)
            g_start = day + timedelta(hours=rng.uniform(19.5, 21.0))
            if g_start + timedelta(seconds=dur) > day + timedelta(hours=23.5):
                dur = int((day + timedelta(hours=23.5) - g_start).total_seconds())
            if dur > 300:
                gs = int(g_start.timestamp())
                ge = gs + dur
                idle = int(dur * 0.04) if rng.random() < 0.2 else 0
                events.append((game_name, proc, rng.randint(3000, 9000), game_name, gs, ge,
                               dur - idle, idle, "game", game_name))
                back = int(dur * rng.uniform(0.05, 0.2))  # 启动器/加载/挂机等后台时间
                games.append((proc, rng.randint(3000, 9000), game_name, platform, "", gs - back, ge + back,
                              dur + 2 * back, dur - idle))
        day += timedelta(days=1)
    conn.executemany(
        f"INSERT INTO usage_events({','.join(_EVENT_COLS)}) VALUES({','.join('?' * len(_EVENT_COLS))})",
        events,
    )
    conn.executemany(
        f"INSERT INTO game_runs({','.join(_GAME_COLS)}) VALUES({','.join('?' * len(_GAME_COLS))})",
        games,
    )
    return len(events)
