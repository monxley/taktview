"""Consent-gated local dataset collector. Disabled and fail-closed by default."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ALLOWED_METADATA_KEYS = frozenset({"station_id", "sku", "label", "timestamp"})
BIOMETRIC_KEY_MARKERS = (
    "face",
    "person",
    "biometric",
    "identity",
    "operator_id",
    "employee",
    "rating",
)
REMOTE_SCHEMES = frozenset(
    {"http", "https", "s3", "gs", "ftp", "ftps", "azure", "abfs", "abfss", "wasb", "wasbs"}
)
SAMPLE_PREFIX = "sample-"
METADATA_NAME = "metadata.jsonl"


class CollectorConsentError(RuntimeError):
    """Raised when collection is attempted without explicit local-only consent."""


class CollectorPathError(ValueError):
    """Raised when the collector is pointed at a remote or invalid path."""


class CollectorMetadataError(ValueError):
    """Raised when metadata includes biometric, face, or otherwise disallowed fields."""


def resolve_local_directory(directory: str | Path) -> Path:
    raw = str(directory).strip()
    if not raw:
        raise CollectorPathError("dataset directory must be a non-empty local path")
    parsed = urlparse(raw)
    if parsed.scheme.lower() in REMOTE_SCHEMES or "://" in raw:
        raise CollectorPathError("dataset directory must be a local filesystem path")
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        raise CollectorPathError("dataset directory must be a local filesystem path")
    path = Path(raw).expanduser()
    if path.as_posix().startswith("//"):
        raise CollectorPathError("dataset directory must be a local filesystem path")
    return path


def sanitize_metadata(metadata: Mapping[str, Any] | None) -> dict[str, str]:
    payload = dict(metadata or {})
    cleaned: dict[str, str] = {}
    for key, value in payload.items():
        lowered = str(key).strip().lower()
        if any(marker in lowered for marker in BIOMETRIC_KEY_MARKERS):
            raise CollectorMetadataError(
                f"metadata field '{key}' is not allowed: biometric, person, and face fields "
                "are rejected"
            )
        if lowered not in ALLOWED_METADATA_KEYS:
            raise CollectorMetadataError(
                f"metadata field '{key}' is not allowed; use station_id, sku, label, timestamp"
            )
        if value is None:
            continue
        cleaned[lowered] = str(value)
    return cleaned


def _parse_timestamp(value: str | None, fallback: float) -> float:
    if not value:
        return fallback
    text = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return fallback
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


class LocalDatasetCollector:
    """Write labeled crops to a local directory after explicit dual consent."""

    def __init__(
        self,
        directory: str | Path,
        *,
        enabled: bool = False,
        acknowledged_local_only: bool = False,
        max_files: int = 1000,
        max_bytes: int = 50_000_000,
        max_age_days: int = 30,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.directory = resolve_local_directory(directory)
        self.enabled = enabled
        self.acknowledged_local_only = acknowledged_local_only
        self.max_files = max_files
        self.max_bytes = max_bytes
        self.max_age_days = max_age_days
        self._clock = clock or time.time
        self._seq = self._existing_seq()

    def write(self, payload: bytes, metadata: Mapping[str, Any] | None = None) -> Path:
        if not self.enabled or not self.acknowledged_local_only:
            raise CollectorConsentError(
                "local dataset collection is disabled; set enabled=True and "
                "acknowledged_local_only=True to write samples"
            )
        if not payload:
            raise ValueError("sample payload must not be empty")
        record_meta = sanitize_metadata(metadata)
        self.directory.mkdir(parents=True, exist_ok=True)
        now = self._clock()
        self._seq += 1
        filename = f"{SAMPLE_PREFIX}{self._seq:06d}.bin"
        path = self.directory / filename
        path.write_bytes(payload)
        timestamp = record_meta.get("timestamp") or datetime.fromtimestamp(now, tz=UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        record = {
            **record_meta,
            "timestamp": timestamp,
            "filename": filename,
            "bytes": len(payload),
            "_unix": _parse_timestamp(timestamp, now),
        }
        records = self._load_records()
        records.append(record)
        self._write_records(records)
        self._prune()
        if not path.exists():
            raise RuntimeError("sample was pruned immediately after write")
        return path

    def _existing_seq(self) -> int:
        if not self.directory.exists():
            return 0
        highest = 0
        for path in self.directory.glob(f"{SAMPLE_PREFIX}*.bin"):
            stem = path.stem.removeprefix(SAMPLE_PREFIX)
            if stem.isdigit():
                highest = max(highest, int(stem))
        return highest

    def _metadata_path(self) -> Path:
        return self.directory / METADATA_NAME

    def _load_records(self) -> list[dict[str, Any]]:
        path = self._metadata_path()
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if "_unix" not in item:
                item["_unix"] = _parse_timestamp(str(item.get("timestamp") or ""), self._clock())
            records.append(item)
        return records

    def _write_records(self, records: list[dict[str, Any]]) -> None:
        lines = []
        for item in records:
            public = {key: value for key, value in item.items() if not str(key).startswith("_")}
            lines.append(json.dumps(public, sort_keys=True))
        text = "\n".join(lines)
        if text:
            text += "\n"
        self._metadata_path().write_text(text, encoding="utf-8")

    def _prune(self) -> None:
        records = self._load_records()
        records.sort(
            key=lambda item: (float(item.get("_unix", 0.0)), str(item.get("filename", "")))
        )
        cutoff = self._clock() - (self.max_age_days * 24 * 3600)
        kept: list[dict[str, Any]] = []
        for item in records:
            filename = str(item.get("filename", ""))
            sample = self.directory / filename
            unix = float(item.get("_unix", 0.0))
            if unix < cutoff:
                if sample.exists():
                    sample.unlink()
                continue
            kept.append(item)
        while len(kept) > self.max_files:
            oldest = kept.pop(0)
            sample = self.directory / str(oldest.get("filename", ""))
            if sample.exists():
                sample.unlink()
        total = sum(int(item.get("bytes", 0)) for item in kept)
        while kept and total > self.max_bytes:
            oldest = kept.pop(0)
            total -= int(oldest.get("bytes", 0))
            sample = self.directory / str(oldest.get("filename", ""))
            if sample.exists():
                sample.unlink()
        self._write_records(kept)
