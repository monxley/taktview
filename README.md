# Taktview

Local-first shopfloor workstation analytics and safety monitor. Taktview watches stations for occupancy, idle time, and phone-in-zone events so a cell can recover uptime and takt. It is not a face-recognition or video-archive product.

- Apache-2.0
- OpenCV capture + ONNX Runtime detection
- Privacy mode on by default: frames stay in RAM, SQLite keeps anonymized zone events only
- Demo stream and mock detector so `docker compose up` works without a camera or model weights

## Quickstart

```bash
docker compose up --build
```

Open [http://127.0.0.1:8080](http://127.0.0.1:8080). The default config uses the built-in synthetic line (`source: synthetic`) and the `mock` detector. You should see two stations change among `active`, `idle`, `absent`, and `phone` within about a minute.

Without Docker:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e .
TAKTVIEW_CONFIG=config.example.yaml python -m taktview
```

Point a camera at an MP4 by editing `config.yaml`:

```yaml
cameras:
  - id: cam-1
    name: Cell 1
    source: /data/cell1.mp4   # or rtsp://... or USB index 0
    sample_fps: 3
```

Mount the file into the container if you use Compose.

## Privacy by design

| Rule | MVP behavior |
| --- | --- |
| Face recognition | Not implemented, and not planned |
| Raw video on disk | Not written while `privacy_mode: true` (required) |
| Snapshots | Served from RAM for zone setup only, `Cache-Control: no-store` |
| Database | `timestamp`, `camera_id`, `station_id`, `state`, `duration_s`, `metadata_json` |

See [SECURITY.md](SECURITY.md) for the threat model and honest limitations.

## Detection backends

Set `detector.backend` in config:

- `mock` — deterministic demo detections (default)
- `motion` — OpenCV background subtraction
- `onnx` — Apache-2.0 COCO model through ONNX Runtime

Use **RF-DETR Nano / Small / Medium / Large**, **D-FINE**, or **RT-DETR** ONNX exports. Details and checksum slot: [docs/models.md](docs/models.md).

**Do not use Ultralytics YOLO (v5/v8/v11/YOLO26) or the `ultralytics` package.** Those are AGPL-3.0. **Do not bundle RF-DETR Atto / Femto / Pico / XL / 2XL** — those checkpoints are PML 1.0.

## Station states

Each ROI polygon is a station. Coordinates are normalized `0..1` so a snapshot resize does not break zones.

| State | Meaning |
| --- | --- |
| `active` | Person in zone, motion above threshold, no phone hold |
| `absent` | No person for `absent_after_s` |
| `idle` | Person present, motion below `motion_threshold` for `idle_after_s` |
| `phone` | `cell phone` in zone for `phone_after_s` |

Hysteresis (`present_after_s`, hold timers, alert cooldown) keeps brief walk-bys from flapping the board.

## HTTP surface

- `/` dashboard and canvas zone editor
- `/api/health`, `/api/stations`, `/api/events`, `/api/summary`
- `/api/events.csv`
- `/api/cameras/{id}/snapshot`
- `PUT /api/stations` saves polygons and thresholds to `config.yaml`
- `/metrics` Prometheus text

Optional Telegram / webhook alerts read tokens from environment variables named in config. If unset, alerts are dry-run logged.

## Hardware guide

These are deployment classes, not measurements from this repository:

- **Pilot, 1–3 cameras, CPU:** Intel N100 / N150 mini-PC, 16 GB RAM
- **Cell, 4–8 cameras:** NVIDIA Jetson Orin Nano Super 8 GB plus NVMe
- **Plant, 10–30+ cameras:** local server with a modest NVIDIA GPU, existing RTSP cameras

Sample at 2–5 FPS. Full-rate decode is unnecessary for occupancy.

## Roadmap

v0.2+ candidates: PPE, machine stack-light status, 5S leftover tools, takt-time / bottleneck between stations, ESD / electronics assembly presence. Enterprise plugins (MES, SSO) stay out of this Apache-2.0 core.

## Development

```bash
pip install -e ".[dev]"
ruff check src tests
ruff format --check src tests
mypy src/taktview
pytest
```

## Verified locally (this revision)

These are results from the machine that prepared the MVP, not production camera claims:

- `ruff check src tests`, `ruff format --check src tests`, and `mypy src/taktview` passed
- `pytest`: 27 tests passed
- `docker compose up --build` served the synthetic demo on port 8080
- `/api/health` reported `privacy_mode: true`, detector `mock`, camera `synthetic`
- `/api/events.csv` and `/metrics` returned 200
- The Compose data volume contained `config.yaml` and `taktview.db` only (no JPEG/PNG/MP4)
- The image package list did not include `ultralytics`

A real `RF-DETR-Nano` ONNX export was not run here. Plug one in with [docs/models.md](docs/models.md) before using `detector.backend: onnx`.

## License

Apache License 2.0. See [LICENSE](LICENSE).
