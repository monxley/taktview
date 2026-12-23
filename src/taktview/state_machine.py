"""Per-station state machine with hysteresis so brief walk-bys do not flap."""

from __future__ import annotations

from dataclasses import dataclass

from taktview.config import StationConfig
from taktview.models import StationObservation, StationState


@dataclass
class Transition:
    previous: StationState
    current: StationState
    duration_s: float
    at: float


class StationStateMachine:
    def __init__(self, station: StationConfig, now: float) -> None:
        self.station = station
        self.state: StationState = "absent"
        self.state_entered_at = now
        self._occupied_since: float | None = None
        self._vacant_since: float | None = now
        self._phone_since: float | None = None
        self._still_since: float | None = None
        self.last_observation = StationObservation(
            occupied=False, phone=False, motion=0.0, centroid=None
        )

    def update(self, now: float, observation: StationObservation) -> Transition | None:
        self.last_observation = observation
        self._update_timers(now, observation)
        candidate = self._candidate(now, observation)
        if candidate == self.state:
            return None
        duration = max(0.0, now - self.state_entered_at)
        previous = self.state
        self.state = candidate
        self.state_entered_at = now
        return Transition(previous=previous, current=candidate, duration_s=duration, at=now)

    def duration_s(self, now: float) -> float:
        return max(0.0, now - self.state_entered_at)

    def _update_timers(self, now: float, observation: StationObservation) -> None:
        if observation.occupied:
            if self._occupied_since is None:
                self._occupied_since = now
            self._vacant_since = None
        else:
            if self._vacant_since is None:
                self._vacant_since = now
            self._occupied_since = None
            self._still_since = None

        if observation.occupied and observation.phone:
            if self._phone_since is None:
                self._phone_since = now
        else:
            self._phone_since = None

        moving = observation.motion >= self.station.motion_threshold
        if observation.occupied and not moving and not observation.phone:
            if self._still_since is None:
                self._still_since = now
        else:
            self._still_since = None

    def _candidate(self, now: float, observation: StationObservation) -> StationState:
        occupied_for = (now - self._occupied_since) if self._occupied_since is not None else 0.0
        vacant_for = (now - self._vacant_since) if self._vacant_since is not None else 0.0
        phone_for = (now - self._phone_since) if self._phone_since is not None else 0.0
        still_for = (now - self._still_since) if self._still_since is not None else 0.0

        if self.state == "absent":
            if observation.occupied and occupied_for >= self.station.present_after_s:
                if observation.phone and phone_for >= self.station.phone_after_s:
                    return "phone"
                return "active"
            return "absent"

        # Occupied states share the same leave hysteresis.
        if not observation.occupied:
            if vacant_for >= self.station.absent_after_s:
                return "absent"
            return self.state

        if observation.phone and phone_for >= self.station.phone_after_s:
            return "phone"
        if self.state == "phone" and not observation.phone:
            return "active" if observation.motion >= self.station.motion_threshold else "idle"

        if (
            observation.occupied
            and not observation.phone
            and still_for >= self.station.idle_after_s
        ):
            return "idle"
        if self.state == "idle" and observation.motion >= self.station.motion_threshold:
            return "active"
        if self.state == "phone":
            return "phone"
        if self.state == "idle":
            return "idle"
        return "active"
