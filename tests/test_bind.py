from __future__ import annotations

import logging

import pytest

from taktview.__main__ import DEFAULT_HOST, bind_host, is_loopback_bind_host, main


def test_default_bind_host_is_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAKTVIEW_HOST", raising=False)
    assert DEFAULT_HOST == "127.0.0.1"
    assert bind_host() == "127.0.0.1"


def test_main_uses_default_loopback_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAKTVIEW_HOST", raising=False)
    captured: dict[str, object] = {}

    def fake_run(app: str, host: str, port: int, log_level: str) -> None:
        captured["app"] = app
        captured["host"] = host
        captured["port"] = port
        captured["log_level"] = log_level

    monkeypatch.setattr("taktview.__main__.uvicorn.run", fake_run)
    main()
    assert captured["host"] == "127.0.0.1"


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1", "[::1]"])
def test_loopback_hosts_are_recognized(host: str) -> None:
    assert is_loopback_bind_host(host) is True


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.10", "10.0.0.8"])
def test_non_loopback_hosts_are_recognized(host: str) -> None:
    assert is_loopback_bind_host(host) is False


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.10"])
def test_non_loopback_bind_emits_tls_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, host: str
) -> None:
    monkeypatch.setenv("TAKTVIEW_HOST", host)
    monkeypatch.setattr("taktview.__main__.uvicorn.run", lambda *args, **kwargs: None)
    with caplog.at_level(logging.WARNING, logger="taktview.__main__"):
        main()
    assert "plaintext HTTP" in caplog.text
    assert "TLS reverse proxy" in caplog.text
    assert "admin credentials and session cookies" in caplog.text
    assert host in caplog.text


def test_loopback_bind_does_not_warn(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("TAKTVIEW_HOST", "127.0.0.1")
    monkeypatch.setattr("taktview.__main__.uvicorn.run", lambda *args, **kwargs: None)
    with caplog.at_level(logging.WARNING, logger="taktview.__main__"):
        main()
    assert "plaintext HTTP" not in caplog.text
    assert "TLS reverse proxy" not in caplog.text
