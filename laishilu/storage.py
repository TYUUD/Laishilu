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
from . import taxonomy as _taxonomy
from .catalog import GENERIC_PROCESS_NAMES, is_generic_process
from .config import CATEGORIES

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

    def read_snapshot(self, fn):
        """在存储锁内一次性读出 (写版本号, 查询结果)：两者取自同一时刻。
        界面用它记录「这份数据对应哪个写版本」，避免查询刚结束、采集线程又写入时把新版本号误记成已读。"""
        with self._lock:
            return int(self.write_seq), fn(self.conn)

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
                     start_ts: int, category: str = "other", game_name: str | None = None,
                     exe_path: str = "") -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO usage_events(app_name, process_name, pid, window_title, start_ts, end_ts, "
                "duration_sec, idle_sec, category, game_name, exe_path) VALUES(?,?,?,?,?,?,0,0,?,?,?)",
                (app_name, process_name, int(pid or 0), window_title, int(start_ts), int(start_ts),
                 category, game_name, exe_path if is_generic_process(process_name) else None))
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

    def game_exe_paths(self) -> list[str]:
        """历史上记录过的游戏 exe 路径（用来识别游戏安装目录，目录内的辅助组件不单独统计）。"""
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT exe_path FROM game_runs WHERE exe_path IS NOT NULL AND exe_path != ''"
            ).fetchall()
        return [str(r["exe_path"]) for r in rows if r["exe_path"]]

    def update_event(self, event_id: int, end_ts: int, duration_sec: int, idle_sec: int = 0) -> None:
        with self._lock:
            self.conn.execute(
                "UPDATE usage_events SET end_ts = ?, duration_sec = ?, idle_sec = ? WHERE id = ?",
                (int(end_ts), max(0, int(duration_sec)), max(0, int(idle_sec)), int(event_id)))
            self.conn.commit()
            self._bump()

    def rebase_event(self, event_id: int, start_ts: int, end_ts: int, duration_sec: int) -> None:
        """系统时间 / 校时偏移跳变时，把进行中的会话整体平移到新时间轴（时长不变）。"""
        with self._lock:
            self.conn.execute(
                "UPDATE usage_events SET start_ts = ?, end_ts = ?, duration_sec = ? WHERE id = ?",
                (int(start_ts), int(end_ts), max(0, int(duration_sec)), int(event_id)))
            self.conn.commit()
            self._bump()

    # ------------------------------------------------------------ usage_marks（挂机 / 后台区间）
    def create_mark(self, app_name: str, process_name: str, pid: int, start_ts: int,
                    kind: str, category: str = "other", game_name: str | None = None,
                    exe_path: str = "") -> int:
        """开始一段「开启但未在使用」的区间（kind: idle / background）。"""
        kind = "idle" if kind == "idle" else "background"
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO usage_marks(app_name, process_name, pid, start_ts, end_ts, kind, category, game_name, exe_path) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (app_name, process_name, int(pid or 0), int(start_ts), int(start_ts), kind,
                 category or "other", game_name, exe_path if is_generic_process(process_name) else None))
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

    def rebase_mark(self, mark_id: int, start_ts: int, end_ts: int) -> None:
        """系统时间 / 校时偏移跳变时，把进行中的挂机 / 后台区间整体平移到新时间轴。"""
        st = int(start_ts)
        with self._lock:
            self.conn.execute(
                "UPDATE usage_marks SET start_ts = ?, end_ts = MAX(?, ?) WHERE id = ?",
                (st, st, int(end_ts), int(mark_id)))
            self.conn.commit()
            self._bump()

    # ------------------------------------------------------------ 重命名 / 重分类（右键卡片）
    def process_names_for_app(self, app_name: str) -> list[str]:
        """返回历史上使用过某个显示名（app_name）的全部进程名（小写）。

        同一软件可能有多个进程名（主程序 + 辅助进程），改名 / 换标签时要一起同步识别名单。
        """
        n = str(app_name or "").strip().lower()
        if not n:
            return []
        with self._lock:
            rows = self.conn.execute(
                "SELECT DISTINCT lower(process_name) FROM usage_events "
                "WHERE lower(app_name) = ? AND TRIM(COALESCE(process_name, '')) != '' "
                "UNION SELECT DISTINCT lower(process_name) FROM usage_marks "
                "WHERE lower(app_name) = ? AND TRIM(COALESCE(process_name, '')) != ''",
                (n, n)).fetchall()
        return [str(r[0]) for r in rows if r and r[0]]

    def reclassify_process(self, process_name: str, new_name: str, is_game: bool,
                           category: str = "other", old_name: str | None = None,
                           exe_path: str = "") -> int:
        """把某个进程的显示名 / 分类改为用户指定的名字，并回填历史记录。

        - 识别为游戏：usage_events / usage_marks 的 app_name、game_name 改为新名字，category='game'；
          game_runs 里该进程的 game_name 同步改名。
        - 识别为软件：usage_events / usage_marks 改为新名字、game_name=NULL、category 为指定分类；
          若该进程以前作为游戏记录过，清掉 game_runs 里的旧游戏运行记录（避免仍出现在游戏榜）。
        - old_name：改名 / 换标签前卡片上的显示名。匹配时除了进程名，还按 `lower(app_name) = old_name`
          匹配同一软件的全部历史记录（同一软件的主程序 / 辅助进程共用显示名，只改标签不换名时也必须一起迁移）。
        返回更新的记录行数；自身进程不允许改名。
        """
        proc = str(process_name or "").strip().lower()
        name = str(new_name or "").strip()
        if not proc or not name or proc in ("来时路.exe", "laishilu.exe"):
            return 0
        cat = "game" if is_game else (category or "other")
        if not is_game and cat == "game":
            cat = "other"
        old = str(old_name or "").strip().lower()
        if is_generic_process(proc):
            if not exe_path:
                return 0
            # 只处理持有同一条路径的记录，包括 game_runs。旧记录不猜测路径。
            where = "lower(process_name) = ? AND replace(exe_path, '/', char(92)) = ? COLLATE NOCASE"
            params = (proc, exe_path.replace("/", chr(92)))
        elif old:
            # 普通应用仍联动其辅助进程，但不能按显示名改动通用进程。
            placeholders = ",".join("?" for _ in GENERIC_PROCESS_NAMES)
            where = (f"(lower(process_name) = ? OR (lower(app_name) = ? AND process_name != '' "
                     f"AND lower(process_name) NOT IN ({placeholders})))")
            params = (proc, old, *GENERIC_PROCESS_NAMES)
        else:
            where, params = "lower(process_name) = ?", (proc,)
        with self._lock, self.conn:
            changed = 0
            for table in ("usage_events", "usage_marks"):
                cur = self.conn.execute(
                    f"UPDATE {table} SET app_name = ?, category = ?, game_name = ? WHERE {where}",
                    (name, cat, name if is_game else None, *params))
                changed += cur.rowcount
            game_where = where.replace("app_name", "game_name")
            if is_game:
                cur = self.conn.execute(
                    f"UPDATE game_runs SET game_name = ? WHERE {game_where}", (name, *params))
                changed += cur.rowcount
            else:
                self.conn.execute(f"DELETE FROM game_runs WHERE {game_where}", params)
            self._bump()
            return changed

    # ------------------------------------------------------------ 内置名单分类回填
    def reclassify_builtin(self, rules: dict[str, str]) -> int:
        """把历史上归在「其他」的内置软件记录改为最新内置分类（只改 category，不改显示名）。

        rules: {进程名小写: 分类 key}。用户自定义过识别名单的进程不应出现在 rules 里。
        只更新 category 仍为空 / 'other' 的行，已有明确分类的历史记录不受影响。
        """
        if not rules:
            return 0
        changed = 0
        with self._lock:
            for proc, cat in rules.items():
                if not proc or not cat or cat == "other":
                    continue
                for table in ("usage_events", "usage_marks"):
                    cur = self.conn.execute(
                        f"UPDATE {table} SET category = ? "
                        "WHERE lower(process_name) = ? AND COALESCE(category, 'other') = 'other'",
                        (cat, proc))
                    changed += cur.rowcount or 0
            if changed:
                self.conn.commit()
                self._bump()
        return changed

    # ------------------------------------------------------------ 自定义标签（重命名弹窗新建）
    def custom_categories(self) -> list[dict]:
        """返回用户新建的标签列表：[{"key","name","color"}]。"""
        with self._lock:
            return _taxonomy.load_custom(self.conn)

    def add_custom_category(self, name: str) -> dict | None:
        """新建一个自定义标签并保存到 meta；已存在同名标签时直接返回已有项（幂等）。"""
        clean = str(name or "").strip()
        if not clean:
            return None
        clean = clean[: _taxonomy.MAX_TAG_NAME_LEN]
        with self._lock:
            for key, label in CATEGORIES.items():
                if label == clean:
                    return {"key": key, "name": label,
                            "color": _taxonomy.CATEGORY_COLORS.get(key, _taxonomy.DEFAULT_TAG_COLOR)}
            items = _taxonomy.load_custom(self.conn)
            for item in items:
                if item["name"] == clean:
                    return item
            used = set(CATEGORIES) | {c["key"] for c in items}
            n = 1
            while f"u{n}" in used:
                n += 1
            item = {
                "key": f"u{n}",
                "name": clean,
                "color": _taxonomy.CUSTOM_TAG_PALETTE[len(items) % len(_taxonomy.CUSTOM_TAG_PALETTE)],
            }
            items.append(item)
            _taxonomy.save_custom(self.conn, items)
            self.conn.commit()
            return item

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

    def rebase_game_run(self, run_id: int, start_ts: int, end_ts: int,
                        running_sec: int, foreground_sec: int) -> None:
        """系统时间 / 校时偏移跳变时，把进行中的游戏运行记录整体平移到新时间轴。"""
        with self._lock:
            self.conn.execute(
                "UPDATE game_runs SET start_ts = ?, end_ts = ?, running_sec = ?, foreground_sec = ? WHERE id = ?",
                (int(start_ts), int(end_ts), max(0, int(running_sec)), max(0, int(foreground_sec)),
                 int(run_id)))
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
