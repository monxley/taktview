"""SQLite index and audit log for optional recordings."""

from __future__ import annotations

import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from taktview.sqliteutil import apply_sqlite_pragmas

SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id TEXT NOT NULL,
    camera_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    start_utc TEXT NOT NULL,
    end_utc TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    codec TEXT NOT NULL,
    compressed INTEGER NOT NULL,
    encrypted INTEGER NOT NULL,
    trigger_event_id INTEGER,
    filename TEXT NOT NULL,
    deleted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_recordings_station ON recordings(station_id);
CREATE INDEX IF NOT EXISTS idx_recordings_start ON recordings(start_utc);
CREATE TABLE IF NOT EXISTS recording_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    recording_id INTEGER,
    detail TEXT NOT NULL DEFAULT ''
);
"""


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class RecordingStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        apply_sqlite_pragmas(self._conn)
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def insert(self, row: dict[str, Any]) -> int:
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO recordings (
                    station_id, camera_id, mode, start_utc, end_utc, size_bytes,
                    codec, compressed, encrypted, trigger_event_id, filename, deleted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    row["station_id"],
                    row["camera_id"],
                    row["mode"],
                    row["start_utc"],
                    row["end_utc"],
                    int(row["size_bytes"]),
                    row["codec"],
                    1 if row["compressed"] else 0,
                    1 if row["encrypted"] else 0,
                    row.get("trigger_event_id"),
                    row["filename"],
                ),
            )
            self._conn.commit()
            return int(cursor.lastrowid or 0)

    def get(self, recording_id: int, *, include_deleted: bool = False) -> dict[str, Any] | None:
        with self._lock:
            sql = "SELECT * FROM recordings WHERE id = ?"
            if not include_deleted:
                sql += " AND deleted_at IS NULL"
            found = self._conn.execute(sql, (recording_id,)).fetchone()
            return _row(found) if found is not None else None

    def list_page(
        self,
        *,
        station_id: str | None = None,
        mode: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> dict[str, Any]:
        page = max(1, page)
        page_size = max(1, min(page_size, 200))
        clauses = ["deleted_at IS NULL"]
        args: list[Any] = []
        if station_id:
            clauses.append("station_id = ?")
            args.append(station_id)
        if mode:
            clauses.append("mode = ?")
            args.append(mode)
        if date_from:
            clauses.append("start_utc >= ?")
            args.append(date_from)
        if date_to:
            clauses.append("start_utc <= ?")
            args.append(date_to)
        where = " AND ".join(clauses)
        with self._lock:
            total = self._conn.execute(
                f"SELECT COUNT(*) FROM recordings WHERE {where}", args
            ).fetchone()[0]
            rows = self._conn.execute(
                f"""
                SELECT * FROM recordings WHERE {where}
                ORDER BY start_utc DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                [*args, page_size, (page - 1) * page_size],
            ).fetchall()
        return {
            "items": [_row(row) for row in rows],
            "page": page,
            "page_size": page_size,
            "total": int(total),
        }

    def active_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM recordings WHERE deleted_at IS NULL ORDER BY start_utc ASC, id ASC"
            ).fetchall()
            return [_row(row) for row in rows]

    def mark_deleted(self, recording_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM recordings WHERE id = ? AND deleted_at IS NULL",
                (recording_id,),
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE recordings SET deleted_at = ? WHERE id = ?",
                (utc_now_iso(), recording_id),
            )
            self._conn.commit()
            return _row(row)

    def totals(self) -> dict[str, int]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS count, COALESCE(SUM(size_bytes), 0) AS bytes
                FROM recordings WHERE deleted_at IS NULL
                """
            ).fetchone()
            return {"count": int(row["count"]), "bytes": int(row["bytes"])}

    def audit(
        self,
        action: str,
        *,
        actor: str = "system",
        recording_id: int | None = None,
        detail: str = "",
    ) -> None:
        lowered = detail.lower()
        if "password" in lowered or "token" in lowered or "key=" in lowered:
            detail = "[redacted]"
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO recording_audit (timestamp, actor, action, recording_id, detail)
                VALUES (?, ?, ?, ?, ?)
                """,
                (utc_now_iso(), actor, action, recording_id, detail),
            )
            self._conn.commit()

    def recent_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT timestamp, actor, action, recording_id, detail
                FROM recording_audit ORDER BY id DESC LIMIT ?
                """,
                (max(1, min(limit, 200)),),
            ).fetchall()
            return [dict(row) for row in rows]


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "station_id": row["station_id"],
        "camera_id": row["camera_id"],
        "mode": row["mode"],
        "start_utc": row["start_utc"],
        "end_utc": row["end_utc"],
        "size_bytes": int(row["size_bytes"]),
        "codec": row["codec"],
        "compressed": bool(row["compressed"]),
        "encrypted": bool(row["encrypted"]),
        "trigger_event_id": row["trigger_event_id"],
        "filename": row["filename"],
        "deleted_at": row["deleted_at"],
    }
