from __future__ import annotations

from pathlib import Path

from taktview.alerts import AlertDispatcher
from taktview.config import load_config
from taktview.metrics import Metrics
from taktview.pipeline import Pipeline
from taktview.storage import EventStore


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += max(seconds, 0.0)


def test_demo_pipeline_end_to_end(config_path: Path) -> None:
    clock = FakeClock()
    config = load_config(config_path)
    store = EventStore(config.database_path)
    metrics = Metrics()
    alerts = AlertDispatcher(config.alerts, clock=clock)
    pipeline = Pipeline(
        config,
        store,
        metrics,
        alerts,
        clock=clock,
        autostart=False,
    )
    # Patch capture sleepers to the fake clock.
    for capture in pipeline.captures.values():
        capture._sleep = clock.sleep
        capture._clock = clock

    seen_states: set[str] = set()
    try:
        for _ in range(220):
            pipeline.tick_once()
            clock.t += 0.25
            for status in pipeline.station_statuses():
                seen_states.add(status.state)
        pipeline.flush_open_states()
    finally:
        pipeline.stop()

    events = store.all_events()
    store.close()
    assert events, "demo pipeline should persist anonymized zone events"
    for event in events:
        assert set(event) >= {"timestamp", "camera_id", "station_id", "state", "duration_s"}
        assert "face" not in event["metadata"]
        assert event["state"] in {
            "active",
            "absent",
            "idle",
            "phone",
            "danger_zone_intrusion",
            "dwell",
            "empty_zone_alert",
            "red",
            "yellow",
            "green",
            "off",
        }
    assert "active" in seen_states
    assert "absent" in seen_states or "idle" in seen_states or "phone" in seen_states
    rendered = metrics.render().decode("utf-8")
    assert "taktview_inference_latency_seconds" in rendered
