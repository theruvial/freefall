"""MCP with no Freefall client connected must not capture the screen
(audit A-2). The MCP server's fallback session is the brain capturing this
computer itself, and that capture cannot mask password managers — only a
client's capture can. So observe / run_task / act / decide on the local
fallback refuse unless the user opted in with mcp_local_capture
(FREEFALL_MCP_LOCAL_CAPTURE or the user config; a working-directory
config may not set it). With the opt-in, results say the frames are local
and unmasked.

No real screen is captured: the capture backend is faked or refused
before it can start.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from freefall import config as config_mod
from freefall.config import Config, load_config
from freefall.mcp import Bridge
from freefall.server.session import Session
from freefall.types import Frame

OPS = ("observe", "run_task", "act", "decide")
ARGS = {
    "observe": {},
    "run_task": {"text": "open notes"},
    "act": {"lines": ["click 4 6"]},
    "decide": {"questions": [{"name": "q", "kind": "predicate", "instructions": "Is a dialog open?"}]},
}


@pytest.fixture
def no_capture(monkeypatch):
    """The real capture backend must never be built in these tests."""
    backend = Mock(side_effect=AssertionError("capture started"))
    monkeypatch.setattr("freefall.capture.backends.make_backend", backend)
    return backend


def local_session(cfg) -> Session:
    return Session(cfg)  # no websocket: the MCP fallback session


@pytest.mark.parametrize("op", OPS)
def test_the_local_fallback_refuses_to_capture_without_the_opt_in(no_capture, op):
    async def run():
        s = local_session(Config(provider="fake:demo", decider="fake"))
        try:
            with pytest.raises(ValueError) as exc:
                await s.call(op, **ARGS[op])
            assert "no Freefall client is connected" in str(exc.value)
            assert "FREEFALL_MCP_LOCAL_CAPTURE" in str(exc.value)
            assert s.capture is None  # nothing started capturing
        finally:
            await s.close()

    asyncio.run(run())
    no_capture.assert_not_called()


def test_other_ops_still_work_on_the_local_fallback():
    async def run():
        s = local_session(Config(provider="fake:demo", decider="fake"))
        try:
            assert await s.call("tasks") == []
            assert await s.call("stop") == {"stopped": True}
        finally:
            await s.close()

    asyncio.run(run())


def test_the_bridge_refuses_without_a_client(no_capture):
    bridge = Bridge()
    with pytest.raises(ValueError, match="FREEFALL_MCP_LOCAL_CAPTURE"):
        asyncio.run(bridge.call("observe"))
    no_capture.assert_not_called()


def with_frame(s: Session) -> Session:
    """A local session whose capture is a fake with one frame ready."""
    s.capture = SimpleNamespace(stop=Mock())
    s.ring.push(Frame(b"\xff\xd8jpeg", 64, 40, s.clock.now()))
    return s


def allowed_cfg(**kw) -> Config:
    return Config(provider="fake:demo", decider="fake", mcp_local_capture=True, **kw)


def test_observe_with_the_opt_in_labels_the_picture():
    async def run():
        s = with_frame(local_session(allowed_cfg()))
        try:
            out = await s.call("observe")
            assert "password managers are not masked" in out["capture_note"]
        finally:
            await s.close()

    asyncio.run(run())


def test_decide_with_the_opt_in_labels_the_answers():
    async def run():
        s = with_frame(local_session(allowed_cfg()))
        try:
            answers = await s.call("decide", **ARGS["decide"])
            assert answers and all("password managers are not masked" in a["capture_note"] for a in answers)
        finally:
            await s.close()

    asyncio.run(run())


def test_act_with_the_opt_in_labels_the_results():
    async def run():
        s = with_frame(local_session(allowed_cfg()))

        class Brain:
            async def raw(self, lines):
                return ["ok"]

        s.brain = lambda *a, **kw: Brain()
        try:
            out = await s.call("act", lines=["click 4 6"])
            assert out[:-1] == ["ok"]  # the lines' own results keep their places
            assert "password managers are not masked" in out[-1]
        finally:
            await s.close()

    asyncio.run(run())


def test_run_task_with_the_opt_in_labels_the_result():
    async def run():
        s = with_frame(local_session(allowed_cfg()))
        try:
            out = await s.call("run_task", text="open notes")
            assert "password managers are not masked" in out["capture_note"]
        finally:
            await s.close()

    asyncio.run(run())


@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith(("FREEFALL_", "FREEFALL_")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [tmp_path / "none.toml"])
    monkeypatch.chdir(tmp_path)
    return monkeypatch


def test_the_opt_in_comes_from_the_environment(env):
    env.setenv("FREEFALL_MCP_LOCAL_CAPTURE", "1")
    assert load_config().mcp_local_capture is True


def test_the_opt_in_comes_from_the_user_config(env, tmp_path):
    user = tmp_path / "user.toml"
    user.write_text("mcp_local_capture = true\n")
    env.setattr(config_mod, "CONFIG_PATHS", [user])
    assert load_config().mcp_local_capture is True


def test_a_working_directory_config_cannot_opt_in(env, tmp_path, capsys):
    (tmp_path / "freefall.toml").write_text("mcp_local_capture = true\n")
    env.setattr(config_mod, "CONFIG_PATHS", [tmp_path / "none.toml", config_mod.CWD_CONFIG])
    assert load_config().mcp_local_capture is False
    assert "mcp_local_capture" in capsys.readouterr().err
