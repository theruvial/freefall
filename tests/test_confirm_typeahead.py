"""Issue #328: a terminal confirmation never reads keys that were waiting
before it opened. A `y` and Return typed into the terminal earlier (the agent
typing while the terminal was in front, or the user typing ahead) must not
approve the next prompt. Keys typed after the prompt opens still answer it,

Pseudo-terminals stand in for the user's terminal; no real app is touched."""

from __future__ import annotations

import asyncio
import io
import os
import select
import sys
import threading
import time
import types
from unittest.mock import AsyncMock

import pytest

from freefall import cli
from freefall.commands import parse_line
from freefall.safety import terminal, terminal_confirm
from freefall.safety.gate import Verdict

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="pseudo-terminals are POSIX")


@pytest.fixture
def tty(monkeypatch):
    """stdin and stdout on the slave side of a pty; yields the master fd,
    the keyboard side the test types on. Returns a function the test calls
    to switch stdin and stdout over: pytest's own capture sets sys.stdout
    again when the test body starts, so a fixture cannot do it."""
    master, slave = os.openpty()
    stdin = os.fdopen(slave, "r")
    stdout = os.fdopen(os.dup(slave), "w")

    def attach() -> int:
        monkeypatch.setattr(sys, "stdin", stdin)
        monkeypatch.setattr(sys, "stdout", stdout)
        return master

    yield attach
    monkeypatch.undo()
    stdin.close()
    stdout.close()
    os.close(master)


def answer_when_prompted(master: int, marker: bytes, reply: bytes) -> threading.Thread:
    """Type `reply` on the terminal once `marker` (the prompt) is on screen,
    so it lands after the prompt opened."""

    def run() -> None:
        seen = b""
        deadline = time.monotonic() + 10
        try:
            while marker not in seen and time.monotonic() < deadline:
                ready, _, _ = select.select([master], [], [], 0.1)
                if ready:
                    seen += os.read(master, 1024)
            if marker in seen:
                os.write(master, reply)
        except (OSError, ValueError):
            return  # the test ended and closed the terminal

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def confirm_send() -> bool:
    cmd = parse_line("press return")
    assert cmd.verb == "press"
    return asyncio.run(terminal_confirm(cmd, Verdict("confirm", reason="sends a message")))


@posix_only
@pytest.mark.parametrize("reply", [b"\n", b"n\n"])
def test_a_yes_typed_before_the_prompt_opens_does_not_approve(tty, reply):
    master = tty()
    os.write(master, b"y\n")  # waiting in the terminal before the prompt
    reader = answer_when_prompted(master, b"[y/N] ", reply)
    assert confirm_send() is False
    reader.join(5)


@posix_only
def test_a_yes_typed_after_the_prompt_opens_approves(tty):
    reader = answer_when_prompted(tty(), b"[y/N] ", b"y\n")
    assert confirm_send() is True
    reader.join(5)


@posix_only
def test_only_the_keys_before_the_prompt_are_dropped(tty):
    master = tty()
    os.write(master, b"n\n")  # an earlier no is dropped too; the answer after the prompt counts
    reader = answer_when_prompted(master, b"[y/N] ", b"yes\n")
    assert confirm_send() is True
    reader.join(5)


@posix_only
def test_a_flush_that_fails_does_not_approve(tty, monkeypatch):
    import termios

    def broken(*_):
        raise termios.error(5, "Input/output error")

    monkeypatch.setattr(termios, "tcflush", broken)
    master = tty()
    os.write(master, b"y\n")
    assert confirm_send() is False


def test_piped_stdin_is_read_as_before(monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("y\n"))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    if sys.platform != "win32":
        import termios

        monkeypatch.setattr(termios, "tcflush", lambda *_: pytest.fail("flushed a pipe"))
    assert confirm_send() is True
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert confirm_send() is False  # EOF still means no


class FakeConsole:
    def __init__(self, keys: str | None):
        self.keys = list(keys) if keys is not None else None
        self.read = 0

    def kbhit(self) -> bool:
        return self.keys is None or bool(self.keys)  # None: keys never stop

    def getwch(self) -> str:
        self.read += 1
        return "y" if self.keys is None else self.keys.pop(0)


class FakeTty(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_windows_console_drains_waiting_keys(monkeypatch):
    console = FakeConsole("y\r")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "msvcrt", types.SimpleNamespace(kbhit=console.kbhit, getwch=console.getwch))
    terminal.discard_typeahead(FakeTty())
    assert console.keys == [] and console.read == 2


def test_windows_console_that_never_empties_does_not_approve(monkeypatch):
    console = FakeConsole(None)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "msvcrt", types.SimpleNamespace(kbhit=console.kbhit, getwch=console.getwch))
    monkeypatch.setattr(sys, "stdin", FakeTty("y\n"))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert confirm_send() is False


@posix_only
def test_the_live_prompt_ignores_live_typed_before_it(tty, monkeypatch):
    start = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "_run_async", start)
    master = tty()
    os.write(master, b"live\n")
    reader = answer_when_prompted(master, b"to continue: ", b"\n")
    assert cli.main(["run", "--provider", "ollama:test", "--live", "--text", "hi"]) == 2
    reader.join(5)
    start.assert_not_awaited()


@posix_only
def test_the_live_prompt_still_takes_live_typed_after_it(tty, monkeypatch):
    start = AsyncMock(return_value=0)
    monkeypatch.setattr(cli, "_run_async", start)
    reader = answer_when_prompted(tty(), b"to continue: ", b"live\n")
    assert cli.main(["run", "--provider", "ollama:test", "--live", "--text", "hi"]) == 0
    reader.join(5)
    start.assert_awaited_once()


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        ("press return (only closes the tooltip)", "press return"),
        ("press return \x1b[2K harmless", "press return"),
        ("press cmd+backspace", "press cmd+backspace"),
        ("hold shift just to select", "hold shift"),
        ("release mouse right and nothing else", "release mouse right"),
    ],
)
def test_a_prompt_shows_the_parsed_keys_not_the_models_trailing_text(line, shown):
    """Audit F-21."""
    from freefall.commands import describe_command, parse_line

    assert describe_command(parse_line(line)) == shown


def test_control_characters_are_made_visible_in_the_terminal_prompt(monkeypatch):
    import asyncio

    from freefall.commands import Command
    from freefall.safety import gate

    asked = []
    monkeypatch.setattr(gate, "ask_line", lambda prompt: asked.append(prompt) or "n")
    override = "\N{RIGHT-TO-LEFT OVERRIDE}"
    cmd = Command("type", {"text": "x"}, 'type "x\x1b[2K\r' + override + 'y"')
    verdict = gate.Verdict("confirm", 'the focused element is field "a\x1b[1Ab"')
    assert asyncio.run(gate.terminal_confirm(cmd, verdict)) is False
    body = asked[0].lstrip("\n")
    assert not any(c in body for c in ("\x1b", "\r", "\n", override))
    assert "\\x1b[2K\\x0d" in body and "a\\x1b[1Ab" in body


def test_control_characters_are_made_visible_in_the_apps_prompt():
    import asyncio
    from types import SimpleNamespace

    from freefall.commands import parse_line
    from freefall.safety.gate import Verdict
    from freefall.server.dispatch import WireGate

    seen = {}

    async def request(key, kind, timeout, **fields):
        seen.update(fields)
        return False

    async def label(text):
        pass

    session = SimpleNamespace(request=request, label=label, cmd_id=1)
    gate = SimpleNamespace(s=session, held=set())
    verdict = Verdict("confirm", "the focused element is field \"a\x1bb\"")
    asyncio.run(WireGate.ask(gate, parse_line("press return (nothing happens)"), verdict))
    assert seen["summary"] == 'press return (the focused element is field "a\\x1bb")'
