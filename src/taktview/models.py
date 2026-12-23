"""Shared runtime types. Frames stay in RAM; persisted records are anonymized."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

StationState = Literal["active", "absent", "idle", "phone"]
STATION_STATES: tuple[StationState, ...] = ("active", "absent", "idle", "phone")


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
    state: StationState
    duration_s: float
    metadata: dict[str, Any] = field(default_factory=dict)
