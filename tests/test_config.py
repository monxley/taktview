from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from taktview.config import AppConfig, load_config, redact_source


def test_example_config_loads(config_path: Path) -> None:
    cfg = load_config(config_path)
    assert cfg.privacy_mode is True
    assert cfg.recording.enabled is False
    assert cfg.recording.mode == "off"
    assert cfg.recording.compression.audio is False
    assert cfg.detector.backend == "mock"
    assert len(cfg.stations) == 6
    assert cfg.stations[2].zone_type == "danger_zone"
    assert {station.zone_type for station in cfg.stations} >= {
        "workstation",
        "danger_zone",
        "dwell_zone",
        "stack_light",
        "empty_zone",
    }


def test_privacy_mode_false_rejected(example_config_dict: dict) -> None:
    example_config_dict["privacy_mode"] = False
    with pytest.raises(ValidationError):
        AppConfig.model_validate(example_config_dict)


def test_polygon_must_be_normalized(example_config_dict: dict) -> None:
    example_config_dict["stations"][0]["polygon"] = [[0.0, 0.0], [1.2, 0.0], [1.0, 1.0]]
    with pytest.raises(ValidationError):
        AppConfig.model_validate(example_config_dict)


def test_unknown_camera_rejected(example_config_dict: dict) -> None:
    example_config_dict["stations"][0]["camera_id"] = "missing"
    with pytest.raises(ValidationError):
        AppConfig.model_validate(example_config_dict)


def test_redact_rtsp_credentials() -> None:
    assert (
        redact_source("rtsp://admin:secret@cam.local:554/stream")
        == "rtsp://***@cam.local:554/stream"
    )
    assert "secret" not in redact_source("rtsp://admin:secret@cam.local/h264")


def test_invalid_yaml_mapping(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("- just a list\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(path)


def test_roundtrip_example_keys(example_config_dict: dict) -> None:
    dumped = yaml.safe_dump(example_config_dict)
    assert "privacy_mode" in dumped
