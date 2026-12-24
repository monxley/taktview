from __future__ import annotations

from pathlib import Path

from taktview.alerts import AlertDispatcher
from taktview.config import StationConfig, load_config
from taktview.dwell import DwellZoneTracker
from taktview.metrics import Metrics
from taktview.pipeline import Pipeline
from taktview.shift_report import dwell_summary, shift_report_csv, shift_report_html
from taktview.storage import EventStore, make_event


def _dwell_station() -> StationConfig:
    return StationConfig(
        id="dwell-gate",
        name="Gate dwell",
        camera_id="cam-demo",
        zone_type="dwell_zone",
        polygon=[(0.01, 0.01), (0.18, 0.01), (0.18, 0.16), (0.01, 0.16)],
        present_after_s=1.0,
        absent_after_s=1.0,
    )


def test_dwell_tracker_records_completed_visit() -> None:
    tracker = DwellZoneTracker(_dwell_station(), now=0.0)
    assert tracker.update(0.4, True) is None
    entered = tracker.update(1.5, True)
    assert entered is not None and entered.occupied is True
    assert tracker.state == "occupied"
    assert tracker.update(3.0, True) is None
    left = tracker.update(3.2, False)
    assert left is None
    done = tracker.update(4.3, False)
    assert done is not None and done.completed is True
    assert done.duration_s >= 1.0
    assert tracker.state == "empty"
    assert tracker.visit_count == 1


def test_shift_report_csv_neutralizes_formulas(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "dwell.db")
    store.insert(
        make_event("cam", "=1+1", "dwell", 4.5, {"kind": "+cmd"}),
    )
    text = shift_report_csv(store)
    html = shift_report_html(store, title="<script>alert(1)</script>")
    summary = dwell_summary(store)
    store.close()
    assert "'=1+1" in text
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert summary["totals"]["visits"] == 1


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_pipeline_persists_dwell_events(config_path: Path) -> None:
    clock = FakeClock()
    config = load_config(config_path)
    store = EventStore(config.database_path)
    pipeline = Pipeline(
        config,
        store,
        Metrics(),
        AlertDispatcher(config.alerts, clock=clock),
        clock=clock,
        autostart=False,
    )
    try:
        for _ in range(120):
            pipeline.tick_once()
            clock.t += 0.25
        pipeline.flush_open_states()
    finally:
        pipeline.stop()
    events = [event for event in store.all_events() if event["state"] == "dwell"]
    store.close()
    assert events, "demo dwell gate should persist anonymized dwell events"
    for event in events:
        assert event["station_id"] == "dwell-gate"
        assert event["duration_s"] > 0
        assert "face" not in event["metadata"]
