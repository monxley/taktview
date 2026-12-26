"""Shared SQLite pragmas for WAL, busy timeout, and periodic checkpoints."""

from __future__ import annotations

import sqlite3
import time


def apply_sqlite_pragmas(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")


def wal_checkpoint(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")


class CheckpointClock:
    """Throttle PASSIVE WAL checkpoints so they do not run on every write."""

    def __init__(self, interval_s: float = 30.0) -> None:
        self.interval_s = interval_s
        self._last = 0.0

    def maybe(self, conn: sqlite3.Connection, now: float | None = None) -> None:
        stamp = time.monotonic() if now is None else now
        if stamp - self._last < self.interval_s:
            return
        wal_checkpoint(conn)
        self._last = stamp
