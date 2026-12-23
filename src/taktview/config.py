"""Pydantic configuration loaded from YAML."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from taktview.privacy import PrivacyViolation, ensure_privacy_mode

DetectorBackend = Literal["mock", "demo", "motion", "onnx"]


class ReconnectConfig(BaseModel):
    initial_backoff_s: float = Field(default=1.0, gt=0)
    max_backoff_s: float = Field(default=30.0, gt=0)
    multiplier: float = Field(default=2.0, ge=1.0)

    @model_validator(mode="after")
    def backoff_order(self) -> ReconnectConfig:
        if self.max_backoff_s < self.initial_backoff_s:
            raise ValueError("max_backoff_s must be >= initial_backoff_s")
        return self


class CameraConfig(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    source: str | int
    sample_fps: float = Field(default=3.0, ge=0.2, le=30.0)
    reconnect: ReconnectConfig = Field(default_factory=ReconnectConfig)

    @field_validator("source")
    @classmethod
    def source_not_empty(cls, value: str | int) -> str | int:
        if isinstance(value, str) and not value.strip():
            raise ValueError("camera source must not be empty")
        if isinstance(value, int) and value < 0:
            raise ValueError("USB camera index must be >= 0")
        return value


class StationConfig(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    camera_id: str = Field(min_length=1)
    polygon: list[tuple[float, float]]
    present_after_s: float = Field(default=2.0, ge=0)
    absent_after_s: float = Field(default=60.0, ge=0)
    phone_after_s: float = Field(default=12.0, ge=0)
    idle_after_s: float = Field(default=90.0, ge=0)
    motion_threshold: float = Field(default=0.02, ge=0)
    alert_cooldown_s: float = Field(default=120.0, ge=0)

    @field_validator("polygon")
    @classmethod
    def polygon_normalized(cls, value: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if len(value) < 3:
            raise ValueError("polygon must have at least 3 vertices")
        for x, y in value:
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError("polygon coordinates must be normalized to 0..1")
        return value


class DetectorConfig(BaseModel):
    backend: DetectorBackend = "mock"
    onnx_path: str = "models/detector.onnx"
    onnx_sha256: str = ""
    confidence: float = Field(default=0.45, ge=0.0, le=1.0)
    person_class_ids: list[int] = Field(default_factory=lambda: [0])
    phone_class_ids: list[int] = Field(default_factory=lambda: [67])


class TelegramAlertConfig(BaseModel):
    bot_token_env: str = "TAKTVIEW_TELEGRAM_BOT_TOKEN"
    chat_id_env: str = "TAKTVIEW_TELEGRAM_CHAT_ID"


class WebhookAlertConfig(BaseModel):
    url_env: str = "TAKTVIEW_WEBHOOK_URL"


class AlertConfig(BaseModel):
    telegram: TelegramAlertConfig = Field(default_factory=TelegramAlertConfig)
    webhook: WebhookAlertConfig = Field(default_factory=WebhookAlertConfig)


class AppConfig(BaseModel):
    privacy_mode: bool = True
    database_path: str = "data/taktview.db"
    config_writable: bool = True
    detector: DetectorConfig = Field(default_factory=DetectorConfig)
    alerts: AlertConfig = Field(default_factory=AlertConfig)
    cameras: list[CameraConfig]
    stations: list[StationConfig]

    @model_validator(mode="after")
    def validate_graph(self) -> AppConfig:
        try:
            ensure_privacy_mode(self.privacy_mode)
        except PrivacyViolation as exc:
            raise ValueError(str(exc)) from exc
        camera_ids = [c.id for c in self.cameras]
        if len(camera_ids) != len(set(camera_ids)):
            raise ValueError("camera ids must be unique")
        station_ids = [s.id for s in self.stations]
        if len(station_ids) != len(set(station_ids)):
            raise ValueError("station ids must be unique")
        known = set(camera_ids)
        for station in self.stations:
            if station.camera_id not in known:
                raise ValueError(
                    f"station {station.id} references unknown camera {station.camera_id}"
                )
        if not self.cameras:
            raise ValueError("at least one camera is required")
        return self


def default_config_path() -> Path:
    env = os.environ.get("TAKTVIEW_CONFIG")
    if env:
        return Path(env)
    cwd = Path.cwd()
    for candidate in (
        cwd / "config.yaml",
        cwd / "data" / "config.yaml",
        cwd / "config.example.yaml",
    ):
        if candidate.exists():
            return candidate
    return cwd / "config.example.yaml"


def load_config(path: str | Path | None = None) -> AppConfig:
    config_path = Path(path) if path is not None else default_config_path()
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"config {config_path} must be a mapping")
    return AppConfig.model_validate(raw)


def dump_config(config: AppConfig) -> str:
    payload: dict[str, Any] = config.model_dump(mode="python")
    for station in payload.get("stations", []):
        station["polygon"] = [list(point) for point in station["polygon"]]
    return yaml.safe_dump(payload, sort_keys=False, allow_unicode=True, default_flow_style=False)


def save_config(config: AppConfig, path: str | Path) -> None:
    if not config.config_writable:
        raise PermissionError("config_writable is false; refusing to overwrite config")
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(dump_config(config), encoding="utf-8")
    tmp.replace(target)


def source_kind(source: str | int) -> str:
    if isinstance(source, int) or (isinstance(source, str) and source.isdigit()):
        return "usb"
    text = str(source).strip().lower()
    if text in {"synthetic", "demo"}:
        return "synthetic"
    if text.startswith("rtsp://") or text.startswith("rtsps://"):
        return "rtsp"
    return "file"


def redact_source(source: str | int) -> str:
    """Strip credentials from RTSP URLs before logging."""
    if isinstance(source, int):
        return f"usb:{source}"
    text = str(source)
    if "://" not in text or "@" not in text:
        return text
    scheme, rest = text.split("://", 1)
    creds, host = rest.rsplit("@", 1)
    if ":" in creds:
        return f"{scheme}://***:***@{host}"
    return f"{scheme}://***@{host}"
