"""Fail-closed request auth: session cookie or optional bearer token."""

from __future__ import annotations

import hmac
import os

TOKEN_ENV = "TAKTVIEW_API_TOKEN"
PUBLIC_PATHS = {
    "/login",
    "/api/health",
    "/api/auth/status",
    "/api/auth/login",
}
PASSWORD_CHANGE_PATHS = {
    "/change-password",
    "/api/auth/change-password",
    "/api/auth/logout",
    "/api/auth/status",
    "/api/health",
}


def configured_token() -> str:
    return os.environ.get(TOKEN_ENV, "").strip()


def path_is_public(path: str) -> bool:
    if path in PUBLIC_PATHS:
        return True
    return path.startswith("/static/")


def path_allows_password_change(path: str) -> bool:
    if path in PASSWORD_CHANGE_PATHS:
        return True
    return path.startswith("/static/")


def token_matches(provided: str, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def extract_bearer(header: str | None) -> str:
    if not header:
        return ""
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return value.strip()


def cookie_secure(request_scheme: str, forwarded_proto: str | None) -> bool:
    if os.environ.get("TAKTVIEW_COOKIE_SECURE", "").strip() == "1":
        return True
    proto = (forwarded_proto or request_scheme or "").split(",")[0].strip().lower()
    return proto == "https"
