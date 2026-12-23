"""Privacy-by-design guards.

Frames may live in RAM for inference and on-demand zone setup snapshots.
They must not be written to disk while privacy_mode is enabled (the default).
"""

from __future__ import annotations

from pathlib import Path

FRAME_SUFFIXES = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff", ".mp4", ".avi", ".mkv"}


class PrivacyViolation(RuntimeError):
    """Raised when a code path would persist raw frames under privacy_mode."""


def ensure_privacy_mode(privacy_mode: bool) -> None:
    if not privacy_mode:
        raise PrivacyViolation(
            "Taktview MVP requires privacy_mode: true. Raw video persistence is not supported."
        )


def forbid_frame_write(path: str | Path, privacy_mode: bool) -> None:
    ensure_privacy_mode(privacy_mode)
    suffix = Path(path).suffix.lower()
    if suffix in FRAME_SUFFIXES:
        raise PrivacyViolation(f"Refusing to write frame media to disk: {path}")


def scan_persisted_frames(root: Path) -> list[Path]:
    """Return image/video files under root. Used by tests and health checks."""
    found: list[Path] = []
    if not root.exists():
        return found
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in FRAME_SUFFIXES:
            found.append(path)
    return found
