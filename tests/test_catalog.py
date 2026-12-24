"""v0.5 object catalog: embedding match, consent-gated collection, offline eval."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest

from taktview.part_catalog.collector import (
    CollectorConsentError,
    CollectorMetadataError,
    CollectorPathError,
    LocalDatasetCollector,
)
from taktview.part_catalog.embeddings import (
    EmbeddingMatcher,
    ForbiddenModelError,
    OnnxEmbeddingBackend,
    OnnxRuntimeUnavailable,
    check_backend_config,
    l2_normalize,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EVAL_SCRIPT = REPO_ROOT / "scripts" / "eval_catalog.py"


def _unit(*values: float) -> np.ndarray:
    return l2_normalize(np.asarray(values, dtype=np.float32))


def test_multi_angle_enrollment_and_cosine_matching() -> None:
    matcher = EmbeddingMatcher(similarity_threshold=0.90, duplicate_window_s=0.0)
    front = _unit(1.0, 0.0, 0.0)
    side = _unit(0.0, 1.0, 0.0)
    other = _unit(0.0, 0.0, 1.0)
    matcher.enroll("sku-bracket", front)
    matcher.enroll("sku-bracket", side)
    matcher.enroll("sku-washer", other)

    near_side = _unit(0.05, 0.99, 0.02)
    hit = matcher.match(near_side, timestamp=1.0)
    assert hit.sku == "sku-bracket"
    assert hit.score >= 0.90
    assert hit.counted is True
    assert hit.suppressed is False

    miss = matcher.match(_unit(0.7, 0.7, 0.1), timestamp=2.0)
    assert miss.sku is None
    assert miss.counted is False


def test_duplicate_suppression_window() -> None:
    matcher = EmbeddingMatcher(similarity_threshold=0.80, duplicate_window_s=2.0)
    ref = _unit(1.0, 0.0, 0.0)
    matcher.enroll("sku-kit", ref)

    first = matcher.match(ref, timestamp=10.0)
    dup = matcher.match(ref, timestamp=11.0)
    later = matcher.match(ref, timestamp=12.5)

    assert first.counted is True and first.suppressed is False
    assert dup.sku == "sku-kit"
    assert dup.suppressed is True
    assert dup.counted is False
    assert later.counted is True and later.suppressed is False


def test_lazy_onnxruntime_absence(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def guarded(
        name: str,
        globals: dict[str, object] | None = None,
        locals: dict[str, object] | None = None,
        fromlist: tuple[str, ...] = (),
        level: int = 0,
    ) -> object:
        if name == "onnxruntime" or name.startswith("onnxruntime."):
            raise ImportError("simulated missing onnxruntime")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.delitem(sys.modules, "onnxruntime", raising=False)
    monkeypatch.setattr(builtins, "__import__", guarded)

    matcher = EmbeddingMatcher(similarity_threshold=0.5)
    matcher.enroll("sku-a", _unit(1.0, 0.0))
    hit = matcher.match(_unit(0.99, 0.01), timestamp=0.0)
    assert hit.sku == "sku-a"

    with pytest.raises(OnnxRuntimeUnavailable, match="onnxruntime"):
        OnnxEmbeddingBackend(model_path="models/encoder.onnx", model_name="dinov2")


@pytest.mark.parametrize(
    "name",
    [
        "ultralytics",
        "yolov8n",
        "YOLOv5s",
        "yolo11",
        "rf-detr-atto",
        "rf-detr-femto",
        "rf-detr-pico",
        "rf-detr-xl",
        "rf-detr-2xl",
        "models/yolov8.onnx",
        "weights/ultralytics-encoder.onnx",
    ],
)
def test_forbidden_license_name_rejection(name: str) -> None:
    with pytest.raises(ForbiddenModelError):
        check_backend_config(model_name=name, model_path=name)


@pytest.mark.parametrize("name", ["dinov2", "mobilenet_v3", "clip-vit-b32", "models/encoder.onnx"])
def test_allowed_apache_encoder_names(name: str) -> None:
    check_backend_config(model_name=name, model_path=name)


def test_dataset_collector_fail_closed_without_consent(tmp_path: Path) -> None:
    collector = LocalDatasetCollector(tmp_path / "dataset")
    assert collector.enabled is False
    assert collector.acknowledged_local_only is False
    with pytest.raises(CollectorConsentError, match="acknowledged_local_only"):
        collector.write(b"sample-a", {"sku": "sku-a", "station_id": "station-a"})
    assert not (tmp_path / "dataset").exists() or not any((tmp_path / "dataset").iterdir())

    only_enabled = LocalDatasetCollector(tmp_path / "enabled-only", enabled=True)
    with pytest.raises(CollectorConsentError):
        only_enabled.write(b"sample-b", {"sku": "sku-a"})

    only_ack = LocalDatasetCollector(tmp_path / "ack-only", acknowledged_local_only=True)
    with pytest.raises(CollectorConsentError):
        only_ack.write(b"sample-c", {"sku": "sku-a"})


@pytest.mark.parametrize(
    "remote",
    [
        "https://example.invalid/dataset",
        "http://127.0.0.1/collect",
        "s3://bucket/prefix",
        "gs://bucket/prefix",
        "ftp://files.example/data",
    ],
)
def test_dataset_collector_rejects_remote_paths(remote: str) -> None:
    with pytest.raises(CollectorPathError, match="local"):
        LocalDatasetCollector(remote, enabled=True, acknowledged_local_only=True)


def test_dataset_collector_rejects_biometric_metadata(tmp_path: Path) -> None:
    collector = LocalDatasetCollector(
        tmp_path / "dataset",
        enabled=True,
        acknowledged_local_only=True,
    )
    with pytest.raises(CollectorMetadataError, match="biometric|person|face"):
        collector.write(b"crop", {"sku": "sku-a", "person_id": "op-1"})
    with pytest.raises(CollectorMetadataError):
        collector.write(b"crop", {"face_rating": 0.9})


def test_dataset_collector_writes_neutral_jsonl(tmp_path: Path) -> None:
    root = tmp_path / "dataset"
    collector = LocalDatasetCollector(
        root,
        enabled=True,
        acknowledged_local_only=True,
        max_files=10,
        max_bytes=10_000,
        max_age_days=30,
    )
    path = collector.write(
        b"crop-bytes",
        {
            "station_id": "station-a",
            "sku": "sku-bracket",
            "label": "ok",
            "timestamp": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )
    assert path.is_file()
    assert path.read_bytes() == b"crop-bytes"
    lines = (root / "metadata.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert set(record) <= {"station_id", "sku", "label", "timestamp", "filename", "bytes"}
    assert "person_id" not in record
    assert "face" not in json.dumps(record)


def test_retention_prunes_by_count(tmp_path: Path) -> None:
    collector = LocalDatasetCollector(
        tmp_path / "dataset",
        enabled=True,
        acknowledged_local_only=True,
        max_files=2,
        max_bytes=1_000_000,
        max_age_days=365,
    )
    collector.write(b"one", {"sku": "a", "timestamp": "2026-01-01T00:00:00Z"})
    collector.write(b"two", {"sku": "a", "timestamp": "2026-01-01T00:00:01Z"})
    collector.write(b"three", {"sku": "a", "timestamp": "2026-01-01T00:00:02Z"})
    files = sorted(p.name for p in (tmp_path / "dataset").glob("sample-*"))
    assert len(files) == 2
    remaining = (tmp_path / "dataset" / "metadata.jsonl").read_text(encoding="utf-8")
    assert "one" not in remaining
    payloads = [(tmp_path / "dataset" / name).read_bytes() for name in files]
    assert b"one" not in payloads
    assert b"two" in payloads and b"three" in payloads


def test_retention_prunes_by_bytes(tmp_path: Path) -> None:
    collector = LocalDatasetCollector(
        tmp_path / "dataset",
        enabled=True,
        acknowledged_local_only=True,
        max_files=50,
        max_bytes=10,
        max_age_days=365,
    )
    collector.write(b"12345", {"sku": "a", "timestamp": "2026-01-01T00:00:00Z"})
    collector.write(b"67890", {"sku": "a", "timestamp": "2026-01-01T00:00:01Z"})
    collector.write(b"abcde", {"sku": "a", "timestamp": "2026-01-01T00:00:02Z"})
    total = sum(p.stat().st_size for p in (tmp_path / "dataset").glob("sample-*"))
    assert total <= 10
    payloads = [p.read_bytes() for p in (tmp_path / "dataset").glob("sample-*")]
    assert b"12345" not in payloads


def test_retention_prunes_by_age(tmp_path: Path) -> None:
    now = {"value": 1_767_225_600.0}  # 2026-01-01T00:00:00Z

    def clock() -> float:
        return now["value"]

    collector = LocalDatasetCollector(
        tmp_path / "dataset",
        enabled=True,
        acknowledged_local_only=True,
        max_files=50,
        max_bytes=1_000_000,
        max_age_days=2,
        clock=clock,
    )
    collector.write(b"old", {"sku": "a", "timestamp": "2026-01-01T00:00:00Z"})
    now["value"] += 3 * 24 * 3600
    collector.write(b"new", {"sku": "a", "timestamp": "2026-01-04T00:00:00Z"})
    payloads = [p.read_bytes() for p in (tmp_path / "dataset").glob("sample-*")]
    assert payloads == [b"new"]


def test_eval_catalog_synthetic_25_cycles(tmp_path: Path) -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(REPO_ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [
            sys.executable,
            str(EVAL_SCRIPT),
            "--synthetic",
            "--cycles",
            "25",
            "--json",
            "--seed",
            "7",
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["cycles"] == 25
    for key in ("precision", "recall", "f1", "count_mae"):
        assert key in report
        assert isinstance(report[key], float)
    assert 0.0 <= report["precision"] <= 1.0
    assert 0.0 <= report["recall"] <= 1.0
    assert 0.0 <= report["f1"] <= 1.0
    assert report["count_mae"] >= 0.0

    manifest = tmp_path / "cycles.jsonl"
    rows = [
        {
            "cycle_id": f"c{i:02d}",
            "sku": "sku-a" if i % 2 == 0 else "sku-b",
            "predicted_sku": "sku-a" if i % 2 == 0 else "sku-b",
            "count_true": 1,
            "count_pred": 1,
        }
        for i in range(20)
    ]
    rows[0]["predicted_sku"] = "sku-b"
    rows[1]["count_pred"] = 0
    manifest.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    proc2 = subprocess.run(
        [sys.executable, str(EVAL_SCRIPT), "--manifest", str(manifest), "--json"],
        check=False,
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env=env,
    )
    assert proc2.returncode == 0, proc2.stderr
    labeled = json.loads(proc2.stdout)
    assert labeled["cycles"] == 20
    assert labeled["precision"] < 1.0
    assert labeled["count_mae"] > 0.0
