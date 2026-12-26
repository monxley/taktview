"""Recording orchestrator: ring buffer, segments, encryption, retention."""

from __future__ import annotations

import contextlib
import logging
import queue
import shutil
import threading
import time
import uuid
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from taktview.config import (
    AppConfig,
    RecordingConfig,
    resolve_camera_recording,
    resolve_station_recording,
)
from taktview.metrics import Metrics
from taktview.recording.crypto import (
    RecordingCryptoError,
    decrypt_file,
    decrypt_iter,
    encrypt_file,
    load_or_create_key,
)
from taktview.recording.ffmpeg import FFmpegError, encode_frames, ffmpeg_available
from taktview.recording.paths import (
    RecordingPathError,
    data_root_for,
    ensure_private_dir,
    resolve_recording_file,
    resolve_storage_dir,
)
from taktview.recording.retention import prune_recordings
from taktview.recording.store import RecordingStore, utc_now_iso

logger = logging.getLogger(__name__)


def human_size(num_bytes: int) -> str:
    value = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{num_bytes} B"


def local_timestamp(iso_utc: str) -> str:
    text = iso_utc.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


@dataclass
class _BufferedFrame:
    captured_at: float
    jpeg: bytes
    width: int
    height: int


@dataclass
class _OpenEvent:
    station_id: str
    trigger_event_id: int | None
    started_at: float
    until: float
    frames: list[_BufferedFrame] = field(default_factory=list)


@dataclass
class _CameraState:
    camera_id: str
    ring: deque[_BufferedFrame] = field(default_factory=deque)
    continuous: list[_BufferedFrame] = field(default_factory=list)
    continuous_started: float | None = None
    events: list[_OpenEvent] = field(default_factory=list)
    last_kept_at: float = 0.0


class RecordingService:
    def __init__(
        self,
        config: AppConfig,
        store: RecordingStore,
        metrics: Metrics,
        *,
        autostart: bool = True,
    ) -> None:
        self.config = config
        self.store = store
        self.metrics = metrics
        self.data_dir = data_root_for(config.database_path)
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._cameras: dict[str, _CameraState] = {}
        self._active_names: set[str] = set()
        self.last_error: str | None = None
        self.key_warning: str | None = None
        self._autostart = autostart
        self._encode_queue: queue.Queue[
            tuple[str, str, str, list[_BufferedFrame], RecordingConfig, int | None] | None
        ] = queue.Queue(maxsize=8)
        self._encode_thread: threading.Thread | None = None
        self._paused_low_disk = False
        self._max_frames_per_camera = 240
        self._max_frames_global = 960
        self._max_open_events = 8
        self._cleanup_orphans()
        if autostart:
            self.start()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="taktview-recording", daemon=True)
        self._thread.start()
        if self._encode_thread is None or not self._encode_thread.is_alive():
            self._encode_thread = threading.Thread(
                target=self._encode_loop, name="taktview-encode", daemon=True
            )
            self._encode_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        with contextlib.suppress(queue.Full):
            self._encode_queue.put_nowait(None)
        if self._encode_thread is not None:
            self._encode_thread.join(timeout=8.0)
        with self._lock:
            cameras = list(self._cameras.values())
        for state in cameras:
            self._flush_camera(state, force=True)
        self._refresh_metrics()

    def apply_config(self, config: AppConfig) -> None:
        with self._lock:
            previous = self._any_enabled(self.config)
            self.config = config
            self.data_dir = data_root_for(config.database_path)
        enabled = self._any_enabled(config)
        if enabled and not previous:
            self.store.audit("start", detail="recording enabled")
        if previous and not enabled:
            self.store.audit("stop", detail="recording disabled")
        if enabled:
            self._ensure_storage()
            if self._any_encrypted(config):
                self._ensure_key()
        self._refresh_metrics()

    def ingest_frame(self, camera_id: str, frame: np.ndarray, now: float | None = None) -> None:
        clock = time.monotonic() if now is None else now
        resolved = resolve_camera_recording(self.config, camera_id)
        if not resolved.enabled or resolved.mode == "off":
            return
        if self._disk_too_low():
            self._paused_low_disk = True
            return
        self._paused_low_disk = False
        max_fps = resolved.compression.max_fps
        min_interval = 1.0 / max_fps if max_fps else 0.0
        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ok:
            self._fail("could not buffer recording frame")
            return
        height, width = frame.shape[:2]
        item = _BufferedFrame(clock, encoded.tobytes(), width, height)
        with self._lock:
            state = self._cameras.setdefault(camera_id, _CameraState(camera_id))
            if min_interval and state.last_kept_at and (clock - state.last_kept_at) < min_interval:
                return
            state.last_kept_at = clock
            keep_for = max(resolved.pre_event_seconds, 1)
            state.ring.append(item)
            while state.ring and (clock - state.ring[0].captured_at) > keep_for:
                state.ring.popleft()
            while len(state.ring) > self._max_frames_per_camera:
                state.ring.popleft()
            self._enforce_global_cap()
            if resolved.mode == "continuous":
                if state.continuous_started is None:
                    state.continuous_started = clock
                state.continuous.append(item)
            for event in state.events:
                event.frames.append(item)
            finished_events = [event for event in state.events if clock >= event.until]
            state.events = [event for event in state.events if clock < event.until]
            continuous_ready = (
                resolved.mode == "continuous"
                and state.continuous_started is not None
                and (clock - state.continuous_started) >= resolved.segment_seconds
            )
            continuous_frames = list(state.continuous) if continuous_ready else []
            if continuous_ready:
                state.continuous = []
                state.continuous_started = clock
        for event in finished_events:
            self._enqueue_finalize(
                camera_id,
                event.station_id,
                "event",
                event.frames,
                resolved,
                trigger_event_id=event.trigger_event_id,
            )
        if continuous_frames:
            station_id = self._default_station(camera_id)
            self._enqueue_finalize(camera_id, station_id, "continuous", continuous_frames, resolved)

    def notify_event(
        self,
        camera_id: str,
        station_id: str,
        *,
        trigger_event_id: int | None = None,
        now: float | None = None,
    ) -> None:
        resolved = resolve_station_recording(self.config, station_id)
        if not resolved.enabled or resolved.mode != "event":
            return
        clock = time.monotonic() if now is None else now
        with self._lock:
            state = self._cameras.setdefault(camera_id, _CameraState(camera_id))
            pre = [
                frame
                for frame in state.ring
                if (clock - frame.captured_at) <= resolved.pre_event_seconds
            ]
            if len(state.events) >= self._max_open_events:
                return
            state.events.append(
                _OpenEvent(
                    station_id=station_id,
                    trigger_event_id=trigger_event_id,
                    started_at=clock - resolved.pre_event_seconds,
                    until=clock + resolved.post_event_seconds,
                    frames=list(pre),
                )
            )

    def status_payload(self) -> dict[str, Any]:
        enabled = self._any_enabled(self.config)
        encrypted = self._any_encrypted(self.config)
        retention = self.config.recording.retention
        totals = self.store.totals()
        ffmpeg_ok = ffmpeg_available()
        banner = "Recording OFF — no video stored"
        if enabled:
            enc = "encrypted" if encrypted else "unencrypted"
            banner = (
                f"Recording ON — {enc}, retention {retention.max_age_hours}h / "
                f"{retention.max_disk_mb} MB"
            )
            if self._paused_low_disk:
                banner = "Recording paused — low disk; analytics stay live"
        error = self.last_error
        if enabled and not ffmpeg_ok:
            error = error or "ffmpeg is not installed; recording cannot encode clips"
        return {
            "enabled": enabled,
            "mode": self.config.recording.mode if enabled else "off",
            "encrypted": encrypted,
            "privacy_mode": self.config.privacy_mode,
            "banner": banner,
            "ffmpeg_available": ffmpeg_ok,
            "error": error,
            "key_warning": self.key_warning,
            "disk_bytes": totals["bytes"],
            "disk_human": human_size(totals["bytes"]),
            "count": totals["count"],
            "max_disk_mb": retention.max_disk_mb,
            "max_age_hours": retention.max_age_hours,
            "storage_dir": self.config.recording.storage_dir,
        }

    def settings_payload(self) -> dict[str, Any]:
        cameras = []
        for camera in self.config.cameras:
            cameras.append(
                {
                    "id": camera.id,
                    "name": camera.name,
                    "recording": (
                        camera.recording.model_dump(mode="json") if camera.recording else None
                    ),
                    "effective": resolve_camera_recording(self.config, camera.id).model_dump(
                        mode="json"
                    ),
                }
            )
        stations = []
        for station in self.config.stations:
            stations.append(
                {
                    "id": station.id,
                    "name": station.name,
                    "camera_id": station.camera_id,
                    "recording": (
                        station.recording.model_dump(mode="json") if station.recording else None
                    ),
                    "effective": resolve_station_recording(self.config, station.id).model_dump(
                        mode="json"
                    ),
                }
            )
        payload = self.status_payload()
        payload["recording"] = self.config.recording.model_dump(mode="json")
        payload["cameras"] = cameras
        payload["stations"] = stations
        payload["audit"] = self.store.recent_audit(20)
        return payload

    def list_recordings(self, **kwargs: Any) -> dict[str, Any]:
        page = self.store.list_page(**kwargs)
        items = []
        for row in page["items"]:
            items.append(self._public_row(row))
        page["items"] = items
        page["status"] = self.status_payload()
        return page

    def get_public(self, recording_id: int) -> dict[str, Any] | None:
        row = self.store.get(recording_id)
        return None if row is None else self._public_row(row)

    def open_plaintext(self, recording_id: int) -> tuple[dict[str, Any], bytes]:
        row, path = self._locate(recording_id)
        if row["encrypted"]:
            key = load_or_create_key(self.data_dir, create=False)
            plain_name = Path(str(row["filename"])).name.replace(".tktv.enc", ".mp4")
            data = decrypt_file(
                path,
                key,
                expected_filename=plain_name,
                expected_station=str(row["station_id"]),
                expected_timestamp=str(row["start_utc"]),
            )
            return row, data
        return row, path.read_bytes()

    def iter_plaintext(self, recording_id: int) -> tuple[dict[str, Any], Iterator[bytes]]:
        row, path = self._locate(recording_id)
        if row["encrypted"]:
            key = load_or_create_key(self.data_dir, create=False)
            plain_name = Path(str(row["filename"])).name.replace(".tktv.enc", ".mp4")
            return row, decrypt_iter(
                path,
                key,
                expected_filename=plain_name,
                expected_station=str(row["station_id"]),
                expected_timestamp=str(row["start_utc"]),
            )

        def _chunks() -> Iterator[bytes]:
            with path.open("rb") as handle:
                while True:
                    chunk = handle.read(64 * 1024)
                    if not chunk:
                        break
                    yield chunk

        return row, _chunks()

    def delete(self, recording_id: int, *, actor: str) -> bool:
        row = self.store.get(recording_id)
        if row is None:
            return False
        filename = str(row["filename"])
        if filename in self._active_names:
            raise RecordingPathError("recording is still being written")
        storage = self._storage_root()
        path = resolve_recording_file(storage, filename)
        if path.exists() and path.is_file() and not path.is_symlink():
            path.unlink()
        self.store.mark_deleted(recording_id)
        self.store.audit("delete", actor=actor, recording_id=recording_id, detail=filename)
        self._refresh_metrics()
        return True

    def prune_now(self) -> int:
        if not self._storage_root().exists():
            return 0
        retention = self.config.recording.retention
        pruned = prune_recordings(
            self.store,
            self._storage_root(),
            max_age_hours=retention.max_age_hours,
            max_disk_mb=retention.max_disk_mb,
            active_names=set(self._active_names),
        )
        if pruned:
            self.metrics.add_recordings_pruned(pruned)
        self._refresh_metrics()
        return pruned

    def _public_row(self, row: dict[str, Any]) -> dict[str, Any]:
        return {
            **row,
            "size_human": human_size(int(row["size_bytes"])),
            "start_local": local_timestamp(str(row["start_utc"])),
            "end_local": local_timestamp(str(row["end_utc"])),
        }

    def _locate(self, recording_id: int) -> tuple[dict[str, Any], Path]:
        row = self.store.get(recording_id)
        if row is None:
            raise FileNotFoundError("recording not found")
        path = resolve_recording_file(self._storage_root(), str(row["filename"]))
        if not path.is_file():
            raise FileNotFoundError("recording file missing")
        return row, path

    def _storage_root(self) -> Path:
        return resolve_storage_dir(self.config.recording.storage_dir, self.data_dir)

    def _ensure_storage(self) -> Path:
        root = self._storage_root()
        ensure_private_dir(root)
        return root

    def _ensure_key(self) -> bytes:
        key = load_or_create_key(self.data_dir, create=True)
        self.key_warning = (
            "Back up data/recording-key.bin or TAKTVIEW_RECORDING_KEY securely. "
            "Encrypted clips cannot be recovered without this key."
        )
        return key

    def _any_enabled(self, config: AppConfig) -> bool:
        if config.recording.enabled and config.recording.mode != "off":
            return True
        for camera in config.cameras:
            resolved = resolve_camera_recording(config, camera.id)
            if resolved.enabled and resolved.mode != "off":
                return True
        for station in config.stations:
            resolved = resolve_station_recording(config, station.id)
            if resolved.enabled and resolved.mode != "off":
                return True
        return False

    def _any_encrypted(self, config: AppConfig) -> bool:
        if not self._any_enabled(config):
            return False
        if config.recording.encryption.enabled:
            return True
        for camera in config.cameras:
            if resolve_camera_recording(config, camera.id).encryption.enabled:
                return True
        return False

    def _default_station(self, camera_id: str) -> str:
        for station in self.config.stations:
            if station.camera_id == camera_id:
                return station.id
        return camera_id

    def _flush_camera(self, state: _CameraState, *, force: bool) -> None:
        camera_id = state.camera_id
        resolved = resolve_camera_recording(self.config, camera_id)
        events = list(state.events)
        continuous = list(state.continuous)
        state.events = []
        state.continuous = []
        state.continuous_started = None
        if not force:
            return
        for event in events:
            if event.frames:
                self._finalize_clip(
                    camera_id,
                    event.station_id,
                    "event",
                    event.frames,
                    resolve_station_recording(self.config, event.station_id),
                    trigger_event_id=event.trigger_event_id,
                )
        if continuous:
            self._finalize_clip(
                camera_id,
                self._default_station(camera_id),
                "continuous",
                continuous,
                resolved,
            )

    def _finalize_clip(
        self,
        camera_id: str,
        station_id: str,
        mode: str,
        frames: list[_BufferedFrame],
        resolved: RecordingConfig,
        trigger_event_id: int | None = None,
    ) -> None:
        if not frames:
            return
        decoded: list[np.ndarray] = []
        for item in frames:
            array = np.frombuffer(item.jpeg, dtype=np.uint8)
            image = cv2.imdecode(array, cv2.IMREAD_COLOR)
            if image is not None:
                decoded.append(image)
        if not decoded:
            self._fail("recording clip had no decodable frames")
            return
        start_utc = utc_now_iso()
        duration = max(0.2, frames[-1].captured_at - frames[0].captured_at + 0.001)
        fps = max(1.0, min(30.0, float(len(decoded)) / duration))
        try:
            storage = self._ensure_storage()
        except RecordingPathError as exc:
            self._fail(str(exc))
            return
        token = uuid.uuid4().hex[:12]
        safe_station = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in station_id)[:40]
        plain_name = f"{safe_station}_{token}.mp4"
        plain_path = storage / plain_name
        self._active_names.add(plain_name)
        try:
            encode_frames(
                decoded,
                fps=fps,
                output=plain_path,
                compression=resolved.compression,
            )
            final_name = plain_name
            encrypted = False
            if resolved.encryption.enabled:
                key = self._ensure_key()
                enc_name = f"{safe_station}_{token}.tktv.enc"
                enc_path = storage / enc_name
                self._active_names.add(enc_name)
                encrypt_file(
                    plain_path,
                    enc_path,
                    key,
                    filename=plain_name,
                    station_id=station_id,
                    timestamp=start_utc,
                )
                if plain_path.exists():
                    plain_path.unlink()
                final_name = enc_name
                encrypted = True
            size = (storage / final_name).stat().st_size
            recording_id = self.store.insert(
                {
                    "station_id": station_id,
                    "camera_id": camera_id,
                    "mode": mode,
                    "start_utc": start_utc,
                    "end_utc": utc_now_iso(),
                    "size_bytes": size,
                    "codec": (
                        resolved.compression.codec if resolved.compression.enabled else "mjpeg"
                    ),
                    "compressed": resolved.compression.enabled,
                    "encrypted": encrypted,
                    "trigger_event_id": trigger_event_id,
                    "filename": final_name,
                }
            )
            self.store.audit("finalize", recording_id=recording_id, detail=final_name)
            self.metrics.add_recording_bytes(size)
            self.last_error = None
        except (FFmpegError, RecordingCryptoError, OSError) as exc:
            self._fail(str(exc))
            if plain_path.exists():
                plain_path.unlink()
        finally:
            self._active_names.discard(plain_name)
            self._active_names.discard(plain_name.replace(".mp4", ".tktv.enc"))
            self._refresh_metrics()

    def _enqueue_finalize(
        self,
        camera_id: str,
        station_id: str,
        mode: str,
        frames: list[_BufferedFrame],
        resolved: RecordingConfig,
        trigger_event_id: int | None = None,
    ) -> None:
        if self._encode_thread is None or not self._encode_thread.is_alive():
            self._finalize_clip(
                camera_id,
                station_id,
                mode,
                frames,
                resolved,
                trigger_event_id=trigger_event_id,
            )
            return
        job = (camera_id, station_id, mode, frames, resolved, trigger_event_id)
        try:
            self._encode_queue.put_nowait(job)
        except queue.Full:
            self._fail("recording encode queue is full")

    def _encode_loop(self) -> None:
        while True:
            job = self._encode_queue.get()
            if job is None:
                return
            camera_id, station_id, mode, frames, resolved, trigger_event_id = job
            self._finalize_clip(
                camera_id,
                station_id,
                mode,
                frames,
                resolved,
                trigger_event_id=trigger_event_id,
            )

    def _disk_too_low(self) -> bool:
        try:
            usage = shutil.disk_usage(self.data_dir if self.data_dir.exists() else Path("."))
        except OSError:
            return False
        if usage.total <= 0:
            return False
        free_ratio = usage.free / float(usage.total)
        return free_ratio < 0.12

    def _enforce_global_cap(self) -> None:
        total = 0
        for state in self._cameras.values():
            total += len(state.ring) + len(state.continuous)
            for event in state.events:
                total += len(event.frames)
        if total <= self._max_frames_global:
            return
        for state in self._cameras.values():
            while state.ring and total > self._max_frames_global:
                state.ring.popleft()
                total -= 1

    def _cleanup_orphans(self) -> None:
        try:
            root = resolve_storage_dir(self.config.recording.storage_dir, self.data_dir)
        except Exception:  # noqa: BLE001
            return
        if not root.exists():
            return
        known = {str(row["filename"]) for row in self.store.active_rows()}
        for path in root.iterdir():
            if path.is_symlink() or not path.is_file():
                continue
            name = path.name
            orphan = name.endswith(".tmp") or (
                (name.endswith(".mp4") or name.endswith(".tktv.enc")) and name not in known
            )
            if orphan:
                try:
                    path.unlink()
                except OSError:
                    continue

    def _fail(self, message: str) -> None:
        self.last_error = message
        self.metrics.add_recording_error()
        logger.warning("recording error: %s", message)

    def _refresh_metrics(self) -> None:
        totals = self.store.totals()
        self.metrics.set_recording_active(self._any_enabled(self.config))
        self.metrics.set_recordings_count(totals["count"])

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if self._any_enabled(self.config):
                    self.prune_now()
            except Exception:  # noqa: BLE001
                logger.exception("recording retention failed")
                self.metrics.add_recording_error()
            interval = max(5, int(self.config.recording.retention.cleanup_interval_seconds))
            self._stop.wait(interval)
