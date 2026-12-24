"""Windows low-level input hooks: WH_KEYBOARD_LL + WH_MOUSE_LL (ctypes).

Listen-only: the hooks always call CallNextHookEx and never modify or block
events. Our own injected events carry OUR_TAG in dwExtraInfo and are ignored
by the shared UserInputMonitor.handle logic.
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes

from .._win32 import OUR_TAG

WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14

WM_QUIT = 0x0012

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_MOUSEHWHEEL = 0x020E

LRESULT = ctypes.c_ssize_t
ULONG_PTR = ctypes.c_size_t

MOUSE_KINDS = {
    WM_MOUSEMOVE: "mouse_move",
    WM_LBUTTONDOWN: "mouse_down",
    WM_RBUTTONDOWN: "mouse_down",
    WM_MBUTTONDOWN: "mouse_down",
    WM_XBUTTONDOWN: "mouse_down",
    WM_MOUSEWHEEL: "scroll",
    WM_MOUSEHWHEEL: "scroll",
}


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", wintypes.POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


def last_input_tick(user32=None) -> int | None:
    """The tick count (ms since boot) of the most recent input event on the
    desktop, from GetLastInputInfo. It advances on any input, real or
    injected, whether or not the hooks saw it — the gap between the two is
    what `HookSilence` reads. None when it cannot be read."""
    if user32 is None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
        except Exception:
            return None
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    try:
        if not user32.GetLastInputInfo(ctypes.byref(info)):
            return None
    except Exception:
        return None
    return int(info.dwTime)


class HookSilence:
    """Whether the low-level hooks have gone silent while input still
    arrives (audit F-32). Windows removes a low-level hook whose callback
    runs long and does not tell the app; after that, Esc-Esc and the pause
    on user input stop working while a live run goes on.

    Feed one sample per watchdog window: the last-input tick and how many
    events the hooks have seen so far. Input that reaches the desktop but
    not the hooks for two windows in a row earns one reinstall; two more
    silent windows after it mean the kill switch. A standing tick (the user
    is idle) is never silence, and input the hooks saw — including
    Freefall's own injected input, which passes through the hooks like any
    other — clears the count."""

    def __init__(self, windows: int = 2):
        self.windows = windows
        self._tick: int | None = None
        self._seen: int | None = None
        self._silent = 0
        self._reinstalled = False
        self._dead = False

    def sample(self, tick: int | None, hooks_seen: int) -> str | None:
        """None (nothing to do), "reinstall" or "kill"."""
        if tick is None or self._dead:
            return None
        if self._tick is None:
            self._tick, self._seen = tick, hooks_seen
            return None
        advanced = tick != self._tick
        saw = hooks_seen != self._seen
        self._tick, self._seen = tick, hooks_seen
        if not advanced or saw:
            self._silent = 0
            return None
        self._silent += 1
        if self._silent < self.windows:
            return None
        self._silent = 0
        if not self._reinstalled:
            self._reinstalled = True
            return "reinstall"
        self._dead = True
        return "kill"


def key_event(wparam: int, info: KBDLLHOOKSTRUCT) -> tuple[str, int, bool] | None:
    """(kind, virtual-key code, tagged) for key-down events, else None."""
    if wparam not in (WM_KEYDOWN, WM_SYSKEYDOWN):
        return None
    return "key_down", int(info.vkCode), int(info.dwExtraInfo) == OUR_TAG


def mouse_event(wparam: int, info: MSLLHOOKSTRUCT) -> tuple[str, bool] | None:
    """(kind, tagged) for the mouse messages the tap cares about, else None."""
    kind = MOUSE_KINDS.get(wparam)
    if kind is None:
        return None
    return kind, int(info.dwExtraInfo) == OUR_TAG


def _api():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
    user32.SetWindowsHookExW.restype = wintypes.HANDLE
    user32.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
    user32.UnhookWindowsHookEx.restype = wintypes.BOOL
    user32.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
    user32.CallNextHookEx.restype = LRESULT
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.PeekMessageW.restype = wintypes.BOOL
    user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostThreadMessageW.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.argtypes = []
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HANDLE
    return user32, kernel32


def run_hook(monitor) -> None:
    """Install both hooks on the calling thread and pump messages until stopped."""
    user32, kernel32 = _api()
    msg = wintypes.MSG()
    # Create this thread's message queue before another thread can post WM_QUIT.
    user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

    def keyboard_proc(n_code, wparam, lparam):
        if n_code >= 0:
            # Every event the hook is shown counts as a sighting, tagged
            # (our own injected input) or not: the watchdog (F-32) reads
            # the gap between this count and the desktop's last-input tick.
            monitor.hooks_seen = getattr(monitor, "hooks_seen", 0) + 1
            try:
                parsed = key_event(int(wparam), KBDLLHOOKSTRUCT.from_address(int(lparam)))
                if parsed:
                    kind, keycode, tagged = parsed
                    monitor.handle(kind, keycode, tagged)
            except Exception:
                pass
        return user32.CallNextHookEx(None, n_code, wparam, lparam)

    def mouse_proc(n_code, wparam, lparam):
        if n_code >= 0:
            monitor.hooks_seen = getattr(monitor, "hooks_seen", 0) + 1
            try:
                parsed = mouse_event(int(wparam), MSLLHOOKSTRUCT.from_address(int(lparam)))
                if parsed:
                    kind, tagged = parsed
                    monitor.handle(kind, None, tagged)
            except Exception:
                pass
        return user32.CallNextHookEx(None, n_code, wparam, lparam)

    kb_proc = HOOKPROC(keyboard_proc)
    mouse_proc_ref = HOOKPROC(mouse_proc)
    hmod = kernel32.GetModuleHandleW(None)
    h_keyboard = user32.SetWindowsHookExW(WH_KEYBOARD_LL, kb_proc, hmod, 0)
    if not h_keyboard:
        monitor.error = f"could not install keyboard hook (Windows error {ctypes.get_last_error()})"
        monitor._ready.set()
        return
    h_mouse = user32.SetWindowsHookExW(WH_MOUSE_LL, mouse_proc_ref, hmod, 0)
    if not h_mouse:
        err = ctypes.get_last_error()
        user32.UnhookWindowsHookEx(h_keyboard)
        monitor.error = f"could not install mouse hook (Windows error {err})"
        monitor._ready.set()
        return
    # Both callback objects stay in this stack frame until we unhook.
    monitor._hook_thread_id = int(kernel32.GetCurrentThreadId())
    monitor._ready.set()
    try:
        while not monitor.error:
            ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if ret == -1:
                raise ctypes.WinError(ctypes.get_last_error())
            if ret == 0:
                break
    finally:
        user32.UnhookWindowsHookEx(h_keyboard)
        user32.UnhookWindowsHookEx(h_mouse)
        monitor._hook_thread_id = None


def stop_hook(monitor) -> None:
    thread_id = getattr(monitor, "_hook_thread_id", None)
    if not thread_id:
        return
    user32, _kernel32 = _api()
    user32.PostThreadMessageW(int(thread_id), WM_QUIT, 0, 0)
    thread = getattr(monitor, "_thread", None)
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=2.0)
    monitor._hook_thread_id = None
