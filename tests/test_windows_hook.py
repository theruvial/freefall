"""Windows low-level input hooks: parsing logic + hook install/stop smoke test.

No user input is synthesized; the hook is installed and immediately removed.
"""

from __future__ import annotations

import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows-only")


def test_keyboard_event_filtering():
    from freefall._win32 import OUR_TAG
    from freefall.act.interrupt_win import WM_KEYDOWN, WM_SYSKEYDOWN, WM_KEYUP, KBDLLHOOKSTRUCT, key_event

    info = KBDLLHOOKSTRUCT(0x1B, 1, 0, 0, 0)
    assert key_event(WM_KEYDOWN, info) == ("key_down", 0x1B, False)
    assert key_event(WM_SYSKEYDOWN, info) == ("key_down", 0x1B, False)
    assert key_event(WM_KEYUP, info) is None
    info.dwExtraInfo = OUR_TAG
    assert key_event(WM_KEYDOWN, info) == ("key_down", 0x1B, True)


def test_mouse_event_filtering():
    from ctypes import wintypes

    from freefall._win32 import OUR_TAG
    from freefall.act import interrupt_win as I

    info = I.MSLLHOOKSTRUCT(wintypes.POINT(10, 20), 0, 0, 0, 0)
    assert I.mouse_event(I.WM_MOUSEMOVE, info) == ("mouse_move", False)
    assert I.mouse_event(I.WM_LBUTTONDOWN, info) == ("mouse_down", False)
    assert I.mouse_event(I.WM_RBUTTONDOWN, info) == ("mouse_down", False)
    assert I.mouse_event(I.WM_MBUTTONDOWN, info) == ("mouse_down", False)
    assert I.mouse_event(I.WM_XBUTTONDOWN, info) == ("mouse_down", False)
    assert I.mouse_event(I.WM_MOUSEWHEEL, info) == ("scroll", False)
    assert I.mouse_event(I.WM_MOUSEHWHEEL, info) == ("scroll", False)
    assert I.mouse_event(0x0202, info) is None  # button up: not part of the tap
    info.dwExtraInfo = OUR_TAG
    assert I.mouse_event(I.WM_MOUSEMOVE, info) == ("mouse_move", True)


def test_esc_keycode_is_windows_vk_escape():
    from freefall.act.interrupt import ESC_KEYCODE, UserInputMonitor
    from freefall.safety.killswitch import KillSwitch

    assert ESC_KEYCODE == 0x1B
    ks = KillSwitch()
    mon = UserInputMonitor(ks)
    mon.handle("key_down", ESC_KEYCODE, tagged=False, now=0.0)
    assert not ks.stopped
    mon.handle("key_down", ESC_KEYCODE, tagged=False, now=0.5)
    assert ks.stopped


def test_last_input_tick_reads_the_tick_and_none_when_it_cannot():
    import ctypes

    from freefall.act import interrupt_win as I

    class FakeUser32:
        def __init__(self, tick, ok=True):
            self.tick, self.ok = tick, ok

        def GetLastInputInfo(self, ref):
            info = ctypes.cast(ref, ctypes.POINTER(I.LASTINPUTINFO)).contents
            assert info.cbSize == ctypes.sizeof(I.LASTINPUTINFO)
            info.dwTime = self.tick
            return self.ok

    assert I.last_input_tick(FakeUser32(424242)) == 424242
    assert I.last_input_tick(FakeUser32(1, ok=False)) is None


def test_hook_silence_reinstalls_once_then_kills():
    from freefall.act.interrupt_win import HookSilence

    s = HookSilence()
    assert s.sample(100, 0) is None  # baseline
    assert s.sample(200, 0) is None  # one silent window
    assert s.sample(300, 0) == "reinstall"  # two in a row
    assert s.sample(400, 0) is None  # one more silent window
    assert s.sample(500, 0) == "kill"  # still silent after the reinstall
    assert s.sample(600, 0) is None  # and it stays decided


def test_hook_silence_never_fires_when_idle_or_when_the_hooks_see_input():
    from freefall.act.interrupt_win import HookSilence

    s = HookSilence()
    assert s.sample(100, 0) is None
    for tick in (100, 100, 100):  # idle: the tick stands still
        assert s.sample(tick, 0) is None
    assert s.sample(200, 3) is None  # input arrived and the hooks saw it
    assert s.sample(300, 3) is None  # one silent window
    assert s.sample(400, 9) is None  # the hooks saw input again: count cleared
    assert s.sample(500, 9) is None
    assert s.sample(600, 9) == "reinstall"  # two silent windows, and no kill before a reinstall


def test_hook_silence_ignores_an_unreadable_tick():
    from freefall.act.interrupt_win import HookSilence

    s = HookSilence()
    assert s.sample(None, 0) is None
    assert s.sample(100, 0) is None
    assert s.sample(None, 0) is None
    assert s.sample(200, 0) is None


def test_the_watchdog_reinstalls_then_triggers_the_kill_switch(monkeypatch):
    from freefall.act import interrupt, interrupt_win
    from freefall.safety.killswitch import KillSwitch

    ks = KillSwitch()
    mon = interrupt.UserInputMonitor(ks)
    ticks = iter([100, 200, 300, 400, 500])
    calls = []

    def fake_tick(*a):
        calls.append(1)
        if len(calls) > 30:  # a broken watchdog must not hang this test
            mon._watchdog_stop.set()
        return next(ticks, 900)

    monkeypatch.setattr(interrupt_win, "last_input_tick", fake_tick)
    monkeypatch.setattr(interrupt, "WATCHDOG_POLL_S", 0.01)
    reinstalled = []
    mon._reinstall_hooks = lambda: reinstalled.append(True)
    mon._run_watchdog()
    assert reinstalled == [True]
    assert ks.stopped and "input hooks stopped" in (ks.reason or "")


def test_the_watchdog_triggers_the_kill_switch_when_the_reinstall_fails(monkeypatch):
    """Audit A2-2: the reinstall itself can fail — run_hook then only sets
    monitor.error and returns. The watchdog used to see the error and quit,
    leaving the run going with Esc x2 dead; a failed reinstall now stops
    the run, with the install failure as the reason."""
    from freefall.act import interrupt, interrupt_win
    from freefall.safety.killswitch import KillSwitch

    ks = KillSwitch()
    mon = interrupt.UserInputMonitor(ks)
    mon._ready.set()  # the monitor had started fine; its hooks later went silent
    ticks = iter(range(1, 10**6))  # input keeps reaching the desktop

    def failing_run_hook(m):
        m.error = "could not install keyboard hook (fake)"
        m._ready.set()

    monkeypatch.setattr(interrupt_win, "last_input_tick", lambda *a: next(ticks))
    monkeypatch.setattr(interrupt_win, "stop_hook", lambda m: None)
    monkeypatch.setattr(interrupt_win, "run_hook", failing_run_hook)
    monkeypatch.setattr(interrupt, "WATCHDOG_POLL_S", 0.01)
    reinstall = mon._reinstall_hooks

    def reinstall_and_wait():
        reinstall()
        mon._thread.join(timeout=2.0)  # the failed install has landed before the watchdog looks again

    mon._reinstall_hooks = reinstall_and_wait
    mon._run_watchdog()
    assert mon.hook_reinstalls == 1
    assert ks.stopped and "could not install keyboard hook" in (ks.reason or "")


def test_hooks_install_and_stop_cleanly():
    from freefall.act.interrupt import UserInputMonitor
    from freefall.safety.killswitch import KillSwitch

    mon = UserInputMonitor(KillSwitch()).start()
    try:
        assert mon.error is None
    finally:
        mon.stop()
    assert not mon._thread.is_alive()
