# Taktview

**So simple even a 5-year-old can set it up.**

Taktview watches workstations for occupancy, idle time, completed kits, takt time, and danger-zone entry. It stays on your machine. Camera video is not saved unless you explicitly enable optional recording.

![Taktview Demo](docs/taktview-demo.gif)

Full walkthrough: [docs/taktview-demo.mp4](docs/taktview-demo.mp4)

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
2. Log in with the one-time username `AdminTakt` and the unique password printed by the installer (also in `data/initial-admin.txt`).
3. Set your own password.
4. Keep the built-in demo, or use the Setup wizard to pick a camera, mark a desk, and mark a danger aisle.
5. Watch the live dashboard, takt time, and box counter.

Every install gets its own random first password. There is no shared default password in this repository.

If Docker is missing, `./install.sh --local` uses a Python environment instead.

## Privacy by design

- No face recognition and no biometric storage.
- `privacy_mode: true` by default. Raw frames stay in RAM for inference and on-demand zone snapshots.
- Persisted records are anonymized zone events and object counts.
- Optional recording is **off by default** (`recording.enabled: false`, `recording.mode: off`). The dashboard shows `Recording OFF — no video stored` until an operator turns it on.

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
- Use HTTPS through a reverse proxy such as Caddy or Nginx when you open Taktview from anywhere other than `localhost`. A non-loopback bind serves plaintext HTTP; a TLS reverse proxy is required to protect admin credentials and session cookies.
- Optional automation token: set `TAKTVIEW_API_TOKEN` and send `Authorization: Bearer ...`.
- Headless deploys can set `TAKTVIEW_ADMIN_USER` and `TAKTVIEW_ADMIN_PASS`. If those are set before first boot, the generated password file is not used.
- Camera passwords are stored in `data/camera-secrets.json` with mode `0600` and are never returned by the API.
- See [SECURITY.md](SECURITY.md).

## How It Works Without Live Training Data

Taktview is built for production flow, takt visibility, and safety. It does not recognize faces, and it does not store camera video by default.

Out of the box, the demo stream and mock detector need no custom training footage. A real camera can use the optional Apache-2.0 ONNX detector for `person` and `cell phone`, or the OpenCV motion baseline, without collecting a plant-specific training set first. No detector weights ship with this repository.

Box and kit counting works from uploaded reference photos of the object, from one or more angles. The default matcher is the implemented OpenCV descriptor matcher (ORB features, HSV color, aspect ratio, and template check). An optional ONNX embedding slot exists for an operator-supplied Apache-2.0 encoder; no encoder weights ship with this repository.

v0.4 adds dwell timers, an HSV stack-light detector, and an empty-zone baseline check. Those features use geometry, color, and operator-captured references. They do not need plant-specific training data. Real camera and stack-light validation on a live line is still pending.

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
- Optional recordings tab with privacy banner, retention, and clip list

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

## Hardware

Pilot cells can run on an Intel N100/N150 mini-PC. Larger cells can use a Jetson Orin Nano Super 8 GB or a local GPU server. These are deployment classes, not measurements from this repository. Synthetic multi-camera numbers from the benchmark VM are in [docs/benchmarks.md](docs/benchmarks.md).

## Roadmap

PPE, falls, forklifts, and plant-trained defect models can come later. The Apache-2.0 core stays local-first.

## License

Apache License 2.0. See [LICENSE](LICENSE).
