"""dashboard_ui：软件内主界面（纯 ctypes Win32 + GDI 自绘，无第三方库）。

打开方式（都走 LaishiluApp.open_dashboard）：
  - 手动启动 exe：启动后直接把主界面带到前台
  - 已在运行时再次双击 exe：不启第二个实例，把已有主界面带到前台
  - 托盘图标左键单击 / 右键菜单「打开主界面」

界面内容（每 5 秒自动刷新，数据来自本机 usage.db）：
  - 顶部：品牌 + 状态（正在记录 / 已暂停）+ 时间范围切换（今日 / 本周 / 本月 / 今年）
  - 4 个指标卡：活跃时长 / 使用过的软件 / 游戏时长 / 空闲未计入
  - 软件使用排行（不含游戏）与独立的游戏排行榜
  - 时间花在哪（分类占比堆叠条 + 图例）
  - 最近记录（所选区间内最新的会话）
  - 活跃时段分布（0–23 时柱状图）
  - 底部：角落的「来时路自身」时长胶囊 + 统计区间 + 打开年度报告 / 数据目录 / 设置…

窗口可自由拖拽大小 / 最大化：布局按客户区逻辑尺寸自适应（宽屏两行卡片、窄屏堆叠），
并按显示器 DPI 缩放；绘制采用 2x 超采样 + HALFTONE 缩回，圆角、圆点、文字都做抗锯齿。
「来时路」自身不计入任何统计 / 排行榜，只在左下角单独展示自身记录时长。

数据层函数（range_bounds / fmt_short / build_dashboard_data / compute_layout）与窗口解耦，便于验收测试。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import sys
import time
from datetime import datetime, timedelta

from . import report as _report
from .config import CATEGORIES

log = logging.getLogger("laishilu.dashboard")

IS_WINDOWS = sys.platform == "win32"

# ================================================================ 数据层
RANGE_TABS = [("today", "今日"), ("week", "本周"), ("month", "本月"), ("year", "今年")]
REFRESH_MS = 5000
RECENT_LIMIT = 6
TOP_APPS = 6
TOP_GAMES = 6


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
        "kpis": {"active_sec": 0, "idle_sec": 0, "sessions": 0, "app_count": 0, "game_count": 0,
                 "game_sec": 0, "active_days": 0, "calendar_days": 1, "avg_active_sec": 0.0,
                 "peak_day": None, "peak_day_sec": 0},
        "top_apps": [], "categories": [], "monthly": [0] * 12, "hourly": [0] * 24,
        "weekday": [0] * 7, "games": [], "unknown": [], "recent": [],
        "self_usage": {"app_name": "来时路", "active_sec": 0, "sessions": 0},
    }


def build_dashboard_data(conn, start_ts: int, end_ts: int, recent_limit: int = RECENT_LIMIT) -> dict:
    """复用年度报告的聚合结果（已排除「来时路」自身），并补上「最近记录」列表。"""
    data = _report.build_report_data(conn, start_ts, end_ts)
    data["recent"] = [
        {"id": int(r["id"]), "app_name": r["app_name"], "category": r["category"] or "other",
         "game_name": r["game_name"], "start_ts": int(r["start_ts"]),
         "end_ts": r["end_ts"], "duration_sec": int(r["duration_sec"] or 0)}
        for r in conn.execute(
            "SELECT id, app_name, category, game_name, start_ts, end_ts, duration_sec FROM usage_events "
            f"WHERE start_ts >= ? AND start_ts < ? {_report.NOT_SELF_SQL} "
            "ORDER BY start_ts DESC, id DESC LIMIT ?",
            (int(start_ts), int(end_ts), int(recent_limit)))
    ]
    return data


# ================================================================ 配色与布局
def _rgb(hexstr: str) -> tuple[int, int, int]:
    h = hexstr.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


C_BG = (244, 245, 250)
C_CARD = (255, 255, 255)
C_BORDER = (232, 234, 242)
C_TEXT = (31, 41, 55)
C_BODY = (51, 65, 85)
C_SUB = (100, 116, 139)
C_FAINT = (148, 163, 184)
C_TRACK = (238, 240, 247)
C_ACCENT = (99, 102, 241)
C_ACCENT_DARK = (79, 70, 229)
C_ACCENT_SOFT = (238, 242, 255)
C_GREEN = (16, 185, 129)
C_GREEN_DARK = (5, 150, 105)
C_GREEN_SOFT = (231, 248, 241)
C_AMBER = (217, 119, 6)
C_AMBER_SOFT = (254, 243, 226)
C_SEG_BG = (234, 236, 244)
C_SEG_BORDER = (221, 224, 236)
C_PILL_BG = (241, 245, 249)
C_PILL_FG = (71, 85, 105)
CAT_RGB = {k: _rgb(v) for k, v in _report.CAT_COLORS.items()}
C_GAME = CAT_RGB["game"]

# 逻辑尺寸（96 dpi 下的像素；实际按窗口 DPI 缩放）
DEFAULT_W, DEFAULT_H = 1120, 760
MIN_W, MIN_H = 860, 640
MARGIN = 24
GAP = 16
KPI_Y, KPI_H = 66, 86
FOOTER_H = 44
WIDE_MIN_CONTENT = 980  # 内容区宽度 >= 此值用宽屏布局（两行），否则用紧凑布局（三行）
MAX_CONTENT_W = 1440   # 超大窗口（最大化）时内容区最大宽度，居中显示
MAX_GRID_H = 640       # 卡片区最大高度，多余高度上下留白居中
TAB_W, TAB_H, TAB_CONT_W, TAB_CONT_H = 62, 30, 254, 30
STATUS_W, STATUS_H = 100, 30

WINDOW_TITLE = "来时路 · 使用记录"
CLASS_NAME = "LaishiluDashboardWnd"
TIMER_REFRESH = 1


def compute_layout(w: float, h: float) -> dict:
    """按客户区逻辑尺寸计算各卡片矩形（逻辑坐标）。宽屏两行、窄屏三行，全部自适应；
    超大窗口时内容区限宽居中、卡片区限高居中，避免拉散。"""
    avail_w = max(200.0, w - 2 * MARGIN)
    content_w = min(float(MAX_CONTENT_W), avail_w)
    x0 = (w - content_w) / 2.0
    kpi_w = (content_w - 3 * GAP) / 4.0
    kpis = [(x0 + i * (kpi_w + GAP), KPI_Y, kpi_w, KPI_H) for i in range(4)]
    grid_min_top = KPI_Y + KPI_H + GAP
    avail_h = max(180.0, (h - FOOTER_H - 8) - grid_min_top)
    grid_h = min(float(MAX_GRID_H), avail_h)
    grid_top = grid_min_top + max(0.0, (avail_h - grid_h) / 2.0)
    wide = content_w >= WIDE_MIN_CONTENT
    out: dict = {"kpis": kpis, "wide": wide, "content_w": content_w, "x0": x0,
                 "grid": (x0, grid_top, content_w, grid_h)}
    if wide:
        cw = (content_w - GAP) / 2.0
        r2 = round((grid_h - GAP) * 0.53)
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

    gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
    gdi32.CreateCompatibleDC.restype = wt.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wt.HANDLE
    gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
    gdi32.SelectObject.restype = wt.HANDLE
    gdi32.DeleteObject.argtypes = [wt.HANDLE]
    gdi32.DeleteObject.restype = wt.BOOL
    gdi32.DeleteDC.argtypes = [wt.HDC]
    gdi32.DeleteDC.restype = wt.BOOL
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
    gdi32.BitBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD]
    gdi32.BitBlt.restype = wt.BOOL
    gdi32.StretchBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.DWORD]
    gdi32.StretchBlt.restype = wt.BOOL
    gdi32.SetStretchBltMode.argtypes = [wt.HDC, ctypes.c_int]
    gdi32.SetStretchBltMode.restype = ctypes.c_int
    gdi32.SetBrushOrgEx.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    gdi32.SetBrushOrgEx.restype = wt.BOOL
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
    WM_GETMINMAXINFO = 0x0024
    WM_TIMER = 0x0113
    WM_MOUSEMOVE = 0x0200
    WM_LBUTTONUP = 0x0202
    WM_CLOSE = 0x0010
    WM_DESTROY = 0x0002
    SRCCOPY = 0x00CC0020
    HALFTONE = 4
    DT_LEFT, DT_CENTER, DT_RIGHT = 0, 1, 2
    DT_VCENTER, DT_SINGLELINE = 0x4, 0x20
    DT_NOPREFIX, DT_END_ELLIPSIS = 0x800, 0x8000
    TRANSPARENT = 1
    PS_SOLID = 0
    SPI_GETWORKAREA = 0x0030
    IDC_ARROW = 32512
    DEFAULT_CHARSET = 1
    ANTIALIASED_QUALITY = 4
    CLEARTYPE_QUALITY = 5
    FONT_FACE = "Microsoft YaHei UI"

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
        wc.hbrBackground = None  # 全部由 WM_PAINT 双缓冲绘制
        wc.lpszClassName = CLASS_NAME
        wc.hIcon = _load_app_icon(hinst)
        wc.hIconSm = wc.hIcon
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom and ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
            raise ctypes.WinError(ctypes.get_last_error())
        _class_atom = atom or 1

    class DashboardWindow:
        """软件内主界面窗口（非模态，和托盘共用主线程消息循环；可自由缩放 / 最大化）。"""

        def __init__(self, controller, storage, now_fn=None, config=None):
            self.controller = controller
            self.storage = storage
            self.now_fn = now_fn or time.time
            self.config = config
            self.hwnd = None
            self.range_key = "today"
            self.data: dict | None = None
            self.now: int = 0
            self.start_ts: int = 0
            self.end_ts: int = 0
            self._fonts: dict = {}
            self._font_k = 1.0
            self._k = 1.0            # 逻辑坐标 -> 离屏位图像素 的缩放
            self._dpi_scale = 1.0    # 逻辑坐标 -> 客户区物理像素 的缩放
            self._layout: dict = {}
            self._hit_buttons: list = []
            self._tab_rects: list = []
            self._hover_action: str | None = None
            self._timer = None

        # ------------------------------------------------------------ 打开 / 关闭
        def open(self) -> None:
            """创建并显示主界面；已打开时刷新数据并带到前台。"""
            global _active_window
            enable_dpi_awareness()
            if self.hwnd and user32.IsWindow(self.hwnd):
                self.refresh()
                self._bring_to_front()
                self._invalidate()
                return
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

        # ------------------------------------------------------------ 数据
        def refresh(self) -> None:
            try:
                now = int(self.now_fn())
                start, end = range_bounds(self.range_key, now)
                data = self.storage.read(lambda conn: build_dashboard_data(conn, start, end))
            except Exception:  # noqa: BLE001
                log.exception("dashboard refresh failed")
                return
            self.now, self.start_ts, self.end_ts, self.data = now, start, end, data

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
                if int(wparam) == TIMER_REFRESH:
                    self.refresh()
                    self._invalidate()
                return 0
            if msg == WM_MOUSEMOVE:
                self._on_mouse_move(lparam)
                return 0
            if msg == WM_LBUTTONUP:
                self._on_mouse_up(lparam)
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

        def _cleanup(self, hwnd) -> None:
            global _active_window
            if self._timer:
                try:
                    user32.KillTimer(hwnd, self._timer)
                except Exception:  # noqa: BLE001
                    pass
                self._timer = None
            self._clear_fonts()
            self.hwnd = None
            self._layout = {}
            self._hit_buttons = []
            self._tab_rects = []
            self._hover_action = None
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

        def _on_mouse_move(self, lparam) -> None:
            x, y = self._logical(lparam)
            kind, val = self._hit(x, y)
            hover = val if kind == "button" else None
            if hover != self._hover_action:
                self._hover_action = hover
                self._invalidate()

        def _on_mouse_up(self, lparam) -> None:
            x, y = self._logical(lparam)
            kind, val = self._hit(x, y)
            if kind == "tab":
                if val != self.range_key:
                    self.range_key = val
                    self.refresh()
                    self._invalidate()
            elif kind == "button":
                self._on_button(val)

        def _on_button(self, action: str) -> None:
            try:
                if action == "report":
                    self.controller.open_report()
                elif action == "dir":
                    self.controller.open_data_dir()
                elif action == "settings":
                    self.controller.open_settings()
                    self._invalidate()
            except Exception:  # noqa: BLE001
                log.exception("dashboard button %s failed", action)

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
                # 超采样倍数：普通窗口 2x，很大的窗口（最大化等）1.5x，兼顾抗锯齿与内存
                ss = 2.0 if (w * h <= 2_200_000) else 1.5
                bw = max(1, int(round(w * ss)))
                bh = max(1, int(round(h * ss)))
                mdc = gdi32.CreateCompatibleDC(hdc)
                bmp = gdi32.CreateCompatibleBitmap(hdc, bw, bh)
                old = gdi32.SelectObject(mdc, bmp)
                try:
                    self._dpi_scale = scale
                    self._k = scale * (bw / float(w))
                    lw, lh = w / scale, h / scale
                    self._draw(mdc, lw, lh)
                    gdi32.SetStretchBltMode(hdc, HALFTONE)
                    gdi32.SetBrushOrgEx(hdc, 0, 0, None)
                    gdi32.StretchBlt(hdc, 0, 0, w, h, mdc, 0, 0, bw, bh, SRCCOPY)
                finally:
                    gdi32.SelectObject(mdc, old)
                    gdi32.DeleteObject(bmp)
                    gdi32.DeleteDC(mdc)
            finally:
                user32.EndPaint(hwnd, ctypes.byref(ps))

        # ------------------------------------------------------------ GDI 基础（逻辑坐标 -> 离屏像素）
        def _font(self, px: int, weight: int):
            if abs(self._font_k - self._k) > 1e-6:
                self._clear_fonts()
                self._font_k = self._k
            dev = max(1, int(round(int(px) * self._k)))
            key = (dev, int(weight))
            f = self._fonts.get(key)
            if f is None:
                f = gdi32.CreateFontW(-dev, 0, 0, 0, int(weight), 0, 0, 0, DEFAULT_CHARSET,
                                      0, 0, ANTIALIASED_QUALITY, 0, FONT_FACE)
                self._fonts[key] = f
            return f

        def _fill(self, dc, x, y, w, h, r: int, color, outline=None) -> None:
            k = self._k
            x, y, w, h = (int(round(v * k)) for v in (x, y, w, h))
            if w <= 0 or h <= 0:
                return
            r = max(0, min(int(round(r * k)), w // 2, h // 2))
            brush = gdi32.CreateSolidBrush(_cr(color))
            pen_w = max(1, int(round(k))) if outline is not None else 1
            pen = gdi32.CreatePen(PS_SOLID, pen_w, _cr(outline if outline is not None else color))
            ob = gdi32.SelectObject(dc, brush)
            op = gdi32.SelectObject(dc, pen)
            if r > 0:
                gdi32.RoundRect(dc, x, y, x + w, y + h, r * 2, r * 2)
            else:
                gdi32.Rectangle(dc, x, y, x + w, y + h)
            gdi32.SelectObject(dc, ob)
            gdi32.SelectObject(dc, op)
            gdi32.DeleteObject(brush)
            gdi32.DeleteObject(pen)

        def _dot(self, dc, x, y, size: float, color) -> None:
            k = self._k
            x1, y1 = int(round(x * k)), int(round(y * k))
            x2, y2 = int(round((x + size) * k)), int(round((y + size) * k))
            brush = gdi32.CreateSolidBrush(_cr(color))
            pen = gdi32.CreatePen(PS_SOLID, 1, _cr(color))
            ob = gdi32.SelectObject(dc, brush)
            op = gdi32.SelectObject(dc, pen)
            gdi32.Ellipse(dc, x1, y1, x2, y2)
            gdi32.SelectObject(dc, ob)
            gdi32.SelectObject(dc, op)
            gdi32.DeleteObject(brush)
            gdi32.DeleteObject(pen)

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

        def _tw(self, dc, s: str, px: int, weight: int) -> float:
            """文本宽度（逻辑像素）。"""
            gdi32.SelectObject(dc, self._font(px, weight))
            sz = wt.SIZE()
            gdi32.GetTextExtentPoint32W(dc, s, len(s), ctypes.byref(sz))
            return sz.cx / self._k

        def _card(self, dc, x, y, w, h) -> None:
            self._fill(dc, x, y, w, h, 14, C_CARD, C_BORDER)

        def _card_title(self, dc, x, y, w, title: str, sub: str = "") -> None:
            self._text(dc, x + 20, y + 13, w - 40, 24, title, 15, 700, C_TEXT, ellipsis=False)
            if sub:
                tw = self._tw(dc, title, 15, 700)
                self._text(dc, x + 20 + tw + 9, y + 15, max(0, w - 40 - tw - 9), 22, sub, 11, 400,
                           C_FAINT, ellipsis=True)

        def _empty(self, dc, x, y, w, h, text: str = "该区间还没有记录") -> None:
            self._text(dc, x, y, w, h, text, 13, 400, C_FAINT, "center", ellipsis=False)

        # ------------------------------------------------------------ 整体绘制
        def _draw(self, dc, w: float, h: float) -> None:
            if self.data is None:
                self.data = _empty_data()
            self._layout = compute_layout(w, h)
            self._fill(dc, 0, 0, w, h, 0, C_BG)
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
            self._text(dc, x0, 14, 140, 34, "来时路", 22, 700, C_TEXT, ellipsis=False)
            tw = self._tw(dc, "来时路", 22, 700)
            self._text(dc, x0 + tw + 12, 16, 240, 30, "记录你走过的每一步", 12, 400, C_FAINT,
                       ellipsis=False)

            status_x = x0 + content_w - STATUS_W
            tab_x = status_x - 12 - TAB_CONT_W
            paused = bool(getattr(self.controller, "is_paused", False))
            bg, fg, label = ((C_AMBER_SOFT, C_AMBER, "已暂停") if paused
                             else (C_GREEN_SOFT, C_GREEN_DARK, "正在记录"))
            self._fill(dc, status_x, 24, STATUS_W, STATUS_H, 15, bg)
            self._dot(dc, status_x + 14, 35, 8, fg)
            self._text(dc, status_x + 28, 24, STATUS_W - 36, STATUS_H, label, 12, 600, fg,
                       ellipsis=False)

            self._fill(dc, tab_x, 24, TAB_CONT_W, TAB_CONT_H, 9, C_SEG_BG)
            self._tab_rects = []
            for i, (key, name) in enumerate(RANGE_TABS):
                tx = tab_x + 3 + i * TAB_W
                active = key == self.range_key
                if active:
                    self._fill(dc, tx, 27, TAB_W, TAB_CONT_H - 6, 7, C_CARD, C_SEG_BORDER)
                self._text(dc, tx, 27, TAB_W, TAB_CONT_H - 6, name, 12, 600 if active else 400,
                           C_ACCENT_DARK if active else C_SUB, "center", ellipsis=False)
                self._tab_rects.append((tx, 27, TAB_W, TAB_CONT_H - 6, key))

        def _draw_kpis(self, dc) -> None:
            k = self.data["kpis"]
            total = k["active_sec"]
            items = [
                ("活跃时长", fmt_short(k["active_sec"]),
                 f"日均 {fmt_short(k['avg_active_sec'])} · {k['sessions']} 次会话"),
                ("使用过的软件", f"{k['app_count']} 个", f"另有 {k['game_count']} 款游戏"),
                ("游戏时长", fmt_short(k["game_sec"]),
                 f"占活跃时长 {(k['game_sec'] / total * 100 if total else 0.0):.1f}%"),
                ("空闲未计入", fmt_short(k["idle_sec"]), "无键鼠输入超过阈值"),
            ]
            for (x, y, w, h), (label, value, sub) in zip(self._layout["kpis"], items):
                self._card(dc, x, y, w, h)
                self._text(dc, x + 18, y + 11, w - 36, 18, label, 12, 400, C_SUB, ellipsis=False)
                self._text(dc, x + 18, y + 30, w - 36, 32, value, 23, 700, C_TEXT, ellipsis=False)
                self._text(dc, x + 18, y + 62, w - 36, 16, sub, 11, 400, C_FAINT)

        # ------------------------------------------------------------ 排行榜通用行
        def _rank_badge(self, dc, x, cy, idx: int, color=None) -> None:
            base = color or C_ACCENT
            top = idx < 3
            self._fill(dc, x, cy + 4, 20, 20, 6, base if top else C_ACCENT_SOFT)
            self._text(dc, x, cy + 4, 20, 20, str(idx + 1), 11, 700,
                       (255, 255, 255) if top else C_ACCENT_DARK, "center", ellipsis=False)

        def _row_geom(self, dc, x: float, w: float, pill_w: float = 50):
            """排行榜行内各元素横向位置：徽标 / 名称 / 标签 / 进度条 / 时长。"""
            inner_l = x + 20
            inner_r = x + w - 20
            dur_w = 86
            dur_x = inner_r - dur_w
            show_pill = w >= 400
            pill_x = dur_x - 8 - pill_w
            name_x = inner_l + 30
            name_r = (pill_x - 8) if show_pill else (dur_x - 10)
            avail = max(30.0, name_r - name_x)
            name_w = min(190.0, max(60.0, avail * 0.42))
            bar_x = name_x + name_w + 10
            bar_w = max(0.0, name_r - bar_x)
            return {"name_x": name_x, "name_w": name_w, "bar_x": bar_x, "bar_w": bar_w,
                    "pill_x": pill_x if show_pill else None, "pill_w": pill_w,
                    "dur_x": dur_x, "dur_w": dur_w}

        def _rank_rows(self, dc, rect, items: list, empty_text: str, value_key, color_of,
                       pill_of, name_weight: int = 400, title: str = "", sub: str = "",
                       accent=None, pill_ellipsis: bool = False) -> None:
            x, y, w, h = rect
            self._card(dc, x, y, w, h)
            rows_fit = max(1, int((h - 46 - 10) // 28))
            rows = items[:min(TOP_APPS, rows_fit)]
            self._card_title(dc, x, y, w, title, sub.format(n=len(rows)) if rows else sub.split(" · ")[0])
            if not rows:
                self._empty(dc, x + 20, y + h / 2 - 12, w - 40, 24, empty_text)
                return
            g = self._row_geom(dc, x, w, pill_w=pill_of(rows[0])[1] if pill_of(rows[0]) else 50)
            max_val = max(value_key(it) for it in rows) or 1
            row_y = y + 44
            for i, it in enumerate(rows):
                cy = row_y + i * 28
                self._rank_badge(dc, x + 20, cy, i, accent)
                self._text(dc, g["name_x"], cy, g["name_w"], 28, str(it.get("name", "")),
                           13, name_weight, C_TEXT)
                val = value_key(it)
                color = color_of(it)
                pinfo = pill_of(it)
                if g["pill_x"] is not None and pinfo:
                    label, pw = pinfo
                    px = g["pill_x"] + g["pill_w"] - pw
                    self._fill(dc, px, cy + 5, pw, 18, 9, C_PILL_BG)
                    self._text(dc, px, cy + 5, pw, 18, label, 10, 400, C_PILL_FG, "center",
                               ellipsis=pill_ellipsis)
                if g["bar_w"] >= 20:
                    self._fill(dc, g["bar_x"], cy + 10, g["bar_w"], 8, 4, C_TRACK)
                    bw = int(round(g["bar_w"] * val / max_val))
                    if val > 0 and bw > 0:
                        self._fill(dc, g["bar_x"], cy + 10, max(6, bw), 8, 4, color)
                self._text(dc, g["dur_x"], cy, g["dur_w"], 28, fmt_short(val), 12, 400, C_SUB, "right")

        def _draw_apps(self, dc) -> None:
            apps = [{"name": a["app_name"], "category": a["category"] or "other",
                     "value": int(a["active_sec"] or 0)} for a in (self.data.get("top_apps") or [])]

            def pill(a):
                return (CATEGORIES.get(a["category"], a["category"]), 50)

            self._rank_rows(dc, self._layout["apps"], apps, "该区间还没有软件记录",
                            value_key=lambda a: a["value"],
                            color_of=lambda a: CAT_RGB.get(a["category"], C_SUB),
                            pill_of=pill, title="软件使用排行", sub="不含游戏 · Top {n}")

        def _draw_games(self, dc) -> None:
            games = []
            for g in (self.data.get("games") or []):
                fg = int(g.get("foreground_sec") or 0)
                run = int(g.get("running_sec") or 0)
                val = fg if fg > 0 else run
                if val <= 0:
                    continue
                games.append({"name": g.get("game_name") or "", "platform": g.get("platform") or "",
                              "value": val})
            games.sort(key=lambda g: (-g["value"], g["name"]))

            def pill(g):
                plat = g["platform"]
                return (plat, 58) if plat else None

            self._rank_rows(dc, self._layout["games"], games, "该区间还没有游戏记录",
                            value_key=lambda g: g["value"],
                            color_of=lambda g: C_GAME,
                            pill_of=pill, name_weight=500, title="游戏排行榜",
                            sub="按前台游玩时长 · Top {n}", accent=C_GAME, pill_ellipsis=True)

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
                    color = CAT_RGB.get(c["category"], C_SUB)
                    self._fill(dc, cur, by, seg, bh, min(4, seg // 2), color)
                cur += seg + gap
            row_h = 22
            rows_fit = max(1, int((h - 78 - 4) // row_h))
            row_y = y + 78
            for i, c in enumerate(cats[:min(6, rows_fit)]):
                ry = row_y + i * row_h
                cat = c["category"] or "other"
                color = CAT_RGB.get(cat, C_SUB)
                pct = c["active_sec"] / total * 100
                self._fill(dc, x + 20, ry + 6, 10, 10, 3, color)
                self._text(dc, x + 36, ry, 104, row_h, CATEGORIES.get(cat, cat), 12, 400, C_BODY,
                           ellipsis=False)
                self._text(dc, x + 140, ry, w - 160, row_h,
                           f"{fmt_short(c['active_sec'])} · {pct:.1f}%", 11, 400, C_SUB, "right")

        def _draw_recent(self, dc) -> None:
            x, y, w, h = self._layout["recent"]
            self._card(dc, x, y, w, h)
            rows_fit = max(1, int((h - 44 - 10) // 26))
            rows = (self.data.get("recent") or [])[:min(RECENT_LIMIT, rows_fit)]
            self._card_title(dc, x, y, w, "最近记录",
                             f"所选区间内最新 {len(rows)} 条" if rows else "所选区间内最新记录")
            if not rows:
                self._empty(dc, x + 20, y + h / 2 - 12, w - 40, 24)
                return
            t_w = 46 if self.range_key == "today" else 76
            name_x = x + 20 + t_w + 24
            dur_w = 86
            dur_x = x + w - 20 - dur_w
            name_w = max(40.0, dur_x - 8 - name_x)
            row_y = y + 44
            current_id = None
            session = getattr(getattr(self.controller, "collector", None), "session", None)
            if isinstance(session, dict):
                current_id = session.get("id")
            for i, ev in enumerate(rows):
                cy = row_y + i * 26
                dt = datetime.fromtimestamp(ev["start_ts"])
                tstr = dt.strftime("%H:%M") if self.range_key == "today" else dt.strftime("%m-%d %H:%M")
                self._text(dc, x + 20, cy, t_w, 26, tstr, 11, 400, C_FAINT, ellipsis=False)
                cat = ev["category"] or "other"
                self._dot(dc, x + 20 + t_w + 8, cy + 9, 8, CAT_RGB.get(cat, C_SUB))
                self._text(dc, name_x, cy, name_w, 26, ev["app_name"], 12, 400, C_TEXT)
                if current_id is not None and ev.get("id") == current_id:
                    self._text(dc, dur_x, cy, dur_w, 26, "进行中", 11, 600, C_GREEN_DARK, "right",
                               ellipsis=False)
                else:
                    self._text(dc, dur_x, cy, dur_w, 26, fmt_short(ev["duration_sec"]), 12, 400,
                               C_SUB, "right")

        def _draw_hourly(self, dc) -> None:
            x, y, w, h = self._layout["hourly"]
            self._card(dc, x, y, w, h)
            self._card_title(dc, x, y, w, "活跃时段分布", "0–23 时")
            vals = self.data["hourly"] or [0] * 24
            vmax = max(vals) if vals and max(vals) > 0 else 0
            if vmax > 0:
                self._text(dc, x + 20, y + 17, w - 40, 18, f"峰值 {fmt_short(vmax)}", 10, 400,
                           C_FAINT, "right", ellipsis=False)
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
                color = C_ACCENT_DARK if (self.range_key == "today" and i == cur_hour) else C_ACCENT
                self._fill(dc, bx, base - bh, bw, bh, 2, color)
            for hh in range(0, 24, 3):
                cx = inner_x + (hh + 0.5) * slot
                self._text(dc, cx - 12, base + 7, 24, 14, str(hh), 10, 400, C_FAINT, "center",
                           ellipsis=False)

        def _draw_footer(self, dc, w: float, h: float) -> None:
            fy = h - FOOTER_H + 8
            bh = 28
            x0 = self._layout.get("x0", MARGIN)
            right = x0 + self._layout.get("content_w", w - 2 * MARGIN)
            # 右侧按钮（从右向左排）
            buttons = [("打开年度报告", "report"), ("数据目录", "dir"), ("设置…", "settings")]
            bx_right = right
            rects = []
            for label, action in buttons:
                bw = self._tw(dc, label, 12, 600) + 24
                bx = bx_right - bw
                if self._hover_action == action:
                    self._fill(dc, bx, fy, bw, bh, 8, C_ACCENT_SOFT)
                self._text(dc, bx, fy, bw, bh, label, 12, 600, C_ACCENT_DARK, "center", ellipsis=False)
                rects.append((bx, fy, bw, bh, action))
                bx_right = bx - 6
            self._hit_buttons = rects
            left_limit = bx_right - 12

            # 左下角：「来时路」自身记录（不进排行榜，只在这里单独显示）
            su = self.data.get("self_usage") or {"active_sec": 0, "sessions": 0}
            chip_label = f"来时路自身 · {fmt_short(su.get('active_sec', 0))}"
            chip_w = self._tw(dc, chip_label, 11, 400) + 34
            cx = x0
            if cx + chip_w <= left_limit:
                self._fill(dc, cx, fy, chip_w, bh, 14, C_ACCENT_SOFT)
                self._dot(dc, cx + 11, fy + 10, 8, C_ACCENT)
                self._text(dc, cx + 25, fy, chip_w - 31, bh, chip_label, 11, 400, C_ACCENT_DARK,
                           ellipsis=False)
                cx += chip_w + 12

            if self.start_ts:
                start = datetime.fromtimestamp(self.start_ts)
                left = (f"统计区间：{start:%Y-%m-%d %H:%M} 至现在 · 每 {REFRESH_MS // 1000} 秒自动刷新"
                        f" · 数据只保存在本机")
            else:
                left = "数据只保存在本机"
            self._text(dc, cx, fy, max(0.0, left_limit - cx), bh, left, 11, 400, C_FAINT)

else:  # 非 Windows 占位

    class DashboardWindow:  # type: ignore[no-redef]
        def __init__(self, controller, storage, now_fn=None, config=None):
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
