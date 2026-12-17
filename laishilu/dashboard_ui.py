"""dashboard_ui：软件内主界面（纯 ctypes Win32 + GDI 自绘，无第三方库）。

打开方式（都走 LaishiluApp.open_dashboard）：
  - 手动启动 exe：启动后直接把主界面带到前台
  - 已在运行时再次双击 exe：不启第二个实例，把已有主界面带到前台
  - 托盘图标左键单击 / 右键菜单「打开主界面」

界面内容（每 5 秒自动刷新，数据来自本机 usage.db）：
  - 顶部：品牌 + 状态（正在记录 / 已暂停）+ 时间范围切换（今日 / 本周 / 本月 / 今年）
  - 4 个指标卡：活跃时长 / 使用过的软件 / 游戏时长 / 空闲未计入
  - 软件使用排行（Top 6，分类色条）
  - 时间花在哪（分类占比堆叠条 + 图例）
  - 最近记录（所选区间内最新的 6 条会话）
  - 活跃时段分布（0–23 时柱状图）
  - 底部：统计区间 + 打开年度报告 / 数据目录 / 设置…

数据层函数（range_bounds / fmt_short / build_dashboard_data）与窗口解耦，便于验收测试。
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
    }


def build_dashboard_data(conn, start_ts: int, end_ts: int, recent_limit: int = RECENT_LIMIT) -> dict:
    """复用年度报告的聚合结果，并补上「最近记录」列表。"""
    data = _report.build_report_data(conn, start_ts, end_ts)
    data["recent"] = [
        {"id": int(r["id"]), "app_name": r["app_name"], "category": r["category"] or "other",
         "game_name": r["game_name"], "start_ts": int(r["start_ts"]),
         "end_ts": r["end_ts"], "duration_sec": int(r["duration_sec"] or 0)}
        for r in conn.execute(
            "SELECT id, app_name, category, game_name, start_ts, end_ts, duration_sec FROM usage_events "
            "WHERE start_ts >= ? AND start_ts < ? ORDER BY start_ts DESC, id DESC LIMIT ?",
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

CLIENT_W, CLIENT_H = 940, 676
KPI_XS = (25, 251, 477, 703)
KPI_W, KPI_Y, KPI_H = 212, 72, 86
MID_Y, MID_H = 172, 232
BOT_Y, BOT_H = 420, 208
LEFT_X, LEFT_W = 25, 548
RIGHT_X, RIGHT_W = 589, 326
TAB_W, TAB_H, TAB_CONT_W, TAB_CONT_H = 62, 30, 254, 30
TAB_X, TAB_Y = 548, 24
STATUS_X, STATUS_Y, STATUS_W, STATUS_H = 816, 24, 100, 30
FOOTER_Y = 640

WINDOW_TITLE = "来时路 · 使用记录"
CLASS_NAME = "LaishiluDashboardWnd"
TIMER_REFRESH = 1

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
    WM_TIMER = 0x0113
    WM_MOUSEMOVE = 0x0200
    WM_LBUTTONUP = 0x0202
    WM_CLOSE = 0x0010
    WM_DESTROY = 0x0002
    SRCCOPY = 0x00CC0020
    DT_LEFT, DT_CENTER, DT_RIGHT = 0, 1, 2
    DT_VCENTER, DT_SINGLELINE = 0x4, 0x20
    DT_NOPREFIX, DT_END_ELLIPSIS = 0x800, 0x8000
    TRANSPARENT = 1
    PS_SOLID = 0
    SPI_GETWORKAREA = 0x0030
    IDC_ARROW = 32512
    DEFAULT_CHARSET = 1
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
        """软件内主界面窗口（非模态，和托盘共用主线程消息循环）。"""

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
            self._hit_buttons: list = []
            self._tab_rects: list = []
            self._hover_action: str | None = None
            self._timer = None

        # ------------------------------------------------------------ 打开 / 关闭
        def open(self) -> None:
            """创建并显示主界面；已打开时刷新数据并带到前台。"""
            global _active_window
            if self.hwnd and user32.IsWindow(self.hwnd):
                self.refresh()
                self._bring_to_front()
                self._invalidate()
                return
            hinst = kernel32.GetModuleHandleW(None)
            _ensure_class(hinst)
            style = WS_OVERLAPPEDWINDOW & ~WS_THICKFRAME & ~WS_MAXIMIZEBOX
            rc = wt.RECT(0, 0, CLIENT_W, CLIENT_H)
            user32.AdjustWindowRectEx(ctypes.byref(rc), style, False, 0)
            w, h = rc.right - rc.left, rc.bottom - rc.top
            wa = wt.RECT()
            user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(wa), 0)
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

        def _cleanup(self, hwnd) -> None:
            global _active_window
            if self._timer:
                try:
                    user32.KillTimer(hwnd, self._timer)
                except Exception:  # noqa: BLE001
                    pass
                self._timer = None
            for f in self._fonts.values():
                try:
                    gdi32.DeleteObject(f)
                except Exception:  # noqa: BLE001
                    pass
            self._fonts.clear()
            self.hwnd = None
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

        def _hit(self, x: int, y: int):
            for bx, by, bw, bh, action in self._hit_buttons:
                if bx <= x < bx + bw and by <= y < by + bh:
                    return "button", action
            for tx, ty, tw, th, key in self._tab_rects:
                if tx <= x < tx + tw and ty <= y < ty + th:
                    return "tab", key
            return None, None

        def _on_mouse_move(self, lparam) -> None:
            x, y = self._xy(lparam)
            kind, val = self._hit(x, y)
            hover = val if kind == "button" else None
            if hover != self._hover_action:
                self._hover_action = hover
                self._invalidate()

        def _on_mouse_up(self, lparam) -> None:
            x, y = self._xy(lparam)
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
                mdc = gdi32.CreateCompatibleDC(hdc)
                bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
                old = gdi32.SelectObject(mdc, bmp)
                try:
                    self._draw(mdc, w, h)
                    gdi32.BitBlt(hdc, 0, 0, w, h, mdc, 0, 0, SRCCOPY)
                finally:
                    gdi32.SelectObject(mdc, old)
                    gdi32.DeleteObject(bmp)
                    gdi32.DeleteDC(mdc)
            finally:
                user32.EndPaint(hwnd, ctypes.byref(ps))

        # ------------------------------------------------------------ GDI 基础
        def _font(self, px: int, weight: int):
            key = (int(px), int(weight))
            f = self._fonts.get(key)
            if f is None:
                f = gdi32.CreateFontW(-int(px), 0, 0, 0, int(weight), 0, 0, 0, DEFAULT_CHARSET,
                                      0, 0, CLEARTYPE_QUALITY, 0, FONT_FACE)
                self._fonts[key] = f
            return f

        def _fill(self, dc, x, y, w, h, r: int, color, outline=None) -> None:
            x, y, w, h = int(round(x)), int(round(y)), int(round(w)), int(round(h))
            if w <= 0 or h <= 0:
                return
            r = max(0, min(int(r), w // 2, h // 2))
            brush = gdi32.CreateSolidBrush(_cr(color))
            pen = gdi32.CreatePen(PS_SOLID, 1, _cr(outline if outline is not None else color))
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

        def _dot(self, dc, x, y, size: int, color) -> None:
            brush = gdi32.CreateSolidBrush(_cr(color))
            pen = gdi32.CreatePen(PS_SOLID, 1, _cr(color))
            ob = gdi32.SelectObject(dc, brush)
            op = gdi32.SelectObject(dc, pen)
            gdi32.Ellipse(dc, int(x), int(y), int(x + size), int(y + size))
            gdi32.SelectObject(dc, ob)
            gdi32.SelectObject(dc, op)
            gdi32.DeleteObject(brush)
            gdi32.DeleteObject(pen)

        def _text(self, dc, x, y, w, h, s, px: int, weight: int, color,
                  align: str = "left", ellipsis: bool = True) -> None:
            if not s:
                return
            gdi32.SelectObject(dc, self._font(px, weight))
            gdi32.SetBkMode(dc, TRANSPARENT)
            gdi32.SetTextColor(dc, _cr(color))
            rc = wt.RECT(int(x), int(y), int(x + w), int(y + h))
            flags = DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX | {"left": DT_LEFT, "center": DT_CENTER,
                                                                 "right": DT_RIGHT}[align]
            if ellipsis:
                flags |= DT_END_ELLIPSIS
            user32.DrawTextW(dc, s, len(s), ctypes.byref(rc), flags)

        def _tw(self, dc, s: str, px: int, weight: int) -> int:
            gdi32.SelectObject(dc, self._font(px, weight))
            sz = wt.SIZE()
            gdi32.GetTextExtentPoint32W(dc, s, len(s), ctypes.byref(sz))
            return int(sz.cx)

        def _card(self, dc, x, y, w, h) -> None:
            self._fill(dc, x, y, w, h, 14, C_CARD, C_BORDER)

        def _card_title(self, dc, x, y, title: str, sub: str = "") -> None:
            self._text(dc, x + 20, y + 13, 280, 24, title, 15, 700, C_TEXT, ellipsis=False)
            if sub:
                tw = self._tw(dc, title, 15, 700)
                self._text(dc, x + 20 + tw + 9, y + 15, 240, 22, sub, 11, 400, C_FAINT, ellipsis=False)

        def _empty(self, dc, x, y, w, h, text: str = "该区间还没有记录") -> None:
            self._text(dc, x, y, w, h, text, 13, 400, C_FAINT, "center", ellipsis=False)

        # ------------------------------------------------------------ 整体绘制
        def _draw(self, dc, w: int, h: int) -> None:
            if self.data is None:
                self.data = _empty_data()
            self._fill(dc, 0, 0, w, h, 0, C_BG)
            self._draw_header(dc)
            self._draw_kpis(dc)
            self._draw_apps(dc)
            self._draw_categories(dc)
            self._draw_recent(dc)
            self._draw_hourly(dc)
            self._draw_footer(dc, w)

        def _draw_header(self, dc) -> None:
            self._text(dc, 24, 14, 140, 34, "来时路", 22, 700, C_TEXT, ellipsis=False)
            tw = self._tw(dc, "来时路", 22, 700)
            self._text(dc, 24 + tw + 12, 16, 240, 30, "记录你走过的每一步", 12, 400, C_FAINT, ellipsis=False)

            paused = bool(getattr(self.controller, "is_paused", False))
            bg, fg, label = ((C_AMBER_SOFT, C_AMBER, "已暂停") if paused
                             else (C_GREEN_SOFT, C_GREEN_DARK, "正在记录"))
            self._fill(dc, STATUS_X, STATUS_Y, STATUS_W, STATUS_H, 15, bg)
            self._dot(dc, STATUS_X + 14, STATUS_Y + 11, 8, fg)
            self._text(dc, STATUS_X + 28, STATUS_Y, STATUS_W - 36, STATUS_H, label, 12, 600, fg,
                       ellipsis=False)

            self._fill(dc, TAB_X, TAB_Y, TAB_CONT_W, TAB_CONT_H, 9, C_SEG_BG)
            self._tab_rects = []
            for i, (key, name) in enumerate(RANGE_TABS):
                tx = TAB_X + 3 + i * TAB_W
                active = key == self.range_key
                if active:
                    self._fill(dc, tx, TAB_Y + 3, TAB_W, TAB_CONT_H - 6, 7, C_CARD, C_SEG_BORDER)
                self._text(dc, tx, TAB_Y + 3, TAB_W, TAB_CONT_H - 6, name, 12, 600 if active else 400,
                           C_ACCENT_DARK if active else C_SUB, "center", ellipsis=False)
                self._tab_rects.append((tx, TAB_Y + 3, TAB_W, TAB_CONT_H - 6, key))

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
            for i, (label, value, sub) in enumerate(items):
                x = KPI_XS[i]
                self._card(dc, x, KPI_Y, KPI_W, KPI_H)
                self._text(dc, x + 18, KPI_Y + 11, KPI_W - 36, 18, label, 12, 400, C_SUB, ellipsis=False)
                self._text(dc, x + 18, KPI_Y + 30, KPI_W - 36, 32, value, 23, 700, C_TEXT, ellipsis=False)
                self._text(dc, x + 18, KPI_Y + 62, KPI_W - 36, 16, sub, 11, 400, C_FAINT)

        def _draw_apps(self, dc) -> None:
            x, y = LEFT_X, MID_Y
            self._card(dc, x, y, LEFT_W, MID_H)
            self._card_title(dc, x, y, "软件使用排行", "不含游戏 · Top 6")
            apps = (self.data["top_apps"] or [])[:TOP_APPS]
            if not apps:
                self._empty(dc, x + 20, y + 92, LEFT_W - 40, 60)
                return
            max_sec = max(a["active_sec"] for a in apps) or 1
            row_y = y + 46
            for i, a in enumerate(apps):
                cy = row_y + i * 28
                self._fill(dc, x + 20, cy + 4, 20, 20, 6, C_ACCENT if i < 3 else C_ACCENT_SOFT)
                self._text(dc, x + 20, cy + 4, 20, 20, str(i + 1), 11, 700,
                           (255, 255, 255) if i < 3 else C_ACCENT_DARK, "center", ellipsis=False)
                self._text(dc, x + 48, cy, 122, 28, a["app_name"], 13, 400, C_TEXT)
                cat = a["category"] or "other"
                cat_color = CAT_RGB.get(cat, C_SUB)
                self._fill(dc, x + 174, cy + 5, 52, 18, 9, C_PILL_BG)
                self._text(dc, x + 174, cy + 5, 52, 18, CATEGORIES.get(cat, cat), 10, 400, C_PILL_FG,
                           "center", ellipsis=False)
                self._fill(dc, x + 236, cy + 10, 142, 8, 4, C_TRACK)
                bw = int(round(142 * a["active_sec"] / max_sec)) if a["active_sec"] > 0 else 0
                if bw > 0:
                    self._fill(dc, x + 236, cy + 10, max(6, bw), 8, 4, cat_color)
                self._text(dc, x + 388, cy, 140, 28, fmt_short(a["active_sec"]), 12, 400, C_SUB, "right")

        def _draw_categories(self, dc) -> None:
            x, y = RIGHT_X, MID_Y
            self._card(dc, x, y, RIGHT_W, MID_H)
            self._card_title(dc, x, y, "时间花在哪", "按分类占比")
            cats = self.data["categories"] or []
            total = self.data["kpis"]["active_sec"]
            if not cats or total <= 0:
                self._empty(dc, x + 20, y + 92, RIGHT_W - 40, 60)
                return
            bx, by, bw_all, bh = x + 20, y + 50, RIGHT_W - 40, 14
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
            row_y = y + 78
            for i, c in enumerate(cats[:6]):
                ry = row_y + i * 22
                cat = c["category"] or "other"
                color = CAT_RGB.get(cat, C_SUB)
                pct = c["active_sec"] / total * 100
                self._fill(dc, x + 20, ry + 6, 10, 10, 3, color)
                self._text(dc, x + 36, ry, 110, 22, CATEGORIES.get(cat, cat), 12, 400, C_BODY,
                           ellipsis=False)
                self._text(dc, x + 146, ry, RIGHT_W - 166, 22,
                           f"{fmt_short(c['active_sec'])} · {pct:.1f}%", 11, 400, C_SUB, "right")

        def _draw_recent(self, dc) -> None:
            x, y = LEFT_X, BOT_Y
            self._card(dc, x, y, LEFT_W, BOT_H)
            self._card_title(dc, x, y, "最近记录", "所选区间内最新 6 条")
            rows = (self.data["recent"] or [])[:RECENT_LIMIT]
            if not rows:
                self._empty(dc, x + 20, y + 78, LEFT_W - 40, 60)
                return
            row_y = y + 44
            current_id = None
            session = getattr(getattr(self.controller, "collector", None), "session", None)
            if isinstance(session, dict):
                current_id = session.get("id")
            for i, ev in enumerate(rows):
                cy = row_y + i * 26
                dt = datetime.fromtimestamp(ev["start_ts"])
                tstr = dt.strftime("%H:%M") if self.range_key == "today" else dt.strftime("%m-%d %H:%M")
                self._text(dc, x + 20, cy, 92, 26, tstr, 11, 400, C_FAINT, ellipsis=False)
                cat = ev["category"] or "other"
                self._dot(dc, x + 118, cy + 9, 8, CAT_RGB.get(cat, C_SUB))
                self._text(dc, x + 134, cy, 224, 26, ev["app_name"], 12, 400, C_TEXT)
                if current_id is not None and ev.get("id") == current_id:
                    self._text(dc, x + 378, cy, 150, 26, "进行中", 11, 600, C_GREEN_DARK, "right",
                               ellipsis=False)
                else:
                    self._text(dc, x + 378, cy, 150, 26, fmt_short(ev["duration_sec"]), 12, 400, C_SUB,
                               "right")

        def _draw_hourly(self, dc) -> None:
            x, y = RIGHT_X, BOT_Y
            self._card(dc, x, y, RIGHT_W, BOT_H)
            self._card_title(dc, x, y, "活跃时段分布", "0–23 时")
            vals = self.data["hourly"] or [0] * 24
            vmax = max(vals) if vals and max(vals) > 0 else 0
            if vmax > 0:
                self._text(dc, x + 20, y + 17, RIGHT_W - 40, 18, f"峰值 {fmt_short(vmax)}", 10, 400,
                           C_FAINT, "right", ellipsis=False)
            inner_x, inner_w = x + 20, RIGHT_W - 40
            top, base, chart_h = y + 52, y + 166, 114
            self._fill(dc, inner_x, base, inner_w, 1, 0, C_BORDER)
            if vmax <= 0:
                self._empty(dc, inner_x, y + 78, inner_w, 60)
            slot = inner_w / 24.0
            bw = 7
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

        def _draw_footer(self, dc, w: int) -> None:
            if self.start_ts:
                start = datetime.fromtimestamp(self.start_ts)
                left = (f"统计区间：{start:%Y-%m-%d %H:%M} 至现在 · 每 {REFRESH_MS // 1000} 秒自动刷新"
                        f" · 数据只保存在本机")
            else:
                left = "数据只保存在本机"
            self._text(dc, LEFT_X, FOOTER_Y, 580, 28, left, 11, 400, C_FAINT, ellipsis=False)

            buttons = [("打开年度报告", "report"), ("数据目录", "dir"), ("设置…", "settings")]
            bx_right, by, bh = w - LEFT_X, FOOTER_Y, 28
            rects = []
            for label, action in buttons:
                bw = self._tw(dc, label, 12, 600) + 24
                bx = bx_right - bw
                if self._hover_action == action:
                    self._fill(dc, bx, by, bw, bh, 8, C_ACCENT_SOFT)
                self._text(dc, bx, by, bw, bh, label, 12, 600, C_ACCENT_DARK, "center", ellipsis=False)
                rects.append((bx, by, bw, bh, action))
                bx_right = bx - 6
            self._hit_buttons = rects

else:  # 非 Windows 占位

    class DashboardWindow:  # type: ignore[no-redef]
        def __init__(self, controller, storage, now_fn=None, config=None):
            raise RuntimeError("主界面仅支持 Windows")
