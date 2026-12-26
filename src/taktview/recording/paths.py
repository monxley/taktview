"""Canonical path checks so recordings never leave the data directory."""

from __future__ import annotations

import contextlib
import os
import re
from pathlib import Path

SAFE_RECORDING_NAME = re.compile(r"^[A-Za-z0-9._-]{1,180}$")
SAFE_RECORDING_ID = re.compile(r"^[1-9][0-9]{0,11}$")


class RecordingPathError(ValueError):
    """Raised when a recording path would escape the allowed root."""


def data_root_for(database_path: str | Path) -> Path:
    return Path(database_path).expanduser().resolve().parent


def _reject_raw(raw: str) -> None:
    if not raw or raw.strip() != raw:
        raise RecordingPathError("storage_dir must be a non-empty relative path")
    if raw.startswith("~") or raw.startswith("/") or (len(raw) > 1 and raw[1] == ":"):
        raise RecordingPathError("storage_dir must stay inside data/")
    if "\\" in raw or "//" in raw:
        raise RecordingPathError("storage_dir must stay inside data/")
    parts = Path(raw).parts
    if ".." in parts or any(part in {".", ""} for part in parts):
        raise RecordingPathError("storage_dir must stay inside data/")


def normalize_storage_dir(storage_dir: str) -> str:
    _reject_raw(storage_dir)
    parts = Path(storage_dir).parts
    if parts and parts[0] == "data":
        rest = parts[1:]
        if not rest:
            raise RecordingPathError("storage_dir must stay inside data/")
        return str(Path(*rest))
    return str(Path(*parts))


def _is_within(root: Path, candidate: Path) -> bool:
    try:
        candidate.relative_to(root)
    except ValueError:
        return False
    return True


def _reject_symlink_escape(root: Path, candidate: Path) -> None:
    current = candidate
    seen: set[Path] = set()
    while True:
        if current in seen:
            break
        seen.add(current)
        if current.exists() and current.is_symlink():
            resolved = current.resolve()
            if not _is_within(root, resolved) and resolved != root:
                raise RecordingPathError("storage_dir must stay inside data/")
        if current == root or current.parent == current:
            break
        current = current.parent


def resolve_storage_dir(storage_dir: str, data_dir: str | Path) -> Path:
    relative = normalize_storage_dir(storage_dir)
    root = Path(data_dir).expanduser().resolve()
    candidate = (root / relative).resolve()
    if not _is_within(root, candidate) and candidate != root:
        raise RecordingPathError("storage_dir must stay inside data/")
    _reject_symlink_escape(root, root / relative)
    if candidate.exists() and candidate.is_symlink():
        raise RecordingPathError("storage_dir must stay inside data/")
    return candidate


def resolve_recording_file(storage_root: Path, relative_name: str) -> Path:
    if not SAFE_RECORDING_NAME.fullmatch(relative_name):
        raise RecordingPathError("invalid recording filename")
    if Path(relative_name).name != relative_name:
        raise RecordingPathError("invalid recording filename")
    unresolved = storage_root / relative_name
    if unresolved.exists() and unresolved.is_symlink():
        raise RecordingPathError("recording path escaped storage_dir")
    root = storage_root.resolve()
    candidate = unresolved.resolve()
    if candidate.parent != root:
        raise RecordingPathError("recording path escaped storage_dir")
    if candidate.exists() and candidate.is_symlink():
        raise RecordingPathError("recording path escaped storage_dir")
    _reject_symlink_escape(root, root / relative_name)
    return candidate


def parse_recording_id(raw: str) -> int:
    if not SAFE_RECORDING_ID.fullmatch(raw):
        raise RecordingPathError("invalid recording id")
    return int(raw)


def ensure_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(path, 0o700)
