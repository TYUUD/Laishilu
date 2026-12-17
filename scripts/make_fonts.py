"""生成内置字体 laishilu/fonts/LaishiluSans-{Regular,Medium,Bold}.otf（仅打包/维护时使用）。

来源（均为 SIL Open Font License 1.1）：
  - Regular：思源黑体 Source Han Sans SC Regular（Adobe）
  - Medium / Bold：Noto Sans SC 可变字体（与思源黑体同源同字形）实例化到 wght=500 / 700
统一改名为 "Laishilu Sans" 避免与系统已装字体冲突；子集化为 GB2312 + 拉丁 + 常用标点/符号（约 8000 字），
体积从约 25MB 降到约 8MB。缺字时 Windows 会回退到系统字体显示。

用法（需要 pip install fonttools）：
  python scripts/make_fonts.py \
      --regular "<字体所在目录>/SourceHanSansSC-Regular-2.otf" \
      --vf "C:/Windows/Fonts/NotoSansSC-VF.ttf"
"""
from __future__ import annotations

import argparse
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "laishilu" / "fonts"
FAMILY = "Laishilu Sans"


def build_charset() -> list[int]:
    chars: set[int] = set()
    for lo, hi in [(0x20, 0x7E), (0xA0, 0xFF), (0x2000, 0x206F), (0x2190, 0x2199),
                   (0x25A0, 0x25FF), (0x3000, 0x303F), (0xFF00, 0xFFEF)]:
        chars.update(range(lo, hi + 1))
    for b1 in range(0xA1, 0xF8):
        for b2 in range(0xA1, 0xFF):
            try:
                chars.add(ord(bytes([b1, b2]).decode("gb2312")))
            except UnicodeDecodeError:
                pass
    chars.update(ord(c) for c in "✓✔✕✖•·—…←→↑↓℃¥×÷≥≤≠")
    return sorted(c for c in chars if c >= 0x20)


def rename_family(font, sub: str, ps: str) -> None:
    name = font["name"]
    for rec in list(name.names):
        if rec.nameID in (1, 16):
            name.setName(FAMILY, rec.nameID, rec.platformID, rec.platEncID, rec.langID)
        elif rec.nameID in (2, 17):
            name.setName(sub, rec.nameID, rec.platformID, rec.platEncID, rec.langID)
        elif rec.nameID == 4:
            name.setName(f"{FAMILY} {sub}" if sub != "Regular" else FAMILY,
                         rec.nameID, rec.platformID, rec.platEncID, rec.langID)
        elif rec.nameID == 6:
            name.setName(ps, rec.nameID, rec.platformID, rec.platEncID, rec.langID)


def subset_font(src: Path, dst: Path, chars_file: Path) -> None:
    subset.main([str(src), f"--output-file={dst}", f"--unicodes-file={chars_file}",
                 "--layout-features=*", "--no-hinting", "--desubroutinize",
                 "--name-IDs=*", "--drop-tables+=DSIG"])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--regular", required=True, help="SourceHanSansSC-Regular.otf 路径")
    ap.add_argument("--vf", required=True, help="NotoSansSC-VF.ttf 路径（用于生成 Medium/Bold）")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "_charset.txt"
    tmp.write_text(",".join(f"U+{c:04X}" for c in build_charset()), encoding="ascii")
    work = out / "_tmp"
    work.mkdir(exist_ok=True)
    try:
        # Regular
        f = TTFont(args.regular)
        rename_family(f, "Regular", "LaishiluSans-Regular")
        src = work / "regular.otf"
        f.save(src)
        subset_font(src, out / "LaishiluSans-Regular.otf", tmp)
        # Medium / Bold
        for wght, sub in ((500, "Medium"), (700, "Bold")):
            vf = TTFont(args.vf)
            inst = instantiateVariableFont(vf, {"wght": wght}, updateFontNames=False)
            rename_family(inst, sub, f"LaishiluSans-{sub}")
            if "OS/2" in inst:
                inst["OS/2"].usWeightClass = wght
            if "head" in inst:
                inst["head"].macStyle = 1 if wght >= 700 else 0
            src = work / f"{sub.lower()}.otf"
            inst.save(src)
            subset_font(src, out / f"LaishiluSans-{sub}.otf", tmp)
        print("fonts written to", out)
    finally:
        for p in list(work.glob("*")):
            p.unlink(missing_ok=True)
        work.rmdir()
        tmp.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
