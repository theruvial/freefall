"""A caller picks a provider or decider only within what the user configured
(public #957): MCP freefall_run_task and the client's live.start."""

import asyncio

import pytest
from test_firstrun import _session

from freefall import config as config_mod
from freefall.config import Config
from freefall.safety import egress
from freefall.server.session import LiveStartError


def _cfg(**kw):
    base = dict(provider="fake:demo", decider="local", live_provider="gemini-live:gemini-4-live")
    base.update(kw)
    return Config(**base)


@pytest.mark.parametrize(
    "kind, spec",
    [
        ("provider", "fake:demo"),  # the configured one
        ("provider", "fake:other"),  # scripted: sends nothing
        ("decider", "local"),
        ("decider", "heuristic"),
        ("decider", "none"),
        ("provider", "ollama:llama3"),  # the default address is loopback
        ("provider", "lmstudio:x"),
        ("decider", "nemotron"),  # its default server is 127.0.0.1
        ("decider", "structured:ollama:llama3"),
        ("live provider", "gemini-live:gemini-4-live"),
    ],
)
def test_configured_and_local_choices_are_allowed(kind, spec):
    assert egress.check(kind, spec, _cfg()) == spec


@pytest.mark.parametrize(
    "kind, spec",
    [
        ("provider", "openrouter:google/gemini-3.1-flash-lite"),
        ("provider", "openai:gpt-5"),
        ("provider", "anthropic:claude"),
        ("provider", "gemini:x"),
        ("provider", "deepseek:x"),
        ("decider", "jev"),
        ("decider", "typesafe"),
        ("decider", "jev:openrouter:typesafe/jev-1.14"),
        ("decider", "openai:gpt-6-luna"),
        ("decider", "structured:openrouter:google/gemini-2.5-flash"),
        ("live provider", "openai-realtime:gpt-realtime"),
        ("live provider", "gemini-live:another-model"),
    ],
)
def test_a_cloud_backend_the_user_did_not_configure_is_refused(kind, spec):
    with pytest.raises(ValueError, match="not allowed"):
        egress.check(kind, spec, _cfg())


def test_a_self_hosted_server_off_this_computer_is_not_local():
    cfg = _cfg(base_urls={**Config().base_urls, "ollama": "http://10.0.0.5:11434/v1"})
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("provider", "ollama:llama3", cfg)
    cfg.base_urls["nemotron"] = "https://decide.example.com/v1"
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("decider", "nemotron", cfg)


def test_the_users_allowlist_widens_the_choice():
    cfg = _cfg(allowed_providers=["openrouter", "anthropic:claude-x"], allowed_deciders=["jev"])
    assert egress.check("provider", "openrouter:any/model", cfg)  # a vendor alone: any model
    assert egress.check("provider", "anthropic:claude-x", cfg)
    with pytest.raises(ValueError):
        egress.check("provider", "anthropic:claude-y", cfg)  # a spec with a model: that model only
    assert egress.check("decider", "jev:typesafe/jev-1.14", cfg)
    assert egress.check("live provider", "openrouter:x", cfg)
    anything = _cfg(allowed_providers=["*"], allowed_deciders=["*"])  # the user opts out
    assert egress.check("provider", "openai:gpt-5", anything)
    assert egress.check("decider", "jev", anything)


@pytest.mark.parametrize("bad", [None, 5, "", "   ", "x" * 300, ["fake"]])
def test_a_malformed_choice_is_refused(bad):
    with pytest.raises(ValueError, match="invalid"):
        egress.check("provider", bad, _cfg())


def test_an_mcp_caller_cannot_route_a_task_to_an_unconfigured_cloud():
    async def run():
        async with _session(_cfg(), "dry-run") as (_, s):
            for args in (
                {"provider": "openrouter:google/gemini-3.1-flash-lite"},
                {"decider": "jev"},
                {"provider": "fake:demo", "decider": "openai:gpt-6-luna"},
            ):
                with pytest.raises(ValueError, match="not allowed"):
                    await s.call("run_task", text="open notes", **args)
                assert s.job is None  # refused before any work, not downgraded
            # The configured and local ones still run.
            out = await s.call("run_task", text="open notes", provider="fake:demo", decider="heuristic")
            assert out is not None

    asyncio.run(run())


def test_live_start_refuses_a_provider_the_user_did_not_configure():
    async def run():
        async with _session(_cfg(), "dry-run") as (_, s):
            s.owner = False  # any client but the app that started the brain
            sent = []
            emit = s.emit

            async def record(kind, **data):
                sent.append((kind, data))
                await emit(kind, **data)

            s.emit = record
            with pytest.raises(LiveStartError, match="not allowed"):
                await s.live_start("openai-realtime:gpt-realtime")
            assert s.live is None
            states = [d for t, d in sent if t == "live.state"]
            assert states and states[-1]["on"] is False and "not allowed" in states[-1]["error"]

    asyncio.run(run())


def test_a_cloned_repos_config_cannot_widen_the_allowlist(tmp_path, monkeypatch):
    (tmp_path / "freefall.toml").write_text('allowed_providers = ["openrouter"]\nallowed_deciders = ["jev"]\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [config_mod.CWD_CONFIG])
    monkeypatch.delenv("FREEFALL_ALLOWED_PROVIDERS", raising=False)
    monkeypatch.delenv("FREEFALL_ALLOWED_DECIDERS", raising=False)
    cfg = config_mod.load_config()
    assert cfg.allowed_providers == [] and cfg.allowed_deciders == []


def test_the_allowlist_comes_from_the_environment(monkeypatch):
    monkeypatch.setattr(config_mod, "CONFIG_PATHS", [])
    monkeypatch.setenv("FREEFALL_ALLOWED_PROVIDERS", "openrouter,anthropic:claude-x")
    cfg = config_mod.load_config()
    assert cfg.allowed_providers == ["openrouter", "anthropic:claude-x"]


@pytest.mark.parametrize("spec", ["fake", "fake:x", " fake", "structured:fake", 'structured:fake:{"answers": []}'])
def test_a_caller_cannot_pick_the_test_decider(spec):
    """The fake decider scores every action as no risk (audit F-03)."""
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("decider", spec, _cfg())


@pytest.mark.parametrize("cfg", [{"decider": "fake"}, {"allowed_deciders": ["fake"]}, {"allowed_deciders": ["*"]}])
def test_the_test_decider_is_accepted_when_the_user_configured_it(cfg):
    assert egress.check("decider", "fake", _cfg(**cfg)) == "fake"


@pytest.mark.parametrize("spec", ["ollama:gpt-oss:120b-cloud", "ollama:glm-4.6:cloud", "ollama:Qwen3:235B-Cloud"])
def test_an_ollama_cloud_model_is_not_local_even_on_a_loopback_server(spec):
    """The local Ollama server forwards it to Ollama's cloud (audit F-11)."""
    assert not egress.is_local("provider", spec, _cfg())
    assert not egress.is_local("decider", f"structured:{spec}", _cfg())
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("provider", spec, _cfg())


@pytest.mark.parametrize("spec", ["ollama", "ollama:llama3:8b", "ollama:cloud", "ollama:my-cloud", "vllm:x:cloud"])
def test_other_self_hosted_models_stay_local(spec):
    assert egress.is_local("provider", spec, _cfg())


def test_a_cloud_tag_on_an_openai_compatible_server_is_not_local():
    """A loopback OpenAI-compatible server is often Ollama itself, which
    forwards cloud tags to Ollama's servers (audit F-11, extended by the
    F-14 brief). A plain model on the same server stays local."""
    cfg = _cfg()
    assert not egress.is_local("provider", "openai-compatible:gpt-oss:120b-cloud", cfg)
    assert not egress.is_local("provider", "openai-compatible:glm-4.6:cloud", cfg)
    assert egress.is_local("provider", "openai-compatible:qwen3:8b", cfg)
    with pytest.raises(ValueError, match="not allowed"):
        egress.check("provider", "openai-compatible:gpt-oss:120b-cloud", cfg)
    assert egress.check("provider", "openai-compatible:qwen3:8b", cfg)


def test_job_hosts_name_the_addresses_in_use():
    cfg = _cfg(provider="openai:gpt-5", decider="openai:gpt-6-luna", stt="openai:gpt-4o-mini-transcribe")
    assert egress.job_hosts(cfg) == {
        "planner": "api.openai.com",
        "safety_check": "api.openai.com",
        "speech_to_text": "api.openai.com",
    }


def test_job_hosts_local_jobs_are_null():
    cfg = _cfg(provider="ollama:llama3", decider="local", stt="off")
    assert egress.job_hosts(cfg) == {"planner": None, "safety_check": None, "speech_to_text": None}


def test_job_hosts_use_the_configured_address_not_the_default():
    cfg = _cfg(provider="ollama:llama3", decider="structured:ollama:llama3", stt="fake:x")
    cfg.base_urls["ollama"] = "https://gpu-box.example:8443/v1"
    hosts = egress.job_hosts(cfg)
    assert hosts["planner"] == "gpu-box.example:8443"
    assert hosts["safety_check"] == "gpu-box.example:8443"  # the wrapped spec is unwrapped
    assert hosts["speech_to_text"] is None


def test_job_hosts_ollama_cloud_goes_through_the_local_server():
    # The base URL in use is the local daemon; naming Ollama cloud is the
    # client's job, from the model tag (the F-14 contract).
    cfg = _cfg(provider="ollama:gpt-oss:120b-cloud", decider="local", stt="off")
    assert egress.job_hosts(cfg)["planner"] == "localhost:11434"


def test_job_hosts_openai_compatible_cloud_tag_is_not_local():
    cfg = _cfg(provider="openai-compatible:gpt-oss:120b-cloud", decider="local", stt="off")
    assert egress.job_hosts(cfg)["planner"] == "localhost:8000"


def test_job_hosts_an_address_the_brain_cannot_tell_is_left_out():
    cfg = _cfg(provider="chatgpt:gpt-5", decider="local", stt="off")
    hosts = egress.job_hosts(cfg)
    assert "planner" not in hosts  # the Codex CLI's address is not the brain's to report
    assert hosts["safety_check"] is None
    assert hosts["speech_to_text"] is None


def test_keep_unnamed_local_clears_an_unnamed_hosted_grounder():
    """The default grounder is hosted (Gemini): a brain that keeps unnamed
    jobs on this computer must not send Live frames to it either (audit
    B-8). With no grounder, Live find reports no match instead."""
    cfg = _cfg(decider="local", stt="off")
    assert cfg.grounder  # the premise: a hosted grounder is configured
    notes = egress.keep_unnamed_local(cfg, "this brain sends data only to hosted services you named")
    assert cfg.grounder == ""
    assert any(cfg.grounder in n or "grounder" in n for n in notes)
    assert any("gemini-computer-use" in n for n in notes)


def test_keep_unnamed_local_keeps_a_named_grounder():
    cfg = _cfg(decider="local", stt="off")
    cfg.named = frozenset({"grounder"})
    notes = egress.keep_unnamed_local(cfg, "why")
    assert cfg.grounder == Config().grounder
    assert notes == []


def test_keep_unnamed_local_keeps_a_local_grounder():
    cfg = _cfg(decider="local", stt="off", grounder="ollama:llama3")
    notes = egress.keep_unnamed_local(cfg, "why")
    assert cfg.grounder == "ollama:llama3"
    assert notes == []


def test_keep_unnamed_local_without_a_grounder_says_nothing():
    cfg = _cfg(decider="local", stt="off", grounder="")
    notes = egress.keep_unnamed_local(cfg, "why")
    assert cfg.grounder == ""
    assert notes == []


def test_keep_local_clears_an_unnamed_hosted_grounder_too():
    cfg = _cfg(provider="ollama:llama3", decider="local", stt="off")
    notes = egress.keep_local(cfg)
    assert cfg.grounder == ""
    assert any("grounder" in n for n in notes)
