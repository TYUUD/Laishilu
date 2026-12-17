"""开机自启：写入 HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run（当前用户，无需管理员）。

命令行：
  python -m laishilu.install            注册开机自启
  python -m laishilu.install --status   查看是否已注册
  python -m laishilu.install --uninstall 取消开机自启
"""
from __future__ import annotations

import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "Laishilu"


def build_command(project_root: str | Path | None = None, python_exe: str | None = None) -> str:
    """生成自启命令行：打包后的 exe 直接指向自己；源码运行优先用 pythonw.exe（无控制台窗口）。"""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent
    run_py = (root / "run.py").resolve()
    if python_exe is None:
        exe = Path(sys.executable)
        pythonw = exe.with_name("pythonw.exe")
        python_exe = str(pythonw if pythonw.exists() else exe)
    return f'"{python_exe}" "{run_py}"'


class Autostart:
    """backend 传 dict 时用于测试；否则读写真实注册表 HKCU Run。"""

    def __init__(self, backend: dict | None = None, value_name: str = VALUE_NAME):
        self.value_name = value_name
        self._fake = backend

    def install(self, command: str) -> None:
        if self._fake is not None:
            self._fake[self.value_name] = command
            return
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, self.value_name, 0, winreg.REG_SZ, command)

    def uninstall(self) -> None:
        if self._fake is not None:
            self._fake.pop(self.value_name, None)
            return
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, self.value_name)
        except FileNotFoundError:
            pass

    def status(self) -> str | None:
        if self._fake is not None:
            return self._fake.get(self.value_name)
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                value, _ = winreg.QueryValueEx(key, self.value_name)
                return str(value)
        except FileNotFoundError:
            return None


def ensure_installed(log=None) -> str | None:
    """打包版启动时调用：若自启未指向当前 exe 则自动注册（只写 HKCU，无需管理员）。"""
    try:
        auto = Autostart()
        cmd = build_command()
        if auto.status() != cmd:
            auto.install(cmd)
            if log is not None:
                log.info("autostart registered: %s", cmd)
        return cmd
    except Exception:  # noqa: BLE001
        if log is not None:
            log.exception("autostart registration failed")
        return None


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(prog="来时路 install", description="注册/取消开机自启（当前用户，无需管理员）")
    parser.add_argument("--uninstall", action="store_true", help="取消开机自启")
    parser.add_argument("--status", action="store_true", help="查看当前自启注册状态")
    parser.add_argument("--project-root", default=None, help="项目根目录（默认自动推断）")
    args = parser.parse_args(argv)
    auto = Autostart()
    if args.status:
        cur = auto.status()
        print(cur if cur else "未注册开机自启")
        return 0
    if args.uninstall:
        auto.uninstall()
        print("已移除开机自启")
        return 0
    cmd = build_command(args.project_root)
    auto.install(cmd)
    print("已注册开机自启：", cmd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
