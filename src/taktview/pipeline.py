"""Capture + detect + zone state machines. Frames remain in RAM only."""

from __future__ import annotations

import contextlib
import logging
import math
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from taktview.alerts import AlertDispatcher
from taktview.capture import (
    CameraReader,
    OpenCapture,
    ReconnectingCapture,
    SyntheticHandle,
    default_open_capture,
)
from taktview.catalog import ObjectCatalog
from taktview.config import AppConfig, StationConfig, source_kind
from taktview.counter import CountTracker
from taktview.danger import DangerZoneTracker
from taktview.detector import Detector, build_detector
from taktview.dwell import DwellZoneTracker
from taktview.empty_zone import (
    EmptyZoneStore,
    EmptyZoneTracker,
    changed_area_fraction,
    crop_zone,
    resolve_empty_zone_dir,
)
from taktview.geometry import bbox_center, detection_in_zone
from taktview.matcher import ObjectMatcher, build_matcher
from taktview.metrics import Metrics
from taktview.models import CameraHealth, Detection, StationObservation, StationStatus
from taktview.privacy import ensure_privacy_mode, scan_persisted_frames
from taktview.recording.paths import resolve_storage_dir
from taktview.recording.service import RecordingService
from taktview.ring_buffer import FrameRingBuffer
from taktview.sdnotify import notify_watchdog
from taktview.secrets import CameraSecrets
from taktview.spectral_takt import SpectralTaktAnalyzer
from taktview.stack_light import StackLightTracker
from taktview.state_machine import StationStateMachine
from taktview.storage import EventStore, make_event
from taktview.synthetic import render_kit_reference
from taktview.takt import TaktTracker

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
        recording: RecordingService | None = None,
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
        self._rings: dict[str, FrameRingBuffer] = {
            camera.id: FrameRingBuffer(config.edge.ring_buffer_frames) for camera in config.cameras
        }
        self._detections: dict[str, list[Detection]] = {}
        self._centroids: dict[str, tuple[float, float]] = {}
        self._centroid_at: dict[str, float] = {}
        self.spectral: dict[str, SpectralTaktAnalyzer] = self._build_spectral(config)
        self.started_at = time.time()
        self.last_tick_at: float | None = None
        self.detector_error: str | None = None
        self.matcher_error: str | None = None
        self.secrets: CameraSecrets | None = None
        self.recording = recording
        self.catalog = ObjectCatalog(
            config.object_counter.catalog_dir,
            max_references=config.object_counter.max_references,
            max_upload_bytes=config.object_counter.max_upload_bytes,
        )
        if config.object_counter.backend == "mock":
            _seed_demo_catalog(self.catalog)
        try:
            self.matcher: ObjectMatcher = build_matcher(config.object_counter, self.catalog)
        except Exception as exc:  # noqa: BLE001
            logger.error("object matcher init failed: %s", exc)
            self.matcher_error = str(exc)
            self.matcher = build_matcher(
                config.object_counter.model_copy(update={"backend": "opencv"}),
                self.catalog,
            )
        self.trackers: dict[str, CountTracker] = {
            station.id: CountTracker(
                min_dwell_s=config.object_counter.min_dwell_s,
                exit_grace_s=config.object_counter.exit_grace_s,
                cooldown_s=config.object_counter.cooldown_s,
                max_match_dist=config.object_counter.max_match_dist,
            )
            for station in config.stations
        }

        station_ids = [
            s.id for s in config.stations if s.zone_type in {"workstation", "dwell_zone"}
        ]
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
        self.readers: dict[str, CameraReader] = {}
        self._commands: list[tuple[str, object]] = []
        self._command_lock = threading.Lock()
        self._camera_states: dict[str, str] = {camera.id: "connecting" for camera in config.cameras}
        self._camera_live_at: dict[str, float] = {}
        self._privacy_scan_at = 0.0
        self._autostart = autostart
        now = self._clock()
        self.machines: dict[str, StationStateMachine] = {
            station.id: StationStateMachine(station, now)
            for station in config.stations
            if station.zone_type == "workstation"
        }
        self.danger_zones: dict[str, DangerZoneTracker] = {
            station.id: DangerZoneTracker(station, now)
            for station in config.stations
            if station.zone_type == "danger_zone"
        }
        self.dwell_zones: dict[str, DwellZoneTracker] = {
            station.id: DwellZoneTracker(station, now)
            for station in config.stations
            if station.zone_type == "dwell_zone"
        }
        self.stack_lights: dict[str, StackLightTracker] = {
            station.id: StackLightTracker(station, now)
            for station in config.stations
            if station.zone_type == "stack_light"
        }
        self.empty_zones: dict[str, EmptyZoneTracker] = {
            station.id: EmptyZoneTracker(station, now)
            for station in config.stations
            if station.zone_type == "empty_zone"
        }
        data_dir = Path(config.database_path).expanduser().resolve().parent
        self.empty_store = EmptyZoneStore(
            resolve_empty_zone_dir(config.empty_zone_ref_dir, data_dir)
        )
        if config.detector.backend in {"mock", "demo"}:
            _seed_demo_empty_references(self.empty_store, config)
        self.takt = TaktTracker()
        if autostart:
            self.start()

    def _build_spectral(self, config: AppConfig) -> dict[str, SpectralTaktAnalyzer]:
        analyzers: dict[str, SpectralTaktAnalyzer] = {}
        cameras = {camera.id: camera for camera in config.cameras}
        for station in config.stations:
            if station.zone_type != "workstation":
                continue
            camera = cameras.get(station.camera_id)
            sample_hz = camera.sample_fps if camera is not None else 4.0
            analyzers[station.id] = SpectralTaktAnalyzer(
                station.id,
                sample_hz=sample_hz,
                window=config.spectral_takt.window,
                flow_mode=config.spectral_takt.flow_mode,
                min_hz=config.spectral_takt.min_hz,
                max_hz=config.spectral_takt.max_hz,
                micro_stoppage_s=config.spectral_takt.micro_stoppage_s,
                phase_tolerance=config.spectral_takt.phase_tolerance,
            )
        return analyzers

    def elapsed(self) -> float:
        return max(0.0, self._clock() - self._origin)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._start_readers()
        self._thread = threading.Thread(target=self._run, name="taktview-pipeline", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
        self._stop_readers()
        self.flush_open_states()
        if self.recording is not None:
            self.recording.stop()
        for capture in self.captures.values():
            capture.close()

    def tick_once(self) -> None:
        """Process one sample from every camera. Used by tests and the worker loop."""
        self._drain_commands()
        now = self._clock()
        elapsed = self.elapsed()
        with self._lock:
            cameras = list(self.config.cameras)
            stations = list(self.config.stations)
        for camera in cameras:
            capture = self.captures[camera.id]
            reader = self.readers.get(camera.id)
            if reader is not None:
                frame = reader.take_latest()
                if frame is None:
                    frame = reader.peek_latest()
            else:
                frame = capture.read()
            capture.refresh_state(now)
            self.metrics.set_camera_fps(camera.id, capture.fps)
            self.metrics.sync_capture_counters(camera.id, capture.errors, capture.reconnects)
            previous = self._camera_states.get(camera.id, "connecting")
            current = capture.state
            if previous != "down" and current == "down":
                self.store.insert(
                    make_event(camera.id, camera.id, "absent", 0.0, {"event": "camera_down"})
                )
            if previous == "down" and current == "live":
                self.store.insert(
                    make_event(camera.id, camera.id, "active", 0.0, {"event": "camera_up"})
                )
            self._camera_states[camera.id] = current
            if frame is None:
                continue
            self._camera_live_at[camera.id] = now
            if self.recording is not None:
                self.recording.ingest_frame(camera.id, frame, now)
            t0 = time.perf_counter()
            detections = self.detector.detect(frame, elapsed)
            self.metrics.observe_inference(time.perf_counter() - t0)
            with self._lock:
                self._frames[camera.id] = frame
                ring = self._rings.setdefault(
                    camera.id, FrameRingBuffer(self.config.edge.ring_buffer_frames)
                )
                ring.push(now, frame)
                self.metrics.set_frames_in_ram(camera.id, len(ring))
                self._detections[camera.id] = detections
            for station in stations:
                if station.camera_id != camera.id:
                    continue
                if station.zone_type == "workstation" and self.config.spectral_takt.enabled:
                    self._update_spectral(station, frame, now)
                if station.zone_type == "danger_zone":
                    self._update_danger_zone(station, detections, now)
                    continue
                if station.zone_type == "dwell_zone":
                    self._update_dwell_zone(station, detections, now)
                    continue
                if station.zone_type == "stack_light":
                    self._update_stack_light(station, frame, now)
                    continue
                if station.zone_type == "empty_zone":
                    self._update_empty_zone(station, frame, now)
                    continue
                self._update_station(station, detections, now)
                self._update_objects(station, frame, now, elapsed)
        self.last_tick_at = time.time()
        notify_watchdog()
        if (now - self._privacy_scan_at) >= 5.0:
            self._assert_privacy()
            self._privacy_scan_at = now
            try:
                self.store.prune_retention(
                    max_age_days=self.config.event_retention.max_age_days,
                    max_rows=self.config.event_retention.max_rows,
                )
            except Exception:  # noqa: BLE001
                logger.exception("event retention failed")

    def snapshot_jpeg(self, camera_id: str) -> bytes | None:
        """Encode the latest RAM frame as JPEG. Never written to disk."""
        import cv2

        with self._lock:
            ring = self._rings.get(camera_id)
            frame = None
            if ring is not None:
                frame = ring.preview(
                    blur=self.config.edge.debug_preview_blur,
                    ksize=self.config.edge.debug_preview_blur_ksize,
                )
            if frame is None:
                frame = self._frames.get(camera_id)
            if frame is None:
                reader = self.readers.get(camera_id)
                if reader is not None:
                    frame = reader.peek_latest()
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
        danger = dict(self.danger_zones)
        dwell = dict(self.dwell_zones)
        lights = dict(self.stack_lights)
        empty = dict(self.empty_zones)
        for station in stations:
            takt_s, last_cycle_s = self.takt.snapshot(station.id)
            if station.zone_type == "danger_zone":
                tracker = danger[station.id]
                result.append(
                    StationStatus(
                        station_id=station.id,
                        camera_id=station.camera_id,
                        name=station.name,
                        state=tracker.state,  # type: ignore[arg-type]
                        state_since=tracker.state_entered_at,
                        duration_s=self._frozen_duration(station.camera_id, tracker, now),
                        occupied=tracker.occupied,
                        phone=False,
                        motion=0.0,
                        zone_type="danger_zone",
                        takt_s=takt_s,
                        last_cycle_s=last_cycle_s,
                    )
                )
                continue
            if station.zone_type == "dwell_zone":
                dwell_tracker = dwell[station.id]
                result.append(
                    StationStatus(
                        station_id=station.id,
                        camera_id=station.camera_id,
                        name=station.name,
                        state=dwell_tracker.state,  # type: ignore[arg-type]
                        state_since=dwell_tracker.state_entered_at,
                        duration_s=self._frozen_duration(station.camera_id, dwell_tracker, now),
                        occupied=dwell_tracker.occupied,
                        phone=False,
                        motion=0.0,
                        zone_type="dwell_zone",
                        dwell_s=dwell_tracker.current_dwell_s(now),
                    )
                )
                continue
            if station.zone_type == "stack_light":
                light = lights[station.id]
                result.append(
                    StationStatus(
                        station_id=station.id,
                        camera_id=station.camera_id,
                        name=station.name,
                        state=light.state,
                        state_since=light.state_entered_at,
                        duration_s=self._frozen_duration(station.camera_id, light, now),
                        occupied=light.state != "off",
                        phone=False,
                        motion=0.0,
                        zone_type="stack_light",
                        machine_state=light.state,
                    )
                )
                continue
            if station.zone_type == "empty_zone":
                empty_tracker = empty[station.id]
                result.append(
                    StationStatus(
                        station_id=station.id,
                        camera_id=station.camera_id,
                        name=station.name,
                        state=empty_tracker.state,  # type: ignore[arg-type]
                        state_since=empty_tracker.state_entered_at,
                        duration_s=self._frozen_duration(station.camera_id, empty_tracker, now),
                        occupied=empty_tracker.state == "obstructed",
                        phone=False,
                        motion=0.0,
                        zone_type="empty_zone",
                        area_fraction=empty_tracker.last_area_fraction,
                        has_reference=empty_tracker.has_reference,
                    )
                )
                continue
            machine = machines[station.id]
            obs = machine.last_observation
            spectral = self.spectral.get(station.id)
            snap = spectral.last_snapshot if spectral is not None else None
            result.append(
                StationStatus(
                    station_id=station.id,
                    camera_id=station.camera_id,
                    name=station.name,
                    state=machine.state,
                    state_since=machine.state_entered_at,
                    duration_s=self._station_duration(station.camera_id, machine, now),
                    occupied=obs.occupied,
                    phone=obs.phone,
                    motion=obs.motion,
                    zone_type="workstation",
                    takt_s=takt_s,
                    last_cycle_s=last_cycle_s,
                    spectral_takt_s=None if snap is None else snap.spectral_takt_s,
                    kinetic_energy=None if snap is None else snap.kinetic_energy,
                    micro_stoppage=None if snap is None else snap.micro_stoppage,
                    phase_anomaly=None if snap is None else snap.phase_anomaly,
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
                    connected=capture.connected and capture.state == "live",
                    fps=capture.fps,
                    last_error=capture.last_error,
                    reconnects=capture.reconnects,
                    frames=capture.frames,
                    state=capture.state,
                    last_frame_at=capture.last_frame_at,
                    frame_age_s=capture.frame_age_s(),
                )
            )
        return health

    def apply_camera_secrets(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            with self._command_lock:
                self._commands.append(("secrets", None))
            return
        self._apply_camera_secrets_now()

    def _apply_camera_secrets_now(self) -> None:
        secrets = getattr(self, "secrets", None)
        if secrets is None:
            return
        for camera in list(self.config.cameras):
            applied = secrets.apply(camera.id, camera.source)
            capture = self.captures.get(camera.id)
            if capture is not None and applied != camera.source:
                capture.close()
                secured = camera.model_copy(update={"source": applied})
                self.captures[camera.id] = ReconnectingCapture(
                    secured,
                    opener=self._opener,
                    clock=self._clock,
                    sleeper=self._interruptible_sleep,
                )

    def apply_config(self, config: AppConfig) -> None:
        if self._thread is not None and self._thread.is_alive():
            with self._command_lock:
                self._commands.append(("config", config))
            return
        self._apply_config_now(config)

    def _apply_config_now(self, config: AppConfig) -> None:
        self._stop_readers()
        with self._lock:
            self.config = config
        for capture in self.captures.values():
            capture.close()
        self.captures = {
            camera.id: ReconnectingCapture(
                camera, opener=self._opener, clock=self._clock, sleeper=self._interruptible_sleep
            )
            for camera in config.cameras
        }
        self._rings = {
            camera.id: FrameRingBuffer(config.edge.ring_buffer_frames) for camera in config.cameras
        }
        self.spectral = self._build_spectral(config)
        station_ids = [
            station.id
            for station in config.stations
            if station.zone_type in {"workstation", "dwell_zone"}
        ]
        try:
            self.detector = build_detector(config.detector, station_ids=station_ids)
            self.detector_error = None
        except Exception as exc:  # noqa: BLE001
            self.detector_error = str(exc)
        try:
            self.matcher = build_matcher(config.object_counter, self.catalog)
            self.matcher_error = None
        except Exception as exc:  # noqa: BLE001
            self.matcher_error = str(exc)
        data_dir = Path(config.database_path).expanduser().resolve().parent
        self.empty_store = EmptyZoneStore(
            resolve_empty_zone_dir(config.empty_zone_ref_dir, data_dir)
        )
        self.replace_stations(config.stations)
        self._apply_camera_secrets_now()
        if self.recording is not None:
            self.recording.apply_config(config)
        if self._thread is not None and self._thread.is_alive():
            self._start_readers()

    def replace_stations(self, stations: list[StationConfig]) -> None:
        now = self._clock()
        with self._lock:
            self.config.stations = stations
            existing = (
                set(self.machines)
                | set(self.danger_zones)
                | set(self.dwell_zones)
                | set(self.stack_lights)
                | set(self.empty_zones)
            )
            incoming = {s.id for s in stations}
            for station in stations:
                self._drop_other_trackers(station.id, station.zone_type)
                if station.zone_type == "danger_zone":
                    if station.id in self.danger_zones:
                        self.danger_zones[station.id].station = station
                    else:
                        self.danger_zones[station.id] = DangerZoneTracker(station, now)
                    continue
                if station.zone_type == "dwell_zone":
                    if station.id in self.dwell_zones:
                        self.dwell_zones[station.id].station = station
                    else:
                        self.dwell_zones[station.id] = DwellZoneTracker(station, now)
                    continue
                if station.zone_type == "stack_light":
                    if station.id in self.stack_lights:
                        self.stack_lights[station.id].station = station
                    else:
                        self.stack_lights[station.id] = StackLightTracker(station, now)
                    continue
                if station.zone_type == "empty_zone":
                    if station.id in self.empty_zones:
                        self.empty_zones[station.id].station = station
                    else:
                        self.empty_zones[station.id] = EmptyZoneTracker(station, now)
                    continue
                if station.id in self.machines:
                    self.machines[station.id].station = station
                else:
                    self.machines[station.id] = StationStateMachine(station, now)
            for stale in existing - incoming:
                self.machines.pop(stale, None)
                self.danger_zones.pop(stale, None)
                self.dwell_zones.pop(stale, None)
                self.stack_lights.pop(stale, None)
                self.empty_zones.pop(stale, None)
                self._centroids.pop(stale, None)
                self._centroid_at.pop(stale, None)
                self.trackers.pop(stale, None)
                self.spectral.pop(stale, None)
            cameras = {camera.id: camera for camera in self.config.cameras}
            for station in stations:
                if station.zone_type != "workstation":
                    self.spectral.pop(station.id, None)
                    continue
                if station.id not in self.spectral:
                    camera = cameras.get(station.camera_id)
                    sample_hz = camera.sample_fps if camera is not None else 4.0
                    spectral_cfg = self.config.spectral_takt
                    self.spectral[station.id] = SpectralTaktAnalyzer(
                        station.id,
                        sample_hz=sample_hz,
                        window=spectral_cfg.window,
                        flow_mode=spectral_cfg.flow_mode,
                        min_hz=spectral_cfg.min_hz,
                        max_hz=spectral_cfg.max_hz,
                        micro_stoppage_s=spectral_cfg.micro_stoppage_s,
                        phase_tolerance=spectral_cfg.phase_tolerance,
                    )
            for station in stations:
                if station.id not in self.trackers:
                    cfg = self.config.object_counter
                    self.trackers[station.id] = CountTracker(
                        min_dwell_s=cfg.min_dwell_s,
                        exit_grace_s=cfg.exit_grace_s,
                        cooldown_s=cfg.cooldown_s,
                        max_match_dist=cfg.max_match_dist,
                    )

    def flush_open_states(self) -> None:
        now = self._clock()
        with self._lock:
            stations = list(self.config.stations)
        for station in stations:
            if station.zone_type == "dwell_zone":
                tracker = self.dwell_zones.get(station.id)
                if tracker is None:
                    continue
                flushed = tracker.flush(now)
                if flushed is None:
                    continue
                self.store.insert(
                    make_event(
                        station.camera_id,
                        station.id,
                        "dwell",
                        flushed.duration_s,
                        {"kind": "presence", "reason": "flush"},
                    )
                )
                self.metrics.add_dwell_seconds(station.id, flushed.duration_s)
                continue
            if station.zone_type != "workstation":
                continue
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
        live = (
            all(
                c.connected
                and c.state == "live"
                and (c.frame_age_s is None or c.frame_age_s <= 5.0)
                for c in cameras
            )
            if cameras
            else False
        )
        return {
            "ok": live and self.detector_error is None,
            "privacy_mode": self.config.privacy_mode,
            "detector": getattr(self.detector, "name", "unknown"),
            "detector_error": self.detector_error,
            "cameras": [c.__dict__ for c in cameras],
            "uptime_s": round(time.time() - self.started_at, 1),
            "spectral_takt": self.spectral_payload(),
            "frames_in_ram": {camera_id: len(ring) for camera_id, ring in self._rings.items()},
            "recording": (
                self.recording.status_payload()
                if self.recording is not None
                else {"enabled": False, "banner": "Recording OFF — no video stored"}
            ),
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

    def _start_readers(self) -> None:
        for camera_id, capture in self.captures.items():
            reader = CameraReader(capture)
            self.readers[camera_id] = reader
            reader.start()

    def _stop_readers(self) -> None:
        readers = list(self.readers.values())
        self.readers = {}
        for reader in readers:
            reader.stop()

    def _drain_commands(self) -> None:
        with self._command_lock:
            pending = list(self._commands)
            self._commands.clear()
        for kind, payload in pending:
            if kind == "config" and isinstance(payload, AppConfig):
                self._apply_config_now(payload)
            elif kind == "secrets":
                self._apply_camera_secrets_now()

    def _frozen_duration(self, camera_id: str, tracker: Any, now: float) -> float:
        stamp = now
        if self._camera_states.get(camera_id) in {"down", "stale"}:
            stamp = self._camera_live_at.get(camera_id, now)
        return float(tracker.duration_s(stamp))

    def _station_duration(self, camera_id: str, machine: StationStateMachine, now: float) -> float:
        return self._frozen_duration(camera_id, machine, now)

    def _default_opener(self, source: str | int) -> Any:
        if isinstance(source, str) and source.strip().lower() in {"synthetic", "demo"}:
            return SyntheticHandle(self.elapsed)
        return default_open_capture(source)

    def spectral_payload(self) -> dict[str, Any]:
        stations = []
        for station_id, analyzer in self.spectral.items():
            snap = analyzer.last_snapshot
            stations.append(
                {
                    "station_id": station_id,
                    "kinetic_energy": snap.kinetic_energy,
                    "spectral_takt_s": snap.spectral_takt_s,
                    "peak_hz": snap.peak_hz,
                    "micro_stoppage": snap.micro_stoppage,
                    "phase_anomaly": snap.phase_anomaly,
                    "samples": snap.samples,
                    "last_peak_interval_s": snap.last_peak_interval_s,
                }
            )
        return {"enabled": self.config.spectral_takt.enabled, "stations": stations}

    def _update_spectral(self, station: StationConfig, frame: np.ndarray, now: float) -> None:
        analyzer = self.spectral.get(station.id)
        if analyzer is None:
            return
        polygon = [(float(x), float(y)) for x, y in station.polygon]
        snap = analyzer.observe_frame(frame, polygon, now)
        self.metrics.set_kinetic_energy(station.id, snap.kinetic_energy)
        self.metrics.set_spectral_takt_seconds(station.id, snap.spectral_takt_s)
        self.metrics.set_micro_stoppage(station.id, snap.micro_stoppage)
        self.metrics.set_phase_anomaly(station.id, snap.phase_anomaly)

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
        self.takt.mark_occupied(station.id, now, occupied)
        takt_s, _last = self.takt.snapshot(station.id)
        self.metrics.set_takt_seconds(station.id, takt_s)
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
        if self.recording is not None:
            self.recording.notify_event(station.camera_id, station.id, now=now)
        self.alerts.maybe_alert(
            station.id,
            station.name,
            machine.state,
            station.alert_cooldown_s,
            station.camera_id,
        )

    def _update_danger_zone(
        self, station: StationConfig, detections: list[Detection], now: float
    ) -> None:
        polygon = [(float(x), float(y)) for x, y in station.polygon]
        occupied = any(
            det.label == "person" and detection_in_zone(det, polygon) for det in detections
        )
        tracker = self.danger_zones.setdefault(station.id, DangerZoneTracker(station, now))
        tracker.station = station
        transition = tracker.update(now, occupied)
        self.metrics.set_station_state(station.id, tracker.state)  # type: ignore[arg-type]
        if transition is None or not transition.entered:
            return
        self.store.insert(
            make_event(
                station.camera_id,
                station.id,
                "danger_zone_intrusion",
                transition.duration_s,
                {"zone_type": "danger_zone"},
            )
        )
        self.metrics.add_danger_intrusion(station.id)
        if self.recording is not None:
            self.recording.notify_event(station.camera_id, station.id, now=now)
        self.alerts.maybe_alert(
            station.id,
            station.name,
            "danger_zone_intrusion",
            station.alert_cooldown_s,
            station.camera_id,
        )

    def _drop_other_trackers(self, station_id: str, zone_type: str) -> None:
        if zone_type != "workstation":
            self.machines.pop(station_id, None)
        if zone_type != "danger_zone":
            self.danger_zones.pop(station_id, None)
        if zone_type != "dwell_zone":
            self.dwell_zones.pop(station_id, None)
        if zone_type != "stack_light":
            self.stack_lights.pop(station_id, None)
        if zone_type != "empty_zone":
            self.empty_zones.pop(station_id, None)

    def _update_dwell_zone(
        self, station: StationConfig, detections: list[Detection], now: float
    ) -> None:
        polygon = [(float(x), float(y)) for x, y in station.polygon]
        present = any(detection_in_zone(det, polygon) for det in detections)
        tracker = self.dwell_zones.setdefault(station.id, DwellZoneTracker(station, now))
        tracker.station = station
        transition = tracker.update(now, present)
        self.metrics.set_station_state(station.id, tracker.state)  # type: ignore[arg-type]
        if transition is None or not transition.completed:
            return
        self.store.insert(
            make_event(
                station.camera_id,
                station.id,
                "dwell",
                transition.duration_s,
                {"kind": "presence", "zone_type": "dwell_zone"},
            )
        )
        self.metrics.add_dwell_seconds(station.id, transition.duration_s)
        if self.recording is not None:
            self.recording.notify_event(station.camera_id, station.id, now=now)

    def _update_stack_light(self, station: StationConfig, frame: np.ndarray, now: float) -> None:
        tracker = self.stack_lights.setdefault(station.id, StackLightTracker(station, now))
        tracker.station = station
        transition = tracker.observe(frame, now)
        self.metrics.set_station_state(station.id, tracker.state)
        self.metrics.set_machine_state(station.id, tracker.state)
        if transition is None:
            return
        self.store.insert(
            make_event(
                station.camera_id,
                station.id,
                transition.current,
                transition.duration_s,
                {
                    "zone_type": "stack_light",
                    "previous": transition.previous,
                    "confidence": round(tracker.last_confidence, 3),
                },
            )
        )
        if transition.current in {"red", "yellow"}:
            self.alerts.maybe_alert(
                station.id,
                station.name,
                transition.current,
                station.alert_cooldown_s,
                station.camera_id,
            )

    def _update_empty_zone(self, station: StationConfig, frame: np.ndarray, now: float) -> None:
        tracker = self.empty_zones.setdefault(station.id, EmptyZoneTracker(station, now))
        tracker.station = station
        reference = self.empty_store.load_reference(station.id)
        area: float | None = None
        if reference is not None:
            polygon = [(float(x), float(y)) for x, y in station.polygon]
            detections = self.latest_detections(station.camera_id)
            person_inside = any(
                det.label == "person" and detection_in_zone(det, polygon) for det in detections
            )
            if person_inside:
                return
            current = crop_zone(frame, polygon)
            area = changed_area_fraction(current, reference, station.empty_pixel_delta)
        transition = tracker.update(now, area, reference is not None)
        self.metrics.set_station_state(station.id, tracker.state)  # type: ignore[arg-type]
        if transition is None or not transition.obstructed:
            return
        self.store.insert(
            make_event(
                station.camera_id,
                station.id,
                "empty_zone_alert",
                transition.duration_s,
                {
                    "zone_type": "empty_zone",
                    "area_fraction": round(transition.area_fraction, 4),
                },
            )
        )
        self.metrics.add_empty_zone_alert(station.id)
        if self.recording is not None:
            self.recording.notify_event(station.camera_id, station.id, now=now)
        self.alerts.maybe_alert(
            station.id,
            station.name,
            "empty_zone_alert",
            station.alert_cooldown_s,
            station.camera_id,
        )

    def capture_empty_reference(self, station_id: str) -> dict[str, object]:
        station = next((item for item in self.config.stations if item.id == station_id), None)
        if station is None or station.zone_type != "empty_zone":
            raise KeyError("unknown empty zone")
        with self._lock:
            frame = self._frames.get(station.camera_id)
            if frame is None:
                raise RuntimeError("no frame in RAM for this camera yet")
            polygon = [(float(x), float(y)) for x, y in station.polygon]
            crop = crop_zone(frame, polygon)
        self.empty_store.save_image(station.id, crop)
        tracker = self.empty_zones.get(station.id)
        if tracker is not None:
            tracker.has_reference = True
            if tracker.state == "unset":
                tracker.state = "clear"
        return self.empty_store.metadata(station.id)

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
        data_root = Path(self.config.database_path).parent
        catalog_root = Path(self.config.object_counter.catalog_dir).resolve()
        ignore = [catalog_root]
        collector_dir = catalog_root / "collector"
        ignore.append(collector_dir)
        with contextlib.suppress(Exception):
            ignore.append(resolve_storage_dir(self.config.recording.storage_dir, data_root))
        with contextlib.suppress(Exception):
            ignore.append(resolve_empty_zone_dir(self.config.empty_zone_ref_dir, data_root))
        leaked = [
            path
            for path in scan_persisted_frames(data_root, ignore_roots=ignore)
            if catalog_root not in path.resolve().parents and path.resolve() != catalog_root
        ]
        if leaked:
            raise RuntimeError(f"privacy_mode violated; frame media on disk: {leaked}")

    def _update_objects(
        self, station: StationConfig, frame: np.ndarray, now: float, elapsed: float
    ) -> None:
        polygon = [(float(x), float(y)) for x, y in station.polygon]
        profiles = self.catalog.list_profiles()
        matches = self.matcher.match(frame, station.id, polygon, profiles, elapsed)
        tracker = self.trackers.setdefault(
            station.id,
            CountTracker(
                min_dwell_s=self.config.object_counter.min_dwell_s,
                exit_grace_s=self.config.object_counter.exit_grace_s,
                cooldown_s=self.config.object_counter.cooldown_s,
                max_match_dist=self.config.object_counter.max_match_dist,
            ),
        )
        completed = tracker.update(station.id, now, matches)
        present = tracker.present(station.id, now)
        names = {profile.id: profile.name for profile in profiles}
        for profile in profiles:
            self.metrics.set_objects_present(
                station.camera_id,
                station.id,
                profile.name,
                present.get(profile.id, 0),
            )
        for item in completed:
            operator = station.operator_label
            self.store.insert_count(
                station.camera_id,
                station.id,
                operator,
                item.object_id,
                item.object_name,
                1,
                item.confidence,
                item.dwell_s,
            )
            self.metrics.add_object_count(station.camera_id, station.id, item.object_name)
            self.takt.mark_object_exit(station.id, now)
            takt_s, _last = self.takt.snapshot(station.id)
            self.metrics.set_takt_seconds(station.id, takt_s)
            del names


def _seed_demo_catalog(catalog: ObjectCatalog) -> None:
    if catalog.list_profiles():
        return
    import cv2

    profile = catalog.create(
        "Demo kit",
        ["station-a", "station-b"],
        operator_label="",
        similarity_threshold=0.55,
        min_dwell_s=2.0,
    )
    for angle in (0, 1):
        image = render_kit_reference(angle)
        ok, buf = cv2.imencode(".png", image)
        if ok:
            catalog.add_reference(profile.id, buf.tobytes(), "image/png", f"kit-{angle}.png")


def _seed_demo_empty_references(store: EmptyZoneStore, config: AppConfig) -> None:
    from taktview.synthetic import render_frame

    empty_stations = [station for station in config.stations if station.zone_type == "empty_zone"]
    if not empty_stations:
        return
    frame = render_frame(0.0)
    for station in empty_stations:
        if store.has_reference(station.id):
            continue
        polygon = [(float(x), float(y)) for x, y in station.polygon]
        store.save_image(station.id, crop_zone(frame, polygon))
