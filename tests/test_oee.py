from __future__ import annotations

import pytest

from taktview.oee import (
    OeeError,
    StationShiftSample,
    aggregate_shift,
    availability_ratio,
    compute_availability,
    mtbf_seconds,
    mttr_seconds,
)


def _sample(**overrides: object) -> StationShiftSample:
    payload: dict[str, object] = {
        "station_id": "station-a",
        "shift_id": "shift-2026-01-15-a",
        "planned_production_seconds": 28800.0,
        "downtime_seconds": 3600.0,
        "unplanned_stop_seconds": 1800.0,
        "active_seconds": 25200.0,
        "failure_count": 3,
    }
    payload.update(overrides)
    return StationShiftSample(**payload)  # type: ignore[arg-type]


def test_availability_ratio_is_active_over_planned() -> None:
    assert availability_ratio(28800.0, 25200.0) == pytest.approx(0.875)


def test_availability_ratio_zero_planned_time_is_undefined() -> None:
    assert availability_ratio(0.0, 0.0) is None
    assert availability_ratio(0.0, 10.0) is None


def test_availability_ratio_rejects_negative_inputs() -> None:
    with pytest.raises(OeeError):
        availability_ratio(-1.0, 0.0)
    with pytest.raises(OeeError):
        availability_ratio(10.0, -0.1)


def test_compute_availability_reports_station_shift_fields() -> None:
    report = compute_availability(_sample())
    assert report.station_id == "station-a"
    assert report.shift_id == "shift-2026-01-15-a"
    assert report.planned_production_seconds == 28800.0
    assert report.downtime_seconds == 3600.0
    assert report.unplanned_stop_seconds == 1800.0
    assert report.active_seconds == 25200.0
    assert report.availability == pytest.approx(0.875)
    assert report.mtbf_seconds == pytest.approx(8400.0)
    assert report.mttr_seconds == pytest.approx(600.0)


def test_compute_availability_zero_planned_time() -> None:
    report = compute_availability(
        _sample(
            planned_production_seconds=0.0,
            downtime_seconds=0.0,
            unplanned_stop_seconds=0.0,
            active_seconds=0.0,
            failure_count=0,
        )
    )
    assert report.availability is None
    assert report.mtbf_seconds is None
    assert report.mttr_seconds is None


def test_mtbf_and_mttr_undefined_without_failures() -> None:
    assert mtbf_seconds(1000.0, 0) is None
    assert mttr_seconds(50.0, 0) is None


def test_mtbf_and_mttr_helpers() -> None:
    assert mtbf_seconds(9000.0, 3) == pytest.approx(3000.0)
    assert mttr_seconds(900.0, 3) == pytest.approx(300.0)


def test_mtbf_mttr_reject_negative_inputs() -> None:
    with pytest.raises(OeeError):
        mtbf_seconds(-1.0, 1)
    with pytest.raises(OeeError):
        mtbf_seconds(10.0, -1)
    with pytest.raises(OeeError):
        mttr_seconds(-1.0, 1)
    with pytest.raises(OeeError):
        mttr_seconds(10.0, -2)


def test_sample_rejects_unplanned_stop_above_downtime() -> None:
    with pytest.raises(OeeError):
        _sample(unplanned_stop_seconds=4000.0, downtime_seconds=3600.0)


def test_sample_rejects_active_above_planned() -> None:
    with pytest.raises(OeeError):
        _sample(active_seconds=30000.0, planned_production_seconds=28800.0)


def test_sample_rejects_downtime_above_planned() -> None:
    with pytest.raises(OeeError):
        _sample(downtime_seconds=30000.0, planned_production_seconds=28800.0)


def test_sample_rejects_blank_station_or_shift() -> None:
    with pytest.raises(OeeError):
        _sample(station_id="  ")
    with pytest.raises(OeeError):
        _sample(shift_id="")


def test_sample_rejects_negative_failure_count() -> None:
    with pytest.raises(OeeError):
        _sample(failure_count=-1)


def test_aggregate_shift_sums_seconds_and_recomputes_ratios() -> None:
    first = _sample(
        station_id="station-a",
        planned_production_seconds=10000.0,
        downtime_seconds=1000.0,
        unplanned_stop_seconds=400.0,
        active_seconds=9000.0,
        failure_count=2,
    )
    second = _sample(
        station_id="station-b",
        planned_production_seconds=10000.0,
        downtime_seconds=3000.0,
        unplanned_stop_seconds=1500.0,
        active_seconds=7000.0,
        failure_count=3,
    )
    report = aggregate_shift([first, second], shift_id="shift-2026-01-15-a")
    assert report.shift_id == "shift-2026-01-15-a"
    assert report.station_id == "*"
    assert report.planned_production_seconds == 20000.0
    assert report.downtime_seconds == 4000.0
    assert report.unplanned_stop_seconds == 1900.0
    assert report.active_seconds == 16000.0
    assert report.failure_count == 5
    assert report.availability == pytest.approx(0.8)
    assert report.mtbf_seconds == pytest.approx(3200.0)
    assert report.mttr_seconds == pytest.approx(380.0)


def test_aggregate_shift_rejects_mixed_shift_ids() -> None:
    with pytest.raises(OeeError):
        aggregate_shift(
            [
                _sample(shift_id="shift-a"),
                _sample(station_id="station-b", shift_id="shift-b"),
            ]
        )


def test_aggregate_shift_empty_is_undefined() -> None:
    report = aggregate_shift([], shift_id="shift-empty")
    assert report.planned_production_seconds == 0.0
    assert report.availability is None
    assert report.station_id == "*"
    assert report.shift_id == "shift-empty"


def test_report_has_no_employee_fields() -> None:
    report = compute_availability(_sample())
    names = set(report.__dataclass_fields__)
    forbidden = {"employee_id", "operator_id", "worker_id", "person_id", "rank", "score"}
    assert names.isdisjoint(forbidden)
