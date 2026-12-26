"""Zero-biometric optical-flow kinetic energy and spectral takt analysis.

Dense or sparse optical flow is reduced to a scalar kinetic energy
``E(t) = sum ||v(x, y, t)||^2`` inside each workstation ROI. Only that
scalar series is retained. Flow fields, silhouettes, faces, and person
tracks are discarded immediately after the reduction.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

from taktview.empty_zone import crop_zone, polygon_mask

FlowMode = Literal["dense", "sparse"]


@dataclass(frozen=True)
class SpectralSnapshot:
    station_id: str
    kinetic_energy: float
    spectral_takt_s: float | None
    peak_hz: float | None
    micro_stoppage: bool
    phase_anomaly: bool
    samples: int
    last_peak_interval_s: float | None


def roi_gray(
    frame: np.ndarray, polygon: list[tuple[float, float]]
) -> tuple[np.ndarray, np.ndarray]:
    """Return a grayscale ROI crop and a binary mask. Both stay in RAM."""
    crop = crop_zone(frame, polygon)
    if crop.size == 0:
        empty = np.zeros((1, 1), dtype=np.uint8)
        return empty, empty
    gray: np.ndarray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY) if crop.ndim == 3 else crop
    mask = polygon_mask(frame, polygon, crop.shape[:2])
    if int(mask.max()) == 0:
        mask[:, :] = 255
    height, width = gray.shape[:2]
    longest = max(height, width)
    if longest > 96:
        scale = 96.0 / float(longest)
        new_size = (max(8, int(round(width * scale))), max(8, int(round(height * scale))))
        gray = np.asarray(cv2.resize(gray, new_size, interpolation=cv2.INTER_AREA))
        resized_mask = cv2.resize(mask, new_size, interpolation=cv2.INTER_NEAREST)
        mask = np.asarray(resized_mask, dtype=np.uint8)
    return gray, mask


def dense_kinetic_energy(
    prev_gray: np.ndarray,
    gray: np.ndarray,
    mask: np.ndarray,
    dt: float = 1.0,
) -> float:
    """Farneback dense flow reduced to median-cancelled kinetic energy."""
    if prev_gray.shape != gray.shape or gray.size == 0:
        return 0.0
    flow = cv2.calcOpticalFlowFarneback(
        prev_gray,
        gray,
        None,
        0.5,
        3,
        15,
        3,
        5,
        1.2,
        0,
    )
    energy = _normalized_energy(flow[..., 0], flow[..., 1], mask, dt)
    del flow
    return energy


def sparse_kinetic_energy(
    prev_gray: np.ndarray,
    gray: np.ndarray,
    mask: np.ndarray,
    dt: float = 1.0,
) -> float:
    """Lucas-Kanade sparse flow reduced to median-cancelled kinetic energy."""
    if prev_gray.shape != gray.shape or gray.size == 0:
        return 0.0
    points = cv2.goodFeaturesToTrack(
        prev_gray,
        maxCorners=80,
        qualityLevel=0.01,
        minDistance=4,
        mask=mask if mask.shape == prev_gray.shape else None,
    )
    if points is None or len(points) == 0:
        return 0.0
    nxt, status, _err = cv2.calcOpticalFlowPyrLK(prev_gray, gray, points, None)
    if nxt is None or status is None:
        return 0.0
    dxs: list[float] = []
    dys: list[float] = []
    for prev_pt, next_pt, ok in zip(points, nxt, status, strict=False):
        if int(ok[0]) != 1:
            continue
        dxs.append(float(next_pt[0][0] - prev_pt[0][0]))
        dys.append(float(next_pt[0][1] - prev_pt[0][1]))
    if not dxs:
        return 0.0
    dx = np.asarray(dxs, dtype=np.float64)
    dy = np.asarray(dys, dtype=np.float64)
    dx = dx - float(np.median(dx))
    dy = dy - float(np.median(dy))
    denom = max(1, dx.size) * max(dt, 1e-3) ** 2
    return float(np.sum(dx * dx + dy * dy) / denom)


def _normalized_energy(
    flow_x: np.ndarray, flow_y: np.ndarray, mask: np.ndarray, dt: float
) -> float:
    if mask.shape == flow_x.shape:
        selected = mask > 0
        vx = flow_x[selected]
        vy = flow_y[selected]
    else:
        vx = flow_x.reshape(-1)
        vy = flow_y.reshape(-1)
    if vx.size == 0:
        return 0.0
    vx = vx.astype(np.float64) - float(np.median(vx))
    vy = vy.astype(np.float64) - float(np.median(vy))
    denom = float(vx.size) * max(dt, 1e-3) ** 2
    return float(np.sum(vx * vx + vy * vy) / denom)


def kinetic_energy(
    prev_gray: np.ndarray,
    gray: np.ndarray,
    mask: np.ndarray,
    mode: FlowMode = "dense",
    dt: float = 1.0,
) -> float:
    if mode == "sparse":
        return sparse_kinetic_energy(prev_gray, gray, mask, dt)
    if mode == "dense":
        return dense_kinetic_energy(prev_gray, gray, mask, dt)
    raise ValueError(f"unknown flow mode: {mode}")


def _parabolic_peak(magnitudes: np.ndarray, index: int) -> float:
    if index <= 0 or index >= len(magnitudes) - 1:
        return float(index)
    left = float(magnitudes[index - 1])
    center = float(magnitudes[index])
    right = float(magnitudes[index + 1])
    denom = left - 2.0 * center + right
    if abs(denom) < 1e-12:
        return float(index)
    return float(index) + 0.5 * (left - right) / denom


def stft_peak_hz(
    energy: np.ndarray,
    sample_hz: float,
    *,
    min_hz: float = 0.04,
    max_hz: float = 1.5,
    nperseg: int | None = None,
) -> tuple[float | None, np.ndarray, np.ndarray]:
    """Average STFT power and return the dominant in-band frequency."""
    if sample_hz <= 0 or energy.size < 8:
        empty = np.zeros(0, dtype=np.float64)
        return None, empty, empty
    n = int(energy.size)
    window_len = nperseg if nperseg is not None else min(n, max(16, n // 2))
    window_len = max(8, min(window_len, n))
    hop = max(1, window_len // 2)
    window = np.hanning(window_len)
    acc: np.ndarray | None = None
    frames = 0
    centered = energy.astype(np.float64) - float(np.mean(energy))
    for start in range(0, n - window_len + 1, hop):
        segment = centered[start : start + window_len] * window
        spectrum = np.abs(np.fft.rfft(segment)) ** 2
        acc = spectrum if acc is None else acc + spectrum
        frames += 1
    if acc is None or frames == 0:
        # Fall back to a single FFT of the whole series.
        spectrum = np.abs(np.fft.rfft(centered * np.hanning(n))) ** 2
        acc = spectrum
        window_len = n
        frames = 1
    power = acc / float(frames)
    freqs = np.fft.rfftfreq(window_len, d=1.0 / sample_hz)
    band = (freqs >= min_hz) & (freqs <= min(max_hz, sample_hz / 2.0 - 1e-9))
    if not np.any(band):
        return None, freqs, power
    band_power = np.where(band, power, 0.0)
    peak_index = int(np.argmax(band_power))
    if float(band_power[peak_index]) <= 0.0:
        return None, freqs, power
    # MAD noise floor so a single loud bin is not enough on its own.
    band_vals = band_power[band]
    median = float(np.median(band_vals))
    mad = float(np.median(np.abs(band_vals - median))) or 1e-12
    if float(band_power[peak_index]) < median + 3.0 * mad:
        return None, freqs, power
    log_power = np.log(np.maximum(band_power, 1e-18))
    refined = _parabolic_peak(log_power, peak_index)
    df = float(freqs[1] - freqs[0]) if len(freqs) > 1 else 0.0
    peak_hz = max(min_hz, refined * df) if df > 0 else float(freqs[peak_index])
    hps = _hps_peak_hz(power, freqs, min_hz, max_hz)
    # If the STFT peak sits on the 2f harmonic, prefer the HPS fundamental.
    if hps is not None and peak_hz > 0 and abs(peak_hz - 2.0 * hps) / peak_hz < 0.18:
        peak_hz = hps
    return peak_hz, freqs, power


def _hps_peak_hz(
    power: np.ndarray, freqs: np.ndarray, min_hz: float, max_hz: float
) -> float | None:
    if power.size < 8 or freqs.size != power.size:
        return None
    hps = power.astype(np.float64).copy()
    for harmonic in (2, 3):
        compressed = power[::harmonic]
        hps[: compressed.size] *= compressed
    band = (freqs >= min_hz) & (freqs <= max_hz)
    if not np.any(band):
        return None
    idx = int(np.argmax(np.where(band, hps, 0.0)))
    if float(hps[idx]) <= 0.0:
        return None
    return float(freqs[idx])


def resample_uniform(
    times: np.ndarray, values: np.ndarray, sample_hz: float
) -> tuple[np.ndarray, np.ndarray]:
    if times.size < 2 or sample_hz <= 0:
        return times, values
    start = float(times[0])
    end = float(times[-1])
    if end <= start:
        return times, values
    grid = np.arange(start, end + 1e-9, 1.0 / sample_hz)
    resampled = np.interp(grid, times, values)
    return grid, resampled


def flicker_alias_warning(sample_fps: float, min_hz: float, max_hz: float) -> str | None:
    if sample_fps <= 0:
        return None
    # 100 Hz mains flicker aliases to |100 - k * fs|.
    alias = abs(100.0 - round(100.0 / sample_fps) * sample_fps)
    if min_hz <= alias <= max_hz:
        return (
            f"sample_fps={sample_fps:g} aliases 100 Hz mains flicker into the takt band; "
            "choose a sample rate that keeps the alias outside min_hz..max_hz"
        )
    return None


def detect_energy_peaks(energy: np.ndarray, min_distance: int) -> list[int]:
    if energy.size < 3:
        return []
    threshold = float(np.median(energy) + 0.25 * np.std(energy))
    peaks: list[int] = []
    last = -min_distance
    for i in range(1, int(energy.size) - 1):
        if i - last < min_distance:
            continue
        value = float(energy[i])
        if value >= threshold and value >= float(energy[i - 1]) and value >= float(energy[i + 1]):
            peaks.append(i)
            last = i
    return peaks


class SpectralTaktAnalyzer:
    """Per-station kinetic-energy history and real-time spectral takt."""

    def __init__(
        self,
        station_id: str,
        *,
        sample_hz: float = 8.0,
        window: int = 256,
        flow_mode: FlowMode = "dense",
        min_hz: float = 0.04,
        max_hz: float = 1.5,
        micro_stoppage_s: float = 1.5,
        phase_tolerance: float = 0.35,
    ) -> None:
        self.station_id = station_id
        self.sample_hz = max(0.2, sample_hz)
        self.window = max(16, window)
        self.flow_mode = flow_mode
        self.min_hz = min_hz
        self.max_hz = max_hz
        self.micro_stoppage_s = max(0.2, micro_stoppage_s)
        self.phase_tolerance = max(0.05, phase_tolerance)
        self._prev_gray: np.ndarray | None = None
        self._prev_mask: np.ndarray | None = None
        self._prev_at: float | None = None
        self._prev_luma: float | None = None
        self._times: deque[float] = deque(maxlen=self.window)
        self._energy: deque[float] = deque(maxlen=self.window)
        self._low_since: float | None = None
        self._saw_cycle = False
        self._locked_takt_s: float | None = None
        self._active_baseline: float | None = None
        self._phase_hits = 0
        self.flicker_warning = flicker_alias_warning(self.sample_hz, self.min_hz, self.max_hz)
        self.last_energy = 0.0
        self.last_snapshot = SpectralSnapshot(
            station_id=station_id,
            kinetic_energy=0.0,
            spectral_takt_s=None,
            peak_hz=None,
            micro_stoppage=False,
            phase_anomaly=False,
            samples=0,
            last_peak_interval_s=None,
        )

    def reset(self) -> None:
        self._prev_gray = None
        self._prev_mask = None
        self._prev_at = None
        self._prev_luma = None
        self._times.clear()
        self._energy.clear()
        self._low_since = None
        self._saw_cycle = False
        self._locked_takt_s = None
        self._active_baseline = None
        self._phase_hits = 0
        self.last_energy = 0.0

    def observe_energy(self, now: float, energy: float) -> SpectralSnapshot:
        """Ingest a precomputed scalar energy sample. Used by tests and the pipeline."""
        self.last_energy = max(0.0, float(energy))
        self._times.append(now)
        self._energy.append(self.last_energy)
        self.last_snapshot = self._analyze(now)
        return self.last_snapshot

    def observe_frame(
        self,
        frame: np.ndarray,
        polygon: list[tuple[float, float]],
        now: float,
    ) -> SpectralSnapshot:
        gray, mask = roi_gray(frame, polygon)
        energy = 0.0
        dt = 1.0 / self.sample_hz
        if self._prev_at is not None:
            dt = max(1e-3, now - self._prev_at)
        luma = float(np.mean(gray)) if gray.size else 0.0
        flicker = (
            self._prev_luma is not None and abs(luma - self._prev_luma) > 18.0 and energy == 0.0
        )
        if self._prev_gray is not None and self._prev_mask is not None:
            energy = kinetic_energy(self._prev_gray, gray, mask, self.flow_mode, dt=dt)
        if flicker:
            energy *= 0.25
        self._prev_gray = gray
        self._prev_mask = mask
        self._prev_at = now
        self._prev_luma = luma
        return self.observe_energy(now, energy)

    def _sample_hz(self) -> float:
        if len(self._times) < 2:
            return self.sample_hz
        dt = (self._times[-1] - self._times[0]) / max(1, len(self._times) - 1)
        if dt <= 1e-6:
            return self.sample_hz
        return 1.0 / dt

    def _analyze(self, now: float) -> SpectralSnapshot:
        energy = np.asarray(self._energy, dtype=np.float64)
        times = np.asarray(self._times, dtype=np.float64)
        sample_hz = self._sample_hz()
        if times.size == energy.size and times.size >= 8:
            _grid, energy = resample_uniform(times, energy, sample_hz)
        peak_hz, _freqs, _power = stft_peak_hz(
            energy,
            sample_hz,
            min_hz=self.min_hz,
            max_hz=self.max_hz,
        )
        takt_s = (1.0 / peak_hz) if peak_hz and peak_hz > 0 else None
        peak_interval = self._median_peak_interval(energy, sample_hz, takt_s)
        if (
            peak_interval is not None
            and peak_interval > 0
            and (takt_s is None or abs(takt_s - peak_interval) / peak_interval > 0.2)
        ):
            takt_s = peak_interval
            peak_hz = 1.0 / peak_interval
        if takt_s is not None:
            self._saw_cycle = True
            if self._locked_takt_s is None:
                self._locked_takt_s = takt_s
            else:
                self._locked_takt_s = 0.85 * self._locked_takt_s + 0.15 * takt_s
        locked = self._locked_takt_s if self._locked_takt_s is not None else takt_s
        micro = self._micro_stoppage(now, energy, locked)
        anomaly, interval = self._phase_anomaly(energy, sample_hz, locked)
        if locked is not None:
            takt_s = locked
            peak_hz = 1.0 / locked if locked > 0 else peak_hz
        return SpectralSnapshot(
            station_id=self.station_id,
            kinetic_energy=self.last_energy,
            spectral_takt_s=takt_s,
            peak_hz=peak_hz,
            micro_stoppage=micro,
            phase_anomaly=anomaly,
            samples=int(energy.size),
            last_peak_interval_s=interval,
        )

    def _micro_stoppage(self, now: float, energy: np.ndarray, takt_s: float | None) -> bool:
        if energy.size < 8 or not self._saw_cycle:
            self._low_since = None
            return False
        if self.last_energy > 0:
            if self._active_baseline is None:
                self._active_baseline = self.last_energy
            elif self.last_energy >= (self._active_baseline * 0.5):
                self._active_baseline = 0.9 * self._active_baseline + 0.1 * self.last_energy
        baseline = (
            self._active_baseline if self._active_baseline is not None else float(np.median(energy))
        )
        floor = max(1e-6, baseline * 0.18)
        if self.last_energy <= floor:
            if self._low_since is None:
                self._low_since = now
        else:
            self._low_since = None
            return False
        held = 0.0 if self._low_since is None else max(0.0, now - self._low_since)
        min_hold = self.micro_stoppage_s
        if takt_s is not None:
            # Stay above the natural low-energy half of a work cycle.
            min_hold = max(min_hold, takt_s * 0.7)
        return held >= min_hold

    def _phase_anomaly(
        self,
        energy: np.ndarray,
        sample_hz: float,
        takt_s: float | None,
    ) -> tuple[bool, float | None]:
        if takt_s is None or energy.size < 12 or sample_hz <= 0:
            return False, None
        interval = self._peak_interval(energy, sample_hz, takt_s)
        if interval is None:
            return False, None
        deviation = abs(interval - takt_s) / takt_s
        if deviation > self.phase_tolerance:
            self._phase_hits += 1
        else:
            self._phase_hits = 0
        return self._phase_hits >= 2, interval

    def _peak_interval(
        self, energy: np.ndarray, sample_hz: float, takt_s: float | None
    ) -> float | None:
        if energy.size < 12 or sample_hz <= 0:
            return None
        guess = takt_s if takt_s is not None else 2.0
        min_distance = max(2, int(round(0.45 * guess * sample_hz)))
        peaks = detect_energy_peaks(energy, min_distance)
        if len(peaks) < 2:
            return None
        return (peaks[-1] - peaks[-2]) / sample_hz

    def _median_peak_interval(
        self, energy: np.ndarray, sample_hz: float, takt_s: float | None
    ) -> float | None:
        if energy.size < 12 or sample_hz <= 0:
            return None
        del takt_s
        min_distance = max(2, int(round(0.35 * sample_hz)))
        peaks = detect_energy_peaks(energy, min_distance)
        if len(peaks) < 2:
            return None
        intervals = [(peaks[i] - peaks[i - 1]) / sample_hz for i in range(1, len(peaks))]
        return float(np.median(np.asarray(intervals, dtype=np.float64)))


def render_periodic_roi_frame(
    elapsed_s: float,
    *,
    period_s: float = 3.0,
    width: int = 160,
    height: int = 120,
    freeze: bool = False,
    frozen_at: float | None = None,
) -> np.ndarray:
    """Synthetic workstation ROI: a bright blob whose cycle energy repeats every ``period_s``.

    The blob travels across the bench for the first half of each cycle and
    parks for the second half, so ``E(t)`` pulses once per takt. No faces,
    silhouettes, or identity cues are drawn.
    """
    frame = np.zeros((height, width, 3), dtype=np.uint8)
    frame[:, :] = (18, 20, 22)
    frame[int(height * 0.55) :, :] = (32, 36, 40)
    t = frozen_at if freeze and frozen_at is not None else elapsed_s
    phase = (t % period_s) / period_s
    travel = phase / 0.5 if phase < 0.5 else 1.0
    cx = int(round(width * (0.22 + 0.56 * travel)))
    cy = int(round(height * 0.48))
    radius = max(6, width // 14)
    cv2.circle(frame, (cx, cy), radius, (210, 214, 220), -1)
    cv2.circle(frame, (cx, cy), max(2, radius // 3), (90, 96, 104), -1)
    return frame
