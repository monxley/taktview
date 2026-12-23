# Taktview

**So simple even a 5-year-old can set it up.**

Taktview watches workstations for occupancy, idle time, completed kits, takt time, and danger-zone entry. It stays on your machine. Camera video is not saved.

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

## Security

- Login is required for the dashboard, camera previews, setup, uploads, CSV export, and `/metrics`.
- `/api/health` only returns `{"status":"ok"}`.
- Use HTTPS through a reverse proxy such as Caddy or Nginx when you open Taktview from anywhere other than `localhost`.
- Optional automation token: set `TAKTVIEW_API_TOKEN` and send `Authorization: Bearer ...`.
- Headless deploys can set `TAKTVIEW_ADMIN_USER` and `TAKTVIEW_ADMIN_PASS`. If those are set before first boot, the generated password file is not used.
- Camera passwords are stored in `data/camera-secrets.json` with mode `0600` and are never returned by the API.
- See [SECURITY.md](SECURITY.md).

## How It Works Without Live Training Data

Taktview is built for production flow, takt visibility, and safety. It does not recognize faces, and it does not store camera video by default.

Out of the box, the demo stream and mock detector need no custom training footage. A real camera can use the optional Apache-2.0 ONNX detector for `person` and `cell phone`, or the OpenCV motion baseline, without collecting a plant-specific training set first. No detector weights ship with this repository.

Box and kit counting works from uploaded reference photos of the object, from one or more angles. The default matcher is the implemented OpenCV descriptor matcher (ORB features, HSV color, aspect ratio, and template check). An optional ONNX embedding slot exists for an operator-supplied Apache-2.0 encoder; no encoder weights ship with this repository.

Plant-specific defects, custom PPE classes, and machine stack-light states still need real labeled footage later. Those are not trained or claimed in this revision.

## What you get

- Live station states: `active`, `idle`, `absent`, `phone`
- Danger-zone intrusion alerts with cooldown
- Rolling takt time and last cycle seconds
- Color shift timeline
- Object counter from reference photos of a box or kit
- Zone editor on a RAM snapshot
- CSV export and Prometheus metrics

## Screenshots

| Dashboard | Setup wizard |
| --- | --- |
| ![Dashboard desktop](docs/screenshots/dashboard-desktop.png) | ![Setup wizard](docs/screenshots/setup-wizard.png) |

| Object counter | Mobile dashboard |
| --- | --- |
| ![Object counter](docs/screenshots/object-counter.png) | ![Dashboard mobile](docs/screenshots/dashboard-mobile.png) |

## Open-Core

The Apache-2.0 core is free to run on-prem:

- 1–4 cameras
- Basic workstation and danger zones
- Web UI, SQLite, CSV, Prometheus
- Telegram / webhook alerts

Optional paid on-prem plugins and turnkey boxes can add 1C / MES / ERP / Bitrix24 connectors, multi-shop OEE, SSO / RBAC, custom model training, and SLA support. Those extras are not part of this repository.

## Detection backends

Default demo mode needs no model download. For a real camera you can later use an Apache-2.0 ONNX detector (`rfdetr`, `dfine`, or `rtdetr`). Details: [docs/models.md](docs/models.md).

**Do not use Ultralytics YOLO or the `ultralytics` package.** Those are AGPL-3.0. **Do not bundle RF-DETR Atto / Femto / Pico / XL / 2XL** (PML 1.0).

## Developer checks

```bash
pip install -e ".[dev]"
ruff check src tests
ruff format --check src tests
mypy src/taktview
pytest
```

## Hardware

Pilot cells can run on an Intel N100/N150 mini-PC. Larger cells can use a Jetson Orin Nano Super 8 GB or a local GPU server. These are deployment classes, not measurements from this repository.

## Roadmap

PPE, stack lights, 5S, and ESD checks can come later. The Apache-2.0 core stays local-first.

## License

Apache License 2.0. See [LICENSE](LICENSE).
