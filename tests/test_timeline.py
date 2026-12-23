from datetime import UTC, datetime, timedelta
from pathlib import Path

from taktview.models import StationStatus
from taktview.storage import EventStore, make_event
from taktview.timeline import build_timeline


def test_timeline_reconstructs_closed_and_open_segments(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "events.db")
    event = make_event("cam-demo", "station-a", "absent", 4.0, {"next_state": "active"})
    store.insert(event)
    now = datetime.now(UTC)
    statuses = [
        StationStatus(
            station_id="station-a",
            camera_id="cam-demo",
            name="Assembly A",
            state="active",
            state_since=0.0,
            duration_s=6.0,
            occupied=True,
            phone=False,
            motion=0.1,
        )
    ]
    payload = build_timeline(store, statuses, {"station-a": "Assembly A"}, now=now)
    store.close()
    assert payload["stations"][0]["station_name"] == "Assembly A"
    states = [seg["state"] for seg in payload["stations"][0]["segments"]]
    assert "absent" in states
    assert "active" in states
    open_seg = next(seg for seg in payload["stations"][0]["segments"] if seg["open"])
    assert open_seg["duration_s"] == 6.0
    start = datetime.fromisoformat(payload["window_start"].replace("Z", "+00:00"))
    end = datetime.fromisoformat(payload["window_end"].replace("Z", "+00:00"))
    assert end - start >= timedelta(seconds=60)
