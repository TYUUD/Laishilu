"""fonts：私有加载内置思源黑体（Laishilu Sans，Source Han Sans / Noto Sans SC 子集，SIL OFL 1.1）。

通过 AddFontResourceExW(..., FR_PRIVATE) 只在当前进程内加载，不安装到系统、不需要管理员权限；
找不到内置字体时回退到系统「Microsoft YaHei UI」。
"""
from __future__ import annotations

import ctypes
import logging
import sys
from pathlib import Path

log = logging.getLogger("laishilu.fonts")

FONT_FAMILY = "Laishilu Sans"
FALLBACK_FAMILY = "Microsoft YaHei UI"
FONT_FILES = ("LaishiluSans-Regular.otf", "LaishiluSans-Medium.otf", "LaishiluSans-Bold.otf")
_loaded: str | None = None


def fonts_dir() -> Path:
    here = Path(__file__).resolve().parent / "fonts"
    if here.is_dir():
        return here
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "laishilu" / "fonts"
    return here


def ensure_fonts() -> str:
    """加载内置字体（只做一次），返回可用的字体族名。"""
    global _loaded
    if _loaded is not None:
        return _loaded
    family = FALLBACK_FAMILY
    try:
        if sys.platform == "win32":
            gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
            gdi32.AddFontResourceExW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_void_p]
            gdi32.AddFontResourceExW.restype = ctypes.c_int
            added = 0
            base = fonts_dir()
            for name in FONT_FILES:
                p = base / name
                if p.is_file():
                    if gdi32.AddFontResourceExW(str(p), 0x10, None):  # FR_PRIVATE
                        added += 1
            if added:
                family = FONT_FAMILY
            else:
                log.warning("bundled fonts not found in %s, fallback to %s", base, FALLBACK_FAMILY)
    except Exception:  # noqa: BLE001
        log.exception("load bundled fonts failed")
    _loaded = family
    return family
