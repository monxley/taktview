from pathlib import Path

from fastapi.testclient import TestClient

from taktview.accounts import initial_admin_path, read_initial_admin_file
from taktview.app import create_app
from taktview.config import load_config
from tests.authutil import csrf_headers, login


def test_first_boot_generates_admin_file(config_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("TAKTVIEW_ADMIN_PASS", raising=False)
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app):
        path = initial_admin_path(config_path.parent)
        assert path.exists()
        assert oct(path.stat().st_mode & 0o777) == "0o600"
        creds = read_initial_admin_file(path)
        assert creds["username"] == "AdminTakt"
        assert len(creds["password"]) >= 20


def test_login_logout_and_wrong_password(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        bad = client.post(
            "/api/auth/login",
            json={"username": "AdminTakt", "password": "wrong-password"},
        )
        missing = client.post(
            "/api/auth/login",
            json={"username": "nobody", "password": "wrong-password"},
        )
        assert bad.status_code == 401
        assert missing.status_code == 401
        assert bad.json()["detail"] == missing.json()["detail"] == "Invalid username or password"
        csrf = login(client)
        assert client.get("/api/events").status_code == 200
        out = client.post("/api/auth/logout", headers=csrf_headers(csrf))
        assert out.status_code == 200
        assert client.get("/api/events").status_code == 401


def test_rate_limit_after_repeated_failures(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        last = None
        for _ in range(6):
            last = client.post(
                "/api/auth/login",
                json={"username": "AdminTakt", "password": "wrong-password"},
            )
        assert last is not None
        assert last.status_code == 429
        assert "Too many tries" in last.json()["detail"]


def test_password_change_clears_flag_and_file(config_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.delenv("TAKTVIEW_ADMIN_PASS", raising=False)
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        creds = read_initial_admin_file(initial_admin_path(config_path.parent))
        old = creds["password"]
        login(client, password=old)
        blocked = client.get("/api/events")
        assert blocked.status_code == 403
        csrf = client.cookies.get("taktview_csrf")
        changed = client.post(
            "/api/auth/change-password",
            json={
                "current_password": old,
                "new_password": "replacement-pass",
                "confirm_password": "replacement-pass",
            },
            headers=csrf_headers(csrf or ""),
        )
        assert changed.status_code == 200
        assert not initial_admin_path(config_path.parent).exists()
        client.post(
            "/api/auth/logout", headers=csrf_headers(client.cookies.get("taktview_csrf") or "")
        )
        stale = client.post("/api/auth/login", json={"username": "AdminTakt", "password": old})
        assert stale.status_code == 401
        login(client, password="replacement-pass")
        assert client.get("/api/events").status_code == 200


def test_bearer_token_works_alongside_cookies(config_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("TAKTVIEW_API_TOKEN", "automation-token-32chars-minimum!!")
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        assert client.get("/api/events").status_code == 401
        headers = {"Authorization": "Bearer automation-token-32chars-minimum!!"}
        assert client.get("/api/events", headers=headers).status_code == 200
        assert client.get("/metrics", headers=headers).status_code == 200
