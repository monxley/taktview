from pathlib import Path

from taktview.alerts import AlertDispatcher
from taktview.config import StationConfig, load_config
from taktview.danger import DangerZoneTracker
from taktview.metrics import Metrics
from taktview.pipeline import Pipeline
from taktview.storage import EventStore
from taktview.takt import TaktTracker


def _danger_station() -> StationConfig:
    return StationConfig(
        id="danger-aisle",
        name="Aisle danger zone",
        camera_id="cam-demo",
        zone_type="danger_zone",
        polygon=[(0.40, 0.74), (0.60, 0.74), (0.60, 0.98), (0.40, 0.98)],
        present_after_s=1.0,
        absent_after_s=2.0,
        alert_cooldown_s=8.0,
    )


def test_danger_zone_hysteresis_and_cooldown() -> None:
    tracker = DangerZoneTracker(_danger_station(), now=0.0)
    assert tracker.update(0.4, True) is None
    entered = tracker.update(1.5, True)
    assert entered is not None and entered.entered is True
    assert tracker.state == "intrusion"
    assert tracker.update(2.0, True) is None
    again = tracker.update(9.6, True)
    assert again is not None and again.entered is True
    left = tracker.update(12.0, False)
    assert left is None
    cleared = tracker.update(14.1, False)
    assert cleared is not None and cleared.entered is False
    assert tracker.state == "clear"


def test_takt_prefers_object_exit_intervals() -> None:
    takt = TaktTracker(window=4)
    takt.mark_occupied("station-a", 0.0, True)
    takt.mark_occupied("station-a", 10.0, False)
    rolling, last = takt.snapshot("station-a")
    assert last == 10.0
    assert rolling == 10.0
    takt.mark_object_exit("station-a", 20.0)
    takt.mark_object_exit("station-a", 28.0)
    takt.mark_object_exit("station-a", 34.0)
    rolling, last = takt.snapshot("station-a")
    assert last == 6.0
    assert rolling == 7.0
    takt.mark_occupied("station-a", 40.0, True)
    takt.mark_occupied("station-a", 55.0, False)
    rolling, last = takt.snapshot("station-a")
    assert last == 6.0


def test_pipeline_emits_danger_intrusion_and_takt_metrics(config_path: Path) -> None:
    class Clock:
        def __init__(self) -> None:
            self.t = 0.0

        def __call__(self) -> float:
            return self.t

    clock = Clock()
    config = load_config(config_path)
    store = EventStore(config.database_path)
    metrics = Metrics()
    alerts = AlertDispatcher(config.alerts, clock=clock)
    pipeline = Pipeline(config, store, metrics, alerts, clock=clock, autostart=False)
    for capture in pipeline.captures.values():
        capture._sleep = lambda seconds: None
        capture._clock = clock
    try:
        for _ in range(80):
            pipeline.tick_once()
            clock.t += 0.25
        statuses = {item.station_id: item for item in pipeline.station_statuses()}
    finally:
        pipeline.stop()
    events = store.all_events()
    store.close()
    assert any(event["state"] == "danger_zone_intrusion" for event in events)
    assert "danger-aisle" in statuses
    assert statuses["danger-aisle"].zone_type == "danger_zone"
    rendered = metrics.render().decode("utf-8")
    assert "taktview_danger_zone_intrusions_total" in rendered
    assert any(item["state"] == "danger_zone_intrusion" for item in alerts.sent)
