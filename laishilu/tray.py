"""tray：Windows 托盘图标 + 右键菜单（纯 ctypes Win32，无第三方库）。

菜单：打开主界面、暂停/恢复采集、打开年度报告、打开数据目录、设置…、退出。
左键单击 / 双击：打开主界面（软件内窗口，展示已记录的数据）。
再次启动 exe：通过 activate_existing() 通知已在运行的实例把主界面带到前台。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import sys

log = logging.getLogger("laishilu.tray")

WM_APP = 0x8000
WM_TRAYICON = WM_APP + 1
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_TIMER = 0x0113
WM_NULL = 0x0000
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B

NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
MF_STRING, MF_SEPARATOR = 0x0, 0x800
TPM_RETURNCMD, TPM_RIGHTBUTTON = 0x100, 0x2
IDI_APPLICATION = 32512

ID_PAUSE = 1
ID_OPEN_REPORT = 2
ID_OPEN_DIR = 3
ID_EXIT = 4
ID_SETTINGS = 5
ID_SHOW_DASHBOARD = 6
TRAY_CLASS_NAME = "LaishiluTrayWnd"
TRAY_ICON_RETRY_TIMER = 0x4C53
TRAY_ICON_RETRY_MS = 2000

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT), ("uFlags", wt.UINT),
            ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON), ("szTip", wt.WCHAR * 128),
            ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD), ("szInfo", wt.WCHAR * 256),
            ("uTimeoutOrVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64), ("dwInfoFlags", wt.DWORD),
            ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", wt.HICON),
        ]

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", ctypes.c_void_p),
            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HICON), ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
            ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON),
        ]

    kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wt.HINSTANCE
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
    user32.CreatePopupMenu.argtypes = []
    user32.CreatePopupMenu.restype = wt.HMENU
    user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
    user32.AppendMenuW.restype = wt.BOOL
    user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      wt.HWND, ctypes.c_void_p]
    user32.TrackPopupMenu.restype = ctypes.c_int
    user32.DestroyMenu.argtypes = [wt.HMENU]
    user32.DestroyMenu.restype = wt.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
    user32.GetCursorPos.restype = wt.BOOL
    user32.SetForegroundWindow.argtypes = [wt.HWND]
    user32.SetForegroundWindow.restype = wt.BOOL
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostMessageW.restype = wt.BOOL
    user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
    user32.KillTimer.restype = wt.BOOL
    user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    user32.GetMessageW.restype = wt.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.TranslateMessage.restype = wt.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None
    user32.DestroyWindow.argtypes = [wt.HWND]
    user32.DestroyWindow.restype = wt.BOOL
    user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wt.UINT
    user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    user32.FindWindowW.restype = wt.HWND
    shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wt.BOOL

    def activate_existing() -> bool:
        """把已在运行的实例的主界面带到前台；没有运行中的实例时返回 False。"""
        hwnd = user32.FindWindowW(TRAY_CLASS_NAME, None)
        if not hwnd:
            return False
        user32.PostMessageW(hwnd, WM_COMMAND, ID_SHOW_DASHBOARD, 0)
        return True

    class TrayApp:
        """托盘窗口。controller 需实现：is_paused 属性、pause()、resume()、open_dashboard()、
        open_report()、open_data_dir()、open_settings()、shutdown()。"""

        CLASS_NAME = TRAY_CLASS_NAME

        def __init__(self, controller, tooltip: str = "来时路 · 记录你走过的每一步"):
            self.controller = controller
            self.tooltip = tooltip[:127]
            self.hwnd = None
            self._wndproc = WNDPROC(self._on_message)
            self._nid: NOTIFYICONDATAW | None = None
            self._hicon = None
            self._icon_added = False
            self._icon_retry_timer = 0
            self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")

        # ---- 生命周期 ----
        def run(self) -> None:
            """创建隐藏窗口和托盘图标，进入消息循环（阻塞直到退出）。"""
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = ctypes.cast(self._wndproc, ctypes.c_void_p)
            wc.hInstance = hinst
            wc.lpszClassName = self.CLASS_NAME
            atom = user32.RegisterClassExW(ctypes.byref(wc))
            if not atom and ctypes.get_last_error() != 1410:  # ERROR_CLASS_ALREADY_EXISTS
                raise ctypes.WinError(ctypes.get_last_error())
            self.hwnd = user32.CreateWindowExW(
                0, self.CLASS_NAME, "来时路", 0, 0, 0, 0, 0, None, None, hinst, None)
            if not self.hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            self._hicon = None
            if getattr(sys, "frozen", False):
                # 打包版：托盘使用 exe 内嵌图标（资源 ID 1），失败则回退系统默认图标
                try:
                    self._hicon = user32.LoadIconW(hinst, ctypes.c_void_p(1))
                except Exception:  # noqa: BLE001
                    self._hicon = None
            if not self._hicon:
                self._hicon = user32.LoadIconW(None, ctypes.c_void_p(IDI_APPLICATION))
            self._add_icon()
            msg = wt.MSG()
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret == 0 or ret == -1:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            self._remove_icon()

        def _add_icon(self) -> None:
            if self._icon_added:
                return
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.uCallbackMessage = WM_TRAYICON
            nid.hIcon = self._hicon
            nid.szTip = self.tooltip
            self._nid = nid
            self._icon_added = bool(shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)))
            if self._icon_added:
                self._cancel_icon_retry()
            else:
                log.warning("Shell_NotifyIcon NIM_ADD failed: %s", ctypes.get_last_error())
                self._schedule_icon_retry()

        def _schedule_icon_retry(self) -> None:
            """图标添加失败时交给消息循环重试，绝不阻塞托盘线程。"""
            if self.hwnd and not self._icon_retry_timer:
                # 指定 HWND 时，WM_TIMER 和 KillTimer 使用传入的 nIDEvent。
                if user32.SetTimer(self.hwnd, TRAY_ICON_RETRY_TIMER, TRAY_ICON_RETRY_MS, None):
                    self._icon_retry_timer = TRAY_ICON_RETRY_TIMER
                else:
                    log.warning("SetTimer for tray retry failed: %s", ctypes.get_last_error())

        def _cancel_icon_retry(self) -> None:
            if self.hwnd and self._icon_retry_timer:
                user32.KillTimer(self.hwnd, self._icon_retry_timer)
            self._icon_retry_timer = 0

        def _remove_icon(self) -> None:
            self._cancel_icon_retry()
            if self._icon_added and self._nid is not None:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid))
                self._icon_added = False

        # ---- 消息处理 ----
        def _on_message(self, hwnd, msg, wparam, lparam):
            try:
                if msg == WM_TRAYICON:
                    ev = int(lparam) & 0xFFFF
                    if ev in (WM_RBUTTONUP, WM_CONTEXTMENU):
                        self._show_menu()
                    elif ev == WM_LBUTTONUP:
                        # 左键单击即打开主界面（双击时系统先发 LBUTTONUP，不再重复处理 DBLCLK）
                        self._on_open_dashboard()
                    return 0
                if msg == WM_COMMAND:
                    self._on_command(int(wparam) & 0xFFFF)
                    return 0
                if msg == WM_TIMER and int(wparam) == TRAY_ICON_RETRY_TIMER:
                    if self._icon_retry_timer:
                        self._add_icon()
                    return 0
                if msg == self._taskbar_created:  # explorer 重启后重新加图标
                    # Explorer 重启后原来的 NIM_ADD 状态已经失效，重新提交一次。
                    self._icon_added = False
                    self._add_icon()
                    return 0
                if msg == WM_CLOSE:
                    user32.DestroyWindow(hwnd)
                    return 0
                if msg == WM_DESTROY:
                    self._remove_icon()
                    user32.PostQuitMessage(0)
                    return 0
            except Exception:  # noqa: BLE001
                log.exception("tray message handler error")
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        def _show_menu(self) -> None:
            menu = user32.CreatePopupMenu()
            paused = bool(self.controller.is_paused)
            user32.AppendMenuW(menu, MF_STRING, ID_SHOW_DASHBOARD, "打开主界面")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, ID_PAUSE, "恢复采集" if paused else "暂停采集")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, ID_OPEN_REPORT, "打开年度报告")
            user32.AppendMenuW(menu, MF_STRING, ID_OPEN_DIR, "打开数据目录")
            user32.AppendMenuW(menu, MF_STRING, ID_SETTINGS, "设置…")
            user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(menu, MF_STRING, ID_EXIT, "退出")
            pt = wt.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(self.hwnd)
            cmd = user32.TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, self.hwnd, None)
            user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
            user32.DestroyMenu(menu)
            if cmd:
                self._on_command(int(cmd))

        def _on_command(self, cmd: int) -> None:
            if cmd == ID_SHOW_DASHBOARD:
                self._on_open_dashboard()
            elif cmd == ID_PAUSE:
                if self.controller.is_paused:
                    self.controller.resume()
                else:
                    self.controller.pause()
            elif cmd == ID_OPEN_REPORT:
                self._on_open_report()
            elif cmd == ID_OPEN_DIR:
                self.controller.open_data_dir()
            elif cmd == ID_SETTINGS:
                self._on_open_settings()
            elif cmd == ID_EXIT:
                self.controller.shutdown()
                user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

        def _on_open_settings(self) -> None:
            try:
                self.controller.open_settings()
            except Exception:  # noqa: BLE001
                log.exception("open settings failed")

        def _on_open_dashboard(self) -> None:
            try:
                self.controller.open_dashboard()
            except Exception:  # noqa: BLE001
                log.exception("open dashboard failed")

        def _on_open_report(self) -> None:
            try:
                self.controller.open_report()
            except Exception:  # noqa: BLE001
                log.exception("open report failed")

else:  # 非 Windows 占位

    def activate_existing() -> bool:  # type: ignore[no-redef]
        return False

    class TrayApp:  # type: ignore[no-redef]
        def __init__(self, controller, tooltip: str = ""):
            raise RuntimeError("托盘仅支持 Windows")
