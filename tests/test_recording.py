from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from taktview.app import create_app
from taktview.config import AppConfig, CompressionConfig, load_config
from taktview.metrics import Metrics
from taktview.recording.crypto import (
    RecordingCryptoError,
    decrypt_file,
    encrypt_file,
    load_or_create_key,
)
from taktview.recording.ffmpeg import (
    FFmpegError,
    build_encode_argv,
    build_rtsp_argv,
    ffmpeg_available,
    redact_argv,
)
from taktview.recording.paths import RecordingPathError, resolve_recording_file, resolve_storage_dir
from taktview.recording.retention import prune_recordings
from taktview.recording.service import RecordingService
from taktview.recording.store import RecordingStore
from tests.authutil import csrf_headers, login


def test_recording_off_by_default(config_path: Path) -> None:
    cfg = load_config(config_path)
    assert cfg.recording.enabled is False
    assert cfg.recording.mode == "off"


def test_invalid_codec_and_bounds_rejected(example_config_dict: dict) -> None:
    example_config_dict["recording"] = {"compression": {"codec": "libxvid"}}
    with pytest.raises(ValidationError):
        AppConfig.model_validate(example_config_dict)
    example_config_dict["recording"] = {"pre_event_seconds": -1}
    with pytest.raises(ValidationError):
        AppConfig.model_validate(example_config_dict)
    example_config_dict["recording"] = {"compression": {"crf": 12}}
    with pytest.raises(ValidationError):
        AppConfig.model_validate(example_config_dict)


def test_storage_path_traversal_rejected(example_config_dict: dict, tmp_path: Path) -> None:
    example_config_dict["database_path"] = str(tmp_path / "taktview.db")
    example_config_dict["recording"] = {"storage_dir": "../outside"}
    with pytest.raises(ValidationError):
        AppConfig.model_validate(example_config_dict)
    example_config_dict["recording"] = {"storage_dir": "/tmp/evil"}
    with pytest.raises(ValidationError):
        AppConfig.model_validate(example_config_dict)
    with pytest.raises(RecordingPathError):
        resolve_storage_dir("recordings/../../etc", tmp_path)


def test_ffmpeg_argv_is_allow_listed_and_redacts_credentials(tmp_path: Path) -> None:
    compression = CompressionConfig()
    argv = build_encode_argv(
        width=640,
        height=360,
        fps=4,
        output=tmp_path / "clip.mp4",
        compression=compression,
        encoder="mjpeg",
    )
    assert argv[0] == "ffmpeg"
    assert "pipe:0" in argv
    assert all(";" not in item and "|" not in item for item in argv)
    with pytest.raises(FFmpegError):
        build_rtsp_argv(
            source="rtsp://cam.local/stream; rm -rf /",
            output=tmp_path / "clip.mp4",
            compression=compression,
            segment_seconds=10,
            encoder="copy",
        )
    rtsp = build_rtsp_argv(
        source="rtsp://admin:secret@10.0.0.8:554/stream",
        output=tmp_path / "clip.mp4",
        compression=compression,
        segment_seconds=10,
        encoder="copy",
    )
    redacted = " ".join(redact_argv(rtsp))
    assert "secret" not in redacted
    assert "***" in redacted


def test_aes_round_trip_tamper_and_wrong_key(tmp_path: Path) -> None:
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"fake-mp4-bytes-" + os.urandom(2048))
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
    plain = decrypt_file(
        dest,
        key,
        expected_filename="clip.mp4",
        expected_station="station-a",
        expected_timestamp="2026-12-23T00:00:00Z",
    )
    assert plain == source.read_bytes()
    with pytest.raises(RecordingCryptoError):
        decrypt_file(
            dest,
            os.urandom(32),
            expected_filename="clip.mp4",
            expected_station="station-a",
            expected_timestamp="2026-12-23T00:00:00Z",
        )
    blob = bytearray(dest.read_bytes())
    blob[-1] ^= 0x01
    dest.write_bytes(blob)
    with pytest.raises(RecordingCryptoError):
        decrypt_file(
            dest,
            key,
            expected_filename="clip.mp4",
            expected_station="station-a",
            expected_timestamp="2026-12-23T00:00:00Z",
        )


def test_key_file_created_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAKTVIEW_RECORDING_KEY", raising=False)
    key = load_or_create_key(tmp_path, create=True)
    path = tmp_path / "recording-key.bin"
    assert path.exists()
    assert path.stat().st_mode & 0o777 == 0o600
    assert load_or_create_key(tmp_path, create=False) == key


def test_retention_prunes_by_age_and_quota(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path / "taktview.db")
    root = tmp_path / "recordings"
    root.mkdir()
    now = datetime.now(UTC)
    old = (now - timedelta(hours=200)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    recent = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    samples = (
        ("old.mp4", old, 100),
        ("keep.mp4", recent, 100),
        ("big.mp4", recent, 5000),
    )
    for name, stamp, size in samples:
        (root / name).write_bytes(b"x" * size)
        store.insert(
            {
                "station_id": "station-a",
                "camera_id": "cam-demo",
                "mode": "continuous",
                "start_utc": stamp,
                "end_utc": stamp,
                "size_bytes": size,
                "codec": "mjpeg",
                "compressed": True,
                "encrypted": False,
                "filename": name,
            }
        )
    pruned = prune_recordings(
        store,
        root,
        max_age_hours=168,
        max_disk_mb=1,
        active_names=set(),
        now=now,
    )
    assert pruned >= 1
    assert store.get(1) is None
    remaining = store.active_rows()
    assert all(row["filename"] != "old.mp4" for row in remaining)
    quota_pruned = prune_recordings(
        store,
        root,
        max_age_hours=8760,
        max_disk_mb=0,
        active_names=set(),
        now=now,
    )
    assert quota_pruned >= 1
    assert store.active_rows() == []
    store.close()


def test_active_segment_not_pruned(tmp_path: Path) -> None:
    store = RecordingStore(tmp_path / "taktview.db")
    root = tmp_path / "recordings"
    root.mkdir()
    stamp = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    (root / "active.mp4").write_bytes(b"abc")
    store.insert(
        {
            "station_id": "station-a",
            "camera_id": "cam-demo",
            "mode": "continuous",
            "start_utc": stamp,
            "end_utc": stamp,
            "size_bytes": 3,
            "codec": "mjpeg",
            "compressed": True,
            "encrypted": False,
            "filename": "active.mp4",
        }
    )
    pruned = prune_recordings(
        store,
        root,
        max_age_hours=1,
        max_disk_mb=16,
        active_names={"active.mp4"},
        now=datetime.now(UTC) + timedelta(hours=5),
    )
    assert pruned == 0
    assert (root / "active.mp4").exists()
    store.close()


def test_recording_api_auth_csrf_and_default_off(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app, follow_redirects=False) as client:
        assert client.get("/api/recordings").status_code == 401
        assert client.get("/api/recordings/settings").status_code == 401
        csrf = login(client)
        settings = client.get("/api/recordings/settings")
        assert settings.status_code == 200
        body = settings.json()
        assert body["enabled"] is False
        assert "Recording OFF" in body["banner"]
        denied = client.put("/api/recordings/settings", json={"recording": body["recording"]})
        assert denied.status_code == 403
        listing = client.get("/api/recordings")
        assert listing.status_code == 200
        assert listing.json()["items"] == []
        assert client.get("/metrics").status_code == 200
        assert "taktview_recording_active" in client.get("/metrics").text
        del csrf


def test_recording_settings_enable_and_path_traversal(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        csrf = login(client)
        current = client.get("/api/recordings/settings").json()
        recording = current["recording"]
        recording["enabled"] = True
        recording["mode"] = "event"
        saved = client.put(
            "/api/recordings/settings",
            json={"recording": recording},
            headers=csrf_headers(csrf),
        )
        assert saved.status_code == 200
        assert saved.json()["enabled"] is True
        assert "Recording ON" in saved.json()["banner"]
        bad = dict(recording)
        bad["storage_dir"] = "../escape"
        rejected = client.put(
            "/api/recordings/settings",
            json={"recording": bad},
            headers=csrf_headers(csrf),
        )
        assert rejected.status_code == 422
        missing = client.get("/api/recordings/999/download")
        assert missing.status_code == 404
        traversal = client.get("/api/recordings/../1/download")
        assert traversal.status_code in {401, 404, 422}
        deleted = client.delete("/api/recordings/1", headers=csrf_headers(csrf))
        assert deleted.status_code == 404
        no_csrf = client.delete("/api/recordings/1")
        assert no_csrf.status_code == 403


@pytest.mark.skipif(not ffmpeg_available(), reason="ffmpeg is required for encode tests")
def test_mock_continuous_recording_and_encrypted_download(
    config_path: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TAKTVIEW_RECORDING_KEY", raising=False)
    payload = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    payload["recording"] = {
        "enabled": True,
        "mode": "continuous",
        "segment_seconds": 5,
        "compression": {"enabled": True, "codec": "mjpeg", "audio": False},
        "encryption": {"enabled": True, "algorithm": "aes-256-gcm"},
        "storage_dir": "data/recordings",
    }
    config_path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    cfg = load_config(config_path)
    store = RecordingStore(cfg.database_path)
    service = RecordingService(cfg, store, Metrics(), autostart=False)
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    frame[:, :] = (40, 80, 120)
    for index in range(8):
        service.ingest_frame("cam-demo", frame, now=float(index))
    service.stop()
    rows = store.active_rows()
    assert rows, service.last_error
    row = rows[0]
    assert row["encrypted"] is True
    storage = resolve_storage_dir(cfg.recording.storage_dir, Path(cfg.database_path).parent)
    enc_path = resolve_recording_file(storage, row["filename"])
    assert enc_path.suffix == ".enc" or enc_path.name.endswith(".tktv.enc")
    leftovers = list(storage.glob("*.mp4"))
    assert leftovers == []
    app = create_app(cfg, config_path, autostart=False)
    with TestClient(app) as client:
        csrf = login(client)
        download = client.get(f"/api/recordings/{row['id']}/download")
        assert download.status_code == 200
        assert download.headers["x-content-type-options"] == "nosniff"
        assert download.headers["cache-control"] == "no-store"
        assert "attachment" in download.headers["content-disposition"]
        assert download.content[:4] != b"TKTV"
        deleted = client.delete(f"/api/recordings/{row['id']}", headers=csrf_headers(csrf))
        assert deleted.status_code == 200
    store.close()
    del tmp_path
