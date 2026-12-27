"""配置与路径管理。

配置保存在数据目录下的 config.json，缺失的键自动使用默认值。
数据目录优先级：显式参数 > 环境变量 LAISHILU_DATA_DIR > exe 同级 data 目录（便携模式）
> %LOCALAPPDATA%\\Laishilu。
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

APP_NAME = "Laishilu"

# 分类：key 入库，value 用于报告展示
CATEGORIES = {
    "work": "生产力",
    "study": "学习",
    "browsing": "浏览",
    "communication": "通讯",
    "entertainment": "影音娱乐",
    "game": "游戏",
    "other": "其他",
}

DEFAULT_CONFIG = {
    # ---- 采集 ----
    "poll_interval_sec": 5,
    "flush_interval_sec": 30,
    "idle_threshold_sec": 300,
    "game_scan_enabled": True,
    "game_scan_interval_sec": 10,
    "track_explorer_windows": True,
    "explorer_app_name": "文件资源管理器",
    "max_window_title_len": 200,
    # 系统壳组件/输入法/锁屏等，一律不统计
    "exclude_processes": [
        "searchhost.exe",
        "searchapp.exe",
        "startmenuexperiencehost.exe",
        "shellexperiencehost.exe",
        "textinputhost.exe",
        "lockapp.exe",
        "applicationframehost.exe",
        "dwm.exe",
        "sihost.exe",
        "ctfmon.exe",
        "taskhostw.exe",
        "runtimebroker.exe",
        "cortana.exe",
        "useroobebroker.exe",
        "widgets.exe",
        "widgetservice.exe",
        "securityhealthsystray.exe",
    ],
    # C:\Windows\ 下默认排除，这里列出的“用户主动打开的系统工具”放行
    "allowed_system_tools": [
        "notepad.exe",
        "calc.exe",
        "calculator.exe",
        "mspaint.exe",
        "cmd.exe",
        "powershell.exe",
        "pwsh.exe",
        "windowsterminal.exe",
        "wt.exe",
        "explorer.exe",
        "write.exe",
        "charmap.exe",
        "snippingtool.exe",
        "screensketch.exe",
        "taskmgr.exe",
        "control.exe",
        "regedit.exe",
    ],
    "system_path_prefixes": ["c:\\windows\\"],
    "extra_exclude_path_contains": [],
    # ---- 校时 ----
    "timesync_interval_hours": 24,
    "timesync_timeout_sec": 5,
    # 后台线程检查“是否到期”的频率；等待可被 shutdown 立即中断
    "sync_check_interval_sec": 300,
    "ntp_servers": ["ntp.aliyun.com", "time.windows.com", "pool.ntp.org"],
    "https_time_urls": ["https://www.baidu.com", "https://www.qq.com"],
    # ---- 存储 ----
    "backup_enabled": True,
    "backup_retention": 14,
    "backup_gzip": True,
    "archive_enabled": True,
    # 自定义存档目录（空 = 数据目录下的 archive；可在「设置…」里更改）
    "archive_dir": "",
    # ---- 识别库 ----
    "catalog_sync_interval_days": 30,
    "catalog_url": "",
    "lookup_url": "",
    "catalog_timeout_sec": 10,
    # ---- 界面 ----
    # 字体大小档位：small（小）/ medium（中，默认）/ large（大）；可在设置页里调整
    "ui_font_size": "medium",
    # ---- 报告/日志 ----
    "log_level": "INFO",
    "log_max_bytes": 1048576,
    "log_backup_count": 5,
}


LEGACY_APP_NAME = "UsageTracker"  # v0.1 之前的内部代号，首次运行时自动迁移旧数据


def portable_data_dir() -> Path | None:
    """便携模式：打包成 exe 运行时，若 exe 同级存在 data 目录，就用它存数据。"""
    if not getattr(sys, "frozen", False):
        return None
    try:
        cand = Path(sys.executable).resolve().parent / "data"
    except OSError:
        return None
    return cand if cand.is_dir() else None


def default_data_dir() -> Path:
    env = os.environ.get("LAISHILU_DATA_DIR")
    if env:
        return Path(env).expanduser()
    portable = portable_data_dir()
    if portable is not None:
        return portable
    base = os.environ.get("LOCALAPPDATA")
    if base:
        new_dir = Path(base) / APP_NAME
        old_dir = Path(base) / LEGACY_APP_NAME
        if not new_dir.exists() and old_dir.is_dir():
            try:  # 从旧代号目录复制一份，原目录保留不动
                import shutil
                shutil.copytree(old_dir, new_dir)
            except OSError:
                pass
        return new_dir
    return Path.home() / ".laishilu"


class Config:
    """加载/保存配置，并提供数据目录内各子路径。"""

    def __init__(self, data_dir: str | os.PathLike | None = None, load: bool = True):
        self.data_dir = Path(data_dir).expanduser() if data_dir else default_data_dir()
        self.path = self.data_dir / "config.json"
        self.values = copy.deepcopy(DEFAULT_CONFIG)
        if load:
            if self.path.exists():
                try:
                    user = json.loads(self.path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    user = {}
                if isinstance(user, dict):
                    self.values.update(user)
            else:
                self.save()
            self.ensure_dirs()

    # ---- 目录 ----
    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.archive_dir, self.reports_dir, self.backups_dir, self.logs_dir):
            try:
                d.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass

    @property
    def archive_dir(self) -> Path:
        """存档目录：默认 <数据目录>/archive；可在设置里改成任意自定义文件夹。"""
        custom = str(self.values.get("archive_dir") or "").strip()
        if custom:
            return Path(custom).expanduser()
        return self.data_dir / "archive"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "usage.db"

    @property
    def games_path(self) -> Path:
        return self.data_dir / "games.json"

    # ---- 读写 ----
    def get(self, key: str, default=None):
        if key in self.values:
            return self.values[key]
        if key in DEFAULT_CONFIG:
            return DEFAULT_CONFIG[key]
        return default

    def set(self, key: str, value) -> None:
        self.values[key] = value

    def save(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.values, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
