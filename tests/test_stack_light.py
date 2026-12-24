from __future__ import annotations

import numpy as np

from taktview.config import StationConfig
from taktview.metrics import Metrics
from taktview.stack_light import StackLightTracker, classify_stack_light

ROI = [(0.25, 0.25), (0.75, 0.25), (0.75, 0.75), (0.25, 0.75)]


def _frame(color: tuple[int, int, int], size: int = 80) -> np.ndarray:
    frame = np.zeros((size, size, 3), dtype=np.uint8)
    frame[:, :] = (20, 22, 24)
    frame[20:60, 20:60] = color
    return frame


def _clip(colors: list[tuple[int, int, int]], repeats: int = 4) -> list[np.ndarray]:
    frames: list[np.ndarray] = []
    for color in colors:
        for _ in range(repeats):
            frames.append(_frame(color))
    return frames


def test_hsv_classifies_generated_stack_light_frames() -> None:
    assert classify_stack_light(_frame((30, 30, 220)), ROI)[0] == "red"
    assert classify_stack_light(_frame((20, 210, 230)), ROI)[0] == "yellow"
    assert classify_stack_light(_frame((40, 200, 40)), ROI)[0] == "green"
    assert classify_stack_light(_frame((24, 24, 24)), ROI)[0] == "off"


def test_stack_light_hysteresis_on_synthetic_clip() -> None:
    station = StationConfig(
        id="stack-light-1",
        name="Line stack light",
        camera_id="cam-demo",
        zone_type="stack_light",
        polygon=ROI,
        present_after_s=0.6,
    )
    tracker = StackLightTracker(station, now=0.0)
    now = 0.0
    seen: list[str] = []
    clip = _clip(
        [(40, 200, 40), (20, 210, 230), (30, 30, 220), (24, 24, 24)],
        repeats=6,
    )
    # Brief red flash after green has latched should not flip the state.
    clip.insert(6, _frame((30, 30, 220)))
    for frame in clip:
        tracker.observe(frame, now)
        seen.append(tracker.state)
        now += 0.25
    assert "green" in seen
    assert "yellow" in seen
    assert "red" in seen
    assert seen[-1] == "off"
    metrics = Metrics()
    metrics.set_machine_state("stack-light-1", tracker.state)
    rendered = metrics.render().decode("utf-8")
    assert "taktview_machine_state" in rendered
    assert 'station_id="stack-light-1"' in rendered
