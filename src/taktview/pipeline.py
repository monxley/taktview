"""Capture + detect + zone state machines. Frames remain in RAM only."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from typing import Any

import numpy as np

from taktview.alerts import AlertDispatcher
from taktview.capture import OpenCapture, ReconnectingCapture, SyntheticHandle, default_open_capture
from taktview.config import AppConfig, StationConfig, source_kind
from taktview.detector import Detector, build_detector
from taktview.geometry import bbox_center, detection_in_zone
from taktview.metrics import Metrics
from taktview.models import CameraHealth, Detection, StationObservation, StationStatus
from taktview.privacy import ensure_privacy_mode, scan_persisted_frames
from taktview.state_machine import StationStateMachine
from taktview.storage import EventStore, make_event

logger = logging.getLogger(__name__)


class Pipeline:
    def __init__(
        self,
        config: AppConfig,
        store: EventStore,
        metrics: Metrics,
        alerts: AlertDispatcher,
        config_path: str | None = None,
        clock: Callable[[], float] | None = None,
        opener: OpenCapture | None = None,
        detector: Detector | None = None,
        autostart: bool = True,
    ) -> None:
        ensure_privacy_mode(config.privacy_mode)
        self.config = config
        self.store = store
        self.metrics = metrics
        self.alerts = alerts
        self.config_path = config_path
        self._clock = clock or time.monotonic
        self._origin = self._clock()
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._frames: dict[str, np.ndarray] = {}
        self._detections: dict[str, list[Detection]] = {}
        self._centroids: dict[str, tuple[float, float]] = {}
        self._centroid_at: dict[str, float] = {}
        self.started_at = time.time()
        self.last_tick_at: float | None = None
        self.detector_error: str | None = None

        station_ids = [s.id for s in config.stations]
        if detector is not None:
            self.detector = detector
        else:
            try:
                self.detector = build_detector(config.detector, station_ids=station_ids)
            except Exception as exc:  # noqa: BLE001
                logger.error("detector init failed: %s", exc)
                self.detector_error = str(exc)
                self.detector = build_detector(
                    config.detector.model_copy(update={"backend": "mock"}),
                    station_ids=station_ids,
                )

        self._opener = opener or self._default_opener
        self.captures: dict[str, ReconnectingCapture] = {
            camera.id: ReconnectingCapture(
                camera, opener=self._opener, clock=self._clock, sleeper=self._interruptible_sleep
            )
            for camera in config.cameras
        }
        now = self._clock()
        self.machines: dict[str, StationStateMachine] = {
            station.id: StationStateMachine(station, now) for station in config.stations
        }
        if autostart:
            self.start()

    def elapsed(self) -> float:
        return max(0.0, self._clock() - self._origin)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="taktview-pipeline", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        self.flush_open_states()
        for capture in self.captures.values():
            capture.close()

    def tick_once(self) -> None:
        """Process one sample from every camera. Used by tests and the worker loop."""
        now = self._clock()
        elapsed = self.elapsed()
        with self._lock:
            cameras = list(self.config.cameras)
            stations = list(self.config.stations)
        for camera in cameras:
            capture = self.captures[camera.id]
            frame = capture.read()
            self.metrics.set_camera_fps(camera.id, capture.fps)
            self.metrics.sync_capture_counters(camera.id, capture.errors, capture.reconnects)
            if frame is None:
                continue
            t0 = time.perf_counter()
            detections = self.detector.detect(frame, elapsed)
            self.metrics.observe_inference(time.perf_counter() - t0)
            with self._lock:
                self._frames[camera.id] = frame
                self._detections[camera.id] = detections
            for station in stations:
                if station.camera_id != camera.id:
                    continue
                self._update_station(station, detections, now)
        self.last_tick_at = time.time()
        self._assert_privacy()

    def snapshot_jpeg(self, camera_id: str) -> bytes | None:
        """Encode the latest RAM frame as JPEG. Never written to disk."""
        import cv2

        with self._lock:
            frame = self._frames.get(camera_id)
            if frame is None:
                return None
            ok, buf = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ok:
            return None
        return buf.tobytes()

    def latest_detections(self, camera_id: str) -> list[Detection]:
        with self._lock:
            return list(self._detections.get(camera_id, []))

    def station_statuses(self) -> list[StationStatus]:
        now = self._clock()
        with self._lock:
            stations = list(self.config.stations)
            machines = dict(self.machines)
        result: list[StationStatus] = []
        for station in stations:
            machine = machines[station.id]
            obs = machine.last_observation
            result.append(
                StationStatus(
                    station_id=station.id,
                    camera_id=station.camera_id,
                    name=station.name,
                    state=machine.state,
                    state_since=machine.state_entered_at,
                    duration_s=machine.duration_s(now),
                    occupied=obs.occupied,
                    phone=obs.phone,
                    motion=obs.motion,
                )
            )
        return result

    def camera_health(self) -> list[CameraHealth]:
        with self._lock:
            cameras = list(self.config.cameras)
        health: list[CameraHealth] = []
        for camera in cameras:
            capture = self.captures[camera.id]
            health.append(
                CameraHealth(
                    camera_id=camera.id,
                    name=camera.name,
                    source_kind=source_kind(camera.source),
                    connected=capture.connected,
                    fps=capture.fps,
                    last_error=capture.last_error,
                    reconnects=capture.reconnects,
                    frames=capture.frames,
                )
            )
        return health

    def replace_stations(self, stations: list[StationConfig]) -> None:
        now = self._clock()
        with self._lock:
            self.config.stations = stations
            existing = set(self.machines)
            incoming = {s.id for s in stations}
            for station in stations:
                if station.id in self.machines:
                    self.machines[station.id].station = station
                else:
                    self.machines[station.id] = StationStateMachine(station, now)
            for stale in existing - incoming:
                self.machines.pop(stale, None)
                self._centroids.pop(stale, None)
                self._centroid_at.pop(stale, None)

    def flush_open_states(self) -> None:
        now = self._clock()
        with self._lock:
            stations = list(self.config.stations)
        for station in stations:
            machine = self.machines.get(station.id)
            if machine is None:
                continue
            duration = machine.duration_s(now)
            if duration <= 0:
                continue
            self.store.insert(
                make_event(
                    station.camera_id,
                    station.id,
                    machine.state,
                    duration,
                    {"reason": "flush"},
                )
            )
            self.metrics.add_state_duration(station.id, machine.state, duration)
            machine.state_entered_at = now

    def health_payload(self) -> dict[str, Any]:
        cameras = self.camera_health()
        connected = all(c.connected or c.frames > 0 for c in cameras) if cameras else False
        return {
            "ok": connected and self.detector_error is None,
            "privacy_mode": self.config.privacy_mode,
            "detector": getattr(self.detector, "name", "unknown"),
            "detector_error": self.detector_error,
            "cameras": [c.__dict__ for c in cameras],
            "uptime_s": round(time.time() - self.started_at, 1),
        }

    def _run(self) -> None:
        min_interval = min(1.0 / cam.sample_fps for cam in self.config.cameras)
        while not self._stop.is_set():
            try:
                self.tick_once()
            except Exception:  # noqa: BLE001
                logger.exception("pipeline tick failed")
            self._stop.wait(min_interval)

    def _interruptible_sleep(self, seconds: float) -> None:
        self._stop.wait(seconds)

    def _default_opener(self, source: str | int) -> Any:
        if isinstance(source, str) and source.strip().lower() in {"synthetic", "demo"}:
            return SyntheticHandle(self.elapsed)
        return default_open_capture(source)

    def _update_station(
        self, station: StationConfig, detections: list[Detection], now: float
    ) -> None:
        polygon = [(float(x), float(y)) for x, y in station.polygon]
        persons = [
            det for det in detections if det.label == "person" and detection_in_zone(det, polygon)
        ]
        phones = [
            det
            for det in detections
            if det.label == "cell phone" and detection_in_zone(det, polygon)
        ]
        occupied = bool(persons)
        centroid = bbox_center(persons[0].bbox) if persons else None
        motion = self._motion(station.id, centroid, now, occupied)
        observation = StationObservation(
            occupied=occupied,
            phone=bool(phones) and occupied,
            motion=motion,
            centroid=centroid,
        )
        machine = self.machines[station.id]
        transition = machine.update(now, observation)
        self.metrics.set_station_state(station.id, machine.state)
        if transition is None:
            return
        self.store.insert(
            make_event(
                station.camera_id,
                station.id,
                transition.previous,
                transition.duration_s,
                {"next_state": transition.current},
            )
        )
        self.metrics.add_state_duration(station.id, transition.previous, transition.duration_s)
        self.alerts.maybe_alert(
            station.id,
            station.name,
            machine.state,
            station.alert_cooldown_s,
            station.camera_id,
        )

    def _motion(
        self,
        station_id: str,
        centroid: tuple[float, float] | None,
        now: float,
        occupied: bool,
    ) -> float:
        if not occupied or centroid is None:
            self._centroids.pop(station_id, None)
            self._centroid_at.pop(station_id, None)
            return 0.0
        prev = self._centroids.get(station_id)
        prev_at = self._centroid_at.get(station_id)
        self._centroids[station_id] = centroid
        self._centroid_at[station_id] = now
        if prev is None or prev_at is None:
            return 1.0
        dt = max(1e-3, now - prev_at)
        dist = math.hypot(centroid[0] - prev[0], centroid[1] - prev[1])
        return dist / dt

    def _assert_privacy(self) -> None:
        ensure_privacy_mode(self.config.privacy_mode)
        from pathlib import Path

        data_root = Path(self.config.database_path).parent
        leaked = scan_persisted_frames(data_root)
        if leaked:
            raise RuntimeError(f"privacy_mode violated; frame media on disk: {leaked}")
