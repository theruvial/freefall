"""Which providers and deciders a caller may pick (public #957).

An MCP caller can name a provider or a decider for a task (`freefall_run_task`),
and the session client names the Live provider (`live.start`). Both choose
where screen frames and the microphone go, so the brain checks them against
the user's own configuration instead of taking the caller's word:

- the spec the brain itself runs with (`provider`, `decider`,
  `live_provider`), from the user's config, the environment or the launch
  flags;
- the specs the user lists in `allowed_providers` / `allowed_deciders`
  (user config or environment only: a cloned repo's config cannot add any,
  config.CWD_CONFIG_UNTRUSTED). An entry without a model (`openrouter`)
  allows any model of that vendor, and `*` allows any spec (the user opts
  out of the check);
- local ones that send nothing off this computer: the offline deciders (not
  the test decider `fake`, which must be configured or listed), the
  scripted `fake` provider, and self-hosted servers (Ollama, LM Studio,
  vLLM, OpenAI-compatible, Nemotron) whose configured address is loopback.

Anything else is refused with a ValueError that says what is allowed. It is
never replaced by another backend.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from ..config import WRAPPING_VENDORS, Config, _is_loopback, split_spec

# Deciders that never call out: the offline keyword check and the test fake.
OFFLINE_DECIDERS = frozenset({"local", "heuristic", "none", "fake"})
# Providers that replay a script and send nothing anywhere.
OFFLINE_PROVIDERS = frozenset({"fake"})
# Vendors that talk to a server the user runs: local only when its configured
# address is loopback (Config.base_url, which the user config sets).
SELF_HOSTED = frozenset({"openai-compatible", "ollama", "lmstudio", "vllm", "nemotron"})


def _loopback_server(cfg: Config, vendor: str) -> bool:
    try:
        url = cfg.base_url(vendor)
    except ValueError:
        return False
    if not url and vendor == "nemotron":
        url = "http://127.0.0.1:8000/v1"  # decide/nemotron.py's default
    return _is_loopback(urlsplit(url).hostname)


def _ollama_cloud(model: str) -> bool:
    """An Ollama model tagged "cloud" or "...-cloud" runs on Ollama's servers:
    the local server forwards the screen there (audit F-11, 2026-12-24)."""
    _, colon, tag = model.strip().lower().rpartition(":")
    return bool(colon) and "/" not in tag and (tag == "cloud" or tag.endswith("-cloud"))


# Vendors whose server may be Ollama itself: its own API, or a loopback
# OpenAI-compatible server, which is often Ollama's /v1 endpoint. A cloud
# tag is forwarded to Ollama's servers through either (audit F-14).
OLLAMA_FRONTED = frozenset({"ollama", "openai-compatible"})


def is_local(kind: str, spec: str, cfg: Config) -> bool:
    """True when `spec` keeps everything on this computer."""
    vendor, rest = split_spec(spec)
    if kind == "decider":
        if vendor in OFFLINE_DECIDERS:
            return True
        if vendor == "structured":  # structured:<provider spec>
            return bool(rest) and is_local("provider", rest, cfg)
        return (
            vendor in SELF_HOSTED
            and not (vendor in OLLAMA_FRONTED and _ollama_cloud(rest))
            and _loopback_server(cfg, vendor)
        )
    if vendor in OFFLINE_PROVIDERS:
        return True
    if vendor in OLLAMA_FRONTED and _ollama_cloud(rest):
        return False
    return vendor in SELF_HOSTED and _loopback_server(cfg, vendor)


# Speech-to-text that sends no audio anywhere: the scripted fake, and "off"
# (push to talk refused, audio/stt.py SpeechOff).
OFFLINE_STT = frozenset({"fake", "off"})


def stt_is_local(spec: str, cfg: Config) -> bool:
    """True when speech-to-text `spec` keeps the voice on this computer."""
    from ..audio import local_speech
    from ..audio.stt import LOCAL_VENDOR

    vendor, _ = split_spec(spec)
    if vendor in OFFLINE_STT or vendor == LOCAL_VENDOR or local_speech.is_local(spec):
        # whisper-local only ever talks to a loopback server (stt.loopback_url).
        return True
    return vendor == "openai-compatible" and _loopback_server(cfg, vendor)


def keep_local(cfg: Config) -> list[str]:
    """A planner on this computer keeps every job on it (public #1220).

    With Ollama, LM Studio, vLLM or another loopback server as the planner,
    the default safety checker (an OpenAI model) and the default speech-to-text
    (OpenAI) are not used just because a key for them is in the environment.
    The safety check falls back to the offline 'local' checker, and push to
    talk is off until a speech model on this computer is picked. A job the user
    named (config file, FREEFALL_* variable or flag, `cfg.named`) keeps
    what they named. Changes `cfg`; returns what it changed, in plain words.
    """
    if not is_local("provider", cfg.provider, cfg):
        return []
    return keep_unnamed_local(
        cfg, f"your model {cfg.provider} runs on this computer", "Settings > Voice, or --stt parakeet:v3"
    )


def keep_unnamed_local(cfg: Config, why: str, voice_hint: str = "--stt parakeet:v3") -> list[str]:
    """The safety check, speech-to-text and Live grounder the user did not
    name stay on this computer: the offline 'local' checker, push to talk
    off, and no grounder (Live find then uses the accessibility list only).
    Used by keep_local, and by `serve --only-named-hosted` (the Windows
    client's bundled brain, which inherits the shell's keys: a key in the
    environment alone never sends anything to that company). `why` starts
    each note. Changes `cfg`; returns what it changed, in plain words.
    """
    notes = []
    if "decider" not in cfg.named and not is_local("decider", cfg.decider, cfg):
        notes.append(
            f"{why}, so the safety check uses the offline 'local' "
            f"checker instead of {cfg.decider} (set decider to choose a hosted one)"
        )
        cfg.decider = "local"
    if "stt" not in cfg.named and not stt_is_local(cfg.stt, cfg):
        notes.append(
            f"{why}, so push to talk does not send your voice to "
            f"{cfg.stt}: pick a speech model on this computer ({voice_hint}), "
            "or set stt to choose a hosted one"
        )
        cfg.stt = "off"
    if "grounder" not in cfg.named and cfg.grounder and not is_local("provider", cfg.grounder, cfg):
        # The default grounder is hosted: without this, Live find sent the
        # whole frame to it although the user named another service (B-8).
        notes.append(
            f"{why}, so Live find uses the accessibility list only instead of "
            f"sending the screen to {cfg.grounder} (set grounder to choose a hosted one)"
        )
        cfg.grounder = ""
    return notes


def _same(spec: str, allowed: str) -> bool:
    if allowed.strip() == "*":
        return True
    vendor, rest = split_spec(spec)
    a_vendor, a_rest = split_spec(allowed)
    if not a_vendor or vendor != a_vendor:
        return False
    return not a_rest or rest == a_rest


def configured(kind: str, cfg: Config) -> list[str]:
    """The specs the user chose for `kind`: provider, decider or live provider."""
    if kind == "decider":
        return [cfg.decider, *cfg.allowed_deciders]
    if kind == "live provider":
        return [cfg.live_provider, *cfg.allowed_providers]
    return [cfg.provider, *cfg.allowed_providers]


def _test_decider(kind: str, spec: str) -> bool:
    """The scripted decider, alone or as the model behind `structured:`. It
    sends nothing, but it scores every action as no risk, so being local does
    not let a caller pick it (audit F-03, 2026-12-24)."""
    if kind != "decider":
        return False
    vendor, rest = split_spec(spec)
    if vendor == "structured":
        vendor = split_spec(rest)[0]
    return vendor == "fake"


def check(kind: str, spec: object, cfg: Config) -> str:
    """`spec` if the user configured it or it is local, else ValueError."""
    if not isinstance(spec, str) or not spec.strip() or len(spec) > 256:
        raise ValueError(f"invalid {kind}")
    spec = spec.strip()
    allowed = [s for s in configured(kind, cfg) if isinstance(s, str) and s.strip()]
    if any(_same(spec, a) for a in allowed) or (is_local(kind, spec, cfg) and not _test_decider(kind, spec)):
        return spec
    setting = "allowed_deciders" if kind == "decider" else "allowed_providers"
    raise ValueError(
        f"{kind} {spec!r} is not allowed: a caller can choose only {', '.join(repr(a) for a in allowed)}"
        f" (add others to {setting} in your config) or one that stays on this computer"
    )


_UNKNOWN = object()  # the brain cannot name this job's address


def _job_host(kind: str, spec: str, cfg: Config) -> str | None | object:
    """Where one job sends data: None when it sends nothing off this
    computer, the host[:port] of the base URL actually in use (environment,
    config file or vendor default; no scheme, path or credentials), or
    _UNKNOWN when the brain cannot tell — a vendor with no base URL, like
    the ChatGPT plan's local CLI."""
    local = stt_is_local(spec, cfg) if kind == "stt" else is_local(kind, spec, cfg)
    if local:
        return None
    vendor, rest = split_spec(spec)
    while vendor in WRAPPING_VENDORS and ":" in rest:  # structured:<spec>, jev:<spec>
        vendor, rest = split_spec(rest)
    url = cfg.base_url_unchecked(vendor)
    if not url:
        return _UNKNOWN
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return _UNKNOWN
    if not host:
        return _UNKNOWN
    return f"{host}:{port}" if port else host


def job_hosts(cfg: Config) -> dict[str, str | None]:
    """session.created's `job_hosts` (protocol/): where the planner, the
    safety check and speech-to-text send data, so a client can name every
    recipient in its consent step — including for a brain it did not start,
    whose config file it cannot read (audit C-10). A job whose address the
    brain cannot tell is left out; the client then says the address was not
    reported, never that the job is local."""
    out: dict[str, str | None] = {}
    for key, kind, spec in (
        ("planner", "provider", cfg.provider),
        ("safety_check", "decider", cfg.decider),
        ("speech_to_text", "stt", cfg.stt),
    ):
        host = _job_host(kind, spec, cfg)
        if host is not _UNKNOWN:
            out[key] = host  # type: ignore[assignment]
    return out
