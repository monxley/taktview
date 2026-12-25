from pathlib import Path

from fastapi.testclient import TestClient

from taktview.app import create_app
from taktview.config import load_config
from taktview.security import csv_safe
from taktview.storage import EventStore
from tests.authutil import csrf_headers, login

PROTECTED = [
    "/",
    "/metrics",
    "/metrics.json",
    "/api/telemetry",
    "/api/export/aggregates",
    "/docs",
    "/openapi.json",
    "/api/status",
    "/api/stations",
    "/api/events",
    "/api/events.csv",
    "/api/config",
    "/api/timeline",
    "/api/setup/status",
    "/api/setup/cameras",
    "/api/object-counts",
    "/api/object-counts.csv",
    "/api/objects",
    "/api/cameras/cam-demo/snapshot",
    "/api/recordings",
    "/api/recordings/settings",
    "/api/settings",
    "/api/recordings/1/stream",
    "/api/recordings/1/download",
    "/api/dwell",
    "/api/shift-report",
    "/api/shift-report.csv",
    "/api/shift-report.html",
    "/api/stack-lights",
    "/api/empty-zones",
    "/api/stations/empty-bench/empty-reference",
]


def test_unauthenticated_routes_fail_closed(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app, follow_redirects=False) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        home = client.get("/")
        assert home.status_code == 303
        assert home.headers["location"] == "/login"
        for path in PROTECTED:
            if path == "/":
                continue
            response = client.get(path)
            assert response.status_code in {401, 404}, path
        assert (
            client.post("/api/setup/test-source", json={"source": "synthetic"}).status_code == 401
        )
        assert (
            client.put("/api/stations", json={"camera_id": "cam-demo", "stations": []}).status_code
            == 401
        )


def test_bypass_headers_and_path_tricks_fail_closed(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app, follow_redirects=False) as client:
        assert (
            client.get("/api/events", headers={"X-Forwarded-User": "AdminTakt"}).status_code == 401
        )
        assert (
            client.get("/api/events", headers={"Authorization": "Bearer nope"}).status_code == 401
        )
        client.cookies.set("taktview_session", "forged")
        assert client.get("/api/events").status_code == 401
        assert client.get("//api/events").status_code in {303, 401, 404}
        assert client.get("/api/events/").status_code in {401, 404, 307}


def test_must_change_password_blocks_dashboard(config_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("TAKTVIEW_ADMIN_PASS", raising=False)
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app, follow_redirects=False) as client:
        from taktview.accounts import initial_admin_path, read_initial_admin_file

        creds = read_initial_admin_file(initial_admin_path(config_path.parent))
        login(client, password=creds["password"])
        home = client.get("/")
        assert home.status_code == 303
        assert home.headers["location"] == "/change-password"
        assert client.get("/api/cameras/cam-demo/snapshot").status_code == 403
        assert client.get("/metrics").status_code == 403


def test_csrf_required_for_cookie_mutations(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        login(client)
        denied = client.post("/api/auth/logout")
        assert denied.status_code == 403


def test_security_headers_present(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        response = client.get("/login")
        assert "default-src 'self'" in response.headers["content-security-policy"]
        assert "img-src 'self' blob: data:" in response.headers["content-security-policy"]
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"


def test_sqli_and_xss_payloads_are_literals(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        sqli = client.post(
            "/api/auth/login",
            json={"username": "' OR '1'='1' --", "password": "x"},
        )
        assert sqli.status_code == 401
        csrf = login(client)
        current = client.get("/api/config").json()
        current["stations"][0]["name"] = "<script>alert(1)</script>"
        current["stations"][0]["operator_label"] = "'; DROP TABLE events;--"
        saved = client.put(
            "/api/stations",
            json={"camera_id": "cam-demo", "stations": current["stations"]},
            headers=csrf_headers(csrf),
        )
        assert saved.status_code == 200
        reloaded = client.get("/api/config").json()
        assert reloaded["stations"][0]["name"] == "<script>alert(1)</script>"
        created = client.post(
            "/api/objects",
            json={"name": "<img src=x onerror=alert(1)>", "station_ids": ["station-a"]},
            headers=csrf_headers(csrf),
        )
        assert created.status_code == 200
        assert created.json()["name"] == "<img src=x onerror=alert(1)>"


def test_path_traversal_and_bad_schemes_rejected(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        csrf = login(client)
        traversal = client.post(
            "/api/setup/test-source",
            json={"source": "../../etc/passwd"},
            headers=csrf_headers(csrf),
        )
        assert traversal.status_code == 422
        for source in ("file:///etc/passwd", "http://169.254.169.254/latest/meta-data"):
            bad = client.post(
                "/api/setup/test-source",
                json={"source": source},
                headers=csrf_headers(csrf),
            )
            assert bad.status_code == 422
        created = client.post(
            "/api/objects",
            json={"name": "Kit", "station_ids": ["station-a"]},
            headers=csrf_headers(csrf),
        )
        object_id = created.json()["id"]
        fake = client.post(
            f"/api/objects/{object_id}/references",
            files={"files": ("../../etc/passwd.jpg", b"not-an-image", "image/jpeg")},
            headers=csrf_headers(csrf),
        )
        assert fake.status_code == 422
        sneaky = client.delete("/api/objects/../../etc/passwd", headers=csrf_headers(csrf))
        assert sneaky.status_code in {404, 422}


def test_csv_formula_injection_neutralized(tmp_path: Path) -> None:
    assert csv_safe("=1+1") == "'=1+1"
    store = EventStore(tmp_path / "counts.db")
    store.insert_count("cam", "station-a", "=cmd", "obj-1", "+SUM(A1)", 1, 0.9, 2.0)
    text = store.counts_csv_text()
    store.close()
    assert "'=cmd" in text
    assert "'+SUM(A1)" in text


def test_session_rotates_and_password_change_revokes(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        login(client)
        first = client.cookies.get("taktview_session")
        login(client)
        second = client.cookies.get("taktview_session")
        assert first != second
        csrf = client.cookies.get("taktview_csrf")
        changed = client.post(
            "/api/auth/change-password",
            json={
                "current_password": "test-password-ok",
                "new_password": "another-pass",
                "confirm_password": "another-pass",
            },
            headers=csrf_headers(csrf or ""),
        )
        assert changed.status_code == 200
        client.cookies.set("taktview_session", first or "")
        assert client.get("/api/events").status_code == 401
