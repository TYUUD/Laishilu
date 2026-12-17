"""生成 Windows 桌面快捷方式（.lnk）。

用 ctypes 直接调 Shell COM（IShellLinkW + IPersistFile），不需要 pywin32。
用法：
  python scripts/make_shortcut.py <目标exe> [快捷方式路径] [工作目录] [描述]
默认快捷方式路径为桌面「<目标文件名>.lnk」。
"""
from __future__ import annotations

import ctypes
import os
import sys
import uuid
from ctypes import wintypes

CLSID_SHELL_LINK = "00021401-0000-0000-C000-000000000046"
IID_ISHELL_LINK_W = "000214F9-0000-0000-C000-000000000046"
IID_IPERSIST_FILE = "0000010b-0000-0000-C000-000000000046"

CLSCTX_INPROC_SERVER = 1
COINIT_APARTMENTTHREADED = 0x2


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _guid(text: str) -> GUID:
    u = uuid.UUID(text)
    g = GUID()
    g.Data1, g.Data2, g.Data3 = u.fields[0], u.fields[1], u.fields[2]
    for i, b in enumerate(u.bytes[8:]):
        g.Data4[i] = b
    return g


def _call(obj: ctypes.c_void_p, index: int, restype, *argtypes):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtbl[index])


def make_shortcut(target: str, lnk_path: str, work_dir: str | None = None,
                  description: str = "", icon: str | None = None) -> None:
    ole32 = ctypes.windll.ole32
    hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED)
    com_ready = hr in (0, 1)  # S_OK / S_FALSE

    link = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(
        ctypes.byref(_guid(CLSID_SHELL_LINK)), None, CLSCTX_INPROC_SERVER,
        ctypes.byref(_guid(IID_ISHELL_LINK_W)), ctypes.byref(link))
    if hr != 0 or not link.value:
        raise OSError(f"CoCreateInstance(ShellLink) failed: 0x{hr & 0xFFFFFFFF:08X}")
    try:
        # IShellLinkW vtable：20 SetPath, 7 SetDescription, 9 SetWorkingDirectory, 17 SetIconLocation
        _call(link, 20, ctypes.c_long, wintypes.LPCWSTR, wintypes.DWORD)(link, target, 0)
        if description:
            _call(link, 7, ctypes.c_long, wintypes.LPCWSTR)(link, description)
        if work_dir:
            _call(link, 9, ctypes.c_long, wintypes.LPCWSTR)(link, work_dir)
        if icon:
            _call(link, 17, ctypes.c_long, wintypes.LPCWSTR, ctypes.c_int)(link, icon, 0)

        pf = ctypes.c_void_p()
        hr = _call(link, 0, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)(
            link, ctypes.byref(_guid(IID_IPERSIST_FILE)), ctypes.byref(pf))
        if hr != 0 or not pf.value:
            raise OSError(f"QueryInterface(IPersistFile) failed: 0x{hr & 0xFFFFFFFF:08X}")
        try:
            # IPersistFile vtable：6 Save(pszFileName, fRemember)
            hr = _call(pf, 6, ctypes.c_long, wintypes.LPCWSTR, wintypes.BOOL)(pf, lnk_path, True)
            if hr != 0:
                raise OSError(f"IPersistFile.Save failed: 0x{hr & 0xFFFFFFFF:08X}")
        finally:
            _call(pf, 2, wintypes.ULONG)(pf)  # Release
    finally:
        _call(link, 2, wintypes.ULONG)(link)
        if com_ready:
            ole32.CoUninitialize()


def default_desktop() -> str:
    profile = os.environ.get("USERPROFILE", "")
    for cand in (os.path.join(profile, "OneDrive", "Desktop"), os.path.join(profile, "Desktop")):
        if os.path.isdir(cand):
            return cand
    return os.path.join(os.path.expanduser("~"), "Desktop")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(__doc__)
        return 1
    target = args[0]
    lnk_path = args[1] if len(args) > 1 else os.path.join(
        default_desktop(), os.path.splitext(os.path.basename(target))[0] + ".lnk")
    work_dir = args[2] if len(args) > 2 else os.path.dirname(target)
    description = args[3] if len(args) > 3 else ""
    make_shortcut(target, lnk_path, work_dir, description, icon=target)
    print("已生成快捷方式:", lnk_path, "->", target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
