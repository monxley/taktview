"""OpenCV capture with FPS throttling and exponential RTSP reconnect."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from taktview.config import CameraConfig, redact_source, source_kind
from taktview.synthetic import render_frame

logger = logging.getLogger(__name__)

OpenCapture = Callable[[str | int], "CaptureHandle"]


class CaptureHandle(Protocol):
    def isOpened(self) -> bool: ...
    def read(self) -> tuple[bool, np.ndarray | None]: ...
    def release(self) -> None: ...
    def set(self, prop: int, value: float) -> bool: ...


class SyntheticHandle:
    def __init__(self, elapsed_fn: Callable[[], float] | None = None) -> None:
        self._elapsed_fn = elapsed_fn
        self._opened = True
        self._origin = time.monotonic()

    def isOpened(self) -> bool:
        return self._opened

    def read(self) -> tuple[bool, np.ndarray | None]:
        if not self._opened:
            return False, None
        if self._elapsed_fn is not None:
            elapsed = max(0.0, self._elapsed_fn())
        else:
            elapsed = max(0.0, time.monotonic() - self._origin)
        return True, render_frame(elapsed)

    def release(self) -> None:
        self._opened = False

    def set(self, prop: int, value: float) -> bool:
        return True


def default_open_capture(source: str | int) -> CaptureHandle:
    if isinstance(source, str) and source.strip().lower() in {"synthetic", "demo"}:
        return SyntheticHandle(time.monotonic)
    target: str | int
    if isinstance(source, int) or (isinstance(source, str) and source.isdigit()):
        target = int(source)
    else:
        target = str(source)
        if source_kind(source) == "file" and not Path(target).exists():
            raise FileNotFoundError(f"video file not found: {target}")
    cap = cv2.VideoCapture(target)
    return cap


class ReconnectingCapture:
    """Reads frames from one camera, reconnecting with exponential backoff."""

    def __init__(
        self,
        camera: CameraConfig,
        opener: OpenCapture | None = None,
        clock: Callable[[], float] | None = None,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        self.camera = camera
        self._opener = opener or default_open_capture
        self._clock = clock or time.monotonic
        self._sleep = sleeper or time.sleep
        self._handle: CaptureHandle | None = None
        self._backoff = camera.reconnect.initial_backoff_s
        self._next_retry_at = 0.0
        self._last_emit_at: float | None = None
        self.reconnects = 0
        self.errors = 0
        self.frames = 0
        self.last_error: str | None = None
        self.connected = False
        self._fps_window_start = self._clock()
        self._fps_window_frames = 0
        self.fps = 0.0
        self._file_loop = source_kind(camera.source) == "file"

    def open(self) -> bool:
        self.close()
        try:
            handle = self._opener(self.camera.source)
        except Exception as exc:  # noqa: BLE001 — capture backends raise varied errors
            self._fail(f"open failed: {exc}")
            return False
        if handle is None or not handle.isOpened():
            self._fail("capture did not open")
            if handle is not None:
                handle.release()
            return False
        self._handle = handle
        self.connected = True
        self.last_error = None
        self._backoff = self.camera.reconnect.initial_backoff_s
        logger.info("camera %s opened (%s)", self.camera.id, redact_source(self.camera.source))
        return True

    def close(self) -> None:
        if self._handle is not None:
            self._handle.release()
            self._handle = None
        self.connected = False

    def read(self) -> np.ndarray | None:
        """Return the next sampled frame, or None if the source is down."""
        now = self._clock()
        min_interval = 1.0 / self.camera.sample_fps
        if self._last_emit_at is not None and (now - self._last_emit_at) < min_interval:
            remaining = min_interval - (now - self._last_emit_at)
            if remaining > 0:
                self._sleep(remaining)
            now = self._clock()

        if self._handle is None or not self.connected:
            if now < self._next_retry_at:
                return None
            if not self.open():
                self._schedule_retry()
                return None

        assert self._handle is not None
        ok, frame = self._handle.read()
        if (not ok or frame is None) and self._file_loop:
            self._handle.release()
            self._handle = None
            if self.open() and self._handle is not None:
                ok, frame = self._handle.read()

        if not ok or frame is None:
            self._fail("read failed")
            self.close()
            self.reconnects += 1
            self._schedule_retry()
            return None

        self.frames += 1
        self._last_emit_at = self._clock()
        self._update_fps()
        return frame

    def _schedule_retry(self) -> None:
        self._next_retry_at = self._clock() + self._backoff
        self._backoff = min(
            self.camera.reconnect.max_backoff_s,
            self._backoff * self.camera.reconnect.multiplier,
        )

    def _fail(self, message: str) -> None:
        self.errors += 1
        self.connected = False
        self.last_error = message
        logger.warning(
            "camera %s (%s): %s",
            self.camera.id,
            redact_source(self.camera.source),
            message,
        )

    def _update_fps(self) -> None:
        self._fps_window_frames += 1
        elapsed = self._clock() - self._fps_window_start
        if elapsed >= 1.0:
            self.fps = self._fps_window_frames / elapsed
            self._fps_window_start = self._clock()
            self._fps_window_frames = 0
