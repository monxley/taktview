#!/usr/bin/env python3
"""Reproducible synthetic multi-camera benchmark for Taktview.

Measures actual pipeline FPS, tick latency, and process CPU on this machine.
Results are host measurements, not N100 / Jetson claims.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from taktview.alerts import AlertDispatcher  # noqa: E402
from taktview.config import AppConfig, CameraConfig, load_config  # noqa: E402
from taktview.metrics import Metrics  # noqa: E402
from taktview.pipeline import Pipeline  # noqa: E402
from taktview.storage import EventStore  # noqa: E402


def _cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.exists():
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or "unknown"


def _process_cpu_seconds() -> float:
    usage = os.times()
    return float(usage.user + usage.system)


def build_config(base: AppConfig, cameras: int, work: Path) -> AppConfig:
    camera_cfgs = []
    stations = []
    template_stations = list(base.stations)
    for index in range(cameras):
        cam_id = f"cam-{index + 1}"
        camera_cfgs.append(
            CameraConfig(
                id=cam_id,
                name=f"Bench camera {index + 1}",
                source="synthetic",
                sample_fps=30.0,
            )
        )
        for station in template_stations:
            clone = station.model_copy(
                update={
                    "id": f"{station.id}-{index + 1}",
                    "name": f"{station.name} {index + 1}",
                    "camera_id": cam_id,
                }
            )
            stations.append(clone)
    return base.model_copy(
        update={
            "database_path": str(work / "bench.db"),
            "cameras": camera_cfgs,
            "stations": stations,
            "object_counter": base.object_counter.model_copy(
                update={"catalog_dir": str(work / "object-catalog"), "backend": "mock"}
            ),
            "empty_zone_ref_dir": "data/empty-zone-refs",
            "detector": base.detector.model_copy(update={"backend": "mock"}),
        }
    )


def run_case(config: AppConfig, seconds: float) -> dict[str, float | int]:
    store = EventStore(config.database_path)
    pipeline = Pipeline(
        config,
        store,
        Metrics(),
        AlertDispatcher(config.alerts, clock=time.monotonic),
        autostart=False,
    )
    for capture in pipeline.captures.values():
        # Measure processing throughput, not the configured sample-rate sleep.
        capture._sleep = lambda _seconds: None
    latencies: list[float] = []
    frames = 0
    cpu0 = _process_cpu_seconds()
    wall0 = time.perf_counter()
    try:
        deadline = wall0 + seconds
        while time.perf_counter() < deadline:
            t0 = time.perf_counter()
            pipeline.tick_once()
            latencies.append(time.perf_counter() - t0)
            frames += len(config.cameras)
    finally:
        pipeline.stop()
        store.close()
    wall = max(1e-6, time.perf_counter() - wall0)
    cpu = max(0.0, _process_cpu_seconds() - cpu0)
    ordered = sorted(latencies)
    p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))] if ordered else 0.0
    return {
        "cameras": len(config.cameras),
        "ticks": len(latencies),
        "frames": frames,
        "wall_s": round(wall, 3),
        "fps_total": round(frames / wall, 3),
        "fps_per_camera": round((frames / wall) / max(1, len(config.cameras)), 3),
        "latency_ms_mean": round(statistics.fmean(latencies) * 1000.0, 3) if latencies else 0.0,
        "latency_ms_p95": round(p95 * 1000.0, 3),
        "cpu_percent": round((cpu / wall) * 100.0, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=4.0)
    parser.add_argument("--cameras", default="1,2,4")
    parser.add_argument("--config", default=str(ROOT / "config.example.yaml"))
    parser.add_argument("--json-out", default="")
    args = parser.parse_args()
    counts = [int(item) for item in str(args.cameras).split(",") if item.strip()]
    base = load_config(args.config)
    work = Path(os.environ.get("TAKTVIEW_BENCH_DIR", "/tmp/taktview-bench"))
    work.mkdir(parents=True, exist_ok=True)
    results = []
    for count in counts:
        case_dir = work / f"cams-{count}"
        case_dir.mkdir(parents=True, exist_ok=True)
        config = build_config(base, count, case_dir)
        results.append(run_case(config, args.seconds))
    payload = {
        "label": "benchmark VM measurements, not N100/Jetson claims",
        "hardware": {
            "system": platform.system(),
            "release": platform.release(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cpu_model": _cpu_model(),
            "cpu_count": os.cpu_count(),
        },
        "detector": "mock",
        "source": "synthetic",
        "sample_fps_cap": 30.0,
        "capture_sleep": "disabled so FPS/latency reflect pipeline work",
        "seconds_per_case": args.seconds,
        "results": results,
    }
    text = json.dumps(payload, indent=2)
    print(text)
    if args.json_out:
        Path(args.json_out).write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
