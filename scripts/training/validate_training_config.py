#!/usr/bin/env python3
"""Validate a Pro training/export config. Rejects AGPL and PML 1.0 model families."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

ALLOWED_FAMILIES = frozenset({"rfdetr", "dfine", "rtdetr"})
ALLOWED_RFDETR_VARIANTS = frozenset({"nano", "small", "medium", "large"})
FORBIDDEN_RFDETR_VARIANTS = frozenset({"atto", "femto", "pico", "xl", "2xl", "xxl"})
FORBIDDEN_TOKENS = (
    "ultralytics",
    "yolov5",
    "yolov8",
    "yolov11",
    "yolo11",
    "yolo26",
    "yolo",
)
ALLOWED_CLASSES = frozenset({"helmet", "safety_vest", "forklift"})
ALLOWED_TARGETS = frozenset({"jetson_orin_nano_super", "n100"})
FORBIDDEN_UPLOAD_KEYS = frozenset(
    {
        "upload",
        "cloud_upload",
        "wandb",
        "roboflow_upload",
        "s3_upload",
        "gcs_upload",
        "azure_upload",
    }
)


class TrainingConfigError(ValueError):
    """Raised when a training config is incomplete or uses a forbidden model."""


def load_config(path: Path) -> dict[str, Any]:
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise TrainingConfigError("training config must be a YAML mapping")
    return payload


def _walk_strings(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for key, item in value.items():
            found.append(str(key))
            found.extend(_walk_strings(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_walk_strings(item))
    return found


def _reject_forbidden_tokens(payload: dict[str, Any]) -> None:
    blob = " ".join(_walk_strings(payload)).lower().replace("-", "").replace("_", "")
    for token in FORBIDDEN_TOKENS:
        compact = token.replace("-", "").replace("_", "")
        if compact in blob:
            raise TrainingConfigError(
                f"Forbidden detector family '{token}'. "
                "Ultralytics YOLO is AGPL-3.0. Use RF-DETR, D-FINE, or RT-DETR."
            )


def _reject_upload_steps(payload: dict[str, Any]) -> None:
    keys = {str(key).lower() for key in payload}
    nested = payload.get("export")
    if isinstance(nested, dict):
        keys.update(str(key).lower() for key in nested)
    overlap = keys & FORBIDDEN_UPLOAD_KEYS
    if overlap:
        names = ", ".join(sorted(overlap))
        raise TrainingConfigError(f"Cloud upload steps are not allowed: {names}")
    if payload.get("upload_to_cloud") is True:
        raise TrainingConfigError("Cloud upload steps are not allowed")


def validate_training_config(payload: dict[str, Any]) -> dict[str, Any]:
    _reject_forbidden_tokens(payload)
    _reject_upload_steps(payload)

    family = str(payload.get("model_family", "")).strip().lower()
    if family not in ALLOWED_FAMILIES:
        raise TrainingConfigError(
            "model_family must be rfdetr, dfine, or rtdetr (Apache-2.0 / MIT compatible)"
        )

    variant = str(payload.get("variant", "")).strip().lower()
    if family == "rfdetr":
        if variant in FORBIDDEN_RFDETR_VARIANTS:
            raise TrainingConfigError(
                f"RF-DETR variant '{variant}' is PML 1.0, not Apache-2.0. "
                "Use nano, small, medium, or large only."
            )
        if variant not in ALLOWED_RFDETR_VARIANTS:
            raise TrainingConfigError("RF-DETR variant must be nano, small, medium, or large")
    elif variant in FORBIDDEN_RFDETR_VARIANTS:
        raise TrainingConfigError(
            f"RF-DETR variant '{variant}' is PML 1.0 and is not allowed in any family field"
        )

    license_name = str(payload.get("license", "")).strip()
    if license_name not in {"Apache-2.0", "MIT"}:
        raise TrainingConfigError("license must be Apache-2.0 or MIT")

    classes = payload.get("classes")
    if not isinstance(classes, list) or not classes:
        raise TrainingConfigError("classes must be a non-empty list")
    normalized = [str(item).strip().lower() for item in classes]
    unknown = [item for item in normalized if item not in ALLOWED_CLASSES]
    if unknown:
        raise TrainingConfigError(
            "classes may only include helmet, safety_vest, and forklift; "
            f"got {unknown}"
        )

    target = str(payload.get("deployment_target", "")).strip().lower()
    if target not in ALLOWED_TARGETS:
        raise TrainingConfigError(
            "deployment_target must be jetson_orin_nano_super or n100"
        )

    if payload.get("bundle_weights") is True:
        raise TrainingConfigError("This scaffold does not bundle model weights")

    dataset = payload.get("dataset")
    if not isinstance(dataset, dict):
        raise TrainingConfigError("dataset mapping is required")
    if str(dataset.get("format", "")).strip().lower() != "coco":
        raise TrainingConfigError("dataset.format must be coco")

    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="Path to a training YAML file")
    args = parser.parse_args(argv)
    try:
        validate_training_config(load_config(args.config))
    except (OSError, yaml.YAMLError, TrainingConfigError) as exc:
        print(f"invalid training config: {exc}", file=sys.stderr)
        return 1
    print(f"ok: {args.config}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
