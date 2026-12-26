"""L2-normalized cosine matching and an optional ONNX embedding backend."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import cv2
import numpy as np

FORBIDDEN_NAME_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ultralytics", re.IGNORECASE),
    re.compile(r"yolov?\d", re.IGNORECASE),
    re.compile(r"yolov", re.IGNORECASE),
    re.compile(r"rf-?detr[-_]?(atto|femto|pico|xl|2xl|xxl)", re.IGNORECASE),
)


class ForbiddenModelError(ValueError):
    """Raised when a backend name is a known AGPL-3.0 or PML-1.0 model family."""


class OnnxRuntimeUnavailable(ImportError):
    """Raised when the optional ONNX encoder is requested without onnxruntime."""


class EmbeddingBackend(Protocol):
    def encode(self, image: np.ndarray) -> np.ndarray: ...


@dataclass(frozen=True)
class MatchResult:
    sku: str | None
    score: float
    counted: bool
    suppressed: bool


def l2_normalize(vector: np.ndarray) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(array))
    if norm == 0.0:
        return array
    return array / norm


def cosine_similarity(left: np.ndarray, right: np.ndarray) -> float:
    a = l2_normalize(left)
    b = l2_normalize(right)
    if a.shape != b.shape:
        raise ValueError("embedding dimensions must match")
    return float(np.dot(a, b))


def check_backend_config(*, model_name: str = "", model_path: str = "") -> None:
    """Refuse known AGPL-3.0 / PML-1.0 encoder or detector names."""
    for raw in (model_name, model_path):
        text = str(raw).strip()
        if not text:
            continue
        for pattern in FORBIDDEN_NAME_PATTERNS:
            if pattern.search(text):
                raise ForbiddenModelError(
                    f"refusing model '{text}': Ultralytics/YOLO names are AGPL-3.0 and "
                    "RF-DETR Atto/Femto/Pico/XL/2XL names are PML 1.0. "
                    "Use an Apache-2.0 or MIT encoder such as DINOv2 or MobileNet."
                )


def import_onnxruntime() -> Any:
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise OnnxRuntimeUnavailable(
            "onnxruntime is not installed; vector matching still works without it"
        ) from exc
    return ort


class OnnxEmbeddingBackend:
    """DINOv2 / MobileNet-style ONNX encoder. Weights are never bundled."""

    def __init__(
        self,
        model_path: str | Path,
        model_name: str = "dinov2",
        session: Any | None = None,
        input_size: int = 224,
    ) -> None:
        check_backend_config(model_name=model_name, model_path=str(model_path))
        self.model_path = Path(model_path)
        self.model_name = model_name
        self.input_size = input_size
        if session is None:
            ort = import_onnxruntime()
            if not self.model_path.is_file():
                raise FileNotFoundError(
                    f"ONNX encoder not found at {self.model_path}. "
                    "Supply an Apache-2.0 or MIT DINOv2/MobileNet export. "
                    "No weights ship with Taktview."
                )
            self.session = ort.InferenceSession(
                str(self.model_path), providers=["CPUExecutionProvider"]
            )
        else:
            self.session = session
        self.input_name = self.session.get_inputs()[0].name

    def encode(self, image: np.ndarray) -> np.ndarray:
        resized = cv2.resize(image, (self.input_size, self.input_size))
        blob = resized.astype(np.float32) / 255.0
        if blob.ndim == 2:
            blob = np.stack([blob, blob, blob], axis=-1)
        chw = np.transpose(blob, (2, 0, 1))[None, ...]
        output = self.session.run(None, {self.input_name: chw})[0]
        return l2_normalize(np.asarray(output, dtype=np.float32))


@dataclass
class EmbeddingMatcher:
    """Multi-angle SKU matcher with cosine threshold and duplicate suppression."""

    similarity_threshold: float = 0.75
    duplicate_window_s: float = 1.5
    _references: dict[str, list[np.ndarray]] = field(default_factory=dict)
    _last_counted: dict[str, float] = field(default_factory=dict)
    _last_seen: dict[str, float] = field(default_factory=dict)

    def enroll(self, sku: str, vector: np.ndarray) -> None:
        cleaned = sku.strip()
        if not cleaned:
            raise ValueError("sku must not be empty")
        self._references.setdefault(cleaned, []).append(l2_normalize(vector))

    def enrolled_skus(self) -> list[str]:
        return sorted(self._references)

    def match(self, vector: np.ndarray, timestamp: float | None = None) -> MatchResult:
        query = l2_normalize(vector)
        best_sku: str | None = None
        best_score = -1.0
        for sku, refs in self._references.items():
            for ref in refs:
                score = cosine_similarity(query, ref)
                if score > best_score:
                    best_score = score
                    best_sku = sku
        if best_sku is None or best_score < self.similarity_threshold:
            return MatchResult(
                sku=None, score=max(0.0, best_score), counted=False, suppressed=False
            )
        suppressed = False
        counted = True
        if timestamp is not None and self.duplicate_window_s > 0.0:
            previous = self._last_counted.get(best_sku)
            # Continuous presence: keep suppressing while the same SKU stays in view.
            if previous is not None and (timestamp - previous) < self.duplicate_window_s:
                suppressed = True
                counted = False
        if timestamp is not None:
            self._last_seen[best_sku] = timestamp
        if counted and timestamp is not None:
            self._last_counted[best_sku] = timestamp
        return MatchResult(
            sku=best_sku,
            score=float(best_score),
            counted=counted,
            suppressed=suppressed,
        )
