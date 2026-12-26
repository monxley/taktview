"""Minimal systemd notify helpers. No extra dependency."""

from __future__ import annotations

import os
import socket


def notify(message: str) -> None:
    path = os.environ.get("NOTIFY_SOCKET", "").strip()
    if not path or not message:
        return
    address: str | bytes = b"\0" + path[1:].encode("utf-8") if path.startswith("@") else path
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        sock.connect(address)
        sock.sendall(message.encode("utf-8"))
    except OSError:
        return
    finally:
        sock.close()


def notify_ready() -> None:
    notify("READY=1")


def notify_watchdog() -> None:
    notify("WATCHDOG=1")


def notify_stopping() -> None:
    notify("STOPPING=1")
