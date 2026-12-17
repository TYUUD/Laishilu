"""scheduler：每日备份、跨年归档、年度报告（12/31 预览 + 1/1 完整版 + 错过补生成）。

规则（全部用本地时区）：
  - 12/31 00:00 到期：生成「年度总结_<年>_截至12-30.html」，统计 [1/1 00:00, 12/31 00:00)
  - 次年 1/1 00:05 到期：生成「年度总结_<年>.html」，统计 [1/1 00:00, 次年 1/1 00:00)
  - 跨年首次 tick：为上一个年份生成 archive/usage_<年>.db 冻结快照（已存在则跳过）
  - 任何到期时点错过（关机/睡眠）：下次 tick 自动补生成
  - 报告文件已存在：绝不覆盖（跳过）
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from . import report as _report

log = logging.getLogger("laishilu.scheduler")


def local_ts(year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0) -> int:
    return int(datetime(year, month, day, hour, minute, second).timestamp())


def preview_filename(year: int) -> str:
    return f"年度总结_{year}_截至12-30.html"


def final_filename(year: int) -> str:
    return f"年度总结_{year}.html"


class Scheduler:
    def __init__(self, config, clock, storage, report_module=None):
        self.config = config
        self.clock = clock
        self.storage = storage
        self.report = report_module or _report
        self._last_tick = 0
        self.tick_interval = 15.0

    # ------------------------------------------------------------ 对外
    def tick(self, now: int | None = None, force: bool = False) -> list[str]:
        """执行一次调度检查；返回本次产生的动作列表（用于日志/验收）。"""
        now = int(now if now is not None else self.clock.now())
        if not force and self._last_tick and (now - self._last_tick) < self.tick_interval:
            return []
        self._last_tick = now
        actions: list[str] = []

        # 1) 每日备份
        try:
            backup = self.storage.daily_backup(now)
            if backup:
                actions.append(f"backup:{Path(backup).name}")
        except Exception:  # noqa: BLE001
            log.exception("daily backup failed")

        # 2) 跨年检测 + 归档
        cur_year = datetime.fromtimestamp(now).year
        last_seen = self.storage.get_meta("last_seen_year")
        if last_seen is None:
            self.storage.set_meta("last_seen_year", str(cur_year))
        else:
            last_seen_i = int(float(last_seen))
            if last_seen_i < cur_year:
                for y in range(last_seen_i, cur_year):
                    archive_path = Path(self.config.archive_dir) / f"usage_{y}.db"
                    if not archive_path.exists():
                        try:
                            p = self.storage.annual_archive(y, now=now)
                            if p:
                                actions.append(f"archive:{Path(p).name}")
                        except Exception:  # noqa: BLE001
                            log.exception("annual archive failed for %s", y)
                self.storage.set_meta("last_seen_year", str(cur_year))
                actions.append(f"year_rollover:{last_seen_i}->{cur_year}")

        # 3) 报告：预览 + 完整版 + 补生成
        actions.extend(self._ensure_reports(now, cur_year))
        return actions

    # ------------------------------------------------------------ 内部
    def _data_years(self) -> list[int]:
        try:
            row = self.storage.read(
                lambda conn: conn.execute("SELECT MIN(start_ts), MAX(start_ts) FROM usage_events").fetchone())
        except Exception:  # noqa: BLE001
            return []
        if not row or row[0] is None:
            return []
        y0 = datetime.fromtimestamp(int(row[0])).year
        y1 = datetime.fromtimestamp(int(row[1])).year
        return list(range(y0, y1 + 1))

    def _clock_info(self) -> dict:
        try:
            src = self.storage.get_meta("clock_source") or "local"
            off = float(self.storage.get_meta("clock_offset_sec") or 0.0)
        except Exception:  # noqa: BLE001
            src, off = "local", 0.0
        return {"source": src, "offset_sec": off}

    def _generate(self, year: int, start_ts: int, end_ts: int, path: Path, label: str, now: int) -> Path:
        out = self.report.generate_report(
            self.storage.conn, year, start_ts, end_ts, path, label=label,
            generated_ts=now, clock_info=self._clock_info())
        try:
            self.storage.log_sync(now, "report", Path(out).name, True, None, f"year={year}")
        except Exception:  # noqa: BLE001
            pass
        return out

    def _ensure_reports(self, now: int, cur_year: int) -> list[str]:
        actions: list[str] = []
        years = self._data_years()
        if not years:
            return actions
        reports_dir = Path(self.config.reports_dir)
        for y in range(years[0], cur_year + 1):
            # 预览版：12/31 00:00 到期
            preview_due = local_ts(y, 12, 31, 0, 0)
            preview_path = reports_dir / preview_filename(y)
            if now >= preview_due and not preview_path.exists():
                try:
                    out = self._generate(y, local_ts(y, 1, 1), preview_due, preview_path,
                                         "截至 12-30", now)
                    actions.append(f"report_preview:{Path(out).name}")
                except Exception:  # noqa: BLE001
                    log.exception("preview report failed for %s", y)
            # 完整版：次年 1/1 00:05 到期
            final_due = local_ts(y + 1, 1, 1, 0, 5)
            final_path = reports_dir / final_filename(y)
            if now >= final_due and not final_path.exists():
                try:
                    out = self._generate(y, local_ts(y, 1, 1), local_ts(y + 1, 1, 1), final_path,
                                         "", now)
                    actions.append(f"report_final:{Path(out).name}")
                except Exception:  # noqa: BLE001
                    log.exception("final report failed for %s", y)
        return actions
