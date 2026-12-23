"""Pluggable detectors: mock/demo, OpenCV motion, and Apache-2.0 ONNX Runtime."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from taktview.config import DetectorConfig
from taktview.models import Detection
from taktview.synthetic import scene_detections

logger = logging.getLogger(__name__)


class Detector(Protocol):
    name: str

    def detect(self, frame: np.ndarray, elapsed_s: float) -> list[Detection]: ...


class MockDetector:
    """Deterministic scripted detections aligned with the synthetic scene."""

    name = "mock"

    def __init__(self, station_ids: list[str] | None = None) -> None:
        self.station_ids = station_ids or ["station-a", "station-b"]

    def detect(self, frame: np.ndarray, elapsed_s: float) -> list[Detection]:
        del frame
        return scene_detections(elapsed_s, self.station_ids)


class MotionDetector:
    """OpenCV background-subtraction baseline. Emits person-like blobs only."""

    name = "motion"

    def __init__(self, min_area_frac: float = 0.01) -> None:
        self.min_area_frac = min_area_frac
        self._subtractor = cv2.createBackgroundSubtractorMOG2(
            history=120, varThreshold=24, detectShadows=False
        )

    def detect(self, frame: np.ndarray, elapsed_s: float) -> list[Detection]:
        del elapsed_s
        mask = self._subtractor.apply(frame)
        _, mask = cv2.threshold(mask, 200, 255, cv2.THRESH_BINARY)
        kernel = np.ones((3, 3), dtype=np.uint8)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        h, w = frame.shape[:2]
        min_area = self.min_area_frac * w * h
        detections: list[Detection] = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if area < min_area:
                continue
            x, y, bw, bh = cv2.boundingRect(contour)
            detections.append(
                Detection(
                    label="person",
                    confidence=min(0.99, area / (w * h) * 8.0),
                    bbox=(x / w, y / h, (x + bw) / w, (y + bh) / h),
                )
            )
        return detections


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_sha256(path: Path, expected: str) -> None:
    expected = expected.strip().lower()
    if not expected:
        return
    actual = sha256_file(path)
    if actual != expected:
        raise ValueError(f"SHA-256 mismatch for {path}: expected {expected}, got {actual}")


class OnnxDetector:
    """COCO-class ONNX detector for Apache-2.0 exports (RF-DETR / D-FINE / RT-DETR).

    Supported output layouts:
    - DETR: pred_logits [B,Q,C] + pred_boxes [B,Q,4] (cx, cy, w, h, normalized)
    - packed: boxes [N,4], scores [N], labels [N]
    - RT-DETR-style: labels, boxes, scores tensors
    """

    name = "onnx"

    def __init__(self, config: DetectorConfig) -> None:
        import onnxruntime as ort

        path = Path(config.onnx_path)
        if not path.exists():
            raise FileNotFoundError(
                f"ONNX model not found at {path}. Export an Apache-2.0 detector "
                "(RF-DETR Nano/Small/Medium/Large, D-FINE, or RT-DETR). "
                "Do not use Ultralytics YOLO weights (AGPL-3.0)."
            )
        verify_sha256(path, config.onnx_sha256)
        self.config = config
        self.session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        shape = self.session.get_inputs()[0].shape
        self.input_h = int(shape[2]) if isinstance(shape[2], int) else 640
        self.input_w = int(shape[3]) if isinstance(shape[3], int) else 640
        self.person_ids = set(config.person_class_ids)
        self.phone_ids = set(config.phone_class_ids)

    def detect(self, frame: np.ndarray, elapsed_s: float) -> list[Detection]:
        del elapsed_s
        blob = self._preprocess(frame)
        outputs = self.session.run(None, {self.input_name: blob})
        return decode_onnx_outputs(
            outputs,
            person_ids=self.person_ids,
            phone_ids=self.phone_ids,
            confidence=self.config.confidence,
        )

    def _preprocess(self, frame: np.ndarray) -> np.ndarray:
        resized = cv2.resize(frame, (self.input_w, self.input_h))
        rgb = cv2.cvtColor(resized, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
        chw = np.transpose(rgb, (2, 0, 1))
        return np.expand_dims(chw, 0)


def decode_onnx_outputs(
    outputs: list[np.ndarray],
    person_ids: set[int],
    phone_ids: set[int],
    confidence: float,
) -> list[Detection]:
    arrays = [np.asarray(item) for item in outputs]
    if len(arrays) >= 2 and arrays[0].ndim == 3 and arrays[1].ndim == 3:
        return _decode_detr(arrays[0], arrays[1], person_ids, phone_ids, confidence)
    if len(arrays) >= 3:
        return _decode_packed(arrays, person_ids, phone_ids, confidence)
    if len(arrays) == 1 and arrays[0].ndim == 3:
        # Some exports concatenate [x1,y1,x2,y2,score,class]
        return _decode_concat(arrays[0], person_ids, phone_ids, confidence)
    logger.warning("unrecognized ONNX output layout: %s", [a.shape for a in arrays])
    return []


def _label_for(class_id: int, person_ids: set[int], phone_ids: set[int]) -> str | None:
    if class_id in person_ids:
        return "person"
    if class_id in phone_ids:
        return "cell phone"
    return None


def _decode_detr(
    logits: np.ndarray,
    boxes: np.ndarray,
    person_ids: set[int],
    phone_ids: set[int],
    confidence: float,
) -> list[Detection]:
    logits = logits[0]
    boxes = boxes[0]
    # softmax over classes
    shifted = logits - logits.max(axis=-1, keepdims=True)
    exp = np.exp(shifted)
    probs = exp / exp.sum(axis=-1, keepdims=True)
    detections: list[Detection] = []
    for idx in range(probs.shape[0]):
        class_id = int(np.argmax(probs[idx]))
        score = float(probs[idx, class_id])
        if score < confidence:
            continue
        label = _label_for(class_id, person_ids, phone_ids)
        if label is None:
            continue
        cx, cy, w, h = [float(v) for v in boxes[idx][:4]]
        detections.append(
            Detection(
                label=label,
                confidence=score,
                bbox=(cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0),
            )
        )
    return detections


def _decode_packed(
    arrays: list[np.ndarray],
    person_ids: set[int],
    phone_ids: set[int],
    confidence: float,
) -> list[Detection]:
    boxes, scores, labels = arrays[0], arrays[1], arrays[2]
    boxes = np.squeeze(boxes)
    scores = np.squeeze(scores)
    labels = np.squeeze(labels)
    if boxes.ndim == 1:
        boxes = boxes.reshape(1, -1)
        scores = np.asarray([scores])
        labels = np.asarray([labels])
    detections: list[Detection] = []
    for box, score, class_id in zip(boxes, scores, labels, strict=False):
        score_f = float(score)
        if score_f < confidence:
            continue
        label = _label_for(int(class_id), person_ids, phone_ids)
        if label is None:
            continue
        x1, y1, x2, y2 = [float(v) for v in box[:4]]
        detections.append(Detection(label=label, confidence=score_f, bbox=(x1, y1, x2, y2)))
    return detections


def _decode_concat(
    packed: np.ndarray,
    person_ids: set[int],
    phone_ids: set[int],
    confidence: float,
) -> list[Detection]:
    rows = packed[0]
    detections: list[Detection] = []
    for row in rows:
        if row.shape[0] < 6:
            continue
        x1, y1, x2, y2, score, class_id = [float(v) for v in row[:6]]
        if score < confidence:
            continue
        label = _label_for(int(class_id), person_ids, phone_ids)
        if label is None:
            continue
        detections.append(Detection(label=label, confidence=score, bbox=(x1, y1, x2, y2)))
    return detections


def build_detector(config: DetectorConfig, station_ids: list[str] | None = None) -> Detector:
    backend = config.backend
    if backend in {"mock", "demo"}:
        return MockDetector(station_ids=station_ids)
    if backend == "motion":
        return MotionDetector()
    if backend == "onnx":
        return OnnxDetector(config)
    raise ValueError(f"unknown detector backend: {backend}")
