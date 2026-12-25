from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
from fastapi.testclient import TestClient

from taktview.alerts import AlertDispatcher
from taktview.app import create_app
from taktview.config import load_config
from taktview.metrics import Metrics
from taktview.pipeline import Pipeline
from taktview.privacy import scan_persisted_frames
from taktview.ring_buffer import FrameRingBuffer
from taktview.storage import EventStore
from tests.authutil import login


def test_ring_buffer_stays_in_ram_and_can_blur() -> None:
    ring = FrameRingBuffer(capacity=3)
    frames = []
    for value in (10, 40, 80, 120):
        frame = np.full((24, 32, 3), value, dtype=np.uint8)
        frames.append(frame)
        ring.push(float(value), frame)
    assert len(ring) == 3
    latest = ring.latest()
    assert latest is not None
    assert int(latest[0, 0, 0]) == 120
    blurred = ring.preview(blur=True, ksize=5)
    assert blurred is not None
    assert blurred.shape == latest.shape
    # Blur is an in-RAM copy; the stored latest frame is unchanged.
    assert int(ring.latest()[0, 0, 0]) == 120  # type: ignore[index]


def test_pipeline_ring_buffer_writes_no_frames(
    config_path: Path, tmp_path: Path, monkeypatch
) -> None:
    writes: list[str] = []

    def blocked_imwrite(path: str, img: object) -> bool:
        writes.append(str(path))
        raise AssertionError(f"cv2.imwrite called for {path}")

    monkeypatch.setattr(cv2, "imwrite", blocked_imwrite)
    config = load_config(config_path)
    store = EventStore(config.database_path)
    pipeline = Pipeline(
        config,
        store,
        Metrics(),
        AlertDispatcher(config.alerts, clock=lambda: 0.0),
        autostart=False,
    )
    try:
        for _ in range(8):
            pipeline.tick_once()
        jpeg = pipeline.snapshot_jpeg("cam-demo")
        assert jpeg is not None
        assert jpeg[:2] == b"\xff\xd8"
        assert pipeline.health_payload()["frames_in_ram"]["cam-demo"] >= 1
        spectral = pipeline.spectral_payload()
        assert spectral["enabled"] is True
        assert {item["station_id"] for item in spectral["stations"]} >= {"station-a", "station-b"}
    finally:
        pipeline.stop()
        store.close()
    assert writes == []
    leaked = [
        path
        for path in scan_persisted_frames(tmp_path)
        if "object-catalog" not in path.parts and "empty-zone-refs" not in path.parts
    ]
    assert leaked == []


def test_prometheus_and_json_telemetry_endpoints(config_path: Path) -> None:
    config = load_config(config_path)
    app = create_app(config, config_path, autostart=True)
    with TestClient(app) as client:
        login(client)
        snapshot = None
        for _ in range(25):
            snapshot = client.get("/api/cameras/cam-demo/snapshot")
            if snapshot.status_code == 200:
                break
        assert snapshot is not None and snapshot.status_code == 200
        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        text = metrics.text
        assert "taktview_station_state" in text
        assert "taktview_kinetic_energy" in text
        assert "taktview_frames_in_ram" in text
        telemetry = client.get("/api/telemetry")
        assert telemetry.status_code == 200
        body = telemetry.json()
        assert body["privacy_mode"] is True
        assert body["frames_on_disk"] is False
        assert "spectral_takt" in body
        metrics_json = client.get("/metrics.json")
        assert metrics_json.status_code == 200
        exported = client.get("/api/export/aggregates")
        assert exported.status_code == 200
        payload = exported.json()
        assert "audit" in payload
        assert payload["audit"]["algorithm"] == "blake3"
        verified = client.get("/api/telemetry").json()["audit_chain"]
        assert verified["ok"] is True
        assert verified["length"] >= 1


def test_debug_preview_blur_still_returns_jpeg(
    config_path: Path, example_config_dict: dict
) -> None:
    import yaml

    payload = dict(example_config_dict)
    payload["database_path"] = load_config(config_path).database_path
    payload["object_counter"] = dict(payload.get("object_counter") or {})
    payload["object_counter"]["catalog_dir"] = str(Path(config_path).parent / "object-catalog")
    payload["edge"] = {
        "ring_buffer_frames": 4,
        "debug_preview_blur": True,
        "debug_preview_blur_ksize": 9,
    }
    config_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    config = load_config(config_path)
    store = EventStore(config.database_path)
    pipeline = Pipeline(
        config,
        store,
        Metrics(),
        AlertDispatcher(config.alerts, clock=lambda: 0.0),
        autostart=False,
    )
    try:
        for _ in range(4):
            pipeline.tick_once()
        jpeg = pipeline.snapshot_jpeg("cam-demo")
        assert jpeg is not None and jpeg[:2] == b"\xff\xd8"
        ring = pipeline._rings["cam-demo"]
        raw = ring.preview(blur=False)
        blurred = ring.preview(blur=True, ksize=9)
        assert raw is not None and blurred is not None
        assert not np.array_equal(raw, blurred)
    finally:
        pipeline.stop()
        store.close()
