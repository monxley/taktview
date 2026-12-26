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
            hits: list[tuple[float, tuple[float, float, float, float]]] = []
            for ref in refs:
                hits.extend(_reference_hits(crop, ref, self._orb))
            threshold = profile.similarity_threshold or self.default_threshold
            for score, local_box in _nms(hits, iou_threshold=0.35):
                if score < threshold:
                    continue
                matches.append(
                    ObjectMatch(
                        profile.id,
                        profile.name,
                        _local_to_frame(local_box, origin, crop.shape, frame.shape),
                        score,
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


def _histogram_vector(image: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV) if image.ndim == 3 else image
    hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
    vec = hist.astype(np.float32).reshape(-1)
    norm = float(np.linalg.norm(vec)) or 1.0
    return vec / norm


class EmbeddingObjectMatcher:
    name = "embedding"

    def __init__(self, config: ObjectCounterConfig, catalog: ObjectCatalog) -> None:
        from taktview.part_catalog.embeddings import EmbeddingMatcher, OnnxEmbeddingBackend

        self.catalog = catalog
        self.threshold = config.similarity_threshold
        self.matcher = EmbeddingMatcher(similarity_threshold=max(0.5, config.similarity_threshold))
        self.backend = None
        path = Path(config.onnx_path)
        if path.is_file():
            try:
                self.backend = OnnxEmbeddingBackend(path)
            except Exception:  # noqa: BLE001
                self.backend = None
        self._localize = OpenCvObjectMatcher(catalog, config.similarity_threshold)
        self._enroll_catalog()

    def _encode(self, image: np.ndarray) -> np.ndarray:
        if self.backend is not None:
            return self.backend.encode(image)
        return _histogram_vector(image)

    def _enroll_catalog(self) -> None:
        for profile in self.catalog.list_profiles():
            for image in self.catalog.load_reference_images(profile.id) or []:
                self.matcher.enroll(profile.id, self._encode(image))

    def match(
        self,
        frame: np.ndarray,
        station_id: str,
        polygon: list[tuple[float, float]],
        profiles: list[ObjectProfile],
        elapsed_s: float,
    ) -> list[ObjectMatch]:
        localized = self._localize.match(frame, station_id, polygon, profiles, elapsed_s)
        names = {profile.id: profile.name for profile in profiles}
        results: list[ObjectMatch] = []
        for hit in localized:
            crop = _crop_norm(frame, hit.bbox)
            if crop.size == 0:
                continue
            matched = self.matcher.match(self._encode(crop), timestamp=elapsed_s)
            if matched.sku is None:
                continue
            results.append(
                ObjectMatch(
                    matched.sku,
                    names.get(matched.sku, hit.object_name),
                    hit.bbox,
                    float(matched.score),
                )
            )
        return results


def build_matcher(config: ObjectCounterConfig, catalog: ObjectCatalog) -> ObjectMatcher:
    if config.backend == "mock":
        return MockObjectMatcher()
    if config.backend == "opencv":
        return OpenCvObjectMatcher(catalog, config.similarity_threshold)
    if config.backend == "onnx":
        return OnnxObjectMatcher(config, catalog)
    if config.backend == "embedding":
        return EmbeddingObjectMatcher(config, catalog)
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
    hits = _reference_hits(crop, reference, orb)
    if not hits:
        return 0.0, None
    score, box = max(hits, key=lambda item: item[0])
    return score, box


def _reference_hits(
    crop: np.ndarray, reference: np.ndarray, orb: cv2.ORB
) -> list[tuple[float, tuple[float, float, float, float]]]:
    boxes = _template_boxes(crop, reference)
    orb_score, orb_box = _orb_homography(crop, reference, orb)
    hits: list[tuple[float, tuple[float, float, float, float]]] = []
    if orb_box is not None:
        hits.append((_score_box(crop, reference, orb_box, orb_score), orb_box))
    for template_score, box in boxes:
        hits.append((_score_box(crop, reference, box, template_score), box))
    return hits


def _score_box(
    crop: np.ndarray,
    reference: np.ndarray,
    box: tuple[float, float, float, float],
    local_score: float,
) -> float:
    ch, cw = crop.shape[:2]
    x1, y1, x2, y2 = box
    xa, ya = max(0, int(x1 * cw)), max(0, int(y1 * ch))
    xb, yb = min(cw, int(x2 * cw) + 1), min(ch, int(y2 * ch) + 1)
    patch = crop[ya:yb, xa:xb]
    if patch.size == 0:
        return 0.0
    hsv_score = _hsv_score(patch, reference)
    aspect_score = _aspect_score(patch, reference)
    return float(0.50 * local_score + 0.30 * hsv_score + 0.20 * aspect_score)


def _nms(
    hits: list[tuple[float, tuple[float, float, float, float]]], iou_threshold: float
) -> list[tuple[float, tuple[float, float, float, float]]]:
    ordered = sorted(hits, key=lambda item: item[0], reverse=True)
    kept: list[tuple[float, tuple[float, float, float, float]]] = []
    for score, box in ordered:
        if any(_iou(box, other) >= iou_threshold for _s, other in kept):
            continue
        kept.append((score, box))
    return kept


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    ix1, iy1 = max(ax1, bx1), max(ay1, by1)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    area_a = max(0.0, ax2 - ax1) * max(0.0, ay2 - ay1)
    area_b = max(0.0, bx2 - bx1) * max(0.0, by2 - by1)
    denom = area_a + area_b - inter
    return inter / denom if denom > 0 else 0.0


def _template_score(
    crop: np.ndarray, reference: np.ndarray
) -> tuple[float, tuple[float, float, float, float] | None]:
    boxes = _template_boxes(crop, reference)
    if not boxes:
        return 0.0, None
    score, box = max(boxes, key=lambda item: item[0])
    return score, box


def _template_boxes(
    crop: np.ndarray, reference: np.ndarray
) -> list[tuple[float, tuple[float, float, float, float]]]:
    if crop.shape[0] < 8 or crop.shape[1] < 8:
        return []
    found: list[tuple[float, tuple[float, float, float, float]]] = []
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
        x, y = max_loc
        found.append((max(0.0, float(max_val)), (x / cw, y / ch, (x + tw) / cw, (y + th) / ch)))
        # Second peak for multi-instance: suppress the winner neighborhood and search again.
        suppressed = result.copy()
        x0, y0 = max(0, x - tw // 2), max(0, y - th // 2)
        suppressed[y0 : y0 + th, x0 : x0 + tw] = 0
        _, second, _, second_loc = cv2.minMaxLoc(suppressed)
        if second >= 0.45:
            sx, sy = second_loc
            found.append(
                (max(0.0, float(second)), (sx / cw, sy / ch, (sx + tw) / cw, (sy + th) / ch))
            )
    return found


def _orb_score(crop: np.ndarray, reference: np.ndarray, orb: cv2.ORB) -> float:
    gray_a = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray_b = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
    _, desc_a = orb.detectAndCompute(gray_a, None)
    _, desc_b = orb.detectAndCompute(gray_b, None)
    if desc_a is None or desc_b is None or len(desc_a) == 0 or len(desc_b) == 0:
        return 0.0
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
    knn = matcher.knnMatch(desc_b, desc_a, k=2)
    good = []
    for pair in knn:
        if len(pair) < 2:
            continue
        first, second = pair
        if first.distance < 0.75 * second.distance:
            good.append(first)
    if len(good) < 4:
        return 0.0
    return min(1.0, len(good) / max(8.0, min(len(desc_a), len(desc_b))))


def _orb_homography(
    crop: np.ndarray, reference: np.ndarray, orb: cv2.ORB
) -> tuple[float, tuple[float, float, float, float] | None]:
    gray_a = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    gray_b = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
    kp_a, desc_a = orb.detectAndCompute(gray_a, None)
    kp_b, desc_b = orb.detectAndCompute(gray_b, None)
    if desc_a is None or desc_b is None or len(desc_a) < 4 or len(desc_b) < 4:
        return 0.0, None
    matcher = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=False)
    knn = matcher.knnMatch(desc_b, desc_a, k=2)
    good = []
    for pair in knn:
        if len(pair) < 2:
            continue
        first, second = pair
        if first.distance < 0.75 * second.distance:
            good.append(first)
    if len(good) < 4:
        return 0.0, None
    src = np.asarray([kp_b[m.queryIdx].pt for m in good], dtype=np.float32).reshape(-1, 1, 2)
    dst = np.asarray([kp_a[m.trainIdx].pt for m in good], dtype=np.float32).reshape(-1, 1, 2)
    matrix, inliers = cv2.findHomography(src, dst, cv2.RANSAC, 4.0)
    if matrix is None or inliers is None:
        return 0.0, None
    inlier_count = int(inliers.sum())
    if inlier_count < 4:
        return 0.0, None
    h, w = reference.shape[:2]
    corners = np.asarray([[0, 0], [w, 0], [w, h], [0, h]], dtype=np.float32).reshape(-1, 1, 2)
    projected = cv2.perspectiveTransform(corners, matrix).reshape(-1, 2)
    xs, ys = projected[:, 0], projected[:, 1]
    ch, cw = crop.shape[:2]
    box = (
        float(min(1.0, max(0.0, float(xs.min()) / cw))),
        float(min(1.0, max(0.0, float(ys.min()) / ch))),
        float(min(1.0, max(0.0, float(xs.max()) / cw))),
        float(min(1.0, max(0.0, float(ys.max()) / ch))),
    )
    score = min(1.0, inlier_count / max(8.0, float(len(good))))
    return score, box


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
