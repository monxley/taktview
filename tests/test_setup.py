from pathlib import Path

from fastapi.testclient import TestClient

from taktview.app import create_app
from taktview.config import load_config
from tests.authutil import csrf_headers, login


def test_setup_status_and_demo_camera(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        csrf = login(client)
        status = client.get("/api/setup/status")
        assert status.status_code == 200
        assert "password" not in str(status.json()).lower()
        probe = client.get("/api/setup/cameras")
        assert probe.status_code == 200
        tested = client.post(
            "/api/setup/test-source",
            json={"source": "synthetic"},
            headers=csrf_headers(csrf),
        )
        assert tested.status_code == 200
        assert tested.json()["ok"] is True
        assert tested.json()["preview_jpeg_b64"]


def test_setup_complete_and_invalid_source(config_path: Path) -> None:
    app = create_app(load_config(config_path), config_path, autostart=False)
    with TestClient(app) as client:
        csrf = login(client)
        bad = client.post(
            "/api/setup/complete",
            json={"source": "javascript:alert(1)"},
            headers=csrf_headers(csrf),
        )
        assert bad.status_code == 422
        done = client.post(
            "/api/setup/complete",
            json={"source": "synthetic", "camera_name": "Demo"},
            headers=csrf_headers(csrf),
        )
        assert done.status_code == 200
        assert done.json()["setup_complete"] is True
