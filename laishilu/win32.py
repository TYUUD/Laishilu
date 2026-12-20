"""Win32 API 封装（ctypes，无第三方依赖）。仅 Windows 可用。

提供：前台窗口信息、空闲秒数、锁屏判断、进程列表、exe 版本信息。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
import time
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"


@dataclass
class ForegroundInfo:
    pid: int = 0
    process_name: str = ""
    exe_path: str = ""
    window_title: str = ""
    class_name: str = ""


if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    version = ctypes.WinDLL("version", use_last_error=True)

    WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    DESKTOP_READOBJECTS = 0x0001

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wt.HWND
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
    user32.GetLastInputInfo.restype = wt.BOOL
    user32.OpenInputDesktop.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    user32.OpenInputDesktop.restype = wt.HANDLE
    user32.CloseDesktop.argtypes = [wt.HANDLE]
    user32.CloseDesktop.restype = wt.BOOL
    user32.EnumChildWindows.argtypes = [wt.HWND, WNDENUMPROC, wt.LPARAM]
    user32.EnumChildWindows.restype = wt.BOOL
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
    user32.EnumWindows.restype = wt.BOOL

    kernel32.GetTickCount.argtypes = []
    kernel32.GetTickCount.restype = wt.DWORD
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    kernel32.QueryFullProcessImageNameW.restype = wt.BOOL
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL

    psapi.EnumProcesses.argtypes = [ctypes.POINTER(wt.DWORD), wt.DWORD, ctypes.POINTER(wt.DWORD)]
    psapi.EnumProcesses.restype = wt.BOOL

    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
    kernel32.CreateMutexW.restype = wt.HANDLE

    version.GetFileVersionInfoSizeW.argtypes = [wt.LPCWSTR, ctypes.POINTER(wt.DWORD)]
    version.GetFileVersionInfoSizeW.restype = wt.DWORD
    version.GetFileVersionInfoW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p]
    version.GetFileVersionInfoW.restype = wt.BOOL
    version.VerQueryValueW.argtypes = [ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wt.UINT)]
    version.VerQueryValueW.restype = wt.BOOL

    # ---- 缓存 ----
    _proc_cache: dict[int, tuple[str, str]] = {}
    _proc_cache_ts = 0.0
    _ver_cache: dict[str, dict] = {}

    def acquire_single_instance(name: str):
        """创建命名互斥体；已有实例在运行则返回 None。成功返回句柄（需保持存活）。"""
        handle = kernel32.CreateMutexW(None, False, name)
        if not handle:
            return None
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            return None
        return handle

    def get_tick_count() -> int:
        return int(kernel32.GetTickCount())

    def get_idle_seconds() -> float:
        """距最后一次键盘/鼠标输入的秒数（GetLastInputInfo）；API 失败时抛异常，不伪装成 0。"""
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            raise OSError(f"GetLastInputInfo failed (winerror={ctypes.get_last_error()})")
        elapsed_ms = (get_tick_count() - int(lii.dwTime)) & 0xFFFFFFFF
        return elapsed_ms / 1000.0

    def is_session_locked() -> bool:
        """工作站被锁定时，OpenInputDesktop 会失败（安全桌面）。"""
        hdesk = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if not hdesk:
            return True
        user32.CloseDesktop(hdesk)
        return False

    def get_window_title(hwnd) -> str:
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(n + 2)
        user32.GetWindowTextW(hwnd, buf, n + 2)
        return buf.value

    def get_class_name(hwnd) -> str:
        buf = ctypes.create_unicode_buffer(256)
        n = user32.GetClassNameW(hwnd, buf, 256)
        return buf.value[:n] if n else ""

    def _query_process_path(pid: int) -> str:
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        try:
            size = wt.DWORD(32768)
            buf = ctypes.create_unicode_buffer(32768)
            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return buf.value
            return ""
        finally:
            kernel32.CloseHandle(handle)

    def get_process_info(pid: int) -> tuple[str, str]:
        """返回 (进程名, exe 完整路径)；拿不到返回 ("", "")。带 60 秒缓存。"""
        global _proc_cache_ts
        now = time.time()
        if now - _proc_cache_ts > 60.0:
            _proc_cache.clear()
            _proc_cache_ts = now
        if pid in _proc_cache:
            return _proc_cache[pid]
        path = _query_process_path(pid) if pid else ""
        name = os.path.basename(path) if path else ""
        info = (name, path)
        if pid:
            _proc_cache[pid] = info
        return info

    def _find_uwp_child_pid(hwnd, host_pid: int) -> int | None:
        """ApplicationFrameHost 托管的 UWP 应用：找到真正干活的子窗口进程。"""
        found: list[int] = []

        def _cb(child_hwnd, _lparam):
            pid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(child_hwnd, ctypes.byref(pid))
            if pid.value and pid.value != host_pid:
                found.append(int(pid.value))
                return False
            return True

        try:
            user32.EnumChildWindows(hwnd, WNDENUMPROC(_cb), 0)
        except Exception:  # noqa: BLE001
            return None
        return found[0] if found else None

    def get_foreground_info() -> ForegroundInfo:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ForegroundInfo()
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        pid_i = int(pid.value)
        title = get_window_title(hwnd)
        cls = get_class_name(hwnd)
        name, path = get_process_info(pid_i)
        if name.lower() == "applicationframehost.exe":
            child = _find_uwp_child_pid(hwnd, pid_i)
            if child:
                cname, cpath = get_process_info(child)
                if cname:
                    pid_i, name, path = child, cname, cpath
        return ForegroundInfo(pid=pid_i, process_name=name, exe_path=path, window_title=title, class_name=cls)

    def list_processes() -> list[tuple[int, str, str]]:
        """枚举当前所有进程 (pid, 进程名, exe 路径)。"""
        max_count = 4096
        arr = (wt.DWORD * max_count)()
        needed = wt.DWORD(0)
        if not psapi.EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(needed)):
            return []
        count = needed.value // ctypes.sizeof(wt.DWORD)
        out: list[tuple[int, str, str]] = []
        for i in range(min(count, max_count)):
            pid = int(arr[i])
            if not pid:
                continue
            name, path = get_process_info(pid)
            if name:
                out.append((pid, name, path))
        return out

    def visible_window_pids() -> set[int]:
        """拥有可见顶层窗口（且带标题）的进程 PID 集合：有窗口的软件用户看得见、认得。"""
        pids: set[int] = set()

        def _cb(hwnd, _lparam):
            try:
                if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
                    pid = wt.DWORD(0)
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value:
                        pids.add(int(pid.value))
            except Exception:  # noqa: BLE001
                pass
            return True

        try:
            user32.EnumWindows(WNDENUMPROC(_cb), 0)
        except Exception:  # noqa: BLE001
            pass
        return pids

    def _ver_query(buf, sub: str) -> tuple[int, int] | None:
        ptr = ctypes.c_void_p()
        ln = wt.UINT(0)
        if not version.VerQueryValueW(buf, sub, ctypes.byref(ptr), ctypes.byref(ln)) or not ptr.value or not ln.value:
            return None
        return int(ptr.value), int(ln.value)

    def get_file_version_strings(path: str) -> dict:
        """读取 exe 版本资源里的 FileDescription / ProductName / CompanyName。"""
        if not path:
            return {}
        low = path.lower()
        if low in _ver_cache:
            return _ver_cache[low]
        result: dict = {}
        if not os.path.isfile(path):
            _ver_cache[low] = result
            return result
        try:
            handle = wt.DWORD(0)
            size = version.GetFileVersionInfoSizeW(path, ctypes.byref(handle))
            if not size:
                _ver_cache[low] = result
                return result
            buf = ctypes.create_string_buffer(size)
            if not version.GetFileVersionInfoW(path, 0, size, buf):
                _ver_cache[low] = result
                return result
            langs: list[tuple[int, int]] = []
            tv = _ver_query(buf, "\\VarFileInfo\\Translation")
            if tv:
                ptr, ln = tv
                count = ln // 4
                words = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_uint16 * (count * 2))).contents
                for i in range(count):
                    langs.append((int(words[i * 2]), int(words[i * 2 + 1])))
            if not langs:
                langs = [(0x0409, 0x04B0), (0x0804, 0x04B0)]
            for lang, cp in langs[:4]:
                prefix = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\"
                for key in ("FileDescription", "ProductName", "CompanyName"):
                    q = _ver_query(buf, prefix + key)
                    if not q:
                        continue
                    ptr, ln = q
                    val = ctypes.wstring_at(ptr, ln).split("\x00", 1)[0].strip()
                    if val and key not in result:
                        result[key] = val
                if "FileDescription" in result:
                    break
        except Exception:  # noqa: BLE001
            pass
        _ver_cache[low] = result
        return result

else:  # 非 Windows：仅保证模块可导入，调用会报错

    def _not_windows(*_args, **_kwargs):
        raise RuntimeError("来时路 仅支持 Windows")

    get_tick_count = get_idle_seconds = is_session_locked = _not_windows
    acquire_single_instance = _not_windows
    get_window_title = get_class_name = get_process_info = _not_windows
    get_foreground_info = list_processes = get_file_version_strings = visible_window_pids = _not_windows
