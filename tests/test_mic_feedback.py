"""A microphone stays open after an utterance, even when recognition fails."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall import audio, cli
from freefall.config import Config
from freefall.decide import Answer

SPEECH = "private speech"


def judged(p):
    return [Answer("addressed_to_agent", "predicate", probability=p)]


def outage():
    return RuntimeError("STT HTTP 503: private details")


@pytest.mark.parametrize(
    "transcripts, decisions, warnings",
    [
        ([outage(), outage()], [], ["--stt"]),
        ([SPEECH, SPEECH], [RuntimeError("private details"), []], ["--decider"]),
        ([SPEECH, SPEECH], [[], []], ["--decider"]),
        ([outage(), SPEECH], [[]], ["--stt", "--decider"]),
        ([SPEECH, SPEECH], [judged(0), judged(0)], []),
        (["", ""], [], []),
    ],
    ids=["transcription", "decision", "missing-decision", "both", "background", "empty"],
)
def test_mic_reports_failure_before_retry_and_keeps_listening(monkeypatch, transcripts, decisions, warnings):
    async def run():
        log, finals, snapshots = [], [], []
        closed = asyncio.Event()

        async def mic():
            try:
                for _ in range(3):
                    yield b"\x00\x20" * 4800, 16_000
                    yield bytes(16000), 16_000
                    snapshots.append([line for line in log if "failed" in line])
                await asyncio.Future()  # No end of file to trigger a diagnostic.
            finally:
                closed.set()

        transcribe = AsyncMock(side_effect=[*transcripts, "open notes"])
        decide = AsyncMock(side_effect=[*decisions, judged(1)])
        monkeypatch.setattr(audio, "mic_chunks", mic)
        monkeypatch.setattr(audio, "make_stt", lambda *_: SimpleNamespace(name="fake", transcribe=transcribe))
        brain = SimpleNamespace(add_utterance=finals.append)
        args = SimpleNamespace(voice_file=None)
        cfg = Config(stt="fake", partial_every_s=60)
        try:
            request = await cli._voice_start(args, cfg, SimpleNamespace(decide=decide), brain, log.append)
            assert request == "open notes" and finals == [request]
            assert "private" not in "\n".join(log)
            first, second = snapshots[:2]
            assert first == second[:1]  # Warn before the next utterance arrives.
            assert len(second) == len(warnings)
            for flag, line in zip(warnings, second):
                assert flag in line and "still listening" in line.lower()
                if flag == "--stt":
                    assert "HTTP 503" in line
        finally:
            brain._voice_task.cancel()
            await asyncio.gather(brain._voice_task, return_exceptions=True)
        assert closed.is_set()

    asyncio.run(asyncio.wait_for(run(), 3))


def heard_while_running(monkeypatch, utterances, decisions):
    """Start a voice task from the first utterance, then speak the others
    while it runs. Returns (brain, log)."""
    from brain_host import as_brain_host
    from test_stop_before_send import build

    as_brain_host(monkeypatch, "macos")  # build() makes a macOS gate

    async def run():
        log: list[str] = []
        running, spoken = asyncio.Event(), asyncio.Event()

        async def mic():
            for i, _ in enumerate(utterances):
                if i == 1:
                    await running.wait()
                yield b"\x00\x20" * 4800, 16_000
                yield bytes(19200), 16_000
            spoken.set()
            await asyncio.Future()

        transcribe = AsyncMock(side_effect=utterances)
        decide = AsyncMock(side_effect=decisions)
        monkeypatch.setattr(audio, "mic_chunks", mic)
        monkeypatch.setattr(audio, "make_stt", lambda *_: SimpleNamespace(name="fake", transcribe=transcribe))
        brain = build()[0]
        brain.task = None
        cfg = Config(stt="fake", partial_every_s=60)
        args = SimpleNamespace(voice_file=None)
        brain.task = await cli._voice_start(args, cfg, SimpleNamespace(decide=decide), brain, log.append)
        running.set()
        try:
            await spoken.wait()
        finally:
            brain._voice_task.cancel()
            await asyncio.gather(brain._voice_task, return_exceptions=True)
        return brain, log

    return asyncio.run(asyncio.wait_for(run(), 3))


def test_later_speech_does_not_replace_the_task(monkeypatch):
    brain, _ = heard_while_running(monkeypatch, ["open notes", "delete all my files"], [judged(1), judged(1)])
    assert brain.task == "open notes"
    assert not brain.killswitch.stopped


@pytest.mark.parametrize("judgement", [1, 0], ids=["addressed", "not-judged-addressed"])
def test_saying_stop_while_a_task_runs_stops_it(monkeypatch, judgement):
    brain, _ = heard_while_running(monkeypatch, ["open notes", "Stop."], [judged(1), judged(judgement)])
    assert brain.killswitch.stopped and brain.task == "open notes"
