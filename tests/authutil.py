from __future__ import annotations

from fastapi.testclient import TestClient


def login(
    client: TestClient, username: str = "AdminTakt", password: str = "test-password-ok"
) -> str:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    csrf = client.cookies.get("taktview_csrf")
    assert csrf
    return csrf


def csrf_headers(csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf}
