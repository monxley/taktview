"""Prometheus metrics for station state, capture health, and inference."""

from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest

from taktview.models import STACK_LIGHT_STATES, STATION_STATES, StationState


class Metrics:
    def __init__(self) -> None:
        self.registry = CollectorRegistry()
        self.station_state = Gauge(
            "taktview_station_state",
            "1 if the station is currently in this state",
            ["station_id", "state"],
            registry=self.registry,
        )
        self.state_duration = Counter(
            "taktview_station_state_duration_seconds_total",
            "Accumulated seconds spent in each station state",
            ["station_id", "state"],
            registry=self.registry,
        )
        self.camera_fps = Gauge(
            "taktview_camera_fps",
            "Sampled capture FPS",
            ["camera_id"],
            registry=self.registry,
        )
        self.capture_errors = Counter(
            "taktview_capture_errors_total",
            "Capture open/read errors",
            ["camera_id"],
            registry=self.registry,
        )
        self.capture_reconnects = Counter(
            "taktview_capture_reconnects_total",
            "Capture reconnect attempts after a drop",
            ["camera_id"],
            registry=self.registry,
        )
        self.inference_latency = Histogram(
            "taktview_inference_latency_seconds",
            "Detector latency per sampled frame",
            registry=self.registry,
        )
        self.object_count = Counter(
            "taktview_object_count_total",
            "Completed object counts",
            ["camera_id", "station_id", "object_name"],
            registry=self.registry,
        )
        self.objects_present = Gauge(
            "taktview_objects_present",
            "Objects currently on the station table",
            ["camera_id", "station_id", "object_name"],
            registry=self.registry,
        )
        self.danger_intrusions = Counter(
            "taktview_danger_zone_intrusions_total",
            "Anonymized danger-zone intrusion events",
            ["station_id"],
            registry=self.registry,
        )
        self.takt_seconds = Gauge(
            "taktview_takt_seconds",
            "Rolling takt / cycle time in seconds",
            ["station_id"],
            registry=self.registry,
        )
        self.recording_active = Gauge(
            "taktview_recording_active",
            "1 if optional recording is currently enabled",
            registry=self.registry,
        )
        self.recordings_bytes = Counter(
            "taktview_recordings_bytes_total",
            "Bytes written by finalized recording clips",
            registry=self.registry,
        )
        self.recordings_count = Gauge(
            "taktview_recordings_count",
            "Recorded clips currently retained",
            registry=self.registry,
        )
        self.recordings_pruned = Counter(
            "taktview_recordings_pruned_total",
            "Recording clips removed by retention",
            registry=self.registry,
        )
        self.recording_errors = Counter(
            "taktview_recording_errors_total",
            "Recording encode, encrypt, or retention errors",
            registry=self.registry,
        )
        self.machine_state = Gauge(
            "taktview_machine_state",
            "1 if the stack light is currently in this state",
            ["station_id", "state"],
            registry=self.registry,
        )
        self.dwell_seconds = Counter(
            "taktview_dwell_seconds_total",
            "Completed dwell-zone occupancy seconds",
            ["station_id"],
            registry=self.registry,
        )
        self.empty_zone_alerts = Counter(
            "taktview_empty_zone_alerts_total",
            "Anonymized empty-zone obstruction alerts",
            ["station_id"],
            registry=self.registry,
        )
        self.kinetic_energy = Gauge(
            "taktview_kinetic_energy",
            "Scalar optical-flow kinetic energy inside the workstation ROI",
            ["station_id"],
            registry=self.registry,
        )
        self.spectral_takt_seconds = Gauge(
            "taktview_spectral_takt_seconds",
            "STFT fundamental takt-time harmonic in seconds",
            ["station_id"],
            registry=self.registry,
        )
        self.micro_stoppage = Gauge(
            "taktview_micro_stoppage",
            "1 if a kinetic-energy micro-stoppage is currently detected",
            ["station_id"],
            registry=self.registry,
        )
        self.phase_anomaly = Gauge(
            "taktview_cycle_phase_anomaly",
            "1 if the latest cycle interval disagrees with the spectral takt",
            ["station_id"],
            registry=self.registry,
        )
        self.micro_stoppages_total = Counter(
            "taktview_micro_stoppages_total",
            "Rising-edge count of kinetic-energy micro-stoppages",
            ["station_id"],
            registry=self.registry,
        )
        self.audit_chain_length = Gauge(
            "taktview_audit_chain_length",
            "Number of Merkle audit-chain records",
            registry=self.registry,
        )
        self.privacy_budget_remaining = Gauge(
            "taktview_privacy_budget_remaining",
            "Remaining differential-privacy epsilon budget",
            registry=self.registry,
        )
        self.frames_in_ram = Gauge(
            "taktview_frames_in_ram",
            "Frames currently held in the in-memory ring buffer",
            ["camera_id"],
            registry=self.registry,
        )
        self.recording_active.set(0)
        self.recordings_count.set(0)
        self.audit_chain_length.set(0)
        self.privacy_budget_remaining.set(0)
        self._seen_errors: dict[str, int] = {}
        self._seen_reconnects: dict[str, int] = {}
        self._micro_stoppage_on: dict[str, bool] = {}

    def set_station_state(self, station_id: str, state: StationState) -> None:
        for candidate in STATION_STATES:
            self.station_state.labels(station_id=station_id, state=candidate).set(
                1.0 if candidate == state else 0.0
            )

    def add_state_duration(self, station_id: str, state: StationState, duration_s: float) -> None:
        if duration_s > 0:
            self.state_duration.labels(station_id=station_id, state=state).inc(duration_s)

    def set_camera_fps(self, camera_id: str, fps: float) -> None:
        self.camera_fps.labels(camera_id=camera_id).set(fps)

    def sync_capture_counters(self, camera_id: str, errors: int, reconnects: int) -> None:
        prev_err = self._seen_errors.get(camera_id, 0)
        prev_rec = self._seen_reconnects.get(camera_id, 0)
        if errors > prev_err:
            self.capture_errors.labels(camera_id=camera_id).inc(errors - prev_err)
        if reconnects > prev_rec:
            self.capture_reconnects.labels(camera_id=camera_id).inc(reconnects - prev_rec)
        self._seen_errors[camera_id] = errors
        self._seen_reconnects[camera_id] = reconnects

    def observe_inference(self, latency_s: float) -> None:
        self.inference_latency.observe(latency_s)

    def add_object_count(
        self, camera_id: str, station_id: str, object_name: str, count: int = 1
    ) -> None:
        self.object_count.labels(
            camera_id=camera_id, station_id=station_id, object_name=object_name
        ).inc(count)

    def set_objects_present(
        self, camera_id: str, station_id: str, object_name: str, present: int
    ) -> None:
        self.objects_present.labels(
            camera_id=camera_id, station_id=station_id, object_name=object_name
        ).set(present)

    def add_danger_intrusion(self, station_id: str) -> None:
        self.danger_intrusions.labels(station_id=station_id).inc()

    def set_takt_seconds(self, station_id: str, takt_s: float | None) -> None:
        if takt_s is None:
            return
        self.takt_seconds.labels(station_id=station_id).set(takt_s)

    def set_machine_state(self, station_id: str, state: str) -> None:
        for candidate in STACK_LIGHT_STATES:
            self.machine_state.labels(station_id=station_id, state=candidate).set(
                1.0 if candidate == state else 0.0
            )

    def add_dwell_seconds(self, station_id: str, duration_s: float) -> None:
        if duration_s > 0:
            self.dwell_seconds.labels(station_id=station_id).inc(duration_s)

    def add_empty_zone_alert(self, station_id: str) -> None:
        self.empty_zone_alerts.labels(station_id=station_id).inc()

    def set_kinetic_energy(self, station_id: str, energy: float) -> None:
        self.kinetic_energy.labels(station_id=station_id).set(max(0.0, energy))

    def set_spectral_takt_seconds(self, station_id: str, takt_s: float | None) -> None:
        if takt_s is None:
            return
        self.spectral_takt_seconds.labels(station_id=station_id).set(takt_s)

    def set_micro_stoppage(self, station_id: str, active: bool) -> None:
        self.micro_stoppage.labels(station_id=station_id).set(1.0 if active else 0.0)
        previous = self._micro_stoppage_on.get(station_id, False)
        if active and not previous:
            self.micro_stoppages_total.labels(station_id=station_id).inc()
        self._micro_stoppage_on[station_id] = active

    def set_phase_anomaly(self, station_id: str, active: bool) -> None:
        self.phase_anomaly.labels(station_id=station_id).set(1.0 if active else 0.0)

    def set_audit_chain_length(self, length: int) -> None:
        self.audit_chain_length.set(max(0, length))

    def set_privacy_budget_remaining(self, remaining: float) -> None:
        self.privacy_budget_remaining.set(max(0.0, remaining))

    def set_frames_in_ram(self, camera_id: str, count: int) -> None:
        self.frames_in_ram.labels(camera_id=camera_id).set(max(0, count))

    def set_recording_active(self, active: bool) -> None:
        self.recording_active.set(1.0 if active else 0.0)

    def add_recording_bytes(self, size_bytes: int) -> None:
        if size_bytes > 0:
            self.recordings_bytes.inc(size_bytes)

    def set_recordings_count(self, count: int) -> None:
        self.recordings_count.set(max(0, count))

    def add_recordings_pruned(self, count: int) -> None:
        if count > 0:
            self.recordings_pruned.inc(count)

    def add_recording_error(self) -> None:
        self.recording_errors.inc()

    def render(self) -> bytes:
        return generate_latest(self.registry)
