"""Top-level window helpers and window tools (minimize, maximize, snap, switch).

Every window tool checks that Windows did it before saying so: a switch is done when the window is in
front, a minimize when it is minimized, and so on. When the check fails the reply says so.
"""

from __future__ import annotations

import ctypes
import difflib
import time
from dataclasses import dataclass
from typing import Callable

import psutil
import win32api
import win32con
import win32gui
import win32process

from .registry import ToolError, current_call, tool

user32 = ctypes.windll.user32

# Windows that belong to the shell or to Atlas itself are never targets.
# The assistant's own windows (the notch, where cards are answered; Settings; the Office): the dev build and the
# installed Atlas.exe. A model must never click, type or press keys in them, nor treat them as an app to use.
OWN_PROCS = {"buddy-island.exe", "atlas.exe"}
IGNORED_PROCS = {"textinputhost.exe", "shellexperiencehost.exe", "searchhost.exe", "startmenuexperiencehost.exe",
                 "applicationframehost.exe", "lockapp.exe", "systemsettings.exe"} | OWN_PROCS
# Store apps' windows: skipped above for app names, but real windows to open, read and click in.
STORE_FRAMES = {"applicationframehost.exe", "systemsettings.exe"}


@dataclass
class Win:
    hwnd: int
    title: str
    pid: int
    proc: str  # lower-case exe name

    @property
    def label(self) -> str:
        """The program's name. Replies use this, not the title: web pages choose their own titles."""
        return self.proc.removesuffix(".exe").title()

    def as_dict(self) -> dict:
        return {"title": self.title, "app": self.proc.removesuffix(".exe")}


def _is_app_window(hwnd: int) -> bool:
    if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowText(hwnd):
        return False
    if win32gui.GetWindow(hwnd, win32con.GW_OWNER):
        return False
    ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    if ex & win32con.WS_EX_TOOLWINDOW:
        return False
    # Skip cloaked (hidden UWP / other-desktop) windows.
    cloaked = ctypes.c_int(0)
    ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
    return cloaked.value == 0


def list_windows(frames: bool = False) -> list[Win]:
    """The app windows, front to back. frames=True also lists Store apps (Calculator, Settings), whose
    windows belong to ApplicationFrameHost and are known only by their title."""
    out: list[Win] = []
    keep = STORE_FRAMES if frames else set()

    def cb(hwnd, _):
        if _is_app_window(hwnd):
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            try:
                name = psutil.Process(pid).name().lower()
            except psutil.Error:
                name = "?"
            if name not in IGNORED_PROCS or name in keep:
                out.append(Win(hwnd, win32gui.GetWindowText(hwnd), pid, name))
        return True

    win32gui.EnumWindows(cb, None)
    return out


def match_windows(query: str, windows: list[Win] | None = None) -> list[Win]:
    """Windows whose process or title matches the query (best matches first)."""
    q = query.lower().strip().removesuffix(".exe")
    windows = windows if windows is not None else list_windows()
    scored: list[tuple[float, Win]] = []
    for w in windows:
        proc = w.proc.removesuffix(".exe")
        title = w.title.lower()
        if q == proc:
            s = 1.0
        elif len(q) >= 3 and (proc.startswith(q) or q in proc.split()):
            s = 0.9
        elif len(q) >= 3 and q in title:
            s = 0.75
        else:
            s = max(difflib.SequenceMatcher(None, q, proc).ratio(), difflib.SequenceMatcher(None, q, title).ratio() * 0.8)
            if s < 0.72:
                continue
        scored.append((s, w))
    scored.sort(key=lambda t: -t[0])
    if not scored:
        return []
    best = scored[0][0]
    return [w for s, w in scored if s >= best - 0.05]


def force_foreground(hwnd: int) -> None:
    """SetForegroundWindow is refused from background processes; an Alt tap unlocks it."""
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
    try:
        win32gui.SetForegroundWindow(hwnd)
    finally:
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)


def foreground_window() -> Win | None:
    hwnd = win32gui.GetForegroundWindow()
    if not hwnd:
        return None
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    try:
        name = psutil.Process(pid).name().lower()
    except psutil.Error:
        name = "?"
    return Win(hwnd, win32gui.GetWindowText(hwnd), pid, name)


def _target(app: str | None) -> Win:
    if app:
        wins = match_windows(app)
        if not wins:
            raise ToolError(f"no open window matches '{app}'")
        return wins[0]
    w = foreground_window()
    if w is None:
        raise ToolError("no active window")
    return w


# --- checking what Windows did ------------------------------------------------------------------
def wait_for(check: Callable[[], object], timeout: float, step: float = 0.15):
    """Polls check() until it returns something true, or the time is up (then its last answer).
    A Stop ends the wait: the request is over, so nothing it would say matters."""
    call = current_call.get()
    end = time.monotonic() + timeout
    while True:
        got = check()
        if got or time.monotonic() >= end:
            return got
        if call is not None and call.stopped:
            raise ToolError("stopped")
        time.sleep(step)


def _root(hwnd: int) -> int:
    try:
        return user32.GetAncestor(hwnd, 3) or hwnd  # GA_ROOTOWNER: a dialog counts as its window
    except Exception:
        return hwnd


def in_front(hwnd: int) -> bool:
    """True when this window (or a dialog it owns) is the foreground window."""
    fg = win32gui.GetForegroundWindow()
    return bool(fg) and (fg == hwnd or _root(fg) == hwnd)


def front_window() -> Win | None:
    """The window the user is looking at: the foreground one when it's an app's, else the top app window
    that isn't minimized. Atlas's own notch and the shell are skipped, so a typed request still means
    the app behind them."""
    fg = foreground_window()
    if fg is not None and (fg.proc not in IGNORED_PROCS or fg.proc in STORE_FRAMES) and _is_app_window(fg.hwnd):
        return fg  # a Store app (Calculator, Settings) in front counts too
    for w in list_windows(frames=True):
        if not win32gui.IsIconic(w.hwnd):
            return w
    return None


def bring_to_front(w: Win, timeout: float = 1.5) -> bool:
    """Puts a window in front and says whether Windows really did."""
    force_foreground(w.hwnd)
    return bool(wait_for(lambda: in_front(w.hwnd), timeout))


@tool("switch_window", "Bring an open window to the front.",
      {"app": {"type": "string", "description": "App or window title, e.g. 'chrome', 'notepad'"}}, ["app"])
def switch_window(app: str) -> str:
    w = _target(app)
    if not bring_to_front(w):
        raise ToolError(f"I tried, but Windows kept another window in front of {w.label}")
    return f"Switched to {w.label}"


@tool("minimize_window", "Minimize a window (the active one if no app is given).",
      {"app": {"type": "string"}})
def minimize_window(app: str | None = None) -> str:
    w = _target(app)
    win32gui.ShowWindow(w.hwnd, win32con.SW_MINIMIZE)
    if not wait_for(lambda: win32gui.IsIconic(w.hwnd), 1.0):
        raise ToolError(f"{w.label} didn't minimize")
    return f"Minimized {w.label}"


@tool("maximize_window", "Maximize a window (the active one if no app is given).",
      {"app": {"type": "string"}})
def maximize_window(app: str | None = None) -> str:
    w = _target(app)
    win32gui.ShowWindow(w.hwnd, win32con.SW_MAXIMIZE)
    force_foreground(w.hwnd)
    if not wait_for(lambda: user32.IsZoomed(w.hwnd), 1.0):
        raise ToolError(f"{w.label} didn't maximize")
    return f"Maximized {w.label}"


SNAP_SLACK = 40  # px: window frames have invisible borders, and some apps keep a minimum size


@tool("snap_window", "Snap a window to the left or right half of the screen.",
      {"side": {"type": "string", "enum": ["left", "right"]}, "app": {"type": "string"}}, ["side"])
def snap_window(side: str, app: str | None = None) -> str:
    w = _target(app)
    mon = win32api.MonitorFromWindow(w.hwnd, win32con.MONITOR_DEFAULTTONEAREST)
    left, top, right, bottom = win32api.GetMonitorInfo(mon)["Work"]
    half = (right - left) // 2
    x = left if side == "left" else left + half
    win32gui.ShowWindow(w.hwnd, win32con.SW_RESTORE)
    win32gui.SetWindowPos(w.hwnd, 0, x, top, half, bottom - top, win32con.SWP_NOZORDER)
    force_foreground(w.hwnd)

    def placed() -> bool:
        l, t, _, _ = win32gui.GetWindowRect(w.hwnd)
        return abs(l - x) <= SNAP_SLACK and abs(t - top) <= SNAP_SLACK

    if not wait_for(placed, 1.0):
        raise ToolError(f"{w.label} didn't move to the {side}")
    return f"Snapped {w.label} to the {side}"
