"""Fail-closed request auth: session cookie or optional bearer token."""

from __future__ import annotations

import hmac
import os

from taktview.accounts import COOKIE_NAME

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


MIN_API_TOKEN_LEN = 32


def configured_token() -> str:
    token = os.environ.get(TOKEN_ENV, "").strip()
    if token and len(token) < MIN_API_TOKEN_LEN:
        raise RuntimeError(
            f"{TOKEN_ENV} must be at least {MIN_API_TOKEN_LEN} characters; refusing to start"
        )
    return token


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
    del forwarded_proto
    if os.environ.get("TAKTVIEW_COOKIE_SECURE", "").strip() == "1":
        return True
    return (request_scheme or "").split(",")[0].strip().lower() == "https"


def cookie_name() -> str:
    if os.environ.get("TAKTVIEW_COOKIE_SECURE", "").strip() == "1":
        return "__Host-taktview_session"
    return COOKIE_NAME
