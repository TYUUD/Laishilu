"""生成来时路图标（assets/laishilu.ico + assets/laishilu.png）。仅打包时使用，运行时不需要 Pillow。"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def make_icon(size: int = 1024) -> Image.Image:
    S = size
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    px = img.load()

    # 竖向三段渐变：夜蓝 -> 暮紫 -> 暖橙
    c0, c1, c2 = (18, 28, 58), (92, 58, 104), (236, 150, 82)
    for y in range(S):
        t = y / (S - 1)
        if t < 0.55:
            col = lerp(c0, c1, t / 0.55)
        else:
            col = lerp(c1, c2, (t - 0.55) / 0.45)
        for x in range(S):
            px[x, y] = col + (255,)

    d = ImageDraw.Draw(img)
    # 远处落日
    sun_r = S * 0.085
    sun_c = (S * 0.70, S * 0.40)
    d.ellipse([sun_c[0] - sun_r, sun_c[1] - sun_r, sun_c[0] + sun_r, sun_c[1] + sun_r],
              fill=(255, 214, 150, 235))

    # 蜿蜒的路：底宽顶窄的透视带
    cx = S * 0.5

    def center(t: float) -> float:
        return cx + S * 0.17 * math.sin(t * math.pi * 1.55) * (1 - 0.15 * t)

    n = 120
    left, right = [], []
    for i in range(n + 1):
        t = i / n
        y = S * (0.99 - 0.80 * t)
        half = S * (0.30 * (1 - t) ** 1.35 + 0.035)
        left.append((center(t) - half, y))
        right.append((center(t) + half, y))
    road = left + right[::-1]
    d.polygon(road, fill=(255, 246, 228, 255))

    # 路中间的分道虚线（由近到远变细）
    for i in range(7):
        t0 = 0.04 + i * 0.125
        t1 = t0 + 0.055
        w0 = S * (0.030 * (1 - t0) + 0.006)
        w1 = S * (0.030 * (1 - t1) + 0.006)
        quad = [
            (center(t0) - w0, S * (0.99 - 0.80 * t0)),
            (center(t0) + w0, S * (0.99 - 0.80 * t0)),
            (center(t1) + w1, S * (0.99 - 0.80 * t1)),
            (center(t1) - w1, S * (0.99 - 0.80 * t1)),
        ]
        d.polygon(quad, fill=(224, 150, 92, 255))

    # 圆角遮罩
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.22), fill=255)
    img.putalpha(mask)
    return img


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    big = make_icon(1024)
    big.resize((256, 256), Image.LANCZOS).save(ASSETS / "laishilu.png")
    big.resize((256, 256), Image.LANCZOS).save(
        ASSETS / "laishilu.ico", format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (24, 24), (16, 16)])
    print("icon written:", ASSETS / "laishilu.ico")


if __name__ == "__main__":
    main()
