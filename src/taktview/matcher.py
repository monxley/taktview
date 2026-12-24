"""Pluggable object matchers: mock demo, OpenCV descriptors, optional ONNX encoder."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from taktview.catalog import ObjectCatalog, ObjectProfile
from taktview.config import ObjectCounterConfig
from taktview.geometry import polygon_bbox
from taktview.model_guard import ModelGuardError, verify_onnx_model
from taktview.synthetic import kit_bbox


@dataclass(frozen=True)
class ObjectMatch:
    object_id: str
    object_name: str
    bbox: tuple[float, float, float, float]
    confidence: float


class ObjectMatcher(Protocol):
    name: str

    def match(
        self,
        frame: np.ndarray,
        station_id: str,
        polygon: list[tuple[float, float]],
        profiles: list[ObjectProfile],
        elapsed_s: float,
    ) -> list[ObjectMatch]: ...


class MockObjectMatcher:
    name = "mock"

    def match(
        self,
        frame: np.ndarray,
        station_id: str,
        polygon: list[tuple[float, float]],
        profiles: list[ObjectProfile],
        elapsed_s: float,
    ) -> list[ObjectMatch]:
        del frame, polygon
        box = kit_bbox(station_id, elapsed_s)
        if box is None:
            return []
        matches: list[ObjectMatch] = []
        for profile in profiles:
            if station_id in profile.station_ids or not profile.station_ids:
                matches.append(
                    ObjectMatch(profile.id, profile.name, box, 0.99),
                )
        return matches


class OpenCvObjectMatcher:
    name = "opencv"

    def __init__(self, catalog: ObjectCatalog, default_threshold: float = 0.55) -> None:
        self.catalog = catalog
        self.default_threshold = default_threshold
        self._orb = cv2.ORB.create(nfeatures=400)

    def match(
        self,
        frame: np.ndarray,
        station_id: str,
        polygon: list[tuple[float, float]],
        profiles: list[ObjectProfile],
        elapsed_s: float,
    ) -> list[ObjectMatch]:
        del elapsed_s
        crop, origin = _crop_polygon(frame, polygon)
        if crop.size == 0:
            return []
        matches: list[ObjectMatch] = []
        for profile in profiles:
            if profile.station_ids and station_id not in profile.station_ids:
                continue
            refs = self.catalog.load_reference_images(profile.id) or []
            if not refs:
                continue
            best = 0.0
            best_box: tuple[float, float, float, float] | None = None
            for ref in refs:
                score, local_box = _best_reference_hit(crop, ref, self._orb)
                if score > best:
                    best = score
                    best_box = local_box
            threshold = profile.similarity_threshold or self.default_threshold
            if best >= threshold and best_box is not None:
                matches.append(
                    ObjectMatch(
                        profile.id,
                        profile.name,
                        _local_to_frame(best_box, origin, crop.shape, frame.shape),
                        best,
                    )
                )
        return matches


class OnnxObjectMatcher:
    name = "onnx"

    def __init__(self, config: ObjectCounterConfig, catalog: ObjectCatalog) -> None:
        import onnxruntime as ort

        path = Path(config.onnx_path)
        if not path.exists():
            raise FileNotFoundError(
                f"ONNX encoder not found at {path}. Export an Apache-2.0 image encoder "
                "(DINOv2, MobileNet, or CLIP). Do not use Ultralytics/AGPL packages."
            )
        try:
            verify_onnx_model(path, config.onnx_sha256, config.onnx_manifest)
        except ModelGuardError as exc:
            raise ValueError(str(exc)) from exc
        self.catalog = catalog
        self.session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        self.input_name = self.session.get_inputs()[0].name
        self.fallback = OpenCvObjectMatcher(catalog, config.similarity_threshold)
        self.threshold = config.similarity_threshold

    def match(
        self,
        frame: np.ndarray,
        station_id: str,
        polygon: list[tuple[float, float]],
        profiles: list[ObjectProfile],
        elapsed_s: float,
    ) -> list[ObjectMatch]:
        # Localize with the OpenCV matcher, then rescore crops with encoder cosine similarity.
        localized = self.fallback.match(frame, station_id, polygon, profiles, elapsed_s)
        rescored: list[ObjectMatch] = []
        for hit in localized:
            crop = _crop_norm(frame, hit.bbox)
            if crop.size == 0:
                continue
            query = self._encode(crop)
            refs = self.catalog.load_reference_images(hit.object_id) or []
            if not refs:
                continue
            score = max(_cosine(query, self._encode(ref)) for ref in refs)
            if score >= self.threshold:
                rescored.append(ObjectMatch(hit.object_id, hit.object_name, hit.bbox, float(score)))
        return rescored

    def _encode(self, image: np.ndarray) -> np.ndarray:
        blob = cv2.resize(image, (224, 224)).astype(np.float32) / 255.0
        blob = np.transpose(blob, (2, 0, 1))[None, ...]
        output = self.session.run(None, {self.input_name: blob})[0]
        vec = np.asarray(output, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec)) or 1.0
        return vec / norm


def build_matcher(config: ObjectCounterConfig, catalog: ObjectCatalog) -> ObjectMatcher:
    if config.backend == "mock":
        return MockObjectMatcher()
    if config.backend == "opencv":
        return OpenCvObjectMatcher(catalog, config.similarity_threshold)
    if config.backend == "onnx":
        return OnnxObjectMatcher(config, catalog)
    raise ValueError(f"unknown object matcher backend: {config.backend}")


def _crop_polygon(
    frame: np.ndarray, polygon: list[tuple[float, float]]
) -> tuple[np.ndarray, tuple[int, int]]:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = polygon_bbox(polygon)
    xa, ya = max(0, int(x1 * w)), max(0, int(y1 * h))
    xb, yb = min(w, int(x2 * w) + 1), min(h, int(y2 * h) + 1)
    return frame[ya:yb, xa:xb], (xa, ya)


def _crop_norm(frame: np.ndarray, bbox: tuple[float, float, float, float]) -> np.ndarray:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    xa, ya = max(0, int(x1 * w)), max(0, int(y1 * h))
    xb, yb = min(w, int(x2 * w) + 1), min(h, int(y2 * h) + 1)
    return frame[ya:yb, xa:xb]


def _best_reference_hit(
    crop: np.ndarray, reference: np.ndarray, orb: cv2.ORB
) -> tuple[float, tuple[float, float, float, float] | None]:
    template_score, box = _template_score(crop, reference)
    orb_score = _orb_score(crop, reference, orb)
    hsv_score = _hsv_score(crop, reference)
    aspect_score = _aspect_score(crop, reference)
    score = 0.45 * template_score + 0.25 * orb_score + 0.20 * hsv_score + 0.10 * aspect_score
    return float(score), box


def _template_score(
    crop: np.ndarray, reference: np.ndarray
) -> tuple[float, tuple[float, float, float, float] | None]:
    if crop.shape[0] < 8 or crop.shape[1] < 8:
        return 0.0, None
    best = -1.0
    best_box: tuple[float, float, float, float] | None = None
    ch, cw = crop.shape[:2]
    for scale in (0.6, 0.8, 1.0, 1.2):
        tw = max(8, int(reference.shape[1] * scale * cw / max(reference.shape[1], cw)))
        th = max(8, int(reference.shape[0] * scale * ch / max(reference.shape[0], ch)))
        tw, th = min(tw, cw), min(th, ch)
        tmpl = cv2.resize(reference, (tw, th))
        if tmpl.shape[0] > ch or tmpl.shape[1] > cw:
            continue
        result = cv2.matchTemplate(crop, tmpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)
        if max_val > best:
            best = float(max_val)
            x, y = max_loc
            best_box = (x / cw, y / ch, (x + tw) / cw, (y + th) / ch)
    return max(0.0, best), best_box


def _orb_score(crop: np.ndarray, reference: np.ndarray, orb: cv2.ORB) -> float:
    gray_a = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray_b = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
    _, desc_a = orb.detectAndCompute(gray_a, None)
    _, desc_b = orb.detectAndCompute(gray_b, None)
    if desc_a is None or desc_b is None or len(desc_a) == 0 or len(desc_b) == 0:
        return 0.0
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    pairs = matcher.match(desc_a, desc_b)
    if not pairs:
        return 0.0
    good = [pair for pair in pairs if pair.distance < 64]
    return min(1.0, len(good) / max(8.0, min(len(desc_a), len(desc_b))))


def _hsv_score(crop: np.ndarray, reference: np.ndarray) -> float:
    hsv_a = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hsv_b = cv2.cvtColor(reference, cv2.COLOR_BGR2HSV)
    hist_a = cv2.calcHist([hsv_a], [0, 1], None, [24, 24], [0, 180, 0, 256])
    hist_b = cv2.calcHist([hsv_b], [0, 1], None, [24, 24], [0, 180, 0, 256])
    cv2.normalize(hist_a, hist_a)
    cv2.normalize(hist_b, hist_b)
    return float(max(0.0, cv2.compareHist(hist_a, hist_b, cv2.HISTCMP_CORREL)))


def _aspect_score(crop: np.ndarray, reference: np.ndarray) -> float:
    a = crop.shape[1] / max(1, crop.shape[0])
    b = reference.shape[1] / max(1, reference.shape[0])
    return float(max(0.0, 1.0 - abs(a - b) / max(a, b)))


def _local_to_frame(
    local: tuple[float, float, float, float],
    origin: tuple[int, int],
    crop_shape: tuple[int, ...],
    frame_shape: tuple[int, ...],
) -> tuple[float, float, float, float]:
    ch, cw = crop_shape[:2]
    fh, fw = frame_shape[:2]
    ox, oy = origin
    x1, y1, x2, y2 = local
    return (
        (ox + x1 * cw) / fw,
        (oy + y1 * ch) / fh,
        (ox + x2 * cw) / fw,
        (oy + y2 * ch) / fh,
    )


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / ((np.linalg.norm(a) * np.linalg.norm(b)) or 1.0))
