"""Pydantic configuration loaded from YAML."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

from taktview.privacy import PrivacyViolation, ensure_privacy_mode

DetectorBackend = Literal["mock", "demo", "motion", "onnx", "rfdetr", "dfine", "rtdetr"]
DetectorPreset = Literal["custom", "rfdetr", "dfine", "rtdetr"]
DetectorProvider = Literal["cpu", "openvino", "cuda"]
RfDetrVariant = Literal["nano", "small", "medium", "large"]
ZoneType = Literal[
    "workstation",
    "danger_zone",
    "dwell_zone",
    "stack_light",
    "empty_zone",
]
RecordingMode = Literal["off", "event", "continuous"]
RecordingCodec = Literal["h264", "h265", "mjpeg", "copy", "libx264", "libx265"]
RecordingPreset = Literal["ultrafast", "veryfast", "fast", "medium"]
RecordingScale = Literal["", "640x360", "1280x720", "1920x1080"]
FlowMode = Literal["dense", "sparse"]
DpMechanism = Literal["laplace", "gaussian"]
FORBIDDEN_RFDETR_VARIANTS = frozenset({"atto", "femto", "pico", "xl", "2xl", "xxl"})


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
    recording: RecordingOverride | None = None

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
    zone_type: ZoneType = "workstation"
    present_after_s: float = Field(default=2.0, ge=0)
    absent_after_s: float = Field(default=60.0, ge=0)
    phone_after_s: float = Field(default=12.0, ge=0)
    idle_after_s: float = Field(default=90.0, ge=0)
    motion_threshold: float = Field(default=0.02, ge=0)
    alert_cooldown_s: float = Field(default=120.0, ge=0)
    operator_label: str = ""
    recording: RecordingOverride | None = None
    empty_area_threshold: float = Field(default=0.12, ge=0.0, le=1.0)
    empty_pixel_delta: int = Field(default=28, ge=1, le=255)
    stack_min_saturation: int = Field(default=70, ge=0, le=255)
    stack_min_value: int = Field(default=70, ge=0, le=255)

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("station name must not be empty")
        return cleaned

    @field_validator("polygon")
    @classmethod
    def polygon_normalized(cls, value: list[tuple[float, float]]) -> list[tuple[float, float]]:
        if len(value) < 3:
            raise ValueError("polygon must have at least 3 vertices")
        for x, y in value:
            if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError("polygon coordinates must be normalized to 0..1")
        return value


class ObjectCounterConfig(BaseModel):
    backend: Literal["mock", "opencv", "onnx", "embedding"] = "mock"
    catalog_dir: str = "data/object-catalog"
    min_dwell_s: float = Field(default=2.0, ge=0)
    exit_grace_s: float = Field(default=1.2, ge=0)
    cooldown_s: float = Field(default=1.0, ge=0)
    max_match_dist: float = Field(default=0.08, ge=0)
    similarity_threshold: float = Field(default=0.55, ge=0, le=1)
    max_references: int = Field(default=8, ge=1, le=16)
    max_upload_bytes: int = Field(default=2_000_000, ge=1024)
    onnx_path: str = "models/encoder.onnx"
    onnx_sha256: str = ""
    onnx_manifest: str = ""


class DetectorConfig(BaseModel):
    backend: DetectorBackend = "mock"
    preset: DetectorPreset = "custom"
    variant: str = ""
    provider: DetectorProvider = "cpu"
    onnx_path: str = "models/detector.onnx"
    onnx_sha256: str = ""
    onnx_manifest: str = ""
    confidence: float = Field(default=0.45, ge=0.0, le=1.0)
    person_class_ids: list[int] = Field(default_factory=lambda: [0])
    phone_class_ids: list[int] = Field(default_factory=lambda: [67])

    @model_validator(mode="after")
    def validate_onnx_preset(self) -> DetectorConfig:
        backend = self.backend
        preset = self.preset
        if backend in {"rfdetr", "dfine", "rtdetr"}:
            preset = backend
            object.__setattr__(self, "preset", preset)
        variant = self.variant.strip().lower()
        object.__setattr__(self, "variant", variant)
        if variant in FORBIDDEN_RFDETR_VARIANTS:
            raise ValueError(
                f"RF-DETR variant '{variant}' is PML 1.0, not Apache-2.0. "
                "Use nano, small, medium, or large only."
            )
        if preset == "rfdetr" and variant and variant not in {"nano", "small", "medium", "large"}:
            raise ValueError("RF-DETR variant must be nano, small, medium, or large")
        if backend in {"onnx", "rfdetr", "dfine", "rtdetr"} and not self.onnx_path.strip():
            raise ValueError("onnx_path is required for the ONNX detector")
        return self


class TelegramAlertConfig(BaseModel):
    bot_token_env: str = "TAKTVIEW_TELEGRAM_BOT_TOKEN"
    chat_id_env: str = "TAKTVIEW_TELEGRAM_CHAT_ID"


class WebhookAlertConfig(BaseModel):
    url_env: str = "TAKTVIEW_WEBHOOK_URL"


class AlertConfig(BaseModel):
    telegram: TelegramAlertConfig = Field(default_factory=TelegramAlertConfig)
    webhook: WebhookAlertConfig = Field(default_factory=WebhookAlertConfig)


class CompressionConfig(BaseModel):
    enabled: bool = True
    codec: RecordingCodec = "h264"
    preset: RecordingPreset = "veryfast"
    crf: int = Field(default=28, ge=18, le=40)
    bitrate_kbps: int | None = Field(default=None, ge=64, le=50000)
    max_fps: int | None = Field(default=None, ge=1, le=60)
    scale: RecordingScale = ""
    audio: bool = False

    @field_validator("codec")
    @classmethod
    def codec_allow_list(cls, value: str) -> str:
        allowed = {"h264", "h265", "mjpeg", "copy", "libx264", "libx265"}
        if value not in allowed:
            raise ValueError("codec must be h264, h265, mjpeg, copy, libx264, or libx265")
        return value

    @model_validator(mode="after")
    def audio_stays_off_unless_explicit(self) -> CompressionConfig:
        if self.audio:
            # Shopfloor audio is never captured silently; the flag must be explicit.
            object.__setattr__(self, "audio", True)
        return self


class RetentionConfig(BaseModel):
    max_age_hours: int = Field(default=168, ge=1, le=8760)
    max_disk_mb: int = Field(default=10240, ge=16, le=1_048_576)
    cleanup_interval_seconds: int = Field(default=60, ge=5, le=3600)


class EncryptionConfig(BaseModel):
    enabled: bool = False
    algorithm: Literal["aes-256-gcm"] = "aes-256-gcm"


class RecordingConfig(BaseModel):
    enabled: bool = False
    mode: RecordingMode = "off"
    pre_event_seconds: int = Field(default=10, ge=0, le=120)
    post_event_seconds: int = Field(default=20, ge=1, le=300)
    segment_seconds: int = Field(default=60, ge=5, le=600)
    compression: CompressionConfig = Field(default_factory=CompressionConfig)
    retention: RetentionConfig = Field(default_factory=RetentionConfig)
    encryption: EncryptionConfig = Field(default_factory=EncryptionConfig)
    storage_dir: str = "data/recordings"

    @field_validator("storage_dir")
    @classmethod
    def storage_stays_in_data(cls, value: str) -> str:
        from taktview.recording.paths import RecordingPathError, normalize_storage_dir

        try:
            normalize_storage_dir(value)
        except RecordingPathError as exc:
            raise ValueError(str(exc)) from exc
        return value

    @model_validator(mode="after")
    def off_when_disabled(self) -> RecordingConfig:
        if not self.enabled:
            object.__setattr__(self, "mode", "off")
        elif self.mode == "off":
            object.__setattr__(self, "enabled", False)
        return self


class RecordingOverride(BaseModel):
    enabled: bool | None = None
    mode: RecordingMode | None = None
    pre_event_seconds: int | None = Field(default=None, ge=0, le=120)
    post_event_seconds: int | None = Field(default=None, ge=1, le=300)
    segment_seconds: int | None = Field(default=None, ge=5, le=600)
    compression: CompressionConfig | None = None
    retention: RetentionConfig | None = None
    encryption: EncryptionConfig | None = None
    storage_dir: str | None = None

    @field_validator("storage_dir")
    @classmethod
    def storage_stays_in_data(cls, value: str | None) -> str | None:
        if value is None:
            return value
        from taktview.recording.paths import RecordingPathError, normalize_storage_dir

        try:
            normalize_storage_dir(value)
        except RecordingPathError as exc:
            raise ValueError(str(exc)) from exc
        return value


class SpectralTaktConfig(BaseModel):
    enabled: bool = True
    flow_mode: FlowMode = "dense"
    window: int = Field(default=256, ge=16, le=4096)
    min_hz: float = Field(default=0.04, gt=0.0, le=5.0)
    max_hz: float = Field(default=1.5, gt=0.0, le=15.0)
    micro_stoppage_s: float = Field(default=1.5, ge=0.2, le=120.0)
    phase_tolerance: float = Field(default=0.35, ge=0.05, le=1.0)

    @model_validator(mode="after")
    def band_order(self) -> SpectralTaktConfig:
        if self.max_hz <= self.min_hz:
            raise ValueError("spectral_takt.max_hz must be > min_hz")
        return self


class DifferentialPrivacyConfig(BaseModel):
    enabled: bool = False
    mechanism: DpMechanism = "gaussian"
    epsilon: float = Field(default=1.0, gt=0.0, le=100.0)
    delta: float = Field(default=1e-5, ge=0.0, lt=1.0)
    duration_sensitivity: float = Field(default=3600.0, ge=1.0, le=86400.0)
    budget_epsilon: float = Field(default=8.0, gt=0.0, le=1000.0)
    seed: int | None = None

    @model_validator(mode="after")
    def gaussian_needs_delta(self) -> DifferentialPrivacyConfig:
        if self.mechanism == "gaussian" and self.delta <= 0.0:
            raise ValueError("gaussian differential privacy requires delta > 0")
        if self.budget_epsilon < self.epsilon:
            raise ValueError("budget_epsilon must be >= epsilon")
        return self


class AuditChainConfig(BaseModel):
    enabled: bool = True
    path: str = ""


class EdgeConfig(BaseModel):
    ring_buffer_frames: int = Field(default=8, ge=1, le=120)
    debug_preview_blur: bool = False
    debug_preview_blur_ksize: int = Field(default=21, ge=3, le=99)


class ShiftWindow(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    start: str = "06:00"
    end: str = "14:00"
    planned_production_seconds: float = Field(default=28800.0, ge=0)


class ShiftsConfig(BaseModel):
    timezone: str = "UTC"
    windows: list[ShiftWindow] = Field(default_factory=list)


class RetentionEventsConfig(BaseModel):
    max_age_days: int = Field(default=90, ge=1, le=3650)
    max_rows: int = Field(default=500_000, ge=1000, le=10_000_000)


class AppConfig(BaseModel):
    privacy_mode: bool = True
    setup_complete: bool = True
    database_path: str = "data/taktview.db"
    config_writable: bool = True
    detector: DetectorConfig = Field(default_factory=DetectorConfig)
    object_counter: ObjectCounterConfig = Field(default_factory=ObjectCounterConfig)
    alerts: AlertConfig = Field(default_factory=AlertConfig)
    recording: RecordingConfig = Field(default_factory=RecordingConfig)
    spectral_takt: SpectralTaktConfig = Field(default_factory=SpectralTaktConfig)
    differential_privacy: DifferentialPrivacyConfig = Field(
        default_factory=DifferentialPrivacyConfig
    )
    audit_chain: AuditChainConfig = Field(default_factory=AuditChainConfig)
    edge: EdgeConfig = Field(default_factory=EdgeConfig)
    empty_zone_ref_dir: str = "data/empty-zone-refs"
    shifts: ShiftsConfig = Field(default_factory=ShiftsConfig)
    event_retention: RetentionEventsConfig = Field(default_factory=RetentionEventsConfig)
    cameras: list[CameraConfig]
    stations: list[StationConfig]

    @field_validator("empty_zone_ref_dir")
    @classmethod
    def empty_refs_stay_in_data(cls, value: str) -> str:
        from taktview.recording.paths import RecordingPathError, normalize_storage_dir

        try:
            normalize_storage_dir(value)
        except RecordingPathError as exc:
            raise ValueError(str(exc).replace("storage_dir", "empty_zone_ref_dir")) from exc
        return value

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
        names_by_camera: dict[str, set[str]] = {}
        for station in self.stations:
            if station.camera_id not in known:
                raise ValueError(
                    f"station {station.id} references unknown camera {station.camera_id}"
                )
            used = names_by_camera.setdefault(station.camera_id, set())
            key = station.name.casefold()
            if key in used:
                raise ValueError(
                    f"duplicate station name '{station.name}' on camera {station.camera_id}"
                )
            used.add(key)
        if not self.cameras:
            raise ValueError("at least one camera is required")
        data_dir = Path(self.database_path).expanduser().resolve().parent
        from taktview.recording.paths import RecordingPathError, resolve_storage_dir

        try:
            resolve_storage_dir(self.recording.storage_dir, data_dir)
            resolve_storage_dir(self.empty_zone_ref_dir, data_dir)
            for camera in self.cameras:
                if camera.recording and camera.recording.storage_dir:
                    resolve_storage_dir(camera.recording.storage_dir, data_dir)
            for station in self.stations:
                if station.recording and station.recording.storage_dir:
                    resolve_storage_dir(station.recording.storage_dir, data_dir)
        except RecordingPathError as exc:
            raise ValueError(str(exc)) from exc
        return self


def _merge_recording(base: RecordingConfig, override: RecordingOverride | None) -> RecordingConfig:
    if override is None:
        return base
    payload = base.model_dump()
    incoming = override.model_dump(exclude_none=True)
    for key, value in incoming.items():
        payload[key] = value
    merged = RecordingConfig.model_validate(payload)
    if override.enabled is True and override.mode is None and merged.mode == "off":
        merged = merged.model_copy(update={"mode": "continuous"})
    return merged


def resolve_camera_recording(config: AppConfig, camera_id: str) -> RecordingConfig:
    camera = next((item for item in config.cameras if item.id == camera_id), None)
    override = camera.recording if camera is not None else None
    return _merge_recording(config.recording, override)


def resolve_station_recording(config: AppConfig, station_id: str) -> RecordingConfig:
    station = next((item for item in config.stations if item.id == station_id), None)
    if station is None:
        return config.recording
    camera_resolved = resolve_camera_recording(config, station.camera_id)
    return _merge_recording(camera_resolved, station.recording)


CameraConfig.model_rebuild()
StationConfig.model_rebuild()
AppConfig.model_rebuild()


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
    payload = dump_config(config)
    with tmp.open("w", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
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
    if "://" not in text:
        return text
    parts = urlsplit(text)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    netloc = (
        f"***@{host}" if parts.username or parts.password or "@" in (parts.netloc or "") else host
    )
    query = ""
    if parts.query:
        query = urlencode(
            [(key, "***") for key, _pair in parse_qsl(parts.query, keep_blank_values=True)]
        )
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))
