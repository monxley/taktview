"""Run the Taktview dashboard and pipeline."""

from __future__ import annotations

import argparse
import ipaddress
import json
import logging
import os
import sys
from collections.abc import Sequence

import uvicorn

from taktview.audit_chain import default_chain_path, verify_chain_path
from taktview.config import default_config_path, load_config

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


def serve() -> None:
    os.umask(0o077)
    logging.basicConfig(
        level=os.environ.get("TAKTVIEW_LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    host = bind_host()
    port = int(os.environ.get("TAKTVIEW_PORT", DEFAULT_PORT))
    warn_if_plaintext_bind(host)
    uvicorn.run("taktview.app:app", host=host, port=port, log_level="info")


def verify_chain_command(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="taktview verify-chain",
        description="Verify the local BLAKE3 Merkle audit chain of exported aggregates.",
    )
    parser.add_argument("--path", default="", help="Path to audit-chain.jsonl")
    parser.add_argument(
        "--config", default="", help="Optional config.yaml used to locate the chain"
    )
    args = parser.parse_args(list(argv))
    if args.path:
        path = args.path
    elif args.config:
        config = load_config(args.config)
        path = config.audit_chain.path or str(default_chain_path(config.database_path))
    else:
        try:
            config = load_config(default_config_path())
            path = config.audit_chain.path or str(default_chain_path(config.database_path))
        except Exception:  # noqa: BLE001
            path = "data/audit-chain.jsonl"
    result = verify_chain_path(path)
    print(json.dumps(result.to_dict(), indent=2, sort_keys=True))
    return 0 if result.ok else 1


def main(argv: Sequence[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "verify-chain":
        raise SystemExit(verify_chain_command(args[1:]))
    if args and args[0] in {"-h", "--help"}:
        print("Usage: taktview [verify-chain]")
        print("  taktview                 Start the dashboard and pipeline")
        print("  taktview verify-chain    Verify the Merkle audit chain")
        return
    serve()


if __name__ == "__main__":
    main()
