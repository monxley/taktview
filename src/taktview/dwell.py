"""Dwell-zone occupancy timers for gates, QA stands, and ESD mats."""

from __future__ import annotations

from dataclasses import dataclass

from taktview.config import StationConfig


@dataclass
class DwellTransition:
    occupied: bool
    duration_s: float
    at: float
    completed: bool


class DwellZoneTracker:
    """Track how long an anonymized presence stays inside a polygon."""

    def __init__(self, station: StationConfig, now: float) -> None:
        self.station = station
        self.state = "empty"
        self.state_entered_at = now
        self._occupied_since: float | None = None
        self._vacant_since: float | None = now
        self.occupied = False
        self.visit_count = 0
        self.total_dwell_s = 0.0
        self.last_dwell_s = 0.0

    def duration_s(self, now: float) -> float:
        return max(0.0, now - self.state_entered_at)

    def current_dwell_s(self, now: float) -> float:
        if self.state != "occupied" or self._occupied_since is None:
            return 0.0
        return max(0.0, now - self._occupied_since)

    def update(self, now: float, present: bool) -> DwellTransition | None:
        self.occupied = present
        if present:
            if self._occupied_since is None:
                self._occupied_since = now
            self._vacant_since = None
        else:
            if self._vacant_since is None:
                self._vacant_since = now
            self._occupied_since = None

        occupied_for = (now - self._occupied_since) if self._occupied_since is not None else 0.0
        vacant_for = (now - self._vacant_since) if self._vacant_since is not None else 0.0

        if self.state == "empty":
            if present and occupied_for >= self.station.present_after_s:
                self.state = "occupied"
                self.state_entered_at = now
                self.visit_count += 1
                return DwellTransition(
                    occupied=True, duration_s=occupied_for, at=now, completed=False
                )
            return None

        if not present and vacant_for >= self.station.absent_after_s:
            dwell = max(0.0, now - self.state_entered_at)
            self.last_dwell_s = dwell
            self.total_dwell_s += dwell
            self.state = "empty"
            self.state_entered_at = now
            return DwellTransition(occupied=False, duration_s=dwell, at=now, completed=True)
        return None

    def flush(self, now: float) -> DwellTransition | None:
        if self.state != "occupied":
            return None
        dwell = self.duration_s(now)
        self.last_dwell_s = dwell
        self.total_dwell_s += dwell
        self.state = "empty"
        self.state_entered_at = now
        self._occupied_since = None
        self._vacant_since = now
        self.occupied = False
        return DwellTransition(occupied=False, duration_s=dwell, at=now, completed=True)
