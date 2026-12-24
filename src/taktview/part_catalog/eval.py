"""Honest catalog metrics from labeled cycles or deterministic vector fixtures."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from taktview.part_catalog.embeddings import EmbeddingMatcher, l2_normalize

SKU_A = "sku-a"
SKU_B = "sku-b"
REF_A = l2_normalize(np.array([1.0, 0.0, 0.0], dtype=np.float32))
REF_B = l2_normalize(np.array([0.0, 1.0, 0.0], dtype=np.float32))
REF_A_SIDE = l2_normalize(np.array([0.92, 0.08, 0.05], dtype=np.float32))
REF_B_SIDE = l2_normalize(np.array([0.07, 0.93, 0.04], dtype=np.float32))


def _cycle_timestamp(value: object) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        return float(value)
    text = str(value).replace("Z", "+00:00")
    try:
        return float(text)
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.timestamp()


def load_manifest(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSONL at line {line_no}") from exc
        if not isinstance(item, dict):
            raise ValueError(f"manifest line {line_no} must be a JSON object")
        rows.append(item)
    if not rows:
        raise ValueError("manifest contains no cycles")
    return rows


def build_synthetic_cycles(cycles: int = 25, seed: int = 7) -> list[dict[str, Any]]:
    if cycles < 1:
        raise ValueError("cycles must be >= 1")
    rng = np.random.default_rng(seed)
    rows: list[dict[str, Any]] = []
    for index in range(cycles):
        true_sku = SKU_A if index % 2 == 0 else SKU_B
        center = REF_A if true_sku == SKU_A else REF_B
        noise = rng.normal(0.0, 0.03, size=3).astype(np.float32)
        query = l2_normalize(center + noise)
        # Deterministic hard cases so metrics are computed, not assumed perfect.
        if index in {4, 11, 18}:
            query = l2_normalize(np.array([0.55, 0.55, 0.62], dtype=np.float32))
        elif index in {7, 21}:
            query = REF_B if true_sku == SKU_A else REF_A
        rows.append(
            {
                "cycle_id": f"syn-{index:02d}",
                "sku": true_sku,
                "query": query.astype(float).tolist(),
                "timestamp": float(index) * 3.0,
                "count_true": 1,
            }
        )
    return rows


def _predict_rows(
    rows: list[dict[str, Any]],
    *,
    threshold: float,
    duplicate_window_s: float,
) -> list[dict[str, Any]]:
    needs_match = any("query" in row and "predicted_sku" not in row for row in rows)
    matcher: EmbeddingMatcher | None = None
    if needs_match:
        matcher = EmbeddingMatcher(
            similarity_threshold=threshold,
            duplicate_window_s=duplicate_window_s,
        )
        matcher.enroll(SKU_A, REF_A)
        matcher.enroll(SKU_A, REF_A_SIDE)
        matcher.enroll(SKU_B, REF_B)
        matcher.enroll(SKU_B, REF_B_SIDE)
        extra_refs = [row for row in rows if row.get("enroll_sku") and row.get("enroll_vector")]
        for row in extra_refs:
            matcher.enroll(
                str(row["enroll_sku"]), np.asarray(row["enroll_vector"], dtype=np.float32)
            )

    predicted: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if matcher is not None and "query" in row:
            result = matcher.match(
                np.asarray(row["query"], dtype=np.float32),
                timestamp=_cycle_timestamp(row.get("timestamp")),
            )
            item["predicted_sku"] = result.sku
            item["score"] = result.score
            item["count_pred"] = 1 if result.counted else 0
        else:
            pred = row.get("predicted_sku")
            item["predicted_sku"] = None if pred in {"", None} else str(pred)
            if "count_pred" not in item:
                item["count_pred"] = 1 if item["predicted_sku"] else 0
        if "count_true" not in item:
            item["count_true"] = 1 if item.get("sku") else 0
        predicted.append(item)
    return predicted


def compute_metrics(rows: list[dict[str, Any]]) -> dict[str, float | int]:
    true_positive = 0
    false_positive = 0
    false_negative = 0
    abs_count_error = 0.0
    for row in rows:
        truth = row.get("sku")
        pred = row.get("predicted_sku")
        truth_label = None if truth in {"", None} else str(truth)
        pred_label = None if pred in {"", None} else str(pred)
        if pred_label is not None and pred_label == truth_label:
            true_positive += 1
        else:
            if pred_label is not None:
                false_positive += 1
            if truth_label is not None:
                false_negative += 1
        abs_count_error += abs(float(row.get("count_pred", 0)) - float(row.get("count_true", 0)))
    precision = (
        true_positive / (true_positive + false_positive)
        if (true_positive + false_positive)
        else 0.0
    )
    recall = (
        true_positive / (true_positive + false_negative)
        if (true_positive + false_negative)
        else 0.0
    )
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    cycles = len(rows)
    return {
        "cycles": cycles,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "precision": float(precision),
        "recall": float(recall),
        "f1": float(f1),
        "count_mae": float(abs_count_error / cycles) if cycles else 0.0,
    }


def evaluate_rows(
    rows: list[dict[str, Any]],
    *,
    threshold: float = 0.80,
    duplicate_window_s: float = 1.5,
) -> dict[str, float | int]:
    predicted = _predict_rows(rows, threshold=threshold, duplicate_window_s=duplicate_window_s)
    return compute_metrics(predicted)
