"""Privacy-by-design guards.

Frames may live in RAM for inference and on-demand zone setup snapshots.
They must not be written to disk while privacy_mode is enabled (the default).
Optional recording is a separate opt-in and stays off unless an operator enables it.
"""

from __future__ import annotations

from pathlib import Path

FRAME_SUFFIXES = {
    ".jpg",
    ".jpeg",
    ".png",
    ".bmp",
    ".webp",
    ".tif",
    ".tiff",
    ".mp4",
    ".avi",
    ".mkv",
    ".tktv.enc",
}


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


def scan_persisted_frames(root: Path, ignore_roots: list[Path] | None = None) -> list[Path]:
    """Return image/video files under root. Used by tests and health checks."""
    found: list[Path] = []
    if not root.exists():
        return found
    ignored = [path.resolve() for path in (ignore_roots or [])]
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        resolved = path.resolve()
        if any(resolved == item or item in resolved.parents for item in ignored):
            continue
        suffix = path.suffix.lower()
        if (
            suffix in FRAME_SUFFIXES
            or path.name.endswith(".tktv.enc")
            or path.name.startswith("sample-")
            and path.suffix.lower() == ".bin"
        ):
            found.append(path)
    return found
