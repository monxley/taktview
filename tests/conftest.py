from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

os.environ["TAKTVIEW_SKIP_BOOTSTRAP"] = "1"

from taktview.config import AppConfig, load_config

EXAMPLE = Path(__file__).resolve().parents[1] / "config.example.yaml"


@pytest.fixture
def example_config_dict() -> dict:
    return yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))


@pytest.fixture
def config_path(tmp_path: Path, example_config_dict: dict) -> Path:
    payload = dict(example_config_dict)
    payload["database_path"] = str(tmp_path / "taktview.db")
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(payload, sort_keys=False), encoding="utf-8")
    return path


@pytest.fixture
def app_config(config_path: Path) -> AppConfig:
    return load_config(config_path)
