"""`freefall serve --host` with a non-loopback address is refused unless an
owner token is set for that brain (audit A-10). A brain started by hand has
no owner token, so any client that could reach a LAN address could open a
session and spend the user's model keys; the Origin check stops browsers
only. Loopback addresses and the app's own brain (which sets the token)
are unaffected.

The WebSocket listener and the control server are faked, so nothing binds
a real port.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress

import pytest

import freefall.server as server
from freefall.config import Config, ConfigError

CFG = Config(provider="fake", decider="fake")


class _CM:
    async def __aenter__(self):
        return None

    async def __aexit__(self, *exc):
        return False


def _fake_transport(monkeypatch, tmp_path, token):
    """Patch serve()'s listener, control server and token source; returns
    the list of (host, port) the listener was called with."""
    calls = []

    def fake_listen(handler, host, port, **kw):
        calls.append((host, port))
        return _CM()

    async def fake_control(*a, **kw):
        return _CM()

    monkeypatch.setattr(server, "listen", fake_listen)
    monkeypatch.setattr(server, "socket_path", lambda port: tmp_path / "ctl")
    monkeypatch.setattr(server, "_start_windows_control", fake_control)
    monkeypatch.setattr(asyncio, "start_unix_server", fake_control, raising=False)  # absent on Windows
    monkeypatch.setattr(server, "take_owner_token", lambda: token)
    return calls


async def _serve_briefly(host, token):
    task = asyncio.create_task(server.serve(host, 0, CFG))
    await asyncio.sleep(0.3)
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def test_a_non_loopback_host_without_an_owner_token_is_refused(monkeypatch, tmp_path):
    calls = _fake_transport(monkeypatch, tmp_path, token=None)

    async def run():
        with pytest.raises(ConfigError, match="owner token"):
            await asyncio.wait_for(server.serve("0.0.0.0", 0, CFG), timeout=2)

    asyncio.run(run())
    assert calls == []  # refused before anything listened


@pytest.mark.parametrize("host", ["192.0.2.1", "brain.example.com", "::"])
def test_other_non_loopback_hosts_are_refused_too(monkeypatch, tmp_path, host):
    _fake_transport(monkeypatch, tmp_path, token=None)

    async def run():
        with pytest.raises(ConfigError, match="owner token"):
            await asyncio.wait_for(server.serve(host, 0, CFG), timeout=2)

    asyncio.run(run())


def test_a_non_loopback_host_with_an_owner_token_serves(monkeypatch, tmp_path):
    calls = _fake_transport(monkeypatch, tmp_path, token="t" * 40)
    asyncio.run(_serve_briefly("0.0.0.0", "t" * 40))
    assert calls == [("0.0.0.0", 0)]


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_hosts_serve_without_a_token(monkeypatch, tmp_path, host):
    calls = _fake_transport(monkeypatch, tmp_path, token=None)
    asyncio.run(_serve_briefly(host, None))
    assert calls == [(host, 0)]
