"""The laptop screen, live on the phone ("Phone is viewing your screen").

Two routes, built by make_router() so they can sit behind any login:

  GET /status    {"monitors", "monitor", "allow_input", "locked", "viewers"}
  WS  /stream    the live picture, and taps from the phone when the owner allows them

Mounting
--------
Only the phone gateway (gateway.py) mounts it, under its signed-in phone session (the
__Host-buddy cookie, from this site's own pages):

    screenshare.mount(app, _screen_viewer, _screen_signed_in)   # /api/screen/status and /api/screen/stream

make_router takes an authorizer: a function (sync or async) that takes the Request or WebSocket
and returns a short label for the viewer (the phone's name), or None to refuse. The optional
second function is asked every second while a stream runs; when it says False (the phone was
signed out, or its session ended) the stream closes with 4401. The core itself never mounts
these routes. Every mount shares one viewer list (`hub`), so the notch indicator counts every viewer.

The stream (WebSocket)
----------------------
Server -> phone, text (JSON):
  {"type": "hello", "monitors": [...], "monitor": i, "allow_input": b, "locked": b, "format": "jpeg"}
  {"type": "layout", "monitors": [...], "monitor": i}           after a monitor change
  {"type": "state", "allow_input": b, "locked": b, "fps": n, "quality": n}   when something changes
  {"type": "input.result", "id": x, "ok": b, "error": "..."}    answer to every input message
  {"type": "pong"}
Server -> phone, binary: one picture per message. A 9-byte header, then the JPEG (or WebP):
  uint32 seq, uint16 width, uint16 height, uint8 format (0 jpeg, 1 webp), all big-endian.
Phone -> server, text (JSON):
  {"type": "ack", "seq": n}          after the picture is on screen. Pacing depends on these.
  {"type": "ping"}                   every few seconds; a phone silent for STALE_SECONDS is dropped.
  {"type": "config", "width": 720, "format": "jpeg"|"webp"}
  {"type": "monitor", "index": i}
  {"type": "input", "id": x, "action": "tap"|"double_tap"|"long_press", "x": 0..1, "y": 0..1}
  {"type": "input", "id": x, "action": "scroll", "x": 0..1, "y": 0..1, "dy": notches, "dx": notches}
  {"type": "input", "id": x, "action": "text", "text": "..."}
  {"type": "input", "id": x, "action": "key", "key": "enter"|"backspace"|"back"|"esc"|"win"|...}
x and y are fractions of the picture (0,0 top left), so they don't depend on the picture's size,
the phone's zoom, or the laptop's display scaling.

Pacing: at most WINDOW pictures are on their way at once; the next one waits for an ack. The
time from sending a picture to its ack sets the level (LEVELS: 8 fps at quality 75 down to
2 fps at quality 35). A picture that is the same as the last one isn't sent.

Safety: input is refused unless the owner turned on "Allow tapping and scrolling from the
phone" (setting screen.allow_input, off by default, only in the laptop's Settings) and while
the laptop is locked or on a secure desktop. Input only arrives on a viewing stream, so the
notch always shows "Phone is viewing your screen" while it can happen. Closing the stream, a
phone that goes quiet, or Stop in the notch ends it.

For developers: BUDDY_SCREEN_FAKE=1 swaps in a drawn test screen, an input layer that only
records (and draws a dot where it would have tapped) and an unlocked laptop, so the stream can
be tried without showing or touching the real desktop.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import ctypes
import hashlib
import inspect
import io
import json
import logging
import math
import os
import struct
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

from fastapi import APIRouter, HTTPException, Request, WebSocket
from starlette.requests import HTTPConnection
from starlette.websockets import WebSocketState

from . import db
from .bus import bus

log = logging.getLogger("buddy.screenshare")

ALLOW_INPUT_KEY = "screen.allow_input"

# (frames per second, JPEG quality), best first. A phone that keeps up climbs; one that lags drops.
LEVELS: tuple[tuple[int, int], ...] = ((8, 75), (6, 70), (5, 62), (4, 55), (3, 50), (2, 45), (2, 35))
START_LEVEL = 2
WINDOW = 2                 # pictures on their way at once
CHANGE_EVERY = 1.0         # seconds between level changes
CLIMB_AFTER = 2.0          # seconds of easy acks before going up a level
STALE_SECONDS = 15.0       # nothing heard from the phone for this long: it's gone
STALL_SECONDS = 10.0       # a picture unacked for this long: the phone is gone or frozen
SEND_TIMEOUT = 10.0
DEFAULT_WIDTH = 720
# The phone asks for as many pixels as it shows at its zoom; frame_size never goes past the monitor's own.
MIN_WIDTH, MAX_WIDTH = 480, 3840
MAX_VIEWERS = 3
MAX_TEXT = 500
INPUT_PER_SECOND = 25
FORMATS = {"jpeg": 0, "webp": 1}

REFUSE_OFF = "Tapping from the phone is off. Turn on “Allow tapping and scrolling from the phone” in Atlas Settings > Phone on the laptop."
REFUSE_LOCKED = "The laptop is locked, so taps from the phone are off until it's unlocked."


class InputRefused(Exception):
    """Input the phone may not send now (switch off, laptop locked, bad point)."""


# ---------------------------------------------------------------- geometry

@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    width: int
    height: int

    def as_dict(self) -> dict[str, int]:
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}


@dataclass(frozen=True)
class Point:
    """A spot on the laptop: x, y in real screen pixels; ax, ay as SendInput wants them (0..65535 over
    the whole desktop)."""
    x: int
    y: int
    ax: int
    ay: int


def frame_to_screen(fx: float, fy: float, mon: Rect) -> tuple[int, int]:
    """A point on the phone's picture (fractions, 0 to 1) to a screen pixel on that monitor."""
    try:
        fx, fy = float(fx), float(fy)
    except (TypeError, ValueError):
        raise InputRefused("That point isn't on the screen") from None
    if not (math.isfinite(fx) and math.isfinite(fy)) or not (-0.01 <= fx <= 1.01 and -0.01 <= fy <= 1.01):
        raise InputRefused("That point isn't on the screen")
    fx, fy = min(max(fx, 0.0), 1.0), min(max(fy, 0.0), 1.0)
    x = mon.left + min(mon.width - 1, int(fx * mon.width))
    y = mon.top + min(mon.height - 1, int(fy * mon.height))
    return x, y


def screen_to_absolute(x: int, y: int, desk: Rect) -> tuple[int, int]:
    """A screen pixel to SendInput's absolute coordinates over the whole (virtual) desktop."""
    ax = round((x - desk.left) * 65535 / max(1, desk.width - 1))
    ay = round((y - desk.top) * 65535 / max(1, desk.height - 1))
    return min(max(ax, 0), 65535), min(max(ay, 0), 65535)


def point_on(fx: float, fy: float, mon: Rect, desk: Rect) -> Point:
    x, y = frame_to_screen(fx, fy, mon)
    return Point(x, y, *screen_to_absolute(x, y, desk))


def frame_size(mon: Rect, width: int) -> tuple[int, int]:
    """The picture's size: `width` wide (never wider than the monitor), the monitor's shape."""
    w = max(16, min(int(width), mon.width))
    h = max(16, round(mon.height * w / mon.width))
    return w, h


def bounding(monitors: list[Rect]) -> Rect:
    left = min(m.left for m in monitors)
    top = min(m.top for m in monitors)
    right = max(m.left + m.width for m in monitors)
    bottom = max(m.top + m.height for m in monitors)
    return Rect(left, top, right - left, bottom - top)


def primary_index(monitors: list[Rect]) -> int:
    """Windows puts the primary monitor's top left corner at (0, 0)."""
    for i, m in enumerate(monitors):
        if m.left == 0 and m.top == 0:
            return i
    return 0


def describe(monitors: list[Rect]) -> list[dict[str, Any]]:
    prim = primary_index(monitors)
    return [{"index": i, **m.as_dict(), "primary": i == prim,
             "label": f"Screen {i + 1}" + (" (main)" if i == prim and len(monitors) > 1 else "")}
            for i, m in enumerate(monitors)]


# ---------------------------------------------------------------- pacing

class Pacer:
    """How often to send, and at what quality, from how fast the phone acks what it got.

    Pure arithmetic on the times it is given, so tests can drive it without a clock."""

    def __init__(self, now: float, level: int = START_LEVEL) -> None:
        self.level = level
        self.inflight: dict[int, float] = {}
        self.next_at = now
        self.rtt: float | None = None
        self.seq = 0
        self.last_change = now
        self.easy_since: float | None = None

    @property
    def fps(self) -> int:
        return LEVELS[self.level][0]

    @property
    def quality(self) -> int:
        return LEVELS[self.level][1]

    @property
    def interval(self) -> float:
        return 1.0 / self.fps

    def wait(self, now: float) -> float | None:
        """Seconds until the next picture may go; None while WINDOW pictures await their ack."""
        if len(self.inflight) >= WINDOW:
            return None
        return max(0.0, self.next_at - now)

    def sent(self, now: float) -> int:
        self.seq += 1
        self.inflight[self.seq] = now
        self.next_at = now + self.interval
        return self.seq

    def skipped(self, now: float) -> None:
        """The screen hadn't changed: nothing sent; look again after one interval."""
        self.next_at = now + self.interval

    def acked(self, seq: Any, now: float) -> None:
        try:
            seq = int(seq)
        except (TypeError, ValueError):
            return
        sent_at = self.inflight.pop(seq, None)
        # Pictures arrive in order, so an ack also settles any older one whose ack went missing.
        for older in [s for s in self.inflight if s < seq]:
            self.inflight.pop(older, None)
        if sent_at is None:
            return
        sample = max(0.0, now - sent_at)
        self.rtt = sample if self.rtt is None else self.rtt * 0.6 + sample * 0.4
        self._adapt(now)

    def _adapt(self, now: float) -> None:
        if self.rtt is None or now - self.last_change < CHANGE_EVERY:
            return
        if self.rtt > self.interval * 1.5:
            # The phone takes longer to get and show a picture than the time between pictures.
            self.easy_since = None
            if self.level < len(LEVELS) - 1:
                self.level += 1
                self.last_change = now
        elif self.rtt < self.interval * 0.6:
            self.easy_since = self.easy_since if self.easy_since is not None else now
            if now - self.easy_since >= CLIMB_AFTER and self.level > 0:
                self.level -= 1
                self.last_change = now
                self.easy_since = None
        else:
            self.easy_since = None

    def stalled(self, now: float, limit: float = STALL_SECONDS) -> bool:
        return bool(self.inflight) and now - min(self.inflight.values()) > limit


# ---------------------------------------------------------------- what is on screen (sources)

class Source(Protocol):
    def monitors(self) -> list[Rect]: ...
    def grab(self, mon: Rect) -> Any: ...  # a PIL RGB image of that monitor
    def close(self) -> None: ...


class MssSource:
    """The real screen through mss. Lives on one worker thread (mss keeps per-thread handles)."""

    def __init__(self) -> None:
        self._mss = None
        self._layout_at = 0.0
        self._layout: list[Rect] = []

    def _shot(self):
        if self._mss is None:
            import mss

            self._mss = mss.mss()  # also makes the process per-monitor DPI aware: real pixels
        return self._mss

    def monitors(self) -> list[Rect]:
        # mss reads the layout once; a fresh instance every few seconds notices a plugged-in monitor.
        if not self._layout or time.monotonic() - self._layout_at > 5:
            self.close()
            mons = self._shot().monitors[1:]
            self._layout = [Rect(m["left"], m["top"], m["width"], m["height"]) for m in mons]
            self._layout_at = time.monotonic()
        return self._layout

    def grab(self, mon: Rect):
        from PIL import Image

        try:
            shot = self._shot().grab(mon.as_dict())
        except Exception:
            self.close()  # a lock screen or a display change breaks the handles: start over next time
            raise
        return Image.frombuffer("RGB", shot.size, bytes(shot.bgra), "raw", "BGRX", 0, 1)

    def close(self) -> None:
        if self._mss is not None:
            try:
                self._mss.close()
            except Exception:
                pass
            self._mss = None


@dataclass
class FakeScreen:
    """A drawn desktop for trying the stream without the real one (BUDDY_SCREEN_FAKE=1, tests)."""
    layout: list[Rect] = field(default_factory=lambda: [Rect(0, 0, 1920, 1080), Rect(-1280, 56, 1280, 1024)])
    marks: list[tuple[str, int, int, float]] = field(default_factory=list)  # (action, x, y, when)
    log: list[dict[str, Any]] = field(default_factory=list)
    locked: bool = False
    frames: int = 0
    static: bool = False

    def monitors(self) -> list[Rect]:
        return self.layout

    def grab(self, mon: Rect):
        from PIL import Image, ImageDraw

        self.frames += 1
        img = Image.new("RGB", (mon.width, mon.height), (24, 32, 58))
        d = ImageDraw.Draw(img)
        for gx in range(0, mon.width, 120):
            d.line([(gx, 0), (gx, mon.height)], fill=(40, 52, 88))
        for gy in range(0, mon.height, 120):
            d.line([(0, gy), (mon.width, gy)], fill=(40, 52, 88))
        # A "window" with a title bar, some text and buttons.
        wx, wy, ww, wh = mon.width // 8, mon.height // 7, mon.width * 3 // 4, mon.height * 4 // 7
        d.rectangle([wx, wy, wx + ww, wy + wh], fill=(245, 246, 250))
        d.rectangle([wx, wy, wx + ww, wy + 44], fill=(214, 219, 232))
        name = "Atlas test screen" + ("" if mon.left == 0 and mon.top == 0 else " (second monitor)")
        d.text((wx + 16, wy + 14), name, fill=(20, 20, 30))
        clock = "static" if self.static else time.strftime("%H:%M:%S")
        d.text((wx + 24, wy + 70), f"Live picture  {clock}", fill=(30, 30, 40))
        d.text((wx + 24, wy + 100), f"Monitor at ({mon.left}, {mon.top}), {mon.width} x {mon.height}", fill=(70, 70, 80))
        for i, label in enumerate(("Save", "Open", "Cancel")):
            bx = wx + 24 + i * 140
            d.rounded_rectangle([bx, wy + wh - 70, bx + 120, wy + wh - 28], radius=8, fill=(75, 94, 232))
            d.text((bx + 40, wy + wh - 56), label, fill=(255, 255, 255))
        # A taskbar.
        d.rectangle([0, mon.height - 48, mon.width, mon.height], fill=(12, 14, 24))
        d.rectangle([mon.width // 2 - 20, mon.height - 40, mon.width // 2 + 20, mon.height - 8], fill=(90, 120, 255))
        # Where the fake input would have tapped (only marks on this monitor).
        now = time.time()
        for action, x, y, at in self.marks[-12:]:
            if not (mon.left <= x < mon.left + mon.width and mon.top <= y < mon.top + mon.height):
                continue
            px, py = x - mon.left, y - mon.top
            age = now - at
            r = 14 if action == "tap" else 22
            color = {"tap": (255, 69, 58), "double_tap": (255, 159, 10), "long_press": (48, 209, 88),
                     "scroll": (100, 210, 255)}.get(action, (255, 255, 255))
            d.ellipse([px - r, py - r, px + r, py + r], outline=color, width=4 if age < 3 else 2)
            d.text((px + r + 4, py - 6), action, fill=color)
        return img

    def close(self) -> None:
        pass

    # --- the input side: records, never touches the real desktop
    def click(self, pt: Point, button: str, count: int) -> None:
        action = "long_press" if button == "right" else "double_tap" if count == 2 else "tap"
        self.marks.append((action, pt.x, pt.y, time.time()))
        self.log.append({"action": action, "x": pt.x, "y": pt.y, "ax": pt.ax, "ay": pt.ay})

    def scroll(self, pt: Point, dy: float, dx: float) -> None:
        self.marks.append(("scroll", pt.x, pt.y, time.time()))
        self.log.append({"action": "scroll", "x": pt.x, "y": pt.y, "dy": dy, "dx": dx})

    def text(self, s: str) -> None:
        self.log.append({"action": "text", "text": s})

    def key(self, name: str) -> None:
        self.log.append({"action": "key", "key": name})


# ---------------------------------------------------------------- input (the real one)

class InputDriver(Protocol):
    def click(self, pt: Point, button: str, count: int) -> None: ...
    def scroll(self, pt: Point, dy: float, dx: float) -> None: ...
    def text(self, s: str) -> None: ...
    def key(self, name: str) -> None: ...


ULONG_PTR = ctypes.c_size_t


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.LONG),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


_MOVE, _LDOWN, _LUP, _RDOWN, _RUP = 0x0001, 0x0002, 0x0004, 0x0008, 0x0010
_WHEEL, _HWHEEL, _VIRTUALDESK, _ABSOLUTE = 0x0800, 0x1000, 0x4000, 0x8000
_KEYUP, _UNICODE, _EXTENDED = 0x0002, 0x0004, 0x0001

# Keys the phone may press. "back" is the browser's and File Explorer's Back (Alt+Left).
KEYS: dict[str, tuple[int, ...]] = {
    "enter": (0x0D,), "backspace": (0x08,), "esc": (0x1B,), "tab": (0x09,), "space": (0x20,),
    "delete": (0x2E,), "win": (0x5B,), "back": (0x12, 0x25),
    "up": (0x26,), "down": (0x28,), "left": (0x25,), "right": (0x27,),
    "home": (0x24,), "end": (0x23,), "pageup": (0x21,), "pagedown": (0x22,),
}
_EXTENDED_VK = {0x2E, 0x5B, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22}


class WinInput:
    """Clicks, wheel and keys through SendInput, at absolute points on the whole desktop."""

    def _send(self, *inputs: _INPUT) -> None:
        arr = (_INPUT * len(inputs))(*inputs)
        ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(_INPUT))

    @staticmethod
    def _mouse(flags: int, pt: Point | None = None, data: int = 0) -> _INPUT:
        inp = _INPUT(type=0)
        if pt is not None:
            inp.mi = _MOUSEINPUT(pt.ax, pt.ay, data, flags | _ABSOLUTE | _VIRTUALDESK, 0, 0)
        else:
            inp.mi = _MOUSEINPUT(0, 0, data, flags, 0, 0)
        return inp

    @staticmethod
    def _keyb(vk: int, up: bool) -> _INPUT:
        inp = _INPUT(type=1)
        flags = (_KEYUP if up else 0) | (_EXTENDED if vk in _EXTENDED_VK else 0)
        inp.ki = _KEYBDINPUT(vk, 0, flags, 0, 0)
        return inp

    def click(self, pt: Point, button: str, count: int) -> None:
        down, up = (_RDOWN, _RUP) if button == "right" else (_LDOWN, _LUP)
        self._send(self._mouse(_MOVE, pt))
        for i in range(count):
            self._send(self._mouse(down, pt), self._mouse(up, pt))
            if i + 1 < count:
                time.sleep(0.05)

    def scroll(self, pt: Point, dy: float, dx: float) -> None:
        self._send(self._mouse(_MOVE, pt))
        if dy:
            self._send(self._mouse(_WHEEL, None, int(round(dy * 120))))
        if dx:
            self._send(self._mouse(_HWHEEL, None, int(round(dx * 120))))

    def text(self, s: str) -> None:
        raw = s.replace("\r\n", "\n").encode("utf-16-le")
        units = [int.from_bytes(raw[i:i + 2], "little") for i in range(0, len(raw), 2)]
        for u in units:
            if u == 0x0A:  # a new line is Enter
                self.key("enter")
                continue
            down, up = _INPUT(type=1), _INPUT(type=1)
            down.ki = _KEYBDINPUT(0, u, _UNICODE, 0, 0)
            up.ki = _KEYBDINPUT(0, u, _UNICODE | _KEYUP, 0, 0)
            self._send(down, up)
            time.sleep(0.004)

    def key(self, name: str) -> None:
        vks = KEYS[name]
        self._send(*[self._keyb(vk, False) for vk in vks], *[self._keyb(vk, True) for vk in reversed(vks)])


def _real_locked() -> bool:
    try:
        from .tools.screen import screen_locked

        return screen_locked()
    except Exception:
        log.exception("couldn't tell whether the laptop is locked; treating it as locked")
        return True


@dataclass
class Layer:
    """What the stream reads and drives. Swapped by configure() in tests and BUDDY_SCREEN_FAKE=1."""
    source: Callable[[], Source]
    input: InputDriver
    locked: Callable[[], bool]


def _default_layer() -> Layer:
    if os.environ.get("BUDDY_SCREEN_FAKE") == "1":
        fake = FakeScreen()
        return Layer(source=lambda: fake, input=fake, locked=lambda: fake.locked)
    return Layer(source=MssSource, input=WinInput(), locked=_real_locked)


LAYER = _default_layer()


def configure(*, source: Callable[[], Source] | None = None, input: InputDriver | None = None,
              locked: Callable[[], bool] | None = None) -> Layer:
    """Replace parts of the layer (tests). Returns the previous one."""
    global LAYER
    old = LAYER
    LAYER = Layer(source=source or old.source, input=input or old.input, locked=locked or old.locked)
    return old


def input_allowed() -> bool:
    return bool(db.get_setting(ALLOW_INPUT_KEY))


def refusal(locked: bool | None = None) -> str | None:
    """Why the phone may not tap now, or None when it may."""
    if not input_allowed():
        return REFUSE_OFF
    if LAYER.locked() if locked is None else locked:
        return REFUSE_LOCKED
    return None


def run_input(msg: dict[str, Any], mon: Rect, desk: Rect, driver: InputDriver | None = None) -> str:
    """Check and carry out one input message. Raises InputRefused. Blocking: call it off the event loop."""
    reason = refusal()
    if reason:
        raise InputRefused(reason)
    driver = driver or LAYER.input
    action = str(msg.get("action") or "")
    if action in ("tap", "double_tap", "long_press"):
        pt = point_on(msg.get("x"), msg.get("y"), mon, desk)
        driver.click(pt, "right" if action == "long_press" else "left", 2 if action == "double_tap" else 1)
        return action
    if action == "scroll":
        pt = point_on(msg.get("x", 0.5), msg.get("y", 0.5), mon, desk)
        try:
            dy, dx = float(msg.get("dy") or 0), float(msg.get("dx") or 0)
        except (TypeError, ValueError):
            raise InputRefused("That scroll isn't a number") from None
        if not (math.isfinite(dy) and math.isfinite(dx)):
            raise InputRefused("That scroll isn't a number")
        dy, dx = max(-15.0, min(15.0, dy)), max(-15.0, min(15.0, dx))
        if dy or dx:
            driver.scroll(pt, dy, dx)
        return action
    if action == "text":
        text = str(msg.get("text") or "")
        if not text:
            return action
        if len(text) > MAX_TEXT:
            raise InputRefused(f"That's too much text at once ({MAX_TEXT} characters at most)")
        driver.text(text)
        return action
    if action == "key":
        key = str(msg.get("key") or "").lower()
        if key not in KEYS:
            raise InputRefused("The phone can't press that key")
        driver.key(key)
        return action
    raise InputRefused("Unknown input")


# ---------------------------------------------------------------- capture + encode (worker thread)

class Capturer:
    """Grabs, shrinks and encodes pictures on its own thread. Same picture as last time: None."""

    def __init__(self, source: Source) -> None:
        self.source = source
        self.last_sig: bytes | None = None

    def layout(self) -> list[Rect]:
        mons = list(self.source.monitors())
        if not mons:
            raise RuntimeError("no monitor found")
        return mons

    def frame(self, mon: Rect, width: int, quality: int, fmt: str) -> tuple[bytes, int, int] | None:
        from PIL import Image

        img = self.source.grab(mon)
        w, h = frame_size(mon, width)
        if img.size != (w, h):
            img = img.resize((w, h), Image.Resampling.BILINEAR)
        sig = hashlib.blake2b(img.tobytes(), digest_size=16).digest()
        if sig == self.last_sig:
            return None
        buf = io.BytesIO()
        if fmt == "webp":
            img.save(buf, "WEBP", quality=quality, method=0)
        else:
            img.save(buf, "JPEG", quality=quality, optimize=False, progressive=False)
        self.last_sig = sig
        return buf.getvalue(), w, h

    def forget(self) -> None:
        self.last_sig = None


def frame_header(seq: int, w: int, h: int, fmt: str) -> bytes:
    return struct.pack(">IHHB", seq & 0xFFFFFFFF, w, h, FORMATS.get(fmt, 0))


# ---------------------------------------------------------------- viewers (the notch indicator)

@dataclass
class Viewer:
    id: str
    who: str
    since: float
    ws: Any = None
    inputs: int = 0


class Hub:
    """Everyone viewing the screen now. Every join and leave tells the notch (screen.viewing)."""

    def __init__(self) -> None:
        self.viewers: dict[str, Viewer] = {}
        self._tasks: set[asyncio.Task] = set()

    def state(self) -> dict[str, Any]:
        vs = list(self.viewers.values())
        return {"viewers": len(vs), "who": [v.who for v in vs], "since": min((v.since for v in vs), default=None),
                "allow_input": input_allowed()}

    async def join(self, who: str, ws: Any = None) -> Viewer:
        v = Viewer(uuid.uuid4().hex[:10], who, time.time(), ws)
        self.viewers[v.id] = v
        log.info("screen viewing started by %s (%d viewing)", who, len(self.viewers))
        await bus.emit("screen.viewing", self.state())
        return v

    def leave_soon(self, v: Viewer | None) -> None:
        """leave() that can't be cut short: the viewer is gone from the list at once (the notch
        indicator must never stay on for a phone that left), and the news goes out on its own task."""
        if v is None or self.viewers.pop(v.id, None) is None:
            return
        task = asyncio.get_running_loop().create_task(self._ended(v))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def leave(self, v: Viewer) -> None:
        if self.viewers.pop(v.id, None) is None:
            return
        await self._ended(v)

    async def _ended(self, v: Viewer) -> None:
        seconds = round(time.time() - v.since)
        log.info("screen viewing ended for %s after %ss, %d inputs", v.who, seconds, v.inputs)
        try:
            db.action_log("screen_view", {"who": v.who, "seconds": seconds, "inputs": v.inputs}, "info",
                          f"Phone viewed the screen for {_duration(seconds)}"
                          + (f", {v.inputs} taps or keys" if v.inputs else ""), True, "phone")
        except Exception:
            log.exception("couldn't log the screen view")
        await bus.emit("screen.viewing", self.state())

    async def stop_all(self) -> int:
        """Stop in the notch: every viewer's stream closes."""
        n = 0
        for v in list(self.viewers.values()):
            n += 1
            if v.ws is not None:
                try:
                    await v.ws.close(code=4000, reason="Stopped on the laptop")
                except Exception:
                    pass
            await self.leave(v)
        return n


def _duration(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min"


hub = Hub()


# ---------------------------------------------------------------- the routes

Authorizer = Callable[[HTTPConnection], "str | None | Awaitable[str | None]"]


StillOk = Callable[[HTTPConnection], "bool | Awaitable[bool]"]


async def _still(still_ok: StillOk | None, conn: HTTPConnection) -> bool:
    if still_ok is None:
        return True
    try:
        got = still_ok(conn)
        if inspect.isawaitable(got):
            got = await got
    except Exception:
        log.exception("screen share session check failed")
        return False
    return bool(got)


async def _who(authorize: Authorizer, conn: HTTPConnection) -> str | None:
    try:
        got = authorize(conn)
        if inspect.isawaitable(got):
            got = await got
    except Exception:
        log.exception("screen share login check failed")
        return None
    return str(got)[:60] if got else None


def make_router(authorize: Authorizer, still_ok: StillOk | None = None) -> APIRouter:
    """GET /status and WS /stream, behind `authorize`; a stream ends once `still_ok` says False
    (see the module docstring)."""
    r = APIRouter()

    @r.get("/status")
    async def status(request: Request) -> dict[str, Any]:
        if not await _who(authorize, request):
            raise HTTPException(401, "bad token")
        source = LAYER.source()
        try:
            mons = await asyncio.to_thread(source.monitors)
        finally:
            if isinstance(source, MssSource):
                source.close()
        locked = await asyncio.to_thread(LAYER.locked)
        return {"monitors": describe(mons), "monitor": primary_index(mons), "allow_input": input_allowed(),
                "locked": locked, "viewers": len(hub.viewers)}

    @r.websocket("/stream")
    async def stream(ws: WebSocket) -> None:
        who = await _who(authorize, ws)
        if not who:
            await ws.close(code=4401)
            return
        if len(hub.viewers) >= MAX_VIEWERS:
            await ws.close(code=4409, reason="Too many viewers")
            return
        await ws.accept()
        await Stream(ws, who, still_ok).run()

    return r


def mount(app: Any, authorize: Authorizer, still_ok: StillOk | None = None, prefix: str = "/api/screen") -> None:
    """Adds the two routes straight onto `app` (so its route list names them, unlike include_router)."""
    from fastapi.routing import APIRoute, APIWebSocketRoute

    for route in make_router(authorize, still_ok).routes:
        if isinstance(route, APIWebSocketRoute):
            app.add_api_websocket_route(prefix + route.path, route.endpoint)
        elif isinstance(route, APIRoute):
            app.add_api_route(prefix + route.path, route.endpoint, methods=sorted(route.methods))


class Stream:
    """One phone viewing the screen: a reader (acks, pings, input) and a sender (pictures)."""

    def __init__(self, ws: WebSocket, who: str, still_ok: StillOk | None = None) -> None:
        self.ws = ws
        self.who = who
        self.still_ok = still_ok
        self.signed_out = False
        self.pacer = Pacer(time.monotonic())
        self.width = DEFAULT_WIDTH
        self.fmt = "jpeg"
        self.monitors: list[Rect] = []
        self.index = 0
        self.last_heard = time.monotonic()
        self.wake = asyncio.Event()
        self.send_lock = asyncio.Lock()
        self.input_lock = asyncio.Lock()
        self.input_times: list[float] = []
        self.viewer: Viewer | None = None
        self.locked = False
        self.allowed = False
        self.closed = False

    @property
    def mon(self) -> Rect:
        return self.monitors[min(self.index, len(self.monitors) - 1)]

    @property
    def desk(self) -> Rect:
        return bounding(self.monitors)

    async def send_json(self, data: dict[str, Any]) -> None:
        async with self.send_lock:
            await asyncio.wait_for(self.ws.send_text(json.dumps(data)), SEND_TIMEOUT)

    async def send_bytes(self, data: bytes) -> None:
        async with self.send_lock:
            await asyncio.wait_for(self.ws.send_bytes(data), SEND_TIMEOUT)

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        worker = concurrent.futures.ThreadPoolExecutor(1, thread_name_prefix="screenshare")
        source = LAYER.source()
        cap = Capturer(source)
        self.viewer = await hub.join(self.who, self.ws)
        tasks: list[asyncio.Task] = []
        try:
            self.monitors = await loop.run_in_executor(worker, cap.layout)
            self.index = primary_index(self.monitors)
            self.locked = await asyncio.to_thread(LAYER.locked)
            self.allowed = input_allowed()
            await self.send_json({"type": "hello", "monitors": describe(self.monitors), "monitor": self.index,
                                  "allow_input": self.allowed, "locked": self.locked, "format": self.fmt,
                                  "fps": self.pacer.fps, "quality": self.pacer.quality})
            tasks = [asyncio.create_task(self.reader(cap)), asyncio.create_task(self.sender(loop, worker, cap))]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                if not t.cancelled() and t.exception():
                    log.info("screen stream ended: %r", t.exception())
        except Exception:
            log.exception("screen stream failed")
        finally:
            # Nothing here may be skipped by a cancel (server shutdown, a test client closing): the
            # viewer leaves the list first, without awaiting anything.
            for t in tasks:
                t.cancel()
            hub.leave_soon(self.viewer)
            worker.submit(source.close)
            worker.shutdown(wait=False)
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
                if self.ws.client_state == WebSocketState.CONNECTED:
                    await self.ws.close(code=4401 if self.signed_out else 4408 if self.closed else 1000)
            except (Exception, asyncio.CancelledError):
                pass  # the stream is over either way

    # --- phone -> laptop
    async def reader(self, cap: Capturer) -> None:
        while True:
            msg = await self.ws.receive()
            if msg.get("type") == "websocket.disconnect":
                return
            raw = msg.get("text")
            if raw is None:
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            self.last_heard = time.monotonic()
            t = data.get("type")
            if t == "ack":
                self.pacer.acked(data.get("seq"), time.monotonic())
                self.wake.set()
            elif t == "ping":
                await self.send_json({"type": "pong"})
            elif t == "config":
                try:
                    self.width = max(MIN_WIDTH, min(MAX_WIDTH, int(data.get("width") or DEFAULT_WIDTH)))
                except (TypeError, ValueError):
                    pass
                if data.get("format") in FORMATS:
                    self.fmt = data["format"]
                cap.forget()
                self.wake.set()
            elif t == "monitor":
                try:
                    i = int(data.get("index"))
                except (TypeError, ValueError):
                    continue
                if 0 <= i < len(self.monitors):
                    self.index = i
                    cap.forget()
                    await self.send_json({"type": "layout", "monitors": describe(self.monitors), "monitor": i})
                    self.wake.set()
            elif t == "input":
                await self.on_input(data)
                if self.signed_out:
                    return  # run() closes the stream with 4401

    async def on_input(self, data: dict[str, Any]) -> None:
        now = time.monotonic()
        self.input_times = [x for x in self.input_times if now - x < 1.0]
        reply: dict[str, Any] = {"type": "input.result", "id": data.get("id")}
        if len(self.input_times) >= INPUT_PER_SECOND:
            reply.update(ok=False, error="Too many taps at once")
            await self.send_json(reply)
            return
        self.input_times.append(now)
        async with self.input_lock:  # in the order they were sent
            # The session again, before every input (one database lookup): a phone signed out or removed in
            # Settings must not tap on until the sender's next check, which may be a second or more away.
            if not await _still(self.still_ok, self.ws):
                self.signed_out = True
                log.info("the phone was signed out; its input is refused and the screen stream ends")
                return
            try:
                await asyncio.to_thread(run_input, data, self.mon, self.desk)
                reply["ok"] = True
                if self.viewer:
                    self.viewer.inputs += 1
            except InputRefused as e:
                reply.update(ok=False, error=str(e))
            except Exception as e:
                log.exception("phone input failed")
                reply.update(ok=False, error=f"That didn't work: {e}")
        await self.send_json(reply)

    # --- laptop -> phone
    async def nap(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self.wake.wait(), max(0.0, seconds))
        except asyncio.TimeoutError:
            pass
        self.wake.clear()

    async def sender(self, loop: asyncio.AbstractEventLoop, worker: concurrent.futures.Executor,
                     cap: Capturer) -> None:
        checked = 0.0
        sent_level = self.pacer.level
        failures = 0
        while True:
            now = time.monotonic()
            if now - self.last_heard > STALE_SECONDS or self.pacer.stalled(now):
                self.closed = True
                log.info("phone stopped answering; ending the screen stream")
                return
            if now - checked >= 1.0:
                checked = now
                if not await _still(self.still_ok, self.ws):
                    self.signed_out = True
                    log.info("the phone was signed out; ending the screen stream")
                    return
                locked = await asyncio.to_thread(LAYER.locked)
                allowed = input_allowed()
                if (locked, allowed) != (self.locked, self.allowed) or self.pacer.level != sent_level:
                    if locked != self.locked:
                        cap.forget()
                    self.locked, self.allowed, sent_level = locked, allowed, self.pacer.level
                    await self.send_json({"type": "state", "locked": locked, "allow_input": allowed,
                                          "fps": self.pacer.fps, "quality": self.pacer.quality})
            if self.locked:
                await self.nap(1.0)
                continue
            wait = self.pacer.wait(now)
            if wait is None:
                await self.nap(0.5)
                continue
            if wait > 0:
                await self.nap(wait)
                continue
            try:
                got = await loop.run_in_executor(worker, cap.frame, self.mon, self.width, self.pacer.quality, self.fmt)
                failures = 0
            except Exception:
                failures += 1
                if failures in (1, 20):
                    log.warning("screen capture failed", exc_info=True)
                self.pacer.skipped(time.monotonic())
                await self.nap(min(2.0, 0.25 * failures))
                continue
            if got is None:
                self.pacer.skipped(time.monotonic())
                continue
            data, w, h = got
            seq = self.pacer.sent(time.monotonic())
            await self.send_bytes(frame_header(seq, w, h, self.fmt) + data)
