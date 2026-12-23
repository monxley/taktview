from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient

from taktview.app import create_app
from taktview.catalog import CatalogError, decode_reference_image
from taktview.config import load_config
from taktview.counter import CountTracker
from taktview.matcher import ObjectMatch, OpenCvObjectMatcher
from taktview.synthetic import render_kit_reference
from tests.authutil import csrf_headers, login


def _match(object_id: str = "obj-aaaaaaaaaa") -> ObjectMatch:
    return ObjectMatch(object_id, "Kit", (0.2, 0.6, 0.3, 0.7), 0.9)


def test_count_tracker_dedup_and_flicker() -> None:
    tracker = CountTracker(min_dwell_s=2.0, exit_grace_s=1.0, cooldown_s=0.5, max_match_dist=0.08)
    assert tracker.update("station-a", 0.0, [_match()]) == []
    assert tracker.update("station-a", 1.0, [_match()]) == []
    assert tracker.update("station-a", 2.5, [_match()]) == []
    # brief flicker within grace does not complete
    assert tracker.update("station-a", 3.0, []) == []
    assert tracker.update("station-a", 3.4, [_match()]) == []
    done = tracker.update("station-a", 5.0, [])
    assert len(done) == 1
    # new arrival after the first box left
    tracker.update("station-a", 6.0, [_match()])
    tracker.update("station-a", 8.2, [_match()])
    done2 = tracker.update("station-a", 10.0, [])
    assert len(done2) == 1


def test_reference_decode_rejects_corrupt_and_svg() -> None:
    try:
        decode_reference_image(b"<svg></svg>", "image/svg+xml", "x.svg", 10000)
        raise AssertionError("expected rejection")
    except CatalogError:
        pass
    try:
        decode_reference_image(b"\xff\xd8notjpeg", "image/jpeg", "x.jpg", 10000)
        raise AssertionError("expected rejection")
    except CatalogError:
        pass


def test_opencv_matcher_sees_kit_reference(tmp_path: Path) -> None:
    from taktview.catalog import ObjectCatalog

    catalog = ObjectCatalog(tmp_path / "catalog")
    profile = catalog.create("Kit", ["station-a"], similarity_threshold=0.4)
    image = render_kit_reference(0)
    ok, buf = cv2.imencode(".png", image)
    assert ok
    catalog.add_reference(profile.id, buf.tobytes(), "image/png", "kit.png")
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    patch = cv2.resize(image, (80, 80))
    frame[200:280, 140:220] = patch
    matcher = OpenCvObjectMatcher(catalog, default_threshold=0.15)
    hits = matcher.match(
        frame,
        "station-a",
        [(0.06, 0.18), (0.48, 0.18), (0.48, 0.88), (0.06, 0.88)],
        catalog.list_profiles(),
        0.0,
    )
    assert hits


def test_object_api_counts_csv_and_metrics(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=True)
    with TestClient(app) as client:
        csrf = login(client)
        objects = client.get("/api/objects")
        assert objects.status_code == 200
        counts = None
        import time

        for _ in range(50):
            counts = client.get("/api/object-counts")
            if counts.json().get("grand_total", 0) >= 1:
                break
            time.sleep(0.25)
        assert counts is not None
        csv_response = client.get("/api/object-counts.csv")
        assert csv_response.status_code == 200
        metrics = client.get("/metrics")
        assert (
            "taktview_object_count_total" in metrics.text
            or "taktview_objects_present" in metrics.text
        )
        created = client.post(
            "/api/objects",
            json={"name": "Spare kit", "station_ids": ["station-a"], "operator_label": "Lee"},
            headers=csrf_headers(csrf),
        )
        assert created.status_code == 200
