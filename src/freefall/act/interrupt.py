"""Listen-only OS input monitor: real user input interrupts the agent, Esc x2 kills.

macOS uses a CGEvent tap (kCGEventTapOptionListenOnly); Windows uses
WH_KEYBOARD_LL / WH_MOUSE_LL hooks. Neither modifies or blocks events. Our own
injected events carry OUR_TAG and are ignored. On macOS the tap needs Input
Monitoring permission; without it the tap cannot be created and we warn instead.
"""

from __future__ import annotations

import sys
import threading
import time
from typing import Callable

from ..safety.killswitch import KillSwitch
from .quartz import OUR_TAG

ESC_KEYCODE = 0x1B if sys.platform == "win32" else 53

# How often the Windows hook watchdog samples (audit F-32): two silent
# samples in a row reinstall the hooks, so a dropped hook is noticed within
# about four samples.
WATCHDOG_POLL_S = 5.0
HOOK_SILENCE_REASON = (
    "the Windows input hooks stopped reporting input and reinstalling them did not bring them back, "
    "so Esc x2 and the pause on user input cannot be trusted"
)


class UserInputMonitor:
    def __init__(
        self,
        killswitch: KillSwitch,
        # (kind, keycode, at): `at` is the event's time.monotonic.
        on_user_input: Callable[[str, int | None, float], None] | None = None,
        on_kill: Callable[[], None] | None = None,
    ):
        self.killswitch = killswitch
        self.on_user_input = on_user_input
        self.on_kill = on_kill
        self.last_user_input: float | None = None  # time.monotonic
        self.user_events = 0
        # Every event the Windows hooks are shown, our own injected input
        # included; the hook watchdog (F-32) compares it with the desktop's
        # last-input tick.
        self.hooks_seen = 0
        self.hook_reinstalls = 0
        self.error: str | None = None
        self._loop = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._watchdog_stop = threading.Event()
        self._watchdog_thread: threading.Thread | None = None

    # Exposed for tests: feed a synthetic event description.
    def handle(self, kind: str, keycode: int | None, tagged: bool, now: float | None = None) -> None:
        if tagged:
            return
        now = time.monotonic() if now is None else now
        if kind == "key_down" and keycode == ESC_KEYCODE:
            if self.killswitch.on_escape(now) and self.on_kill:
                self.on_kill()
                return
        self.last_user_input = now
        self.user_events += 1
        if self.on_user_input:
            # The event's own time, not when its callback runs: the brain
            # judges a confirmation's answer keys by it (Brain._answers_prompt).
            self.on_user_input(kind, keycode, now)

    def idle_for(self) -> float:
        if self.last_user_input is None:
            return float("inf")
        return time.monotonic() - self.last_user_input

    def _run(self) -> None:
        if sys.platform == "win32":
            try:
                from .interrupt_win import run_hook

                run_hook(self)
            except Exception as exc:
                self.error = f"Windows input monitor failed: {exc}"
                if self._ready.is_set():
                    self.killswitch.trigger(self.error)
                self._ready.set()
            return
        self._run_quartz()

    def _run_quartz(self) -> None:
        try:
            import Quartz as Q
        except Exception as exc:
            self.error = f"pyobjc Quartz unavailable: {exc}"
            self._ready.set()
            return
        kinds = {
            Q.kCGEventKeyDown: "key_down",
            Q.kCGEventLeftMouseDown: "mouse_down",
            Q.kCGEventRightMouseDown: "mouse_down",
            Q.kCGEventOtherMouseDown: "mouse_down",
            Q.kCGEventScrollWheel: "scroll",
            Q.kCGEventMouseMoved: "mouse_move",
            Q.kCGEventLeftMouseDragged: "mouse_drag",
        }
        mask = 0
        for t in kinds:
            mask |= Q.CGEventMaskBit(t)
        holder: dict = {}

        def callback(proxy, etype, event, refcon):
            if etype in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                if holder.get("tap") is not None:
                    Q.CGEventTapEnable(holder["tap"], True)
                return event
            kind = kinds.get(etype)
            if kind:
                tagged = Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceUserData) == OUR_TAG
                keycode = (
                    Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode) if kind == "key_down" else None
                )
                try:
                    self.handle(kind, keycode, tagged)
                except Exception:
                    pass
            return event

        tap = Q.CGEventTapCreate(
            Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly, mask, callback, None
        )
        if tap is None:
            self.error = "could not create event tap (grant Input Monitoring to your terminal app)"
            self._ready.set()
            return
        holder["tap"] = tap
        src = Q.CFMachPortCreateRunLoopSource(None, tap, 0)
        self._loop = Q.CFRunLoopGetCurrent()
        Q.CFRunLoopAddSource(self._loop, src, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(tap, True)
        self._ready.set()
        Q.CFRunLoopRun()

    def start(self) -> "UserInputMonitor":
        self._thread = threading.Thread(target=self._run, name="freefall-input-tap", daemon=True)
        self._thread.start()
        if not self._ready.wait(2.0):
            self.error = "input monitor startup timed out"
        if sys.platform == "win32" and self.error is None:
            self._watchdog_stop.clear()
            self._watchdog_thread = threading.Thread(
                target=self._run_watchdog, name="freefall-input-watchdog", daemon=True
            )
            self._watchdog_thread.start()
        return self

    def _run_watchdog(self) -> None:
        """Windows only (audit F-32): Windows can drop a low-level hook
        without telling the app. While input still reaches the desktop
        (GetLastInputInfo) but the hooks see none of it, reinstall the hooks
        once; if they stay silent, or the reinstall itself fails, trigger
        the kill switch and say why —
        Esc x2 and the pause on user input would otherwise be dead while a
        live run goes on."""
        from .interrupt_win import HookSilence, last_input_tick

        silence = HookSilence()
        while not self._watchdog_stop.wait(WATCHDOG_POLL_S):
            if self.killswitch.stopped:
                return
            if self.error:
                # The hook thread is gone — a reinstall that could not
                # install the hooks again lands here (run_hook only sets
                # the error). Esc x2 and the pause on user input are dead
                # while the run goes on, so stop it, with that reason
                # (audit A2-2).
                self.killswitch.trigger(self.error)
                return
            action = silence.sample(last_input_tick(), self.hooks_seen)
            if action == "reinstall":
                self._reinstall_hooks()
            elif action == "kill":
                self.error = self.error or HOOK_SILENCE_REASON
                self.killswitch.trigger(HOOK_SILENCE_REASON)
                return

    def _reinstall_hooks(self) -> None:
        from .interrupt_win import stop_hook

        stop_hook(self)
        self.hook_reinstalls += 1
        self._thread = threading.Thread(target=self._run, name="freefall-input-tap", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._watchdog_stop.set()
        if sys.platform == "win32":
            from .interrupt_win import stop_hook

            stop_hook(self)
            return
        if self._loop is not None:
            import Quartz as Q

            Q.CFRunLoopStop(self._loop)
            self._loop = None
