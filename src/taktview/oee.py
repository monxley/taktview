"""Station and shift OEE availability. Metrics are never ranked by person."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


class OeeError(ValueError):
    """Raised when OEE inputs are missing, negative, or inconsistent."""


def _require_non_negative(name: str, value: float) -> float:
    number = float(value)
    if number < 0:
        raise OeeError(f"{name} must be >= 0")
    return number


def _require_id(name: str, value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise OeeError(f"{name} must not be empty")
    return cleaned


def availability_ratio(planned_production_seconds: float, active_seconds: float) -> float | None:
    """Return active / planned production time.

    Availability is undefined when planned production time is zero.
    """
    planned = _require_non_negative("planned_production_seconds", planned_production_seconds)
    active = _require_non_negative("active_seconds", active_seconds)
    if planned == 0:
        return None
    return active / planned


def mtbf_seconds(active_seconds: float, failure_count: int) -> float | None:
    """Mean time between unplanned stops. Undefined when no failures occurred."""
    active = _require_non_negative("active_seconds", active_seconds)
    if failure_count < 0:
        raise OeeError("failure_count must be >= 0")
    if failure_count == 0:
        return None
    return active / failure_count


def mttr_seconds(unplanned_stop_seconds: float, failure_count: int) -> float | None:
    """Mean time to restore after an unplanned stop. Undefined with no failures."""
    stopped = _require_non_negative("unplanned_stop_seconds", unplanned_stop_seconds)
    if failure_count < 0:
        raise OeeError("failure_count must be >= 0")
    if failure_count == 0:
        return None
    return stopped / failure_count


@dataclass(frozen=True)
class StationShiftSample:
    """Observed station time for one shift. Identifiers are stations, not people."""

    station_id: str
    shift_id: str
    planned_production_seconds: float
    downtime_seconds: float
    unplanned_stop_seconds: float
    active_seconds: float
    failure_count: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "station_id", _require_id("station_id", self.station_id))
        object.__setattr__(self, "shift_id", _require_id("shift_id", self.shift_id))
        planned = _require_non_negative(
            "planned_production_seconds", self.planned_production_seconds
        )
        downtime = _require_non_negative("downtime_seconds", self.downtime_seconds)
        unplanned = _require_non_negative("unplanned_stop_seconds", self.unplanned_stop_seconds)
        active = _require_non_negative("active_seconds", self.active_seconds)
        if self.failure_count < 0:
            raise OeeError("failure_count must be >= 0")
        if unplanned > downtime:
            raise OeeError("unplanned_stop_seconds cannot exceed downtime_seconds")
        if downtime > planned:
            raise OeeError("downtime_seconds cannot exceed planned_production_seconds")
        if active > planned:
            raise OeeError("active_seconds cannot exceed planned_production_seconds")
        object.__setattr__(self, "planned_production_seconds", planned)
        object.__setattr__(self, "downtime_seconds", downtime)
        object.__setattr__(self, "unplanned_stop_seconds", unplanned)
        object.__setattr__(self, "active_seconds", active)


@dataclass(frozen=True)
class AvailabilityReport:
    """Availability snapshot for one station or an aggregated shift."""

    station_id: str
    shift_id: str
    planned_production_seconds: float
    downtime_seconds: float
    unplanned_stop_seconds: float
    active_seconds: float
    failure_count: int
    availability: float | None
    mtbf_seconds: float | None
    mttr_seconds: float | None


def compute_availability(sample: StationShiftSample) -> AvailabilityReport:
    """Compute availability, MTBF, and MTTR for one station-shift sample."""
    return AvailabilityReport(
        station_id=sample.station_id,
        shift_id=sample.shift_id,
        planned_production_seconds=sample.planned_production_seconds,
        downtime_seconds=sample.downtime_seconds,
        unplanned_stop_seconds=sample.unplanned_stop_seconds,
        active_seconds=sample.active_seconds,
        failure_count=sample.failure_count,
        availability=availability_ratio(sample.planned_production_seconds, sample.active_seconds),
        mtbf_seconds=mtbf_seconds(sample.active_seconds, sample.failure_count),
        mttr_seconds=mttr_seconds(sample.unplanned_stop_seconds, sample.failure_count),
    )


def aggregate_shift(
    samples: Sequence[StationShiftSample],
    shift_id: str | None = None,
) -> AvailabilityReport:
    """Sum station samples for one shift and recompute ratios from the totals."""
    if not samples:
        resolved_shift = _require_id("shift_id", shift_id or "")
        empty = StationShiftSample(
            station_id="*",
            shift_id=resolved_shift,
            planned_production_seconds=0.0,
            downtime_seconds=0.0,
            unplanned_stop_seconds=0.0,
            active_seconds=0.0,
            failure_count=0,
        )
        return compute_availability(empty)

    shift_ids = {sample.shift_id for sample in samples}
    if shift_id is not None:
        resolved_shift = _require_id("shift_id", shift_id)
        if shift_ids != {resolved_shift}:
            raise OeeError("all samples must belong to the requested shift_id")
    elif len(shift_ids) != 1:
        raise OeeError("all samples must share the same shift_id")
    else:
        resolved_shift = next(iter(shift_ids))

    combined = StationShiftSample(
        station_id="*",
        shift_id=resolved_shift,
        planned_production_seconds=sum(sample.planned_production_seconds for sample in samples),
        downtime_seconds=sum(sample.downtime_seconds for sample in samples),
        unplanned_stop_seconds=sum(sample.unplanned_stop_seconds for sample in samples),
        active_seconds=sum(sample.active_seconds for sample in samples),
        failure_count=sum(sample.failure_count for sample in samples),
    )
    return compute_availability(combined)
