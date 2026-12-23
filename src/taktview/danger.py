"""Danger-zone occupancy with enter hysteresis and alert cooldown."""

from __future__ import annotations

from dataclasses import dataclass

from taktview.config import StationConfig


@dataclass
class DangerTransition:
    entered: bool
    duration_s: float
    at: float


class DangerZoneTracker:
    def __init__(self, station: StationConfig, now: float) -> None:
        self.station = station
        self.state = "clear"
        self.state_entered_at = now
        self._occupied_since: float | None = None
        self._vacant_since: float | None = now
        self._last_intrusion_at: float | None = None
        self.occupied = False

    def duration_s(self, now: float) -> float:
        return max(0.0, now - self.state_entered_at)

    def update(self, now: float, occupied: bool) -> DangerTransition | None:
        self.occupied = occupied
        if occupied:
            if self._occupied_since is None:
                self._occupied_since = now
            self._vacant_since = None
        else:
            if self._vacant_since is None:
                self._vacant_since = now
            self._occupied_since = None

        occupied_for = (now - self._occupied_since) if self._occupied_since is not None else 0.0
        vacant_for = (now - self._vacant_since) if self._vacant_since is not None else 0.0

        if self.state == "clear":
            if occupied and occupied_for >= self.station.present_after_s:
                duration = self.duration_s(now)
                self.state = "intrusion"
                self.state_entered_at = now
                if self._cooldown_ready(now):
                    self._last_intrusion_at = now
                    return DangerTransition(entered=True, duration_s=duration, at=now)
            return None

        if not occupied and vacant_for >= min(self.station.absent_after_s, 2.0):
            self.state = "clear"
            self.state_entered_at = now
            return DangerTransition(entered=False, duration_s=vacant_for, at=now)

        if occupied and self._cooldown_ready(now):
            self._last_intrusion_at = now
            return DangerTransition(entered=True, duration_s=self.duration_s(now), at=now)
        return None

    def _cooldown_ready(self, now: float) -> bool:
        if self._last_intrusion_at is None:
            return True
        return (now - self._last_intrusion_at) >= self.station.alert_cooldown_s
