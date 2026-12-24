from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from taktview.app import create_app
from taktview.config import load_config
from tests.authutil import csrf_headers, login


def test_api_routes_csv_metrics_and_zone_save(config_path: Path) -> None:
    config = load_config(config_path)
    app = create_app(config, config_path, autostart=True)
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}
        csrf = login(client)
        status = client.get("/api/status")
        assert status.status_code == 200
        body = status.json()
        assert body["privacy_mode"] is True
        assert body["detector"] == "mock"

        home = client.get("/")
        assert home.status_code == 200
        assert "Taktview" in home.text
        assert "Download CSV" in home.text

        # Give the worker a moment to publish a RAM snapshot.
        snapshot = None
        for _ in range(20):
            snapshot = client.get("/api/cameras/cam-demo/snapshot")
            if snapshot.status_code == 200:
                break
        assert snapshot is not None
        assert snapshot.status_code == 200
        assert snapshot.headers["content-type"] == "image/jpeg"
        assert snapshot.headers["cache-control"].startswith("no-store")

        stations = client.get("/api/stations")
        assert stations.status_code == 200
        assert len(stations.json()["stations"]) == 6

        events = client.get("/api/events")
        assert events.status_code == 200

        csv_response = client.get("/api/events.csv")
        assert csv_response.status_code == 200
        assert "timestamp,camera_id,station_id,state,duration_s,metadata_json" in csv_response.text

        metrics = client.get("/metrics")
        assert metrics.status_code == 200
        assert "taktview_station_state" in metrics.text
        assert "taktview_machine_state" in metrics.text

        dwell = client.get("/api/dwell")
        assert dwell.status_code == 200
        shift_csv = client.get("/api/shift-report.csv")
        assert shift_csv.status_code == 200
        shift_html = client.get("/api/shift-report.html")
        assert shift_html.status_code == 200
        assert "Taktview shift report" in shift_html.text
        lights = client.get("/api/stack-lights")
        assert lights.status_code == 200
        empty = client.get("/api/empty-zones")
        assert empty.status_code == 200

        timeline = client.get("/api/timeline")
        assert timeline.status_code == 200
        body = timeline.json()
        assert "window_start" in body
        assert len(body["stations"]) == 6

        current = client.get("/api/config").json()
        station = current["stations"][0]
        station["name"] = "Assembly A renamed"
        station["absent_after_s"] = 9.0
        saved = client.put(
            "/api/stations",
            json={"camera_id": "cam-demo", "stations": current["stations"]},
            headers=csrf_headers(csrf),
        )
        assert saved.status_code == 200
        reloaded = load_config(config_path)
        names = {s.id: s.name for s in reloaded.stations}
        assert names["station-a"] == "Assembly A renamed"
        assert reloaded.stations[0].absent_after_s == 9.0

        missing = client.get("/api/cameras/nope/snapshot")
        assert missing.status_code == 404
