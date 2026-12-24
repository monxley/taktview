from __future__ import annotations

from pathlib import Path

import pytest

from taktview.config import DetectorConfig
from taktview.detector import OnnxDetector
from taktview.model_guard import (
    ModelGuardError,
    ModelManifest,
    sha256_file,
    verify_onnx_model,
    write_manifest,
)


def _write_model(tmp_path: Path, payload: bytes = b"onnx-bytes") -> tuple[Path, str]:
    path = tmp_path / "detector.onnx"
    path.write_bytes(payload)
    return path, sha256_file(path)


def test_missing_manifest_is_fail_closed(tmp_path: Path) -> None:
    path, _digest = _write_model(tmp_path)
    with pytest.raises(ModelGuardError, match="no license manifest"):
        verify_onnx_model(path)


def test_disallowed_licenses_are_refused(tmp_path: Path) -> None:
    path, digest = _write_model(tmp_path)
    for license_name in ("AGPL-3.0", "GPL-3.0", "PML-1.0"):
        write_manifest(
            tmp_path / "detector.onnx.manifest.json",
            ModelManifest(name="bad", license=license_name, sha256=digest, family="custom"),
        )
        with pytest.raises(ModelGuardError, match="license"):
            verify_onnx_model(path)


def test_ultralytics_and_pml_variants_are_refused(tmp_path: Path) -> None:
    path, digest = _write_model(tmp_path)
    write_manifest(
        tmp_path / "detector.onnx.manifest.json",
        ModelManifest(
            name="yolov8n",
            license="Apache-2.0",
            sha256=digest,
            family="ultralytics",
        ),
    )
    with pytest.raises(ModelGuardError, match="Ultralytics"):
        verify_onnx_model(path)
    write_manifest(
        tmp_path / "detector.onnx.manifest.json",
        ModelManifest(
            name="rfdetr-xl",
            license="Apache-2.0",
            sha256=digest,
            family="rfdetr",
            variant="xl",
        ),
    )
    with pytest.raises(ModelGuardError, match="PML 1.0"):
        verify_onnx_model(path)


def test_checksum_mismatch_is_fail_closed(tmp_path: Path) -> None:
    path, digest = _write_model(tmp_path)
    write_manifest(
        tmp_path / "detector.onnx.manifest.json",
        ModelManifest(name="rfdetr-nano", license="Apache-2.0", sha256=digest, family="rfdetr"),
    )
    path.write_bytes(b"tampered")
    with pytest.raises(ModelGuardError, match="SHA-256 mismatch"):
        verify_onnx_model(path)


def test_allowed_manifest_passes_and_onnx_loader_uses_guard(tmp_path: Path) -> None:
    path, digest = _write_model(tmp_path)
    write_manifest(
        tmp_path / "detector.onnx.manifest.json",
        ModelManifest(
            name="rfdetr-nano",
            license="Apache-2.0",
            sha256=digest,
            family="rfdetr",
            variant="nano",
        ),
    )
    manifest = verify_onnx_model(path, digest)
    assert manifest.license == "Apache-2.0"
    config = DetectorConfig(backend="onnx", onnx_path=str(path), onnx_sha256="00" * 32)
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        OnnxDetector(config)
