# Security and privacy

Taktview is a local-first shopfloor monitor. It is built to measure workstation occupancy, idle time, and phone-in-zone events. It is not a covert employee surveillance product.

## Privacy guarantees (v0.5)

- `privacy_mode: true` is required. The process refuses to start with `privacy_mode: false`.
- No face recognition, no face embeddings, no biometric templates.
- Raw frames stay in RAM for inference and for on-demand zone-setup snapshots. They are not written to disk unless optional recording is explicitly enabled.
- SQLite stores anonymized zone events only: `timestamp`, `camera_id`, `station_id`, `state`, `duration_s`, `metadata_json`. Recording metadata is a separate index of clip files.
- Snapshot HTTP responses are served from RAM with `Cache-Control: no-store`.
- Tests assert that a demo pipeline run leaves no image or video files in the data directory while recording stays off.
- Recording defaults to off. Enabling it is an operator action, is shown in the UI, and is written to the recording audit log.
- Optical-flow takt analysis stores a scalar kinetic-energy series per workstation ROI. It does not store faces, embeddings, silhouettes, or person tracks.
- Optional differential privacy noises shift and zone aggregates before export.
- The BLAKE3 Merkle audit chain stores hashes of exported aggregate batches. Verify with `taktview verify-chain`.

These guarantees are enforced in application code. They are not a substitute for host hardening, disk encryption, or camera VLAN isolation.

## Threat model

In scope:

- Accidental persistence of video frames
- Credential leakage through logs
- Alert spam
- Unauthenticated LAN access to the dashboard (see limitations)

Out of scope for v0.1:

- Multi-user authentication / RBAC
- TLS termination (put a reverse proxy in front if the UI leaves the cell)
- Hostile operators with root on the box
- Physical theft of the SQLite file (events are anonymized but still operationally sensitive)

## RTSP credentials

Camera URLs may contain usernames and passwords. Taktview redacts `user:pass@` before logging. Do not commit real RTSP URLs. Prefer a dedicated camera account with view-only rights.

## Alerts

Telegram tokens and webhook URLs are read from environment variables named in config. Never put tokens in `config.yaml` or in git. When those variables are unset, alerts are dry-run logged.

## Honest limitations

- Login is required. Local runs bind to `127.0.0.1` by default. The Docker image sets `TAKTVIEW_HOST=0.0.0.0` so published container ports remain reachable. Put Taktview behind HTTPS (Caddy or Nginx) when it is reachable beyond localhost: a non-loopback bind is plaintext HTTP, and a TLS reverse proxy is required to protect admin credentials and session cookies.
- `/docs`, `/redoc`, and `/openapi.json` stay disabled unless `TAKTVIEW_ENABLE_DOCS=1`.
- Object reference photos are stored in the catalog directory. They must be pictures of the item, not people. Camera frames are still never saved unless recording is enabled.
- Empty-zone reference snapshots are written only when an operator captures or uploads them. Paths stay under `data/empty-zone-refs` (or the configured `empty_zone_ref_dir` inside `data/`). Uploads must be JPEG or PNG and pass the same decode checks as object photos.
- ONNX models load only after the license/SHA-256 guard accepts the sidecar manifest.
- Recording encryption keys must be backed up. Losing `data/recording-key.bin` or `TAKTVIEW_RECORDING_KEY` makes encrypted clips unreadable.
- Distro `ffmpeg` may include GPL encoders such as `libx264`. Those binaries are system-provided; Taktview does not bundle them.
- `motion` backend cannot see phones.
- `mock` backend follows a script; it is for demo and CI, not production analytics.
- ONNX accuracy depends on the exported model, camera angle, lighting, and zone drawing. Taktview does not claim a certified safety integrity level.
- Phone detection is a COCO `cell phone` overlap with a zone, not proof of personal misconduct.
- Idle detection uses bounding-box motion, which can miss fine work or flag a still but busy operator.

Report vulnerabilities privately to the repository owner. Do not file public issues that include camera credentials or production footage.
