"""Shut down, restart, sleep, hibernate and sign out, now or after a delay; and cancel a planned one.

Every action except cancel shows a card first, also when Atlas's own rules asked for it.
A delay is kept by Atlas, not by Windows: `shutdown /t` with a delay closes apps by force, so
unsaved work would be lost. At the time Atlas runs `shutdown /s /t 0`, where an app with unsaved
work can still ask.

Sleep: this kind of laptop often has Modern Standby (S0) and no S3 sleep. `powercfg /a` (read only)
says which; with S0 only, Atlas turns the screen off, and Windows rests as when the power button is
pressed. With neither, sleep isn't offered.

BUDDY_POWER_DRYRUN=1 (set by the tests) logs the action and never touches the laptop.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import re
import subprocess
import time
from typing import Any

from ..bus import bus
from .registry import ToolError, tool

log = logging.getLogger("buddy.power")

ACTIONS = ("shutdown", "restart", "sleep", "hibernate", "log_off", "cancel")
# "the laptop will ___"
WILL = {"shutdown": "shut down", "restart": "restart", "sleep": "go to sleep", "hibernate": "hibernate",
        "log_off": "sign out"}
# the card's question: "Allow Atlas to ___?"
DOING = {"shutdown": "Shut down the laptop", "restart": "Restart the laptop", "sleep": "Put the laptop to sleep",
         "hibernate": "Hibernate the laptop", "log_off": "Sign out of Windows"}
NOUN = {"shutdown": "shutdown", "restart": "restart", "sleep": "sleep", "hibernate": "hibernate", "log_off": "sign out"}
MAX_MINUTES = 24 * 60

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def dry_run() -> bool:
    return os.environ.get("BUDDY_POWER_DRYRUN", "") not in ("", "0")


# ------------------------------------------------------------------ what this laptop can do

_states: tuple[float, dict[str, bool]] | None = None
STATES_TTL = 600


def parse_powercfg(text: str) -> dict[str, bool]:
    """The sleep states `powercfg /a` lists as available (the part before "not available")."""
    avail = re.split(r"(?im)^.*\bnot available\b.*$", text or "", maxsplit=1)[0]
    return {
        "s3": bool(re.search(r"Standby \(S3\)", avail)),
        "s0": bool(re.search(r"S0 Low Power Idle", avail, re.I)),
        "hibernate": bool(re.search(r"^\s*Hibernate\s*$", avail, re.M)),
    }


def sleep_states(fresh: bool = False) -> dict[str, bool]:
    """Read only. Cached for 10 minutes; on a failure, assume the usual: S3 and hibernate unknown (False)."""
    global _states
    if not fresh and _states and time.time() - _states[0] < STATES_TTL:
        return _states[1]
    try:
        out = subprocess.run(["powercfg", "/a"], capture_output=True, text=True, timeout=8,
                             creationflags=_NO_WINDOW).stdout
        found = parse_powercfg(out)
    except (OSError, subprocess.SubprocessError) as e:
        log.info("couldn't read the sleep states: %s", e)
        found = {"s3": False, "s0": False, "hibernate": False}
    _states = (time.time(), found)
    return found


def can(action: str) -> str | None:
    """None when this laptop can do it; otherwise why not, in plain words."""
    if action == "sleep":
        st = sleep_states()
        if not (st["s3"] or st["s0"]):
            return "this laptop can't sleep right now (Windows has no sleep state turned on)"
    if action == "hibernate" and not sleep_states()["hibernate"]:
        return "hibernate is turned off on this laptop"
    return None


# ------------------------------------------------------------------ doing it

def _shutdown_exe(*args: str) -> int:
    return subprocess.run(["shutdown", *args], capture_output=True, timeout=15, creationflags=_NO_WINDOW).returncode


def _suspend(hibernate: bool) -> None:
    # SetSuspendState(hibernate, force, wake events off): with hibernate False this is real S3 sleep.
    if not ctypes.windll.powrprof.SetSuspendState(bool(hibernate), False, False):
        raise ToolError("Windows didn't allow it")


def _screen_off() -> None:
    # Modern Standby: the screen going off is what puts the laptop to rest.
    HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER = 0xFFFF, 0x0112, 0xF170
    ctypes.windll.user32.PostMessageW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2)


def do(action: str) -> None:
    """The one place that touches the laptop. Tests replace it, and a dry run only logs."""
    if dry_run():
        log.warning("power dry run: would %s now", action)
        return
    log.warning("power: %s now", action)
    if action == "shutdown":
        code = _shutdown_exe("/s", "/t", "0")
    elif action == "restart":
        code = _shutdown_exe("/r", "/t", "0")
    elif action == "log_off":
        code = _shutdown_exe("/l")
    elif action == "hibernate":
        _suspend(True)
        return
    elif action == "sleep":
        st = sleep_states()
        if st["s3"]:
            _suspend(False)
        elif st["s0"]:
            _screen_off()
        else:
            raise ToolError("this laptop can't sleep right now")
        return
    else:
        raise ToolError(f"unknown power action {action}")
    if code != 0:
        raise ToolError(f"Windows refused (shutdown exit code {code})")


def abort_windows_shutdown() -> bool:
    """Cancel a shutdown Windows itself has planned (by another program). True if there was one."""
    if dry_run():
        return False
    try:
        return _shutdown_exe("/a") == 0
    except (OSError, subprocess.SubprocessError):
        return False


# ------------------------------------------------------------------ a planned one

_pending: dict[str, Any] | None = None  # {"action", "at", "task"}


def pending() -> dict[str, Any] | None:
    """What is planned, for the snapshot: {"action", "at"} or None."""
    return {"action": _pending["action"], "at": _pending["at"]} if _pending else None


def _clock(at: float) -> str:
    return time.strftime("%I:%M %p", time.localtime(at)).lstrip("0")


async def _later(action: str, at: float) -> None:
    global _pending
    me = asyncio.current_task()
    try:
        warn = at - 60 - time.time()
        if warn > 0:
            await asyncio.sleep(warn)
            await bus.emit("notify", {"kind": "message", "title": f"The laptop will {WILL[action]} in 1 minute",
                                      "body": "Say “cancel” or “Hey Atlas, cancel the " + NOUN[action] + "” to stop it."})
        await asyncio.sleep(max(0.0, at - time.time()))
        if _pending is None or _pending.get("task") is not me:
            return
        _pending = None
        await bus.emit("power.pending", {"pending": None})
        await asyncio.to_thread(do, action)
    except asyncio.CancelledError:
        pass
    except Exception as e:
        log.exception("planned %s failed", action)
        await bus.emit("notify", {"kind": "message", "title": f"Couldn't {NOUN[action]}", "body": str(e)})


async def _cancel() -> str:
    global _pending
    had, _pending = _pending, None
    if had:
        had["task"].cancel()
        await bus.emit("power.pending", {"pending": None})
    windows = await asyncio.to_thread(abort_windows_shutdown)
    if had:
        return f"Cancelled. The laptop won't {WILL[had['action']]}."
    if windows:
        return "Cancelled the shutdown Windows had planned."
    return "Nothing was planned, so there's nothing to cancel."


def _summary(args: dict[str, Any]) -> str:
    action = args.get("action", "")
    minutes = _minutes(args.get("minutes"))
    head = DOING.get(action, action)
    when = "now" if not minutes else f"in {_span(minutes)} (at {_clock(time.time() + minutes * 60)})"
    tail = {"shutdown": "Save your work first. Apps with unsaved work may ask.",
            "restart": "Save your work first. Apps with unsaved work may ask.",
            "log_off": "Open apps close. Save your work first.",
            "hibernate": "Your open apps stay as they are."}.get(action, "")
    if action == "sleep" and not sleep_states()["s3"] and sleep_states()["s0"]:
        tail = "This laptop uses Modern Standby: Atlas turns the screen off and Windows rests."
    return f"{head} {when}.\n{tail}".strip()


def _span(minutes: int) -> str:
    if minutes % 60 == 0:
        h = minutes // 60
        return f"{h} hour{'s' if h != 1 else ''}"
    if minutes > 60:
        return f"{minutes // 60} h {minutes % 60} min"
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


def _minutes(v: Any) -> int:
    try:
        n = int(float(v or 0))
    except (TypeError, ValueError):
        raise ToolError("the delay must be a number of minutes")
    if n < 0 or n > MAX_MINUTES:
        raise ToolError("the delay must be between 0 minutes and 24 hours")
    return n


def _risk(args: dict[str, Any]) -> str:
    action = args.get("action")
    # Cancel never needs a card, and nor does something this laptop can't do (it fails at once).
    if action == "cancel" or action not in ACTIONS or can(action):
        return "safe"
    return "confirm"


@tool("power",
      "Shut down, restart, sleep, hibernate or sign out of the laptop, now or after some minutes, or cancel one "
      "that is planned. Always asks the user first, except cancel.",
      {"action": {"type": "string", "enum": list(ACTIONS)},
       "minutes": {"type": "integer", "minimum": 0, "maximum": MAX_MINUTES,
                   "description": "Wait this many minutes first (0 or left out: now)"}},
      ["action"], risk_fn=_risk, summary_fn=_summary,
      title_fn=lambda a: f"{DOING.get(a.get('action', ''), 'Change the laptop power')}?")
async def power(action: str, minutes: int = 0) -> str:
    global _pending
    if action not in ACTIONS:
        raise ToolError(f"unknown power action {action}")
    if action == "cancel":
        return await _cancel()
    why = can(action)
    if why:
        raise ToolError(why)
    minutes = _minutes(minutes)
    if _pending:  # a new plan replaces the old one
        _pending["task"].cancel()
        _pending = None
    if not minutes:
        await asyncio.to_thread(do, action)
        return {"shutdown": "Shutting down.", "restart": "Restarting.", "sleep": "Going to sleep.",
                "hibernate": "Hibernating.", "log_off": "Signing out."}[action]
    at = time.time() + minutes * 60
    task = asyncio.create_task(_later(action, at))
    _pending = {"action": action, "at": at, "task": task}
    await bus.emit("power.pending", {"pending": pending()})
    return f"Okay, the laptop will {WILL[action]} at {_clock(at)}. Say “cancel the {NOUN[action]}” to stop it."


# ------------------------------------------------------------------ what was said

_DEVICE = r"(?:the |my |this |ye |yeh )?(?:laptop|computer|pc|system|machine|windows)"
# For "turn off ___" and "___ band karo": only the machine itself. "turn off windows" (a window, a
# Windows feature) or "system band karo" are too often about something else to become a shutdown card.
_MACHINE = r"(?:the |my |this |ye |yeh )?(?:laptop|computer|pc|machine)"
_EN_NUM = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
           "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "twenty five": 25,
           "thirty": 30, "forty": 40, "forty five": 45, "fifty": 50, "sixty": 60, "ninety": 90}
_HI_NUM = {"ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5, "das": 10, "dus": 10,
           "pandrah": 15, "pandra": 15, "bees": 20, "pachees": 25, "pachis": 25, "tees": 30, "chalis": 40,
           "chaalis": 40, "paintalis": 45, "pachas": 50, "pachaas": 50, "saath": 60}
_NUMS = "|".join(sorted((re.escape(k) for k in {**_EN_NUM, **_HI_NUM}), key=len, reverse=True))
_UNIT = r"(?P<u>minutes?|mins?|minat|hours?|hrs?|ghanta|ghante|ghanton)"
_AMOUNT = rf"(?P<n>\d{{1,4}}|{_NUMS})\s*{_UNIT}"
_HALF = r"(?P<half>half an? hour|aadha ghanta|aadhe ghante|adhe ghante|aadha ghante)"
_DELAY = [
    re.compile(rf"\b(?:in|after|within)\s+(?:{_HALF}|{_AMOUNT})(?: from now)?\b", re.I),
    re.compile(rf"\b(?:{_HALF}|{_AMOUNT})\s+(?:baad|bad|ke baad|ke bad|later|from now|mein|me|main)\b", re.I),
]


def _delay_minutes(m: re.Match) -> int:
    if m.group("half"):
        return 30
    n = m.group("n").lower()
    num = int(n) if n.isdigit() else {**_EN_NUM, **_HI_NUM}[n]
    return num * 60 if m.group("u").lower().startswith(("h", "g")) else num


def _verb_forms() -> str:
    from ..router import hinglish

    return hinglish.KARO


def parse_request(text: str) -> tuple[str, dict[str, Any]] | None:
    """("power", {"action": ..., "minutes": ...}) for a clear power command, else None.

    "shut down the laptop in 10 minutes", "10 minute baad laptop band kar do", "restart the computer",
    "put the laptop to sleep", "hibernate", "sign out of windows", "cancel the shutdown", "shutdown cancel karo".
    "restart spotify", "close the laptop lid", a bare "sign out" or "restart karo", "turn off windows" and
    "system band karo" are not."""
    from ..router import hinglish

    if not text or len(text) > 160:
        return None
    s = hinglish.heard(text.lower().replace("’", "'")).strip(" .,!?")
    s = re.sub(r"^(?:hey |ok |okay )?buddy[,\s]+", "", s)
    s = re.sub(r"^(?:please|can you|could you|will you|would you|kindly|zara|jara|bhai|yaar)\s+", "", s)
    s = re.sub(r"\s+(?:please|plz|na|yaar|bhai|for me|buddy)$", "", s)
    minutes = 0
    for pat in _DELAY:
        m = pat.search(s)
        if m:
            minutes = _delay_minutes(m)
            s = (s[:m.start()] + " " + s[m.end():]).strip()
            s = re.sub(r"\s{2,}", " ", s).strip(" ,")
            break
    karo = _verb_forms()
    dev, machine = _DEVICE, _MACHINE
    # Cancel first: "cancel the shutdown" must not shut down. A bare "cancel" may mean a timer: not here.
    thing = r"(?:the |my )?(?:shut ?down|power ?off|restart|reboot|sleep|hibernat(?:e|ion)|log ?off|log ?out|sign ?out)"
    if not minutes and re.fullmatch(
            rf"(?:cancel|abort|stop|undo|call off)(?: the)? {thing}(?: of {dev}| plan| timer)?|"
            rf"(?:don'?t|do not) (?:shut ?down|restart|reboot|sleep|hibernate|sign out|log off)(?: {dev})?|"
            rf"{thing} (?:cancel|rok|roko|rok do)(?: {karo})?|"
            rf"{dev} (?:ko )?(?:band|off|restart|shut ?down) (?:mat|nahi|na) (?:karo|kar|kar do|karna)", s):
        return "power", {"action": "cancel"}
    action = None
    if re.fullmatch(rf"(?:shut ?down|shut it down|power off|power down)(?: {dev})?|"
                    rf"(?:shut|power) {dev} (?:down|off)|(?:turn|switch) off {machine}|(?:turn|switch) {machine} off|"
                    rf"{machine} (?:ko )?(?:band|bandh|off) (?:{karo}|kar do)|"
                    rf"{dev} (?:ko )?(?:shut ?down|power off) (?:{karo}|kar do)|"
                    rf"{machine} band (?:karo|kar do|kar dena)|{dev} shut ?down (?:karo|kar do|kar dena)|"
                    rf"(?:shut ?down|power off) (?:{karo}|kar do)", s):
        action = "shutdown"
    elif re.fullmatch(rf"(?:restart|reboot) {dev}|reboot|{dev} (?:ko )?(?:restart|reboot) (?:{karo}|kar do)|"
                      rf"reboot (?:{karo}|kar do)", s):
        # A bare "restart karo" is as often about a song, an app or a game: it needs the device.
        action = "restart"
    elif re.fullmatch(rf"(?:put|send) {dev} to sleep|sleep {dev}|{dev} (?:to )?sleep(?: mode)?|"
                      rf"(?:go to |enter |turn on )?sleep mode|"
                      rf"{dev} (?:ko )?(?:sula do|sulao|sula dena|sleep (?:mode )?(?:me |mein |par |pe )?"
                      rf"(?:daal do|dalo|daalo|{karo}|kar do))", s):
        action = "sleep"
    elif re.fullmatch(rf"hibernate(?: {dev})?|(?:put|send) {dev} (?:in)?to hibernat(?:e|ion)|"
                      rf"{dev} (?:ko )?hibernat(?:e|ion)(?: (?:me|mein|par|pe))? (?:{karo}|kar do|daal do)", s):
        action = "hibernate"
    elif re.fullmatch(rf"(?:log|sign) ?(?:off|out) (?:of |from )?{dev}|"
                      rf"{dev} (?:se |ko )?(?:log|sign) ?(?:off|out) (?:{karo}|kar do)", s):
        # Only with the device: a bare "sign out" or "log out" is usually about a website or an app.
        action = "log_off"
    if action is None:
        return None
    return "power", {"action": action, **({"minutes": minutes} if minutes else {})}


def warm() -> None:
    """Read the sleep states once at start, off the event loop."""
    try:
        sleep_states()
    except Exception:
        log.debug("couldn't read the sleep states at start", exc_info=True)
