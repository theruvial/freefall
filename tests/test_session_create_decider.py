"""A decider named in session.create goes through the egress list
(SONNET_FIXES open question 5, audit F-03). The MCP run_task check
already refused the test decider "fake" unless the user configured or
listed it, but session.create did not check a decider at all — it was
silently ignored, so what a client asked for and what the session ran
could differ without anyone saying so. Now a named decider is accepted
only when egress.check allows it (configured, listed, or one that stays
on this computer), and the session then runs and reports that decider.
The tests' own brains configure "fake" in the Config itself, which is
the configured case and keeps working.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from freefall.config import Config
from freefall.server.session import Session


class WS:
    def __init__(self):
        self.sent = []

    async def send(self, msg):
        self.sent.append(json.loads(msg))


def created_event(ws: WS) -> dict:
    return next(e for e in ws.sent if e["type"] == "session.created")


def create(cfg: Config, **data):
    async def run():
        ws = WS()
        s = Session(cfg, ws=ws)
        await s.create({"mode": "dry-run", "modes": ["dry-run"], **data})
        return s, ws

    return asyncio.run(run())


def test_a_client_cannot_switch_on_the_test_decider():
    cfg = Config(provider="fake:demo", decider="local", stt="off")
    ws = WS()
    s = Session(cfg, ws=ws)

    async def run():
        await s.create({"mode": "dry-run", "modes": ["dry-run"], "decider": "fake"})

    with pytest.raises(ValueError, match="not allowed"):
        asyncio.run(run())
    assert not any(e["type"] == "session.created" for e in ws.sent)  # refused, no session


def test_a_hosted_decider_the_user_did_not_configure_is_refused():
    cfg = Config(provider="fake:demo", decider="local", stt="off")
    with pytest.raises(ValueError, match="not allowed"):
        create(cfg, decider="openai:gpt-6-luna")


def test_the_configured_test_decider_is_accepted():
    cfg = Config(provider="fake:demo", decider="fake", stt="off")
    s, ws = create(cfg, decider="fake")
    assert s.decider_spec == "fake"
    assert created_event(ws)["data"]["decider"] == "fake"


def test_a_listed_test_decider_is_accepted_and_adopted():
    cfg = Config(provider="fake:demo", decider="local", stt="off", allowed_deciders=["fake"])
    s, ws = create(cfg, decider="fake")
    assert s.decider_spec == "fake"
    assert created_event(ws)["data"]["decider"] == "fake"


def test_a_local_decider_may_be_named_instead_of_a_hosted_one():
    cfg = Config(provider="fake:demo", decider="openai:gpt-6-luna", stt="off")
    s, ws = create(cfg, decider="local")
    assert s.decider_spec == "local"
    assert created_event(ws)["data"]["decider"] == "local"


def test_no_decider_named_keeps_the_configured_one():
    cfg = Config(provider="fake:demo", decider="local", stt="off")
    s, ws = create(cfg)
    assert s.decider_spec == "local"
    assert created_event(ws)["data"]["decider"] == "local"


def test_job_hosts_follow_the_decider_the_session_runs():
    """A2-6: session.created names the session's decider, so job_hosts must
    report that decider's address. Here the configured decider is hosted and
    the client named a local one instead: safety_check stays local."""
    cfg = Config(provider="fake:demo", decider="openai:gpt-6-luna", stt="off")
    s, ws = create(cfg, decider="local")
    assert s.decider_spec == "local"
    assert created_event(ws)["data"]["job_hosts"]["safety_check"] is None


def test_job_hosts_name_a_listed_hosted_decider_the_session_runs():
    """A2-6, the other way: the configured decider is local, the session runs
    a listed hosted one, and safety_check names its host."""
    cfg = Config(provider="fake:demo", decider="local", stt="off", allowed_deciders=["openai:gpt-6-luna"])
    s, ws = create(cfg, decider="openai:gpt-6-luna")
    assert s.decider_spec == "openai:gpt-6-luna"
    assert created_event(ws)["data"]["job_hosts"]["safety_check"] == "api.openai.com"
