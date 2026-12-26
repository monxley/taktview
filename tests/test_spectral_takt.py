from __future__ import annotations

import numpy as np

from taktview.spectral_takt import (
    SpectralTaktAnalyzer,
    kinetic_energy,
    render_periodic_roi_frame,
    roi_gray,
    stft_peak_hz,
)

ROI = [(0.05, 0.05), (0.95, 0.05), (0.95, 0.95), (0.05, 0.95)]


def test_scalar_kinetic_energy_from_periodic_roi_motion() -> None:
    prev = render_periodic_roi_frame(0.0, period_s=3.0)
    curr = render_periodic_roi_frame(0.08, period_s=3.0)
    prev_gray, mask = roi_gray(prev, ROI)
    gray, _ = roi_gray(curr, ROI)
    energy = kinetic_energy(prev_gray, gray, mask, "dense")
    still = kinetic_energy(prev_gray, prev_gray, mask, "dense")
    assert energy > 0.0
    assert still < energy
    sparse = kinetic_energy(prev_gray, gray, mask, "sparse")
    assert sparse >= 0.0


def test_stft_recovers_known_period_from_energy_series() -> None:
    sample_hz = 12.0
    period_s = 4.0
    times = np.arange(0.0, 32.0, 1.0 / sample_hz)
    energy = 10.0 + 8.0 * (np.sin(2.0 * np.pi * times / period_s) ** 2)
    peak_hz, _freqs, _power = stft_peak_hz(energy, sample_hz, min_hz=0.08, max_hz=1.0)
    assert peak_hz is not None
    recovered = 1.0 / peak_hz
    # sin^2 has period T/2, so the energy harmonic is 2 Hz / period.
    assert abs(recovered - period_s / 2.0) < 0.35


def test_synthetic_periodic_roi_recovers_takt_time() -> None:
    period_s = 3.0
    fps = 12.0
    analyzer = SpectralTaktAnalyzer(
        "station-a",
        sample_hz=fps,
        window=256,
        min_hz=0.08,
        max_hz=1.2,
    )
    snap = analyzer.last_snapshot
    for i in range(int(fps * 24)):
        now = i / fps
        frame = render_periodic_roi_frame(now, period_s=period_s)
        snap = analyzer.observe_frame(frame, ROI, now)
    assert snap.spectral_takt_s is not None
    assert abs(snap.spectral_takt_s - period_s) / period_s < 0.15
    assert snap.samples >= 64
    # Analyzer keeps only the previous grayscale ROI, never a stored silhouette history.
    assert analyzer._prev_gray is not None
    assert analyzer._prev_gray.ndim == 2


def test_micro_stoppage_detected_after_periodic_motion() -> None:
    period_s = 3.0
    fps = 12.0
    analyzer = SpectralTaktAnalyzer(
        "station-a",
        sample_hz=fps,
        window=256,
        min_hz=0.08,
        max_hz=1.2,
        micro_stoppage_s=1.2,
    )
    snap = analyzer.last_snapshot
    for i in range(int(fps * 18)):
        now = i / fps
        snap = analyzer.observe_frame(render_periodic_roi_frame(now, period_s=period_s), ROI, now)
    assert snap.spectral_takt_s is not None
    assert snap.micro_stoppage is False
    for i in range(int(fps * 3)):
        now = 18.0 + i / fps
        frame = render_periodic_roi_frame(now, period_s=period_s, freeze=True, frozen_at=18.0)
        snap = analyzer.observe_frame(frame, ROI, now)
    assert snap.micro_stoppage is True
    assert snap.kinetic_energy < 1.0


def test_cycle_phase_anomaly_on_stretched_interval() -> None:
    fps = 10.0
    takt = 2.0
    analyzer = SpectralTaktAnalyzer(
        "station-a",
        sample_hz=fps,
        window=200,
        min_hz=0.1,
        max_hz=1.2,
        phase_tolerance=0.25,
    )
    snap = analyzer.last_snapshot
    # Regular energy peaks every 2 s (sin^2 period is takt/2, so drive at 2*takt).
    for i in range(100):
        now = i / fps
        energy = 12.0 + 10.0 * (np.sin(np.pi * now / takt) ** 2)
        snap = analyzer.observe_energy(now, energy)
    assert snap.spectral_takt_s is not None
    recovered = snap.spectral_takt_s
    # Stretch the series: hold low energy, then emit one late peak.
    for i in range(100, 140):
        now = i / fps
        energy = 40.0 if i == 128 else 2.0
        snap = analyzer.observe_energy(now, energy)
    assert snap.last_peak_interval_s is not None
    assert abs(snap.last_peak_interval_s - recovered) / recovered > 0.25
    assert snap.phase_anomaly is True
