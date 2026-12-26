"""Telegram and webhook alerts with per-station, per-state cooldown."""

from __future__ import annotations

import contextlib
import logging
import os
import queue
import threading
from collections import deque
from collections.abc import Callable

import httpx

from taktview.config import AlertConfig
from taktview.models import EventState

logger = logging.getLogger(__name__)


def _alert_text(station_name: str, state: EventState) -> str:
    if state == "danger_zone_intrusion":
        return f"Taktview: danger zone intrusion at {station_name}"
    if state == "empty_zone_alert":
        return f"Taktview: empty zone obstructed at {station_name}"
    if state in {"red", "yellow"}:
        return f"Taktview: stack light {state} at {station_name}"
    return f"Taktview: {station_name} is {state}"


class AlertDispatcher:
    def __init__(
        self,
        config: AlertConfig,
        clock: Callable[[], float],
        http_post: Callable[..., httpx.Response] | None = None,
    ) -> None:
        self.config = config
        self._clock = clock
        self._http_post = http_post or httpx.post
        self._last_sent: dict[tuple[str, str], float] = {}
        self.sent: deque[dict[str, str]] = deque(maxlen=256)
        self._queue: queue.Queue[dict[str, str] | None] = queue.Queue(maxsize=64)
        self._worker = threading.Thread(target=self._run, name="taktview-alerts", daemon=True)
        self._worker.start()

    def close(self) -> None:
        with contextlib.suppress(queue.Full):
            self._queue.put_nowait(None)
        self._worker.join(timeout=2.0)

    def telegram_configured(self) -> bool:
        token = os.environ.get(self.config.telegram.bot_token_env, "").strip()
        chat_id = os.environ.get(self.config.telegram.chat_id_env, "").strip()
        return bool(token and chat_id)

    def webhook_configured(self) -> bool:
        return bool(os.environ.get(self.config.webhook.url_env, "").strip())

    def maybe_alert(
        self,
        station_id: str,
        station_name: str,
        state: EventState,
        cooldown_s: float,
        camera_id: str,
    ) -> bool:
        if state in {"active", "clear", "empty", "off", "green", "unset"}:
            return False
        now = self._clock()
        key = (station_id, state)
        last = self._last_sent.get(key)
        if last is not None and (now - last) < cooldown_s:
            return False
        self._last_sent[key] = now
        payload = {
            "station_id": station_id,
            "station_name": station_name,
            "camera_id": camera_id,
            "state": state,
            "text": _alert_text(station_name, state),
        }
        if not self.telegram_configured() and not self.webhook_configured():
            self._dispatch(payload)
            return True
        try:
            self._queue.put_nowait(payload)
        except queue.Full:
            logger.warning("alert queue full; dropping %s", payload["text"])
        return True

    def _run(self) -> None:
        while True:
            payload = self._queue.get()
            if payload is None:
                return
            self._dispatch(payload)

    def _dispatch(self, payload: dict[str, str]) -> None:
        delivered = False
        if self.telegram_configured():
            delivered = self._send_telegram(payload["text"]) or delivered
        if self.webhook_configured():
            delivered = self._send_webhook(payload) or delivered
        if not delivered:
            logger.info("alert dry-run: %s", payload["text"])
            self.sent.append({**payload, "channel": "dry-run"})
        else:
            self.sent.append({**payload, "channel": "live"})

    def _send_telegram(self, text: str) -> bool:
        token = os.environ[self.config.telegram.bot_token_env]
        chat_id = os.environ[self.config.telegram.chat_id_env]
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        try:
            response = self._http_post(url, json={"chat_id": chat_id, "text": text}, timeout=5.0)
            response.raise_for_status()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("telegram alert failed: %s", exc)
            return False

    def _send_webhook(self, payload: dict[str, str]) -> bool:
        url = os.environ[self.config.webhook.url_env]
        try:
            response = self._http_post(url, json=payload, timeout=5.0)
            response.raise_for_status()
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("webhook alert failed: %s", exc)
            return False
