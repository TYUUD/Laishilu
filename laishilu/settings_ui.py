"""settings_ui：开机自启询问弹窗 + 设置页用到的系统对话框辅助（纯 ctypes Win32，无第三方库）。

- prompt_autostart()：首次启动时用 MessageBox 询问是否开启开机自启，
  MB_YESNO | MB_DEFBUTTON2 —— 默认按钮是「否」（高亮），用户不操作直接回车不会误开。
- maybe_prompt_autostart()：只询问一次（记录在 meta.autostart_prompted）。
- 设置界面本身已整合进主窗口（见 dashboard_ui 的设置页），这里只提供它用到的
  系统对话框封装：确认框（默认「否」）、信息提示框、选择文件夹对话框。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import sys

from .install import Autostart, build_command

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
    "之后可以在主界面底部「设置」里随时修改。"
)

SETTINGS_TITLE = "来时路 · 设置"

HINT_ON = (
    "已开启：下次登录 Windows 时，来时路会自动在系统托盘启动，无需手动打开。\n"
    "只写入当前用户的启动项，不需要管理员权限；关闭后已记录的数据不受影响。"
)
HINT_OFF = (
    "未开启：开机后不会自动运行，需要用时请手动启动来时路。\n"
    "开启后只写入当前用户的启动项，不需要管理员权限，也不会弹窗或上传数据。"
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
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)

    class BROWSEINFOW(ctypes.Structure):
        _fields_ = [
            ("hwndOwner", wt.HWND), ("pidlRoot", ctypes.c_void_p),
            ("pszDisplayName", wt.LPWSTR), ("lpszTitle", wt.LPCWSTR),
            ("ulFlags", wt.UINT), ("lpfn", ctypes.c_void_p),
            ("lParam", wt.LPARAM), ("iImage", ctypes.c_int),
        ]

    user32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
    user32.MessageBoxW.restype = ctypes.c_int
    user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
    user32.FindWindowW.restype = wt.HWND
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

    BIF_RETURNONLYFSDIRS, BIF_EDITBOX, BIF_NEWDIALOGSTYLE = 0x1, 0x10, 0x40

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
        """系统「选择文件夹」对话框；取消返回 None。initial 仅保留调用接口（系统对话框不支持定位初始目录）。"""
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

    def apply_autostart_choice(choice, storage=None, autostart=None) -> None:  # type: ignore[no-redef]
        return None
