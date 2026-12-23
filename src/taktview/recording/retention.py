"""Oldest-first retention for age and disk quota. Active segments are skipped."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from taktview.recording.paths import RecordingPathError, resolve_recording_file
from taktview.recording.store import RecordingStore

logger = logging.getLogger(__name__)


def parse_utc(value: str) -> datetime:
    text = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def prune_recordings(
    store: RecordingStore,
    storage_root: Path,
    *,
    max_age_hours: int,
    max_disk_mb: int,
    active_names: set[str],
    now: datetime | None = None,
    on_delete: Callable[[dict[str, Any]], None] | None = None,
) -> int:
    clock = now or datetime.now(UTC)
    cutoff = clock - timedelta(hours=max_age_hours)
    quota = max_disk_mb * 1024 * 1024
    pruned = 0
    rows = store.active_rows()
    remaining_bytes = 0
    survivors: list[dict[str, Any]] = []
    for row in rows:
        filename = str(row["filename"])
        if filename in active_names:
            remaining_bytes += int(row["size_bytes"])
            survivors.append(row)
            continue
        started = parse_utc(str(row["start_utc"]))
        if started < cutoff:
            if _delete_row(store, storage_root, row, on_delete):
                pruned += 1
            continue
        remaining_bytes += int(row["size_bytes"])
        survivors.append(row)
    if remaining_bytes <= quota:
        return pruned
    for row in survivors:
        if remaining_bytes <= quota:
            break
        filename = str(row["filename"])
        if filename in active_names:
            continue
        if _delete_row(store, storage_root, row, on_delete):
            remaining_bytes -= int(row["size_bytes"])
            pruned += 1
    return pruned


def _delete_row(
    store: RecordingStore,
    storage_root: Path,
    row: dict[str, Any],
    on_delete: Callable[[dict[str, Any]], None] | None,
) -> bool:
    filename = str(row["filename"])
    try:
        path = resolve_recording_file(storage_root, filename)
    except RecordingPathError:
        logger.warning("skipping unsafe recording path during prune")
        return False
    if path.exists() and path.is_file() and not path.is_symlink():
        path.unlink()
    store.mark_deleted(int(row["id"]))
    store.audit("prune", recording_id=int(row["id"]), detail=filename)
    if on_delete is not None:
        on_delete(row)
    return True
