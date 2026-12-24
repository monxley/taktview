# 30-day pilot runbook

Continuous pilot for **one production zone** on an Intel N100 mini-PC or a Jetson Orin Nano Super 8 GB.

This runbook is an operating checklist. It does not quote package prices, name a customer, or include secrets.

## Scope

| Item | Pilot value |
| --- | --- |
| Zones | 1 production zone (plus an optional adjacent danger aisle) |
| Duration | 30 consecutive calendar days |
| Host | N100 CPU **or** Jetson Orin Nano Super |
| Cameras | 1 camera covering the zone |
| Recording | Off unless the site later opts in |
| Identity | Station and zone events only |

## Day 0 — installation and verification

Complete every row before the 30-day clock starts.

- [ ] Host is on the plant LAN or an isolated camera VLAN. No inbound internet exposure without a reverse proxy.
- [ ] Install with `./install.sh` or `docker compose up --build`. Confirm `/api/health` returns `{"status":"ok"}`.
- [ ] First login uses `AdminTakt` and the unique password from the installer / `data/initial-admin.txt`. Change the password immediately.
- [ ] Confirm unauthenticated `/` redirects to `/login` and `/api/events` returns 401.
- [ ] `privacy_mode: true`. Confirm the process refuses to start if privacy mode is turned off.
- [ ] Recording is off: dashboard shows `Recording OFF — no video stored`.
- [ ] Draw the production zone on a RAM snapshot. Save. Reload the dashboard and confirm the zone is still there.
- [ ] Watch one full cycle: occupied → active, empty → absent, optional danger-aisle entry → alert.
- [ ] CSV export and `/metrics` require login.
- [ ] If an Apache-2.0 ONNX detector is used, set `onnx_sha256` and confirm a checksum mismatch is rejected. Do not install Ultralytics YOLO.
- [ ] Write the host name, camera id, zone id, and start timestamp in the acceptance act. Do not write passwords.

## Days 1–30 — continuous operation

Keep the same zone, camera, and host unless a hardware fault forces a documented swap.

Daily operator check (shop master or designated technician):

- [ ] Dashboard loads after login.
- [ ] Camera still connected; reconnects are explained in the log.
- [ ] No unexpected process crash or host reboot. If a restart happened, record the time and cause.
- [ ] Disk free space is enough for SQLite events. Recording stays off unless a later written change enables it.
- [ ] Alerts that fired are reviewed. False positives are marked with the shop master.

Uptime tracking:

- Record planned observation hours for the zone.
- Record minutes the Taktview process or camera was unavailable.
- Availability of the **pilot system** is `(planned_minutes - unavailable_minutes) / planned_minutes`.
- Station OEE availability, if used, comes from `taktview.oee` and stays at station/shift level.

## Operational acceptance criteria

The pilot is operationally acceptable only if all of the following hold:

1. **No unexplained crashes.** Any restart has a written cause (power, OS update, camera unplug, operator stop).
2. **Uptime is tracked** for all 30 days with the daily log above.
3. **Alert false-positive sign-off.** The shop master reviews danger-zone and idle/absent alerts and signs that residual false positives are acceptable for this zone, or lists the remaining issues.
4. **Auth stayed enforced.** Shared anonymous dashboard access was not used.
5. **Privacy defaults held.** See the 152-FZ checklist.

## Privacy / 152-FZ checklist

- [ ] No face recognition.
- [ ] No biometric templates or face embeddings.
- [ ] No employee leaderboards, personal scores, or per-person rankings.
- [ ] Local-first: video and events stay on the pilot host unless the site later approves a connector.
- [ ] Recording off by default. If a later trial enables recording, it is an explicit operator action and is visible in the UI.
- [ ] `AdminTakt` (or the renamed site admin) authentication is enforced for the dashboard, snapshots, CSV, and metrics.
- [ ] Camera passwords are not stored in git or in chat logs.
- [ ] Object reference photos, if used, show the item only.
- [ ] Personal data of employees is not added to webhook payloads.

This checklist supports a 152-FZ review. It is not a legal opinion.

## Pilot acceptance act (template)

Copy this section into the site's paper or local file. Leave unused lines blank. Do not invent names, prices, or credentials.

```markdown
# Taktview pilot acceptance act

Site / plant (legal name filled by the site): ______________________________
Production zone id: ______________________________
Host class (N100 or Jetson Orin Nano Super): ______________________________
Camera id: ______________________________
Pilot start (UTC): ______________________________
Pilot end (UTC): ______________________________

## Installation verification (Day 0)

- Health endpoint OK: yes / no
- AdminTakt password changed: yes / no
- Unauthenticated access denied: yes / no
- privacy_mode true: yes / no
- Recording off: yes / no
- Zone saved and visible after reload: yes / no

## 30-day operation

- Calendar days observed: ______ / 30
- Unexplained crashes: ______
- Process / camera unavailable minutes: ______
- Planned observation minutes: ______
- Pilot system availability: ______
- False-positive review completed with shop master: yes / no
- Residual issues: ______________________________

## Privacy / 152-FZ

- Face recognition used: no
- Biometrics stored: no
- Employee leaderboard used: no
- Local-first operation kept: yes / no
- Recording remained off (or later opt-in documented): yes / no
- Login enforced: yes / no

## Decision

- Accept pilot for this zone: yes / no
- Conditions or follow-up: ______________________________

Shop master name / signature / date: ______________________________
Site technician name / signature / date: ______________________________
Taktview operator name / signature / date: ______________________________
```

## After the pilot

Keep the SQLite event file and the daily log on the host until the site retention rule expires. Do not attach production footage to tickets. If the site wants 1C, Bitrix24, or MES/ERP export, implement an adapter against [docs/integrations.md](integrations.md).
