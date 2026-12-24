"""Deterministic synthetic shopfloor scene for demo, CI, and tests.

The renderer draws geometric workstation figures, not faces. The mock detector
reads the same timeline so demo mode does not need ONNX weights or a camera.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from taktview.models import Detection

SCENE_PERIOD_S = 48.0
FRAME_WIDTH = 640
FRAME_HEIGHT = 360


@dataclass(frozen=True)
class Actor:
    station: str
    occupied: bool
    working: bool
    phone: bool
    bbox: tuple[float, float, float, float]
    phone_bbox: tuple[float, float, float, float] | None


def _phase(elapsed_s: float, offset_s: float) -> float:
    return (elapsed_s + offset_s) % SCENE_PERIOD_S


def actor_for_station(station_id: str, elapsed_s: float) -> Actor:
    """Scripted occupancy used by both the renderer and the mock detector."""
    if station_id.endswith("b") or station_id.endswith("B"):
        t = _phase(elapsed_s, 10.0)
        box = (0.62, 0.34, 0.82, 0.82)
        phone_box = (0.74, 0.48, 0.80, 0.58)
    else:
        t = _phase(elapsed_s, 0.0)
        box = (0.16, 0.34, 0.36, 0.82)
        phone_box = (0.28, 0.48, 0.34, 0.58)

    # 0-10 work, 10-18 idle, 18-26 absent, 26-36 phone, 36-48 work
    if t < 10.0:
        return Actor(station_id, True, True, False, box, None)
    if t < 18.0:
        return Actor(station_id, True, False, False, box, None)
    if t < 26.0:
        return Actor(station_id, False, False, False, box, None)
    if t < 36.0:
        return Actor(station_id, True, False, True, box, phone_box)
    return Actor(station_id, True, True, False, box, None)


AISLE_BBOX = (0.44, 0.78, 0.56, 0.96)
DWELL_BBOX = (0.03, 0.03, 0.16, 0.14)
STACK_ROI = (0.46, 0.02, 0.54, 0.15)
EMPTY_ROI = (0.83, 0.02, 0.98, 0.15)
STACK_COLORS_BGR = {
    "green": (40, 200, 40),
    "yellow": (20, 210, 230),
    "red": (30, 30, 220),
    "off": (36, 40, 44),
}


def aisle_occupied(elapsed_s: float) -> bool:
    """Scripted walk through the demo danger aisle every 16 seconds."""
    return 4.0 <= (elapsed_s % 16.0) < 10.0


def dwell_occupied(elapsed_s: float) -> bool:
    """Scripted presence in the demo dwell gate."""
    return 2.0 <= (elapsed_s % 20.0) < 10.0


def empty_zone_cluttered(elapsed_s: float) -> bool:
    """Scripted leftover object on the demo empty bench."""
    return 8.0 <= (elapsed_s % 24.0) < 16.0


def stack_light_state(elapsed_s: float) -> str:
    phase = elapsed_s % 32.0
    if phase < 8.0:
        return "green"
    if phase < 16.0:
        return "yellow"
    if phase < 24.0:
        return "red"
    return "off"


def scene_detections(elapsed_s: float, station_ids: list[str] | None = None) -> list[Detection]:
    ids = station_ids or ["station-a", "station-b"]
    detections: list[Detection] = []
    for station_id in ids:
        if "dwell" in station_id:
            continue
        actor = actor_for_station(station_id, elapsed_s)
        if actor.occupied:
            bbox = actor.bbox
            if actor.working:
                sway = 0.012 * float(np.sin(elapsed_s * 6.0))
                bbox = (bbox[0] + sway, bbox[1], bbox[2] + sway, bbox[3])
            detections.append(Detection(label="person", confidence=0.99, bbox=bbox))
        if actor.phone and actor.phone_bbox is not None:
            detections.append(Detection(label="cell phone", confidence=0.97, bbox=actor.phone_bbox))
    if aisle_occupied(elapsed_s):
        detections.append(Detection(label="person", confidence=0.98, bbox=AISLE_BBOX))
    if dwell_occupied(elapsed_s):
        detections.append(Detection(label="person", confidence=0.97, bbox=DWELL_BBOX))
    return detections


def render_frame(
    elapsed_s: float, width: int = FRAME_WIDTH, height: int = FRAME_HEIGHT
) -> np.ndarray:
    """Return a BGR shopfloor frame. No photographic faces are drawn."""
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[:, :] = (28, 32, 36)
    # Floor band
    frame[int(height * 0.72) :, :] = (38, 42, 46)
    _draw_bench(frame, 0.06, 0.18, 0.48, 0.88, (52, 58, 64))
    _draw_bench(frame, 0.52, 0.18, 0.94, 0.88, (52, 58, 64))
    for station_id in ("station-a", "station-b"):
        actor = actor_for_station(station_id, elapsed_s)
        if actor.occupied:
            _draw_worker(frame, actor.bbox, working=actor.working, t=elapsed_s)
        if actor.phone and actor.phone_bbox is not None:
            _draw_phone(frame, actor.phone_bbox)
        kit = kit_bbox(station_id, elapsed_s)
        if kit is not None:
            _draw_kit(frame, kit)
    _draw_bench(frame, 0.40, 0.74, 0.60, 0.98, (48, 36, 36))
    if aisle_occupied(elapsed_s):
        _draw_worker(frame, AISLE_BBOX, working=False, t=elapsed_s)
    _draw_bench(frame, 0.01, 0.01, 0.18, 0.16, (44, 50, 56))
    if dwell_occupied(elapsed_s):
        _draw_worker(frame, DWELL_BBOX, working=False, t=elapsed_s)
    _draw_stack_light(frame, stack_light_state(elapsed_s))
    _draw_bench(frame, 0.82, 0.01, 0.99, 0.16, (50, 56, 62))
    if empty_zone_cluttered(elapsed_s):
        _draw_kit(frame, (0.86, 0.05, 0.95, 0.13))
    return frame


def kit_bbox(station_id: str, elapsed_s: float) -> tuple[float, float, float, float] | None:
    """Demo kit that arrives, dwells, and leaves so counters can increment."""
    offset = 10.0 if station_id.endswith(("b", "B")) else 0.0
    t = _phase(elapsed_s, offset)
    box = (0.70, 0.62, 0.84, 0.76) if station_id.endswith(("b", "B")) else (0.24, 0.62, 0.38, 0.76)
    if 3.0 <= t < 11.0 or 15.0 <= t < 23.0:
        return box
    return None


def render_kit_reference(angle: int = 0) -> np.ndarray:
    """Synthetic object photo for the demo catalog. Not a camera frame."""
    image = np.zeros((96, 96, 3), dtype=np.uint8)
    image[:, :] = (36, 40, 44)
    if angle % 2 == 0:
        image[22:74, 18:78] = (20, 140, 210)
        image[30:40, 26:70] = (16, 110, 180)
    else:
        image[18:78, 28:68] = (20, 140, 210)
        image[26:36, 34:62] = (16, 110, 180)
    return image


def _px(value: float, size: int) -> int:
    return int(round(value * (size - 1)))


def _draw_bench(
    frame: np.ndarray, x1: float, y1: float, x2: float, y2: float, color: tuple[int, int, int]
) -> None:
    h, w = frame.shape[:2]
    xa, ya, xb, yb = _px(x1, w), _px(y1, h), _px(x2, w), _px(y2, h)
    frame[ya:yb, xa:xb] = color
    # Work surface
    surface_y = ya + int((yb - ya) * 0.55)
    frame[surface_y : surface_y + 6, xa:xb] = (70, 78, 86)


def _draw_worker(
    frame: np.ndarray,
    bbox: tuple[float, float, float, float],
    working: bool,
    t: float,
) -> None:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    sway = 0.012 * np.sin(t * 6.0) if working else 0.0
    cx = _px((x1 + x2) / 2.0 + sway, w)
    top = _px(y1, h)
    bot = _px(y2, h)
    body_w = max(8, _px(x2, w) - _px(x1, w))
    # Head (plain circle, no facial features)
    head_r = max(6, body_w // 6)
    _fill_circle(frame, cx, top + head_r + 2, head_r, (168, 176, 184))
    # Torso
    torso_top = top + head_r * 2 + 4
    xa = max(0, cx - body_w // 4)
    xb = min(w, cx + body_w // 4)
    frame[torso_top:bot, xa:xb] = (90, 110, 128)
    if working:
        arm_y = torso_top + 10
        reach = int(8 + 6 * abs(np.sin(t * 8.0)))
        frame[arm_y : arm_y + 4, xb : min(w, xb + reach)] = (168, 176, 184)


def _draw_kit(frame: np.ndarray, bbox: tuple[float, float, float, float]) -> None:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    xa, ya, xb, yb = _px(x1, w), _px(y1, h), _px(x2, w), _px(y2, h)
    frame[ya:yb, xa:xb] = (20, 140, 210)
    mid = ya + max(2, (yb - ya) // 4)
    frame[mid : mid + 3, xa + 3 : max(xa + 4, xb - 3)] = (16, 110, 180)


def _draw_stack_light(frame: np.ndarray, state: str) -> None:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = STACK_ROI
    xa, ya, xb, yb = _px(x1, w), _px(y1, h), _px(x2, w), _px(y2, h)
    frame[ya:yb, xa:xb] = (22, 24, 26)
    color = STACK_COLORS_BGR.get(state, STACK_COLORS_BGR["off"])
    inset_x = max(1, (xb - xa) // 5)
    inset_y = max(1, (yb - ya) // 6)
    frame[ya + inset_y : yb - inset_y, xa + inset_x : xb - inset_x] = color


def _draw_phone(frame: np.ndarray, bbox: tuple[float, float, float, float]) -> None:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = bbox
    xa, ya, xb, yb = _px(x1, w), _px(y1, h), _px(x2, w), _px(y2, h)
    frame[ya:yb, xa:xb] = (40, 180, 220)


def _fill_circle(
    frame: np.ndarray, cx: int, cy: int, radius: int, color: tuple[int, int, int]
) -> None:
    h, w = frame.shape[:2]
    y0, y1 = max(0, cy - radius), min(h, cy + radius + 1)
    x0, x1 = max(0, cx - radius), min(w, cx + radius + 1)
    yy, xx = np.ogrid[y0:y1, x0:x1]
    mask = (yy - cy) ** 2 + (xx - cx) ** 2 <= radius**2
    frame[y0:y1, x0:x1][mask] = color
