"""Shift report export for dwell zones and related anonymized events."""

from __future__ import annotations

import csv
import html
import io
from typing import Any

from taktview.security import csv_safe
from taktview.storage import EventStore


def dwell_rows(store: EventStore) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for event in store.all_events():
        if event["state"] != "dwell":
            continue
        rows.append(event)
    return rows


def dwell_summary(store: EventStore) -> dict[str, Any]:
    grouped: dict[str, dict[str, Any]] = {}
    for event in dwell_rows(store):
        sid = str(event["station_id"])
        bucket = grouped.setdefault(
            sid,
            {
                "station_id": sid,
                "camera_id": event["camera_id"],
                "visits": 0,
                "total_dwell_s": 0.0,
                "max_dwell_s": 0.0,
            },
        )
        duration = float(event["duration_s"])
        bucket["visits"] += 1
        bucket["total_dwell_s"] += duration
        bucket["max_dwell_s"] = max(float(bucket["max_dwell_s"]), duration)
    stations = []
    total_visits = 0
    total_dwell = 0.0
    for bucket in grouped.values():
        visits = int(bucket["visits"])
        total = float(bucket["total_dwell_s"])
        stations.append(
            {
                **bucket,
                "mean_dwell_s": round(total / visits, 3) if visits else 0.0,
                "total_dwell_s": round(total, 3),
                "max_dwell_s": round(float(bucket["max_dwell_s"]), 3),
            }
        )
        total_visits += visits
        total_dwell += total
    return {
        "stations": stations,
        "totals": {
            "visits": total_visits,
            "total_dwell_s": round(total_dwell, 3),
        },
    }


def shift_report_csv(store: EventStore) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "timestamp",
            "camera_id",
            "station_id",
            "state",
            "duration_s",
            "visits_note",
        ]
    )
    for event in dwell_rows(store):
        writer.writerow(
            [
                csv_safe(event["timestamp"]),
                csv_safe(event["camera_id"]),
                csv_safe(event["station_id"]),
                csv_safe(event["state"]),
                f"{float(event['duration_s']):.3f}",
                csv_safe(event.get("metadata", {}).get("kind", "presence")),
            ]
        )
    writer.writerow([])
    writer.writerow(
        ["station_id", "camera_id", "visits", "total_dwell_s", "mean_dwell_s", "max_dwell_s"]
    )
    summary = dwell_summary(store)
    for row in summary["stations"]:
        writer.writerow(
            [
                csv_safe(row["station_id"]),
                csv_safe(row["camera_id"]),
                row["visits"],
                f"{row['total_dwell_s']:.3f}",
                f"{row['mean_dwell_s']:.3f}",
                f"{row['max_dwell_s']:.3f}",
            ]
        )
    return buffer.getvalue()


def shift_report_html(store: EventStore, title: str = "Taktview shift report") -> str:
    summary = dwell_summary(store)
    rows_html = []
    for event in dwell_rows(store):
        rows_html.append(
            "<tr>"
            f"<td>{html.escape(str(event['timestamp']))}</td>"
            f"<td>{html.escape(str(event['camera_id']))}</td>"
            f"<td>{html.escape(str(event['station_id']))}</td>"
            f"<td>{html.escape(str(event['state']))}</td>"
            f"<td>{float(event['duration_s']):.3f}</td>"
            "</tr>"
        )
    summary_html = []
    for row in summary["stations"]:
        summary_html.append(
            "<tr>"
            f"<td>{html.escape(str(row['station_id']))}</td>"
            f"<td>{int(row['visits'])}</td>"
            f"<td>{float(row['total_dwell_s']):.3f}</td>"
            f"<td>{float(row['mean_dwell_s']):.3f}</td>"
            f"<td>{float(row['max_dwell_s']):.3f}</td>"
            "</tr>"
        )
    body_rows = "\n".join(rows_html) or "<tr><td colspan='5'>No dwell events yet.</td></tr>"
    body_summary = "\n".join(summary_html) or "<tr><td colspan='5'>No dwell totals yet.</td></tr>"
    safe_title = html.escape(title)
    totals = summary["totals"]
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{safe_title}</title>
  <style>
    body {{ font-family: sans-serif; margin: 1.5rem; color: #1b1f23; }}
    table {{ border-collapse: collapse; width: 100%; margin-bottom: 1.5rem; }}
    th, td {{ border: 1px solid #c5ced6; padding: 0.4rem 0.55rem; text-align: left; }}
    th {{ background: #eef2f5; }}
    p {{ color: #4b5560; }}
  </style>
</head>
<body>
  <h1>{safe_title}</h1>
  <p>Anonymized dwell-zone events only. No identity fields and no camera frames.</p>
  <p>Visits: {int(totals["visits"])} · Total dwell: {float(totals["total_dwell_s"]):.3f}s</p>
  <h2>Zone totals</h2>
  <table>
    <thead>
      <tr><th>Station</th><th>Visits</th><th>Total s</th><th>Mean s</th><th>Max s</th></tr>
    </thead>
    <tbody>
      {body_summary}
    </tbody>
  </table>
  <h2>Dwell events</h2>
  <table>
    <thead>
      <tr>
        <th>Timestamp</th><th>Camera</th><th>Station</th><th>State</th><th>Duration s</th>
      </tr>
    </thead>
    <tbody>
      {body_rows}
    </tbody>
  </table>
</body>
</html>
"""
