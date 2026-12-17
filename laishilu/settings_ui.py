"""settings_ui：开机自启询问弹窗 + 设置界面（纯 ctypes Win32，无第三方库）。

- prompt_autostart()：首次启动时用 MessageBox 询问是否开启开机自启，
  MB_YESNO | MB_DEFBUTTON2 —— 默认按钮是「否」（高亮），用户不操作直接回车不会误开。
- SettingsDialog：托盘右键「设置…」打开的窗口：
    · 开机自动启动开关 + 动态提示
    · 数据位置（显示当前数据目录，可点击打开文件夹）
    · 存档位置（显示当前存档目录，可点击更改到任意文件夹）
    · 重置数据（先提示新存档的完整路径，确认后把当前记录归档为一份只读新存档，
      然后从空白开始记录）
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

from .install import Autostart, build_command
from .storage import reset_archive_path

log = logging.getLogger("laishilu.settings")

IS_WINDOWS = sys.platform == "win32"

PROMPT_TITLE = "来时路 · 开机自动启动"
PROMPT_TEXT = (
    "要让「来时路」随 Windows 开机自动启动吗？\n\n"
    "开启后：\n"
    "  · 开机后自动在系统托盘运行，安静记录，不弹窗、不打扰\n"
    "  · 只写入当前用户的启动项，不需要管理员权限\n"
    "  · 所有数据只保存在本机，不会上传\n\n"
    "关闭后：需要用时手动启动「来时路」，已记录的数据不受影响。\n"
    "之后可以在托盘右键菜单 →「设置…」里随时修改。"
)

SETTINGS_TITLE = "来时路 · 设置"
CLASS_NAME = "LaishiluSettingsWnd"

ID_CHECK_AUTOSTART = 1001
ID_LBL_HINT = 1002
ID_LBL_DATA_PATH = 1003
ID_BTN_OPEN_DATA = 1004
ID_LBL_ARCHIVE_PATH = 1005
ID_BTN_CHANGE_ARCHIVE = 1006
ID_BTN_RESET = 1007
ID_LBL_RESET_HINT = 1008
IDOK = 1
IDCANCEL = 2

HINT_ON = (
    "已开启：下次登录 Windows 时，来时路会自动在系统托盘启动，\n"
    "无需手动打开。\n\n"
    "只写入当前用户的启动项（HKCU），不需要管理员权限；\n"
    "关闭后，已记录的数据不受影响。"
)
HINT_OFF = (
    "未开启：开机后不会自动运行，需要用时请手动启动来时路。\n\n"
    "开启后只写入当前用户的启动项（HKCU），不需要管理员权限，\n"
    "也不会弹出窗口或上传任何数据。"
)

# MessageBox 返回值与标志
IDYES, IDNO = 6, 7
MB_OK = 0x0
MB_YESNO = 0x4
MB_ICONERROR = 0x10
MB_ICONQUESTION = 0x20
MB_ICONINFORMATION = 0x40
MB_DEFBUTTON2 = 0x100
MB_TOPMOST = 0x40000
MB_SETFOREGROUND = 0x10000

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", ctypes.c_void_p),
            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
            ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON),
        ]

    class BROWSEINFOW(ctypes.Structure):
        _fields_ = [
            ("hwndOwner", wt.HWND), ("pidlRoot", ctypes.c_void_p),
            ("pszDisplayName", wt.LPWSTR), ("lpszTitle", wt.LPCWSTR),
            ("ulFlags", wt.UINT), ("lpfn", ctypes.c_void_p),
            ("lParam", wt.LPARAM), ("iImage", ctypes.c_int),
        ]

    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HINSTANCE
    gdi32.CreateFontW.argtypes = [ctypes.c_int] * 5 + [wt.DWORD] * 8 + [wt.LPCWSTR]
    gdi32.CreateFontW.restype = wt.HFONT
    gdi32.DeleteObject.argtypes = [wt.HGDIOBJ]
    gdi32.DeleteObject.restype = wt.BOOL
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.RegisterClassExW.restype = wt.ATOM
    user32.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
    user32.CreateWindowExW.restype = wt.HWND
    user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.LoadIconW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
    user32.LoadIconW.restype = wt.HICON
    user32.LoadCursorW.argtypes = [wt.HINSTANCE, ctypes.c_void_p]
    user32.LoadCursorW.restype = wt.HANDLE
    gdi32.GetStockObject.argtypes = [ctypes.c_int]
    gdi32.GetStockObject.restype = wt.HGDIOBJ
    user32.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.SetWindowTextW.argtypes = [wt.HWND, wt.LPCWSTR]
    user32.SetWindowTextW.restype = wt.BOOL
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetDlgItem.argtypes = [wt.HWND, ctypes.c_int]
    user32.GetDlgItem.restype = wt.HWND
    user32.AdjustWindowRectEx.argtypes = [ctypes.POINTER(wt.RECT), wt.DWORD, wt.BOOL, wt.DWORD]
    user32.AdjustWindowRectEx.restype = wt.BOOL
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL
    user32.UpdateWindow.argtypes = [wt.HWND]
    user32.UpdateWindow.restype = wt.BOOL
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.DestroyWindow.restype = wt.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    user32.GetMessageW.restype = wt.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.TranslateMessage.restype = wt.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.IsDialogMessageW.argtypes = [wt.HWND, ctypes.POINTER(wt.MSG)]
    user32.IsDialogMessageW.restype = wt.BOOL
    user32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
    user32.MessageBoxW.restype = ctypes.c_int
    user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    user32.FindWindowW.restype = wt.HWND
    user32.GetDpiForSystem.argtypes = []
    user32.GetDpiForSystem.restype = wt.UINT
    shell32.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BROWSEINFOW)]
    shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, wt.LPWSTR]
    shell32.SHGetPathFromIDListW.restype = wt.BOOL
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole32.CoTaskMemFree.restype = None
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None

    # 窗口样式常量
    WS_POPUP = 0x80000000
    WS_CAPTION = 0x00C00000
    WS_SYSMENU = 0x00080000
    WS_CHILD = 0x40000000
    WS_VISIBLE = 0x10000000
    WS_TABSTOP = 0x00010000
    WS_EX_DLGMODALFRAME = 0x00000001
    BS_PUSHBUTTON = 0x0
    BS_DEFPUSHBUTTON = 0x1
    BS_AUTOCHECKBOX = 0x3
    SS_LEFT = 0x0
    SS_NOPREFIX = 0x80
    SS_ETCHEDHORZ = 0x10
    SS_PATHELLIPSIS = 0x8000
    SW_SHOW = 5
    WM_COMMAND = 0x0111
    WM_CLOSE = 0x0010
    WM_DESTROY = 0x0002
    WM_SETFONT = 0x0030
    BN_CLICKED = 0
    BM_SETCHECK = 0x00F1
    BM_GETCHECK = 0x00F0
    BST_UNCHECKED, BST_CHECKED = 0, 1
    COLOR_BTNFACE = 15  # COLOR_3DFACE，系统对话框底色
    IDC_ARROW = 32512
    DEFAULT_GUI_FONT = 17
    FW_NORMAL, FW_SEMIBOLD = 400, 600
    DEFAULT_CHARSET = 1
    CLEARTYPE_QUALITY = 5
    SM_CXSCREEN, SM_CYSCREEN = 0, 1
    FONT_FACE = "Microsoft YaHei UI"
    BIF_RETURNONLYFSDIRS, BIF_EDITBOX, BIF_NEWDIALOGSTYLE = 0x1, 0x10, 0x40

    _class_atom = None
    _active: "SettingsDialog | None" = None

    def _wndproc(hwnd, msg, wparam, lparam):
        dlg = _active
        if dlg is not None:
            try:
                res = dlg._on_message(hwnd, msg, wparam, lparam)
                if res is not None:
                    return res
            except Exception:  # noqa: BLE001
                log.exception("settings window proc error")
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
        wc.hbrBackground = wt.HBRUSH(COLOR_BTNFACE + 1)
        wc.lpszClassName = CLASS_NAME
        wc.hIcon = _load_app_icon(hinst)
        wc.hIconSm = wc.hIcon
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom and ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
            raise ctypes.WinError(ctypes.get_last_error())
        _class_atom = atom or 1

    def _load_app_icon(hinst):
        icon = None
        if getattr(sys, "frozen", False):
            try:
                icon = user32.LoadIconW(hinst, ctypes.c_void_p(1))
            except Exception:  # noqa: BLE001
                icon = None
        if not icon:
            icon = user32.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION
        return icon

    def _ui_scale() -> float:
        """当前系统 DPI 相对 96 的缩放（进程 DPI 感知后用于放大对话框与字体）。"""
        try:
            dpi = int(user32.GetDpiForSystem())
            if dpi > 0:
                return dpi / 96.0
        except Exception:  # noqa: BLE001
            pass
        return 1.0

    def prompt_autostart() -> bool:
        """弹出「是否开启开机自启」，默认按钮为「否」（高亮）。返回 True=是，False=否。"""
        flags = MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND
        rc = user32.MessageBoxW(None, PROMPT_TEXT, PROMPT_TITLE, flags)
        return rc == IDYES

    def _msg_yes_no(text: str, title: str, parent=None) -> bool:
        """确认框：默认按钮为「否」。"""
        flags = MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND
        return user32.MessageBoxW(parent, text, title, flags) == IDYES

    def _msg_info(text: str, title: str, parent=None) -> None:
        flags = MB_OK | MB_ICONINFORMATION | MB_TOPMOST | MB_SETFOREGROUND
        user32.MessageBoxW(parent, text, title, flags)

    def _choose_folder(parent, title: str, initial: str | None = None) -> str | None:
        """系统「选择文件夹」对话框；取消返回 None。"""
        hr = ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
        com_ok = hr in (0, 1)
        try:
            display = ctypes.create_unicode_buffer(260)
            bi = BROWSEINFOW()
            bi.hwndOwner = parent
            bi.pszDisplayName = ctypes.cast(display, ctypes.c_wchar_p)
            bi.lpszTitle = title
            bi.ulFlags = BIF_RETURNONLYFSDIRS | BIF_EDITBOX | BIF_NEWDIALOGSTYLE
            pidl = shell32.SHBrowseForFolderW(ctypes.byref(bi))
            if not pidl:
                return None
            try:
                buf = ctypes.create_unicode_buffer(32768)
                if shell32.SHGetPathFromIDListW(pidl, buf):
                    return buf.value
                return None
            finally:
                ole32.CoTaskMemFree(pidl)
        finally:
            if com_ok:
                ole32.CoUninitialize()

    def maybe_prompt_autostart(storage, autostart: Autostart | None = None) -> bool | None:
        """首次启动询问一次（记录在 meta.autostart_prompted）；已询问过则直接返回 None。"""
        try:
            if storage.get_meta("autostart_prompted") == "1":
                return None
        except Exception:  # noqa: BLE001
            log.exception("read autostart_prompted failed")
        try:
            choice = prompt_autostart()
        except Exception:  # noqa: BLE001
            log.exception("autostart prompt failed")
            return None
        apply_autostart_choice(choice, storage, autostart=autostart)
        return choice

    def apply_autostart_choice(choice: bool, storage=None, autostart: Autostart | None = None) -> None:
        """按用户选择开启/关闭开机自启，并记录已询问。"""
        auto = autostart or Autostart()
        try:
            if choice:
                auto.install(build_command())
            else:
                auto.uninstall()
        except Exception:  # noqa: BLE001
            log.exception("apply autostart choice failed")
        if storage is not None:
            try:
                storage.set_meta("autostart_prompted", "1")
            except Exception:  # noqa: BLE001
                log.exception("save autostart_prompted failed")

    class SettingsDialog:
        """设置窗口：开机自启、数据位置、存档位置、重置数据。"""

        CLIENT_W, CLIENT_H = 560, 536

        def __init__(self, storage=None, autostart: Autostart | None = None,
                     config=None, controller=None):
            self.storage = storage
            self._auto = autostart or Autostart()
            self.config = config
            self.controller = controller
            self.hwnd = None
            self.chk = None
            self.hint = None
            self.lbl_data = None
            self.lbl_archive = None
            self.result: bool | None = None
            self.last_archive_path: Path | None = None
            self._font = None
            self._font_bold = None
            self._s = 1.0
            if config is not None:
                self._data_dir = Path(config.data_dir)
                self._archive_dir = Path(config.archive_dir)
            else:
                base = Path(storage.db_path).parent if storage is not None else Path.home()
                self._data_dir = base
                self._archive_dir = base / "archive"

        # ---- 显示（模态消息循环，直到关闭） ----
        def show(self) -> bool | None:
            global _active
            hinst = kernel32.GetModuleHandleW(None)
            _ensure_class(hinst)
            style = WS_POPUP | WS_CAPTION | WS_SYSMENU
            exstyle = WS_EX_DLGMODALFRAME
            self._s = _ui_scale()
            rc = wt.RECT(0, 0, int(round(self.CLIENT_W * self._s)),
                         int(round(self.CLIENT_H * self._s)))
            user32.AdjustWindowRectEx(ctypes.byref(rc), style, False, exstyle)
            w, h = rc.right - rc.left, rc.bottom - rc.top
            sw, sh = user32.GetSystemMetrics(SM_CXSCREEN), user32.GetSystemMetrics(SM_CYSCREEN)
            x, y = max(0, (sw - w) // 2), max(0, (sh - h) // 2)
            _active = self
            try:
                self.hwnd = user32.CreateWindowExW(
                    exstyle, CLASS_NAME, SETTINGS_TITLE, style, x, y, w, h, None, None, hinst, None)
                if not self.hwnd:
                    raise ctypes.WinError(ctypes.get_last_error())
                self._build_controls(hinst)
                user32.ShowWindow(self.hwnd, SW_SHOW)
                user32.UpdateWindow(self.hwnd)
                user32.SetForegroundWindow(self.hwnd)
                msg = wt.MSG()
                while True:
                    ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                    if ret == 0 or ret == -1:
                        break
                    if not user32.IsDialogMessageW(self.hwnd, ctypes.byref(msg)):
                        user32.TranslateMessage(ctypes.byref(msg))
                        user32.DispatchMessageW(ctypes.byref(msg))
            finally:
                _active = None
                self.hwnd = None
            return self.result

        # ---- 控件 ----
        def _make_font(self, height: int, weight: int):
            try:
                f = gdi32.CreateFontW(height, 0, 0, 0, weight, 0, 0, 0, DEFAULT_CHARSET,
                                      0, 0, CLEARTYPE_QUALITY, 0, FONT_FACE)
                if f:
                    return f
            except Exception:  # noqa: BLE001
                pass
            return None

        def _mk(self, cls: str, text: str, style: int, x: int, y: int, w: int, h: int,
                cid: int = 0, font=None):
            hwnd = user32.CreateWindowExW(
                0, cls, text, WS_CHILD | WS_VISIBLE | style, x, y, w, h,
                self.hwnd, ctypes.c_void_p(cid) if cid else None,
                kernel32.GetModuleHandleW(None), None)
            if hwnd and font:
                user32.SendMessageW(hwnd, WM_SETFONT, font, 1)
            return hwnd

        def _build_controls(self, hinst) -> None:
            s = self._s or 1.0

            def S(v: float) -> int:
                return int(round(v * s))

            self._font_bold = self._make_font(-S(19), FW_SEMIBOLD)
            self._font = self._make_font(-S(13), FW_NORMAL)
            if not self._font:
                self._font = gdi32.GetStockObject(DEFAULT_GUI_FONT)
            bold = self._font_bold or self._font

            self._mk("STATIC", "开机自动启动", SS_LEFT | SS_NOPREFIX,
                     S(24), S(18), S(300), S(26), 0, bold)
            self.chk = self._mk("BUTTON", "登录 Windows 后自动启动来时路",
                                BS_AUTOCHECKBOX | WS_TABSTOP, S(24), S(50), S(512), S(24),
                                ID_CHECK_AUTOSTART, self._font)
            self.hint = self._mk("STATIC", "", SS_LEFT | SS_NOPREFIX, S(24), S(80), S(512), S(96),
                                 ID_LBL_HINT, self._font)
            self._mk("STATIC", "", SS_ETCHEDHORZ, S(24), S(186), S(512), S(2))

            self._mk("STATIC", "数据位置", SS_LEFT | SS_NOPREFIX,
                     S(24), S(198), S(300), S(24), 0, bold)
            self.lbl_data = self._mk("STATIC", str(self._data_dir),
                                     SS_LEFT | SS_NOPREFIX | SS_PATHELLIPSIS,
                                     S(24), S(224), S(512), S(22), ID_LBL_DATA_PATH, self._font)
            self._mk("BUTTON", "打开文件夹", BS_PUSHBUTTON | WS_TABSTOP,
                     S(24), S(250), S(110), S(28), ID_BTN_OPEN_DATA, self._font)

            self._mk("STATIC", "存档位置", SS_LEFT | SS_NOPREFIX,
                     S(24), S(292), S(300), S(24), 0, bold)
            self.lbl_archive = self._mk("STATIC", str(self._archive_dir),
                                        SS_LEFT | SS_NOPREFIX | SS_PATHELLIPSIS,
                                        S(24), S(318), S(512), S(22), ID_LBL_ARCHIVE_PATH, self._font)
            self._mk("BUTTON", "更改…", BS_PUSHBUTTON | WS_TABSTOP,
                     S(24), S(344), S(90), S(28), ID_BTN_CHANGE_ARCHIVE, self._font)
            self._mk("STATIC", "重置数据或跨年归档时，旧记录会以只读存档保存到这里。",
                     SS_LEFT | SS_NOPREFIX, S(124), S(348), S(412), S(22), 0, self._font)
            self._mk("STATIC", "", SS_ETCHEDHORZ, S(24), S(392), S(512), S(2))

            self._mk("BUTTON", "重置数据…", BS_PUSHBUTTON | WS_TABSTOP,
                     S(24), S(408), S(110), S(30), ID_BTN_RESET, self._font)
            self._mk("STATIC", "把当前所有记录归档成一份新存档，\n然后从空白开始新的记录。",
                     SS_LEFT | SS_NOPREFIX, S(146), S(408), S(390), S(44), ID_LBL_RESET_HINT,
                     self._font)
            self._mk("BUTTON", "保存", BS_DEFPUSHBUTTON | WS_TABSTOP,
                     S(448), S(486), S(88), S(30), IDOK, self._font)
            self._mk("BUTTON", "取消", BS_PUSHBUTTON | WS_TABSTOP,
                     S(356), S(486), S(80), S(30), IDCANCEL, self._font)

            try:
                enabled = bool(self._auto.status())
            except Exception:  # noqa: BLE001
                enabled = False
            user32.SendMessageW(self.chk, BM_SETCHECK, BST_CHECKED if enabled else BST_UNCHECKED, 0)
            self._refresh_hint()

        def _is_checked(self) -> bool:
            return bool(user32.SendMessageW(self.chk, BM_GETCHECK, 0, 0) == BST_CHECKED)

        def _refresh_hint(self) -> None:
            if self.hint:
                user32.SetWindowTextW(self.hint, HINT_ON if self._is_checked() else HINT_OFF)

        # ---- 数据/存档/重置 ----
        def _open_folder(self, path) -> None:
            try:
                os.startfile(str(path))  # type: ignore[attr-defined]
            except Exception as e:  # noqa: BLE001
                log.exception("open folder failed: %s", path)
                _msg_info(f"无法打开文件夹：\n{path}\n\n{e}", SETTINGS_TITLE, self.hwnd)

        def _change_archive_dir(self) -> None:
            chosen = _choose_folder(self.hwnd, "选择存档文件存放位置", str(self._archive_dir))
            if not chosen:
                return
            p = Path(chosen)
            try:
                p.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryFile(dir=str(p)):
                    pass
            except OSError as e:
                _msg_info(f"无法使用这个文件夹：\n{p}\n\n{e}", SETTINGS_TITLE, self.hwnd)
                return
            self._archive_dir = p
            if self.lbl_archive:
                user32.SetWindowTextW(self.lbl_archive, str(p))

        def _persist_archive_dir(self) -> None:
            if self.config is None:
                return
            default_dir = Path(self.config.data_dir) / "archive"
            new = "" if self._archive_dir == default_dir else str(self._archive_dir)
            if str(self.config.get("archive_dir") or "") != new:
                self.config.set("archive_dir", new)
                self.config.save()

        def _next_archive_path(self, now: int) -> Path:
            if self.storage is not None:
                return self.storage.next_reset_archive(self._archive_dir, now)
            return reset_archive_path(self._archive_dir, now)

        def _do_reset(self) -> None:
            now = int(time.time())
            target = self._next_archive_path(now)
            text = (
                "确定要重置数据吗？\n\n"
                "重置后会开一份新的存档：\n"
                "  · 当前所有记录会先归档保存为一份只读存档（不会丢失）：\n"
                f"    {target}\n"
                "  · 当前记录清空，从现在开始重新记录\n"
                "  · 已生成的年度报告和设置不受影响\n\n"
                "存档位置可以在本窗口「存档位置」里更改。"
            )
            if not _msg_yes_no(text, "来时路 · 重置数据", self.hwnd):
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
                _msg_info(f"重置失败：\n{e}", SETTINGS_TITLE, self.hwnd)
                return
            self.last_archive_path = Path(path) if path else None
            _msg_info("已重置，新的存档已开始记录。\n\n旧记录已归档保存到：\n"
                      f"{path}", "来时路 · 重置完成", self.hwnd)

        # ---- 消息 ----
        def _on_message(self, hwnd, msg, wparam, lparam):
            if msg == WM_COMMAND:
                cid = int(wparam) & 0xFFFF
                code = (int(wparam) >> 16) & 0xFFFF
                if cid == ID_CHECK_AUTOSTART and code == BN_CLICKED:
                    self._refresh_hint()
                    return 0
                if cid == ID_BTN_OPEN_DATA and code == BN_CLICKED:
                    self._open_folder(self._data_dir)
                    return 0
                if cid == ID_BTN_CHANGE_ARCHIVE and code == BN_CLICKED:
                    self._change_archive_dir()
                    return 0
                if cid == ID_BTN_RESET and code == BN_CLICKED:
                    self._do_reset()
                    return 0
                if cid == IDOK:
                    self._save()
                    return 0
                if cid == IDCANCEL:
                    user32.DestroyWindow(hwnd)
                    return 0
            elif msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                self._cleanup()
                user32.PostQuitMessage(0)
                return 0
            return None

        def _cleanup(self) -> None:
            for f in (self._font_bold,):
                if f:
                    try:
                        gdi32.DeleteObject(f)
                    except Exception:  # noqa: BLE001
                        pass
            self._font_bold = None

        def _save(self) -> None:
            checked = self._is_checked()
            try:
                if checked:
                    self._auto.install(build_command())
                else:
                    self._auto.uninstall()
            except Exception:  # noqa: BLE001
                log.exception("apply autostart setting failed")
                user32.MessageBoxW(self.hwnd, "保存失败：无法修改当前用户的启动项，请稍后再试。",
                                   SETTINGS_TITLE, MB_OK | MB_ICONERROR)
                return
            self._persist_archive_dir()
            self.result = checked
            if self.storage is not None:
                try:
                    self.storage.set_meta("autostart_prompted", "1")
                except Exception:  # noqa: BLE001
                    log.exception("save autostart_prompted failed")
            user32.DestroyWindow(self.hwnd)

else:  # 非 Windows 占位

    def prompt_autostart() -> bool:  # type: ignore[no-redef]
        return False

    def _msg_yes_no(text, title, parent=None) -> bool:  # type: ignore[no-redef]
        return False

    def _msg_info(text, title, parent=None) -> None:  # type: ignore[no-redef]
        return None

    def _choose_folder(parent, title, initial=None):  # type: ignore[no-redef]
        return None

    def maybe_prompt_autostart(storage, autostart=None) -> bool | None:  # type: ignore[no-redef]
        return None

    def apply_autostart_choice(choice: bool, storage=None, autostart=None) -> None:  # type: ignore[no-redef]
        return None

    class SettingsDialog:  # type: ignore[no-redef]
        def __init__(self, storage=None, autostart=None, config=None, controller=None):
            raise RuntimeError("设置界面仅支持 Windows")
