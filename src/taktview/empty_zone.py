"""Empty-zone / 5S baseline check against an operator-captured reference."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from taktview.catalog import decode_reference_image
from taktview.config import StationConfig
from taktview.geometry import polygon_bbox
from taktview.recording.paths import RecordingPathError, resolve_storage_dir

SAFE_STATION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_REF_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\.png$")


class EmptyZoneError(ValueError):
    """Raised when an empty-zone reference path or upload is invalid."""


def validate_station_id(station_id: str) -> str:
    if not SAFE_STATION_ID.fullmatch(station_id):
        raise EmptyZoneError("invalid station id")
    return station_id


def resolve_empty_zone_dir(ref_dir: str, data_dir: str | Path) -> Path:
    try:
        return resolve_storage_dir(ref_dir, data_dir)
    except RecordingPathError as exc:
        raise EmptyZoneError(str(exc).replace("storage_dir", "empty_zone_ref_dir")) from exc


def reference_path(root: Path, station_id: str) -> Path:
    validate_station_id(station_id)
    name = f"{station_id}.png"
    if not SAFE_REF_NAME.fullmatch(name):
        raise EmptyZoneError("invalid reference filename")
    resolved_root = root.resolve()
    candidate = (resolved_root / name).resolve()
    if candidate.parent != resolved_root:
        raise EmptyZoneError("empty-zone reference path escaped data/")
    if candidate.exists() and candidate.is_symlink():
        raise EmptyZoneError("empty-zone reference path escaped data/")
    return candidate


def crop_zone(frame: np.ndarray, polygon: list[tuple[float, float]]) -> np.ndarray:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = polygon_bbox(polygon)
    xa, ya = max(0, int(x1 * w)), max(0, int(y1 * h))
    xb, yb = min(w, max(xa + 1, int(x2 * w) + 1)), min(h, max(ya + 1, int(y2 * h) + 1))
    crop = frame[ya:yb, xa:xb].copy()
    if crop.size == 0:
        return crop
    mask = np.zeros(crop.shape[:2], dtype=np.uint8)
    points = np.array(
        [[int(round(x * w)) - xa, int(round(y * h)) - ya] for x, y in polygon],
        dtype=np.int32,
    )
    if len(points) >= 3:
        cv2.fillPoly(mask, [points], 255)
    crop[mask == 0] = 0
    return crop


def polygon_mask(
    frame: np.ndarray, polygon: list[tuple[float, float]], crop_shape: tuple[int, int]
) -> np.ndarray:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = polygon_bbox(polygon)
    xa, ya = max(0, int(x1 * w)), max(0, int(y1 * h))
    mask = np.zeros(crop_shape, dtype=np.uint8)
    points = np.array(
        [[int(round(x * w)) - xa, int(round(y * h)) - ya] for x, y in polygon],
        dtype=np.int32,
    )
    if len(points) >= 3:
        cv2.fillPoly(mask, [points], 255)
    if mask.shape != crop_shape:
        resized = cv2.resize(mask, (crop_shape[1], crop_shape[0]), interpolation=cv2.INTER_NEAREST)
        mask = np.asarray(resized, dtype=np.uint8)
    return mask


def changed_area_fraction(
    current: np.ndarray,
    reference: np.ndarray,
    pixel_delta: int,
) -> float:
    if current.size == 0 or reference.size == 0:
        return 0.0
    resized = cv2.resize(current, (reference.shape[1], reference.shape[0]))
    gray_a = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
    gray_b = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
    # Illumination-normalize with a local median so a global light shift is ignored.
    blur_a = cv2.medianBlur(gray_a, 5)
    blur_b = cv2.medianBlur(gray_b, 5)
    norm_a = cv2.subtract(gray_a, blur_a)
    norm_b = cv2.subtract(gray_b, blur_b)
    delta = cv2.absdiff(norm_a, norm_b)
    raw = cv2.absdiff(gray_a, gray_b)
    changed = ((delta >= max(8, pixel_delta // 2)) | (raw >= pixel_delta)).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    opened = cv2.morphologyEx(changed, cv2.MORPH_OPEN, kernel)
    mask = (gray_b > 0) | (gray_a > 0)
    denom = int(np.count_nonzero(mask)) or 1
    return float(np.count_nonzero(opened[mask])) / float(denom)


class EmptyZoneStore:
    def __init__(self, root: Path, max_upload_bytes: int = 2_000_000) -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_upload_bytes = max_upload_bytes
        self._index_path = self.root / "index.json"

    def has_reference(self, station_id: str) -> bool:
        path = reference_path(self.root, station_id)
        return path.is_file()

    def load_reference(self, station_id: str) -> np.ndarray | None:
        path = reference_path(self.root, station_id)
        if not path.is_file():
            return None
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        return image

    def save_image(self, station_id: str, image: np.ndarray) -> Path:
        if image.size == 0:
            raise EmptyZoneError("empty-zone snapshot is empty")
        path = reference_path(self.root, station_id)
        ok, encoded = cv2.imencode(".png", image)
        if not ok:
            raise EmptyZoneError("could not store empty-zone reference")
        path.write_bytes(encoded.tobytes())
        self._touch_index(station_id)
        return path

    def save_upload(
        self,
        station_id: str,
        payload: bytes,
        content_type: str | None,
        filename: str,
    ) -> Path:
        image = decode_reference_image(payload, content_type, filename, self.max_upload_bytes)
        return self.save_image(station_id, image)

    def save_upload_cropped(
        self,
        station_id: str,
        payload: bytes,
        content_type: str | None,
        filename: str,
        polygon: list[tuple[float, float]],
    ) -> Path:
        image = decode_reference_image(payload, content_type, filename, self.max_upload_bytes)
        return self.save_image(station_id, crop_zone(image, polygon))

    def metadata(self, station_id: str) -> dict[str, object]:
        path = reference_path(self.root, station_id)
        return {
            "station_id": station_id,
            "has_reference": path.is_file(),
            "filename": path.name if path.is_file() else "",
        }

    def _touch_index(self, station_id: str) -> None:
        payload: dict[str, object] = {"stations": []}
        if self._index_path.exists():
            try:
                loaded = json.loads(self._index_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    payload = loaded
            except json.JSONDecodeError:
                payload = {"stations": []}
        raw_stations = payload.get("stations", [])
        stations = (
            [item for item in raw_stations if item != station_id]
            if isinstance(raw_stations, list)
            else []
        )
        stations.append(station_id)
        payload["stations"] = stations
        tmp = self._index_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        tmp.replace(self._index_path)


@dataclass
class EmptyZoneTransition:
    obstructed: bool
    duration_s: float
    area_fraction: float
    at: float


class EmptyZoneTracker:
    def __init__(self, station: StationConfig, now: float) -> None:
        self.station = station
        self.state = "unset"
        self.state_entered_at = now
        self._changed_since: float | None = None
        self._clear_since: float | None = now
        self._last_alert_at: float | None = None
        self.last_area_fraction = 0.0
        self.has_reference = False

    def duration_s(self, now: float) -> float:
        return max(0.0, now - self.state_entered_at)

    def update(
        self,
        now: float,
        area_fraction: float | None,
        has_reference: bool,
    ) -> EmptyZoneTransition | None:
        self.has_reference = has_reference
        if not has_reference or area_fraction is None:
            self.state = "unset"
            self.last_area_fraction = 0.0
            return None
        self.last_area_fraction = area_fraction
        obstructed = area_fraction >= self.station.empty_area_threshold
        if obstructed:
            if self._changed_since is None:
                self._changed_since = now
            self._clear_since = None
        else:
            if self._clear_since is None:
                self._clear_since = now
            self._changed_since = None

        changed_for = (now - self._changed_since) if self._changed_since is not None else 0.0
        clear_for = (now - self._clear_since) if self._clear_since is not None else 0.0

        if self.state in {"unset", "clear"}:
            if obstructed and changed_for >= self.station.present_after_s:
                duration = self.duration_s(now)
                self.state = "obstructed"
                self.state_entered_at = now
                if self._cooldown_ready(now):
                    self._last_alert_at = now
                    return EmptyZoneTransition(
                        obstructed=True,
                        duration_s=duration,
                        area_fraction=area_fraction,
                        at=now,
                    )
            elif not obstructed:
                self.state = "clear"
            return None

        if not obstructed and clear_for >= self.station.absent_after_s:
            self.state = "clear"
            self.state_entered_at = now
            return EmptyZoneTransition(
                obstructed=False,
                duration_s=clear_for,
                area_fraction=area_fraction,
                at=now,
            )
        if obstructed and self._cooldown_ready(now):
            self._last_alert_at = now
            return EmptyZoneTransition(
                obstructed=True,
                duration_s=self.duration_s(now),
                area_fraction=area_fraction,
                at=now,
            )
        return None

    def _cooldown_ready(self, now: float) -> bool:
        if self._last_alert_at is None:
            return True
        return (now - self._last_alert_at) >= self.station.alert_cooldown_s
