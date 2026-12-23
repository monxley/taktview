from pathlib import Path

from fastapi.testclient import TestClient

from taktview.app import create_app
from taktview.config import load_config, save_config
from tests.authutil import csrf_headers, login


def test_zone_save_rejects_short_polygon_and_empty_name(config_path: Path) -> None:
    config = load_config(config_path)
    app = create_app(config, config_path, autostart=False)
    with TestClient(app) as client:
        csrf = login(client)
        current = client.get("/api/config").json()
        short = dict(current["stations"][0])
        short["polygon"] = [[0.1, 0.1], [0.2, 0.2]]
        response = client.put(
            "/api/stations",
            json={"camera_id": "cam-demo", "stations": [short, current["stations"][1]]},
            headers=csrf_headers(csrf),
        )
        assert response.status_code == 422
        assert "3 vertices" in response.json()["detail"]

        blank = dict(current["stations"][0])
        blank["name"] = "   "
        response = client.put(
            "/api/stations",
            json={"camera_id": "cam-demo", "stations": [blank, current["stations"][1]]},
            headers=csrf_headers(csrf),
        )
        assert response.status_code == 422
        assert "empty" in response.json()["detail"]

        oor = dict(current["stations"][0])
        oor["polygon"] = [[0.1, 0.1], [1.4, 0.1], [0.2, 0.8]]
        response = client.put(
            "/api/stations",
            json={"camera_id": "cam-demo", "stations": [oor, current["stations"][1]]},
            headers=csrf_headers(csrf),
        )
        assert response.status_code == 422
        assert "0..1" in response.json()["detail"]


def test_duplicate_station_names_rejected(config_path: Path) -> None:
    config = load_config(config_path)
    app = create_app(config, config_path, autostart=False)
    with TestClient(app) as client:
        csrf = login(client)
        current = client.get("/api/config").json()
        current["stations"][1]["name"] = current["stations"][0]["name"]
        response = client.put(
            "/api/stations",
            json={"camera_id": "cam-demo", "stations": current["stations"]},
            headers=csrf_headers(csrf),
        )
        assert response.status_code == 422
        assert "duplicate station name" in response.json()["detail"]


def test_atomic_config_write(config_path: Path) -> None:
    config = load_config(config_path)
    config.stations[0].name = "Assembly A atomic"
    save_config(config, config_path)
    assert config_path.exists()
    assert not config_path.with_suffix(".yaml.tmp").exists()
    reloaded = load_config(config_path)
    assert reloaded.stations[0].name == "Assembly A atomic"
