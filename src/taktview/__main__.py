"""Run the Taktview dashboard and pipeline."""

from __future__ import annotations

import ipaddress
import logging
import os

import uvicorn

logger = logging.getLogger(__name__)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = "8000"
_LOOPBACK_HOSTNAMES = frozenset({"localhost", "localhost."})
_PLAINTEXT_BIND_WARNING = (
    "Binding to non-loopback host %s: traffic is plaintext HTTP. "
    "A TLS reverse proxy is required to protect admin credentials and session cookies."
)


def bind_host() -> str:
    return os.environ.get("TAKTVIEW_HOST", DEFAULT_HOST)


def is_loopback_bind_host(host: str) -> bool:
    candidate = host.strip().strip("[]").lower()
    if candidate in _LOOPBACK_HOSTNAMES:
        return True
    try:
        return ipaddress.ip_address(candidate).is_loopback
    except ValueError:
        return False


def warn_if_plaintext_bind(host: str) -> None:
    if not is_loopback_bind_host(host):
        logger.warning(_PLAINTEXT_BIND_WARNING, host)


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("TAKTVIEW_LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    host = bind_host()
    port = int(os.environ.get("TAKTVIEW_PORT", DEFAULT_PORT))
    warn_if_plaintext_bind(host)
    uvicorn.run("taktview.app:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
