"""打包脚本：生成 assets 图标 → PyInstaller 单文件 exe → release zip + SHA256。

用法：
  python build.py            # 打包当前版本
  python build.py --no-zip   # 只生成 exe

依赖：pyinstaller（仅打包时需要）；图标生成需要 pillow（仅首次/改图标时需要）。
生成的 exe 在 dist/来时路.exe，发布包在 release/来时路-v<版本>-win64.zip。
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from laishilu import __version__  # noqa: E402

APP_NAME = "来时路"
DIST = ROOT / "dist"
BUILD = ROOT / "build"
RELEASE = ROOT / "release"
ICON = ROOT / "assets" / "laishilu.ico"

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=({v0}, {v1}, {v2}, 0), prodvers=({v0}, {v1}, {v2}, 0),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('080404b0', [
        StringStruct('CompanyName', '{name}'),
        StringStruct('FileDescription', '{name} - 电脑使用习惯记录与年度总结'),
        StringStruct('FileVersion', '{ver}'),
        StringStruct('InternalName', 'Laishilu'),
        StringStruct('OriginalFilename', '{name}.exe'),
        StringStruct('ProductName', '{name}'),
        StringStruct('ProductVersion', '{ver}')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""


def ensure_icon() -> None:
    if ICON.exists():
        return
    try:
        import PIL  # noqa: F401
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "pillow"])
    subprocess.check_call([sys.executable, str(ROOT / "scripts" / "make_icon.py")])


def build_exe() -> Path:
    ensure_icon()
    parts = [int(x) for x in __version__.split(".")[:3]]
    while len(parts) < 3:
        parts.append(0)
    BUILD.mkdir(parents=True, exist_ok=True)
    version_file = BUILD / "version_info.txt"
    version_file.write_text(
        VERSION_INFO.format(v0=parts[0], v1=parts[1], v2=parts[2], name=APP_NAME, ver=__version__),
        encoding="utf-8")
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--onefile", "--windowed",
        "--name", APP_NAME,
        "--icon", str(ICON),
        "--version-file", str(version_file),
        "--add-data", f"{ROOT / 'laishilu' / 'schema.sql'};laishilu",
        "--add-data", f"{ROOT / 'laishilu' / 'fonts'};laishilu/fonts",
        "--distpath", str(DIST),
        "--workpath", str(BUILD / "work"),
        "--specpath", str(BUILD),
        str(ROOT / "run.py"),
    ]
    subprocess.check_call(cmd)
    exe = DIST / f"{APP_NAME}.exe"
    if not exe.exists():
        raise SystemExit(f"build failed: {exe} not found")
    return exe


def make_release(exe: Path) -> Path:
    RELEASE.mkdir(parents=True, exist_ok=True)
    zip_path = RELEASE / f"{APP_NAME}-v{__version__}-win64.zip"
    readme = ROOT / "README.md"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.write(exe, f"{APP_NAME}-v{__version__}/{APP_NAME}.exe")
        zf.write(readme, f"{APP_NAME}-v{__version__}/README.md")
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    exe_digest = hashlib.sha256(exe.read_bytes()).hexdigest()
    (RELEASE / "SHA256SUMS.txt").write_text(
        f"{digest}  {zip_path.name}\n{exe_digest}  {APP_NAME}.exe\n", encoding="utf-8")
    return zip_path


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    exe = build_exe()
    print(f"exe: {exe}  ({exe.stat().st_size / 1048576:.1f} MB)")
    if "--no-zip" not in argv:
        zp = make_release(exe)
        print(f"release: {zp}  ({zp.stat().st_size / 1048576:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
