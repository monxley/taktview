"""Reconstruct per-station Gantt segments from anonymized events."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from taktview.models import StationStatus
from taktview.storage import EventStore


def parse_timestamp(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def isoformat(value: datetime) -> str:
    return value.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def build_timeline(
    store: EventStore,
    statuses: list[StationStatus],
    station_names: dict[str, str],
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    segments: list[dict[str, Any]] = []
    for event in store.all_events():
        end = parse_timestamp(str(event["timestamp"]))
        raw_duration = event.get("duration_s")
        if raw_duration is None:
            continue
        duration = float(raw_duration)
        start = end - timedelta(seconds=duration)
        segments.append(
            {
                "station_id": event["station_id"],
                "station_name": station_names.get(event["station_id"], event["station_id"]),
                "camera_id": event["camera_id"],
                "state": event["state"],
                "start": isoformat(start),
                "end": isoformat(end),
                "duration_s": round(duration, 3),
                "open": False,
            }
        )
    for status in statuses:
        end = now
        start = now - timedelta(seconds=max(0.0, status.duration_s))
        segments.append(
            {
                "station_id": status.station_id,
                "station_name": status.name,
                "camera_id": status.camera_id,
                "state": status.state,
                "start": isoformat(start),
                "end": isoformat(end),
                "duration_s": round(status.duration_s, 3),
                "open": True,
            }
        )
    window_start = min(parse_timestamp(item["start"]) for item in segments) if segments else now
    window_end = now
    if (window_end - window_start).total_seconds() < 60:
        window_start = window_end - timedelta(seconds=60)
    stations = []
    seen: set[str] = set()
    for status in statuses:
        seen.add(status.station_id)
        stations.append(
            {
                "station_id": status.station_id,
                "station_name": status.name,
                "segments": [item for item in segments if item["station_id"] == status.station_id],
            }
        )
    for station_id, name in station_names.items():
        if station_id in seen:
            continue
        stations.append(
            {
                "station_id": station_id,
                "station_name": name,
                "segments": [item for item in segments if item["station_id"] == station_id],
            }
        )
    return {
        "window_start": isoformat(window_start),
        "window_end": isoformat(window_end),
        "stations": stations,
    }
