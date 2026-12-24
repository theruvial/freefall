"""Bring the target app back to the front before keyboard input (issue #236).

The CLI posts keys to whichever app has focus. To answer a terminal
confirmation the user brings the terminal forward (cmd-tab or a click), so
after the prompt an approved `type` or `press` would land in the terminal.
The brain records the app in front when a prompt opens and, before the next
keyboard line, activates it again and checks it is frontmost
(`bring_to_front`); if it cannot, the line is refused and nothing is typed.
Activation is asked of AppKit first; `activateWithOptions_` is deprecated
from macOS 14 and may be declined for a process that is not an app with a
main run loop (the CLI), so when the target is not read back in front the
app is opened by its bundle id (`/usr/bin/open -b`) and read back again.

The frontmost app is read from LaunchServices (`lsappinfo`) on macOS,
which is always current: NSWorkspace's frontmostApplication is refreshed
on the main run loop, which the CLI does not run, so it can be stale. On
Windows it is read from user32 (`WindowsFrontApp`): the foreground
window's process, brought forward with SetForegroundWindow on the
process's top visible window and always read back. If the reader cannot
be built (`make_front_app` returns None), no target is recorded and
keyboard lines go to whichever app has focus, as before.
"""

from __future__ import annotations

import ctypes
import re
import subprocess
import sys
import time
from typing import Callable, Protocol

LSAPPINFO = "/usr/bin/lsappinfo"
OPEN = "/usr/bin/open"
# NSApplicationActivateIgnoringOtherApps
ACTIVATE_IGNORING_OTHER_APPS = 1 << 1
# How long the target app has to become frontmost after it is activated.
REFOCUS_TIMEOUT_S = 1.0
REFOCUS_POLL_S = 0.05
_PID = re.compile(r'"pid"\s*=\s*(\d+)')
# A bundle id as `open -b` takes it; anything else (NULL, an option-like
# string) is not passed on.
_BUNDLE = re.compile(r'"CFBundleIdentifier"\s*=\s*"([A-Za-z0-9][A-Za-z0-9.\-]*)"')
_NAME = re.compile(r'"LSDisplayName"\s*=\s*"(.*)"\s*$', re.M)


class FrontApp(Protocol):
    def front_pid(self) -> int | None:
        """The frontmost app's process id, None if it cannot be read."""

    def activate(self, pid: int) -> bool:
        """Ask for the app with this pid to come to the front."""

    def open_app(self, pid: int) -> bool:
        """Fallback: open the app with this pid by its bundle id."""

    def bundle_id(self, pid: int) -> str | None:
        """The app's bundle id, None if it cannot be read."""

    def app_name(self, pid: int) -> str | None:
        """The app's display name, None if it cannot be read."""


class MacFrontApp:
    def _run(self, *args: str) -> str:
        return subprocess.run([LSAPPINFO, *args], capture_output=True, text=True, timeout=2, check=False).stdout.strip()

    def front_pid(self) -> int | None:
        try:
            asn = self._run("front")
            if not asn:
                return None
            m = _PID.search(self._run("info", "-only", "pid", asn))
        except Exception:
            return None
        return int(m.group(1)) if m else None

    def activate(self, pid: int) -> bool:
        try:
            from AppKit import NSRunningApplication

            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            return bool(app is not None and app.activateWithOptions_(ACTIVATE_IGNORING_OTHER_APPS))
        except Exception:
            return False

    def bundle_id(self, pid: int) -> str | None:
        try:
            m = _BUNDLE.search(self._run("info", "-only", "bundleid", f"#{pid}"))
        except Exception:
            return None
        return m.group(1) if m else None

    def app_name(self, pid: int) -> str | None:
        """The display name for a prompt: control characters dropped, at
        most 60 characters."""
        try:
            m = _NAME.search(self._run("info", "-only", "name", f"#{pid}"))
        except Exception:
            return None
        if not m:
            return None
        name = "".join(ch for ch in m.group(1) if ch.isprintable())[:60].strip()
        return name or None

    def open_app(self, pid: int) -> bool:
        """`/usr/bin/open -b <bundle id>`: a fixed argv, no shell. If several
        instances share the bundle id, another may come forward; the caller
        reads the front app back by pid, so that fails closed."""
        bundle = self.bundle_id(pid)
        if bundle is None:
            return False
        try:
            done = subprocess.run([OPEN, "-b", bundle], capture_output=True, text=True, timeout=5, check=False)
        except Exception:
            return False
        return done.returncode == 0


# user32 window commands: the next window in the z-order, and a window's owner.
GW_HWNDNEXT = 2
GW_OWNER = 4
# kernel32: enough to read a process's image path, never to change it.
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
# The app host that runs many store apps in one process: there the pid does
# not name the app, the window does.
FRAME_HOST_EXE = "applicationframehost.exe"
# How long the CLI waits, after the typed live confirmation, for the user to
# bring the target app to the front (the brain records it as the target).
TARGET_WAIT_S = 30.0
TARGET_POLL_S = 0.25
# How long an app has to stay in front before wait_for_target takes it as
# the target (audit A2-5).
TARGET_STABLE_S = 1.0
# Foreground window classes that are the shell itself, not an app the user
# switched to: the Alt+Tab switcher, the taskbar and the desktop — all
# windows of explorer.exe, so the pid alone cannot tell them from a real
# Explorer window.
SHELL_WINDOW_CLASSES = frozenset(
    {
        "MultitaskingViewFrame",  # the Alt+Tab / Task View switcher
        "XamlExplorerHostIslandWindow",  # the switcher on Windows 11
        "Shell_TrayWnd",  # the taskbar
        "Shell_SecondaryTrayWnd",  # a second display's taskbar
        "Progman",  # the desktop
        "WorkerW",  # the desktop window behind the icons
        "NotifyIconOverflowWindow",  # the tray overflow flyout
    }
)


class WindowsFrontApp:
    """The frontmost app on Windows, through user32.

    The app in front is the foreground window's process; its stable id is
    the pid, and its name and bundle id come from the process image path
    (QueryFullProcessImageNameW). ApplicationFrameHost.exe hosts many apps
    in one process, so there the window is the identity: each of its
    windows gets its own negative id for the session, and its name is the
    window's title. Activation is SetForegroundWindow on the process's top
    visible window; `bring_to_front` always reads the front app back, and
    Windows may decline the call for a background process — no synthetic
    key presses and no AttachThreadInput are used to force it. When it is
    declined the brain asks the user to click the target app's window
    instead (`USER_BRING_WAIT_S`). There is no by-pid relaunch, so
    `open_app` always fails.
    """

    USER_BRING_WAIT_S = 10.0

    def __init__(self, user32=None, kernel32=None):
        if user32 is None:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
        if kernel32 is None:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._user32 = user32
        self._kernel32 = kernel32
        self._paths: dict[int, str | None] = {}
        self._frame_ids: dict[int, int] = {}
        self._frame_hwnds: dict[int, int] = {}
        self._frame_pids: dict[int, int] = {}

    def _pid_of(self, hwnd: int) -> int:
        pid = ctypes.c_ulong(0)
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)

    def _exe_path(self, pid: int) -> str | None:
        if pid in self._paths:
            return self._paths[pid]
        path = None
        try:
            handle = self._kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if handle:
                try:
                    buf = ctypes.create_unicode_buffer(1024)
                    size = ctypes.c_ulong(1024)
                    if self._kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                        path = buf.value or None
                finally:
                    self._kernel32.CloseHandle(handle)
        except Exception:
            path = None
        self._paths[pid] = path
        return path

    @staticmethod
    def _file_name(path: str) -> str:
        return path.replace("/", "\\").rsplit("\\", 1)[-1]

    def _is_frame_host(self, pid: int) -> bool:
        path = self._exe_path(pid)
        return path is not None and self._file_name(path).lower() == FRAME_HOST_EXE

    def _frame_id(self, hwnd: int, pid: int) -> int:
        if hwnd not in self._frame_ids:
            fid = -(len(self._frame_ids) + 1)
            self._frame_ids[hwnd] = fid
            self._frame_hwnds[fid] = hwnd
            self._frame_pids[fid] = pid
        return self._frame_ids[hwnd]

    def _real_pid(self, pid: int) -> int | None:
        return self._frame_pids.get(pid) if pid < 0 else pid

    def front_pid(self) -> int | None:
        try:
            hwnd = self._user32.GetForegroundWindow()
            if not hwnd:
                return None
            pid = self._pid_of(hwnd)
        except Exception:
            return None
        if not pid:
            return None
        if self._is_frame_host(pid):
            return self._frame_id(hwnd, pid)
        return pid

    def front_window_class(self) -> str | None:
        """The foreground window's class name — what tells the shell's own
        windows (the Alt+Tab switcher, the taskbar, the desktop) from an
        app's window when both belong to explorer.exe. None when it cannot
        be read."""
        try:
            hwnd = self._user32.GetForegroundWindow()
            if not hwnd:
                return None
            buf = ctypes.create_unicode_buffer(256)
            if not self._user32.GetClassNameW(hwnd, buf, 256):
                return None
        except Exception:
            return None
        return buf.value or None

    def _top_window(self, pid: int) -> int | None:
        """The process's topmost visible unowned window (its frame window
        for a frame-host id), None when it has none."""
        if pid < 0:
            return self._frame_hwnds.get(pid)
        try:
            hwnd = self._user32.GetTopWindow(0)
            while hwnd:
                if (
                    self._pid_of(hwnd) == pid
                    and self._user32.IsWindowVisible(hwnd)
                    and not self._user32.GetWindow(hwnd, GW_OWNER)
                ):
                    return hwnd
                hwnd = self._user32.GetWindow(hwnd, GW_HWNDNEXT)
        except Exception:
            return None
        return None

    def activate(self, pid: int) -> bool:
        hwnd = self._top_window(pid)
        if not hwnd:
            return False
        try:
            return bool(self._user32.SetForegroundWindow(hwnd))
        except Exception:
            return False

    def open_app(self, pid: int) -> bool:
        return False

    def bundle_id(self, pid: int) -> str | None:
        """The process image path: the stable app id on Windows."""
        real = self._real_pid(pid)
        return self._exe_path(real) if real else None

    def app_name(self, pid: int) -> str | None:
        if pid < 0:
            title = self._window_title(self._frame_hwnds.get(pid))
            if title:
                return title
        real = self._real_pid(pid)
        path = self._exe_path(real) if real else None
        if not path:
            return None
        name = self._file_name(path)
        if name.lower().endswith(".exe"):
            name = name[:-4]
        name = "".join(ch for ch in name if ch.isprintable())[:60].strip()
        return name or None

    def _window_title(self, hwnd: int | None) -> str | None:
        if not hwnd:
            return None
        try:
            n = self._user32.GetWindowTextLengthW(hwnd)
            if not n:
                return None
            buf = ctypes.create_unicode_buffer(n + 1)
            if not self._user32.GetWindowTextW(hwnd, buf, n + 1):
                return None
        except Exception:
            return None
        name = "".join(ch for ch in buf.value if ch.isprintable())[:60].strip()
        return name or None


def bring_to_front(
    front: FrontApp,
    pid: int,
    timeout_s: float = REFOCUS_TIMEOUT_S,
    poll_s: float = REFOCUS_POLL_S,
    sleep: Callable[[float], None] = time.sleep,
) -> str | None:
    """Bring `pid` to the front and wait until it is frontmost. Returns how it
    got there ("already", "activate", "open") only once the frontmost app has
    been read back as `pid`; None if it never was (activation declined or not
    obeyed, and the `open -b` fallback did not bring it either)."""
    if front.front_pid() == pid:
        return "already"

    def read_back() -> bool:
        for _ in range(max(1, round(timeout_s / poll_s))):
            sleep(poll_s)
            if front.front_pid() == pid:
                return True
        return False

    if front.activate(pid) and read_back():
        return "activate"
    if front.open_app(pid) and read_back():
        return "open"
    return None


def _front_is_shell_window(front: FrontApp) -> bool:
    """Whether the window in front is one of the shell's own (the Alt+Tab
    switcher, the taskbar, the desktop). Only the Windows reader can say —
    it reads the foreground window's class; another reader's front window
    is an app's, and an unreadable class is not read as the shell's."""
    read = getattr(front, "front_window_class", None)
    if read is None:
        return False
    try:
        return read() in SHELL_WINDOW_CLASSES
    except Exception:
        return False


def wait_for_target(
    front: FrontApp,
    answered_in: int,
    timeout_s: float = TARGET_WAIT_S,
    poll_s: float = TARGET_POLL_S,
    sleep: Callable[[float], None] = time.sleep,
) -> int | None:
    """After the typed live confirmation on Windows: wait until an app other
    than `answered_in` (the terminal the user just answered in) is in front,
    and return it as the run's target. None when the wait runs out: no
    target is known, keyboard lines stay refused until one is (an approved
    click may still set it, as after a prompt).

    The app has to stay in front for about a second, and the shell's own
    windows never count (audit A2-5): while the user Alt+Tabs or clicks
    the taskbar, the switcher, the taskbar or the desktop — all
    explorer.exe — is in front for a moment, and taking it as the target
    would leave every keyboard line refused as another app being in
    front. The switcher can also sit in front for seconds while Alt is
    held, which the stability window alone cannot rule out."""
    candidate: int | None = None
    stable_s = 0.0
    for i in range(max(1, round(timeout_s / poll_s))):
        if i:
            sleep(poll_s)
        pid = front.front_pid()
        if pid is None or pid == answered_in or _front_is_shell_window(front):
            candidate, stable_s = None, 0.0
            continue
        if pid == candidate:
            stable_s += poll_s
        else:
            candidate, stable_s = pid, 0.0
        if stable_s >= TARGET_STABLE_S:
            return candidate
    return None


def keys_stay_in_the_terminal(live: bool, front_app: FrontApp | None) -> bool:
    """Must the CLI stop sending keys once a terminal confirmation was
    answered? Only when a live Windows run has no front-app reader (it could
    not be built), so the target cannot be brought back and the approved keys
    would be typed into the terminal, where the shell may run them (audit
    F-01, 2026-12-24). With the reader, the brain's refocus decides instead."""
    return live and sys.platform == "win32" and front_app is None


def make_front_app() -> FrontApp | None:
    if sys.platform == "darwin":
        return MacFrontApp()
    if sys.platform == "win32":
        try:
            return WindowsFrontApp()
        except Exception:
            return None
    return None
