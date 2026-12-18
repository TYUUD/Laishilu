"""storage：事件写入、每日 gzip 备份 + 轮转、年度只读归档快照。

所有写操作都在 RLock 内串行执行；连接 check_same_thread=False，可在采集/调度线程间共享。
"""
from __future__ import annotations

import gzip
import os
import shutil
import sqlite3
import stat
import threading
import time
from datetime import datetime
from pathlib import Path

from . import db as _db

BACKUP_PREFIX = "usage-"
RESET_PREFIX = "usage_reset_"


def reset_archive_path(archive_dir: str | os.PathLike, now: int) -> Path:
    """重置时新存档的文件路径：usage_reset_<时间戳>.db，已存在则加序号，绝不覆盖。"""
    archive_dir = Path(archive_dir)
    stamp = datetime.fromtimestamp(int(now)).strftime("%Y%m%d-%H%M%S")
    target = archive_dir / f"{RESET_PREFIX}{stamp}.db"
    n = 2
    while target.exists():
        target = archive_dir / f"{RESET_PREFIX}{stamp}_{n}.db"
        n += 1
    return target


class Storage:
    def __init__(self, db_path: str | os.PathLike, config=None):
        self.db_path = Path(db_path)
        self.config = config
        self.conn = _db.init_db(self.db_path)
        self._lock = threading.RLock()
        # 写版本号：事件 / 标记 / 游戏运行有写入时递增，主界面用它做廉价变化检测（没变就不查库、不重绘）
        self.write_seq = 0

    def _bump(self) -> None:
        self.write_seq = int(self.write_seq) + 1

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except Exception:  # noqa: BLE001
                pass

    def read(self, fn):
        """在存储锁内对连接执行只读查询（界面线程读取用，避免与采集写入并发）。"""
        with self._lock:
            return fn(self.conn)

    # ------------------------------------------------------------ meta
    def get_meta(self, key: str, default=None):
        with self._lock:
            return _db.meta_get(self.conn, key, default)

    def set_meta(self, key: str, value) -> None:
        with self._lock:
            _db.meta_set(self.conn, key, value)
            self.conn.commit()

    # ------------------------------------------------------------ usage_events
    def create_event(self, app_name: str, process_name: str, pid: int, window_title: str,
                     start_ts: int, category: str = "other", game_name: str | None = None) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO usage_events(app_name, process_name, pid, window_title, start_ts, end_ts, "
                "duration_sec, idle_sec, category, game_name) VALUES(?,?,?,?,?,?,0,0,?,?)",
                (app_name, process_name, int(pid or 0), window_title, int(start_ts), int(start_ts),
                 category, game_name))
            self.conn.commit()
            self._bump()
            return int(cur.lastrowid)

    def update_event_title(self, event_id: int, window_title: str) -> None:
        with self._lock:
            self.conn.execute("UPDATE usage_events SET window_title = ? WHERE id = ?",
                              (window_title, int(event_id)))
            self.conn.commit()

    # ------------------------------------------------------------ app_paths（进程 -> exe 路径，取图标用）
    def set_app_path(self, process_name: str, exe_path: str, updated_at: int | None = None) -> None:
        if not process_name or not exe_path:
            return
        with self._lock:
            self.conn.execute(
                "INSERT INTO app_paths(process_name, exe_path, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(process_name) DO UPDATE SET exe_path = excluded.exe_path, "
                "updated_at = excluded.updated_at",
                (str(process_name), str(exe_path),
                 int(updated_at if updated_at is not None else time.time())))
            self.conn.commit()

    def app_paths(self) -> dict[str, str]:
        """返回 {进程名(小写): exe 路径}。"""
        with self._lock:
            rows = self.conn.execute("SELECT process_name, exe_path FROM app_paths").fetchall()
        return {str(r["process_name"]).lower(): r["exe_path"] for r in rows if r["exe_path"]}

    def known_app_names(self) -> set[str]:
        """历史上进入过前台的软件名集合（后台区间只给用户实际用过的软件记，系统组件 / 驱动服务不记）。"""
        with self._lock:
            rows = self.conn.execute("SELECT DISTINCT app_name FROM usage_events").fetchall()
        return {str(r["app_name"]) for r in rows if r["app_name"]}

    def update_event(self, event_id: int, end_ts: int, duration_sec: int, idle_sec: int = 0) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE usage_events SET end_ts = ?, duration_sec = ?, idle_sec = ? WHERE id = ?",
                (int(end_ts), max(0, int(duration_sec)), max(0, int(idle_sec)), int(event_id)))
            self.conn.commit()
            self._bump()

    # ------------------------------------------------------------ usage_marks（挂机 / 后台区间）
    def create_mark(self, app_name: str, process_name: str, pid: int, start_ts: int,
                    kind: str, category: str = "other", game_name: str | None = None) -> int:
        """开始一段「开启但未在使用」的区间（kind: idle / background）。"""
        kind = "idle" if kind == "idle" else "background"
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO usage_marks(app_name, process_name, pid, start_ts, end_ts, kind, category, game_name) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (app_name, process_name, int(pid or 0), int(start_ts), int(start_ts), kind,
                 category or "other", game_name))
            self.conn.commit()
            self._bump()
            return int(cur.lastrowid)

    def update_mark(self, mark_id: int, end_ts: int) -> None:
        """推进（收尾）一段标记区间的结束时间。"""
        with self._lock:
            self.conn.execute(
                "UPDATE usage_marks SET end_ts = MAX(start_ts, ?) WHERE id = ?",
                (int(end_ts), int(mark_id)))
            self.conn.commit()
            self._bump()

    # ------------------------------------------------------------ game_runs
    def create_game_run(self, process_name: str, pid: int, game_name: str, platform: str,
                        exe_path: str, start_ts: int) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO game_runs(process_name, pid, game_name, platform, exe_path, start_ts, end_ts, "
                "running_sec, foreground_sec) VALUES(?,?,?,?,?,?,?,0,0)",
                (process_name, int(pid or 0), game_name, platform or "", exe_path or "",
                 int(start_ts), int(start_ts)))
            self.conn.commit()
            self._bump()
            return int(cur.lastrowid)

    def update_game_run(self, run_id: int, end_ts: int, running_sec: int, foreground_sec: int) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE game_runs SET end_ts = ?, running_sec = ?, foreground_sec = ? WHERE id = ?",
                (int(end_ts), max(0, int(running_sec)), max(0, int(foreground_sec)), int(run_id)))
            self.conn.commit()
            self._bump()

    # ------------------------------------------------------------ sync_log
    def log_sync(self, ts: int, kind: str, source: str, ok: bool, offset_sec=None, detail: str = "") -> None:
        with self._lock:
            self.conn.execute(
                "INSERT INTO sync_log(ts, kind, source, ok, offset_sec, detail) VALUES(?,?,?,?,?,?)",
                (int(ts), kind, source, 1 if ok else 0, offset_sec, (detail or "")[:500]))
            self.conn.commit()

    # ------------------------------------------------------------ 备份
    def _backup_to(self, dest: Path) -> None:
        """用 SQLite 在线备份 API 复制整库到 dest（单文件、非 WAL）。"""
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        target = sqlite3.connect(str(dest))
        try:
            with self._lock:
                self.conn.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
            target.commit()
        finally:
            target.close()

    def daily_backup(self, now: int | None = None, force: bool = False) -> Path | None:
        """每天最多备份一次；gzip 压缩后按 backup_retention 轮转。返回备份文件路径。"""
        if self.config is not None and not self.config.get("backup_enabled", True):
            return None
        now = int(now if now is not None else time.time())
        day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        use_gzip = bool(self.config.get("backup_gzip", True)) if self.config is not None else True
        retention = int(self.config.get("backup_retention", 14)) if self.config is not None else 14
        retention = max(1, retention)
        backups_dir = Path(self.config.backups_dir) if self.config is not None else self.db_path.parent / "backups"
        backups_dir.mkdir(parents=True, exist_ok=True)
        suffix = ".db.gz" if use_gzip else ".db"
        final = backups_dir / f"{BACKUP_PREFIX}{day}{suffix}"

        with self._lock:
            if not force and self.get_meta("last_backup_date") == day and final.exists():
                return None
            if not final.exists():
                tmp = backups_dir / f".tmp-{BACKUP_PREFIX}{day}.db"
                try:
                    self._backup_to(tmp)
                    if use_gzip:
                        gz_tmp = backups_dir / f".tmp-{final.name}"
                        try:
                            with open(tmp, "rb") as fin, gzip.open(gz_tmp, "wb", compresslevel=6) as fout:
                                shutil.copyfileobj(fin, fout)
                            os.replace(gz_tmp, final)  # 写完再原子替换，避免留下半截备份
                        finally:
                            gz_tmp.unlink(missing_ok=True)
                    else:
                        os.replace(tmp, final)
                finally:
                    tmp.unlink(missing_ok=True)
            _db.meta_set(self.conn, "last_backup_date", day)
            self.conn.commit()
            self._prune_backups(backups_dir, suffix, retention)
            return final

    @staticmethod
    def _prune_backups(backups_dir: Path, suffix: str, retention: int) -> None:
        files = sorted(backups_dir.glob(f"{BACKUP_PREFIX}*{suffix}"), key=lambda p: p.name)
        extra = files[:-retention] if len(files) > retention else []
        for old in extra:
            try:
                old.unlink()
            except OSError:
                pass

    def list_backups(self) -> list[Path]:
        backups_dir = Path(self.config.backups_dir) if self.config is not None else self.db_path.parent / "backups"
        if not backups_dir.exists():
            return []
        files = list(backups_dir.glob(f"{BACKUP_PREFIX}*.db.gz")) + list(backups_dir.glob(f"{BACKUP_PREFIX}*.db"))
        return sorted(files, key=lambda p: p.name)

    # ------------------------------------------------------------ 年度归档
    def annual_archive(self, year: int, archive_dir: str | os.PathLike | None = None,
                       now: int | None = None) -> Path | None:
        """生成 archive/usage_<year>.db 冻结快照并设为只读；已存在则绝不覆盖。"""
        if self.config is not None and not self.config.get("archive_enabled", True):
            return None
        if archive_dir is None:
            archive_dir = self.config.archive_dir if self.config is not None else self.db_path.parent / "archive"
        archive_dir = Path(archive_dir)
        archive_dir.mkdir(parents=True, exist_ok=True)
        target = archive_dir / f"usage_{int(year)}.db"
        with self._lock:
            if target.exists():
                return target  # 已有归档，绝不覆盖
            tmp = archive_dir / f".tmp-usage_{int(year)}.db"
            try:
                self._backup_to(tmp)
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
            try:
                os.chmod(target, stat.S_IREAD)  # 只读
            except OSError:
                pass
            _db.meta_set(self.conn, f"archived_year_{int(year)}", str(target))
            self.conn.commit()
            self.log_sync(int(now if now is not None else time.time()), "archive", str(target), True,
                          None, f"year={int(year)}")
            return target

    # ------------------------------------------------------------ 重置（新存档）
    def next_reset_archive(self, archive_dir=None, now: int | None = None) -> Path:
        """计算下一次重置时新存档的完整路径（不创建文件，用于确认提示里显示）。"""
        now = int(now if now is not None else time.time())
        if archive_dir is None:
            archive_dir = self.config.archive_dir if self.config is not None else self.db_path.parent / "archive"
        return reset_archive_path(archive_dir, now)

    def archive_and_reset(self, archive_dir=None, now: int | None = None) -> Path:
        """把当前记录归档为一份新存档（只读），然后清空当前库，开始一份新的空记录。

        - 旧数据完整保存在 <archive_dir>/usage_reset_<时间戳>.db，绝不覆盖已有文件
        - 当前库清空 usage_events / game_runs / sync_log，保留设置类 meta（开机自启、暂停等）
        - 返回新存档文件路径
        """
        now = int(now if now is not None else time.time())
        if archive_dir is None:
            archive_dir = self.config.archive_dir if self.config is not None else self.db_path.parent / "archive"
        archive_dir = Path(archive_dir)
        archive_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            target = reset_archive_path(archive_dir, now)
            tmp = target.with_name(target.name + ".tmp")
            try:
                self._backup_to(tmp)
                os.replace(tmp, target)
            finally:
                tmp.unlink(missing_ok=True)
            try:
                os.chmod(target, stat.S_IREAD)  # 只读存档
            except OSError:
                pass
            self.conn.execute("DELETE FROM usage_events")
            self.conn.execute("DELETE FROM usage_marks")
            self.conn.execute("DELETE FROM game_runs")
            self.conn.execute("DELETE FROM sync_log")
            self.conn.execute(
                "DELETE FROM meta WHERE key IN ('last_backup_date', 'last_seen_year') "
                "OR key LIKE 'archived_year_%'")
            self.conn.commit()
            _db.meta_set(self.conn, "last_reset_ts", str(now))
            _db.meta_set(self.conn, "last_reset_archive", str(target))
            self.conn.commit()
            try:
                self.conn.execute("VACUUM")
            except sqlite3.Error:
                pass
            self.log_sync(now, "reset", str(target), True, None, "reset: new archive started")
            return target
