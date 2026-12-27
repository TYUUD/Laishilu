"""SQLite 连接、初始化与 meta 辅助。"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = "3"
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(db_path: str | Path) -> sqlite3.Connection:
    """打开连接并设置低 IO、崩溃安全的 PRAGMA。"""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False：Storage 内部用 RLock 串行化；其余模块各开各的短连接
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(db_path: str | Path) -> sqlite3.Connection:
    """建库建表（幂等），返回连接。"""
    conn = connect(db_path)
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    # v2 只缓存每个进程名最后出现的路径，不能用它猜测历史记录的来源。
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for table in ("usage_events", "usage_marks"):
            if not has_exe_path(conn, table):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN exe_path TEXT")
        if int(meta_get(conn, "schema_version", "0")) < int(SCHEMA_VERSION):
            meta_set(conn, "schema_version", SCHEMA_VERSION)
    return conn


def has_exe_path(conn: sqlite3.Connection, table: str) -> bool:
    return any(r[1] == "exe_path" for r in conn.execute(f"PRAGMA table_info({table})"))


def meta_get(conn: sqlite3.Connection, key: str, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def meta_set(conn: sqlite3.Connection, key: str, value) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)),
    )
