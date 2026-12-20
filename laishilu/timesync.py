"""联网校时：NTP 优先 -> HTTPS Date 头兜底 -> 本机时钟。

注意：只校准本工具记账用的时间基准（offset），**不修改 Windows 系统时间**。
所有失败都被吞掉并记录到 sync_log，绝不抛异常、不阻塞启动。
"""
from __future__ import annotations

import email.utils
import datetime as _dt
import socket
import struct
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from . import db as _db
from .config import DEFAULT_CONFIG

NTP_EPOCH_DELTA = 2208988800  # 1900-01-01 -> 1970-01-01 的秒数


@dataclass
class SyncResult:
    ok: bool
    source: str          # "ntp:host" / "https:url" / "local"
    offset_sec: float = 0.0
    detail: str = ""


def ntp_query(server: str, timeout: float = 5.0) -> float:
    """向 NTP 服务器发一次 SNTP 请求，返回 offset = 服务器时间 - 本机时间（秒）。"""
    packet = b"\x1b" + 47 * b"\x00"  # LI=0 VN=3 Mode=3 (client)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        t1 = time.time()
        sock.sendto(packet, (server, 123))
        data, _ = sock.recvfrom(1024)
        t4 = time.time()
    if len(data) < 48:
        raise ValueError("short NTP response")
    mode = data[0] & 0x07
    stratum = data[1]
    if mode not in (4, 5) or stratum == 0 or stratum >= 16:
        raise ValueError(f"bad NTP response mode={mode} stratum={stratum}")
    tx_sec, tx_frac = struct.unpack("!II", data[40:48])
    if tx_sec == 0:
        raise ValueError("empty NTP transmit timestamp")
    server_time = (tx_sec - NTP_EPOCH_DELTA) + tx_frac / 2**32
    # 单次请求的简化估计：假设去程≈回程，服务器时间约在 (t1+t4)/2 时刻
    return server_time + (t4 - t1) / 2.0 - t4


def _https_date_offset(url: str, timeout: float, method: str) -> float:
    req = urllib.request.Request(
        url, method=method,
        headers={"User-Agent": "Laishilu/0.1", "Cache-Control": "no-cache"},
    )
    t1 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        date_hdr = resp.headers.get("Date")
        if method == "GET":
            try:
                resp.read(1)
            except Exception:
                pass
    t4 = time.time()
    if not date_hdr:
        raise ValueError("no Date header")
    dt = email.utils.parsedate_to_datetime(date_hdr)
    if dt is None:
        raise ValueError("bad Date header")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_dt.timezone.utc)
    server_ts = dt.timestamp()
    return server_ts + (t4 - t1) / 2.0 - t4


def https_time_query(url: str, timeout: float = 5.0) -> float:
    """通过 HTTPS 响应的 Date 头取时间（先 HEAD，失败再 GET）。"""
    try:
        return _https_date_offset(url, timeout, "HEAD")
    except Exception:
        return _https_date_offset(url, timeout, "GET")


class TimeSync:
    """维护时钟偏移量；offset = 网络时间 - 本机时间。"""

    def __init__(self, db_path: str | Path | None = None, config=None,
                 local_now=time.time, ntp_servers=None, https_urls=None,
                 timeout: float | None = None, interval_hours: float | None = None,
                 monotonic_now=None):
        self.db_path = Path(db_path) if db_path else None
        self._local_now = local_now
        # 单调时钟只用于计算「真实经过的时长」与睡眠间隔（Windows 上 QPC 包含睡眠时间），
        # 不参与墙上日期时间；系统时间 / 校时 offset 的跳变不会影响它。
        self._monotonic_now = monotonic_now or time.monotonic
        cfg = config
        self.ntp_servers = list(ntp_servers if ntp_servers is not None else (
            cfg.get("ntp_servers") if cfg is not None else DEFAULT_CONFIG["ntp_servers"]))
        self.https_urls = list(https_urls if https_urls is not None else (
            cfg.get("https_time_urls") if cfg is not None else DEFAULT_CONFIG["https_time_urls"]))
        self.timeout = float(timeout if timeout is not None else (
            cfg.get("timesync_timeout_sec") if cfg is not None else DEFAULT_CONFIG["timesync_timeout_sec"]))
        interval = interval_hours if interval_hours is not None else (
            cfg.get("timesync_interval_hours") if cfg is not None else DEFAULT_CONFIG["timesync_interval_hours"])
        self.interval_sec = float(interval) * 3600.0
        self._lock = threading.Lock()
        self._offset = 0.0
        self._source = "local"
        self._last_sync_ts = 0
        self._load()

    # ---- 查询 ----
    @property
    def offset_sec(self) -> float:
        return self._offset

    @property
    def source(self) -> str:
        return self._source

    @property
    def last_sync_ts(self) -> int:
        return self._last_sync_ts

    def now_float(self) -> float:
        return float(self._local_now()) + self._offset

    def now(self) -> int:
        return int(self.now_float())

    def monotonic(self) -> float:
        """单调时钟（秒）：只用于时长计算，不受系统时间 / 校时 offset 影响。"""
        return float(self._monotonic_now())

    def status(self) -> dict:
        return {"source": self._source, "offset_sec": self._offset, "last_sync_ts": self._last_sync_ts}

    # ---- 同步 ----
    def sync(self) -> SyncResult:
        with self._lock:
            errors: list[str] = []
            result: SyncResult | None = None
            for server in self.ntp_servers:
                try:
                    off = ntp_query(server, timeout=self.timeout)
                    result = SyncResult(True, f"ntp:{server}", float(off), "")
                    break
                except Exception as exc:  # noqa: BLE001 - 任何失败都走下一个源
                    errors.append(f"ntp:{server}:{type(exc).__name__}")
            if result is None:
                for url in self.https_urls:
                    try:
                        off = https_time_query(url, timeout=self.timeout)
                        result = SyncResult(True, f"https:{url}", float(off), "")
                        break
                    except Exception as exc:  # noqa: BLE001
                        errors.append(f"https:{url}:{type(exc).__name__}")
            if result is None:
                result = SyncResult(False, "local", 0.0, "; ".join(errors)[:500])
            self._offset = result.offset_sec if result.ok else 0.0
            self._source = result.source
            self._last_sync_ts = int(self._local_now())
            self._persist(result)
            return result

    def maybe_sync(self) -> SyncResult | None:
        """距上次同步不足间隔则跳过；否则执行一次同步。"""
        if self._last_sync_ts and (float(self._local_now()) - self._last_sync_ts) < self.interval_sec:
            return None
        return self.sync()

    # ---- 持久化 ----
    def _persist(self, result: SyncResult) -> None:
        if not self.db_path:
            return
        try:
            conn = _db.connect(self.db_path)
            try:
                _db.meta_set(conn, "clock_offset_sec", f"{self._offset:.6f}")
                _db.meta_set(conn, "clock_source", self._source)
                _db.meta_set(conn, "last_time_sync_ts", str(self._last_sync_ts))
                conn.execute(
                    "INSERT INTO sync_log(ts, kind, source, ok, offset_sec, detail) VALUES(?,?,?,?,?,?)",
                    (int(self._local_now()), "time", result.source, 1 if result.ok else 0,
                     float(result.offset_sec), result.detail[:500]),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:  # noqa: BLE001 - 记录失败不影响校时
            pass

    def _load(self) -> None:
        if not self.db_path or not self.db_path.exists():
            return
        try:
            conn = _db.connect(self.db_path)
            try:
                off = _db.meta_get(conn, "clock_offset_sec")
                src = _db.meta_get(conn, "clock_source")
                last = _db.meta_get(conn, "last_time_sync_ts")
                if off is not None:
                    self._offset = float(off)
                if src:
                    self._source = src
                if last:
                    self._last_sync_ts = int(float(last))
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            pass
