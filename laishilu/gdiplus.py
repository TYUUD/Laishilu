"""gdiplus：GDI+ 平面 API 的最小封装（纯 ctypes，只用 Windows 自带的 gdiplus.dll）。

用于绘制抗锯齿的圆角矩形 / 圆 / 折线等矢量图形——GDI 的 RoundRect/Ellipse 没有抗锯齿，
在缩放或非整数倍 DPI 下会有明显锯齿。文本仍由 GDI 用 ClearType 渲染（清晰锐利）。
所有坐标与尺寸都是物理像素。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import logging
import sys

log = logging.getLogger("laishilu.gdiplus")

IS_WINDOWS = sys.platform == "win32"

_available: bool | None = None

if IS_WINDOWS:
    _gp = ctypes.WinDLL("gdiplus", use_last_error=True)

    _REAL = ctypes.c_float
    _ARGB = wt.DWORD
    _P = ctypes.c_void_p

    class _StartupInput(ctypes.Structure):
        _fields_ = [
            ("GdiplusVersion", wt.UINT), ("DebugEventCallback", ctypes.c_void_p),
            ("SuppressBackgroundThread", wt.BOOL), ("SuppressExternalCodecs", wt.BOOL),
        ]

    class _PointF(ctypes.Structure):
        _fields_ = [("X", _REAL), ("Y", _REAL)]

    _gp.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(_StartupInput), _P]
    _gp.GdiplusStartup.restype = ctypes.c_int
    _gp.GdiplusShutdown.argtypes = [ctypes.c_size_t]
    _gp.GdiplusShutdown.restype = None
    _gp.GdipCreateFromHDC.argtypes = [wt.HDC, ctypes.POINTER(_P)]
    _gp.GdipCreateFromHDC.restype = ctypes.c_int
    _gp.GdipDeleteGraphics.argtypes = [_P]
    _gp.GdipDeleteGraphics.restype = ctypes.c_int
    _gp.GdipSetSmoothingMode.argtypes = [_P, ctypes.c_int]
    _gp.GdipSetSmoothingMode.restype = ctypes.c_int
    _gp.GdipSetPixelOffsetMode.argtypes = [_P, ctypes.c_int]
    _gp.GdipSetPixelOffsetMode.restype = ctypes.c_int
    _gp.GdipCreateSolidFill.argtypes = [_ARGB, ctypes.POINTER(_P)]
    _gp.GdipCreateSolidFill.restype = ctypes.c_int
    _gp.GdipDeleteBrush.argtypes = [_P]
    _gp.GdipDeleteBrush.restype = ctypes.c_int
    _gp.GdipFillRectangle.argtypes = [_P, _P, _REAL, _REAL, _REAL, _REAL]
    _gp.GdipFillRectangle.restype = ctypes.c_int
    _gp.GdipFillEllipse.argtypes = [_P, _P, _REAL, _REAL, _REAL, _REAL]
    _gp.GdipFillEllipse.restype = ctypes.c_int
    _gp.GdipFillPath.argtypes = [_P, _P, _P]
    _gp.GdipFillPath.restype = ctypes.c_int
    _gp.GdipDrawPath.argtypes = [_P, _P, _P]
    _gp.GdipDrawPath.restype = ctypes.c_int
    _gp.GdipDrawRectangle.argtypes = [_P, _P, _REAL, _REAL, _REAL, _REAL]
    _gp.GdipDrawRectangle.restype = ctypes.c_int
    _gp.GdipCreatePath.argtypes = [ctypes.c_int, ctypes.POINTER(_P)]
    _gp.GdipCreatePath.restype = ctypes.c_int
    _gp.GdipDeletePath.argtypes = [_P]
    _gp.GdipDeletePath.restype = ctypes.c_int
    _gp.GdipAddPathArc.argtypes = [_P, _REAL, _REAL, _REAL, _REAL, _REAL, _REAL]
    _gp.GdipAddPathArc.restype = ctypes.c_int
    _gp.GdipClosePathFigure.argtypes = [_P]
    _gp.GdipClosePathFigure.restype = ctypes.c_int
    _gp.GdipCreatePen1.argtypes = [_ARGB, _REAL, ctypes.c_int, ctypes.POINTER(_P)]
    _gp.GdipCreatePen1.restype = ctypes.c_int
    _gp.GdipDeletePen.argtypes = [_P]
    _gp.GdipDeletePen.restype = ctypes.c_int
    _gp.GdipSetPenLineCap197819.argtypes = [_P, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    _gp.GdipSetPenLineCap197819.restype = ctypes.c_int
    _gp.GdipDrawLines.argtypes = [_P, _P, ctypes.POINTER(_PointF), ctypes.c_int]
    _gp.GdipDrawLines.restype = ctypes.c_int
    _gp.GdipFlush.argtypes = [_P, ctypes.c_int]
    _gp.GdipFlush.restype = ctypes.c_int
    _gp.GdipCreateLineBrush.argtypes = [ctypes.POINTER(_PointF), ctypes.POINTER(_PointF),
                                        _ARGB, _ARGB, ctypes.c_int, ctypes.POINTER(_P)]
    _gp.GdipCreateLineBrush.restype = ctypes.c_int
    _gp.GdipSetLineGammaCorrection.argtypes = [_P, wt.BOOL]
    _gp.GdipSetLineGammaCorrection.restype = ctypes.c_int
    # 位图（软件图标）：HICON → GpBitmap，按圆角裁剪 + 高质量插值缩放绘制
    _gp.GdipCreateBitmapFromHICON.argtypes = [wt.HICON, ctypes.POINTER(_P)]
    _gp.GdipCreateBitmapFromHICON.restype = ctypes.c_int
    _gp.GdipDisposeImage.argtypes = [_P]
    _gp.GdipDisposeImage.restype = ctypes.c_int
    _gp.GdipDrawImageRectI.argtypes = [_P, _P, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    _gp.GdipDrawImageRectI.restype = ctypes.c_int
    _gp.GdipSetInterpolationMode.argtypes = [_P, ctypes.c_int]
    _gp.GdipSetInterpolationMode.restype = ctypes.c_int
    _gp.GdipSetClipPath.argtypes = [_P, _P, ctypes.c_int]
    _gp.GdipSetClipPath.restype = ctypes.c_int
    _gp.GdipResetClip.argtypes = [_P]
    _gp.GdipResetClip.restype = ctypes.c_int

    _token: int | None = None

    def _ensure_started() -> bool:
        global _token, _available
        if _token is not None:
            return True
        if _available is False:
            return False
        try:
            si = _StartupInput(1, None, False, False)
            tok = ctypes.c_size_t()
            if _gp.GdiplusStartup(ctypes.byref(tok), ctypes.byref(si), None) != 0:
                _available = False
                return False
            _token = tok.value
            _available = True
            return True
        except Exception:  # noqa: BLE001
            log.exception("GdiplusStartup failed")
            _available = False
            return False

    def available() -> bool:
        """GDI+ 是否可用（Windows 10/11 自带，正常情况下总是可用）。"""
        return bool(_ensure_started())

    def _argb(color) -> int:
        if len(color) >= 4:
            r, g, b, a = color[0], color[1], color[2], color[3]
        else:
            r, g, b = color[0], color[1], color[2]
            a = 255
        return ((int(a) & 0xFF) << 24) | ((int(r) & 0xFF) << 16) | ((int(g) & 0xFF) << 8) | (int(b) & 0xFF)

    def _brush(color):
        b = _P()
        if _gp.GdipCreateSolidFill(_argb(color), ctypes.byref(b)) != 0:
            return None
        return b

    def _pen(color, width: float, round_caps: bool = False):
        p = _P()
        if _gp.GdipCreatePen1(_argb(color), float(max(0.5, width)), 2, ctypes.byref(p)) != 0:  # UnitPixel=2
            return None
        if round_caps:
            _gp.GdipSetPenLineCap197819(p, 2, 2, 0)  # LineCapRound=2, DashCapFlat=0
        return p

    def _begin(dc):
        if not _ensure_started():
            return None
        gfx = _P()
        if _gp.GdipCreateFromHDC(dc, ctypes.byref(gfx)) != 0 or not gfx:
            return None
        _gp.GdipSetSmoothingMode(gfx, 4)      # SmoothingModeAntiAlias
        _gp.GdipSetPixelOffsetMode(gfx, 2)    # PixelOffsetModeHighQuality
        return gfx

    def _round_path(x: float, y: float, w: float, h: float, r: float):
        path = _P()
        if _gp.GdipCreatePath(0, ctypes.byref(path)) != 0 or not path:
            return None
        r = max(0.0, min(r, w / 2.0, h / 2.0))
        d = r * 2.0
        _gp.GdipAddPathArc(path, x, y, d, d, 180.0, 90.0)
        _gp.GdipAddPathArc(path, x + w - d, y, d, d, 270.0, 90.0)
        _gp.GdipAddPathArc(path, x + w - d, y + h - d, d, d, 0.0, 90.0)
        _gp.GdipAddPathArc(path, x, y + h - d, d, d, 90.0, 90.0)
        _gp.GdipClosePathFigure(path)
        return path

    def _line_brush(x1: float, y1: float, x2: float, y2: float, c1, c2):
        p1 = _PointF(float(x1), float(y1))
        p2 = _PointF(float(x2), float(y2))
        b = _P()
        if _gp.GdipCreateLineBrush(ctypes.byref(p1), ctypes.byref(p2), _argb(c1), _argb(c2),
                                   0, ctypes.byref(b)) != 0 or not b:
            return None
        try:
            _gp.GdipSetLineGammaCorrection(b, True)
        except Exception:  # noqa: BLE001
            pass
        return b

    def _stroke_path(gfx, path, outline, outline_w: float) -> None:
        if outline is None or outline_w <= 0:
            return
        pen = _pen(outline, outline_w)
        if pen is not None:
            _gp.GdipDrawPath(gfx, pen, path)
            _gp.GdipDeletePen(pen)

    def fill_round_rect_grad(dc, x: float, y: float, w: float, h: float, r: float,
                             c1, c2, x1: float, y1: float, x2: float, y2: float,
                             outline=None, outline_w: float = 0.0) -> bool:
        """抗锯齿圆角矩形（线性渐变填充，渐变方向由 (x1,y1)->(x2,y2) 给出，物理像素）。"""
        if w <= 0 or h <= 0:
            return False
        gfx = _begin(dc)
        if gfx is None:
            return False
        try:
            brush = _line_brush(x1, y1, x2, y2, c1, c2)
            if brush is None:
                return False
            path = _round_path(x, y, w, h, r) if r > 0.01 else None
            if path is not None:
                _gp.GdipFillPath(gfx, brush, path)
            else:
                _gp.GdipFillRectangle(gfx, brush, x, y, w, h)
            _gp.GdipDeleteBrush(brush)
            _stroke_path(gfx, path, outline, outline_w)
            if path is not None:
                _gp.GdipDeletePath(path)
            _gp.GdipFlush(gfx, 1)
            return True
        finally:
            _gp.GdipDeleteGraphics(gfx)

    def fill_round_rect(dc, x: float, y: float, w: float, h: float, r: float, color,
                        outline=None, outline_w: float = 1.0) -> bool:
        """抗锯齿圆角矩形（r=0 时为直角矩形），可选描边（描边画在矩形内侧）。"""
        if w <= 0 or h <= 0:
            return False
        gfx = _begin(dc)
        if gfx is None:
            return False
        try:
            brush = _brush(color)
            if brush is not None:
                if r > 0.01:
                    path = _round_path(x, y, w, h, r)
                    if path is not None:
                        _gp.GdipFillPath(gfx, brush, path)
                        _gp.GdipDeletePath(path)
                else:
                    _gp.GdipFillRectangle(gfx, brush, x, y, w, h)
                _gp.GdipDeleteBrush(brush)
            if outline is not None and outline_w > 0:
                pen = _pen(outline, outline_w)
                if pen is not None:
                    inset = outline_w / 2.0
                    iw, ih = max(0.0, w - outline_w), max(0.0, h - outline_w)
                    if r > 0.01:
                        path = _round_path(x + inset, y + inset, iw, ih, max(0.0, r - inset))
                        if path is not None:
                            _gp.GdipDrawPath(gfx, pen, path)
                            _gp.GdipDeletePath(path)
                    else:
                        _gp.GdipDrawRectangle(gfx, pen, x + inset, y + inset, iw, ih)
                    _gp.GdipDeletePen(pen)
            _gp.GdipFlush(gfx, 1)  # FlushIntentionSync
            return True
        finally:
            _gp.GdipDeleteGraphics(gfx)

    def fill_ellipse(dc, x: float, y: float, w: float, h: float, color) -> bool:
        if w <= 0 or h <= 0:
            return False
        gfx = _begin(dc)
        if gfx is None:
            return False
        try:
            brush = _brush(color)
            if brush is None:
                return False
            _gp.GdipFillEllipse(gfx, brush, x, y, w, h)
            _gp.GdipDeleteBrush(brush)
            _gp.GdipFlush(gfx, 1)
            return True
        finally:
            _gp.GdipDeleteGraphics(gfx)

    def stroke_polyline(dc, points, color, width: float, round_caps: bool = True) -> bool:
        """抗锯齿折线（用于勾选标记等）。points 为物理像素坐标序列。"""
        if len(points) < 2:
            return False
        gfx = _begin(dc)
        if gfx is None:
            return False
        try:
            pen = _pen(color, width, round_caps=round_caps)
            if pen is None:
                return False
            arr = (_PointF * len(points))(*[_PointF(float(px), float(py)) for px, py in points])
            _gp.GdipDrawLines(gfx, pen, arr, len(points))
            _gp.GdipDeletePen(pen)
            _gp.GdipFlush(gfx, 1)
            return True
        finally:
            _gp.GdipDeleteGraphics(gfx)

    def bitmap_from_hicon(hicon):
        """把 HICON 转成保留 alpha 通道的 GDI+ 位图；失败返回 None。调用方用 dispose_image 释放。"""
        if not hicon or not _ensure_started():
            return None
        bmp = _P()
        if _gp.GdipCreateBitmapFromHICON(hicon, ctypes.byref(bmp)) != 0 or not bmp:
            return None
        return bmp.value

    def dispose_image(bmp) -> None:
        if bmp and _ensure_started():
            _gp.GdipDisposeImage(_P(bmp))

    def draw_bitmap_round(dc, bmp, x: float, y: float, w: float, h: float, radius: float = 0.0,
                          border=None, border_w: float = 1.0) -> bool:
        """把 GDI+ 位图缩放到 (x, y, w, h)（物理像素）；radius>0 时按圆角裁剪并可选描边。"""
        if not bmp or w <= 0 or h <= 0:
            return False
        gfx = _begin(dc)
        if gfx is None:
            return False
        path = None
        try:
            _gp.GdipSetInterpolationMode(gfx, 7)  # HighQualityBicubic
            if radius > 0.01:
                path = _round_path(x, y, w, h, radius)
                if path is not None:
                    _gp.GdipSetClipPath(gfx, path, 0)  # CombineModeReplace
            rc = _gp.GdipDrawImageRectI(gfx, _P(bmp), int(round(x)), int(round(y)),
                                        int(round(w)), int(round(h)))
            if path is not None:
                _gp.GdipResetClip(gfx)
            if border is not None and border_w > 0 and path is not None:
                pen = _pen(border, border_w)
                if pen is not None:
                    _gp.GdipDrawPath(gfx, pen, path)
                    _gp.GdipDeletePen(pen)
            _gp.GdipFlush(gfx, 1)
            return rc == 0
        finally:
            if path is not None:
                _gp.GdipDeletePath(path)
            _gp.GdipDeleteGraphics(gfx)

else:  # 非 Windows 占位

    def available() -> bool:  # type: ignore[no-redef]
        return False

    def bitmap_from_hicon(hicon):  # type: ignore[no-redef]
        return None

    def dispose_image(bmp) -> None:  # type: ignore[no-redef]
        return None

    def draw_bitmap_round(dc, bmp, x, y, w, h, radius=0.0, border=None, border_w=1.0) -> bool:  # type: ignore[no-redef]
        return False

    def fill_round_rect(dc, x, y, w, h, r, color, outline=None, outline_w=1.0) -> bool:  # type: ignore[no-redef]
        return False

    def fill_round_rect_grad(dc, x, y, w, h, r, c1, c2, x1, y1, x2, y2,  # type: ignore[no-redef]
                             outline=None, outline_w=0.0) -> bool:
        return False

    def fill_ellipse(dc, x, y, w, h, color) -> bool:  # type: ignore[no-redef]
        return False

    def stroke_polyline(dc, points, color, width, round_caps=True) -> bool:  # type: ignore[no-redef]
        return False
