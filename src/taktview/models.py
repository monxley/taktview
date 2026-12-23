"""Shared runtime types. Frames stay in RAM; persisted records are anonymized."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

StationState = Literal["active", "absent", "idle", "phone", "clear", "intrusion"]
STATION_STATES: tuple[StationState, ...] = (
    "active",
    "absent",
    "idle",
    "phone",
    "clear",
    "intrusion",
)
WORKSTATION_STATES: tuple[StationState, ...] = ("active", "absent", "idle", "phone")
EventState = StationState | Literal["danger_zone_intrusion"]
ZoneType = Literal["workstation", "danger_zone"]


@dataclass(frozen=True)
class Detection:
    label: str
    confidence: float
    bbox: tuple[float, float, float, float]  # normalized xyxy


@dataclass
class StationObservation:
    occupied: bool
    phone: bool
    motion: float
    centroid: tuple[float, float] | None


@dataclass
class StationStatus:
    station_id: str
    camera_id: str
    name: str
    state: StationState
    state_since: float
    duration_s: float
    occupied: bool
    phone: bool
    motion: float
    zone_type: ZoneType = "workstation"
    takt_s: float | None = None
    last_cycle_s: float | None = None


@dataclass
class CameraHealth:
    camera_id: str
    name: str
    source_kind: str
    connected: bool
    fps: float
    last_error: str | None = None
    reconnects: int = 0
    frames: int = 0


@dataclass
class EventRecord:
    timestamp: str
    camera_id: str
    station_id: str
    state: EventState
    duration_s: float
    metadata: dict[str, Any] = field(default_factory=dict)
