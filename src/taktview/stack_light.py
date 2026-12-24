"""HSV stack-light detector with temporal hysteresis."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

from taktview.config import StationConfig
from taktview.geometry import polygon_bbox

StackLightState = Literal["red", "yellow", "green", "off"]
STACK_LIGHT_STATES: tuple[StackLightState, ...] = ("red", "yellow", "green", "off")


def crop_roi(frame: np.ndarray, polygon: list[tuple[float, float]]) -> np.ndarray:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = polygon_bbox(polygon)
    xa, ya = max(0, int(x1 * w)), max(0, int(y1 * h))
    xb, yb = min(w, max(xa + 1, int(x2 * w) + 1)), min(h, max(ya + 1, int(y2 * h) + 1))
    return frame[ya:yb, xa:xb]


def classify_stack_light(
    frame: np.ndarray,
    polygon: list[tuple[float, float]],
    min_saturation: int = 70,
    min_value: int = 70,
    min_fraction: float = 0.12,
) -> tuple[StackLightState, float]:
    """Return the dominant lit color inside the ROI, or off."""
    roi = crop_roi(frame, polygon)
    if roi.size == 0:
        return "off", 0.0
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    hue = hsv[:, :, 0]
    sat = hsv[:, :, 1]
    val = hsv[:, :, 2]
    lit = (sat >= min_saturation) & (val >= min_value)
    total = float(hue.size) or 1.0
    red = lit & ((hue <= 10) | (hue >= 170))
    yellow = lit & (hue >= 18) & (hue <= 38)
    green = lit & (hue >= 40) & (hue <= 90)
    scores = {
        "red": float(np.count_nonzero(red)) / total,
        "yellow": float(np.count_nonzero(yellow)) / total,
        "green": float(np.count_nonzero(green)) / total,
    }
    color, fraction = max(scores.items(), key=lambda item: item[1])
    if fraction < min_fraction:
        return "off", fraction
    return color, fraction  # type: ignore[return-value]


@dataclass
class StackLightTransition:
    previous: StackLightState
    current: StackLightState
    duration_s: float
    at: float


class StackLightTracker:
    def __init__(self, station: StationConfig, now: float) -> None:
        self.station = station
        self.state: StackLightState = "off"
        self.state_entered_at = now
        self._candidate: StackLightState = "off"
        self._candidate_since = now
        self.last_confidence = 0.0

    def duration_s(self, now: float) -> float:
        return max(0.0, now - self.state_entered_at)

    def observe(
        self,
        frame: np.ndarray,
        now: float,
    ) -> StackLightTransition | None:
        polygon = [(float(x), float(y)) for x, y in self.station.polygon]
        observed, confidence = classify_stack_light(
            frame,
            polygon,
            min_saturation=self.station.stack_min_saturation,
            min_value=self.station.stack_min_value,
        )
        self.last_confidence = confidence
        if observed != self._candidate:
            self._candidate = observed
            self._candidate_since = now
            return None
        hold_s = self.station.present_after_s
        if observed == self.state:
            return None
        if (now - self._candidate_since) < hold_s:
            return None
        previous = self.state
        duration = self.duration_s(now)
        self.state = observed
        self.state_entered_at = now
        return StackLightTransition(
            previous=previous, current=observed, duration_s=duration, at=now
        )
