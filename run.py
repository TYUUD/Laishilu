"""Laishilu 入口（开机自启指向此文件）。

正常启动：pythonw run.py   （无控制台窗口，托盘常驻）
"""
import sys

from laishilu.app import main

if __name__ == "__main__":
    sys.exit(main() or 0)
