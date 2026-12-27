"""rename_ui：右键重命名弹窗（与「来时路」主界面统一的卡片风格）。

prompt_rename(parent, initial, tags, selected) -> {"name", "tag", "new_tags"} | None
  - 整窗是一张米白色圆角卡片（暖纸色输入框 + 珊瑚橙主按钮 + 标签药丸），与主界面视觉一致
  - 名称输入框 + 标签单选（内置标签 + 用户之前新建的标签）+「＋ 新建标签」
  - 新建的标签随返回值一起交回调用方保存；取消返回 None
  - 回车 = 确定（在新建标签输入框里回车 = 添加标签），Esc = 取消；名称不能为空
  - 纯 ctypes Win32 / GDI / GDI+，文本输入用原生 EDIT 子控件（支持中文输入法）
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import math
import sys

from . import gdiplus as gp
from . import taxonomy as _tax
from .config import CATEGORIES
from .fonts import ensure_fonts

log = logging.getLogger("laishilu.rename")

IS_WINDOWS = sys.platform == "win32"
DIALOG_TITLE = "重命名"
CLASS_NAME = "LaishiluRenameWnd"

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

    def _proto(dll, name, restype, argtypes):
        fn = getattr(dll, name)
        fn.restype = restype
        fn.argtypes = argtypes
        return fn

    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HINSTANCE
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wt.ATOM
    _CreateWindowExW = _proto(user32, "CreateWindowExW", wt.HWND, [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, ctypes.c_void_p])
    _DefWindowProcW = _proto(user32, "DefWindowProcW", ctypes.c_ssize_t,
                             [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM])
    _LoadCursorW = _proto(user32, "LoadCursorW", wt.HANDLE, [wt.HINSTANCE, ctypes.c_void_p])
    _ShowWindow = _proto(user32, "ShowWindow", wt.BOOL, [wt.HWND, ctypes.c_int])
    _UpdateWindow = _proto(user32, "UpdateWindow", wt.BOOL, [wt.HWND])
    _DestroyWindow = _proto(user32, "DestroyWindow", wt.BOOL, [wt.HWND])
    _EnableWindow = _proto(user32, "EnableWindow", wt.BOOL, [wt.HWND, wt.BOOL])
    _SetFocus = _proto(user32, "SetFocus", wt.HWND, [wt.HWND])
    _GetFocus = _proto(user32, "GetFocus", wt.HWND, [])
    _SetForegroundWindow = _proto(user32, "SetForegroundWindow", wt.BOOL, [wt.HWND])
    _IsWindow = _proto(user32, "IsWindow", wt.BOOL, [wt.HWND])
    _GetWindowRect = _proto(user32, "GetWindowRect", wt.BOOL, [wt.HWND, ctypes.POINTER(wt.RECT)])
    _GetClientRect = _proto(user32, "GetClientRect", wt.BOOL, [wt.HWND, ctypes.POINTER(wt.RECT)])
    _AdjustWindowRectEx = _proto(user32, "AdjustWindowRectEx", wt.BOOL,
                                 [ctypes.POINTER(wt.RECT), wt.DWORD, wt.BOOL, wt.DWORD])
    _SystemParametersInfoW = _proto(user32, "SystemParametersInfoW", wt.BOOL,
                                    [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT])
    _GetDpiForWindow = getattr(user32, "GetDpiForWindow", None)
    if _GetDpiForWindow is not None:
        _GetDpiForWindow.argtypes = [wt.HWND]
        _GetDpiForWindow.restype = wt.UINT
    _GetDpiForSystem = getattr(user32, "GetDpiForSystem", None)
    if _GetDpiForSystem is not None:
        _GetDpiForSystem.argtypes = []
        _GetDpiForSystem.restype = wt.UINT
    _SetWindowTextW = _proto(user32, "SetWindowTextW", wt.BOOL, [wt.HWND, wt.LPCWSTR])
    _GetWindowTextW = _proto(user32, "GetWindowTextW", ctypes.c_int, [wt.HWND, wt.LPWSTR, ctypes.c_int])
    _GetWindowTextLengthW = _proto(user32, "GetWindowTextLengthW", ctypes.c_int, [wt.HWND])
    _SendMessageW = _proto(user32, "SendMessageW", ctypes.c_ssize_t,
                           [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM])
    _GetMessageW = _proto(user32, "GetMessageW", wt.BOOL,
                          [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT])
    _TranslateMessage = _proto(user32, "TranslateMessage", wt.BOOL, [ctypes.POINTER(wt.MSG)])
    _DispatchMessageW = _proto(user32, "DispatchMessageW", ctypes.c_ssize_t, [ctypes.POINTER(wt.MSG)])
    _BeginPaint = _proto(user32, "BeginPaint", wt.HDC, [wt.HWND, ctypes.POINTER(PAINTSTRUCT)])
    _EndPaint = _proto(user32, "EndPaint", wt.BOOL, [wt.HWND, ctypes.POINTER(PAINTSTRUCT)])
    _InvalidateRect = _proto(user32, "InvalidateRect", wt.BOOL, [wt.HWND, ctypes.c_void_p, wt.BOOL])
    _SetCursor = _proto(user32, "SetCursor", wt.HANDLE, [wt.HANDLE])
    _SetWindowRgn = _proto(user32, "SetWindowRgn", ctypes.c_int, [wt.HWND, wt.HANDLE, wt.BOOL])
    _SetWindowPos = _proto(user32, "SetWindowPos", wt.BOOL,
                           [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT])
    _CallWindowProcW = _proto(user32, "CallWindowProcW", ctypes.c_ssize_t,
                              [ctypes.c_void_p, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM])
    _SetWindowLongPtrW = getattr(user32, "SetWindowLongPtrW", None) or getattr(user32, "SetWindowLongW")
    _SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
    _SetWindowLongPtrW.restype = ctypes.c_void_p
    _GetDC = _proto(user32, "GetDC", wt.HDC, [wt.HWND])
    _ReleaseDC = _proto(user32, "ReleaseDC", ctypes.c_int, [wt.HWND, wt.HDC])
    _GetWindowLongPtrW = getattr(user32, "GetWindowLongPtrW", None) or getattr(user32, "GetWindowLongW")
    _GetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int]
    _GetWindowLongPtrW.restype = ctypes.c_void_p

    _CreateCompatibleDC = _proto(gdi32, "CreateCompatibleDC", wt.HDC, [wt.HDC])
    _CreateCompatibleBitmap = _proto(gdi32, "CreateCompatibleBitmap", wt.HBITMAP, [wt.HDC, ctypes.c_int, ctypes.c_int])
    _SelectObject = _proto(gdi32, "SelectObject", wt.HGDIOBJ, [wt.HDC, wt.HGDIOBJ])
    _DeleteObject = _proto(gdi32, "DeleteObject", wt.BOOL, [wt.HGDIOBJ])
    _DeleteDC = _proto(gdi32, "DeleteDC", wt.BOOL, [wt.HDC])
    _BitBlt = _proto(gdi32, "BitBlt", wt.BOOL,
                     [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HDC, ctypes.c_int, ctypes.c_int, wt.DWORD])
    _CreateFontW = _proto(gdi32, "CreateFontW", wt.HFONT, [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR])
    _GetTextExtentPoint32W = _proto(gdi32, "GetTextExtentPoint32W", wt.BOOL,
                                    [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.SIZE)])
    _SetBkMode = _proto(gdi32, "SetBkMode", ctypes.c_int, [wt.HDC, ctypes.c_int])
    _SetTextColor = _proto(gdi32, "SetTextColor", wt.DWORD, [wt.HDC, wt.DWORD])
    _SetBkColor = _proto(gdi32, "SetBkColor", wt.DWORD, [wt.HDC, wt.DWORD])
    _CreateSolidBrush = _proto(gdi32, "CreateSolidBrush", wt.HBRUSH, [wt.DWORD])
    _DrawTextW = _proto(user32, "DrawTextW", ctypes.c_int,
                        [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.RECT), wt.UINT])
    _FillRect = _proto(user32, "FillRect", ctypes.c_int, [wt.HDC, ctypes.POINTER(wt.RECT), wt.HBRUSH])
    _CreateRoundRectRgn = _proto(gdi32, "CreateRoundRectRgn", wt.HANDLE,
                                 [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int])

    WS_POPUP = 0x80000000
    WS_CHILD = 0x40000000
    WS_VISIBLE = 0x10000000
    WS_EX_TOOLWINDOW = 0x00000080
    CS_DROPSHADOW = 0x00020000
    ES_AUTOHSCROLL = 0x0080
    ES_LEFT = 0x0000
    SW_SHOW = 5
    SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0002, 0x0004, 0x0010
    SWP_SHOWWINDOW, SWP_HIDEWINDOW = 0x0040, 0x0080
    WM_PAINT, WM_ERASEBKGND = 0x000F, 0x0014
    WM_CLOSE, WM_DESTROY, WM_MOUSEMOVE = 0x0010, 0x0002, 0x0200
    WM_LBUTTONDOWN, WM_SETCURSOR, WM_KEYDOWN, WM_CHAR = 0x0201, 0x0020, 0x0100, 0x0102
    WM_CTLCOLOREDIT, WM_SETFONT, WM_GETTEXT, WM_SETTEXT = 0x0133, 0x0030, 0x000D, 0x000C
    EM_SETSEL, EM_SETLIMITTEXT = 0x00B1, 0x00C5
    GWLP_WNDPROC = -4
    VK_RETURN, VK_ESCAPE = 0x0D, 0x1B
    IDC_HAND = 32649
    IDC_ARROW = 32512
    DEFAULT_CHARSET = 1
    CLEARTYPE_QUALITY = 5
    TRANSPARENT = 1
    DT_LEFT, DT_CENTER, DT_RIGHT = 0, 1, 2
    DT_VCENTER, DT_SINGLELINE, DT_NOPREFIX = 0x4, 0x20, 0x800
    SRCCOPY = 0x00CC0020

    # ---- 与主界面一致的配色（逻辑像素，实际按 DPI 缩放）----
    C_BG = (248, 246, 241)
    C_CARD = (255, 253, 248)
    C_BORDER = (231, 225, 214)
    C_TEXT = (38, 43, 47)
    C_BODY = (61, 67, 70)
    C_SUB = (106, 111, 111)
    C_FAINT = (154, 155, 149)
    C_FIELD = (248, 246, 241)
    C_CHIP_BG = (237, 232, 223)
    C_CHIP_BORDER = (218, 209, 198)
    C_CHIP_HOVER = (250, 246, 239)
    C_ACCENT = (211, 96, 55)
    C_ACCENT_DARK = (170, 68, 34)
    C_ACCENT_SOFT = (252, 239, 232)
    C_ACCENT_BORDER = (242, 190, 171)
    C_DANGER = (220, 38, 38)
    C_BTN_BG = (255, 255, 255)
    C_BTN_BORDER = (218, 209, 198)
    C_BTN_HOVER = (250, 246, 239)
    C_WHITE = (255, 255, 255)

    LOGICAL_W = 460
    PAD = 26
    RADIUS = 16
    DWM_CORNER = 8.0      # Win11 系统圆角半径（逻辑像素），自绘卡片圆角对齐它，避免露黑角
    CHIP_GAP = 8
    DEFAULT_FS = 1.24     # 未传入字体档位时的默认值（与主界面「中」一致）
    CHIP_PX = 12.0        # 标签药丸文字字号（逻辑像素，再乘字体档位与 DPI）

    def _cr(rgb) -> int:
        return rgb[0] | (rgb[1] << 8) | (rgb[2] << 16)

    def _hex_rgb(s: str):
        try:
            h = str(s or "").lstrip("#")
            if len(h) == 6:
                return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
        except Exception:  # noqa: BLE001
            pass
        return C_SUB

    _class_atom = 0
    _face: str | None = None
    _fonts: dict = {}
    _state: dict = {}
    _edit_proc_ref = None

    def _font(px: float, weight: int, scale: float, fs: float = 1.0):
        """按主界面同款规范创建字体：物理像素 = 逻辑字号 × 字体档位(fs) × DPI 缩放(scale)。"""
        global _face
        if _face is None:
            try:
                _face = ensure_fonts() or "Microsoft YaHei UI"
            except Exception:  # noqa: BLE001
                _face = "Microsoft YaHei UI"
        key = (round(float(px), 2), int(weight), round(float(scale), 3), round(float(fs), 3))
        h = _fonts.get(key)
        if not h:
            dev = max(6, int(round(float(px) * float(fs) * float(scale))))
            h = _CreateFontW(-dev, 0, 0, 0, int(weight), 0, 0, 0,
                             DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, _face)
            _fonts[key] = h
        return h

    def _tw(dc, s: str, px: float, weight: int, scale: float, fs: float = 1.0) -> float:
        """文本逻辑宽度（用与实际绘制完全相同的字体测量，向上取整避免末字被裁）。"""
        _SelectObject(dc, _font(px, weight, scale, fs))
        sz = wt.SIZE()
        _GetTextExtentPoint32W(dc, s, len(s), ctypes.byref(sz))
        return math.ceil(sz.cx / scale)

    def _text(dc, scale, x, y, w, h, s, px, weight, color, align="left", fs: float = 1.0) -> None:
        if not s:
            return
        rc = wt.RECT(int(round(x * scale)), int(round(y * scale)),
                     int(round((x + w) * scale)), int(round((y + h) * scale)))
        _SelectObject(dc, _font(px, weight, scale, fs))
        _SetBkMode(dc, TRANSPARENT)
        _SetTextColor(dc, _cr(color))
        flag = DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX
        if align == "center":
            flag |= DT_CENTER
        elif align == "right":
            flag |= DT_RIGHT
        _DrawTextW(dc, str(s), len(str(s)), ctypes.byref(rc), flag)

    def _round(dc, scale, x, y, w, h, r, fill, outline=None, outline_w=1.0) -> None:
        k = scale
        X, Y = x * k, y * k
        W, H = w * k, h * k
        R = min(r * k, W / 2.0, H / 2.0)
        gp.fill_round_rect(dc, X, Y, W, H, R, fill, outline,
                           max(1.0, round(outline_w * k)) if outline is not None else 0.0)

    def _ensure_class(hinst) -> None:
        global _class_atom
        if _class_atom:
            return
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = CS_DROPSHADOW
        wc.lpfnWndProc = ctypes.cast(_wndproc_ref, ctypes.c_void_p)
        wc.hInstance = hinst
        wc.hCursor = _LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
        wc.hbrBackground = 6  # COLOR_WINDOW + 1（白底；窗口内容全部自绘）
        wc.lpszClassName = CLASS_NAME
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom and ctypes.get_last_error() != 1410:
            raise ctypes.WinError(ctypes.get_last_error())
        _class_atom = atom or 1

    def _dpi_scale(parent) -> float:
        try:
            dpi = 0
            if parent and _GetDpiForWindow is not None:
                dpi = int(_GetDpiForWindow(parent))
            if not dpi and _GetDpiForSystem is not None:
                dpi = int(_GetDpiForSystem())
            if dpi > 0:
                return dpi / 96.0
        except Exception:  # noqa: BLE001
            pass
        return 1.0

    def _dwm_round(hwnd, radius_px: int) -> bool:
        """Win11 上让弹窗走系统圆角（带系统阴影与抗锯齿）；老系统返回 False 由调用方设区域。"""
        try:
            dwm = ctypes.WinDLL("dwmapi")
            fn = dwm.DwmSetWindowAttribute
            fn.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
            fn.restype = ctypes.c_long
            pref = ctypes.c_int(2)  # DWMWCP_ROUND
            if fn(hwnd, 33, ctypes.cast(ctypes.byref(pref), ctypes.c_void_p), 4) == 0:
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def _apply_region(hwnd, st) -> None:
        scale = st["scale"]
        ww = max(1, int(round(st["W"] * scale)))
        wh = max(1, int(round(st["H"] * scale)))
        corner = float(st.get("corner", RADIUS))
        d = int(round(corner * 2 * scale))
        rgn = _CreateRoundRectRgn(0, 0, ww + 1, wh + 1, d, d)
        if rgn:
            _SetWindowRgn(hwnd, rgn, True)

    # ------------------------------------------------------------ 布局
    def _recalc_layout(st) -> None:
        """按字体档位 fs 与 DPI 缩放重算布局；标签药丸宽度随文字实测自适应、自动换行。"""
        scale = st["scale"]
        fs = float(st.get("fs") or DEFAULT_FS)
        dc = _GetDC(None)
        try:
            W = LOGICAL_W
            inner_x = PAD
            inner_w = W - 2 * PAD
            L = {"W": W}
            y = 22.0
            L["title_y"] = y
            y += 25.0 * fs
            L["sub_y"] = y
            y += 17.0 * fs + 14.0
            L["name_lbl_y"] = y
            y += 17.0 * fs
            field_h = 36.0 * fs
            L["name_field"] = (inner_x, y, inner_w, field_h)
            y += field_h + 14.0
            L["tag_lbl_y"] = y
            y += 18.0 * fs
            # ---- 标签药丸：宽度 = 文字实测宽度 + 左右留白，随文字变长变短 ----
            chip_h = 28.0 * fs
            chips = []
            cx, cy = inner_x, y
            items = list(st["tags"]) + [{"key": "__new__", "name": "＋ 新建标签", "special": "new"}]
            for it in items:
                label = str(it.get("name") or "")
                is_new = it.get("special") == "new"
                # 统一用最宽的 600 字重测量，实际绘制 500 或 600 都不会超宽
                tw = _tw(dc, label, CHIP_PX, 600, scale, fs)
                if is_new:
                    text_dx, right_pad, dot = 12.0, 12.0, 0.0
                else:
                    text_dx, right_pad, dot = 24.0, 12.0, 6.0
                cw = max(44.0 * fs, tw + text_dx + right_pad + 2.0)
                if cx + cw > inner_x + inner_w and cx > inner_x:
                    cx = inner_x
                    cy += chip_h + CHIP_GAP
                chips.append({"key": it.get("key"), "special": it.get("special"),
                              "label": label, "color": it.get("color") or _tax.DEFAULT_TAG_COLOR,
                              "rect": (cx, cy, cw, chip_h), "dot": dot, "text_dx": text_dx})
                cx += cw + CHIP_GAP
            L["chips"] = chips
            y = cy + chip_h + 14.0
            L["new_row"] = None
            if st["new_open"]:
                nx = inner_x
                ny = y
                row_h = 34.0 * fs
                lab_w = _tw(dc, "新建标签", 11.0, 500, scale, fs) + 4.0
                add_w = max(56.0, _tw(dc, "添加", 12.0, 600, scale, fs) + 28.0)
                gap = 8.0
                field_x = nx + lab_w + gap
                field_w = max(60.0, inner_w - lab_w - gap - add_w - gap)
                L["new_row"] = {
                    "label": (nx, ny, lab_w, row_h),
                    "field": (field_x, ny, field_w, row_h),
                    "add": (nx + inner_w - add_w, ny, add_w, row_h),
                }
                y += row_h + 12.0
            L["err_y"] = y
            y += 18.0 * fs + 2.0
            btn_y = y
            btn_h = 34.0 * fs
            ok_w = max(84.0, _tw(dc, "确定", 12.5, 600, scale, fs) + 46.0)
            cancel_w = max(76.0, _tw(dc, "取消", 12.5, 500, scale, fs) + 42.0)
            bgap = 10.0
            L["buttons"] = {
                "ok": (inner_x + inner_w - ok_w, btn_y, ok_w, btn_h),
                "cancel": (inner_x + inner_w - ok_w - bgap - cancel_w, btn_y, cancel_w, btn_h),
            }
            L["H"] = btn_y + btn_h + 22.0
            st["W"] = W
            st["H"] = L["H"]
            st["layout"] = L
        finally:
            _ReleaseDC(None, dc)

    def _pos_edits(st) -> None:
        hwnd = st["hwnd"]
        scale = st["scale"]
        fs = float(st.get("fs") or DEFAULT_FS)
        L = st["layout"]

        def place(edit, x, y, w, h, show):
            _SetWindowPos(edit, None, int(round(x * scale)), int(round(y * scale)),
                          max(10, int(round(w * scale))), max(10, int(round(h * scale))),
                          SWP_NOZORDER | SWP_NOACTIVATE | (SWP_SHOWWINDOW if show else SWP_HIDEWINDOW))

        fx, fy, fw, fh = L["name_field"]
        if st.get("name_edit"):
            eh = max(18.0, fh - 12.0 * fs)
            place(st["name_edit"], fx + 14.0, fy + (fh - eh) / 2.0, fw - 28.0, eh, True)
        if st.get("tag_edit"):
            nr = L.get("new_row")
            if nr and st.get("new_open"):
                tx, ty, tw_, th_ = nr["field"]
                eh = max(18.0, th_ - 10.0 * fs)
                place(st["tag_edit"], tx + 12.0, ty + (th_ - eh) / 2.0, tw_ - 24.0, eh, True)
            else:
                place(st["tag_edit"], 0, 0, 10, 10, False)

    def _resize_window(st) -> None:
        ww = max(1, int(round(st["W"] * st["scale"])))
        wh = max(1, int(round(st["H"] * st["scale"])))
        _SetWindowPos(st["hwnd"], None, 0, 0, ww, wh, SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE)
        _pos_edits(st)
        if not st.get("dwm_round"):
            _apply_region(st["hwnd"], st)

    def _redraw(st) -> None:
        if st.get("hwnd") and _IsWindow(st["hwnd"]):
            _InvalidateRect(st["hwnd"], None, False)

    # ------------------------------------------------------------ 命中
    def _hit(st, lx: float, ly: float):
        L = st["layout"]

        def inside(r):
            x, y, w, h = r
            return x <= lx <= x + w and y <= ly <= y + h

        for ch in L["chips"]:
            if inside(ch["rect"]):
                return ("chip", ch["key"] if ch.get("special") != "new" else "__new__")
        nr = L.get("new_row")
        if nr:
            if inside(nr["add"]):
                return ("btn", "add")
            if inside(nr["field"]):
                return ("field", "newtag")
        if inside(L["name_field"]):
            return ("field", "name")
        for key in ("ok", "cancel"):
            if inside(L["buttons"][key]):
                return ("btn", key)
        return None

    def _logical(lparam, st):
        x = ctypes.c_short(lparam & 0xFFFF).value
        y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
        s = st["scale"]
        return x / s, y / s

    # ------------------------------------------------------------ 文本 / 状态操作
    def _get_text(hwnd) -> str:
        if not hwnd:
            return ""
        n = max(0, int(_GetWindowTextLengthW(hwnd)))
        buf = ctypes.create_unicode_buffer(n + 2)
        _GetWindowTextW(hwnd, buf, n + 2)
        return buf.value

    def _close_new_row(st) -> None:
        st["new_open"] = False
        _recalc_layout(st)
        _resize_window(st)
        _redraw(st)

    def _open_new_row(st) -> None:
        st["err"] = ""
        if not st["new_open"]:
            st["new_open"] = True
            _recalc_layout(st)
            _resize_window(st)
        if st.get("tag_edit"):
            _SetWindowTextW(st["tag_edit"], "")
            _SetFocus(st["tag_edit"])
        _redraw(st)

    def _commit_new_tag(st) -> bool:
        raw = _get_text(st.get("tag_edit")).strip()
        if not raw:
            st["err"] = "请输入新标签的名称"
            _redraw(st)
            if st.get("tag_edit"):
                _SetFocus(st["tag_edit"])
            return False
        raw = raw.replace("\r", "").replace("\n", "").strip()
        if len(raw) > _tax.MAX_TAG_NAME_LEN:
            st["err"] = f"标签名称最多 {_tax.MAX_TAG_NAME_LEN} 个字"
            _redraw(st)
            return False
        for t in st["tags"]:
            if t.get("name") == raw:
                st["selected"] = t["key"]
                st["err"] = ""
                _close_new_row(st)
                return True
        custom_count = len([t for t in st["tags"] if not t.get("builtin")])
        key = f"new:{len(st['new_tags']) + 1}"
        tag = {"key": key, "name": raw, "builtin": False, "is_new": True,
               "color": _tax.CUSTOM_TAG_PALETTE[custom_count % len(_tax.CUSTOM_TAG_PALETTE)]}
        st["tags"].append(tag)
        st["new_tags"].append({"key": key, "name": raw})
        st["selected"] = key
        st["err"] = ""
        _close_new_row(st)
        if st.get("name_edit"):
            _SetFocus(st["name_edit"])
        return True

    def _confirm(st) -> None:
        name = _get_text(st.get("name_edit")).strip()
        if not name:
            st["err"] = "请输入名称"
            _redraw(st)
            if st.get("name_edit"):
                _SetFocus(st["name_edit"])
            return
        if st["new_open"]:
            txt = _get_text(st.get("tag_edit")).strip()
            if txt:
                if not _commit_new_tag(st):
                    return
            else:
                st["new_open"] = False
        st["result"] = {"name": name[:60], "tag": st["selected"], "new_tags": list(st["new_tags"])}
        _DestroyWindow(st["hwnd"])

    def _cancel(st) -> None:
        st["result"] = None
        _DestroyWindow(st["hwnd"])

    def _on_key(st, vk: int) -> None:
        if vk == VK_ESCAPE:
            _cancel(st)
        elif vk == VK_RETURN:
            if st.get("new_open") and _GetFocus() == st.get("tag_edit"):
                _commit_new_tag(st)
            else:
                _confirm(st)

    # ------------------------------------------------------------ 绘制
    def _paint(hwnd, st) -> None:
        ps = PAINTSTRUCT()
        hdc = _BeginPaint(hwnd, ctypes.byref(ps))
        try:
            s = st["scale"]
            fs = float(st.get("fs") or DEFAULT_FS)
            ww = max(1, int(round(st["W"] * s)))
            wh = max(1, int(round(st["H"] * s)))
            corner = float(st.get("corner", RADIUS))
            mdc = _CreateCompatibleDC(hdc)
            bmp = _CreateCompatibleBitmap(hdc, ww, wh)
            ob = _SelectObject(mdc, bmp)
            # 先整块填白：即使窗口圆角由系统裁剪，四角也只会是白色过渡，不会露出黑色未初始化像素
            bg_brush = _CreateSolidBrush(_cr(C_CARD))
            full = wt.RECT(0, 0, ww + 1, wh + 1)
            _FillRect(mdc, ctypes.byref(full), bg_brush)
            _DeleteObject(bg_brush)
            L = st["layout"]
            _round(mdc, s, 0, 0, st["W"], st["H"], corner, C_CARD, C_BORDER, 1.0)
            FOCUS_NAME = _GetFocus() == st.get("name_edit")
            FOCUS_TAG = _GetFocus() == st.get("tag_edit")
            # 标题 / 副标题
            _text(mdc, s, PAD, L["title_y"], 380, 25.0 * fs, st.get("title") or DIALOG_TITLE,
                  17, 700, C_TEXT, fs=fs)
            _text(mdc, s, PAD, L["sub_y"], 400, 17.0 * fs, "修改名称，并选择它属于哪一类",
                  11, 400, C_SUB, fs=fs)
            # 名称
            _text(mdc, s, PAD, L["name_lbl_y"], 120, 17.0 * fs, "名称", 11, 500, C_SUB, fs=fs)
            fx, fy, fw, fh = L["name_field"]
            _round(mdc, s, fx, fy, fw, fh, 10, C_FIELD,
                   C_ACCENT if FOCUS_NAME else C_BORDER, 1.5 if FOCUS_NAME else 1.0)
            # 标签
            _text(mdc, s, PAD, L["tag_lbl_y"], 120, 17.0 * fs, "标签", 11, 500, C_SUB, fs=fs)
            hover = st.get("hover")
            for ch in L["chips"]:
                x, y, w, h = ch["rect"]
                key = ch["key"] if ch.get("special") != "new" else "__new__"
                hv = hover == ("chip", key)
                tx = x + float(ch.get("text_dx", 12.0))
                if ch.get("special") == "new":
                    active = bool(st.get("new_open"))
                    fill = C_ACCENT_SOFT if (active or hv) else C_CARD
                    _round(mdc, s, x, y, w, h, h / 2.0, fill, C_ACCENT_BORDER if not active else C_ACCENT, 1.0)
                    _text(mdc, s, tx, y, w - (tx - x) - 10.0, h, ch["label"], CHIP_PX, 600, C_ACCENT, fs=fs)
                    continue
                selected = st.get("selected") == ch["key"]
                if selected:
                    _round(mdc, s, x, y, w, h, h / 2.0, C_ACCENT, C_ACCENT, 1.0)
                    dot_c = C_WHITE
                    tx_c, wt_ = C_WHITE, 600
                else:
                    _round(mdc, s, x, y, w, h, h / 2.0, C_CHIP_HOVER if hv else C_CHIP_BG,
                           C_BTN_BORDER if hv else C_CHIP_BORDER, 1.0)
                    dot_c = _hex_rgb(ch.get("color"))
                    tx_c, wt_ = C_BODY, 500
                if ch.get("dot"):
                    ds = 6.0 * fs
                    _round(mdc, s, x + 12.0, y + (h - ds) / 2.0, ds, ds, ds / 2.0, dot_c)
                _text(mdc, s, tx, y, w - (tx - x) - 10.0, h, ch["label"], CHIP_PX, wt_, tx_c, fs=fs)
            # 新建标签输入行
            nr = L.get("new_row")
            if nr:
                lx, ly, lw_, lh_ = nr["label"]
                _text(mdc, s, lx, ly, lw_, lh_, "新建标签", 11, 500, C_SUB, fs=fs)
                x, y, w, h = nr["field"]
                _round(mdc, s, x, y, w, h, 10, C_FIELD,
                       C_ACCENT if FOCUS_TAG else C_BORDER, 1.5 if FOCUS_TAG else 1.0)
                ax, ay, aw, ah = nr["add"]
                ahv = hover == ("btn", "add")
                _round(mdc, s, ax, ay, aw, ah, ah / 2.0, C_ACCENT_DARK if ahv else C_ACCENT, C_ACCENT, 1.0)
                _text(mdc, s, ax, ay, aw, ah, "添加", 12, 600, C_WHITE, "center", fs=fs)
            # 错误提示
            if st.get("err"):
                _text(mdc, s, PAD, L["err_y"], 400, 18.0 * fs, st["err"], 11, 500, C_DANGER, fs=fs)
            # 按钮
            bx, by, bw, bh = L["buttons"]["cancel"]
            chv = hover == ("btn", "cancel")
            _round(mdc, s, bx, by, bw, bh, bh / 2.0, C_BTN_HOVER if chv else C_BTN_BG, C_BTN_BORDER, 1.0)
            _text(mdc, s, bx, by, bw, bh, "取消", 12.5, 500, C_BODY, "center", fs=fs)
            ox, oy, ow, oh = L["buttons"]["ok"]
            ohv = hover == ("btn", "ok")
            _round(mdc, s, ox, oy, ow, oh, oh / 2.0, C_ACCENT_DARK if ohv else C_ACCENT, C_ACCENT, 1.0)
            _text(mdc, s, ox, oy, ow, oh, "确定", 12.5, 600, C_WHITE, "center", fs=fs)
            _BitBlt(hdc, 0, 0, ww, wh, mdc, 0, 0, SRCCOPY)
            _SelectObject(mdc, ob)
            _DeleteObject(bmp)
            _DeleteDC(mdc)
        finally:
            _EndPaint(hwnd, ctypes.byref(ps))

    # ------------------------------------------------------------ 消息
    def _on_click(st, lx: float, ly: float) -> None:
        hit = _hit(st, lx, ly)
        if not hit:
            _SetFocus(st["hwnd"])
            return
        kind, val = hit
        if kind == "chip":
            if val == "__new__":
                _open_new_row(st)
            else:
                st["selected"] = val
                st["err"] = ""
                _redraw(st)
        elif kind == "btn":
            if val == "ok":
                _confirm(st)
            elif val == "cancel":
                _cancel(st)
            elif val == "add":
                _commit_new_tag(st)
        elif kind == "field":
            target = st.get("tag_edit") if val == "newtag" else st.get("name_edit")
            if target:
                _SetFocus(target)
            _redraw(st)

    def _on_mouse_move(st, lx: float, ly: float) -> None:
        hit = _hit(st, lx, ly)
        hv = hit if hit and hit[0] in ("chip", "btn") else None
        if hv != st.get("hover"):
            st["hover"] = hv
            _redraw(st)

    def _edit_proc(hwnd, msg, wparam, lparam):
        st = _state
        try:
            if msg in (WM_KEYDOWN, WM_CHAR):
                if wparam in (VK_RETURN, VK_ESCAPE):
                    if msg == WM_KEYDOWN:
                        _on_key(st, int(wparam))
                    return 0
        except Exception:  # noqa: BLE001
            log.exception("rename edit proc error")
        old = st.get("old_proc", {}).get(hwnd)
        if not old:
            try:
                old = _GetWindowLongPtrW(hwnd, GWLP_WNDPROC)
            except Exception:  # noqa: BLE001
                old = None
        return _CallWindowProcW(old, hwnd, msg, wparam, lparam)

    if IS_WINDOWS:
        _edit_proc_ref = WNDPROC(_edit_proc)

        def _wndproc(hwnd, msg, wparam, lparam):
            st = _state
            try:
                if msg == WM_PAINT:
                    _paint(hwnd, st)
                    return 0
                if msg == WM_ERASEBKGND:
                    return 1
                if msg == WM_MOUSEMOVE:
                    st["mouse_lparam"] = int(lparam)
                    lx, ly = _logical(lparam, st)
                    _on_mouse_move(st, lx, ly)
                    return 0
                if msg == WM_LBUTTONDOWN:
                    lx, ly = _logical(lparam, st)
                    _on_click(st, lx, ly)
                    return 0
                if msg == WM_SETCURSOR:
                    try:
                        lp = int(st.get("mouse_lparam", 0))
                        pt_x = ctypes.c_short(lp & 0xFFFF).value
                        pt_y = ctypes.c_short((lp >> 16) & 0xFFFF).value
                        h = _hit(st, pt_x / st["scale"], pt_y / st["scale"])
                    except Exception:  # noqa: BLE001
                        h = None
                    if h is not None:
                        _SetCursor(_LoadCursorW(None, ctypes.c_void_p(IDC_HAND)))
                        return 1
                    return _DefWindowProcW(hwnd, msg, wparam, lparam)
                if msg == WM_KEYDOWN and int(wparam) in (VK_RETURN, VK_ESCAPE):
                    _on_key(st, int(wparam))
                    return 0
                if msg == WM_CTLCOLOREDIT:
                    hdc = wparam
                    _SetBkColor(hdc, _cr(C_FIELD))
                    _SetTextColor(hdc, _cr(C_TEXT))
                    return int(st.get("brush") or 0)
                if msg == WM_CLOSE:
                    _cancel(st)
                    return 0
                if msg == WM_DESTROY:
                    return 0
            except Exception:  # noqa: BLE001
                log.exception("rename dialog proc error")
            return _DefWindowProcW(hwnd, msg, wparam, lparam)

        _wndproc_ref = WNDPROC(_wndproc)

    def prompt_rename(parent, initial: str = "", tags: list | None = None,
                      selected: str | None = None, title: str = DIALOG_TITLE,
                      font_scale: float | None = None):
        """弹出重命名窗口。

        tags: [{"key","name","color","builtin"}]（内置 + 自定义标签）；selected: 当前选中的标签 key；
        font_scale: 主界面当前字体档位系数（与主界面同一套字体规范，默认 1.24 = 「中」）。
        返回 {"name": 新名称, "tag": 选中的标签 key（可能是 "new:N" 临时 key）,
              "new_tags": [{"key","name"}] 弹窗里新建的标签}；取消返回 None。
        """
        global _state
        hinst = kernel32.GetModuleHandleW(None)
        try:
            _ensure_class(hinst)
        except Exception:  # noqa: BLE001
            log.exception("register rename window class failed")
            return None
        try:
            ensure_fonts()
        except Exception:  # noqa: BLE001
            pass
        scale = _dpi_scale(parent)
        try:
            fs = float(font_scale) if font_scale is not None else DEFAULT_FS
            if not (0.5 <= fs <= 2.5):
                fs = DEFAULT_FS
        except Exception:  # noqa: BLE001
            fs = DEFAULT_FS
        tag_items: list[dict] = []
        for t in (tags if tags is not None else _tax.tag_list()):
            if not isinstance(t, dict) or not t.get("key"):
                continue
            tag_items.append({"key": str(t["key"]), "name": str(t.get("name") or t["key"]),
                              "color": t.get("color") or _tax.DEFAULT_TAG_COLOR,
                              "builtin": bool(t.get("builtin"))})
        if not tag_items:
            tag_items = _tax.tag_list()
        keys = {t["key"] for t in tag_items}
        sel = str(selected or "other")
        if sel not in keys:
            sel = "other" if "other" in keys else tag_items[0]["key"]
        st = {
            "hwnd": None, "parent": parent, "scale": scale, "fs": fs, "title": title or DIALOG_TITLE,
            "tags": tag_items, "selected": sel, "new_tags": [], "new_open": False,
            "err": "", "hover": None, "result": None, "dwm_round": False,
            "corner": RADIUS, "name_edit": None, "tag_edit": None, "brush": None, "old_proc": {},
        }
        _recalc_layout(st)
        ww = max(1, int(round(st["W"] * scale)))
        wh = max(1, int(round(st["H"] * scale)))
        px = py = None
        if parent and _IsWindow(parent):
            pr = wt.RECT()
            if _GetWindowRect(parent, ctypes.byref(pr)):
                px = pr.left + max(0, ((pr.right - pr.left) - ww) // 2)
                py = pr.top + max(0, ((pr.bottom - pr.top) - wh) // 2)
        if px is None:
            wa = wt.RECT()
            _SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0)
            px = wa.left + max(0, ((wa.right - wa.left) - ww) // 2)
            py = wa.top + max(0, ((wa.bottom - wa.top) - wh) // 2)
        # 窗口是纯卡片：WS_POPUP + 工具窗（不进任务栏）
        hwnd = _CreateWindowExW(WS_EX_TOOLWINDOW, CLASS_NAME, st["title"], WS_POPUP,
                                int(px), int(py), ww, wh, parent, None, hinst, None)
        if not hwnd:
            log.warning("create rename dialog failed: %s", ctypes.get_last_error())
            return None
        st["hwnd"] = hwnd
        _state = st
        try:
            st["dwm_round"] = _dwm_round(hwnd, int(round(DWM_CORNER * scale)))
            # 自绘卡片圆角对齐系统裁剪半径（DWM 圆角约 8 DIP）；老系统用窗口区域裁剪并保留 16 圆角
            st["corner"] = DWM_CORNER if st["dwm_round"] else RADIUS
            if not st["dwm_round"]:
                _apply_region(hwnd, st)
            _recalc_layout(st)   # 圆角 / 字体已定，重算尺寸（保证与裁剪一致）
            _resize_window(st)
            face = _face or "Microsoft YaHei UI"
            st["brush"] = _CreateSolidBrush(_cr(C_FIELD))

            def mk_edit(text, limit):
                ed = _CreateWindowExW(0, "EDIT", text,
                                      WS_CHILD | ES_LEFT | ES_AUTOHSCROLL,
                                      0, 0, 10, 10, hwnd, None, hinst, None)
                if ed:
                    _SendMessageW(ed, EM_SETLIMITTEXT, limit, 0)
                    _SendMessageW(ed, WM_SETFONT, _font(13, 400, scale, fs), 1)
                    old = _SetWindowLongPtrW(ed, GWLP_WNDPROC,
                                             ctypes.cast(_edit_proc_ref, ctypes.c_void_p))
                    st["old_proc"][ed] = old
                return ed

            st["name_edit"] = mk_edit(str(initial or ""), 60)
            st["tag_edit"] = mk_edit("", _tax.MAX_TAG_NAME_LEN)
            _pos_edits(st)
            if parent and _IsWindow(parent):
                _EnableWindow(parent, False)
            _ShowWindow(hwnd, SW_SHOW)
            _UpdateWindow(hwnd)
            _SetForegroundWindow(hwnd)
            if st["name_edit"]:
                _SetFocus(st["name_edit"])
                _SendMessageW(st["name_edit"], EM_SETSEL, 0, -1)
            msg = wt.MSG()
            while _IsWindow(hwnd):
                r = _GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r <= 0:
                    if r == -1:
                        continue
                    break
                _TranslateMessage(ctypes.byref(msg))
                _DispatchMessageW(ctypes.byref(msg))
            result = st.get("result")
        finally:
            if _IsWindow(hwnd):
                _DestroyWindow(hwnd)
            if parent and _IsWindow(parent):
                _EnableWindow(parent, True)
                _SetForegroundWindow(parent)
            if st.get("brush"):
                _DeleteObject(st["brush"])
            for h in list(_fonts.values()):
                try:
                    _DeleteObject(h)
                except Exception:  # noqa: BLE001
                    pass
            _fonts.clear()
            _state = {}
        return result

else:  # 非 Windows 占位

    def prompt_rename(parent, initial="", tags=None, selected=None, title=DIALOG_TITLE, font_scale=None):  # type: ignore[no-redef]
        return None
