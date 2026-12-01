"""Routines that run on their own: "every weekday at 9 run work mode", "roz subah 9 baje work mode chalao".

A routine (memory.routines) is a named list of commands. Its schedule is kept apart, in the setting
"routines.schedule", so routines without one stay exactly as they were:

    {"work mode": {"time": "09:00", "weekdays": [0, 1, 2, 3, 4], "since": 1764560000.0}}
    {"gym mode":  {"once_at": "2026-12-02T18:30", "since": 1764560000.0}}

weekdays are Monday 0 to Sunday 6. "since" is when the schedule was set: a time before it never counts
as missed. What happened last is in "routines.runs": {"work mode": {"slot": "2026-12-01T09:00",
"at": <when>, "status": "running|ran|skipped|stopped|failed", "note": "..."}}.

The scheduler (__main__.scheduler) calls run_due() every few seconds. Only the newest slot of each
routine counts: a laptop that was off for three days runs nothing three times. The slot is written down
before the routine starts, so it never runs twice for one slot, also across a crash or a restart. A run
more than 12 hours late is skipped with a notice. The routine runs through Router.handle like a request
(source "routine"), so a risky step still shows its card, and one nobody answers is skipped and named in
the notice.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import date, datetime, time as dtime, timedelta
from typing import Any, Awaitable, Callable

from . import db, memory
from .bus import bus
from .tools.registry import ToolError, tool

log = logging.getLogger("buddy.routines")

SCHEDULE_KEY = "routines.schedule"
RUNS_KEY = "routines.runs"
LATE_LIMIT = 12 * 3600  # seconds: a run later than this is skipped, with a notice
SLOT_FMT = "%Y-%m-%dT%H:%M"
EVERY_DAY = [0, 1, 2, 3, 4, 5, 6]
WEEKDAYS = [0, 1, 2, 3, 4]
WEEKEND = [5, 6]
DAY_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


# ------------------------------------------------------------------ stored schedules

def schedules() -> dict[str, dict[str, Any]]:
    return dict(db.get_setting(SCHEDULE_KEY) or {})


def runs() -> dict[str, dict[str, Any]]:
    return dict(db.get_setting(RUNS_KEY) or {})


def _hhmm(v: Any) -> str:
    m = re.fullmatch(r"\s*(\d{1,2})[:.](\d{2})\s*", str(v or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ToolError("the time must be like 09:00 or 18:30")
    return f"{int(m.group(1)):02d}:{m.group(2)}"


def clean_schedule(raw: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """A schedule as stored, or ToolError saying what is wrong with it."""
    now = now or datetime.now()
    if not isinstance(raw, dict):
        raise ToolError("the schedule must be a time and days, or one date and time")
    if raw.get("once_at"):
        try:
            at = datetime.fromisoformat(str(raw["once_at"]).strip())
        except ValueError:
            raise ToolError("the date and time must be like 2026-12-02T09:00")
        if at.tzinfo is not None:
            at = at.astimezone().replace(tzinfo=None)
        at = at.replace(second=0, microsecond=0)
        if at < now.replace(second=0, microsecond=0):
            raise ToolError("that time has already passed")
        return {"once_at": at.strftime(SLOT_FMT), "since": now.timestamp()}
    t = _hhmm(raw.get("time"))
    days = raw.get("weekdays")
    if days is None or days == []:
        days = EVERY_DAY
    try:
        days = sorted({int(d) for d in days})
    except (TypeError, ValueError):
        raise ToolError("the days must be numbers from 0 (Monday) to 6 (Sunday)")
    if not days or any(d < 0 or d > 6 for d in days):
        raise ToolError("the days must be numbers from 0 (Monday) to 6 (Sunday)")
    return {"time": t, "weekdays": days, "since": now.timestamp()}


def _clock(hh_mm: str) -> str:
    h, m = (int(x) for x in hh_mm.split(":"))
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def describe(s: dict[str, Any], now: datetime | None = None) -> str:
    """ "every weekday at 9:00 AM", "every Mon and Thu at 6:30 PM", "once tomorrow at 9:00 AM"."""
    now = now or datetime.now()
    if s.get("once_at"):
        at = datetime.strptime(s["once_at"], SLOT_FMT)
        day = at.date()
        when = "today" if day == now.date() else "tomorrow" if day == now.date() + timedelta(days=1) \
            else f"on {DAY_SHORT[day.weekday()]} {day.day} {at.strftime('%b')}"
        return f"once {when} at {_clock(at.strftime('%H:%M'))}"
    days = list(s.get("weekdays") or EVERY_DAY)
    if days == EVERY_DAY:
        which = "every day"
    elif days == WEEKDAYS:
        which = "every weekday"
    elif days == WEEKEND:
        which = "every Saturday and Sunday"
    else:
        names = [DAY_SHORT[d] for d in days]
        which = "every " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1])
    return f"{which} at {_clock(s['time'])}"


def latest_slot(s: dict[str, Any], now: datetime) -> datetime | None:
    """The newest time this schedule should have run at, not after now and not before it was set."""
    since = float(s.get("since") or 0)
    if s.get("once_at"):
        try:
            slot = datetime.strptime(s["once_at"], SLOT_FMT)
        except ValueError:
            return None
    else:
        try:
            h, m = (int(x) for x in str(s.get("time")).split(":"))
            at = dtime(h, m)
        except (TypeError, ValueError):
            return None
        days = set(s.get("weekdays") or EVERY_DAY)
        slot = None
        for back in range(8):
            day = now.date() - timedelta(days=back)
            if day.weekday() in days and datetime.combine(day, at) <= now:
                slot = datetime.combine(day, at)
                break
        if slot is None:
            return None
    if slot > now or slot.timestamp() < since - 59:  # a minute's grace: set at 9:00:30 for 9:00
        return None
    return slot


def due(now: datetime | None = None) -> list[tuple[str, datetime]]:
    """Routines whose newest slot hasn't been handled yet."""
    now = now or datetime.now()
    have, done, out = memory.routines(), runs(), []
    for name, s in schedules().items():
        if name not in have or not isinstance(s, dict):
            continue
        slot = latest_slot(s, now)
        if slot is None:
            continue
        if str((done.get(name) or {}).get("slot") or "") >= slot.strftime(SLOT_FMT):
            continue  # this slot (or a later one) was handled already
        out.append((name, slot))
    return out


def mark(name: str, slot: datetime, status: str, note: str = "") -> None:
    done = runs()
    done[name] = {"slot": slot.strftime(SLOT_FMT), "at": time.time(), "status": status, "note": (note or "")[:300]}
    db.set_setting(RUNS_KEY, done)
    if status != "running":
        s = schedules().get(name)
        if s and s.get("once_at") == slot.strftime(SLOT_FMT):
            # A one-time schedule is over once its time was handled; the run record stays.
            rest = schedules()
            rest.pop(name, None)
            db.set_setting(SCHEDULE_KEY, rest)


async def _changed() -> None:
    await bus.emit("settings.changed", {"settings": db.all_settings()})


def _when(slot: datetime, now: datetime) -> str:
    day = "today" if slot.date() == now.date() else "yesterday" if slot.date() == now.date() - timedelta(days=1) \
        else f"on {DAY_SHORT[slot.weekday()]} {slot.day} {slot.strftime('%b')}"
    return f"{_clock(slot.strftime('%H:%M'))} {day}"


Handler = Callable[..., Awaitable[str]]


async def run_due(handle: Handler, now: datetime | None = None) -> list[asyncio.Task]:
    """Start every routine that is due (each in its own task, so Stop can't end the scheduler).
    Returns the tasks started."""
    now = now or datetime.now()
    started: list[asyncio.Task] = []
    found = due(now)
    for name, slot in found:
        late = (now - slot).total_seconds()
        if late > LATE_LIMIT:
            mark(name, slot, "skipped", "more than 12 hours late")
            log.info("routine %s skipped: due %s, %.1f h late", name, slot, late / 3600)
            await bus.emit("notify", {"kind": "message", "title": f"Skipped “{name}”",
                                      "body": f"It was due at {_when(slot, now)}, more than 12 hours ago (the laptop "
                                              f"was probably off or asleep). It runs again at its next time."})
            continue
        mark(name, slot, "running")  # written down first: never twice for one slot
        log.info("routine %s: running for %s (%.0f s late)", name, slot, late)
        started.append(asyncio.create_task(_run_one(handle, name, slot)))
    if found:
        await _changed()
    return started


async def _run_one(handle: Handler, name: str, slot: datetime) -> None:
    try:
        reply = await handle(f"run {name}", source="routine")
    except asyncio.CancelledError:
        mark(name, slot, "stopped", "Stopped.")
        await _changed()
        return
    except Exception as e:
        log.exception("routine %s failed", name)
        mark(name, slot, "failed", str(e))
        await bus.emit("notify", {"kind": "message", "title": f"“{name}” didn't run", "body": str(e)[:200]})
        await _changed()
        return
    mark(name, slot, "ran", reply or "")
    await bus.emit("notify", {"kind": "message", "title": f"Ran “{name}”", "body": reply or "Done."})
    await _changed()


# ------------------------------------------------------------------ tools

def _routine_name(name: str) -> str:
    have = memory.routines()
    key = (name or "").strip().lower()
    for n in have:
        if n.lower().strip() == key or n.lower().strip() in (f"{key} mode", key.removesuffix(" mode")):
            return n
    raise ToolError(f"there's no routine called {name}. Make it first in Settings, Memory and routines")


def set_schedule(name: str, schedule: dict[str, Any] | None, now: datetime | None = None) -> dict[str, Any] | None:
    """Save (or with None, remove) a routine's schedule. Returns what was saved."""
    rest = schedules()
    if schedule is None:
        rest.pop(name, None)
        db.set_setting(SCHEDULE_KEY, rest)
        return None
    clean = clean_schedule(schedule, now)
    rest[name] = clean
    db.set_setting(SCHEDULE_KEY, rest)
    return clean


def _sched_summary(a: dict[str, Any]) -> str:
    try:
        s = clean_schedule({k: a.get(k) for k in ("time", "weekdays", "once_at")})
        return f"Run the routine “{a.get('name', '')}” {describe(s)}, on its own.\nRisky steps in it still ask you."
    except ToolError as e:
        return f"Schedule the routine “{a.get('name', '')}” ({e})."


@tool("schedule_routine",
      "Make a saved routine run on its own: at a time on some weekdays (0 Monday ... 6 Sunday; leave out for every "
      "day), or once at a date and time. Replaces its old schedule.",
      {"name": {"type": "string", "description": "The routine's name, like work mode"},
       "time": {"type": "string", "description": "24-hour HH:MM for a repeating schedule"},
       "weekdays": {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 6}},
       "once_at": {"type": "string", "description": "Local date and time YYYY-MM-DDTHH:MM, for one run only"}},
      ["name"], model_risk="confirm", summary_fn=_sched_summary,
      title_fn=lambda a: f"Run “{a.get('name', 'this routine')}” on its own?")
async def schedule_routine(name: str, time: str | None = None, weekdays: list[int] | None = None,
                           once_at: str | None = None) -> str:
    real = _routine_name(name)
    if not time and not once_at:
        raise ToolError("say when it should run, like every weekday at 9")
    saved = set_schedule(real, {"time": time, "weekdays": weekdays, "once_at": once_at})
    await _changed()
    return f"Okay, {real} will run {describe(saved)}."


@tool("unschedule_routine", "Stop a saved routine from running on its own. The routine itself stays.",
      {"name": {"type": "string"}}, ["name"])
async def unschedule_routine(name: str) -> str:
    real = _routine_name(name)
    if real not in schedules():
        return f"{real.capitalize()} wasn't scheduled."
    set_schedule(real, None)
    await _changed()
    return f"Okay, {real} won't run on its own any more. You can still say “{real}”."


# ------------------------------------------------------------------ what was said

_DAY_WORDS = {
    "monday": 0, "mondays": 0, "somvar": 0, "somwar": 0,
    "tuesday": 1, "tuesdays": 1, "mangalvar": 1, "mangalwar": 1,
    "wednesday": 2, "wednesdays": 2, "budhvar": 2, "budhwar": 2,
    "thursday": 3, "thursdays": 3, "guruvar": 3, "guruwar": 3, "brihaspativar": 3,
    "friday": 4, "fridays": 4, "shukravar": 4, "shukrawar": 4,
    "saturday": 5, "saturdays": 5, "shanivar": 5, "shaniwar": 5,
    "sunday": 6, "sundays": 6, "ravivar": 6, "raviwar": 6, "itvaar": 6, "itwar": 6, "itwaar": 6,
}
_DAY = "(?:" + "|".join(sorted(_DAY_WORDS, key=len, reverse=True)) + ")"
_HOURS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "eleven": 11, "twelve": 12, "ek": 1, "do": 2, "teen": 3, "char": 4, "chaar": 4, "paanch": 5, "panch": 5,
          "chhe": 6, "che": 6, "saat": 7, "aath": 8, "nau": 9, "das": 10, "dus": 10, "gyarah": 11, "gyara": 11,
          "barah": 12, "baara": 12, "baarah": 12}
_H = r"(?P<h>\d{1,2}|" + "|".join(sorted(_HOURS, key=len, reverse=True)) + ")"

_MORNING = r"(?:subah|subha|savere|sawere|morning|in the morning)"
_AFTERNOON = r"(?:dopahar|dopehar|dupahar|afternoon|in the afternoon)"
_EVENING = r"(?:shaam|sham|shaam ko|sham ko|evening|in the evening)"
_NIGHT = r"(?:raat|raat ko|night|at night|tonight)"
_PERIOD = rf"(?P<p>{_MORNING}|{_AFTERNOON}|{_EVENING}|{_NIGHT})"

# A day part on its own (no clock time): the time used for it.
PERIOD_TIME = {"morning": "09:00", "afternoon": "14:00", "evening": "18:00", "night": "21:00"}

_TIME_PATTERNS = [
    # "saade 9 baje", "sawa 10", "paune 8 baje", "dedh baje", "dhai baje"
    re.compile(rf"(?<!\w)(?:at |around )?(?P<frac>saade|sade|sawa|sava|paune|pone) {_H}(?: baje| bje| o'?clock)?\b"),
    re.compile(r"(?<!\w)(?:at |around )?(?P<frac2>dedh|dhai|dhaai) (?:baje|bje)\b"),
    re.compile(rf"(?<!\w)(?:at |around |@ ?)?{_H}(?:[:.](?P<m>\d{{2}}))? ?(?P<ap>a\.? ?m\.?|p\.? ?m\.?)(?=\s|$)"),
    re.compile(rf"(?<!\w)(?:at |around )?{_H}(?:[:.](?P<m>\d{{2}}))? ?(?:baje|bje|o'?clock)\b"),
    re.compile(rf"(?<!\w)(?:at |around |@ ?){_H}(?:[:.](?P<m>\d{{2}}))?(?=\s|$)"),
    re.compile(r"(?<!\w)(?:at )?(?P<word>noon|midnight|midday)\b"),
]

_DAY_PATTERNS: list[tuple[re.Pattern, Any]] = [
    (re.compile(r"\b(?:every|each|har) ?(?:week ?day|weekdays|working day|work day)s?\b|\bon weekdays\b|\bweekdays\b|"
                rf"\bmonday (?:to|through|till|thru|-) friday\b|\bsomvar se shukravar(?: tak)?\b"), WEEKDAYS),
    (re.compile(r"\b(?:every|each|har) ?weekends?\b|\bon weekends\b|\bweekends\b|\bsaturday and sunday\b|"
                r"\bshanivar (?:aur|or) ravivar\b"), WEEKEND),
    (re.compile(rf"\b(?:every|each|har) (?P<list>{_DAY}(?:(?:,| and| or| aur| &|,? and)? {_DAY})*)\b"), "list"),
    (re.compile(rf"\b(?P<plural>(?:mondays|tuesdays|wednesdays|thursdays|fridays|saturdays|sundays)"
                rf"(?:(?:,| and| or|,? and) (?:mondays|tuesdays|wednesdays|thursdays|fridays|saturdays|sundays))*)\b"),
     "list"),
    (re.compile(rf"\b(?:every|each) ?(?:single )?(?:day|morning|evening|night|afternoon)\b|\beveryday\b|\bdaily\b|"
                rf"\b(?:har ?roz|roz ?roz|rozana|roz|har din|har subah|har shaam|har sham|har raat|din bhar)\b"),
     EVERY_DAY),
]
_ONCE_DAY = re.compile(rf"\b(?P<d>tomorrow|kal|today|aaj|tonight)\b|\b(?:on |this |next |coming )?(?P<wd>{_DAY})\b")

_VERBS = (r"(?:please )?(?:run|start|begin|activate|trigger|launch|do|turn on|switch on|switch to|go into|put on|"
          r"chalao|chala do|chala dena|chalana|chalaana|chala diya karo|chalaya karo|start karo|start kar do|"
          r"start karna|start kar dena|shuru karo|shuru kar do|shuru karna|on karo|on kar do|on karna|lagao|"
          r"laga do|laga dena|chalu karo|chalu kar do|chalu karna|kar do|karo|karna|kar dena)")
_FILLER = {"please", "buddy", "hey", "ok", "okay", "the", "my", "routine", "automatically", "auto", "ko", "se", "pe",
           "par", "at", "on", "and", "to", "for", "me", "mere", "liye", "it", "is", "should", "schedule", "set",
           "up", "a", "can", "you", "could", "would", "will", "i", "want", "baje", "bje", "zara", "yaar", "bhai",
           "na", "every", "time", "always", "hamesha", "be", "then", "so", "that", "ka", "ki", "wala", "waala",
           "plz", "now", "from", "starting"}
_UNSCHEDULE = [
    # The word "schedule" must be there: "stop work mode" alone may mean something else.
    re.compile(r"^(?:please )?(?:stop|cancel|remove|delete|clear|turn off|switch off|undo)(?: the| my)? "
               r"(?:schedule (?:for|of) \x00|\x00(?:'s)? (?:schedule|timer|timing))$"),
    re.compile(r"^(?:stop|don'?t|do not|never) (?:running|run|start|starting) \x00 (?:automatically|on its own|"
               r"every ?day|daily|on (?:a )?schedule|any ?more)$"),
    re.compile(r"^\x00 (?:ka|ki) (?:schedule|timing|time) (?:hatao|hata do|band karo|band kar do|cancel karo|"
               r"cancel kar do|delete karo|delete kar do)$"),
    re.compile(r"^\x00 (?:roz|daily|har roz|apne aap) (?:mat|nahi|na) (?:chalao|chalana|chalaana|karna)$"),
]


def _find_name(s: str) -> tuple[str, int, int] | None:
    """The saved routine named in s: (name, start, end) of the longest mention."""
    best = None
    for name in memory.routines():
        n = name.lower().strip()
        if not n:
            continue
        variants = {n, f"{n} routine"}
        if n.endswith(" mode"):
            variants.add(n[:-5])
        else:
            variants.add(f"{n} mode")
        for v in variants:
            for m in re.finditer(rf"(?<![\w]){re.escape(v)}(?![\w])", s):
                if best is None or m.end() - m.start() > best[2] - best[1]:
                    best = (name, m.start(), m.end())
    return best


def _cut(s: str, m: re.Match) -> str:
    return re.sub(r"\s{2,}", " ", s[:m.start()] + " " + s[m.end():]).strip()


def _hour(raw: str) -> int:
    return int(raw) if raw.isdigit() else _HOURS[raw]


def _period_name(p: str | None) -> str | None:
    if not p:
        return None
    for name, pat in (("morning", _MORNING), ("afternoon", _AFTERNOON), ("evening", _EVENING), ("night", _NIGHT)):
        if re.fullmatch(pat, p):
            return name
    return None


def _to_24(h: int, mi: int, ap: str | None, period: str | None) -> tuple[int, int] | None:
    if h > 23 or mi > 59:
        return None
    if ap:
        if h == 0 or h > 12:
            return None
        return (h % 12 + (12 if ap == "pm" else 0), mi)
    if h >= 13 or h == 0:
        return (h, mi)
    if period == "morning":
        return (h % 12, mi)
    if period == "afternoon":
        return (h if h == 12 else h + 12, mi) if h == 12 or h <= 6 else None
    if period == "evening":
        return (h % 12 + 12, mi)
    if period == "night":
        if h == 12:
            return (0, mi)
        return (h + 12, mi) if 5 <= h <= 11 else (h, mi)
    if h == 12:
        return (12, mi)
    return (h, mi) if 7 <= h <= 11 else (h + 12, mi)  # "at 9" is the morning, "at 5" the evening


def parse_request(text: str, now: datetime | None = None) -> tuple[str, dict[str, Any]] | None:
    """("schedule_routine", {...}) or ("unschedule_routine", {...}) for a clear request about a saved
    routine, else None (the AI gets it)."""
    from .router import hinglish

    if not text or len(text) > 200:
        return None
    now = now or datetime.now()
    s = hinglish.heard(text.lower().replace("’", "'")).strip(" .,!?")
    s = re.sub(r"[,;]", " ", s)
    s = re.sub(r"\s{2,}", " ", s)
    found = _find_name(s)
    if not found:
        return None
    name, a, b = found
    s = (s[:a] + " \x00 " + s[b:]).strip()
    s = re.sub(r"\s{2,}", " ", s)
    s = re.sub(r"^(?:hey |ok |okay )?buddy ", "", s)
    for pat in _UNSCHEDULE:
        if pat.fullmatch(s):
            return "unschedule_routine", {"name": name}

    # The day part ("subah", "in the evening") is read first; "every morning" counts as every day.
    period = None
    days: list[int] | None = None
    once: date | None = None
    named_day = False
    for pat, val in _DAY_PATTERNS:
        m = pat.search(s)
        if not m:
            continue
        if val == "list":
            words = re.findall(_DAY, m.group(m.lastgroup or 0))
            days = sorted({_DAY_WORDS[w] for w in words})
        else:
            days = list(val)
            p = re.search(r"morning|evening|night|afternoon|subah|shaam|sham|raat", m.group(0))
            period = _period_name(p.group(0)) if p else None
        s = _cut(s, m)
        break
    if days is None:
        m = _ONCE_DAY.search(s)
        if m:
            d = m.group("d")
            if m.group("wd"):
                named_day = True
                ahead = (_DAY_WORDS[m.group("wd")] - now.weekday()) % 7
                once = now.date() + timedelta(days=ahead or (7 if m.group(0).startswith("next") else 0))
            else:
                once = now.date() + timedelta(days=1) if d in ("tomorrow", "kal") else now.date()
            if d == "tonight":
                period = "night"
            s = _cut(s, m)
    m = re.search(rf"\b{_PERIOD}\b", s)
    if m:
        period = period or _period_name(m.group("p"))
        s = _cut(s, m)

    hm: tuple[int, int] | None = None
    for pat in _TIME_PATTERNS:
        m = pat.search(s)
        if not m:
            continue
        g = m.groupdict()
        if g.get("word"):
            hm = {"noon": (12, 0), "midday": (12, 0), "midnight": (0, 0)}[g["word"]]
        elif g.get("frac2"):
            hm = _to_24(1 if g["frac2"] == "dedh" else 2, 30, None, period)
        else:
            h = _hour(g["h"])
            mi = int(g.get("m") or 0)
            frac = g.get("frac")
            if frac in ("saade", "sade"):
                mi = 30
            elif frac in ("sawa", "sava"):
                mi = 15
            elif frac in ("paune", "pone"):
                h, mi = (h - 1) or 12, 45
            ap = g.get("ap")
            ap = ("pm" if ap and ap.startswith("p") else "am") if ap else None
            hm = _to_24(h, mi, ap, period)
        if hm is None:
            return None
        s = _cut(s, m)
        break
    if hm is None and period and (days is not None or once is not None):
        hm = tuple(int(x) for x in PERIOD_TIME[period].split(":"))  # type: ignore[assignment]
    if hm is None:
        return None  # no time at all: not a schedule (or not clear enough)

    # What's left must be only a verb and small words, so a sentence about the routine isn't taken.
    rest = re.sub(rf"\b{_VERBS}\b", " ", s.replace("\x00", " "))
    if any(w not in _FILLER for w in re.findall(r"[\w']+", rest)):
        return None
    hh_mm = f"{hm[0]:02d}:{hm[1]:02d}"
    if days is not None:
        return "schedule_routine", {"name": name, "time": hh_mm, "weekdays": days}
    at = datetime.combine(once or now.date(), dtime(*hm))
    if once is None and at <= now:
        at += timedelta(days=1)  # "run work mode at 9" said at 10: tomorrow at 9
    elif named_day and at <= now:
        at += timedelta(days=7)  # "on Monday at 9" said on Monday at 10: next Monday
    if at <= now:
        return None  # "today at 9" said at 10
    return "schedule_routine", {"name": name, "once_at": at.strftime(SLOT_FMT)}
