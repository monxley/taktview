from __future__ import annotations

from pathlib import Path

import cv2
import pytest

from taktview.alerts import AlertDispatcher
from taktview.config import load_config
from taktview.metrics import Metrics
from taktview.pipeline import Pipeline
from taktview.privacy import PrivacyViolation, ensure_privacy_mode, scan_persisted_frames
from taktview.storage import EventStore


def test_privacy_mode_required() -> None:
    with pytest.raises(PrivacyViolation):
        ensure_privacy_mode(False)


def test_pipeline_does_not_write_frames(
    config_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
        for _ in range(6):
            pipeline.tick_once()
        jpeg = pipeline.snapshot_jpeg("cam-demo")
        assert jpeg is not None
        assert jpeg[:2] == b"\xff\xd8"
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
    leftovers = [
        path
        for path in tmp_path.rglob("*")
        if path.suffix.lower() in {".jpg", ".png", ".mp4"}
        and "object-catalog" not in path.parts
        and "empty-zone-refs" not in path.parts
    ]
    assert leftovers == []
