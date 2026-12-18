"""icons：从 exe 提取软件图标（HICON → GDI+ 位图），并解析进程名对应的 exe 路径。

纯 ctypes（user32 / shell32 / ole32 / gdiplus），无第三方依赖；仅 Windows 可用，非 Windows 下全部安全返回空。

图标来源：直接读取 exe 内嵌的图标资源（PrivateExtractIconsW 取 64×64，失败退回 SHGetFileInfoW 大图标），
再经 GdipCreateBitmapFromHICON 转成保留 alpha 通道的 GDI+ 位图；绘制时按原图形状直接缩放（不裁剪、不加框）。
路径解析顺序：调用方已知路径 → 正在运行的进程 → 注册表 App Paths → 开始菜单 / 桌面快捷方式（.lnk）。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import os
import sys
import threading
import time

from . import gdiplus as _gp

log = logging.getLogger("laishilu.icons")

IS_WINDOWS = sys.platform == "win32"

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)

    class _SHFILEINFO(ctypes.Structure):
        _fields_ = [
            ("hIcon", wt.HICON), ("iIcon", ctypes.c_int), ("dwAttributes", wt.DWORD),
            ("szDisplayName", wt.WCHAR * 260), ("szTypeName", wt.WCHAR * 80),
        ]

    SHGFI_ICON = 0x000000100
    SHGFI_LARGEICON = 0x000000000
    CSIDL_DESKTOPDIRECTORY = 0x0010

    user32.PrivateExtractIconsW.argtypes = [
        wt.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ctypes.POINTER(wt.HICON), ctypes.POINTER(wt.UINT), wt.UINT, wt.UINT,
    ]
    user32.PrivateExtractIconsW.restype = wt.UINT
    user32.DestroyIcon.argtypes = [wt.HICON]
    user32.DestroyIcon.restype = wt.BOOL
    shell32.SHGetFileInfoW.argtypes = [
        wt.LPCWSTR, wt.DWORD, ctypes.POINTER(_SHFILEINFO), wt.UINT, wt.UINT,
    ]
    shell32.SHGetFileInfoW.restype = ctypes.c_size_t
    shell32.SHGetFolderPathW.argtypes = [wt.HWND, ctypes.c_int, wt.HANDLE, wt.DWORD, wt.LPWSTR]
    shell32.SHGetFolderPathW.restype = ctypes.c_long

    # ---- COM：解析 .lnk 快捷方式目标（IShellLinkW + IPersistFile）----
    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    def _guid(d1, d2, d3, d4):
        return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4))

    _CLSID_SHELL_LINK = _guid(0x00021401, 0, 0, (0xC0, 0, 0, 0, 0, 0, 0, 0x46))
    _IID_ISHELL_LINK_W = _guid(0x000214F9, 0, 0, (0xC0, 0, 0, 0, 0, 0, 0, 0x46))
    _IID_IPERSIST_FILE = _guid(0x0000010B, 0, 0, (0xC0, 0, 0, 0, 0, 0, 0, 0x46))
    _COINIT_APARTMENTTHREADED = 0x2
    _CLSCTX_INPROC_SERVER = 0x1

    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wt.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    ole32.CoCreateInstance.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
    ]
    ole32.CoCreateInstance.restype = ctypes.c_long

    def _vtable(ptr):
        """取 COM 对象虚表指针数组。"""
        vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
        return ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))

    class _ShortcutReader:
        """复用一个 ShellLink COM 对象批量读取 .lnk 目标路径。"""

        def __init__(self):
            self._co_ok = False
            self._link = ctypes.c_void_p()
            self._pf = ctypes.c_void_p()
            self._get_path = None
            self._load = None
            self._init()

        def _init(self) -> None:
            try:
                hr = ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
                # S_OK / S_FALSE 都需要配对 CoUninitialize；RPC_E_CHANGED_MODE 表示线程已是别的模型，跳过
                self._co_ok = hr in (0, 1)
            except Exception:  # noqa: BLE001
                self._co_ok = False
            try:
                hr = ole32.CoCreateInstance(
                    ctypes.byref(_CLSID_SHELL_LINK), None, _CLSCTX_INPROC_SERVER,
                    ctypes.byref(_IID_ISHELL_LINK_W), ctypes.byref(self._link))
                if hr != 0 or not self._link:
                    return
                vt = _vtable(self._link)
                qi = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.POINTER(ctypes.c_void_p))(vt[0])
                hr = qi(self._link, ctypes.byref(_IID_IPERSIST_FILE), ctypes.byref(self._pf))
                if hr != 0 or not self._pf:
                    return
                vt_pf = _vtable(self._pf)
                self._load = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.LPCWSTR,
                                                wt.DWORD)(vt_pf[5])
                self._get_path = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.LPWSTR,
                                                    ctypes.c_int, ctypes.c_void_p, wt.DWORD)(vt[3])
            except Exception:  # noqa: BLE001
                log.debug("ShellLink init failed", exc_info=True)

        @property
        def ready(self) -> bool:
            return bool(self._load and self._get_path and self._pf)

        def target(self, lnk_path: str) -> str:
            if not self.ready:
                return ""
            try:
                if self._load(self._pf, lnk_path, 0) != 0:  # STGM_READ = 0
                    return ""
                buf = ctypes.create_unicode_buffer(520)
                if self._get_path(self._link, buf, 520, None, 0) != 0:
                    return ""
                return buf.value
            except Exception:  # noqa: BLE001
                return ""

        def close(self) -> None:
            try:
                if self._pf:
                    vt = _vtable(self._pf)
                    ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(vt[2])(self._pf)
                if self._link:
                    vt = _vtable(self._link)
                    ctypes.WINFUNCTYPE(wt.ULONG, ctypes.c_void_p)(vt[2])(self._link)
            except Exception:  # noqa: BLE001
                pass
            self._pf = ctypes.c_void_p()
            self._link = ctypes.c_void_p()
            if self._co_ok:
                try:
                    ole32.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass
                self._co_ok = False


# ================================================================ 路径解析
_lock = threading.RLock()
_running_cache: dict = {"ts": 0.0, "map": {}}
_registry_cache: dict[str, str] | None = None
_shortcut_cache: dict[str, str] | None = None


def _running_map() -> dict[str, str]:
    """正在运行的进程：进程名(小写) → exe 路径（60 秒缓存）。"""
    now = time.time()
    with _lock:
        if _running_cache["map"] and now - _running_cache["ts"] < 60.0:
            return _running_cache["map"]
    out: dict[str, str] = {}
    try:
        from . import win32
        for _pid, name, path in win32.list_processes():
            if name and path and os.path.isfile(path):
                out.setdefault(name.lower(), path)
    except Exception:  # noqa: BLE001
        log.debug("enumerate processes failed", exc_info=True)
    with _lock:
        _running_cache["ts"] = now
        _running_cache["map"] = out
    return out


def _clean_cmd_path(raw: str) -> str:
    """从注册表命令行值里取出 exe 路径（去掉引号 / 参数）。"""
    s = str(raw or "").strip()
    if not s:
        return ""
    if s.startswith('"'):
        end = s.find('"', 1)
        return s[1:end] if end > 0 else s.strip('"')
    low = s.lower()
    idx = low.find(".exe")
    if idx >= 0:
        return s[: idx + 4]
    return s


def _registry_map() -> dict[str, str]:
    """注册表 App Paths：exe 文件名(小写) → 完整路径（只枚举一次）。"""
    global _registry_cache
    with _lock:
        if _registry_cache is not None:
            return _registry_cache
    out: dict[str, str] = {}
    try:
        import winreg
        subs = (r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths",
                r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths")
        for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            for sub in subs:
                try:
                    with winreg.OpenKey(root, sub) as key:
                        i = 0
                        while True:
                            try:
                                name = winreg.EnumKey(key, i)
                            except OSError:
                                break
                            i += 1
                            try:
                                with winreg.OpenKey(key, name) as sk:
                                    raw = winreg.QueryValueEx(sk, "")[0]
                            except OSError:
                                continue
                            path = _clean_cmd_path(raw)
                            if path and os.path.isdir(path):
                                path = os.path.join(path, name)
                            if path and os.path.isfile(path):
                                out.setdefault(name.lower(), path)
                except OSError:
                    continue
    except Exception:  # noqa: BLE001
        log.debug("read App Paths failed", exc_info=True)
    with _lock:
        _registry_cache = out
    return out


def _shortcut_dirs() -> list[str]:
    dirs: list[str] = []
    appdata = os.environ.get("APPDATA", "")
    programdata = os.environ.get("PROGRAMDATA", "")
    if appdata:
        dirs.append(os.path.join(appdata, r"Microsoft\Windows\Start Menu\Programs"))
    if programdata:
        dirs.append(os.path.join(programdata, r"Microsoft\Windows\Start Menu\Programs"))
    if IS_WINDOWS:
        try:
            buf = ctypes.create_unicode_buffer(260)
            if shell32.SHGetFolderPathW(None, CSIDL_DESKTOPDIRECTORY, None, 0, buf) == 0 and buf.value:
                dirs.append(buf.value)
        except Exception:  # noqa: BLE001
            pass
    return [d for d in dirs if os.path.isdir(d)]


def _shortcut_map() -> dict[str, str]:
    """开始菜单 / 桌面快捷方式：目标 exe 文件名(小写) → 完整路径（只扫描一次）。"""
    global _shortcut_cache
    with _lock:
        if _shortcut_cache is not None:
            return _shortcut_cache
    out: dict[str, str] = {}
    reader = _ShortcutReader() if IS_WINDOWS else None
    try:
        if reader is not None and reader.ready:
            for base in _shortcut_dirs():
                for root, _dirs, files in os.walk(base):
                    for fn in files:
                        if not fn.lower().endswith(".lnk"):
                            continue
                        tgt = reader.target(os.path.join(root, fn))
                        if tgt and tgt.lower().endswith(".exe") and os.path.isfile(tgt):
                            out.setdefault(os.path.basename(tgt).lower(), tgt)
    except Exception:  # noqa: BLE001
        log.debug("scan shortcuts failed", exc_info=True)
    finally:
        if reader is not None:
            reader.close()
    with _lock:
        _shortcut_cache = out
    return out


def resolve_exe(process_name: str, known_path: str = "") -> str:
    """把进程名解析成磁盘上存在的 exe 路径；解析不到返回空字符串。"""
    known = (known_path or "").strip().strip('"')
    if known and os.path.isfile(known):
        return known
    name = (process_name or "").strip().lower()
    if not name:
        return ""
    hit = _running_map().get(name, "")
    if hit:
        return hit
    hit = _registry_map().get(name, "")
    if hit:
        return hit
    return _shortcut_map().get(name, "")


# ================================================================ 图标加载
def _extract_hicon(path: str):
    """从 exe 直接读取内嵌图标资源（优先 64×64，界面按 30px 显示时缩放更清晰）；失败退回系统大图标。"""
    try:
        hicon = wt.HICON()
        icon_id = wt.UINT()
        n = user32.PrivateExtractIconsW(path, 0, 64, 64, ctypes.byref(hicon),
                                        ctypes.byref(icon_id), 1, 0)
        if n and hicon.value:
            return hicon
    except Exception:  # noqa: BLE001
        pass
    try:
        info = _SHFILEINFO()
        res = shell32.SHGetFileInfoW(path, 0, ctypes.byref(info), ctypes.sizeof(info),
                                     SHGFI_ICON | SHGFI_LARGEICON)
        if res and info.hIcon:
            return info.hIcon
    except Exception:  # noqa: BLE001
        pass
    return None


def load_bitmap(exe_path: str):
    """从 exe 路径加载图标，返回 GDI+ 位图句柄（整数指针）；失败返回 None。调用方负责 dispose_bitmap。"""
    if not IS_WINDOWS or not exe_path or not os.path.isfile(exe_path):
        return None
    if not _gp.available():
        return None
    hicon = _extract_hicon(exe_path)
    if not hicon:
        return None
    try:
        return _gp.bitmap_from_hicon(hicon)
    finally:
        try:
            user32.DestroyIcon(hicon)
        except Exception:  # noqa: BLE001
            pass


def dispose_bitmap(bmp) -> None:
    if bmp:
        try:
            _gp.dispose_image(bmp)
        except Exception:  # noqa: BLE001
            pass


def clear_caches() -> None:
    """清空路径缓存（测试 / 重新扫描时用）。"""
    global _registry_cache, _shortcut_cache
    with _lock:
        _running_cache["ts"] = 0.0
        _running_cache["map"] = {}
        _registry_cache = None
        _shortcut_cache = None


if not IS_WINDOWS:  # 非 Windows 占位

    def resolve_exe(process_name: str, known_path: str = "") -> str:  # type: ignore[no-redef]
        return ""

    def load_bitmap(exe_path: str):  # type: ignore[no-redef]
        return None

    def dispose_bitmap(bmp) -> None:  # type: ignore[no-redef]
        return None

    def clear_caches() -> None:  # type: ignore[no-redef]
        return None
