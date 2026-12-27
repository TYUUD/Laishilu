"""report：SQL 聚合 + 单文件静态 HTML 年度报告（内嵌 CSS/SVG，无外链、离线可看）。"""
from __future__ import annotations

import html
import math
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from . import __app_name__
from . import db as _db
from .catalog import GENERIC_PROCESS_NAMES, UNKNOWN_APP_NAME, is_generic_process
from . import taxonomy as _taxonomy
from .config import CATEGORIES

# 「来时路」自身的记录不进入任何统计 / 排行榜（主界面只在角落单独展示自身时长）
SELF_MATCH_SQL = (
    "(COALESCE(process_name, '') IN ('来时路.exe', 'Laishilu.exe', 'laishilu.exe') "
    "OR app_name = '来时路' OR (TRIM(process_name) != '' AND app_name LIKE '来时路%'))"
)
NOT_SELF_SQL = f"AND NOT {SELF_MATCH_SQL}"

CAT_COLORS = _taxonomy.CATEGORY_COLORS
WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
GAME_COLOR = "#8b5cf6"


def safe_app_name(app_name, process_name: str = "") -> str:
    """返回可展示的应用名。

    旧版本在进程名为空时可能把窗口标题写进 ``app_name``。这类历史行仍应计入
    时长，但不能把标题当作应用名显示在主界面或报告里。
    """
    name = str(app_name or "").strip()
    if not str(process_name or "").strip():
        return UNKNOWN_APP_NAME if name else ""
    return name


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def fmt_duration(sec: float) -> str:
    sec = int(max(0, round(sec or 0)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} 小时 {m} 分钟"
    if m:
        return f"{m} 分钟"
    return f"{s} 秒"


def fmt_hours(sec: float) -> str:
    return f"{(sec or 0) / 3600:.1f} 小时"


def fmt_num(v: float) -> str:
    v = float(v)
    if v >= 100 or v == int(v):
        return f"{v:.0f}"
    return f"{v:.1f}"


def local_date_str(ts: int) -> str:
    return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d")


# ---------------------------------------------------------------- 聚合
def _portion_sql(column: str) -> str:
    """?1、?2 为查询起止。对旧数据按两端累计值之差分摊，避免跨界舍入丢秒。"""
    return f"""CASE
        WHEN start_ts >= ?1 AND COALESCE(end_ts, start_ts) <= ?2 THEN {column}
        WHEN end_ts > start_ts THEN
            {column} * (MIN(end_ts, ?2) - start_ts) / (end_ts - start_ts)
          - {column} * (MAX(start_ts, ?1) - start_ts) / (end_ts - start_ts)
        ELSE 0 END"""


# 旧记录可能以窗口标题作为应用名。先替换再计数、分组和取前 15 名，保留自身的固定名称。
DISPLAY_NAMES_SQL = f"""
    CASE WHEN TRIM(process_name) = '' AND app_name != '{__app_name__}'
         THEN '{UNKNOWN_APP_NAME}' ELSE app_name END AS app_name,
    CASE WHEN TRIM(process_name) = '' AND game_name IS NOT NULL
         THEN '{UNKNOWN_APP_NAME}' ELSE game_name END AS game_name"""


def events_with_paths(conn=None):
    """按交集读取前台会话。未迁移的 v2 快照没有路径列，直接返回空值。"""
    path = "exe_path" if conn is not None and _db.has_exe_path(conn, "usage_events") else "NULL"
    return f"""(
        SELECT id, {DISPLAY_NAMES_SQL}, process_name, category, {path} AS exe_path,
               MAX(start_ts, ?1) AS start_ts, MIN(COALESCE(end_ts, start_ts), ?2) AS end_ts,
               {_portion_sql('duration_sec')} AS duration_sec,
               {_portion_sql('idle_sec')} AS idle_sec
        FROM usage_events
        WHERE start_ts < ?2 AND (start_ts >= ?1 OR end_ts > ?1)
    )"""


EVENTS_SQL = events_with_paths()


def marks_with_paths(conn):
    """后台和挂机标记与前台会话共用展示名及时间边界。"""
    path = "exe_path" if _db.has_exe_path(conn, "usage_marks") else "NULL"
    return f"""(
        SELECT id, {DISPLAY_NAMES_SQL}, process_name, category, {path} AS exe_path, kind,
               MAX(start_ts, ?1) AS start_ts, MIN(end_ts, ?2) AS end_ts
        FROM usage_marks
        WHERE start_ts < ?2 AND end_ts > ?1 AND end_ts > start_ts
    )"""


# 前两个参数为查询区间。混合进程中优先返回通用进程名，避免右键按普通进程名全局改名。
_GENERIC_NAMES = tuple(sorted(GENERIC_PROCESS_NAMES))
_GENERIC_PARAMS = ", ".join(f"?{i}" for i in range(3, 3 + len(_GENERIC_NAMES)))
_PATH_SQL = "REPLACE(COALESCE(exe_path, ''), '/', char(92)) COLLATE NOCASE"
RANK_IDENTITY_SQL = f"""
    COALESCE(MAX(CASE WHEN LOWER(process_name) IN ({_GENERIC_PARAMS}) THEN process_name END),
             MAX(process_name)) AS process_name,
    CASE WHEN MIN({_PATH_SQL}) = MAX({_PATH_SQL}) THEN MAX(exe_path) END AS exe_path"""


def _rank_identity(primary, secondary=None) -> tuple[str, str]:
    """合并前台和运行记录时，通用进程必须在两侧都能确定同一路径。"""
    proc, path = primary["process_name"] or "", primary["exe_path"] or ""
    if secondary is None:
        return proc, path
    other = secondary["process_name"] or ""
    if is_generic_process(proc) or is_generic_process(other):
        if (proc.lower() != other.lower()
                or path.replace("/", "\\").lower() != (secondary["exe_path"] or "").replace("/", "\\").lower()):
            return (proc if is_generic_process(proc) else other), ""
    return proc or other, path


def _activity_buckets(conn, rng):
    """按本地时间逐小时切分，跨午夜、月末和年末都按实际占用秒数归属。"""
    monthly, hourly, weekday = [0] * 12, [0] * 24, [0] * 7
    daily = {}
    # 每个分界都从原始起点计算累计值，不能把已取整的区间秒数再按比例切一次。
    for start, end, duration in conn.execute(
            f"SELECT start_ts, end_ts, duration_sec FROM usage_events "
            f"WHERE start_ts < ?2 AND end_ts > ?1 AND end_ts > start_ts AND duration_sec > 0 "
            f"{NOT_SELF_SQL}", rng):
        pos, limit = max(start, rng[0]), min(end, rng[1])
        used = duration * (pos - start) // (end - start)
        while pos < limit:
            lt = time.localtime(pos)
            stop = min(limit, pos + 3600 - lt.tm_min * 60 - lt.tm_sec)
            cumulative = duration * (stop - start) // (end - start)
            sec = cumulative - used
            if sec:
                day = (lt.tm_year, lt.tm_mon, lt.tm_mday)
                daily[day] = daily.get(day, 0) + sec
                monthly[lt.tm_mon - 1] += sec
                weekday[lt.tm_wday] += sec
                hourly[lt.tm_hour] += sec
            pos, used = stop, cumulative
    peak = max(daily, key=daily.get, default=None)
    return monthly, hourly, weekday, len(daily), (
        "%04d-%02d-%02d" % peak if peak else None), daily.get(peak, 0)


def build_report_data(conn: sqlite3.Connection, start_ts: int, end_ts: int) -> dict:
    """统计半开区间 [start_ts, end_ts) 中的使用时间和开启时间。"""
    rng = (int(start_ts), int(end_ts))
    _custom = _taxonomy.load_custom(conn)
    cat_labels = _taxonomy.labels(_custom)
    cat_colors = _taxonomy.colors(_custom)

    # 挂机 / 后台标记区间（usage_marks）：只算「开启时长」，不算使用（活跃）时长
    rank_params = rng + _GENERIC_NAMES
    mark_rows = conn.execute(
        f"SELECT app_name, {RANK_IDENTITY_SQL}, "
        "SUM(CASE WHEN kind = 'idle' THEN end_ts - start_ts ELSE 0 END) AS idle, "
        "SUM(CASE WHEN kind = 'background' THEN end_ts - start_ts ELSE 0 END) AS background "
        f"FROM {marks_with_paths(conn)} WHERE NOT {SELF_MATCH_SQL} GROUP BY app_name", rank_params)
    marks_by_app = {r["app_name"]: r for r in mark_rows}

    k = conn.execute(
        f"SELECT COUNT(*) AS sessions, COALESCE(SUM(duration_sec),0) AS active_sec, "
        f"COALESCE(SUM(idle_sec),0) AS idle_sec, "
        f"COUNT(DISTINCT CASE WHEN game_name IS NULL THEN app_name END) AS app_count, "
        f"COUNT(DISTINCT game_name) AS game_count, "
        f"SUM(CASE WHEN game_name IS NOT NULL THEN duration_sec ELSE 0 END) AS game_sec "
        f"FROM {EVENTS_SQL} WHERE NOT {SELF_MATCH_SQL}", rng).fetchone()

    # 区间自然天数
    first_day = datetime.fromtimestamp(int(start_ts)).date()
    last_day = datetime.fromtimestamp(max(int(start_ts), int(end_ts) - 1)).date()
    calendar_days = max(1, (last_day - first_day).days + 1)

    monthly, hourly, weekday, active_days, peak_day, peak_sec = _activity_buckets(conn, rng)
    kpis = {
        "active_sec": int(k["active_sec"] or 0),
        # 空闲未计入 = 旧数据里会话自带的 idle_sec（兼容历史记录）+ 新的挂机标记区间
        "idle_sec": int(k["idle_sec"] or 0) + sum(v["idle"] for v in marks_by_app.values()),
        "background_sec": sum(v["background"] for v in marks_by_app.values()),
        "sessions": int(k["sessions"] or 0),
        "app_count": int(k["app_count"] or 0),
        "game_count": int(k["game_count"] or 0),
        "game_sec": int(k["game_sec"] or 0),
        "active_days": active_days,
        "calendar_days": calendar_days,
        "avg_active_sec": (k["active_sec"] or 0) / max(1, active_days),
        "peak_day": peak_day,
        "peak_day_sec": peak_sec,
    }

    events = events_with_paths(conn)
    top_apps = []
    for r in conn.execute(
            f"SELECT app_name, MAX(category) AS category, {RANK_IDENTITY_SQL}, "
            f"SUM(duration_sec) AS active_sec, COUNT(*) AS sessions "
            f"FROM {events} WHERE game_name IS NULL {NOT_SELF_SQL} "
            f"GROUP BY app_name ORDER BY active_sec DESC, app_name LIMIT 15", rank_params):
        active = int(r["active_sec"] or 0)
        m = marks_by_app.get(r["app_name"])
        idle_m, bg_m = (m["idle"], m["background"]) if m else (0, 0)
        proc, path = _rank_identity(r, m)
        top_apps.append({
            "app_name": safe_app_name(r["app_name"], r["process_name"]), "category": r["category"] or "other",
            "process_name": proc, "exe_path": path,
            "active_sec": active, "sessions": int(r["sessions"] or 0),
            # 开启 = 使用（前台未空闲活跃）+ 挂机 + 后台运行
            "idle_sec": idle_m, "background_sec": bg_m,
            "open_sec": active + idle_m + bg_m,
        })

    categories = [
        {"category": r["category"] or "other", "active_sec": int(r["active_sec"] or 0),
         "sessions": int(r["sessions"] or 0)}
        for r in conn.execute(
            f"SELECT category, SUM(duration_sec) AS active_sec, COUNT(*) AS sessions "
            f"FROM {EVENTS_SQL} WHERE NOT {SELF_MATCH_SQL} GROUP BY category ORDER BY active_sec DESC", rng)
    ]

    # 游戏：前台以 usage_events 里的游戏会话时长为准（与采集器统一口径）；
    # 后台 = 进程总运行时长 - 前台，保证「前台 + 后台 = 总运行」「前台 <= 总运行」，
    # 同时兼容旧数据里 game_runs.foreground_sec 与 usage_events 不一致的情况。
    fg_rows = conn.execute(
        f"SELECT game_name, {RANK_IDENTITY_SQL}, SUM(duration_sec) AS fg_sec, COUNT(*) AS sessions "
        f"FROM {events} WHERE game_name IS NOT NULL {NOT_SELF_SQL} GROUP BY game_name", rank_params).fetchall()
    # 启动次数按启动时刻计算，跨界延续不重复计次。旧库缺少前台明细时才分摊累计前台秒数。
    run_rows = conn.execute(f"""
        SELECT game_name, MAX(platform) AS platform, {RANK_IDENTITY_SQL},
               SUM({_portion_sql('running_sec')}) AS run_sec,
               SUM(CASE WHEN (start_ts < ?1 OR end_ts > ?2) AND EXISTS (
                   SELECT 1 FROM usage_events e WHERE e.game_name = r.game_name
                   AND e.start_ts < r.end_ts AND e.end_ts > r.start_ts
               ) THEN 0 ELSE {_portion_sql('foreground_sec')} END) AS run_fg_sec,
               SUM(start_ts >= ?1) AS launches
        FROM game_runs r WHERE start_ts < ?2 AND (start_ts >= ?1 OR end_ts > ?1)
        GROUP BY game_name""", rank_params).fetchall()
    runs = {r["game_name"]: r for r in run_rows}
    games: list[dict] = []
    for r in fg_rows:
        name = r["game_name"]
        safe_name = safe_app_name(name, r["process_name"])
        fg = max(0, int(r["fg_sec"] or 0))
        run = runs.pop(name, None)
        if run:
            proc, path = _rank_identity(run, r)
            run_sec = max(0, int(run["run_sec"] or 0))
            running = max(run_sec, fg)
            fg = min(fg, running)
            bg = running - fg
            games.append({
                "game_name": safe_name, "platform": (run["platform"] if run["platform"] else ""),
                "process_name": proc, "exe_path": path,
                "foreground_sec": fg, "background_sec": bg, "running_sec": running,
                "open_sec": running,
                "sessions": int(r["sessions"] or 0), "launches": int(run["launches"] or 0),
            })
        else:
            games.append({
                "game_name": safe_name, "platform": "", "process_name": r["process_name"] or "",
                "exe_path": r["exe_path"] or "", "foreground_sec": fg, "background_sec": 0, "running_sec": fg,
                "open_sec": fg, "sessions": int(r["sessions"] or 0), "launches": 0,
            })
    for name, run in runs.items():
        run_sec = max(0, int(run["run_sec"] or 0))
        run_fg = max(0, int(run["run_fg_sec"] or 0))
        running = max(run_sec, run_fg)
        fg = min(run_fg, running)
        bg = running - fg
        games.append({
            "game_name": safe_app_name(name, run["process_name"]), "platform": run["platform"] or "",
            "process_name": run["process_name"] or "", "exe_path": run["exe_path"] or "",
            "foreground_sec": fg, "background_sec": bg, "running_sec": running,
            "open_sec": running,
            "sessions": 0, "launches": int(run["launches"] or 0),
        })
    games.sort(key=lambda g: (-g["foreground_sec"], -g["running_sec"], g["game_name"]))

    unknown = [
        {"process_name": r["process_name"], "active_sec": int(r["active_sec"] or 0),
         "sessions": int(r["sessions"] or 0)}
        for r in conn.execute(
            f"SELECT process_name, SUM(duration_sec) AS active_sec, COUNT(*) AS sessions "
            f"FROM {EVENTS_SQL} WHERE process_name != '' AND lower(app_name) = lower(process_name) "
            f"{NOT_SELF_SQL} GROUP BY process_name ORDER BY active_sec DESC LIMIT 20", rng)
    ]

    return {
        "range": {"start_ts": int(start_ts), "end_ts": int(end_ts)},
        "kpis": kpis, "top_apps": top_apps, "categories": categories,
        "monthly": monthly, "hourly": hourly, "weekday": weekday,
        "games": games, "unknown": unknown,
        "self_usage": self_usage(conn, start_ts, end_ts),
        "cat_labels": cat_labels, "cat_colors": cat_colors,
    }


def self_usage(conn: sqlite3.Connection, start_ts: int, end_ts: int) -> dict:
    """单独统计「来时路」自身的会话（不计入排行榜，只在主界面角落展示）。"""
    r = conn.execute(
        f"SELECT COALESCE(SUM(duration_sec), 0) AS active_sec, COUNT(*) AS sessions "
        f"FROM {EVENTS_SQL} WHERE {SELF_MATCH_SQL}",
        (int(start_ts), int(end_ts))).fetchone()
    return {"app_name": __app_name__, "active_sec": int(r["active_sec"] or 0),
            "sessions": int(r["sessions"] or 0)}


# ---------------------------------------------------------------- SVG 组件
def _bar_chart_svg(values, labels, width=920, height=240, color="#6366f1",
                   value_fmt=None, show_values=True, title_fmt=None) -> str:
    n = max(1, len(values))
    vmax = max(values) if values and max(values) > 0 else 1
    pad_left, pad_bottom, pad_top, pad_right = 44, 28, 22, 10
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_bottom - pad_top
    slot = plot_w / n
    gap = slot * 0.28
    bw = slot - gap
    out = [f'<svg viewBox="0 0 {width} {height}" class="chart" role="img" preserveAspectRatio="xMidYMid meet">']
    for k in range(1, 5):
        y = pad_top + plot_h - plot_h * k / 4
        out.append(f'<line x1="{pad_left}" y1="{y:.1f}" x2="{width - pad_right}" y2="{y:.1f}" stroke="#e5e7eb" stroke-width="1"/>')
        out.append(f'<text x="{pad_left - 6}" y="{y + 4:.1f}" text-anchor="end" class="axis">{esc(fmt_num(vmax * k / 4))}</text>')
    out.append(f'<line x1="{pad_left}" y1="{pad_top + plot_h}" x2="{width - pad_right}" y2="{pad_top + plot_h}" stroke="#cbd5e1" stroke-width="1"/>')
    for i, v in enumerate(values):
        h = plot_h * (v / vmax) if v > 0 else 0
        x = pad_left + i * slot + gap / 2
        y = pad_top + plot_h - h
        label = labels[i] if i < len(labels) else ""
        vf = value_fmt(v) if value_fmt else str(v)
        tf = title_fmt(v) if title_fmt else f"{label}: {vf}"
        out.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{max(h, 0.6):.1f}" rx="3" fill="{color}"><title>{esc(tf)}</title></rect>')
        out.append(f'<text x="{x + bw / 2:.1f}" y="{height - 8}" text-anchor="middle" class="axis">{esc(label)}</text>')
        if show_values and v > 0:
            out.append(f'<text x="{x + bw / 2:.1f}" y="{y - 5:.1f}" text-anchor="middle" class="axis strong">{esc(vf)}</text>')
    out.append("</svg>")
    return "".join(out)


def _donut_svg(categories: list[dict], total: int, colors: dict | None = None,
               labels: dict | None = None) -> str:
    colors = colors or CAT_COLORS
    labels = labels or CATEGORIES
    r, cx, cy, sw = 62.0, 90.0, 90.0, 26.0
    circ = 2 * math.pi * r
    out = ['<svg viewBox="0 0 180 180" class="donut" role="img">',
           f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#eef0f5" stroke-width="{sw}"/>']
    offset = 0.0
    for c in categories:
        if total <= 0 or c["active_sec"] <= 0:
            continue
        length = circ * c["active_sec"] / total
        color = colors.get(c["category"], "#94a3b8")
        name = labels.get(c["category"], c["category"])
        out.append(
            f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{color}" stroke-width="{sw}" '
            f'stroke-dasharray="{length:.2f} {circ - length:.2f}" stroke-dashoffset="{-offset:.2f}" '
            f'transform="rotate(-90 {cx} {cy})">'
            f'<title>{esc(name)}: {esc(fmt_duration(c["active_sec"]))}</title></circle>')
        offset += length
    out.append(f'<text x="{cx}" y="{cy + 2}" text-anchor="middle" class="donut-big">{esc(f"{total / 3600:.0f}")}</text>')
    out.append(f'<text x="{cx}" y="{cy + 20}" text-anchor="middle" class="donut-sub">总活跃小时</text>')
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------- HTML
CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:"Microsoft YaHei","PingFang SC","Segoe UI",system-ui,-apple-system,sans-serif;
     background:#f4f5fa;color:#1f2937;line-height:1.6;padding:28px 16px 48px}
.wrap{max-width:1040px;margin:0 auto}
.hero{background:linear-gradient(135deg,#4f46e5 0%,#7c3aed 55%,#a855f7 100%);color:#fff;
      border-radius:20px;padding:34px 36px;box-shadow:0 14px 40px rgba(79,70,229,.25)}
.hero .badge{display:inline-block;font-size:12px;letter-spacing:2px;background:rgba(255,255,255,.18);
      padding:4px 12px;border-radius:999px;margin-bottom:12px}
.hero h1{font-size:34px;font-weight:700;letter-spacing:1px}
.hero p{opacity:.9;margin-top:8px;font-size:14px}
.hero .tag{display:inline-block;margin-left:8px;background:rgba(255,255,255,.22);padding:1px 10px;
      border-radius:999px;font-size:12px}
.section{margin-top:22px}
.card{background:#fff;border-radius:16px;padding:22px 24px;box-shadow:0 2px 10px rgba(15,23,42,.05)}
.card h2{font-size:17px;font-weight:700;margin-bottom:14px;display:flex;align-items:center;gap:8px}
.card h2::before{content:"";width:4px;height:16px;border-radius:2px;background:#6366f1;display:inline-block}
.card h2 small{font-weight:400;color:#94a3b8;font-size:12px;margin-left:4px}
.kpis{display:grid;grid-template-columns:repeat(3,1fr);gap:14px}
.kpi{background:#fff;border-radius:16px;padding:18px 20px;box-shadow:0 2px 10px rgba(15,23,42,.05)}
.kpi-label{font-size:13px;color:#64748b}
.kpi-value{font-size:26px;font-weight:700;color:#111827;margin-top:4px;letter-spacing:.5px}
.kpi-sub{font-size:12px;color:#94a3b8;margin-top:2px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.chart{width:100%;height:auto;display:block}
.axis{font-size:11px;fill:#94a3b8}
.axis.strong{fill:#475569;font-weight:600}
.donut{width:190px;height:190px;flex:none}
.donut-big{font-size:26px;font-weight:700;fill:#1f2937}
.donut-sub{font-size:10px;fill:#94a3b8}
.donut-wrap{display:flex;align-items:center;gap:26px}
.legend{flex:1;display:flex;flex-direction:column;gap:8px}
.legend-row{display:flex;align-items:center;gap:8px;font-size:13px}
.dot{width:10px;height:10px;border-radius:3px;flex:none}
.legend-row .name{flex:1;color:#334155}
.legend-row .val{color:#64748b;font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th{text-align:left;color:#64748b;font-weight:600;font-size:12px;padding:8px 10px;border-bottom:1px solid #e5e7eb}
td{padding:10px;border-bottom:1px solid #f1f5f9;vertical-align:middle}
tr:last-child td{border-bottom:none}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.rank{display:inline-flex;width:22px;height:22px;border-radius:7px;background:#eef2ff;color:#4f46e5;
      align-items:center;justify-content:center;font-size:12px;font-weight:700}
.rank.top{background:#4f46e5;color:#fff}
.bar-cell{min-width:110px}
.bar{height:8px;border-radius:4px;background:#eef2ff;overflow:hidden}
.bar>i{display:block;height:100%;border-radius:4px;background:linear-gradient(90deg,#6366f1,#8b5cf6)}
.bar.game>i{background:linear-gradient(90deg,#8b5cf6,#d946ef)}
.pill{display:inline-block;font-size:11px;padding:1px 8px;border-radius:999px;background:#f1f5f9;color:#475569;white-space:nowrap}
.pill.game{background:#f3e8ff;color:#7c3aed}
.muted{color:#94a3b8;font-size:12.5px}
.hint{font-size:12px;color:#64748b;margin-top:10px}
.footer{margin-top:26px;text-align:center;color:#94a3b8;font-size:12px;line-height:1.9}
.empty{color:#94a3b8;font-size:13px;padding:18px 0;text-align:center}
@media(max-width:760px){.kpis{grid-template-columns:repeat(2,1fr)}.grid2{grid-template-columns:1fr}.hero h1{font-size:26px}}
@media print{body{background:#fff;padding:0}.card,.kpi{box-shadow:none;border:1px solid #e5e7eb}}
"""


def _kpi_card(label: str, value: str, sub: str = "") -> str:
    return (f'<div class="kpi"><div class="kpi-label">{esc(label)}</div>'
            f'<div class="kpi-value">{esc(value)}</div><div class="kpi-sub">{esc(sub)}</div></div>')


def render_html(data: dict, year: int, label: str = "", generated_ts: int | None = None,
                clock_info: dict | None = None) -> str:
    k = data["kpis"]
    total = k["active_sec"]
    start_ts, end_ts = data["range"]["start_ts"], data["range"]["end_ts"]
    generated_ts = int(generated_ts if generated_ts is not None else time.time())
    title = f"{year} 年度电脑使用报告"
    parts: list[str] = []
    parts.append('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
                 '<meta name="viewport" content="width=device-width,initial-scale=1">'
                 f'<title>{esc(title)}</title><style>{CSS}</style></head><body><div class="wrap">')

    # Hero
    tag = f'<span class="tag">{esc(label)}</span>' if label else ""
    parts.append(
        '<div class="hero"><div class="badge">来时路 · 年度总结</div>'
        f'<h1>{esc(title)}{tag}</h1>'
        f'<p>统计区间：{esc(local_date_str(start_ts))} 至 {esc(local_date_str(max(start_ts, end_ts - 1)))}'
        f' ｜ 生成时间：{esc(datetime.fromtimestamp(generated_ts).strftime("%Y-%m-%d %H:%M:%S"))}</p></div>')

    # KPI
    parts.append('<div class="section kpis">')
    parts.append(_kpi_card("年度活跃时长", fmt_duration(k["active_sec"]),
                           f"日均 {fmt_duration(k['avg_active_sec'])}（按活跃天数）"))
    parts.append(_kpi_card("活跃天数", f"{k['active_days']} 天",
                           f"统计区间共 {k['calendar_days']} 天"))
    parts.append(_kpi_card("使用过的软件", f"{k['app_count']} 个",
                           f"另有 {k['game_count']} 款游戏"))
    parts.append(_kpi_card("玩游戏时长", fmt_duration(k["game_sec"]),
                           f"占全年活跃 {((k['game_sec'] / total * 100) if total else 0):.1f}%"))
    parts.append(_kpi_card("空闲未计入", fmt_duration(k["idle_sec"]),
                           "超过阈值无键鼠输入的时间"))
    parts.append(_kpi_card("记录会话数", f"{k['sessions']} 次",
                           f"最活跃的一天：{k['peak_day'] or '—'}"))
    parts.append('</div>')

    # 月度趋势
    parts.append('<div class="section card"><h2>月度活跃趋势<small>单位：小时</small></h2>')
    month_labels = [f"{m}月" for m in range(1, 13)]
    parts.append(_bar_chart_svg(
        [v / 3600 for v in data["monthly"]], month_labels, width=960, height=250,
        value_fmt=lambda v: f"{v:.0f}", title_fmt=lambda v: f"{v:.1f} 小时"))
    parts.append('</div>')

    # 分类占比 + 每小时分布
    parts.append('<div class="section grid2">')
    parts.append('<div class="card"><h2>时间花在哪一类</h2>')
    if data["categories"] and total > 0:
        _labels = data.get("cat_labels") or CATEGORIES
        _colors = data.get("cat_colors") or CAT_COLORS
        parts.append('<div class="donut-wrap">' + _donut_svg(data["categories"], total, _colors, _labels) + '<div class="legend">')
        for c in data["categories"]:
            pct = c["active_sec"] / total * 100 if total else 0
            color = _colors.get(c["category"], "#94a3b8")
            name = _labels.get(c["category"], c["category"])
            parts.append(f'<div class="legend-row"><span class="dot" style="background:{color}"></span>'
                         f'<span class="name">{esc(name)}</span><span class="val">{esc(fmt_duration(c["active_sec"]))} · {pct:.1f}%</span></div>')
        parts.append('</div></div>')
    else:
        parts.append('<div class="empty">该区间没有记录</div>')
    parts.append('</div>')

    parts.append('<div class="card"><h2>一天中的活跃时段<small>按实际活跃时间统计</small></h2>')
    hour_labels = [str(h) for h in range(24)]
    parts.append(_bar_chart_svg(
        [v / 3600 for v in data["hourly"]], hour_labels, width=460, height=220,
        color="#14b8a6", show_values=False, title_fmt=lambda v: f"{v:.1f} 小时"))
    parts.append('</div></div>')

    # 星期分布 + Top 软件并排? 先星期分布卡片（全宽小图）
    parts.append('<div class="section card"><h2>星期分布<small>单位：小时</small></h2>')
    parts.append(_bar_chart_svg(
        [v / 3600 for v in data["weekday"]], WEEKDAY_LABELS, width=960, height=210,
        color="#f59e0b", value_fmt=lambda v: f"{v:.0f}", title_fmt=lambda v: f"{v:.1f} 小时"))
    parts.append('</div>')

    # 软件排行
    parts.append('<div class="section card"><h2>软件使用排行<small>不含游戏，Top 15</small></h2>')
    if data["top_apps"]:
        max_app = max(a["active_sec"] for a in data["top_apps"]) or 1
        parts.append('<table><thead><tr><th>#</th><th>软件</th><th>分类</th><th class="num">使用时长</th>'
                     '<th class="num">开启时长</th>'
                     '<th class="bar-cell">占比</th><th class="num">会话</th></tr></thead><tbody>')
        for i, a in enumerate(data["top_apps"], 1):
            rank_cls = "rank top" if i <= 3 else "rank"
            pct = a["active_sec"] / total * 100 if total else 0
            cat_name = (data.get("cat_labels") or CATEGORIES).get(a["category"], a["category"])
            open_sec = int(a.get("open_sec", a["active_sec"]) or 0)
            parts.append(
                f'<tr><td><span class="{rank_cls}">{i}</span></td>'
                f'<td><strong>{esc(a["app_name"])}</strong></td>'
                f'<td><span class="pill">{esc(cat_name)}</span></td>'
                f'<td class="num">{esc(fmt_duration(a["active_sec"]))}</td>'
                f'<td class="num">{esc(fmt_duration(open_sec))}</td>'
                f'<td class="bar-cell"><div class="bar"><i style="width:{a["active_sec"] / max_app * 100:.1f}%"></i></div></td>'
                f'<td class="num">{a["sessions"]}</td></tr>')
        parts.append('</tbody></table>')
        parts.append('<div class="hint">「使用时长」= 软件在前台且未空闲的活跃时间；「开启时长」= 使用时长 + 挂机（空闲 / 锁屏）+ 后台运行的时间，只算软件开着，不算使用。</div>')
    else:
        parts.append('<div class="empty">该区间没有软件使用记录</div>')
    parts.append('</div>')

    # 游戏榜
    parts.append('<div class="section card"><h2>游戏榜<small>前台游玩 + 后台运行（挂机/加载）</small></h2>')
    if data["games"]:
        max_game = max((g["foreground_sec"] + g["background_sec"]) for g in data["games"]) or 1
        parts.append('<table><thead><tr><th>#</th><th>游戏</th><th>平台</th><th class="num">前台游玩</th>'
                     '<th class="num">后台运行</th><th class="bar-cell">时长对比</th><th class="num">启动</th></tr></thead><tbody>')
        for i, g in enumerate(data["games"], 1):
            rank_cls = "rank top" if i <= 3 else "rank"
            total_g = g["foreground_sec"] + g["background_sec"]
            parts.append(
                f'<tr><td><span class="{rank_cls}">{i}</span></td>'
                f'<td><strong>{esc(g["game_name"])}</strong></td>'
                f'<td><span class="pill game">{esc(g["platform"] or "—")}</span></td>'
                f'<td class="num">{esc(fmt_duration(g["foreground_sec"]))}</td>'
                f'<td class="num">{esc(fmt_duration(g["background_sec"]))}</td>'
                f'<td class="bar-cell"><div class="bar game"><i style="width:{total_g / max_game * 100:.1f}%"></i></div></td>'
                f'<td class="num">{g["launches"]}</td></tr>')
        parts.append('</tbody></table>')
        parts.append('<div class="hint">「前台游玩」= 游戏窗口在前台且未空闲的活跃时间；「后台运行」= 游戏进程在运行但不在前台（挂机、加载、启动器）的时间。</div>')
    else:
        parts.append('<div class="empty">这一年没有游戏记录</div>')
    parts.append('</div>')

    # 未识别清单
    if data["unknown"]:
        parts.append('<div class="section card"><h2>未识别清单<small>可在 games.json 或 catalog 同步后自动补全</small></h2>')
        parts.append('<table><thead><tr><th>#</th><th>进程名</th><th class="num">活跃时长</th><th class="num">会话</th></tr></thead><tbody>')
        for i, u in enumerate(data["unknown"], 1):
            parts.append(f'<tr><td><span class="rank">{i}</span></td><td><strong>{esc(u["process_name"])}</strong></td>'
                         f'<td class="num">{esc(fmt_duration(u["active_sec"]))}</td><td class="num">{u["sessions"]}</td></tr>')
        parts.append('</tbody></table>')
        parts.append('<div class="hint">这些进程暂时没有匹配到软件名。识别库每 30 天自动同步一次，也可以在数据目录的 games.json 中手动补充。</div>')
        parts.append('</div>')

    # Footer
    clock_txt = ""
    if clock_info:
        src = clock_info.get("source") or "local"
        off = float(clock_info.get("offset_sec") or 0.0)
        clock_txt = f" ｜ 时间基准：{esc(src)}（偏移 {off:+.2f} 秒）"
    parts.append(
        '<div class="footer">'
        f'由 来时路 自动生成 · 数据全部保存在本机 usage.db，未上传任何使用记录{clock_txt}<br>'
        '窗口标题仅保存在本机数据库；报告默认只展示应用名。'
        '</div>')
    parts.append('</div></body></html>')
    return "".join(parts)


# ---------------------------------------------------------------- 输出
def unique_report_path(path: str | Path, generated_ts: int | None = None) -> Path:
    """不覆盖已有报告：文件已存在时另存为 <stem>_重生成_<时间戳><suffix>。"""
    p = Path(path)
    if not p.exists():
        return p
    ts = datetime.fromtimestamp(int(generated_ts if generated_ts is not None else time.time()))
    stamp = ts.strftime("%Y%m%d-%H%M%S")
    candidate = p.with_name(f"{p.stem}_重生成_{stamp}{p.suffix}")
    i = 2
    while candidate.exists():
        candidate = p.with_name(f"{p.stem}_重生成_{stamp}_{i}{p.suffix}")
        i += 1
    return candidate


def generate_report(conn: sqlite3.Connection, year: int, start_ts: int, end_ts: int,
                    output_path: str | Path, label: str = "", generated_ts: int | None = None,
                    clock_info: dict | None = None) -> Path:
    """聚合 + 渲染 + 写文件（绝不覆盖已有文件），返回实际写入路径。"""
    data = build_report_data(conn, start_ts, end_ts)
    html_doc = render_html(data, year, label=label, generated_ts=generated_ts, clock_info=clock_info)
    target = unique_report_path(output_path, generated_ts)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html_doc, encoding="utf-8")
    return target
