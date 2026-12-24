"""Fail-closed ONNX model license and integrity checks.

Every ONNX load must present a sidecar manifest with an allowed license and a
SHA-256 digest that matches the weights file. Disallowed licenses and families
are refused before ONNX Runtime opens the graph.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ALLOWED_LICENSES = frozenset(
    {
        "apache-2.0",
        "apache 2.0",
        "apache license 2.0",
        "mit",
        "bsd-2-clause",
        "bsd-3-clause",
        "bsd",
        "isc",
        "unlicense",
        "cc0-1.0",
        "cc0",
    }
)
DISALLOWED_LICENSE_MARKERS = (
    "agpl",
    "gpl",
    "pml",
    "sspl",
    "commons clause",
    "proprietary",
)
DISALLOWED_FAMILY_MARKERS = (
    "ultralytics",
    "yolov5",
    "yolov8",
    "yolov9",
    "yolov10",
    "yolov11",
    "yolo11",
    "yolo26",
    "yolo-world",
)
FORBIDDEN_RFDETR_VARIANTS = frozenset({"atto", "femto", "pico", "xl", "2xl", "xxl"})
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


class ModelGuardError(ValueError):
    """Raised when a model must not be loaded."""


@dataclass(frozen=True)
class ModelManifest:
    name: str
    license: str
    sha256: str
    family: str = ""
    variant: str = ""
    source: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "license": self.license,
            "sha256": self.sha256,
            "family": self.family,
            "variant": self.variant,
            "source": self.source,
        }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def default_manifest_candidates(model_path: Path) -> list[Path]:
    return [
        Path(str(model_path) + ".manifest.json"),
        Path(str(model_path) + ".manifest.yaml"),
        model_path.with_suffix(".manifest.json"),
        model_path.with_suffix(".manifest.yaml"),
        model_path.parent / f"{model_path.stem}.manifest.json",
        model_path.parent / f"{model_path.stem}.manifest.yaml",
    ]


def resolve_manifest_path(model_path: Path, configured: str = "") -> Path:
    if configured.strip():
        candidate = Path(configured.strip())
        if not candidate.exists():
            raise ModelGuardError(f"model manifest not found at {candidate}")
        return candidate
    for candidate in default_manifest_candidates(model_path):
        if candidate.exists():
            return candidate
    raise ModelGuardError(
        f"ONNX model {model_path} has no license manifest. "
        "Write a sidecar .manifest.json with license and sha256 before loading."
    )


def load_manifest(path: Path) -> ModelManifest:
    raw_text = path.read_text(encoding="utf-8")
    payload: Any
    if path.suffix.lower() in {".yaml", ".yml"}:
        payload = yaml.safe_load(raw_text)
    else:
        payload = json.loads(raw_text)
    if not isinstance(payload, dict):
        raise ModelGuardError(f"model manifest {path} must be a mapping")
    nested = payload.get("model")
    data = nested if isinstance(nested, dict) else payload
    name = str(data.get("name") or path.stem).strip()
    license_name = str(data.get("license") or "").strip()
    sha256 = str(data.get("sha256") or "").strip().lower()
    family = str(data.get("family") or data.get("preset") or "").strip()
    variant = str(data.get("variant") or "").strip()
    source = str(data.get("source") or "").strip()
    if not license_name:
        raise ModelGuardError(f"model manifest {path} is missing license")
    if not sha256:
        raise ModelGuardError(f"model manifest {path} is missing sha256")
    if not SHA256_HEX.fullmatch(sha256):
        raise ModelGuardError(f"model manifest {path} sha256 must be 64 hex characters")
    return ModelManifest(
        name=name,
        license=license_name,
        sha256=sha256,
        family=family,
        variant=variant,
        source=source,
    )


def _normalize_license(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower())


def assert_license_allowed(manifest: ModelManifest) -> None:
    license_name = _normalize_license(manifest.license)
    for marker in DISALLOWED_LICENSE_MARKERS:
        if marker in license_name:
            raise ModelGuardError(
                f"refusing to load model '{manifest.name}': license '{manifest.license}' "
                "is not allowed (AGPL/GPL/PML and similar licenses are blocked)"
            )
    if license_name not in ALLOWED_LICENSES:
        raise ModelGuardError(
            f"refusing to load model '{manifest.name}': license '{manifest.license}' "
            "is not on the Apache-2.0 / MIT / BSD allow-list"
        )
    haystack = " ".join(
        part.lower() for part in (manifest.name, manifest.family, manifest.variant, manifest.source)
    )
    for marker in DISALLOWED_FAMILY_MARKERS:
        if marker in haystack:
            raise ModelGuardError(
                f"refusing to load model '{manifest.name}': "
                f"family '{manifest.family or manifest.name}' is blocked "
                "(Ultralytics / YOLO weights are AGPL-3.0)"
            )
    variant = manifest.variant.strip().lower()
    family = manifest.family.strip().lower()
    if variant in FORBIDDEN_RFDETR_VARIANTS and (
        not family or "rfdetr" in family or "rf-detr" in family or family == "rf_detr"
    ):
        raise ModelGuardError(
            f"refusing to load model '{manifest.name}': RF-DETR variant '{variant}' "
            "is PML 1.0, not Apache-2.0"
        )
    if any(token in haystack for token in ("rf-detr-atto", "rfdetr-atto", "rf-detr atto")):
        raise ModelGuardError(
            f"refusing to load model '{manifest.name}': RF-DETR Atto/Femto/Pico/XL/2XL "
            "checkpoints are PML 1.0"
        )
    for banned in FORBIDDEN_RFDETR_VARIANTS:
        if f"rf-detr-{banned}" in haystack or f"rfdetr-{banned}" in haystack:
            raise ModelGuardError(
                f"refusing to load model '{manifest.name}': RF-DETR variant '{banned}' "
                "is PML 1.0, not Apache-2.0"
            )


def verify_onnx_model(
    model_path: str | Path,
    expected_sha256: str = "",
    manifest_path: str = "",
) -> ModelManifest:
    """Refuse to load unless license and checksum both pass."""
    path = Path(model_path)
    if not path.exists():
        raise FileNotFoundError(f"ONNX model not found at {path}")
    manifest = load_manifest(resolve_manifest_path(path, manifest_path))
    assert_license_allowed(manifest)
    actual = sha256_file(path)
    if actual != manifest.sha256:
        raise ModelGuardError(
            f"SHA-256 mismatch for {path}: manifest expected {manifest.sha256}, got {actual}"
        )
    configured = expected_sha256.strip().lower()
    if configured:
        if not SHA256_HEX.fullmatch(configured):
            raise ModelGuardError("configured onnx_sha256 must be 64 hex characters")
        if configured != actual:
            raise ModelGuardError(
                f"SHA-256 mismatch for {path}: expected {configured}, got {actual}"
            )
        if configured != manifest.sha256:
            raise ModelGuardError(
                f"configured onnx_sha256 does not match manifest sha256 for {path}"
            )
    return manifest


def write_manifest(path: Path, manifest: ModelManifest) -> None:
    path.write_text(json.dumps(manifest.to_dict(), indent=2) + "\n", encoding="utf-8")
