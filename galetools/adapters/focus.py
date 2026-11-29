"""Keeps the user's window in front while Gale handles a command.

Gale is single-instance: a second gale.exe forwards its arguments to the open window, and Gale then brings that
window to the front (restoring it if minimized). There is no Gale option against it, so `KeepFocus` watches the
foreground window while Gale works: when Gale takes it, Gale goes back to how it was (minimized, or behind the
user's window) and the user's window gets the focus back. If the user was already in Gale, nothing is touched.
Windows only; elsewhere it does nothing.
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes

SW_SHOWMINNOACTIVE = 7
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_uint]
    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
    _user32.GetWindow.restype = wintypes.HWND
    _EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _pid_of(hwnd) -> int:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def _title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetWindowTextW(hwnd, buf, 256)
    return buf.value


def _top_windows_of(pids: set[int]) -> list:
    """Gale's real window(s): top-level, unowned, titled "... - Gale" or "Gale". Gale also keeps hidden helper
    windows (e.g. "com.kesomannen.gale-siw") that must never be minimized or moved."""
    found = []

    def visit(hwnd, _):
        if not _user32.GetWindow(hwnd, 4) and _pid_of(hwnd) in pids:
            title = _title(hwnd)
            if title == "Gale" or title.endswith(" - Gale"):
                found.append(hwnd)
        return True

    _user32.EnumWindows(_EnumProc(visit), 0)
    return found


def _is_above(hwnd, other) -> bool:
    """`hwnd` comes before `other` in the z-order (drawn on top of it)."""
    w = _user32.GetTopWindow(None)
    while w:
        if w == hwnd:
            return True
        if w == other:
            return False
        w = _user32.GetWindow(w, 2)  # GW_HWNDNEXT
    return False


def _give_focus(hwnd) -> bool:
    """SetForegroundWindow from a background process, sharing input with the current foreground thread."""
    fg = _user32.GetForegroundWindow()
    me = _kernel32.GetCurrentThreadId()
    fg_thread = _user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = bool(fg_thread) and fg_thread != me and _user32.AttachThreadInput(me, fg_thread, True)
    try:
        _user32.BringWindowToTop(hwnd)
        _user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            _user32.AttachThreadInput(me, fg_thread, False)
    return _user32.GetForegroundWindow() == hwnd


class KeepFocus:
    """`with KeepFocus(pids_of_gale): start the gale.exe command; watch(seconds)`."""

    def __init__(self, gale_pids: set[int]):
        self.enabled = sys.platform == "win32"
        self.pids = set(gale_pids)
        self.user_window = None
        self.minimized: dict = {}

    def __enter__(self) -> "KeepFocus":
        if not self.enabled:
            return self
        fg = _user32.GetForegroundWindow()
        if fg and _pid_of(fg) not in self.pids:
            self.user_window = fg
            self.minimized = {h: bool(_user32.IsIconic(h)) for h in _top_windows_of(self.pids)}
        return self

    def __exit__(self, *exc) -> None:
        return None

    def watch(self, seconds: float, refresh_pids=None) -> int:
        """Waits `seconds`, undoing what Gale does to its window while it handles the command: un-minimizing itself,
        coming on top of the user's window, or taking the focus. Returns how many corrections it made."""
        if not self.enabled or not self.user_window:
            time.sleep(seconds)
            return 0
        _user32.GetTopWindow.restype = wintypes.HWND
        _user32.GetTopWindow.argtypes = [wintypes.HWND]
        corrections = 0
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(0.05)
            if not _user32.IsWindow(self.user_window):
                return corrections
            if refresh_pids is not None and not self.pids:
                self.pids = set(refresh_pids())
            fg = _user32.GetForegroundWindow()
            if fg and fg != self.user_window and _pid_of(fg) not in self.pids:
                return corrections  # the user moved to another window themselves: leave everything as it is
            changed = False
            for hwnd in _top_windows_of(self.pids):
                was_minimized = self.minimized.get(hwnd, True)  # new window (Gale was closed): keep it minimized
                if was_minimized and not _user32.IsIconic(hwnd):
                    _user32.ShowWindow(hwnd, SW_SHOWMINNOACTIVE)
                    changed = True
                elif not was_minimized and (fg == hwnd or _is_above(hwnd, self.user_window)):
                    _user32.SetWindowPos(hwnd, self.user_window, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
                    changed = True
            if fg and _pid_of(fg) in self.pids:
                _give_focus(self.user_window)
                changed = True
            corrections += changed
        return corrections
