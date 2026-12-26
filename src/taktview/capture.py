"""OpenCV capture with FPS throttling, RTSP timeouts, and exponential reconnect."""

from __future__ import annotations

import logging
import os
import random
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import cv2
import numpy as np

from taktview.config import CameraConfig, redact_source, source_kind
from taktview.synthetic import render_frame

logger = logging.getLogger(__name__)

OpenCapture = Callable[[str | int], "CaptureHandle"]
CameraLinkState = Literal["connecting", "live", "stale", "down"]

OPEN_TIMEOUT_MSEC = 5000
READ_TIMEOUT_MSEC = 5000
_FFMPEG_OPTIONS = "rtsp_transport;tcp|stimeout;5000000|rw_timeout;5000000"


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


def _apply_ffmpeg_timeouts() -> None:
    current = os.environ.get("OPENCV_FFMPEG_CAPTURE_OPTIONS", "").strip()
    if not current:
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = _FFMPEG_OPTIONS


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
        if source_kind(source) == "rtsp":
            _apply_ffmpeg_timeouts()
    cap = cv2.VideoCapture(target)
    for prop_name, value in (
        ("CAP_PROP_OPEN_TIMEOUT_MSEC", float(OPEN_TIMEOUT_MSEC)),
        ("CAP_PROP_READ_TIMEOUT_MSEC", float(READ_TIMEOUT_MSEC)),
    ):
        prop = getattr(cv2, prop_name, None)
        if prop is not None:
            cap.set(prop, value)
    return cap


def sanitize_error(message: str, source: str | int) -> str:
    """Strip RTSP credentials and query strings from capture error text."""
    text = str(message)
    redacted = redact_source(source) if not isinstance(source, int) else f"usb:{source}"
    raw = str(source)
    if raw and raw in text:
        text = text.replace(raw, redacted)
    if "://" in text:
        parts = urlsplit(text) if text.startswith(("rtsp://", "rtsps://")) else None
        if parts is not None:
            host = parts.hostname or ""
            if parts.port:
                host = f"{host}:{parts.port}"
            query = ""
            if parts.query:
                query = urlencode([(key, "***") for key, _ in parse_qsl(parts.query)])
            text = urlunsplit((parts.scheme, host, parts.path, query, ""))
        else:
            text = redact_source(text)
    return text


class ReconnectingCapture:
    """Reads frames from one camera, reconnecting with exponential backoff."""

    def __init__(
        self,
        camera: CameraConfig,
        opener: OpenCapture | None = None,
        clock: Callable[[], float] | None = None,
        sleeper: Callable[[float], None] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.camera = camera
        self._opener = opener or default_open_capture
        self._clock = clock or time.monotonic
        self._sleep = sleeper or time.sleep
        self._rng = rng or random.Random()
        self._handle: CaptureHandle | None = None
        self._backoff = camera.reconnect.initial_backoff_s
        self._next_retry_at = 0.0
        self._last_emit_at: float | None = None
        self.reconnects = 0
        self.errors = 0
        self.frames = 0
        self.last_error: str | None = None
        self.connected = False
        self.last_frame_at: float | None = None
        self._got_valid_frame = False
        self._fps_window_start = self._clock()
        self._fps_window_frames = 0
        self.fps = 0.0
        self._file_loop = source_kind(camera.source) == "file"
        self.state: CameraLinkState = "connecting"

    def frame_age_s(self, now: float | None = None) -> float | None:
        if self.last_frame_at is None:
            return None
        stamp = self._clock() if now is None else now
        return max(0.0, stamp - self.last_frame_at)

    def stale_after_s(self) -> float:
        return max(1.5, 3.0 / max(self.camera.sample_fps, 0.2))

    def refresh_state(self, now: float | None = None) -> CameraLinkState:
        stamp = self._clock() if now is None else now
        if self.connected and self.last_frame_at is not None:
            age = stamp - self.last_frame_at
            self.state = "stale" if age > self.stale_after_s() else "live"
        elif self.connected:
            self.state = "connecting"
        elif self.frames > 0 or self.errors > 0:
            self.state = "down"
        else:
            self.state = "connecting"
        return self.state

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
        self.state = "connecting"
        logger.info("camera %s opened (%s)", self.camera.id, redact_source(self.camera.source))
        return True

    def close(self) -> None:
        if self._handle is not None:
            self._handle.release()
            self._handle = None
        self.connected = False
        if self.state == "live":
            self.state = "down"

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
                self.refresh_state(now)
                return None
            if not self.open():
                self._schedule_retry()
                self.refresh_state()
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
            self.refresh_state()
            return None

        self.frames += 1
        stamped = self._clock()
        self._last_emit_at = stamped
        self.last_frame_at = stamped
        if not self._got_valid_frame:
            self._got_valid_frame = True
            self._backoff = self.camera.reconnect.initial_backoff_s
        self._update_fps()
        self.state = "live"
        return frame

    def _schedule_retry(self) -> None:
        jitter = self._rng.uniform(0.0, 0.25 * self._backoff)
        self._next_retry_at = self._clock() + self._backoff + jitter
        self._backoff = min(
            self.camera.reconnect.max_backoff_s,
            self._backoff * self.camera.reconnect.multiplier,
        )

    def _fail(self, message: str) -> None:
        self.errors += 1
        self.connected = False
        self.last_error = sanitize_error(message, self.camera.source)
        self.state = "down"
        logger.warning(
            "camera %s (%s): %s",
            self.camera.id,
            redact_source(self.camera.source),
            self.last_error,
        )

    def _update_fps(self) -> None:
        self._fps_window_frames += 1
        elapsed = self._clock() - self._fps_window_start
        if elapsed >= 1.0:
            self.fps = self._fps_window_frames / elapsed
            self._fps_window_start = self._clock()
            self._fps_window_frames = 0


class CameraReader:
    """Dedicated capture thread with a latest-frame slot (drop-old)."""

    def __init__(self, capture: ReconnectingCapture) -> None:
        self.capture = capture
        self._lock = threading.Lock()
        self._latest: np.ndarray | None = None
        self._latest_at: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name=f"taktview-capture-{self.capture.camera.id}",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
            self._thread = None
        self.capture.close()

    def take_latest(self) -> np.ndarray | None:
        with self._lock:
            frame = self._latest
            self._latest = None
            return frame

    def peek_latest(self) -> np.ndarray | None:
        with self._lock:
            return None if self._latest is None else self._latest

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                frame = self.capture.read()
            except Exception:  # noqa: BLE001
                logger.exception("camera %s reader failed", self.capture.camera.id)
                self._stop.wait(0.2)
                continue
            if frame is None:
                self._stop.wait(0.05)
                continue
            with self._lock:
                self._latest = frame
                self._latest_at = self.capture.last_frame_at
