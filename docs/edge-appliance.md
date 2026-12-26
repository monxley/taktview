# Edge appliance deployment

Taktview is meant to run as a local shopfloor appliance. Raw camera frames stay in a RAM ring buffer. Optional debug preview blur happens in memory. Aggregate exports can be differentially private and are chained into a local BLAKE3 Merkle log.

This note describes a hardened systemd layout. It is a deployment recipe, not a measurement from a live plant.

## Layout

| Path | Role |
| --- | --- |
| `/opt/taktview` | Read-only application tree |
| `/var/lib/taktview` | Writable state: SQLite, config, audit chain |
| `/etc/taktview/config.yaml` | Optional bind-mounted config |

Keep camera passwords in `/var/lib/taktview/camera-secrets.json` (mode `0600`). Do not put tokens in the unit file.

## systemd unit

Install `deploy/taktview.service` to `/etc/systemd/system/taktview.service`.

The unit:

- Runs as an unprivileged `taktview` user
- Mounts the OS root read-only (`ProtectSystem=strict`)
- Allows writes only under `/var/lib/taktview`
- Uses `Type=notify` and `Restart=on-watchdog`
- Uses `WatchdogSec` so a hung pipeline is killed and restarted
- Binds the dashboard to `127.0.0.1` by default; put TLS in front if the UI leaves the cell

```bash
sudo useradd --system --home /var/lib/taktview --shell /usr/sbin/nologin taktview
sudo mkdir -p /var/lib/taktview /opt/taktview
sudo cp deploy/taktview.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now taktview
```

The process sends `READY=1` at startup and `WATCHDOG=1` from each live pipeline tick. The stock unit uses `WatchdogSec=30` together with `Restart=on-watchdog`.

## Read-only rootfs

On an appliance image:

1. Mount `/` read-only.
2. Give Taktview a writable state directory (`/var/lib/taktview`).
3. Keep `/tmp` as tmpfs if the rest of the OS needs it. Taktview itself does not write frames to `/tmp`.
4. Leave optional recording off unless a site explicitly enables it. Recording writes only under the configured `data/` storage directory.

`privacy_mode: true` remains required. The process refuses to start otherwise.

## Watchdog

A hung capture loop should not sit forever:

- systemd `WatchdogSec` restarts the unit if the process stops answering.
- `Restart=on-failure` covers crashes.
- Pair with a hardware watchdog (`RuntimeWatchdogSec` in `systemd-system.conf`) on unattended cells.

## Telemetry

Authenticated endpoints:

- `GET /metrics` — Prometheus text
- `GET /metrics.json` and `GET /api/telemetry` — JSON telemetry (spectral takt, RAM ring occupancy, DP budget, audit-chain verification)

Verify the local production-stat log on the box:

```bash
taktview verify-chain --path /var/lib/taktview/audit-chain.jsonl
```

## Privacy notes

- Optical-flow analysis stores a scalar kinetic-energy series per workstation ROI. Flow fields and silhouettes are discarded after the reduction.
- Differential privacy, when enabled, noises shift and zone aggregates before they leave the edge node.
- The Merkle log stores hashes of exported aggregate batches, not video.
