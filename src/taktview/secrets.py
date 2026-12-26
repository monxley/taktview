"""Camera credential storage. Secrets stay in a 0600 file, never in API responses."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

from taktview.config import redact_source


class CameraSecrets:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write({})

    def load_all(self) -> dict[str, dict[str, str]]:
        if not self.path.exists():
            return {}
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        return {
            str(key): {
                "username": str(value.get("username", "")),
                "password": str(value.get("password", "")),
            }
            for key, value in raw.items()
            if isinstance(value, dict)
        }

    def save(self, camera_id: str, username: str, password: str) -> None:
        data = self.load_all()
        data[camera_id] = {"username": username, "password": password}
        self._write(data)

    def apply(self, camera_id: str, source: str | int) -> str | int:
        if not isinstance(source, str) or "://" not in source:
            return source
        creds = self.load_all().get(camera_id)
        if not creds or not creds.get("username"):
            return source
        parts = urlsplit(source)
        host = parts.hostname or ""
        if parts.port:
            host = f"{host}:{parts.port}"
        user = quote(creds["username"], safe="")
        password = quote(creds.get("password", ""), safe="")
        netloc = f"{user}:{password}@{host}" if password else f"{user}@{host}"
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))

    def _write(self, payload: dict[str, Any]) -> None:
        tmp = self.path.with_name(self.path.name + ".tmp")
        data = json.dumps(payload).encode("utf-8")
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
        fd = os.open(str(tmp), flags, 0o600)
        try:
            os.write(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        tmp.replace(self.path)
        os.chmod(self.path, 0o600)


def compose_source(source: str, username: str, password: str) -> str:
    if not username or "://" not in source:
        return source
    parts = urlsplit(source)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    user = quote(username, safe="")
    secret = quote(password, safe="")
    netloc = f"{user}:{secret}@{host}" if secret else f"{user}@{host}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def strip_source_credentials(source: str | int) -> str | int:
    if not isinstance(source, str) or "://" not in source or "@" not in source:
        return source
    parts = urlsplit(source)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, parts.query, parts.fragment))


def public_source(source: str | int) -> str:
    return redact_source(strip_source_credentials(source) if isinstance(source, str) else source)
