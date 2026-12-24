from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "training" / "validate_training_config.py"
EXAMPLE = ROOT / "scripts" / "training" / "train_config.example.yaml"


def _load_validator() -> ModuleType:
    spec = importlib.util.spec_from_file_location("validate_training_config", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


validator = _load_validator()


def _example() -> dict:
    payload = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


def test_example_training_config_is_accepted() -> None:
    accepted = validator.validate_training_config(_example())
    assert accepted["model_family"] == "rfdetr"
    assert accepted["variant"] == "nano"
    assert accepted["deployment_target"] == "jetson_orin_nano_super"


@pytest.mark.parametrize("family", ["ultralytics", "yolov8", "yolo"])
def test_rejects_ultralytics_yolo(family: str) -> None:
    payload = _example()
    payload["model_family"] = family
    with pytest.raises(validator.TrainingConfigError, match="AGPL-3.0"):
        validator.validate_training_config(payload)


@pytest.mark.parametrize("variant", ["atto", "femto", "pico", "xl", "2xl"])
def test_rejects_pml_rfdetr_variants(variant: str) -> None:
    payload = _example()
    payload["variant"] = variant
    with pytest.raises(validator.TrainingConfigError, match="PML 1.0"):
        validator.validate_training_config(payload)


@pytest.mark.parametrize("family", ["dfine", "rtdetr"])
def test_accepts_dfine_and_rtdetr(family: str) -> None:
    payload = _example()
    payload["model_family"] = family
    payload["variant"] = ""
    payload["license"] = "Apache-2.0"
    validator.validate_training_config(payload)


def test_rejects_unknown_class() -> None:
    payload = _example()
    payload["classes"] = ["helmet", "face"]
    with pytest.raises(validator.TrainingConfigError, match="helmet, safety_vest, and forklift"):
        validator.validate_training_config(payload)


def test_rejects_cloud_upload_step() -> None:
    payload = _example()
    payload["cloud_upload"] = {"bucket": "PLACEHOLDER_BUCKET"}
    with pytest.raises(validator.TrainingConfigError, match="Cloud upload"):
        validator.validate_training_config(payload)


def test_rejects_bundled_weights_flag() -> None:
    payload = _example()
    payload["bundle_weights"] = True
    with pytest.raises(validator.TrainingConfigError, match="weights"):
        validator.validate_training_config(payload)


def test_cli_accepts_example_config() -> None:
    assert validator.main([str(EXAMPLE)]) == 0


def test_cli_rejects_missing_file(tmp_path: Path) -> None:
    missing = tmp_path / "missing.yaml"
    assert validator.main([str(missing)]) == 1
