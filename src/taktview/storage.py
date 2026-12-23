"""SQLite store for anonymized zone events only."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
import threading
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from taktview.models import WORKSTATION_STATES, EventRecord, EventState
from taktview.security import csv_safe

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    camera_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    state TEXT NOT NULL,
    duration_s REAL NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(timestamp);
CREATE INDEX IF NOT EXISTS idx_events_station ON events(station_id);
CREATE TABLE IF NOT EXISTS object_counts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    camera_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    operator_label TEXT NOT NULL DEFAULT '',
    object_id TEXT NOT NULL,
    object_name TEXT NOT NULL,
    count INTEGER NOT NULL,
    confidence REAL NOT NULL,
    dwell_s REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_counts_station ON object_counts(station_id);
"""


class EventStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def insert(self, event: EventRecord) -> None:
        with self._lock:
            self._insert(event)

    def _insert(self, event: EventRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO events (timestamp, camera_id, station_id, state, duration_s, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                event.timestamp,
                event.camera_id,
                event.station_id,
                event.state,
                event.duration_s,
                json.dumps(event.metadata, separators=(",", ":")),
            ),
        )
        self._conn.commit()

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            return self._recent(limit)

    def _recent(self, limit: int) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT timestamp, camera_id, station_id, state, duration_s, metadata_json
            FROM events ORDER BY id DESC LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [_row_to_dict(row) for row in rows]

    def all_events(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._all_events()

    def _all_events(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT timestamp, camera_id, station_id, state, duration_s, metadata_json
            FROM events ORDER BY id ASC
            """
        ).fetchall()
        return [_row_to_dict(row) for row in rows]

    def insert_count(
        self,
        camera_id: str,
        station_id: str,
        operator_label: str,
        object_id: str,
        object_name: str,
        count: int,
        confidence: float,
        dwell_s: float,
    ) -> None:
        with self._lock:
            self._insert_count(
                camera_id,
                station_id,
                operator_label,
                object_id,
                object_name,
                count,
                confidence,
                dwell_s,
            )

    def _insert_count(
        self,
        camera_id: str,
        station_id: str,
        operator_label: str,
        object_id: str,
        object_name: str,
        count: int,
        confidence: float,
        dwell_s: float,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO object_counts (
                timestamp, camera_id, station_id, operator_label,
                object_id, object_name, count, confidence, dwell_s
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                utc_now_iso(),
                camera_id,
                station_id,
                operator_label,
                object_id,
                object_name,
                count,
                confidence,
                dwell_s,
            ),
        )
        self._conn.commit()

    def count_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._count_rows()

    def _count_rows(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """
            SELECT timestamp, camera_id, station_id, operator_label,
                   object_id, object_name, count, confidence, dwell_s
            FROM object_counts ORDER BY id ASC
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def count_totals(self) -> dict[str, Any]:
        with self._lock:
            return self._count_totals()

    def _count_totals(self) -> dict[str, Any]:
        rows = self._conn.execute(
            """
            SELECT station_id, operator_label, object_id, object_name,
                   SUM(count) AS total, COUNT(*) AS events
            FROM object_counts
            GROUP BY station_id, operator_label, object_id, object_name
            ORDER BY station_id, object_name
            """
        ).fetchall()
        grouped = [dict(row) for row in rows]
        return {"totals": grouped, "grand_total": int(sum(item["total"] for item in grouped))}

    def counts_csv_text(self) -> str:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            [
                "timestamp",
                "camera_id",
                "station_id",
                "operator_label",
                "object_id",
                "object_name",
                "count",
                "confidence",
                "dwell_s",
            ]
        )
        for row in self.count_rows():
            writer.writerow(
                [
                    csv_safe(row["timestamp"]),
                    csv_safe(row["camera_id"]),
                    csv_safe(row["station_id"]),
                    csv_safe(row["operator_label"]),
                    csv_safe(row["object_id"]),
                    csv_safe(row["object_name"]),
                    row["count"],
                    f"{row['confidence']:.3f}",
                    f"{row['dwell_s']:.3f}",
                ]
            )
        return buffer.getvalue()

    def csv_text(self) -> str:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(
            ["timestamp", "camera_id", "station_id", "state", "duration_s", "metadata_json"]
        )
        for event in self.all_events():
            writer.writerow(
                [
                    csv_safe(event["timestamp"]),
                    csv_safe(event["camera_id"]),
                    csv_safe(event["station_id"]),
                    csv_safe(event["state"]),
                    f"{event['duration_s']:.3f}",
                    json.dumps(event["metadata"], separators=(",", ":")),
                ]
            )
        return buffer.getvalue()

    def summary(self, station_ids: Iterable[str] | None = None) -> dict[str, Any]:
        events = self.all_events()
        stations: dict[str, dict[str, float]] = {}
        wanted = set(station_ids) if station_ids is not None else None
        for event in events:
            sid = event["station_id"]
            if wanted is not None and sid not in wanted:
                continue
            bucket = stations.setdefault(
                sid,
                {f"{state}_s": 0.0 for state in WORKSTATION_STATES}
                | {"phone_events": 0.0, "danger_intrusions": 0.0},
            )
            state = event["state"]
            raw_duration = event.get("duration_s")
            if raw_duration is None:
                continue
            if state in WORKSTATION_STATES:
                bucket[f"{state}_s"] += float(raw_duration)
            if state == "phone":
                bucket["phone_events"] += 1.0
            if state == "danger_zone_intrusion":
                bucket["danger_intrusions"] += 1.0
        rollup = []
        totals = {f"{state}_s": 0.0 for state in WORKSTATION_STATES}
        phone_events = 0.0
        danger_intrusions = 0.0
        for sid, bucket in stations.items():
            observed = sum(bucket[f"{state}_s"] for state in WORKSTATION_STATES)
            util = (bucket["active_s"] / observed * 100.0) if observed > 0 else 0.0
            rollup.append(
                {
                    "station_id": sid,
                    **bucket,
                    "observed_s": observed,
                    "utilization_pct": round(util, 2),
                }
            )
            for state in WORKSTATION_STATES:
                totals[f"{state}_s"] += bucket[f"{state}_s"]
            phone_events += bucket["phone_events"]
            danger_intrusions += bucket["danger_intrusions"]
        observed_all = sum(totals.values())
        util_all = (totals["active_s"] / observed_all * 100.0) if observed_all > 0 else 0.0
        return {
            "stations": rollup,
            "totals": {
                **totals,
                "phone_events": phone_events,
                "danger_intrusions": danger_intrusions,
                "observed_s": observed_all,
                "utilization_pct": round(util_all, 2),
            },
        }


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def make_event(
    camera_id: str,
    station_id: str,
    state: EventState,
    duration_s: float,
    metadata: dict[str, Any] | None = None,
) -> EventRecord:
    return EventRecord(
        timestamp=utc_now_iso(),
        camera_id=camera_id,
        station_id=station_id,
        state=state,
        duration_s=duration_s,
        metadata=metadata or {},
    )


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    metadata_raw = row["metadata_json"] or "{}"
    try:
        metadata = json.loads(metadata_raw)
    except json.JSONDecodeError:
        metadata = {}
    return {
        "timestamp": row["timestamp"],
        "camera_id": row["camera_id"],
        "station_id": row["station_id"],
        "state": row["state"],
        "duration_s": row["duration_s"],
        "metadata": metadata,
    }
