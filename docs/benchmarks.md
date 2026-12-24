# Benchmarks

These numbers are **benchmark VM measurements**, not N100, Jetson, or customer-site claims.

They come from `scripts/bench.py` on the machine that produced this revision. The run used the mock detector, synthetic cameras, and the v0.4 demo zones. Capture sample-rate sleep was disabled so FPS and latency reflect pipeline work rather than the configured 2–5 FPS sample interval.

## Host

| Item | Value |
| --- | --- |
| Label | benchmark VM measurements, not N100/Jetson claims |
| OS | Linux 6.12.120+ x86_64 |
| CPU | Intel(R) Xeon(R) Processor, 4 logical CPUs |
| Python | 3.12.3 |
| Detector | `mock` |
| Source | `synthetic` |
| Duration per case | 4.0 s |

## Results

Reproduce with:

```bash
python scripts/bench.py --seconds 4 --cameras 1,2,4
```

| Cameras | Ticks | Frames | Wall s | Total FPS | FPS / camera | Mean latency ms | P95 latency ms | CPU % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 1024 | 1024 | 4.004 | 255.717 | 255.717 | 3.908 | 5.986 | 98.89 |
| 2 | 609 | 1218 | 4.006 | 304.056 | 152.028 | 6.571 | 7.235 | 100.10 |
| 4 | 311 | 1244 | 4.011 | 310.168 | 77.542 | 12.869 | 15.552 | 99.73 |

CPU percent is process user+system time divided by wall time, so 100% means about one fully busy core.

## What this does not measure

- Intel N100 / N150 mini-PC throughput
- Jetson Orin Nano Super throughput
- ONNX Runtime detector cost (this run used `mock`)
- Real RTSP cameras, lighting, or stack-light hardware
- A 30-day pilot or customer deployment

Re-run the script on the target box before quoting any site-specific capacity.
