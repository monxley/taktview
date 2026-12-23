from __future__ import annotations

import numpy as np

from taktview.capture import ReconnectingCapture
from taktview.config import CameraConfig, ReconnectConfig


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class FlakyHandle:
    def __init__(self, owner: FlakyOpener) -> None:
        self.owner = owner
        self.opened = True

    def isOpened(self) -> bool:
        return self.opened

    def read(self) -> tuple[bool, np.ndarray | None]:
        self.owner.reads += 1
        if self.owner.fail_next:
            self.owner.fail_next = False
            return False, None
        frame = np.zeros((12, 16, 3), dtype=np.uint8)
        return True, frame

    def release(self) -> None:
        self.opened = False

    def set(self, prop: int, value: float) -> bool:
        return True


class FlakyOpener:
    def __init__(self) -> None:
        self.opens = 0
        self.reads = 0
        self.fail_next = True

    def __call__(self, source: str | int) -> FlakyHandle:
        self.opens += 1
        return FlakyHandle(self)


def test_reconnect_after_drop_uses_backoff() -> None:
    clock = FakeClock()
    opener = FlakyOpener()
    camera = CameraConfig(
        id="cam-rtsp",
        name="Line cam",
        source="rtsp://camera.local/stream",
        sample_fps=10,
        reconnect=ReconnectConfig(initial_backoff_s=1.0, max_backoff_s=4.0, multiplier=2.0),
    )
    capture = ReconnectingCapture(camera, opener=opener, clock=clock, sleeper=clock.sleep)
    first = capture.read()
    assert first is None
    assert capture.errors >= 1
    assert capture.reconnects >= 1
    # Still inside backoff window.
    clock.t = 0.2
    assert capture.read() is None
    clock.t = 1.5
    frame = capture.read()
    assert frame is not None
    assert opener.opens >= 2
    assert capture.connected is True


def test_fps_throttle_sleeps_between_samples() -> None:
    clock = FakeClock()
    opener = FlakyOpener()
    opener.fail_next = False
    camera = CameraConfig(id="cam", name="Cam", source="synthetic", sample_fps=2.0)
    capture = ReconnectingCapture(camera, opener=opener, clock=clock, sleeper=clock.sleep)
    assert capture.read() is not None
    t_after_first = clock.t
    assert capture.read() is not None
    assert clock.t - t_after_first >= 0.49
