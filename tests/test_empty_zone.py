from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from taktview.app import create_app
from taktview.catalog import CatalogError
from taktview.config import StationConfig, load_config
from taktview.empty_zone import (
    EmptyZoneError,
    EmptyZoneStore,
    EmptyZoneTracker,
    changed_area_fraction,
    crop_zone,
    resolve_empty_zone_dir,
)
from tests.authutil import csrf_headers, login

ROI = [(0.2, 0.2), (0.8, 0.2), (0.8, 0.8), (0.2, 0.8)]


def _solid(color: tuple[int, int, int], size: int = 64) -> np.ndarray:
    frame = np.zeros((size, size, 3), dtype=np.uint8)
    frame[:, :] = color
    return frame


def test_empty_zone_detects_area_change() -> None:
    reference = crop_zone(_solid((40, 44, 48)), ROI)
    dirty = _solid((40, 44, 48))
    dirty[24:48, 24:48] = (20, 140, 210)
    current = crop_zone(dirty, ROI)
    fraction = changed_area_fraction(current, reference, pixel_delta=28)
    assert fraction > 0.12


def test_empty_zone_persistence_and_cooldown() -> None:
    station = StationConfig(
        id="empty-bench",
        name="Empty 5S bench",
        camera_id="cam-demo",
        zone_type="empty_zone",
        polygon=ROI,
        present_after_s=1.0,
        absent_after_s=1.0,
        alert_cooldown_s=5.0,
        empty_area_threshold=0.12,
    )
    tracker = EmptyZoneTracker(station, now=0.0)
    assert tracker.update(0.2, 0.01, True) is None
    assert tracker.state == "clear"
    assert tracker.update(0.4, 0.40, True) is None
    alert = tracker.update(1.5, 0.40, True)
    assert alert is not None and alert.obstructed is True
    assert tracker.state == "obstructed"
    assert tracker.update(2.0, 0.40, True) is None
    again = tracker.update(6.6, 0.40, True)
    assert again is not None and again.obstructed is True


def test_empty_zone_paths_stay_in_data(tmp_path: Path) -> None:
    root = resolve_empty_zone_dir("data/empty-zone-refs", tmp_path)
    store = EmptyZoneStore(root)
    image = _solid((40, 44, 48))
    store.save_image("empty-bench", image)
    assert store.has_reference("empty-bench")
    with pytest.raises(EmptyZoneError):
        store.save_image("../escape", image)
    with pytest.raises(EmptyZoneError):
        resolve_empty_zone_dir("../outside", tmp_path)
    ok, encoded = cv2.imencode(".png", image)
    assert ok
    with pytest.raises(CatalogError):
        store.save_upload("empty-bench", b"not-an-image", "image/jpeg", "../../etc/passwd.jpg")
    store.save_upload("empty-bench", encoded.tobytes(), "image/png", "ref.png")


def test_empty_reference_api_requires_auth_and_csrf(config_path: Path) -> None:
    config = load_config(config_path)
    app = create_app(config, config_path, autostart=False)
    with TestClient(app) as client:
        denied = client.post("/api/stations/empty-bench/empty-reference")
        assert denied.status_code == 401
        csrf = login(client)
        missing_csrf = client.post("/api/stations/empty-bench/empty-reference")
        assert missing_csrf.status_code == 403
        runtime = client.app.state.pipeline
        runtime.tick_once()
        captured = client.post(
            "/api/stations/empty-bench/empty-reference",
            headers=csrf_headers(csrf),
        )
        assert captured.status_code == 200
        assert captured.json()["has_reference"] is True
        traversal = client.post(
            "/api/stations/../../etc/passwd/empty-reference",
            headers=csrf_headers(csrf),
        )
        assert traversal.status_code in {404, 422}
        listed = client.get("/api/empty-zones")
        assert listed.status_code == 200
        assert listed.json()["stations"]
