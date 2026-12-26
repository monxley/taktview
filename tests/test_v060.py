from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from taktview.app import create_app
from taktview.capture import ReconnectingCapture
from taktview.config import CameraConfig, ReconnectConfig, load_config
from taktview.dp import DifferentialPrivacy, UnknownSensitivityError
from taktview.recording.crypto import RecordingCryptoError, decrypt_file, encrypt_file
from tests.authutil import login
from tests.test_capture import FakeClock, FlakyOpener


def test_backoff_resets_only_after_first_valid_frame() -> None:
    clock = FakeClock()
    opener = FlakyOpener()
    camera = CameraConfig(
        id="cam-rtsp",
        name="Line cam",
        source="rtsp://camera.local/stream",
        sample_fps=10,
        reconnect=ReconnectConfig(initial_backoff_s=1.0, max_backoff_s=4.0, multiplier=2.0),
    )
    capture = ReconnectingCapture(camera, opener=opener, clock=clock, sleeper=clock.sleep)
    assert capture.read() is None
    assert capture._backoff > camera.reconnect.initial_backoff_s
    clock.t = 2.0
    frame = capture.read()
    assert frame is not None
    assert capture._backoff == camera.reconnect.initial_backoff_s


def test_unknown_camera_returns_404(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        login(client)
        assert client.get("/api/cameras/missing-cam/snapshot").status_code == 404
        assert client.get("/api/v1/oee").status_code == 200


def test_short_api_token_is_rejected(config_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAKTVIEW_API_TOKEN", "too-short")
    app = create_app(load_config(config_path), config_path, autostart=False)
    with pytest.raises(RuntimeError, match="at least 32"), TestClient(app):
        pass


def test_analytic_gaussian_works_above_epsilon_one() -> None:
    engine = DifferentialPrivacy(epsilon=2.5, delta=1e-5, mechanism="gaussian", seed=4)
    assert engine.gaussian_sigma(1.0) > 0
    sample = engine.privatize(10.0, sensitivity=1.0)
    assert np.isfinite(sample)


def test_unknown_numeric_field_is_rejected() -> None:
    engine = DifferentialPrivacy(epsilon=1.0, delta=0.0, mechanism="laplace", seed=1)
    with pytest.raises(UnknownSensitivityError):
        engine.privatize_mapping({"mystery_metric": 3.0})


def test_encryption_detects_truncated_stream(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"fake-mp4-bytes-" + os.urandom(4096))
    dest = tmp_path / "clip.tktv.enc"
    key = os.urandom(32)
    encrypt_file(
        source,
        dest,
        key,
        filename="clip.mp4",
        station_id="station-a",
        timestamp="2026-12-23T00:00:00Z",
    )
    blob = dest.read_bytes()
    dest.write_bytes(blob[:-20])
    with pytest.raises(RecordingCryptoError):
        decrypt_file(
            dest,
            key,
            expected_filename="clip.mp4",
            expected_station="station-a",
            expected_timestamp="2026-12-23T00:00:00Z",
        )


def test_health_requires_live_frames(config_path: Path) -> None:
    config = load_config(config_path)
    app = create_app(config, config_path, autostart=False)
    with TestClient(app) as client:
        login(client)
        pipeline = app.state.pipeline
        before = pipeline.health_payload()
        assert before["ok"] is False
        pipeline.tick_once()
        after = pipeline.health_payload()
        assert after["ok"] is True
        camera = after["cameras"][0]
        assert camera["state"] == "live"
