"""dashboard_ui：软件内主界面（纯 ctypes Win32 + GDI/GDI+ 自绘，无第三方库）。

打开方式（都走 LaishiluApp.open_dashboard）：
  - 手动启动 exe：启动后直接把主界面带到前台
  - 已在运行时再次双击 exe：不启第二个实例，把已有主界面带到前台
  - 托盘图标左键单击 / 右键菜单「打开主界面」

主界面内容（每 5 秒自动刷新，数据来自本机 usage.db）：
  - 顶部：品牌 + 状态（正在记录 / 已暂停）+ 时间范围切换（今日 / 本周 / 本月 / 今年）
  - 4 个指标卡：活跃时长 / 使用过的软件 / 游戏时长 / 空闲未计入
  - 软件使用排行（不含游戏）与独立的游戏排行榜（图标 + 名称 + 分类/平台标签 + 时长，无进度条）
  - 时间花在哪（分类占比堆叠条 + 图例）
  - 最近记录（所选区间内最新的会话）
  - 活跃时段分布（0–23 时柱状图）
  - 底部：角落的「来时路自身」时长胶囊 + 统计区间 + 数据目录 / 设置

设置页（同一个窗口内，右上角「← 返回主页面」）：
  - 开机自动启动开关 + 动态提示
  - 数据位置（显示当前数据目录，可点击打开文件夹）
  - 存档位置（显示当前存档目录，可打开 / 更改到任意文件夹）
  - 重置数据（先提示新存档的完整路径，确认后归档为只读新存档并从空白重新记录）

渲染：窗口可自由拖拽大小 / 最大化，布局按客户区逻辑尺寸自适应、按显示器 DPI 缩放。
视觉：浅灰底（#F5F6F8）+ 白色圆角卡片（细边框 + 轻投影），深色粗标题、灰色辅助文字、
蓝色主强调色（关键数字 / 柱状图）、琥珀橙高亮（第 1 名 / 峰值 / 当前小时）。
顶部在浅灰底上放品牌 / 状态 / 时间段切换，底部在浅灰底上放自身时长胶囊与白色药丸按钮。
排行榜与最近记录行首直接显示软件 / 游戏 exe 内嵌的真实图标（按原图形状缩放，不裁剪、不加框）；
清单行（排行榜 / 最近记录）每一行是一张独立的白色小卡片（细描边 + 圆角 + 行间留白），
卡片内两行文字：上方名称、下方分类 / 平台或时间，右侧时长，安静克制、没有悬停动效。
所有圆角卡片、徽标、圆点、柱状图、勾选标记都用 GDI+ 矢量抗锯齿路径直接绘制（任意尺寸重绘都清晰），
文本用 GDI ClearType + 内置思源黑体（Laishilu Sans，SIL OFL 1.1）渲染。
「来时路」自身不计入任何统计 / 排行榜，只在左下角单独展示自身记录时长。

数据层函数（range_bounds / fmt_short / build_dashboard_data / compute_layout）与窗口解耦，便于验收测试。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import catalog as _catalog_mod
from . import gdiplus as _gp
from . import icons as _icons
from . import rename_ui as _rename_ui
from . import report as _report
from . import settings_ui as _sui
from . import taxonomy as _taxonomy
from .config import CATEGORIES
from .fonts import ensure_fonts
from .install import Autostart
from .storage import reset_archive_path

log = logging.getLogger("laishilu.dashboard")

IS_WINDOWS = sys.platform == "win32"

# ================================================================ 数据层
RANGE_TABS = [("today", "今日"), ("week", "本周"), ("month", "本月"), ("year", "今年")]
REFRESH_MS = 5000
RECENT_LIMIT = 50       # 最近记录最多保留 50 条（超出时在模块内滚动查看）
TOP_APPS = 15           # 软件使用排行 / 游戏排行榜最多各 15 条（超出时在模块内滚动查看）
RANK_ICON = 28          # 排行榜行首软件图标边长（逻辑像素）
RANK_ROW_H = 44         # 排行榜单行小卡片高度（两行文字：名称 + 分类标签）
RANK_ROW_GAP = 5        # 排行榜行卡片之间的间距
RANK_ROWS_TOP = 38      # 排行榜第一行相对卡片顶部的偏移
RANK_ROW_INSET = 12     # 行卡片相对卡片左右边缘的内缩
RANK_ROW_PAD_X = 12     # 行卡片内左右留白
RECENT_ICON = 24        # 最近记录行首图标边长
RECENT_ROW_H = 44       # 最近记录单行小卡片高度（两行文字：名称 + 时间）
RECENT_ROW_GAP = 5      # 最近记录行卡片之间的间距
RECENT_ROWS_TOP = 38    # 最近记录第一行相对卡片顶部的偏移
RECENT_ROW_INSET = 12   # 最近记录行卡片相对卡片左右边缘的内缩


def range_bounds(key: str, now: int) -> tuple[int, int]:
    """返回本地时区下 key 对应的 [start_ts, end_ts)。"""
    dt = datetime.fromtimestamp(int(now))
    if key == "today":
        start = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
    elif key == "week":
        start = (dt - timedelta(days=dt.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=7)
    elif key == "month":
        start = dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = start.replace(year=start.year + (1 if start.month == 12 else 0),
                            month=1 if start.month == 12 else start.month + 1)
    else:  # year
        start = dt.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        end = start.replace(year=start.year + 1)
    return int(start.timestamp()), int(end.timestamp())


def fmt_short(sec) -> str:
    """界面用的紧凑时长：3 小时 20 分 / 2 小时 / 15 分钟 / 40 秒。"""
    sec = int(max(0, round(sec or 0)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h} 小时 {m} 分" if m else f"{h} 小时"
    if m:
        return f"{m} 分钟"
    return f"{s} 秒"


def _empty_data() -> dict:
    return {
        "kpis": {"active_sec": 0, "idle_sec": 0, "background_sec": 0, "sessions": 0, "app_count": 0, "game_count": 0,
                 "game_sec": 0, "active_days": 0, "calendar_days": 1, "avg_active_sec": 0.0,
                 "peak_day": None, "peak_day_sec": 0},
        "top_apps": [], "categories": [], "monthly": [0] * 12, "hourly": [0] * 24,
        "weekday": [0] * 7, "games": [], "unknown": [], "recent": [],
        "self_usage": {"app_name": "来时路", "active_sec": 0, "sessions": 0},
    }


def build_dashboard_data(conn, start_ts: int, end_ts: int, recent_limit: int = RECENT_LIMIT) -> dict:
    """复用年度报告的聚合结果（已排除「来时路」自身），并补上「最近记录」列表。

    最近记录 = 使用会话（kind=active）+ 挂机 / 后台标记区间（kind=idle / background），
    按开始时间倒序合并；标记区间只算开启时长，不算使用时长。
    同一软件、同一类型且起止时间完全相同的重复记录只保留一条；最多返回 recent_limit 条。"""
    data = _report.build_report_data(conn, start_ts, end_ts)
    limit = int(recent_limit)
    fetch = max(limit * 4, 200)

    def _recent_rows(sql: str, params: tuple, make_item):
        out = []
        seen = set()
        offset = 0
        while len(out) < limit:
            batch = conn.execute(sql + " LIMIT ? OFFSET ?", params + (fetch, offset)).fetchall()
            if not batch:
                break
            for row in batch:
                item = make_item(row)
                key = (str(item.get("app_name") or "").lower(), item.get("kind"),
                       item.get("exe_path") or "", int(item["start_ts"]), int(item["end_ts"]))
                if key not in seen:
                    seen.add(key)
                    out.append(item)
                    if len(out) >= limit:
                        break
            if len(batch) < fetch:
                break
            offset += len(batch)
        return out

    events = _recent_rows(
        "SELECT id, app_name, category, process_name, game_name, start_ts, end_ts, duration_sec, exe_path "
        f"FROM {_report.events_with_paths(conn)} WHERE NOT {_report.SELF_MATCH_SQL} "
        "ORDER BY start_ts DESC, id DESC",
        (int(start_ts), int(end_ts)),
        lambda r: {"kind": "active", "id": int(r["id"]),
                   "app_name": _report.safe_app_name(r["app_name"], r["process_name"]),
                   "exe_path": r["exe_path"] or "",
                   "category": r["category"] or "other", "process_name": r["process_name"] or "",
                   "game_name": r["game_name"], "start_ts": int(r["start_ts"]),
                   "end_ts": int(r["end_ts"]), "duration_sec": int(r["duration_sec"] or 0)})
    marks = _recent_rows(
        f"SELECT * FROM {_report.marks_with_paths(conn)} WHERE NOT {_report.SELF_MATCH_SQL} "
        "ORDER BY start_ts DESC, id DESC",
        (int(start_ts), int(end_ts)),
        lambda r: {"kind": "idle" if r["kind"] == "idle" else "background", "id": int(r["id"]),
                   "app_name": _report.safe_app_name(r["app_name"], r["process_name"]),
                   "exe_path": r["exe_path"] or "", "process_name": r["process_name"] or "",
                   "category": r["category"] or "other",
                   "game_name": r["game_name"], "start_ts": int(r["start_ts"]),
                   "end_ts": int(r["end_ts"]),
                   "duration_sec": int(r["end_ts"]) - int(r["start_ts"])})
    recent: list[dict] = []
    seen: set[tuple] = set()
    ei = mi = 0
    while len(recent) < limit and (ei < len(events) or mi < len(marks)):
        e = events[ei] if ei < len(events) else None
        m = marks[mi] if mi < len(marks) else None
        if e is not None and (m is None or e["start_ts"] >= m["start_ts"]):
            item = e
            ei += 1
        else:
            item = m
            mi += 1
        key = (str(item.get("app_name") or "").lower(), item.get("kind"), item["exe_path"],
               int(item["start_ts"]), int(item["end_ts"]))
        if key in seen:      # 完全重复（同软件、同类型、同起止时间）只保留一条
            continue
        seen.add(key)
        recent.append(item)
    data["recent"] = recent
    return data


# ================================================================ 配色与布局
def _rgb(hexstr: str) -> tuple[int, int, int]:
    h = hexstr.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


# ---- 视觉主题：暖纸色底 + 深墨文字 + 珊瑚橙主强调 + 青绿色辅助色 ----
# 颜色集中在这里，绘制入口、交互和数据口径都不依赖具体主题。
UI_STYLE_NAME = "warm-paper"
C_BG = (248, 246, 241)
# ---- 卡片与文字 ----
C_CARD = (255, 253, 248)
C_BORDER = (231, 225, 214)
C_TEXT = (38, 43, 47)
C_BODY = (61, 67, 70)
C_SUB = (106, 111, 111)
C_FAINT = (154, 155, 149)
C_TRACK = (235, 230, 220)
C_ACCENT = (211, 96, 55)
C_ACCENT_DARK = (170, 68, 34)
C_ACCENT_SOFT = (252, 239, 232)
C_GRAD_BLUE_A = (83, 157, 153)
C_GRAD_BLUE_B = (35, 108, 108)
C_GRAD_AMBER_A = (248, 183, 95)
C_GRAD_AMBER_B = (206, 105, 48)
C_GREEN = (45, 145, 107)
C_GREEN_DARK = (29, 112, 80)
C_GREEN_SOFT = (231, 247, 239)
C_GREEN_BORDER = (184, 229, 207)
C_AMBER = (166, 91, 28)
C_AMBER_STRONG = (217, 133, 48)
C_AMBER_SOFT = (255, 244, 225)
C_AMBER_BORDER = (245, 216, 164)
C_DANGER = (220, 38, 38)
C_DANGER_SOFT = (254, 242, 242)
C_DANGER_HOVER = (254, 226, 226)
C_DANGER_BORDER = (252, 202, 202)
C_HOVER_ROW = (250, 246, 239)
# ---- 清单行（排行榜 / 最近记录）：每一行是一张独立的白色小卡片（细描边 + 圆角 + 行间留白），
#      卡片内上方名称、下方分类/平台或时间，右侧时长；没有悬停动效 ----
C_ROW_BG = (255, 253, 248)           # 行卡片底色
C_ROW_BORDER = (233, 227, 217)       # 行卡片细描边
C_ROW_HOVER = (248, 243, 235)        # 鼠标悬停时的行卡片底色（稍微变暖，静态无动效）
C_SEG_BG = (237, 232, 223)
# 柔和投影：多层极低对比圆角矩形由外向内叠加，近似高斯模糊。
# 每层直接用「与背景 C_BG 预混好的不透明颜色」绘制——卡片都画在纯色 C_BG 上，
# 这样局部重绘面板时阴影像素被同色覆盖，不会因为半透明反复叠加而越变越深（变成深色边框）。
SHADOW_RGB = (67, 53, 43)


def _shadow_mix(strength: float) -> tuple[int, int, int]:
    return tuple(int(round(bg + (fg - bg) * strength)) for bg, fg in zip(C_BG, SHADOW_RGB))


# (向外扩散像素, 该层颜色)：最外层几乎看不见，越靠近卡片略微加深；最大加深约 5.5%（很轻）
SOFT_SHADOW_LAYERS = tuple((spread, _shadow_mix(s)) for spread, s in (
    (12, 0.008), (10, 0.016), (8, 0.024), (6, 0.032), (4, 0.042), (2, 0.055),
))
SOFT_SHADOW_DY = 2.0
SCROLL_STEP_ROWS = 1
C_SEG_BORDER = (218, 209, 198)
CAT_RGB = {k: _rgb(v) for k, v in _report.CAT_COLORS.items()}

# 逻辑尺寸（96 dpi 下的像素；实际按窗口 DPI 缩放）
DEFAULT_W, DEFAULT_H = 1120, 900
MIN_W, MIN_H = 860, 700
MARGIN = 24
GAP = 14
HEADER_H = 50          # 顶部区域（品牌 / 状态 / 时间段）高度
CONTENT_PAD_TOP = 10   # 内容区上内边距（KPI 顶部）
CONTENT_PAD_BOTTOM = 8  # 内容区下内边距（卡片区底部）
KPI_H = 86
FOOTER_H = 48          # 底部区域（自身胶囊 + 按钮）
WIDE_MIN_CONTENT = 980  # 内容区宽度 >= 此值用宽屏布局（两行），否则用紧凑布局（三行）
MAX_CONTENT_W = 1440   # 超大窗口（最大化）时内容区最大宽度，居中显示
MAX_GRID_H = 720       # 卡片区最大高度，多余高度上下留白居中
SETTINGS_MAX_W = 880   # 设置页内容区最大宽度
SETTINGS_CONTENT_H = 630.0  # 设置页卡片内容总高（含底部说明）
TAB_W, TAB_H, TAB_CONT_W, TAB_CONT_H = 64, 34, 4 * 64 + 8, 34
STATUS_W, STATUS_H = 112, 30

# 字体大小档位：小 = 原「中」的字号（比原始字号放大一档）；中（默认）= 再大一档；大 = 最大一档
FONT_SIZE_TABS = [("small", "小"), ("medium", "中"), ("large", "大")]
FONT_SIZE_SCALE = {"small": 1.12, "medium": 1.24, "large": 1.36}
DEFAULT_FONT_SIZE = "medium"


def font_scale(key: str) -> float:
    """字体大小档位对应的整体缩放系数（未知值回退默认「中」）。"""
    return FONT_SIZE_SCALE.get(key, FONT_SIZE_SCALE[DEFAULT_FONT_SIZE])


WINDOW_TITLE = "来时路 · 使用记录"
CLASS_NAME = "LaishiluDashboardWnd"
TIMER_REFRESH = 1
# 主界面按面板做增量重绘：数据变化时只重画受影响的面板并只把那一块 BitBlt 上屏
PANEL_ORDER = ("header", "kpis", "apps", "games", "categories", "hourly", "recent", "footer")


def compute_layout(w: float, h: float) -> dict:
    """按客户区逻辑尺寸计算各卡片矩形（逻辑坐标）。内容区（KPI 与卡片区）在顶部区域与底部区域之间
    垂直居中；宽屏两行、窄屏三行，全部自适应；超大窗口时内容区限宽、卡片区限高，避免拉散。"""
    avail_w = max(200.0, w - 2 * MARGIN)
    content_w = min(float(MAX_CONTENT_W), avail_w)
    x0 = (w - content_w) / 2.0
    region_top = float(HEADER_H)
    region_bottom = max(region_top + 260.0, h - FOOTER_H)
    region_h = region_bottom - region_top
    max_block = float(CONTENT_PAD_TOP + KPI_H + GAP + MAX_GRID_H + CONTENT_PAD_BOTTOM)
    block_h = min(max_block, region_h)
    block_top = region_top + max(0.0, (region_h - block_h) / 2.0)
    kpi_top = block_top + CONTENT_PAD_TOP
    kpi_w = (content_w - 3 * GAP) / 4.0
    kpis = [(x0 + i * (kpi_w + GAP), kpi_top, kpi_w, KPI_H) for i in range(4)]
    grid_top = kpi_top + KPI_H + GAP
    grid_h = max(180.0, block_h - (CONTENT_PAD_TOP + KPI_H + GAP + CONTENT_PAD_BOTTOM))
    wide = content_w >= WIDE_MIN_CONTENT
    out: dict = {"kpis": kpis, "wide": wide, "content_w": content_w, "x0": x0,
                 "grid": (x0, grid_top, content_w, grid_h),
                 "block_top": block_top, "kpi_top": kpi_top}
    if wide:
        cw = (content_w - GAP) / 2.0
        r2 = round((grid_h - GAP) * 0.5)    # 上下两行等高：清单行卡片需要足够高度
        r3 = grid_h - GAP - r2
        out["apps"] = (x0, grid_top, cw, r2)
        out["games"] = (x0 + cw + GAP, grid_top, cw, r2)
        y3 = grid_top + r2 + GAP
        w3 = content_w - 2 * GAP
        c_cat = w3 * 0.30
        c_hour = w3 * 0.33
        out["categories"] = (x0, y3, c_cat, r3)
        out["hourly"] = (x0 + c_cat + GAP, y3, c_hour, r3)
        out["recent"] = (x0 + c_cat + c_hour + 2 * GAP, y3, w3 - c_cat - c_hour, r3)
    else:
        cw = (content_w - GAP) / 2.0
        inner = grid_h - 2 * GAP
        rA = round(inner * 0.36)
        rB = round(inner * 0.32)
        rC = inner - rA - rB
        out["apps"] = (x0, grid_top, cw, rA)
        out["games"] = (x0 + cw + GAP, grid_top, cw, rA)
        yB = grid_top + rA + GAP
        out["categories"] = (x0, yB, cw, rB)
        out["hourly"] = (x0 + cw + GAP, yB, cw, rB)
        out["recent"] = (x0, yB + rB + GAP, content_w, rC)
    return out


if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", ctypes.c_void_p),
            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HANDLE),
            ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON),
        ]

    class PAINTSTRUCT(ctypes.Structure):
        _fields_ = [
            ("hdc", wt.HDC), ("fErase", wt.BOOL), ("rcPaint", wt.RECT),
            ("fRestore", wt.BOOL), ("fIncUpdate", wt.BOOL), ("rgbReserved", ctypes.c_byte * 32),
        ]

    class MINMAXINFO(ctypes.Structure):
        _fields_ = [
            ("ptReserved", wt.POINT), ("ptMaxSize", wt.POINT), ("ptMaxPosition", wt.POINT),
            ("ptMinTrackSize", wt.POINT), ("ptMaxTrackSize", wt.POINT),
        ]

    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HINSTANCE
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wt.ATOM
    user32.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p]
    user32.CreateWindowExW.restype = wt.HWND
    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.LoadIconW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
    user32.LoadIconW.restype = wt.HICON
    user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
    user32.LoadCursorW.restype = wt.HANDLE
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.UpdateWindow.argtypes = [wt.HWND]
    user32.UpdateWindow.restype = wt.BOOL
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.BringWindowToTop.argtypes = [wt.HWND]
    user32.BringWindowToTop.restype = wt.BOOL
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.DestroyWindow.restype = wt.BOOL
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostMessageW.restype = wt.BOOL
    user32.IsWindow.argtypes = [wt.HWND]
    user32.IsWindow.restype = wt.BOOL
    user32.IsIconic.argtypes = [wt.HWND]
    user32.IsIconic.restype = wt.BOOL
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.GetDC.argtypes = [wt.HWND]
    user32.GetDC.restype = wt.HDC
    user32.ReleaseDC.argtypes = [wt.HWND, wt.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.InvalidateRect.argtypes = [wt.HWND, ctypes.c_void_p, wt.BOOL]
    user32.InvalidateRect.restype = wt.BOOL
    user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.GetClientRect.restype = wt.BOOL
    user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
    user32.GetWindowRect.restype = wt.BOOL
    user32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
    user32.MoveWindow.restype = wt.BOOL
    user32.BeginPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.BeginPaint.restype = wt.HDC
    user32.EndPaint.argtypes = [wt.HWND, ctypes.POINTER(PAINTSTRUCT)]
    user32.EndPaint.restype = wt.BOOL
    user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
    user32.KillTimer.restype = wt.BOOL
    user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.RECT), wt.UINT]
    user32.DrawTextW.restype = ctypes.c_int
    gdi32.GetTextExtentPoint32W.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.SIZE)]
    gdi32.GetTextExtentPoint32W.restype = wt.BOOL
    user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wt.RECT), wt.DWORD, wt.BOOL, wt.DWORD]
    user32.AdjustWindowRectEx.restype = wt.BOOL
    user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
    user32.SystemParametersInfoW.restype = wt.BOOL
    user32.GetDpiForWindow.argtypes = [wt.HWND]
    user32.GetDpiForWindow.restype = wt.UINT
    user32.GetDpiForSystem.argtypes = []
    user32.GetDpiForSystem.restype = wt.UINT
    user32.SetProcessDPIAware.argtypes = []
    user32.SetProcessDPIAware.restype = wt.BOOL
    user32.ScreenToClient.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
    user32.ScreenToClient.restype = wt.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
    user32.GetCursorPos.restype = wt.BOOL
    user32.TrackMouseEvent.argtypes = [ctypes.c_void_p]
    user32.TrackMouseEvent.restype = wt.BOOL

    class TRACKMOUSEEVENT(ctypes.Structure):
        _fields_ = [("cbSize", wt.DWORD), ("dwFlags", wt.DWORD),
                    ("hwndTrack", wt.HWND), ("dwHoverTime", wt.DWORD)]

    TME_LEAVE = 0x00000002

    gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
    gdi32.SelectObject.restype = wt.HANDLE
    gdi32.DeleteObject.argtypes = [wt.HANDLE]
    gdi32.DeleteObject.restype = wt.BOOL
    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wt.HANDLE
    gdi32.DeleteDC.argtypes = [wt.HDC]
    gdi32.DeleteDC.restype = wt.BOOL
    gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
    gdi32.BitBlt.restype = wt.BOOL
    gdi32.CreateSolidBrush.argtypes = [ctypes.c_uint32]
    gdi32.CreateSolidBrush.restype = wt.HANDLE
    gdi32.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint32]
    gdi32.CreatePen.restype = wt.HANDLE
    gdi32.RoundRect.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int]
    gdi32.RoundRect.restype = wt.BOOL
    gdi32.Rectangle.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.Rectangle.restype = wt.BOOL
    gdi32.Ellipse.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    gdi32.Ellipse.restype = wt.BOOL
    gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
    gdi32.SetBkMode.restype = ctypes.c_int
    gdi32.SetTextColor.argtypes = [wt.HDC, ctypes.c_uint32]
    gdi32.SetTextColor.restype = ctypes.c_uint32
    gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
    gdi32.CreateFontW.restype = wt.HANDLE

    # 样式 / 消息常量
    WS_OVERLAPPEDWINDOW = 0x00CF0000
    WS_THICKFRAME = 0x00040000
    WS_MAXIMIZEBOX = 0x00010000
    SW_SHOW = 5
    SW_RESTORE = 9
    WM_PAINT = 0x000F
    WM_ERASEBKGND = 0x0014
    WM_SIZE = 0x0005
    WM_ACTIVATE = 0x0006
    WA_INACTIVE = 0
    WM_GETMINMAXINFO = 0x0024
    WM_DPICHANGED = 0x02E0
    WM_TIMER = 0x0113
    WM_MOUSEMOVE = 0x0200
    WM_LBUTTONDOWN = 0x0201
    WM_LBUTTONUP = 0x0202
    WM_RBUTTONUP = 0x0205
    WM_MOUSEWHEEL = 0x020A
    WM_MOUSELEAVE = 0x02A3
    WM_CLOSE = 0x0010
    WM_DESTROY = 0x0002
    DT_LEFT, DT_CENTER, DT_RIGHT = 0, 1, 2
    DT_VCENTER, DT_SINGLELINE = 0x4, 0x20
    DT_NOPREFIX, DT_END_ELLIPSIS = 0x800, 0x8000
    TRANSPARENT = 1
    PS_SOLID = 0
    SRCCOPY = 0x00CC0020
    SPI_GETWORKAREA = 0x0030
    IDC_ARROW = 32512
    DEFAULT_CHARSET = 1
    CLEARTYPE_QUALITY = 5
    _FONT_FACE: str | None = None
    _GP_OK: bool | None = None

    def _font_face() -> str:
        global _FONT_FACE
        if _FONT_FACE is None:
            _FONT_FACE = ensure_fonts()
        return _FONT_FACE

    def _gp_ok() -> bool:
        global _GP_OK
        if _GP_OK is None:
            _GP_OK = _gp.available()
        return _GP_OK

    def _cr(rgb: tuple[int, int, int]) -> int:
        return rgb[0] | (rgb[1] << 8) | (rgb[2] << 16)

    def _load_app_icon(hinst):
        icon = None
        if getattr(sys, "frozen", False):
            try:
                icon = user32.LoadIconW(hinst, ctypes.c_void_p(1))
            except Exception:  # noqa: BLE001
                icon = None
        if not icon:
            icon = user32.LoadIconW(None, ctypes.c_void_p(32512))
        return icon

    _class_atom = None
    _active_window: "DashboardWindow | None" = None

    def _wndproc(hwnd, msg, wparam, lparam):
        win = _active_window
        if win is not None and win.hwnd == hwnd:
            try:
                res = win._on_message(hwnd, msg, wparam, lparam)
                if res is not None:
                    return res
            except Exception:  # noqa: BLE001
                log.exception("dashboard window proc error")
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    _wndproc_ref = WNDPROC(_wndproc)

    def _ensure_class(hinst) -> None:
        global _class_atom
        if _class_atom:
            return
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = ctypes.cast(_wndproc_ref, ctypes.c_void_p)
        wc.hInstance = hinst
        wc.hCursor = user32.LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        wc.hbrBackground = None  # 全部由 WM_PAINT 绘制
        wc.lpszClassName = CLASS_NAME
        wc.hIcon = _load_app_icon(hinst)
        wc.hIconSm = wc.hIcon
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom and ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
            raise ctypes.WinError(ctypes.get_last_error())
        _class_atom = atom or 1

    class DashboardWindow:
        """软件内主界面窗口（非模态，和托盘共用主线程消息循环；可自由缩放 / 最大化）。
        同一个窗口内包含「主界面」与「设置」两个视图（右上角返回）。"""

        def __init__(self, controller, storage, now_fn=None, config=None, autostart=None):
            self.controller = controller
            self.storage = storage
            self.now_fn = now_fn or time.time
            self.config = config
            self.autostart = autostart or Autostart()
            self.hwnd = None
            self.view = "dashboard"      # dashboard | settings
            self.range_key = "today"
            self.data: dict | None = None
            self.now: int = 0
            self.start_ts: int = 0
            self.end_ts: int = 0
            self._fonts: dict = {}
            self._icons: dict = {}       # 软件图标缓存：key -> (GDI+ 位图 或 None, 解析时间)
            self._app_paths: dict = {}   # 进程名(小写) -> exe 路径（来自 app_paths 表）
            self._font_k = 1.0
            self._font_size: str = self._load_font_size()
            self._fs: float = font_scale(self._font_size)   # 字体大小档位缩放
            self._k = 1.0            # 逻辑坐标 -> 物理像素 的缩放
            self._dpi_scale = 1.0
            self._layout: dict = {}
            self._hit_buttons: list = []
            self._tab_rects: list = []
            self._hover_action: str | None = None
            # 清单卡片（软件排行 / 游戏排行 / 最近记录）：悬停灰底、右键重命名、滚动
            self._hit_rows: dict = {"apps": [], "games": [], "recent": []}   # 面板 -> [(x,y,w,h,idx,item)]
            self._hit_scrollbars: dict = {}   # 面板 -> 滚动条滑块 / 轨道信息
            self._scroll: dict = {"apps": 0, "games": 0, "recent": 0}   # 面板 -> 已滚动行数
            self._wheel_acc: dict = {"apps": 0, "games": 0, "recent": 0}   # 面板 -> 滚轮增量余数
            self._scroll_info: dict = {}      # 面板 -> {total, fit, max}
            self._row_hover: tuple | None = None   # (面板, 行索引) 鼠标悬停的卡片
            self._dragging_scroll: tuple | None = None   # (面板, 抓取偏移)
            self._tracking_mouse = False
            self._custom_tags: list[dict] = []   # 用户新建的标签（来自数据库 meta，重命名弹窗里可选）
            self._reload_custom_tags()
            self._cat_labels: dict[str, str] = {}
            self._cat_colors: dict[str, str] = {}
            self._refresh_cat_maps()
            self._timer = None
            # 离屏双缓冲（保留上一整帧）：整帧只在首次 / 尺寸 / DPI / 字体变化时重画；
            # 数据变化时只重画变化的面板并把对应区域 BitBlt 上屏，其余区域复用缓存
            self._bb_dc = None
            self._bb_bmp = None
            self._bb_old = None
            self._bb_size = (0, 0)
            self._paint_count = 0
            self._is_foreground = True   # 只有在前台才自动刷新；在后台只记录不刷新
            self._frame_valid = False    # 离屏缓存里是否有一整帧有效内容
            self._frame_size = (0, 0)
            self._frame_k = 1.0
            self._frame_view = None
            self._frame_font = None
            self._frame_lw = 0.0
            self._frame_lh = 0.0
            self._panel_sigs: dict = {}  # 上一次绘制时各面板的内容签名
            self._quick_sig = None       # 上次刷新时的数据版本 / 范围 / 暂停状态（不变就不查库）
            self._panel_redraws = 0      # 局部重绘次数（诊断 / 验收用）
            # 设置页状态
            self._autostart_checked = False
            self._data_dir: Path = Path(".")
            self._archive_dir: Path = Path(".")
            self.last_archive_path: Path | None = None
            self.settings_texts: dict = {}

        # ------------------------------------------------------------ 打开 / 关闭
        def open(self, view: str | None = None) -> None:
            """创建并显示主界面；已打开时刷新数据并带到前台。view='settings' 直接打开设置页。"""
            global _active_window
            enable_dpi_awareness()
            if view:
                self.set_view(view)
            if self.hwnd and user32.IsWindow(self.hwnd):
                self._bring_to_front()
                self._manual_refresh()
                return
            self._is_foreground = True
            hinst = kernel32.GetModuleHandleW(None)
            _ensure_class(hinst)
            style = WS_OVERLAPPEDWINDOW  # 可拖拽边框 + 可最大化
            scale = self._system_dpi_scale()
            rc = wt.RECT(0, 0, int(round(DEFAULT_W * scale)), int(round(DEFAULT_H * scale)))
            user32.AdjustWindowRectEx(ctypes.byref(rc), style, False, 0)
            w, h = rc.right - rc.left, rc.bottom - rc.top
            wa = wt.RECT()
            user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(wa), 0)
            # 屏幕放不下时收缩到工作区以内（仍不小于最小尺寸）
            w = min(w, max(int(round(MIN_W * scale)), wa.right - wa.left))
            h = min(h, max(int(round(MIN_H * scale)), wa.bottom - wa.top))
            x = wa.left + max(0, ((wa.right - wa.left) - w) // 2)
            y = wa.top + max(0, ((wa.bottom - wa.top) - h) // 2)
            self.refresh()
            if self.view == "settings":
                self._enter_settings()
            _active_window = self
            try:
                hwnd = user32.CreateWindowExW(0, CLASS_NAME, WINDOW_TITLE, style, x, y, w, h,
                                              None, None, hinst, None)
                if not hwnd:
                    raise ctypes.WinError(ctypes.get_last_error())
                self.hwnd = hwnd
                self._timer = user32.SetTimer(hwnd, TIMER_REFRESH, REFRESH_MS, None)
                user32.ShowWindow(hwnd, SW_SHOW)
                user32.UpdateWindow(hwnd)
                self._bring_to_front()
            except Exception:
                if _active_window is self:
                    _active_window = None
                self.hwnd = None
                raise

        def request_close(self) -> None:
            if self.hwnd and user32.IsWindow(self.hwnd):
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

        def _bring_to_front(self) -> None:
            if not self.hwnd:
                return
            user32.ShowWindow(self.hwnd, SW_RESTORE if user32.IsIconic(self.hwnd) else SW_SHOW)
            user32.BringWindowToTop(self.hwnd)
            user32.SetForegroundWindow(self.hwnd)

        def _invalidate(self) -> None:
            """要求整窗重绘（首次显示、尺寸 / DPI / 字体 / 视图变化等）；数据变化用局部重绘。"""
            self._frame_valid = False
            if self.hwnd:
                user32.InvalidateRect(self.hwnd, None, False)

        @staticmethod
        def _system_dpi_scale() -> float:
            try:
                dpi = int(user32.GetDpiForSystem())
                if dpi > 0:
                    return dpi / 96.0
            except Exception:  # noqa: BLE001
                pass
            return 1.0

        # ------------------------------------------------------------ 视图切换
        def set_view(self, view: str) -> None:
            view = "settings" if view == "settings" else "dashboard"
            if view == self.view and view != "settings":
                if self.hwnd:
                    self._invalidate()
                return
            self.view = view
            self._hover_action = None
            if view == "settings":
                self._enter_settings()
            else:
                self.refresh()
                self._invalidate()

        def _enter_settings(self) -> None:
            try:
                self._autostart_checked = bool(self.autostart.status())
            except Exception:  # noqa: BLE001
                log.exception("read autostart status failed")
                self._autostart_checked = False
            if self.config is not None:
                self._data_dir = Path(self.config.data_dir)
                self._archive_dir = Path(self.config.archive_dir)
            else:
                base = Path(self.storage.db_path).parent if self.storage is not None else Path.home()
                self._data_dir = base
                self._archive_dir = base / "archive"
            self._invalidate()

        # ------------------------------------------------------------ 数据
        def refresh(self) -> None:
            try:
                now = int(self.now_fn())
                start, end = range_bounds(self.range_key, now)
                # 写版本号与数据取自同一把锁内的同一时刻：若查询完、采集线程又写入一次，
                # 版本号会大于快照版本，下一次定时 tick 仍会重查，不会把这次写入误当「已读」跳过。
                seq, data = self.storage.read_snapshot(
                    lambda conn: build_dashboard_data(conn, start, end))
            except Exception:  # noqa: BLE001
                log.exception("dashboard refresh failed")
                return
            self.now, self.start_ts, self.end_ts, self.data = now, start, end, data
            self._quick_sig = self._quick_state(now, seq=seq)
            try:
                paths = self.storage.app_paths() if self.storage is not None else {}
                if self.storage is not None:
                    for r in self.storage.read(lambda conn: conn.execute(
                            "SELECT process_name, MAX(exe_path) AS exe_path FROM game_runs "
                            "WHERE exe_path IS NOT NULL AND exe_path != '' GROUP BY process_name").fetchall()):
                        paths.setdefault(str(r["process_name"]).lower(), r["exe_path"])
                self._app_paths = paths
            except Exception:  # noqa: BLE001
                self._app_paths = {}

        def _load_font_size(self) -> str:
            raw = ""
            if self.config is not None:
                try:
                    raw = str(self.config.get("ui_font_size", DEFAULT_FONT_SIZE) or "")
                except Exception:  # noqa: BLE001
                    raw = ""
            return raw if raw in FONT_SIZE_SCALE else DEFAULT_FONT_SIZE

        def _quick_state(self, now: int | None = None, seq: int | None = None):
            """廉价变化检测：写库版本 / 暂停状态 / 统计区间 / 当前小时。都没变就不必查库、不必重绘。
            seq 传 None 时取 storage.write_seq 的当前值；refresh() 传入与数据同一快照的版本号。"""
            if now is None:
                try:
                    now = int(self.now_fn())
                except Exception:  # noqa: BLE001
                    now = int(self.now or 0)
            try:
                bounds = range_bounds(self.range_key, int(now))
            except Exception:  # noqa: BLE001
                bounds = (self.start_ts, self.end_ts)
            hour = datetime.fromtimestamp(int(now)).hour if self.range_key == "today" else -1
            if seq is None:
                seq = getattr(self.storage, "write_seq", 0) if self.storage is not None else 0
            return (int(seq), bool(getattr(self.controller, "is_paused", False)), bounds, hour,
                    self.range_key, self.view)

        def _panel_sigs_now(self) -> dict:
            """各面板当前的内容签名：只有签名变化的面板才需要重画。"""
            if self.view != "dashboard" or self.data is None:
                return {}
            d = self.data
            k = d.get("kpis") or {}
            hour = datetime.fromtimestamp(self.now).hour if (self.now and self.range_key == "today") else -1
            session = getattr(getattr(self.controller, "collector", None), "session", None)
            sid = session.get("id") if isinstance(session, dict) else None
            paused = bool(getattr(self.controller, "is_paused", False))
            return {
                "header": (paused, self.range_key),
                "kpis": repr(k),
                "apps": repr(d.get("top_apps")),
                "games": repr(d.get("games")),
                "categories": (repr(d.get("categories")), k.get("active_sec")),
                "hourly": (repr(d.get("hourly")), hour),
                "recent": (repr(d.get("recent")), sid, self.range_key),
                "footer": (repr(d.get("self_usage")), self.start_ts, self._hover_action),
            }

        def _flush_collector(self) -> None:
            """把采集器里进行中的会话 / 标记区间立刻写一次库，让界面看到最新进度。"""
            col = getattr(self.controller, "collector", None)
            if col is not None and hasattr(col, "flush"):
                try:
                    col.flush()
                except Exception:  # noqa: BLE001
                    log.exception("dashboard flush collector failed")

        def _auto_refresh(self) -> None:
            """定时器回调：仅在前台时刷新；在后台只记录不刷新。数据 / 状态没变时完全不查库不重绘。"""
            if not self._is_foreground:
                return
            if not self.hwnd or not user32.IsWindow(self.hwnd):
                return
            if not user32.IsWindowVisible(self.hwnd) or user32.IsIconic(self.hwnd):
                return
            try:
                now = int(self.now_fn())
            except Exception:  # noqa: BLE001
                return
            if self.data is not None and self._quick_state(now) == self._quick_sig:
                return
            self.refresh()
            self._after_refresh()

        def _on_activate(self) -> None:
            """窗口从后台切到前台：立刻把当前进度落库并刷新一次数据，只重绘有变化的面板。"""
            self._flush_collector()
            self.refresh()
            self._after_refresh()

        def _manual_refresh(self) -> None:
            """手动刷新按钮：落库当前进度 + 重新查库 + 只重绘变化区域。"""
            self._flush_collector()
            self.refresh()
            self._after_refresh()

        def _after_refresh(self) -> None:
            """refresh() 之后：对比面板签名，只重画变化的面板；整帧无效时退回整窗重绘。"""
            new_sigs = self._panel_sigs_now()
            if (self.view != "dashboard" or not self._frame_valid or self._frame_view != "dashboard"
                    or self._frame_lw <= 0):
                self._panel_sigs = {}
                self._invalidate()
                return
            old = self._panel_sigs or {}
            dirty = [name for name in PANEL_ORDER if old.get(name) != new_sigs.get(name)]
            if dirty:
                self._redraw_panels(dirty)
                self._panel_sigs = new_sigs

        def _panel_rect(self, name: str) -> tuple[float, float, float, float]:
            lw, lh = self._frame_lw, self._frame_lh
            pad = 3.0
            if name == "header":
                return (0.0, 0.0, lw, float(HEADER_H))
            if name == "footer":
                return (0.0, lh - FOOTER_H, lw, float(FOOTER_H))
            if name == "kpis":
                ks = self._layout.get("kpis") or []
                if not ks:
                    return (0.0, 0.0, lw, lh)
                x0 = min(r[0] for r in ks)
                y0 = min(r[1] for r in ks)
                x1 = max(r[0] + r[2] for r in ks)
                y1 = max(r[1] + r[3] for r in ks)
                return (x0 - pad, y0 - pad, x1 - x0 + 2 * pad, y1 - y0 + 2 * pad)
            r = self._layout.get(name)
            if not r:
                return (0.0, 0.0, lw, lh)
            x, y, w, h = r
            return (x - pad, y - pad, w + 2 * pad, h + 2 * pad)

        def _redraw_panels(self, names) -> None:
            """把指定面板画进离屏帧缓存，并把各自那一块 BitBlt 到窗口 DC（其余区域不动）。"""
            if (not self._frame_valid or self._bb_dc is None or self.view != "dashboard"
                    or self._frame_view != "dashboard" or self._frame_lw <= 0):
                self._invalidate()
                return
            bb = self._bb_dc
            lw, lh = self._frame_lw, self._frame_lh
            for name in names:
                if name == "header":
                    self._draw_header(bb, lw)
                elif name == "kpis":
                    self._draw_kpis(bb)
                elif name == "apps":
                    self._draw_apps(bb)
                elif name == "games":
                    self._draw_games(bb)
                elif name == "categories":
                    self._draw_categories(bb)
                elif name == "hourly":
                    self._draw_hourly(bb)
                elif name == "recent":
                    self._draw_recent(bb)
                elif name == "footer":
                    # 先铺回底部背景再重画按钮 / 文字，避免旧胶囊 / 旧文字留下残影
                    self._fill(bb, 0.0, lh - FOOTER_H, lw, float(FOOTER_H), 0, C_BG)
                    self._draw_footer(bb, lw, lh)
            self._panel_redraws += 1
            if not self.hwnd or not user32.IsWindow(self.hwnd):
                return
            hdc = user32.GetDC(self.hwnd)
            if not hdc:
                return
            try:
                k = self._frame_k
                for name in names:
                    rx, ry, rw, rh = self._panel_rect(name)
                    x0 = int(round(rx * k))
                    y0 = int(round(ry * k))
                    x1 = int(round((rx + rw) * k))
                    y1 = int(round((ry + rh) * k))
                    cw, ch = self._bb_size
                    x0, y0 = max(0, x0), max(0, y0)
                    x1, y1 = min(cw, x1), min(ch, y1)
                    if x1 > x0 and y1 > y0:
                        gdi32.BitBlt(hdc, x0, y0, x1 - x0, y1 - y0, bb, x0, y0, SRCCOPY)
            finally:
                user32.ReleaseDC(self.hwnd, hdc)

        # ------------------------------------------------------------ 消息
        def _on_message(self, hwnd, msg, wparam, lparam):
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_PAINT:
                self._on_paint(hwnd)
                return 0
            if msg == WM_SIZE:
                self._invalidate()
                return 0
            if msg == WM_GETMINMAXINFO:
                info = ctypes.cast(lparam, ctypes.POINTER(MINMAXINFO)).contents
                mw, mh = self._min_track_size()
                info.ptMinTrackSize.x = mw
                info.ptMinTrackSize.y = mh
                return 0
            if msg == WM_TIMER:
                # 只有主界面、且窗口在前台时才定时刷新；数据没变化时不查库不重绘
                if int(wparam) == TIMER_REFRESH and self.view == "dashboard":
                    self._auto_refresh()
                return 0
            if msg == WM_ACTIVATE:
                # 切到后台：只记录不刷新；切回前台：立刻刷新一次数据
                active = (int(wparam) & 0xFFFF) != WA_INACTIVE
                was = self._is_foreground
                self._is_foreground = active
                if active and not was:
                    self._on_activate()
                return 0
            if msg == WM_DPICHANGED:
                # 窗口拖到不同 DPI 的显示器：按系统建议的矩形调整窗口大小，下一次绘制自动按新 DPI 缩放
                rc = ctypes.cast(lparam, ctypes.POINTER(wt.RECT)).contents
                user32.MoveWindow(hwnd, rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top, True)
                return 0
            if msg == WM_MOUSEMOVE:
                self._on_mouse_move(lparam)
                return 0
            if msg == WM_MOUSELEAVE:
                self._on_mouse_leave()
                return 0
            if msg == WM_LBUTTONDOWN:
                self._on_lbutton_down(lparam)
                return 0
            if msg == WM_LBUTTONUP:
                self._on_mouse_up(lparam)
                return 0
            if msg == WM_RBUTTONUP:
                self._on_rbutton_up(lparam)
                return 0
            if msg == WM_MOUSEWHEEL:
                self._on_mouse_wheel(wparam, lparam)
                return 0
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                self._cleanup(hwnd)
                return 0
            return None

        def _min_track_size(self) -> tuple[int, int]:
            scale = self._dpi_scale or 1.0
            rc = wt.RECT(0, 0, int(round(MIN_W * scale)), int(round(MIN_H * scale)))
            user32.AdjustWindowRectEx(ctypes.byref(rc), WS_OVERLAPPEDWINDOW, False, 0)
            return rc.right - rc.left, rc.bottom - rc.top

        def _clear_fonts(self) -> None:
            for f in self._fonts.values():
                try:
                    gdi32.DeleteObject(f)
                except Exception:  # noqa: BLE001
                    pass
            self._fonts.clear()

        def _clear_icons(self) -> None:
            for bmp, _ts in self._icons.values():
                if bmp:
                    _icons.dispose_bitmap(bmp)
            self._icons.clear()

        def _free_backbuffer(self) -> None:
            if self._bb_dc:
                try:
                    if self._bb_old:
                        gdi32.SelectObject(self._bb_dc, self._bb_old)
                    if self._bb_bmp:
                        gdi32.DeleteObject(self._bb_bmp)
                    gdi32.DeleteDC(self._bb_dc)
                except Exception:  # noqa: BLE001
                    pass
            self._bb_dc = self._bb_bmp = self._bb_old = None
            self._bb_size = (0, 0)
            self._frame_valid = False

        def _backbuffer(self, src_dc, w: int, h: int):
            """按客户区物理尺寸缓存离屏位图，返回内存 DC；创建失败返回 None（退回直接绘制）。"""
            if self._bb_dc and self._bb_size == (w, h):
                return self._bb_dc
            self._free_backbuffer()
            dc = gdi32.CreateCompatibleDC(src_dc)
            if not dc:
                return None
            bmp = gdi32.CreateCompatibleBitmap(src_dc, int(w), int(h))
            if not bmp:
                gdi32.DeleteDC(dc)
                return None
            self._bb_old = gdi32.SelectObject(dc, bmp)
            self._bb_dc, self._bb_bmp, self._bb_size = dc, bmp, (w, h)
            return dc

        def _cleanup(self, hwnd) -> None:
            global _active_window
            if self._timer:
                try:
                    user32.KillTimer(hwnd, self._timer)
                except Exception:  # noqa: BLE001
                    pass
                self._timer = None
            self._clear_icons()
            self._free_backbuffer()
            self._clear_fonts()
            self.hwnd = None
            self._layout = {}
            self._hit_buttons = []
            self._tab_rects = []
            self._hover_action = None
            self._hit_rows = {"apps": [], "games": [], "recent": []}
            self._hit_scrollbars = {}
            self._scroll = {"apps": 0, "games": 0, "recent": 0}
            self._scroll_info = {}
            self._row_hover = None
            self._dragging_scroll = None
            self._tracking_mouse = False
            self._frame_valid = False
            self._panel_sigs = {}
            self._quick_sig = None
            if _active_window is self:
                _active_window = None

        @staticmethod
        def _xy(lparam) -> tuple[int, int]:
            x = ctypes.c_short(lparam & 0xFFFF).value
            y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
            return int(x), int(y)

        def _logical(self, lparam) -> tuple[float, float]:
            x, y = self._xy(lparam)
            s = self._dpi_scale or 1.0
            return x / s, y / s

        def _hit(self, x: float, y: float):
            for bx, by, bw, bh, action in self._hit_buttons:
                if bx <= x < bx + bw and by <= y < by + bh:
                    return "button", action
            for tx, ty, tw, th, key in self._tab_rects:
                if tx <= x < tx + tw and ty <= y < ty + th:
                    return "tab", key
            return None, None

        def _hit_card(self, x: float, y: float):
            """当前鼠标下的清单卡片：(面板, 行索引, item) 或 None。"""
            for panel, rows in self._hit_rows.items():
                for rx, ry, rw, rh, idx, item in rows:
                    if rx <= x < rx + rw and ry <= y < ry + rh:
                        return panel, idx, item
            return None

        def _hit_scrollbar(self, x: float, y: float):
            for panel, info in self._hit_scrollbars.items():
                if (info["x"] <= x < info["x"] + info["w"]
                        and info["y"] <= y < info["y"] + info["h"]):
                    return panel, info
            return None

        def _panel_of_point(self, x: float, y: float) -> str | None:
            for name in ("apps", "games", "recent"):
                r = self._layout.get(name)
                if r and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]:
                    return name
            return None

        def _cursor_inside(self) -> bool:
            if not self.hwnd:
                return False
            try:
                cur = wt.POINT()
                if not user32.GetCursorPos(ctypes.byref(cur)):
                    return False
                user32.ScreenToClient(self.hwnd, ctypes.byref(cur))
                s = self._dpi_scale or 1.0
                return (0 <= cur.x / s < self._frame_lw
                        and 0 <= cur.y / s < self._frame_lh)
            except Exception:  # noqa: BLE001
                return False

        def _on_mouse_move(self, lparam) -> None:
            x, y = self._logical(lparam)
            if self._dragging_scroll is not None:
                self._drag_scroll_to(y)
                return
            if not self._tracking_mouse and self.hwnd and self._cursor_inside():
                try:
                    tme = TRACKMOUSEEVENT()
                    tme.cbSize = ctypes.sizeof(TRACKMOUSEEVENT)
                    tme.dwFlags = TME_LEAVE
                    tme.hwndTrack = self.hwnd
                    tme.dwHoverTime = 0
                    if user32.TrackMouseEvent(ctypes.byref(tme)):
                        self._tracking_mouse = True
                except Exception:  # noqa: BLE001
                    pass
            kind, val = self._hit(x, y)
            hover = val if kind == "button" else None
            if hover != self._hover_action:
                self._hover_action = hover
                if self.view == "dashboard" and self._frame_valid:
                    # 主界面按钮只在底部：只重画底栏一块即可
                    self._redraw_panels(["footer"])
                else:
                    self._invalidate()
            card = self._hit_card(x, y)
            hover_row = (card[0], card[1]) if card else None
            if hover_row != self._row_hover:
                old = self._row_hover
                self._row_hover = hover_row
                if self.view == "dashboard" and self._frame_valid:
                    panels = []
                    if old and old[0] not in panels:
                        panels.append(old[0])
                    if hover_row and hover_row[0] not in panels:
                        panels.append(hover_row[0])
                    if panels:
                        self._redraw_panels(panels)
                elif self.view == "dashboard":
                    self._invalidate()

        def _on_mouse_leave(self) -> None:
            self._tracking_mouse = False
            if self._cursor_inside():
                return   # 光标本就在窗口内（如合成消息），不当作真正离开
            panels = []
            if self._hover_action is not None:
                self._hover_action = None
                panels.append("footer")
            if self._row_hover is not None:
                panels.append(self._row_hover[0])
                self._row_hover = None
            if panels:
                if self.view == "dashboard" and self._frame_valid:
                    seen = []
                    for p in panels:
                        if p not in seen:
                            seen.append(p)
                    self._redraw_panels(seen)
                else:
                    self._invalidate()

        def _on_lbutton_down(self, lparam) -> None:
            if self.view != "dashboard":
                return
            x, y = self._logical(lparam)
            hit = self._hit_scrollbar(x, y)
            if not hit:
                return
            panel, info = hit
            if info["max"] <= 0:
                return
            ty = info["thumb_y"]
            th = info["thumb_h"]
            if ty <= y <= ty + th:
                grab = y - ty
            else:
                grab = th / 2.0
                self._set_scroll(panel, self._scroll_from_y(info, y, grab))
            self._dragging_scroll = (panel, grab)

        def _scroll_from_y(self, info: dict, y: float, grab: float) -> int:
            track_h = info["h"]
            th = info["thumb_h"]
            maxs = info["max"]
            if track_h - th <= 0 or maxs <= 0:
                return 0
            ratio = (y - grab - info["y"]) / (track_h - th)
            ratio = max(0.0, min(1.0, ratio))
            return int(round(ratio * maxs))

        def _drag_scroll_to(self, y: float) -> None:
            if not self._dragging_scroll:
                return
            panel, grab = self._dragging_scroll
            info = self._hit_scrollbars.get(panel)
            if not info:
                return
            self._set_scroll(panel, self._scroll_from_y(info, y, grab))

        def _set_scroll(self, panel: str, value: int) -> None:
            info = self._scroll_info.get(panel) or {}
            maxs = int(info.get("max", 0))
            val = max(0, min(maxs, int(value)))
            if val == self._scroll.get(panel, 0):
                return
            self._scroll[panel] = val
            self._row_hover = None
            if self.view == "dashboard" and self._frame_valid:
                self._redraw_panels([panel])

        def _on_mouse_wheel(self, wparam, lparam) -> None:
            if self.view != "dashboard" or not self.hwnd:
                return
            delta = ctypes.c_short((int(wparam) >> 16) & 0xFFFF).value
            if not delta:
                return
            pt = wt.POINT(ctypes.c_short(lparam & 0xFFFF).value,
                          ctypes.c_short((lparam >> 16) & 0xFFFF).value)
            user32.ScreenToClient(self.hwnd, ctypes.byref(pt))
            s = self._dpi_scale or 1.0
            panel = self._panel_of_point(pt.x / s, pt.y / s)
            if not panel:
                return
            info = self._scroll_info.get(panel) or {}
            if int(info.get("max", 0)) <= 0:
                return
            # 一格滚轮（120）滚动 1 行；高精度滚轮 / 触控板的小增量先累积，攒够一格再滚，
            # 避免细碎 delta 每个事件都推进一行导致过快
            acc = int(self._wheel_acc.get(panel, 0)) + int(delta)
            notches = int(acc / 120)   # 向零取整
            self._wheel_acc[panel] = acc - notches * 120
            if not notches:
                return
            steps = abs(notches) * SCROLL_STEP_ROWS
            cur = int(self._scroll.get(panel, 0))
            self._set_scroll(panel, cur - steps if notches > 0 else cur + steps)

        def _on_mouse_up(self, lparam) -> None:
            if self._dragging_scroll is not None:
                self._dragging_scroll = None
                return
            x, y = self._logical(lparam)
            kind, val = self._hit(x, y)
            if kind == "tab":
                if val != self.range_key:
                    self.range_key = val
                    self._scroll = {"apps": 0, "games": 0, "recent": 0}
                    self._row_hover = None
                    self.refresh()
                    self._invalidate()
            elif kind == "button":
                self._on_button(val)

        # ------------------------------------------------------------ 右键重命名
        def _on_rbutton_up(self, lparam) -> None:
            if self.view != "dashboard":
                return
            x, y = self._logical(lparam)
            card = self._hit_card(x, y)
            if card:
                self._open_rename(card[0], card[2])

        def _reload_custom_tags(self) -> None:
            """从数据库重新读取用户新建的标签。"""
            st = getattr(self, "storage", None)
            try:
                self._custom_tags = (st.custom_categories()
                                     if st is not None and hasattr(st, "custom_categories") else [])
            except Exception:  # noqa: BLE001
                self._custom_tags = []

        def _refresh_cat_maps(self) -> None:
            self._cat_labels = _taxonomy.labels(self._custom_tags)
            self._cat_colors = _taxonomy.colors(self._custom_tags)

        def _cat_name(self, key: str) -> str:
            key = key or "other"
            return self._cat_labels.get(key) or CATEGORIES.get(key, key)

        def _cat_rgb(self, key: str):
            key = key or "other"
            hexstr = self._cat_colors.get(key)
            if hexstr:
                try:
                    return _rgb(hexstr)
                except Exception:  # noqa: BLE001
                    pass
            return CAT_RGB.get(key, C_SUB)

        def _add_custom_tag(self, name: str) -> dict | None:
            """保存新建的标签并刷新内存里的标签列表。"""
            st = getattr(self, "storage", None)
            if st is None or not hasattr(st, "add_custom_category"):
                return None
            try:
                info = st.add_custom_category(name)
            except Exception:  # noqa: BLE001
                log.exception("save custom category failed")
                return None
            self._reload_custom_tags()
            self._refresh_cat_maps()
            return info

        def _open_rename(self, panel: str, item: dict) -> None:
            proc = str(item.get("process_name") or "").strip()
            if panel == "games":
                current = str(item.get("name") or "").strip()
                selected = "game"
            elif panel == "recent":
                current = str(item.get("app_name") or "").strip()
                is_game = bool(item.get("game_name")) or item.get("category") == "game"
                selected = "game" if is_game else str(item.get("category") or "other")
            else:
                current = str(item.get("name") or "").strip()
                selected = str(item.get("category") or "other")
            if not proc or proc.lower() in ("来时路.exe", "laishilu.exe"):
                return
            exe_path = str(item.get("exe_path") or "")
            if _catalog_mod.is_generic_process(proc) and not exe_path:
                _sui._msg_info("这条记录无法确定唯一的程序路径。请打开目标程序后，在最近记录中右键重命名。",
                               "来时路 · 重命名", self.hwnd)
                return
            self._reload_custom_tags()
            self._refresh_cat_maps()
            tags = _taxonomy.tag_list(self._custom_tags)
            if selected not in {t["key"] for t in tags}:
                tags.append({"key": selected, "name": self._cat_name(selected),
                             "color": self._cat_colors.get(selected) or "#94a3b8", "builtin": False})
            try:
                res = _rename_ui.prompt_rename(self.hwnd, current or proc, tags=tags, selected=selected,
                                               font_scale=self._fs)
            except Exception:  # noqa: BLE001
                log.exception("rename dialog failed")
                return
            if not res:
                return
            new_name = str(res.get("name") or "").strip()
            tag = str(res.get("tag") or selected or "other").strip()
            # 弹窗里新建的标签：逐个保存到数据库，再把临时 key 换成真实 key
            temp_map: dict[str, str] = {}
            for nt in (res.get("new_tags") or []):
                saved = self._add_custom_tag(str(nt.get("name") or ""))
                if saved:
                    temp_map[str(nt.get("key") or "")] = str(saved["key"])
            if tag in temp_map:
                tag = temp_map[tag]
            if not self._apply_rename(proc, new_name, tag, old_name=current, exe_path=exe_path):
                _sui._msg_info("未能完整保存重命名，请检查记录和日志。", "来时路 · 重命名", self.hwnd)

        def _apply_rename(self, process_name: str, new_name: str, tag: str = "other",
                          old_name: str | None = None, exe_path: str = "") -> bool:
            """应用重命名：写入识别名单 + 回填历史记录 + 清采集缓存 + 刷新界面。

            tag 是标签 key：`game` 表示识别为游戏（进游戏排行榜），其余为软件分类（内置或自定义标签 key）。
            """
            proc = str(process_name or "").strip()
            title = str(new_name or "").strip()[:60]
            generic = _catalog_mod.is_generic_process(proc)
            if not proc or not title or (generic and not exe_path):
                return False
            tag = str(tag or "other").strip() or "other"
            if tag != "game" and tag not in self._cat_labels and tag not in CATEGORIES:
                tag = "other"
            is_game = tag == "game"
            cat = "game" if is_game else tag
            # 同一软件可能有多个进程名（主程序 + 辅助进程，共用显示名）：
            # 历史记录按进程名 + 旧显示名一起迁移，识别名单也给这些进程都写好，后续采集才不会再漏回旧标签
            procs = {proc.lower()}
            if not generic and old_name and self.storage is not None and hasattr(self.storage, "process_names_for_app"):
                try:
                    procs.update(self.storage.process_names_for_app(old_name))
                except Exception:  # noqa: BLE001
                    log.exception("list app processes failed")
            cat_obj = getattr(self.controller, "catalog", None)
            if cat_obj is not None and hasattr(cat_obj, "set_custom_entry"):
                for pn in sorted(procs):
                    if not generic and _catalog_mod.is_generic_process(pn):
                        continue
                    exe = exe_path if generic else ""
                    try:
                        if not cat_obj.set_custom_entry(pn, title, is_game, category=cat, exe_path=exe):
                            return False
                    except Exception:  # noqa: BLE001
                        log.exception("save custom catalog entry failed: %s", pn)
                        return False
            if self.storage is not None and hasattr(self.storage, "reclassify_process"):
                try:
                    self.storage.reclassify_process(proc, title, is_game, category=cat,
                                                    old_name=old_name or title, exe_path=exe_path)
                except Exception:  # noqa: BLE001
                    log.exception("reclassify process records failed")
                    return False
            col = getattr(self.controller, "collector", None)
            if col is not None and hasattr(col, "invalidate_caches"):
                try:
                    col.invalidate_caches(old_app_name=old_name, new_app_name=title)
                except Exception:  # noqa: BLE001
                    log.exception("invalidate collector caches failed")
            self._row_hover = None
            self.refresh()
            self._after_refresh()
            if self.view == "dashboard" and not self._frame_valid:
                self._invalidate()
            return True

        def _on_button(self, action: str) -> None:
            try:
                if action == "dir":
                    self.controller.open_data_dir()
                elif action == "refresh":
                    self._manual_refresh()
                elif action == "settings":
                    self.set_view("settings")
                elif action == "back":
                    self.set_view("dashboard")
                elif action == "autostart":
                    self._toggle_autostart()
                elif action == "open_data":
                    self._open_folder(self._data_dir)
                elif action == "open_archive":
                    self._open_folder(self._archive_dir)
                elif action == "change_archive":
                    self._change_archive_dir()
                elif action == "reset":
                    self._do_reset()
                elif action.startswith("font:"):
                    self._set_font_size(action.split(":", 1)[1])
            except Exception:  # noqa: BLE001
                log.exception("dashboard button %s failed", action)

        # ------------------------------------------------------------ 设置页动作
        def _set_font_size(self, key: str) -> None:
            """切换字体大小档位：立即生效（清字体缓存重绘）并保存到 config.json。"""
            if key not in FONT_SIZE_SCALE:
                return
            # 先落盘再切换界面状态，避免外部（验收测试）看到新档位时配置还没写完的时序竞争
            if self.config is not None:
                try:
                    if str(self.config.get("ui_font_size", "")) != key:
                        self.config.set("ui_font_size", key)
                        self.config.save()
                except Exception:  # noqa: BLE001
                    log.exception("save ui_font_size failed")
            self._font_size = key
            self._fs = font_scale(key)
            self._clear_fonts()
            self._invalidate()

        def _toggle_autostart(self) -> None:
            new = not self._autostart_checked
            try:
                if new:
                    self.autostart.install(_sui.build_command())
                else:
                    self.autostart.uninstall()
            except Exception as e:  # noqa: BLE001
                log.exception("apply autostart setting failed")
                _sui._msg_info(f"保存失败：无法修改当前用户的启动项，请稍后再试。\n\n{e}",
                               _sui.SETTINGS_TITLE, self.hwnd)
                return
            self._autostart_checked = new
            if self.storage is not None:
                try:
                    self.storage.set_meta("autostart_prompted", "1")
                except Exception:  # noqa: BLE001
                    log.exception("save autostart_prompted failed")
            self._invalidate()

        def _open_folder(self, path) -> None:
            try:
                p = Path(path)
                p.mkdir(parents=True, exist_ok=True)
                os.startfile(str(p))  # type: ignore[attr-defined]
            except Exception as e:  # noqa: BLE001
                log.exception("open folder failed: %s", path)
                _sui._msg_info(f"无法打开文件夹：\n{path}\n\n{e}", _sui.SETTINGS_TITLE, self.hwnd)

        def _persist_archive_dir(self) -> None:
            if self.config is None:
                return
            default_dir = Path(self.config.data_dir) / "archive"
            new = "" if self._archive_dir == default_dir else str(self._archive_dir)
            if str(self.config.get("archive_dir") or "") != new:
                self.config.set("archive_dir", new)
                self.config.save()

        def _change_archive_dir(self) -> None:
            chosen = _sui._choose_folder(self.hwnd, "选择存档文件存放位置", str(self._archive_dir))
            if not chosen:
                return
            p = Path(chosen)
            try:
                p.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryFile(dir=str(p)):
                    pass
            except OSError as e:
                _sui._msg_info(f"无法使用这个文件夹：\n{p}\n\n{e}", _sui.SETTINGS_TITLE, self.hwnd)
                return
            self._archive_dir = p
            self._persist_archive_dir()
            self._invalidate()

        def _do_reset(self) -> None:
            now = int(self.now_fn())
            if self.storage is not None:
                target = self.storage.next_reset_archive(self._archive_dir, now)
            else:
                target = reset_archive_path(self._archive_dir, now)
            text = (
                "确定要重置数据吗？\n\n"
                "重置后会开一份新的存档：\n"
                "  · 当前所有记录会先归档保存为一份只读存档（不会丢失）：\n"
                f"    {target}\n"
                "  · 当前记录清空，从现在开始重新记录\n"
                "  · 已生成的年度报告和设置不受影响\n\n"
                "存档位置可以在本页面「存档位置」里更改。"
            )
            if not _sui._msg_yes_no(text, "来时路 · 重置数据", self.hwnd):
                return
            self._persist_archive_dir()
            try:
                if self.controller is not None and hasattr(self.controller, "reset_data"):
                    path = self.controller.reset_data()
                elif self.storage is not None:
                    path = self.storage.archive_and_reset(self._archive_dir, now)
                else:
                    raise RuntimeError("没有可用的数据存储")
            except Exception as e:  # noqa: BLE001
                log.exception("reset data failed")
                _sui._msg_info(f"重置失败：\n{e}", _sui.SETTINGS_TITLE, self.hwnd)
                return
            self.last_archive_path = Path(path) if path else None
            self.refresh()
            self._invalidate()
            _sui._msg_info("已重置，新的存档已开始记录。\n\n旧记录已归档保存到：\n"
                           f"{path}", "来时路 · 重置完成", self.hwnd)

        # ------------------------------------------------------------ 绘制入口
        def _on_paint(self, hwnd) -> None:
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            try:
                rc = wt.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rc))
                w, h = rc.right - rc.left, rc.bottom - rc.top
                if w <= 0 or h <= 0:
                    return
                dpi = 96
                try:
                    d = int(user32.GetDpiForWindow(hwnd))
                    if d > 0:
                        dpi = d
                except Exception:  # noqa: BLE001
                    pass
                scale = dpi / 96.0
                self._dpi_scale = scale
                self._k = scale
                lw, lh = w / scale, h / scale
                same = (self._frame_valid and self._bb_dc is not None and self._bb_size == (w, h)
                        and abs(self._frame_k - scale) < 1e-6 and self._frame_view == self.view
                        and self._frame_font == self._font_size)
                if same:
                    # 帧缓存有效：只把本次需要重画的区域（rcPaint）从缓存贴到屏幕，不重画界面
                    rp = ps.rcPaint
                    x0, y0 = max(0, rp.left), max(0, rp.top)
                    x1, y1 = min(w, rp.right), min(h, rp.bottom)
                    if x1 > x0 and y1 > y0:
                        gdi32.BitBlt(hdc, x0, y0, x1 - x0, y1 - y0, self._bb_dc, x0, y0, SRCCOPY)
                else:
                    mem = None
                    self._frame_valid = False
                    try:
                        mem = self._backbuffer(hdc, w, h)
                        target = mem or hdc
                        rendered = True
                        try:
                            self._draw(target, lw, lh)
                        except Exception:  # noqa: BLE001
                            rendered = False
                            log.exception("dashboard render failed")
                            self._draw_error_frame(target, lw, lh)
                        if mem:
                            gdi32.BitBlt(hdc, 0, 0, w, h, mem, 0, 0, SRCCOPY)
                        self._frame_valid = bool(mem and rendered)
                    except Exception:  # noqa: BLE001
                        # 即使离屏位图创建失败，也要尽量把可见客户区铺满，避免黑边残留。
                        log.exception("dashboard paint fallback failed")
                        self._draw_error_frame(hdc, lw, lh)
                        self._frame_valid = False
                    self._frame_size = (w, h)
                    self._frame_k = scale
                    self._frame_view = self.view
                    self._frame_font = self._font_size
                    self._frame_lw, self._frame_lh = lw, lh
                    self._panel_sigs = self._panel_sigs_now() if self.view == "dashboard" else {}
                self._paint_count += 1
            finally:
                user32.EndPaint(hwnd, ctypes.byref(ps))

        # ------------------------------------------------------------ 绘制原语（逻辑坐标 -> 物理像素）
        def _font(self, px: int, weight: int):
            if abs(self._font_k - self._k) > 1e-6:
                self._clear_fonts()
                self._font_k = self._k
            dev = max(1, int(round(int(px) * self._fs * self._k)))
            key = (dev, int(weight))
            f = self._fonts.get(key)
            if f is None:
                f = gdi32.CreateFontW(-dev, 0, 0, 0, int(weight), 0, 0, 0, DEFAULT_CHARSET,
                                      0, 0, CLEARTYPE_QUALITY, 0, _font_face())
                self._fonts[key] = f
            return f

        def _fill(self, dc, x, y, w, h, r: int, color, outline=None) -> None:
            k = self._k
            X, Y = int(round(x * k)), int(round(y * k))
            W = max(0, int(round((x + w) * k)) - X)
            H = max(0, int(round((y + h) * k)) - Y)
            if W <= 0 or H <= 0:
                return
            R = max(0.0, min(float(r) * k, W / 2.0, H / 2.0))
            if _gp_ok():
                _gp.fill_round_rect(dc, X, Y, W, H, R, color, outline,
                                    max(1.0, round(k * 1.0)) if outline is not None else 0.0)
                return
            # GDI+ 不可用时的回退（Windows 10/11 上不会走到）
            brush = gdi32.CreateSolidBrush(_cr(color))
            pen = gdi32.CreatePen(PS_SOLID, max(1, int(round(k))),
                                  _cr(outline if outline is not None else color))
            ob = gdi32.SelectObject(dc, brush)
            op = gdi32.SelectObject(dc, pen)
            ri = int(round(R))
            if ri > 0:
                gdi32.RoundRect(dc, X, Y, X + W, Y + H, ri * 2, ri * 2)
            else:
                gdi32.Rectangle(dc, X, Y, X + W, Y + H)
            gdi32.SelectObject(dc, ob)
            gdi32.SelectObject(dc, op)
            gdi32.DeleteObject(brush)
            gdi32.DeleteObject(pen)

        def _grad(self, dc, x, y, w, h, r: int, c1, c2, mode: str = "v") -> None:
            """线性渐变圆角矩形（GDI+；不可用时退回纯色）。mode: v 垂直 / h 水平 / d 对角。"""
            k = self._k
            X, Y = int(round(x * k)), int(round(y * k))
            W = max(0, int(round((x + w) * k)) - X)
            H = max(0, int(round((y + h) * k)) - Y)
            if W <= 0 or H <= 0:
                return
            R = max(0.0, min(float(r) * k, W / 2.0, H / 2.0))
            if mode == "h":
                x1, y1, x2, y2 = X, Y, X + W, Y
            elif mode == "d":
                x1, y1, x2, y2 = X, Y, X + W, Y + H
            else:
                x1, y1, x2, y2 = X, Y, X, Y + H
            if _gp_ok() and _gp.fill_round_rect_grad(dc, X, Y, W, H, R, c1, c2, x1, y1, x2, y2):
                return
            self._fill(dc, x, y, w, h, r, c1)

        def _backdrop(self, dc, w: float, h: float) -> None:
            """窗口背景：暖纸色纯色底（无渐变，便于局部重绘保持一致）。"""
            self._fill(dc, 0, 0, w, h, 0, C_BG)

        def _draw_error_frame(self, dc, w: float, h: float) -> None:
            """绘制异常时的完整兜底帧，避免 WM_PAINT 异常留下白屏或未初始化黑块。"""
            try:
                self._backdrop(dc, w, h)
                self._text(dc, 24, max(24.0, h / 2.0 - 14), max(40.0, w - 48), 28,
                           "界面暂时无法显示，请点击刷新", 14, 500, C_BODY, "center", ellipsis=False)
            except Exception:  # noqa: BLE001
                # 这里不能再让异常冒泡回窗口过程，否则客户区会保留上一轮的黑色位图。
                pass

        def _setting_card(self, dc, x: float, y: float, w: float, h: float) -> None:
            """设置页卡片：白底 + 细边框 + 轻投影。"""
            self._card(dc, x, y, w, h)

        def _dot(self, dc, x, y, size: float, color) -> None:
            k = self._k
            X, Y = int(round(x * k)), int(round(y * k))
            S = max(1, int(round(size * k)))
            if _gp_ok():
                _gp.fill_ellipse(dc, X, Y, S, S, color)
                return
            brush = gdi32.CreateSolidBrush(_cr(color))
            pen = gdi32.CreatePen(PS_SOLID, 1, _cr(color))
            ob = gdi32.SelectObject(dc, brush)
            op = gdi32.SelectObject(dc, pen)
            gdi32.Ellipse(dc, X, Y, X + S, Y + S)
            gdi32.SelectObject(dc, ob)
            gdi32.SelectObject(dc, op)
            gdi32.DeleteObject(brush)
            gdi32.DeleteObject(pen)

        def _check(self, dc, x, y, size: float, color) -> None:
            """勾选标记（矢量折线，圆头）。"""
            k = self._k
            pts = [
                (int(round((x + size * 0.24) * k)), int(round((y + size * 0.52) * k))),
                (int(round((x + size * 0.43) * k)), int(round((y + size * 0.71) * k))),
                (int(round((x + size * 0.77) * k)), int(round((y + size * 0.31) * k))),
            ]
            if _gp_ok():
                _gp.stroke_polyline(dc, pts, color, max(1.5, 2.0 * k), round_caps=True)

        def _text(self, dc, x, y, w, h, s, px: int, weight: int, color,
                  align: str = "left", ellipsis: bool = True) -> None:
            if not s:
                return
            k = self._k
            gdi32.SelectObject(dc, self._font(px, weight))
            gdi32.SetBkMode(dc, TRANSPARENT)
            gdi32.SetTextColor(dc, _cr(color))
            rc = wt.RECT(int(round(x * k)), int(round(y * k)),
                         int(round((x + w) * k)), int(round((y + h) * k)))
            flags = DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX | {"left": DT_LEFT, "center": DT_CENTER,
                                                                 "right": DT_RIGHT}[align]
            if ellipsis:
                flags |= DT_END_ELLIPSIS
            user32.DrawTextW(dc, s, len(s), ctypes.byref(rc), flags)

        def _text_block(self, dc, x, y, w, lines, px: int, weight: int, color,
                        line_h: float = 20.0, align: str = "left", ellipsis: bool = False) -> None:
            lh = line_h * max(1.0, self._fs / 1.12)  # 行距随字号档位放大，避免大字挤在一起
            for i, line in enumerate(lines):
                self._text(dc, x, y + i * lh, w, lh, line, px, weight, color, align,
                           ellipsis=ellipsis)

        def _tw(self, dc, s: str, px: int, weight: int) -> float:
            """文本宽度（逻辑像素）。"""
            gdi32.SelectObject(dc, self._font(px, weight))
            sz = wt.SIZE()
            gdi32.GetTextExtentPoint32W(dc, s, len(s), ctypes.byref(sz))
            return sz.cx / self._k

        def _card(self, dc, x, y, w, h, fill=None, border=None, radius: int = 14,
                  shadow: bool = True) -> None:
            if shadow:
                if _gp_ok():
                    # 柔和阴影：外层淡、内层稍深，每层为预混好的不透明颜色（局部重绘不会叠加变黑）
                    for spread, color in SOFT_SHADOW_LAYERS:
                        self._fill(dc, x - spread, y - spread + SOFT_SHADOW_DY,
                                   w + 2 * spread, h + 2 * spread,
                                   radius + spread, color)
                else:
                    self._fill(dc, x, y + 1, w, h, radius, SOFT_SHADOW_LAYERS[-1][1])
            self._fill(dc, x, y, w, h, radius, fill or C_CARD, border or C_BORDER)

        def _card_title(self, dc, x, y, w, title: str, sub: str = "") -> None:
            self._text(dc, x + 20, y + 13, w - 40, 24, title, 15, 700, C_TEXT, ellipsis=False)
            if sub:
                tw = self._tw(dc, title, 15, 700)
                self._text(dc, x + 20 + tw + 9, y + 15, max(0, w - 40 - tw - 9), 22, sub, 11, 400,
                           C_FAINT, ellipsis=True)

        def _empty(self, dc, x, y, w, h, text: str = "该区间还没有记录") -> None:
            self._text(dc, x, y, w, h, text, 13, 400, C_FAINT, "center", ellipsis=False)

        def _button(self, dc, x, y, w, h, label: str, action: str, kind: str = "normal",
                    radius: int = 10):
            hovered = self._hover_action == action
            if kind == "danger":
                bg, border, fg = (C_DANGER_HOVER if hovered else C_DANGER_SOFT), C_DANGER_BORDER, C_DANGER
            else:
                bg = C_ACCENT_SOFT if hovered else C_CARD
                border = (147, 180, 250) if hovered else C_SEG_BORDER
                fg = C_ACCENT_DARK if hovered else C_BODY
            self._fill(dc, x, y, w, h, radius, bg, border)
            self._text(dc, x, y, w, h, label, 12, 600, fg, "center", ellipsis=False)
            return (x, y, w, h, action)

        # ------------------------------------------------------------ 整体绘制
        def _draw(self, dc, w: float, h: float) -> None:
            self._hit_rows = {"apps": [], "games": [], "recent": []}
            self._hit_scrollbars = {}
            if self.view == "settings":
                self._draw_settings(dc, w, h)
                return
            if self.data is None:
                self.data = _empty_data()
            self._layout = compute_layout(w, h)
            self._backdrop(dc, w, h)
            self._draw_header(dc, w)
            self._draw_kpis(dc)
            self._draw_apps(dc)
            self._draw_games(dc)
            self._draw_categories(dc)
            self._draw_hourly(dc)
            self._draw_recent(dc)
            self._draw_footer(dc, w, h)

        def _draw_header(self, dc, w: float) -> None:
            x0 = self._layout.get("x0", MARGIN)
            content_w = self._layout.get("content_w", w - 2 * MARGIN)
            # 小型品牌标记让顶栏从纯文字变成稳定的视觉锚点，仍然使用矢量绘制。
            self._grad(dc, x0, 10, 30, 30, 9, C_GRAD_BLUE_A, C_GRAD_BLUE_B, "d")
            self._text(dc, x0, 10, 30, 30, "来", 16, 700, (255, 253, 248), "center", ellipsis=False)
            brand_x = x0 + 42
            self._text(dc, brand_x, 8, 160, 36, "来时路", 24, 700, C_TEXT, ellipsis=False)
            tw = self._tw(dc, "来时路", 24, 700)
            self._text(dc, brand_x + tw + 12, 13, 280, 28, "记录你走过的每一步", 12, 400,
                       C_FAINT, ellipsis=False)

            status_x = x0 + content_w - STATUS_W
            tab_x = status_x - 10 - TAB_CONT_W
            paused = bool(getattr(self.controller, "is_paused", False))
            if paused:
                bg, border, fg, label, dot_c = (C_AMBER_SOFT, C_AMBER_BORDER, C_AMBER,
                                                "已暂停", C_AMBER_STRONG)
            else:
                bg, border, fg, label, dot_c = (C_GREEN_SOFT, C_GREEN_BORDER, C_GREEN_DARK,
                                                "正在记录", C_GREEN)
            self._fill(dc, status_x, 12, STATUS_W, STATUS_H, 15, bg, border)
            self._dot(dc, status_x + 14, 23, 8, dot_c)
            self._text(dc, status_x + 28, 12, STATUS_W - 36, STATUS_H, label, 12, 600, fg,
                       ellipsis=False)

            # 时间段切换：浅灰分段控件 + 选中白底药丸（深色加粗）
            self._fill(dc, tab_x, 10, TAB_CONT_W, TAB_CONT_H, 17, C_SEG_BG)
            self._tab_rects = []
            for i, (key, name) in enumerate(RANGE_TABS):
                tx = tab_x + 4 + i * TAB_W
                active = key == self.range_key
                if active:
                    self._fill(dc, tx, 14, TAB_W, TAB_CONT_H - 8, 13, C_CARD, C_SEG_BORDER)
                self._text(dc, tx, 14, TAB_W, TAB_CONT_H - 8, name, 12, 600 if active else 500,
                           C_TEXT if active else C_SUB, "center", ellipsis=False)
                self._tab_rects.append((tx, 14, TAB_W, TAB_CONT_H - 8, key))

        def _draw_kpis(self, dc) -> None:
            k = self.data["kpis"]
            total = k["active_sec"]
            items = [
                ("活跃时长", fmt_short(k["active_sec"]), C_ACCENT,
                 f"日均 {fmt_short(k['avg_active_sec'])} · {k['sessions']} 次会话"),
                ("使用过的软件", f"{k['app_count']} 个", C_TEXT, f"另有 {k['game_count']} 款游戏"),
                ("游戏时长", fmt_short(k["game_sec"]), C_TEXT,
                 f"占活跃时长 {(k['game_sec'] / total * 100 if total else 0.0):.1f}%"),
                ("空闲未计入", fmt_short(k["idle_sec"]), C_SUB, "无键鼠输入超过阈值"),
            ]
            for (x, y, w, h), (label, value, vcolor, sub) in zip(self._layout["kpis"], items):
                self._card(dc, x, y, w, h)
                self._text(dc, x + 18, y + 8, w - 36, 20, label, 12, 500, C_SUB, ellipsis=False)
                self._text(dc, x + 18, y + 26, w - 36, 36, value, 23, 700, vcolor, ellipsis=False)
                self._text(dc, x + 18, y + 60, w - 36, 18, sub, 11, 400, C_FAINT)

        # ------------------------------------------------------------ 软件图标
        def _icon_bitmap(self, it: dict):
            """取条目对应的软件图标（GDI+ 位图）；拿不到返回 None（调用方退回文字徽标）。"""
            proc = str(it.get("process_name") or "").strip()
            exe = str(it.get("exe_path") or "").strip()
            if _catalog_mod.is_generic_process(proc) and not (exe and os.path.isfile(exe)):
                return None
            key = (exe or proc).lower()
            if not key:
                return None
            now = time.time()
            hit = self._icons.get(key)
            if hit is not None:
                bmp, ts = hit
                if bmp or (now - ts) < 120.0:
                    return bmp
            path = exe if (exe and os.path.isfile(exe)) else ""
            if not path and proc:
                known = self._app_paths.get(proc.lower(), "")
                path = known if (known and os.path.isfile(known)) else ""
                if not path:
                    try:
                        path = _icons.resolve_exe(proc)
                    except Exception:  # noqa: BLE001
                        path = ""
            bmp = _icons.load_bitmap(path) if path else None
            self._icons[key] = (bmp, now)
            return bmp

        def _draw_icon(self, dc, bmp, x: float, y: float, size: float) -> bool:
            """按原图形状直接画软件图标（保留 alpha，不加圆角框、不描边、不创建矢量路径）。"""
            if not bmp or not _gp_ok():
                return False
            k = self._k
            X, Y = int(round(x * k)), int(round(y * k))
            S = max(1, int(round(size * k)))
            return _gp.draw_bitmap(dc, bmp, X, Y, S, S)

        def _monogram_badge(self, dc, x: float, y: float, size: float, name: str, idx: int) -> None:
            """没有图标时的回退：圆角徽标 + 名称首字（前三名保留金 / 蓝渐变），尺寸与真实图标一致。"""
            top = idx < 3
            bs = float(size)
            r = max(4, int(round(bs * 0.26)))
            if idx == 0:
                self._grad(dc, x, y, bs, bs, r, C_GRAD_AMBER_A, C_GRAD_AMBER_B, "d")
                fg = (255, 255, 255)
            elif top:
                self._grad(dc, x, y, bs, bs, r, C_GRAD_BLUE_A, C_GRAD_BLUE_B, "d")
                fg = (255, 255, 255)
            else:
                self._fill(dc, x, y, bs, bs, r, C_ACCENT_SOFT)
                fg = C_ACCENT_DARK
            ch = str(idx + 1)
            for c in str(name or "").strip():
                if c.isalnum():
                    ch = c.upper()
                    break
            self._text(dc, x, y, bs, bs, ch, 14, 700, fg, "center", ellipsis=False)

        def _rank_icon(self, dc, x: float, cy: float, row_h: float, it: dict, idx: int) -> None:
            """排行榜行首：优先画软件真实图标（按原图形状），取不到时退回首字徽标。"""
            y = cy + (row_h - RANK_ICON) / 2.0
            bmp = self._icon_bitmap(it)
            if bmp and self._draw_icon(dc, bmp, x, y, RANK_ICON):
                return
            self._monogram_badge(dc, x, y, RANK_ICON, str(it.get("name", "")), idx)

        # ------------------------------------------------------------ 清单行（排行榜 / 最近记录）

        def _row_card(self, dc, x: float, y: float, w: float, h: float, hovered: bool = False) -> None:
            """清单行小卡片：白底 + 细描边 + 圆角；鼠标悬停时只把底色稍微变灰（无动效）。"""
            self._fill(dc, x, y, w, h, 10, C_ROW_HOVER if hovered else C_ROW_BG, C_ROW_BORDER)

        def _scrollbar(self, dc, panel: str, x: float, y: float, w: float, h: float,
                       total: int, fit: int) -> int:
            """模块右侧滚动条（轨道 + 滑块）：列表超出可显示行数时出现，提示可滚轮上下滚动；
            同时记录滑块矩形供鼠标拖动。返回当前滚动到的起始行。"""
            max_scroll = max(0, int(total) - int(fit))
            self._scroll_info[panel] = {"total": int(total), "fit": int(fit), "max": max_scroll}
            cur = max(0, min(max_scroll, int(self._scroll.get(panel, 0))))
            self._scroll[panel] = cur
            if max_scroll <= 0:
                self._hit_scrollbars.pop(panel, None)
                return cur
            sb_x = x + w - 8
            top = y + RANK_ROWS_TOP
            bottom = y + h - 10
            track_h = max(10.0, bottom - top)
            self._fill(dc, sb_x, top, 4, track_h, 2, C_TRACK)
            thumb_h = max(24.0, track_h * max(1, fit) / max(1, total))
            thumb_y = top + (track_h - thumb_h) * (cur / max_scroll if max_scroll else 0.0)
            self._fill(dc, sb_x, thumb_y, 4, thumb_h, 2, (203, 213, 225))
            self._hit_scrollbars[panel] = {
                "x": sb_x - 4, "y": top, "w": 12, "h": track_h,
                "thumb_y": thumb_y, "thumb_h": thumb_h, "max": max_scroll,
            }
            return cur

        def _row_geom(self, x: float, w: float) -> dict:
            """排行榜行卡片内各元素横向位置：卡片 / 图标 / 两行文字 / 右侧两行（使用 / 开启）。"""
            row_x = x + RANK_ROW_INSET
            row_w = w - 2 * RANK_ROW_INSET
            icon_x = row_x + RANK_ROW_PAD_X
            text_x = icon_x + RANK_ICON + 12
            inner_r = row_x + row_w - RANK_ROW_PAD_X
            dur_w = 118
            dur_x = inner_r - dur_w
            text_w = max(40.0, dur_x - 12 - text_x)
            return {"row_x": row_x, "row_w": row_w, "icon_x": icon_x,
                    "text_x": text_x, "text_w": text_w, "dur_x": dur_x, "dur_w": dur_w}

        def _row_texts(self, dc, x: float, top: float, w: float, name: str, sub: str) -> None:
            """行卡片内的两行文字：上方名称（12px 常规深色），下方辅助信息（10px 灰色小字，如分类标签 / 时间）。
            文本框比文字本身高一截，给 g / y 等下伸字母留出空间，避免被矩形裁掉。"""
            self._text(dc, x, top + 3, w, 23, name, 12, 400, C_TEXT)
            if sub:
                self._text(dc, x, top + 22, w, 19, sub, 10, 400, C_SUB)

        def _rank_rows(self, dc, panel: str, rect, items: list, empty_text: str, value_key, open_key,
                       sub_of, title: str = "", sub: str = "") -> None:
            """排行榜：每行一张独立的白色小卡片 —— 左侧软件真实图标，中间两行文字（名称 + 分类 / 平台），
            右侧两行（使用时长 + 开启时长：使用 = 前台未空闲；开启 = 使用 + 挂机 + 后台）。
            列表最多 TOP_APPS 条；显示不下时右侧出现滚动条，可用滚轮或拖动滑块查看。"""
            x, y, w, h = rect
            self._card(dc, x, y, w, h)
            step = RANK_ROW_H + RANK_ROW_GAP
            content_h = h - RANK_ROWS_TOP - 10
            rows_fit = max(1, int((content_h + RANK_ROW_GAP) // step))
            total = len(items)
            scroll = self._scrollbar(dc, panel, x, y, w, h, total, rows_fit)
            rows = items[scroll:scroll + rows_fit]
            self._hit_rows[panel] = []
            self._card_title(dc, x, y, w, title,
                             sub.format(n=min(TOP_APPS, total)) if items else sub.split(" · ")[0])
            if not rows:
                self._empty(dc, x + 20, y + h / 2 - 12, w - 40, 24, empty_text)
                return
            g = self._row_geom(x, w)
            row_y = y + RANK_ROWS_TOP
            for i, it in enumerate(rows):
                idx = scroll + i
                ry = row_y + i * step
                hovered = self._row_hover == (panel, idx)
                self._row_card(dc, g["row_x"], ry, g["row_w"], RANK_ROW_H, hovered)
                self._rank_icon(dc, g["icon_x"], ry, RANK_ROW_H, it, idx)
                self._row_texts(dc, g["text_x"], ry, g["text_w"],
                                str(it.get("name", "")), sub_of(it))
                self._text(dc, g["dur_x"], ry + 3, g["dur_w"], 23,
                           f"使用 {fmt_short(value_key(it))}", 12, 400, C_TEXT, "right")
                self._text(dc, g["dur_x"], ry + 22, g["dur_w"], 19,
                           f"开启 {fmt_short(open_key(it))}", 10, 400, C_SUB, "right")
                self._hit_rows[panel].append((g["row_x"], ry, g["row_w"], RANK_ROW_H, idx, it))

        def _draw_apps(self, dc) -> None:
            apps = [{"name": a["app_name"], "category": a["category"] or "other",
                     "exe_path": a.get("exe_path") or "",
                     "process_name": a.get("process_name") or "",
                     "value": int(a["active_sec"] or 0),
                     "open_sec": int(a.get("open_sec", a["active_sec"]) or 0)}
                    for a in (self.data.get("top_apps") or [])]

            def sub(a):
                return self._cat_name(a["category"])

            self._rank_rows(dc, "apps", self._layout["apps"], apps, "该区间还没有软件记录",
                            value_key=lambda a: a["value"], open_key=lambda a: a["open_sec"],
                            sub_of=sub, title="软件使用排行", sub="不含游戏 · Top {n}")

        def _draw_games(self, dc) -> None:
            games = []
            for g in (self.data.get("games") or []):
                fg = int(g.get("foreground_sec") or 0)
                run = int(g.get("running_sec") or 0)
                if max(fg, run) <= 0:
                    continue
                games.append({"name": g.get("game_name") or "", "platform": g.get("platform") or "",
                              "process_name": g.get("process_name") or "",
                              "exe_path": g.get("exe_path") or "",
                              "value": fg, "open_sec": max(run, fg)})
            games.sort(key=lambda g: (-g["value"], -g["open_sec"], g["name"]))
            games = games[:TOP_APPS]

            def sub(g):
                return g["platform"]

            self._rank_rows(dc, "games", self._layout["games"], games, "该区间还没有游戏记录",
                            value_key=lambda g: g["value"], open_key=lambda g: g["open_sec"],
                            sub_of=sub, title="游戏排行榜", sub="按前台游玩时长 · Top {n}")

        def _draw_categories(self, dc) -> None:
            x, y, w, h = self._layout["categories"]
            self._card(dc, x, y, w, h)
            self._card_title(dc, x, y, w, "时间花在哪", "按分类占比")
            cats = self.data["categories"] or []
            total = self.data["kpis"]["active_sec"]
            if not cats or total <= 0:
                self._empty(dc, x + 20, y + h / 2 - 12, w - 40, 24)
                return
            bx, by, bw_all, bh = x + 20, y + 50, w - 40, 14
            self._fill(dc, bx, by, bw_all, bh, 7, C_TRACK)
            gap = 2
            avail = bw_all - gap * (len(cats) - 1)
            cur = bx
            for i, c in enumerate(cats):
                frac = c["active_sec"] / total
                if frac <= 0:
                    continue
                if i == len(cats) - 1:
                    seg = bx + bw_all - cur
                else:
                    seg = max(2, int(round(avail * frac)))
                seg = min(seg, bx + bw_all - cur)
                if seg > 0:
                    color = self._cat_rgb(c["category"])
                    self._fill(dc, cur, by, seg, bh, min(5, seg // 2), color)
                cur += seg + gap
            row_h = 24
            rows_fit = max(1, int((h - 78 - 4) // row_h))
            row_y = y + 78
            for i, c in enumerate(cats[:min(6, rows_fit)]):
                ry = row_y + i * row_h
                cat = c["category"] or "other"
                color = self._cat_rgb(cat)
                pct = c["active_sec"] / total * 100
                self._fill(dc, x + 20, ry + 7, 10, 10, 3, color)
                self._text(dc, x + 36, ry, 104, row_h, self._cat_name(cat), 12, 500, C_BODY,
                           ellipsis=False)
                self._text(dc, x + 140, ry, w - 160, row_h,
                           f"{fmt_short(c['active_sec'])} · {pct:.1f}%", 11, 400, C_SUB, "right")

        def _draw_recent(self, dc) -> None:
            x, y, w, h = self._layout["recent"]
            self._card(dc, x, y, w, h)
            step = RECENT_ROW_H + RECENT_ROW_GAP
            content_h = h - RECENT_ROWS_TOP - 10
            rows_fit = max(1, int((content_h + RECENT_ROW_GAP) // step))
            all_rows = self.data.get("recent") or []
            total = len(all_rows)
            scroll = self._scrollbar(dc, "recent", x, y, w, h, total, rows_fit)
            rows = all_rows[scroll:scroll + rows_fit]
            self._hit_rows["recent"] = []
            self._card_title(dc, x, y, w, "最近记录",
                             f"所选区间内最新 {total} 条" if total else "所选区间内最新记录")
            if not rows:
                self._empty(dc, x + 20, y + h / 2 - 12, w - 40, 24)
                return
            row_x = x + RECENT_ROW_INSET
            row_w = w - 2 * RECENT_ROW_INSET
            icon_x = row_x + RANK_ROW_PAD_X
            text_x = icon_x + RECENT_ICON + 12
            inner_r = row_x + row_w - RANK_ROW_PAD_X
            dur_w = 88
            dur_x = inner_r - dur_w
            text_w = max(40.0, dur_x - 12 - text_x)
            row_y = y + RECENT_ROWS_TOP
            current_id = None
            session = getattr(getattr(self.controller, "collector", None), "session", None)
            if isinstance(session, dict):
                current_id = session.get("id")

            for i, ev in enumerate(rows):
                idx = scroll + i
                ry = row_y + i * step
                hovered = self._row_hover == ("recent", idx)
                self._row_card(dc, row_x, ry, row_w, RECENT_ROW_H, hovered)
                self._hit_rows["recent"].append((row_x, ry, row_w, RECENT_ROW_H, idx, ev))
                kind = ev.get("kind") or "active"
                is_mark = kind in ("idle", "background")
                s0 = datetime.fromtimestamp(ev["start_ts"])
                if is_mark:
                    s1 = datetime.fromtimestamp(max(ev["start_ts"], ev.get("end_ts") or ev["start_ts"]))
                    if self.range_key == "today":
                        sub = f"{s0:%H:%M}–{s1:%H:%M}"
                    elif s0.date() == s1.date():
                        sub = f"{s0:%m-%d %H:%M}–{s1:%H:%M}"
                    else:
                        sub = f"{s0:%m-%d %H:%M}–{s1:%m-%d %H:%M}"
                else:
                    sub = s0.strftime("%H:%M") if self.range_key == "today" else s0.strftime("%m-%d %H:%M")
                # 兼容旧缓存 / 第三方调用方传入的缺字段行，绘制不能因为单条记录中断。
                cat = ev.get("category") or "other"
                bmp = self._icon_bitmap(ev)
                icon_y = ry + (RECENT_ROW_H - RECENT_ICON) / 2.0
                if not (bmp and self._draw_icon(dc, bmp, icon_x, icon_y, RECENT_ICON)):
                    self._dot(dc, icon_x + (RECENT_ICON - 8) / 2.0, ry + (RECENT_ROW_H - 8) / 2.0,
                              8, self._cat_rgb(cat))
                self._row_texts(dc, text_x, ry, text_w, ev["app_name"], sub)
                if is_mark:
                    # 挂机 / 后台区间：右侧打标签，表示「开着但没在用」，不计入使用时长
                    idle = kind == "idle"
                    tag = "挂机" if idle else "后台"
                    pw = self._tw(dc, tag, 11, 600) + 18
                    px = inner_r - pw
                    py = ry + (RECENT_ROW_H - 20) / 2.0
                    self._fill(dc, px, py, pw, 20, 10, C_AMBER_SOFT if idle else C_SEG_BG)
                    self._text(dc, px, py, pw, 20, tag, 11, 600, C_AMBER if idle else C_SUB,
                               "center", ellipsis=False)
                elif current_id is not None and ev.get("id") == current_id:
                    tag = "进行中"
                    pw = self._tw(dc, tag, 11, 600) + 18
                    px = inner_r - pw
                    py = ry + (RECENT_ROW_H - 20) / 2.0
                    self._fill(dc, px, py, pw, 20, 10, C_GREEN_SOFT)
                    self._text(dc, px, py, pw, 20, tag, 11, 600, C_GREEN_DARK, "center",
                               ellipsis=False)
                else:
                    self._text(dc, dur_x, ry, dur_w, RECENT_ROW_H, fmt_short(ev["duration_sec"]),
                               12, 400, C_BODY, "right")

        def _draw_hourly(self, dc) -> None:
            x, y, w, h = self._layout["hourly"]
            self._card(dc, x, y, w, h)
            self._card_title(dc, x, y, w, "活跃时段分布", "0–23 时")
            vals = self.data["hourly"] or [0] * 24
            vmax = max(vals) if vals and max(vals) > 0 else 0
            if vmax > 0:
                peak = f"峰值 {fmt_short(vmax)}"
                pw = self._tw(dc, peak, 10, 600) + 18
                px = x + w - 20 - pw
                self._fill(dc, px, y + 13, pw, 20, 10, C_AMBER_SOFT)
                self._text(dc, px, y + 13, pw, 20, peak, 10, 600, C_AMBER, "center", ellipsis=False)
            inner_x, inner_w = x + 20, w - 40
            top = y + 54
            base = y + h - 40
            chart_h = max(16, base - top)
            self._fill(dc, inner_x, base, inner_w, 1, 0, C_BORDER)
            if vmax <= 0:
                self._empty(dc, inner_x, y + h / 2 - 12, inner_w, 24)
            slot = inner_w / 24.0
            bw = max(4.0, min(12.0, slot * 0.5))
            cur_hour = datetime.fromtimestamp(self.now).hour if self.now else -1
            for i, v in enumerate(vals[:24]):
                if vmax <= 0 or v <= 0:
                    continue
                bh = max(2, int(round(chart_h * v / vmax)))
                bx = inner_x + i * slot + (slot - bw) / 2.0
                if self.range_key == "today" and i == cur_hour:
                    self._grad(dc, bx, base - bh, bw, bh, 2, C_GRAD_AMBER_A, C_GRAD_AMBER_B, "v")
                else:
                    self._grad(dc, bx, base - bh, bw, bh, 2, C_GRAD_BLUE_A, C_GRAD_BLUE_B, "v")
            for hh in range(0, 24, 3):
                cx = inner_x + (hh + 0.5) * slot
                self._text(dc, cx - 12, base + 6, 24, 16, str(hh), 10, 400, C_FAINT, "center",
                           ellipsis=False)

        def _draw_footer(self, dc, w: float, h: float) -> None:
            fy = h - FOOTER_H + 8
            bh = 32
            x0 = self._layout.get("x0", MARGIN)
            right = x0 + self._layout.get("content_w", w - 2 * MARGIN)
            # 右侧白色药丸按钮（从右向左排）：刷新 / 数据目录 / 设置；年度报告仍可从托盘右键菜单打开
            buttons = [("刷新", "refresh"), ("数据目录", "dir"), ("设置", "settings")]
            bx_right = right
            rects = []
            for label, action in buttons:
                bw = self._tw(dc, label, 12, 600) + 30
                bx = bx_right - bw
                hovered = self._hover_action == action
                self._fill(dc, bx, fy, bw, bh, 16,
                           C_ACCENT_SOFT if hovered else C_CARD,
                           (147, 180, 250) if hovered else C_SEG_BORDER)
                self._text(dc, bx, fy, bw, bh, label, 12, 600,
                           C_ACCENT_DARK if hovered else C_BODY, "center", ellipsis=False)
                rects.append((bx, fy, bw, bh, action))
                bx_right = bx - 8
            self._hit_buttons = rects
            left_limit = bx_right - 12

            # 左下角：「来时路」自身记录（不进排行榜，只在这里单独显示）
            su = self.data.get("self_usage") or {"active_sec": 0, "sessions": 0}
            chip_label = f"来时路自身 · {fmt_short(su.get('active_sec', 0))}"
            chip_w = self._tw(dc, chip_label, 11, 500) + 34
            cx = x0
            if cx + chip_w <= left_limit:
                self._fill(dc, cx, fy, chip_w, bh, 16, C_CARD, C_SEG_BORDER)
                self._dot(dc, cx + 12, fy + 12, 8, C_ACCENT)
                self._text(dc, cx + 26, fy, chip_w - 34, bh, chip_label, 11, 500, C_SUB,
                           ellipsis=False)
                cx += chip_w + 12

            if self.start_ts:
                start = datetime.fromtimestamp(self.start_ts)
                left = (f"统计区间：{start:%Y-%m-%d %H:%M} 至现在 · 前台每 {REFRESH_MS // 1000} 秒自动刷新"
                        f" · 数据只保存在本机")
            else:
                left = "数据只保存在本机"
            self._text(dc, cx, fy, max(0.0, left_limit - cx), bh, left, 11, 400, C_FAINT)

        # ------------------------------------------------------------ 设置页（同一窗口内）
        def _draw_settings(self, dc, w: float, h: float) -> None:
            self._backdrop(dc, w, h)
            content_w = min(float(SETTINGS_MAX_W), max(200.0, w - 2 * MARGIN))
            x0 = (w - content_w) / 2.0
            self._tab_rects = []
            self._layout = {}
            rects: list = []

            # 顶栏：与主页面保持相同的品牌标记 + 副标题 + 返回按钮
            self._grad(dc, x0, 10, 30, 30, 9, C_GRAD_BLUE_A, C_GRAD_BLUE_B, "d")
            self._text(dc, x0, 10, 30, 30, "来", 16, 700, (255, 253, 248), "center", ellipsis=False)
            brand_x = x0 + 42
            self._text(dc, brand_x, 8, 160, 36, "来时路", 24, 700, C_TEXT, ellipsis=False)
            tw = self._tw(dc, "来时路", 24, 700)
            self._text(dc, brand_x + tw + 12, 13, 200, 28, "设置", 12, 400, C_FAINT, ellipsis=False)
            back_label = "← 返回主页面"
            back_w = self._tw(dc, back_label, 12, 600) + 34
            rects.append(self._button(dc, x0 + content_w - back_w, 12, back_w, 32, back_label,
                                      "back", radius=16))

            # 卡片内容固定高度，窗口更高时在顶部区域与底边之间垂直居中
            avail_top = float(HEADER_H)
            avail_bottom = max(avail_top + 260.0, h - 12.0)
            block_h = min(SETTINGS_CONTENT_H, avail_bottom - avail_top)
            content_y = avail_top + max(0.0, (avail_bottom - avail_top - block_h) / 2.0)

            # 1) 开机自动启动
            y = content_y + 16.0
            h1_ = 136.0
            self._setting_card(dc, x0, y, content_w, h1_)
            self._text(dc, x0 + 24, y + 14, content_w - 48, 24, "开机自动启动", 15, 700, C_TEXT,
                       ellipsis=False)
            row_x, row_y, row_w, row_h = x0 + 18, y + 42, content_w - 36, 34
            if self._hover_action == "autostart":
                self._fill(dc, row_x, row_y, row_w, row_h, 10, C_HOVER_ROW)
            bx, by, bs = x0 + 24, y + 49, 20
            if self._autostart_checked:
                self._fill(dc, bx, by, bs, bs, 6, C_ACCENT)
                self._check(dc, bx, by, bs, (255, 255, 255))
            else:
                self._fill(dc, bx, by, bs, bs, 6, C_CARD, C_SEG_BORDER)
            self._text(dc, bx + bs + 12, row_y, row_w - bs - 20, row_h,
                       "登录 Windows 后自动启动来时路", 13, 500, C_TEXT, ellipsis=False)
            rects.append((row_x, row_y, row_w, row_h, "autostart"))
            hint = _sui.HINT_ON if self._autostart_checked else _sui.HINT_OFF
            hint_lines = hint.split("\n")
            self._text_block(dc, x0 + 24, y + 84, content_w - 48, hint_lines, 12, 400, C_SUB, 20.0)
            self.settings_texts = {
                "data_path": str(self._data_dir),
                "archive_path": str(self._archive_dir),
                "autostart_hint": hint,
                "font_size": self._font_size,
            }

            # 2) 数据位置
            y += h1_ + 10.0
            h2_ = 104.0
            self._setting_card(dc, x0, y, content_w, h2_)
            self._text(dc, x0 + 24, y + 14, content_w - 48, 24, "数据位置", 15, 700, C_TEXT,
                       ellipsis=False)
            btn_w = 100
            self._text(dc, x0 + 24, y + 44, content_w - 48 - btn_w - 14, 24, str(self._data_dir),
                       12, 500, C_BODY, ellipsis=True)
            rects.append(self._button(dc, x0 + content_w - 24 - btn_w, y + 41, btn_w, 30,
                                      "打开文件夹", "open_data"))
            self._text(dc, x0 + 24, y + 76, content_w - 48, 20,
                       "当前记录（usage.db）保存在这里。", 11, 400, C_FAINT, ellipsis=False)

            # 3) 存档位置
            y += h2_ + 10.0
            h3_ = 112.0
            self._setting_card(dc, x0, y, content_w, h3_)
            self._text(dc, x0 + 24, y + 14, content_w - 48, 24, "存档位置", 15, 700, C_TEXT,
                       ellipsis=False)
            bw_open, bw_change = 58, 74
            btn_right = x0 + content_w - 24
            rects.append(self._button(dc, btn_right - bw_change, y + 41, bw_change, 30,
                                      "更改…", "change_archive"))
            rects.append(self._button(dc, btn_right - bw_change - 8 - bw_open, y + 41, bw_open, 30,
                                      "打开", "open_archive"))
            path_w = content_w - 48 - bw_change - bw_open - 8 - 14
            self._text(dc, x0 + 24, y + 44, path_w, 24, str(self._archive_dir), 12, 500, C_BODY,
                       ellipsis=True)
            self._text(dc, x0 + 24, y + 78, content_w - 48, 20,
                       "重置数据或跨年归档时，旧记录会以只读存档保存到这里（不在安装目录里）。",
                       11, 400, C_FAINT, ellipsis=False)

            # 4) 重置数据
            y += h3_ + 10.0
            h4_ = 100.0
            self._setting_card(dc, x0, y, content_w, h4_)
            self._text(dc, x0 + 24, y + 14, content_w - 48, 24, "重置数据", 15, 700, C_TEXT,
                       ellipsis=False)
            self._text_block(dc, x0 + 24, y + 44, content_w - 48 - 120 - 14,
                             ["把当前所有记录归档成一份新存档，然后从空白开始新的记录。",
                              "已生成的年度报告和设置不受影响。"], 12, 400, C_SUB, 20.0)
            rects.append(self._button(dc, x0 + content_w - 24 - 108, y + 44, 108, 30,
                                      "重置数据…", "reset", kind="danger"))

            # 5) 字体大小（小 / 中 / 大，立即生效并保存）
            y += h4_ + 10.0
            h5_ = 76.0
            self._setting_card(dc, x0, y, content_w, h5_)
            self._text(dc, x0 + 24, y + 12, content_w - 48, 24, "字体大小", 15, 700, C_TEXT,
                       ellipsis=False)
            seg_w, seg_h = 66, 28
            seg_x = x0 + content_w - 24 - (seg_w * 3 + 6)
            seg_y = y + 10
            self._fill(dc, seg_x, seg_y, seg_w * 3 + 6, seg_h, 9, C_SEG_BG)
            for i, (key, label) in enumerate(FONT_SIZE_TABS):
                bx = seg_x + 3 + i * seg_w
                active = key == self._font_size
                if active:
                    self._fill(dc, bx, seg_y + 3, seg_w, seg_h - 6, 7, C_CARD, C_SEG_BORDER)
                elif self._hover_action == f"font:{key}":
                    self._fill(dc, bx, seg_y + 3, seg_w, seg_h - 6, 7, C_CARD)
                self._text(dc, bx, seg_y + 3, seg_w, seg_h - 6, label, 12, 600 if active else 400,
                           C_TEXT if active else C_SUB, "center", ellipsis=False)
                rects.append((bx, seg_y + 3, seg_w, seg_h - 6, f"font:{key}"))
            self._text(dc, x0 + 24, y + 46, content_w - 48, 20,
                       "调整主界面与设置页的文字大小，立即生效。", 11, 400, C_FAINT, ellipsis=False)

            # 底部说明
            self._text(dc, x0, y + h5_ + 12, content_w, 20,
                       "修改会立即生效并保存 · 所有数据只保存在本机", 11, 400, C_FAINT,
                       "center", ellipsis=False)
            self._hit_buttons = rects

else:  # 非 Windows 占位

    class DashboardWindow:  # type: ignore[no-redef]
        def __init__(self, controller, storage, now_fn=None, config=None, autostart=None):
            raise RuntimeError("主界面仅支持 Windows")


def enable_dpi_awareness() -> None:
    """声明进程 DPI 感知（Per-Monitor V2，失败则逐级回退），让高 DPI 屏幕下文字与图形保持清晰。"""
    if not IS_WINDOWS:
        return
    try:
        fn = user32.SetProcessDpiAwarenessContext
        fn.argtypes = [ctypes.c_void_p]
        fn.restype = wt.BOOL
        if fn(ctypes.c_void_p(-4)):
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        shcore = ctypes.WinDLL("shcore")
        if shcore.SetProcessDpiAwareness(2) == 0:
            return
    except Exception:  # noqa: BLE001
        pass
    try:
        user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass
