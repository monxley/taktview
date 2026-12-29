**English** · [Русский](README.ru.md)

# Taktview

**So simple even a 5-year-old can set it up.**

Taktview watches workstations for occupancy, idle time, completed kits, takt time, and danger-zone entry. It stays on your machine. Camera video is not saved unless you explicitly enable optional recording.

Package version: **0.6.0**.

![Taktview Demo](docs/taktview-demo.gif)

Full walkthrough: [docs/taktview-demo.mp4](docs/taktview-demo.mp4)

## Install

```bash
pipx install taktview
```

or:

```bash
pip install taktview
```

The `taktview` console script starts the dashboard. Point it at a config file with `TAKTVIEW_CONFIG`, or run it from a directory that contains `config.yaml` or `config.example.yaml`.

## Quickstart (about 2 minutes)

Linux or macOS:

```bash
./install.sh
```

Windows PowerShell:

```powershell
.\install.ps1
```

Or with Docker:

```bash
docker compose up --build
```

Then:

1. Open [http://localhost:8000](http://localhost:8000).
2. Log in with the one-time username `AdminTakt` and the unique password from `data/initial-admin.txt`. Interactive terminals also print that password; systemd and other non-TTY services do not.
3. Set your own password.
4. Keep the built-in demo, or use the Setup wizard to pick a camera, mark a desk, and mark a danger aisle.
5. Watch the live dashboard, takt time, and box counter.

Every install gets its own random first password. There is no shared default password in this repository.

If Docker is missing, `./install.sh --local` uses a Python environment instead.

Local Python runs bind to `127.0.0.1` by default. The Docker image sets `TAKTVIEW_HOST=0.0.0.0` so published container ports stay reachable; put a TLS reverse proxy in front of that bind when the UI leaves the host.

## Privacy by design

- No face recognition and no biometric storage.
- `privacy_mode: true` by default. Raw frames stay in RAM for inference and on-demand zone snapshots.
- Workstation takt can also be estimated from optical-flow kinetic energy inside each ROI. Only the scalar series \(E(t)=\sum\|\mathbf{v}\|^2\) is kept; flow fields and silhouettes are discarded.
- Persisted records are anonymized zone events and object counts.
- Optional recording is **off by default** (`recording.enabled: false`, `recording.mode: off`). The dashboard shows `Recording OFF — no video stored` until an operator turns it on.
- Optional \((\varepsilon,\delta)\)-differential privacy noises shift and zone aggregates before they leave the edge node.
- Exported aggregate batches are chained into a local BLAKE3 Merkle audit log.

## Optional recording

Recording is opt-in. Leave it off unless a site needs retained clips.

- Modes: `off`, `event` (pre/post buffer around zone events), `continuous` (segmented clips).
- Compression can be toggled. Codecs are allow-listed: `h264`, `h265`, `mjpeg`, `copy`. Taktview shells out to the system `ffmpeg` with a fixed argument list.
- **License note:** Taktview itself stays Apache-2.0. `libx264` / `libx265` are GPL and are **not** bundled. Use whatever encoder your installed `ffmpeg` provides (`libopenh264`, `mjpeg`, `libvpx-vp9`, or a distro `ffmpeg` that already includes x264). If `h264` is missing, Taktview falls back to `mjpeg` when that encoder exists.
- Audio stays off unless you explicitly enable it. Shopfloor audio is never captured silently.
- Retention deletes oldest clips first when `max_age_hours` or `max_disk_mb` is exceeded.
- Optional AES-256-GCM encryption writes `.tktv.enc` files. The 32-byte key comes from `TAKTVIEW_RECORDING_KEY` (base64 or hex) or `data/recording-key.bin` (mode `0600`). The key is never stored in `config.yaml`. **Back up the key securely** — encrypted clips cannot be recovered without it.
- Playback and download decrypt in memory for the authenticated session. Paths are confined to `data/`.

## Security

- Login is required for the dashboard, camera previews, setup, uploads, CSV export, and `/metrics`.
- `/api/health` only returns `{"status":"ok"}`.
- Local runs bind to `127.0.0.1` by default (`TAKTVIEW_HOST`). The Docker image sets `TAKTVIEW_HOST=0.0.0.0` so published container ports still work.
- Use HTTPS through a reverse proxy such as Caddy or Nginx when you open Taktview from anywhere other than `localhost`. A non-loopback bind (`0.0.0.0`, `::`, or a LAN IP) serves plaintext HTTP and logs a warning; a TLS reverse proxy is required to protect admin credentials and session cookies.
- Optional automation token: set `TAKTVIEW_API_TOKEN` to at least 32 characters and send `Authorization: Bearer ...`.
- Headless deploys can set `TAKTVIEW_ADMIN_USER` and `TAKTVIEW_ADMIN_PASS` (12+ characters). If those are set before first boot, the generated password file is not used.
- Set `TAKTVIEW_COOKIE_SECURE=1` behind TLS so session cookies use the `__Host-` prefix.
- Camera passwords are stored in `data/camera-secrets.json` with mode `0600` and are never returned by the API.
- GitHub Actions CI sets top-level `permissions: contents: read`.
- See [SECURITY.md](SECURITY.md).

## How It Works Without Live Training Data

Taktview is built for production flow, takt visibility, and safety. It does not recognize faces, and it does not store camera video by default.

Out of the box, the demo stream and mock detector need no custom training footage. A real camera can use the optional Apache-2.0 ONNX detector for `person` and `cell phone`, or the OpenCV motion baseline, without collecting a plant-specific training set first. No detector weights ship with this repository.

Box and kit counting works from uploaded reference photos of the object, from one or more angles. The default matcher is the implemented OpenCV descriptor matcher (ORB features, HSV color, aspect ratio, and template check). An optional ONNX embedding slot exists for an operator-supplied Apache-2.0 encoder; no encoder weights ship with this repository.

v0.4.0 adds dwell timers, an HSV stack-light detector, and an empty-zone baseline check. Those features use geometry, color, and operator-captured references. They do not need plant-specific training data. Real camera and stack-light validation on a live line is still pending.

## What you get

- Live station states: `active`, `idle`, `absent`, `phone`
- Danger-zone intrusion alerts with cooldown
- Rolling takt time and last cycle seconds
- Color shift timeline
- Object counter from reference photos of a box or kit
- Zone editor on a RAM snapshot
- Dwell-zone timers for gates, QA stands, and ESD mats, plus a shift report in CSV and HTML
- Stack-light state from an HSV ROI (`red` / `yellow` / `green` / `off`) and `taktview_machine_state`
- Empty-zone / 5S check against an operator-captured reference snapshot
- Model license and SHA-256 guard before any ONNX load
- CSV export and Prometheus metrics
- Spectral takt time, micro-stoppage, and cycle-phase anomaly from ROI optical flow
- JSON telemetry at `/api/telemetry` and `/metrics.json`
- Optional recordings tab with privacy banner, retention, and clip list

## Spectral takt, differential privacy, and the audit chain

`src/taktview/spectral_takt.py` computes dense (Farneback) or sparse (Lucas-Kanade) optical flow inside each workstation polygon, reduces it to kinetic energy, and runs an STFT peak pick for the fundamental takt harmonic. Micro-stoppages are low-energy holds after a cycle has been seen. Cycle-phase anomalies fire when the latest energy-peak interval disagrees with the recovered takt.

`src/taktview/dp.py` applies a Laplace or Gaussian mechanism calibrated to sensitivity, `epsilon`, and `delta`. It is off by default. Turn on `differential_privacy.enabled` before `/api/summary`, `/api/shift-report`, or `/api/export/aggregates` leave the cell. A sequential accountant spends the configured budget.

`src/taktview/audit_chain.py` hashes each exported aggregate batch into `data/audit-chain.jsonl`. Verify it with:

```bash
taktview verify-chain --path data/audit-chain.jsonl
```

BLAKE3 is used through the optional `blake3` package or the bundled pure-Python implementation. SHA-256 remains a last-resort fallback.

### RAM ring buffer and debug preview

Each camera keeps its most recent frames in a fixed-capacity RAM ring buffer (`edge.ring_buffer_frames`, default `8`). The buffer never writes frames to disk. On-demand previews are served from that ring. Set `edge.debug_preview_blur: true` to Gaussian-blur the preview in memory (`edge.debug_preview_blur_ksize`, default `21`) before it is shown; the blur is optional and off by default.

### Telemetry

Authenticated endpoints:

- `GET /metrics` — Prometheus text exposition, including frames held in RAM, remaining privacy budget, and audit-chain length.
- `GET /api/telemetry` and `GET /metrics.json` — the same operational picture as JSON: spectral takt, RAM ring occupancy, differential-privacy budget, and audit-chain verification.
- `GET /api/spectral-takt` — recovered takt, micro-stoppage, and cycle-phase flags per workstation.

### Edge appliance

`deploy/taktview.service` is a systemd unit for a shopfloor box: unprivileged `taktview` user, `Type=notify`, `ProtectSystem=strict` so the OS root stays read-only, writes only under `/var/lib/taktview`, `Restart=on-watchdog`, and `WatchdogSec=30`. The live pipeline tick sends `WATCHDOG=1`. The application tree lives in `/opt/taktview`. Details, including a read-only rootfs checklist, are in [docs/edge-appliance.md](docs/edge-appliance.md). Monocular camera limits are in [docs/cv-limits.md](docs/cv-limits.md).

## Station OEE, webhook schemas, and pilot runbook

`src/taktview/oee.py` is a station/shift availability calculator: planned production time, downtime, unplanned stops, active time, availability, MTBF/MTTR, and shift aggregation. Zero planned time returns `null` availability. Metrics stay at station or shift level. The live API exposes `GET /api/oee?shift_id=` and the dashboard shows an OEE availability card. Configure shift windows under `shifts` in `config.yaml`.

JSON Schema Draft 2020-12 webhook contracts and placeholder examples live under `schemas/` for 1C production/downtime events, Bitrix24 alert/task payloads, and MES/ERP shift OEE summaries. Details: [docs/integrations.md](docs/integrations.md). This repository ships the contracts; 1C / Bitrix24 / MES connectors remain optional paid extras.

[docs/pilot-runbook.md](docs/pilot-runbook.md) is a 30-day continuous pilot checklist for one production zone on an N100 or Jetson Orin Nano Super: install checks, uptime tracking, shop-master false-positive sign-off, a 152-FZ privacy checklist, and a blank acceptance-act template. It does not quote live plant measurements.

`scripts/training/` is a local license/config gate for optional PPE (`helmet`, `safety_vest`) and `forklift` exports. It does not train a network, download weights, or upload data.

## Embedding catalog and consent-gated collector

`taktview.part_catalog` is an embedding catalog, separate from the photo catalog in `taktview.catalog`. Set `object_counter.backend: embedding` to match SKU vectors on the live counter. `EmbeddingMatcher` enrolls L2-normalized vectors per SKU and matches with cosine similarity. `OnnxEmbeddingBackend` loads an operator-supplied DINOv2- or MobileNet-style ONNX file; no encoder weights ship here.

`LocalDatasetCollector` stays off until an operator sets both `enabled=True` and `acknowledged_local_only=True`. Writes stay on a local directory, reject remote URLs, and store neutral JSONL metadata. Privacy scans treat `sample-*.bin` collector files as persisted samples. Evaluate a labeled 20–50 cycle manifest with `scripts/eval_catalog.py`. Details: [docs/catalog.md](docs/catalog.md).


## Screenshots

| Dashboard | Setup wizard |
| --- | --- |
| ![Dashboard desktop](docs/screenshots/dashboard-desktop.png) | ![Setup wizard](docs/screenshots/setup-wizard.png) |

| Object counter | Mobile dashboard |
| --- | --- |
| ![Object counter](docs/screenshots/object-counter.png) | ![Dashboard mobile](docs/screenshots/dashboard-mobile.png) |

| Recordings off | Recordings on |
| --- | --- |
| ![Recordings off](docs/screenshots/recordings-off.png) | ![Recordings on](docs/screenshots/recordings-on.png) |

## Open-Core

The Apache-2.0 core is free to run on-prem:

- 1–4 cameras
- Basic workstation and danger zones
- Web UI, SQLite, CSV, Prometheus
- Telegram / webhook alerts
- Station/shift OEE availability helpers, webhook JSON schemas, and the 30-day pilot runbook

Optional paid on-prem plugins and turnkey boxes can add 1C / MES / ERP / Bitrix24 connectors, multi-shop OEE, SSO / RBAC, custom model training, and SLA support. Those extras are not part of this repository.

## Detection backends

Default demo mode needs no model download. For a real camera you can later use an Apache-2.0 ONNX detector (`rfdetr`, `dfine`, or `rtdetr`). Details: [docs/models.md](docs/models.md).

**Do not use Ultralytics YOLO or the `ultralytics` package.** Those are AGPL-3.0. **Do not bundle RF-DETR Atto / Femto / Pico / XL / 2XL** (PML 1.0). ONNX loads fail closed unless a sidecar manifest records an allowed license and a matching SHA-256. See [docs/models.md](docs/models.md).

## Developer checks

```bash
pip install -e ".[dev]"
ruff check src tests
ruff format --check src tests
mypy src/taktview
pytest
```

Verified on this revision: `ruff check src tests`, `ruff format --check src tests`, and `mypy src/taktview` passed. Local `pytest` with `ffmpeg` available reported **203 passed**. The GitHub Actions `python` job may skip `tests/test_recording.py::test_mock_continuous_recording_and_encrypted_download` when `ffmpeg` is absent.

## Hardware

Pilot cells can run on an Intel N100/N150 mini-PC. Larger cells can use a Jetson Orin Nano Super 8 GB or a local GPU server. These are deployment classes, not measurements from this repository. Synthetic multi-camera numbers from the benchmark VM are in [docs/benchmarks.md](docs/benchmarks.md).

## Roadmap

PPE, falls, forklifts, and plant-trained defect models can come later. The Apache-2.0 core stays local-first.

## Real-World Usage Examples

Captured against the built-in synthetic demo camera (`source: synthetic`) on `127.0.0.1`. `/metrics` and the JSON APIs require a session or a bearer token, so log in first. The admin password is the one you set after install, or `TAKTVIEW_ADMIN_PASS` if you provided it.

```sh
export TAKTVIEW_CONFIG=$PWD/config.yaml
taktview    # dashboard on http://127.0.0.1:8000

curl -s -c cookies.txt -H 'Content-Type: application/json' \
  -d '{"username":"AdminTakt","password":"<YOUR_ADMIN_PASSWORD>"}' \
  http://127.0.0.1:8000/api/auth/login
# {"ok":true,"must_change_password":false}
```

For a scraper, set `TAKTVIEW_API_TOKEN=<YOUR_TOKEN_AT_LEAST_32_CHARS>` before starting the server and send `Authorization: Bearer <YOUR_TOKEN_AT_LEAST_32_CHARS>` instead of the cookie. Legacy `/api/...` routes stay available; `/api/v1/...` is the same surface. Live dashboards can subscribe to `GET /api/v1/stream`.

### 1. Optical-flow STFT takt on a workstation ROI

`config.yaml` (defaults from `config.example.yaml`):

```yaml
spectral_takt:
  enabled: true
  flow_mode: dense
  window: 256
  min_hz: 0.04
  max_hz: 1.5
  micro_stoppage_s: 1.5
  phase_tolerance: 0.35
```

The workstation polygons (`zone_type: workstation`) are the ROIs. After the window fills:

```sh
curl -s -b cookies.txt http://127.0.0.1:8000/api/v1/spectral-takt
```

```json
{
  "enabled": true,
  "stations": [
    {
      "station_id": "station-a",
      "kinetic_energy": 0.14916326105594635,
      "spectral_takt_s": 16.100427601797374,
      "peak_hz": 0.06211015165139867,
      "micro_stoppage": false,
      "phase_anomaly": true,
      "samples": 256,
      "last_peak_interval_s": 8.073853405580774
    },
    {
      "station_id": "station-b",
      "kinetic_energy": 0.19002960622310638,
      "spectral_takt_s": 15.759681681274857,
      "peak_hz": 0.06345305826755165,
      "micro_stoppage": false,
      "phase_anomaly": true,
      "samples": 256,
      "last_peak_interval_s": 8.073853405580774
    }
  ]
}
```

### 2. Export (ε, δ)-DP shift aggregates

Differential privacy is off by default. Enable it before aggregates leave the cell:

```yaml
differential_privacy:
  enabled: true
  mechanism: gaussian
  epsilon: 1.0
  delta: 1.0e-5
  duration_sensitivity: 3600.0
  budget_epsilon: 8.0

audit_chain:
  enabled: true
  path: ""
```

```sh
curl -s -b cookies.txt http://127.0.0.1:8000/api/v1/export/aggregates
```

Numeric fields in the export are noised, so they will not match the dashboard. The privacy and audit blocks of that response:

```json
{
  "differential_privacy": {
    "enabled": true,
    "mechanism": "gaussian",
    "epsilon": 1.0,
    "delta": 1e-05,
    "spent_epsilon": 3.0,
    "remaining_epsilon": 5.0
  },
  "audit": {
    "index": 1,
    "record_hash": "520bd171f3a14a1bb174a5d0ffbe17dac9c9922679a5acd21301060ece511133",
    "merkle_root": "e1f6e32b03530596dd9562b0ac7b887ecfcccf0ff0870b465d94fc624abc34a4",
    "algorithm": "blake3"
  }
}
```

```sh
curl -s -b cookies.txt http://127.0.0.1:8000/api/v1/shift-report
```

```json
"differential_privacy": {
  "enabled": true,
  "mechanism": "gaussian",
  "epsilon": 1.0,
  "delta": 1e-05,
  "spent_epsilon": 2.0,
  "remaining_epsilon": 6.0
}
```

Each export spends `epsilon` from `budget_epsilon`.

### 3. Verify the BLAKE3 Merkle audit chain

Each exported aggregate batch appends one record to `data/audit-chain.jsonl`:

```json
{"index":0,"timestamp":"2026-12-25T19:20:07.150961+00:00","prev_hash":"0000000000000000000000000000000000000000000000000000000000000000","payload_hash":"18a3bda9b225af55bb37c41c07d9ffb802ca9bd7c896e09590d0113948b67d03","merkle_root":"18a3bda9b225af55bb37c41c07d9ffb802ca9bd7c896e09590d0113948b67d03","record_hash":"e330a34df67c4b514b6898164dbf2c9409e063dd4b8b3ac6f1925edb4e3a32fa","algorithm":"blake3","kind":"aggregates"}
```

```sh
taktview verify-chain --path data/audit-chain.jsonl
```

```json
{
  "algorithm": "blake3",
  "error": null,
  "head": "520bd171f3a14a1bb174a5d0ffbe17dac9c9922679a5acd21301060ece511133",
  "length": 2,
  "ok": true
}
```

Exit code `0`. After editing one record:

```json
{
  "algorithm": "blake3",
  "error": "record hash mismatch at index 1",
  "head": "e330a34df67c4b514b6898164dbf2c9409e063dd4b8b3ac6f1925edb4e3a32fa",
  "length": 2,
  "ok": false
}
```

Exit code `1`.

### 4. Scrape Prometheus /metrics

```sh
curl -s -b cookies.txt http://127.0.0.1:8000/metrics | grep -E '^taktview_(spectral_takt_seconds|audit_chain_length|privacy_budget_remaining|camera_fps)'
```

```text
taktview_camera_fps{camera_id="cam-demo"} 3.8321502625975072
taktview_spectral_takt_seconds{station_id="station-a"} 15.688100750480992
taktview_spectral_takt_seconds{station_id="station-b"} 16.002647828149335
taktview_audit_chain_length 2.0
taktview_privacy_budget_remaining 5.0
```

Without a session or bearer token the endpoint answers `401`. The same operational picture is available as JSON at `/api/telemetry` and `/metrics.json`.


## License

Apache License 2.0. See [LICENSE](LICENSE).
