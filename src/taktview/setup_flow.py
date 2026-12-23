"""First-run camera probe and source test. Frames stay in RAM."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from taktview.capture import default_open_capture
from taktview.config import source_kind
from taktview.security import validate_camera_source
from taktview.synthetic import render_frame

TEST_TIMEOUT_S = 4.0


def probe_usb_cameras(max_index: int = 5) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for index in range(max_index + 1):
        cap = cv2.VideoCapture(index)
        try:
            if cap is not None and cap.isOpened():
                ok, frame = cap.read()
                if ok and frame is not None:
                    found.append({"index": index, "label": f"USB camera {index}"})
        finally:
            cap.release()
    return found


def test_source(source: str | int, data_dir: str | Path | None = None) -> dict[str, Any]:
    try:
        checked = validate_camera_source(source, data_dir or Path("data"))
    except ValueError as exc:
        return {
            "ok": False,
            "source_kind": "invalid",
            "message": str(exc),
            "preview_jpeg_b64": None,
        }
    kind = source_kind(checked)
    try:
        if kind == "synthetic":
            frame = render_frame(0.0)
        else:
            grabbed = _read_with_timeout(checked)
            if grabbed is None:
                return _fail(kind)
            frame = grabbed
        jpeg = _encode_preview(frame)
        return {
            "ok": True,
            "source_kind": kind,
            "message": "Camera opened. Here is a live preview from memory.",
            "preview_jpeg_b64": jpeg,
        }
    except Exception:  # noqa: BLE001
        return _fail(kind)


def _fail(kind: str) -> dict[str, Any]:
    hints = {
        "usb": "Could not open camera — check the cable or try another USB index.",
        "rtsp": "Could not open camera — check the URL, username/password, or cable.",
        "file": "Could not open video file — check the path and that the file is readable.",
        "synthetic": "Could not start the built-in demo stream.",
    }
    return {
        "ok": False,
        "source_kind": kind,
        "message": hints.get(
            kind, "Could not open camera — check the URL, username/password, or cable."
        ),
        "preview_jpeg_b64": None,
    }


def _read_with_timeout(source: str | int) -> np.ndarray | None:
    def _read() -> np.ndarray | None:
        handle = default_open_capture(source)
        try:
            if not handle.isOpened():
                return None
            ok, frame = handle.read()
            if not ok or frame is None:
                return None
            return frame
        finally:
            handle.release()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(_read)
        try:
            return future.result(timeout=TEST_TIMEOUT_S)
        except FutureTimeout:
            return None


def _encode_preview(frame: np.ndarray) -> str:
    import base64

    ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
    if not ok:
        raise RuntimeError("could not encode preview")
    return base64.b64encode(buf.tobytes()).decode("ascii")
