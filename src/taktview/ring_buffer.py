"""In-memory camera frame ring. Frames never touch disk from this buffer."""

from __future__ import annotations

from collections import deque

import cv2
import numpy as np


class FrameRingBuffer:
    """Fixed-capacity RAM ring of recent frames for one camera."""

    def __init__(self, capacity: int = 8) -> None:
        self.capacity = max(1, int(capacity))
        self._frames: deque[tuple[float, np.ndarray]] = deque(maxlen=self.capacity)

    def push(self, timestamp: float, frame: np.ndarray) -> None:
        self._frames.append((float(timestamp), frame.copy()))

    def latest(self) -> np.ndarray | None:
        if not self._frames:
            return None
        return self._frames[-1][1]

    def latest_at(self) -> float | None:
        if not self._frames:
            return None
        return self._frames[-1][0]

    def __len__(self) -> int:
        return len(self._frames)

    def clear(self) -> None:
        self._frames.clear()

    def preview(self, *, blur: bool = False, ksize: int = 21) -> np.ndarray | None:
        """Return a RAM preview. Optional Gaussian blur never writes to disk."""
        frame = self.latest()
        if frame is None:
            return None
        if not blur:
            return frame
        kernel = int(ksize)
        if kernel % 2 == 0:
            kernel += 1
        kernel = max(3, kernel)
        return cv2.GaussianBlur(frame, (kernel, kernel), 0)
