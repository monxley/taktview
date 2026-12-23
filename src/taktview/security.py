"""Server-side request hardening helpers."""

from __future__ import annotations

import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Request, Response

SAFE_OBJECT_ID = re.compile(r"^obj-[a-f0-9]{10}$")
SAFE_REF_NAME = re.compile(r"^ref-[a-f0-9]{16}\.png$")
ALLOWED_CAMERA_SCHEMES = {"rtsp", "rtsps"}
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
CSRF_COOKIE = "taktview_csrf"
CSRF_HEADER = "x-csrf-token"

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' blob: data:; object-src 'none'; "
        "frame-ancestors 'none'; base-uri 'self'"
    ),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def docs_enabled() -> bool:
    return os.environ.get("TAKTVIEW_ENABLE_DOCS", "").strip() == "1"


def apply_security_headers(response: Response, cache: bool = False) -> Response:
    for key, value in SECURITY_HEADERS.items():
        response.headers[key] = value
    if cache:
        response.headers["Cache-Control"] = "no-store"
    return response


def csv_safe(value: object) -> str:
    text = "" if value is None else str(value)
    if text[:1] in {"=", "+", "-", "@"}:
        return f"'{text}"
    return text


def validate_object_id(object_id: str) -> str:
    if not SAFE_OBJECT_ID.fullmatch(object_id):
        raise ValueError("invalid object id")
    return object_id


def media_root(data_dir: str | Path) -> Path:
    root = Path(data_dir) / "media"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def resolve_media_path(data_dir: str | Path, raw: str) -> Path:
    if not raw or raw.strip() != raw:
        raise ValueError("Please choose a video file from the media folder.")
    if ".." in Path(raw).parts or raw.startswith("~"):
        raise ValueError("Video files must stay inside the media folder.")
    root = media_root(data_dir)
    candidate = Path(raw)
    resolved = (
        (root / candidate.name).resolve() if not candidate.is_absolute() else candidate.resolve()
    )
    if root not in resolved.parents and resolved != root:
        raise ValueError("Video files must stay inside the media folder.")
    if resolved.is_symlink():
        raise ValueError("Video files must stay inside the media folder.")
    return resolved


def validate_camera_source(source: str | int, data_dir: str | Path) -> str | int:
    if isinstance(source, int) or (isinstance(source, str) and source.isdigit()):
        index = int(source)
        if index < 0 or index > 16:
            raise ValueError("USB camera index is out of range.")
        return index
    text = str(source).strip()
    lowered = text.lower()
    if lowered in {"synthetic", "demo"}:
        return "synthetic"
    if ":" in text:
        scheme = urlsplit(text).scheme.lower() if "://" in text else lowered.split(":", 1)[0]
        if scheme not in ALLOWED_CAMERA_SCHEMES:
            raise ValueError("Camera URLs must start with rtsp:// or rtsps://.")
        return text
    return str(resolve_media_path(data_dir, text))


def csrf_required(request: Request, used_bearer: bool) -> bool:
    if used_bearer:
        return False
    return request.method.upper() in MUTATING_METHODS
