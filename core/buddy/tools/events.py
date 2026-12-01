"""Calendar events: add, list and delete, clash warnings, and heads-ups before each event.

Heads-ups (each given at most once; db.events.sent remembers them across restarts):
- the day before, at 8 pm. If the event was added after that, at 8 am on the day instead; if it
  was added after that too, none (the reply when adding already said when it is).
- 1 hour before, and 15 minutes before.
A heads-up whose moment came before the event was added is skipped. When several are due at
once (the laptop was asleep), only the latest is shown. None is shown once the event has started.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, time as dtime, timedelta

from .. import db, dateparse
from ..bus import bus
from .registry import ToolError, tool

DEFAULT_LENGTH = 3600
EVENING_BEFORE = dtime(20, 0)
MORNING_OF = dtime(8, 0)


# ---------- words ----------

def spoken_time(dt: datetime) -> str:
    """"4 pm", "10:30 am", "noon"."""
    if dt.hour == 12 and dt.minute == 0:
        return "noon"
    h = dt.hour % 12 or 12
    ap = "am" if dt.hour < 12 else "pm"
    return f"{h} {ap}" if dt.minute == 0 else f"{h}:{dt.minute:02d} {ap}"


def spoken_day(dt: datetime, now: datetime) -> str:
    """"today", "tomorrow", "on Friday" within a week, else "on Wednesday 25 November"."""
    days = (dt.date() - now.date()).days
    if days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if 1 < days < 7:
        return f"on {dt.strftime('%A')}"
    return f"on {dt.strftime('%A')} {dt.day} {dt.strftime('%B')}" + (f" {dt.year}" if dt.year != now.year else "")


def spoken_when(ts: float, now: datetime | None = None) -> str:
    dt = datetime.fromtimestamp(ts)
    return f"{spoken_day(dt, now or dateparse.now())} at {spoken_time(dt)}"


def _title(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip(" ,.;:-")
    return (t[:1].upper() + t[1:])[:120]


# ---------- heads-ups ----------

def headsup_moments(ev: dict) -> dict[int, tuple[float, str]]:
    """When each heads-up is due, with its notice title. A heads-up that doesn't apply is left out."""
    start = datetime.fromtimestamp(ev["start_at"])
    created = float(ev["created_at"])
    out: dict[int, tuple[float, str]] = {}
    eve = datetime.combine(start.date() - timedelta(days=1), EVENING_BEFORE)
    morning = datetime.combine(start.date(), MORNING_OF)
    if created <= eve.timestamp():
        out[db.HEADSUP_DAY] = (eve.timestamp(), "Tomorrow")
    elif created <= morning.timestamp() and morning < start - timedelta(hours=1):
        out[db.HEADSUP_DAY] = (morning.timestamp(), "Today")
    for bit, before, label in ((db.HEADSUP_HOUR, 3600, "In 1 hour"), (db.HEADSUP_QUARTER, 900, "In 15 minutes")):
        moment = ev["start_at"] - before
        if moment >= created:
            out[bit] = (moment, label)
    return out


def headsup_title(bit: int, start_at: float, now: float) -> str:
    """The notice title as of now, not as planned: a heads-up shown late (after sleep or a restart)
    must not say "Tomorrow" on the day itself, or "In 15 minutes" two minutes before."""
    if bit == db.HEADSUP_DAY:
        days = (datetime.fromtimestamp(start_at).date() - datetime.fromtimestamp(now).date()).days
        return "Tomorrow" if days == 1 else "Today" if days <= 0 else f"In {days} days"
    mins = max(1, round((start_at - now) / 60))
    if mins % 60 == 0:
        hours = mins // 60
        return f"In {hours} hour" + ("s" if hours > 1 else "")
    return f"In {mins} minute" + ("s" if mins > 1 else "")


def due_headsup(ev: dict, now: float) -> tuple[int, int, str] | None:
    """(the bits to record as given, the bit to show, its title), or None when nothing is due."""
    if now >= ev["start_at"]:
        return None
    due = {bit: m for bit, m in headsup_moments(ev).items() if m[0] <= now and not ev["sent"] & bit}
    if not due:
        return None
    show = max(due, key=lambda b: due[b][0])  # the latest one says the most
    return sum(due), show, headsup_title(show, ev["start_at"], now)


def take_due_headsups(now: float | None = None) -> list[tuple[dict, int, str]]:
    """Heads-ups due now, recorded as given before they are returned, so each comes once."""
    now = time.time() if now is None else now
    out = []
    # The day-before heads-up is the earliest: 8 pm the evening before is at most ~28 hours ahead.
    for ev in db.event_between(now, now + 2 * 86400):
        found = due_headsup(ev, now)
        if found and db.event_mark_sent(ev["id"], found[0]):
            out.append((ev, found[1], found[2]))
    return out


def headsup_notice(ev: dict, title: str) -> dict:
    return {"kind": "event", "title": title,
            "body": f"{ev['title']} at {spoken_time(datetime.fromtimestamp(ev['start_at']))}"}


# ---------- adding and finding ----------

def clash_text(clashes: list[dict]) -> str:
    if not clashes:
        return ""
    named = [f"'{e['title']}' at {spoken_time(datetime.fromtimestamp(e['start_at']))}" for e in clashes[:2]]
    more = len(clashes) - len(named)
    return " Heads up: it overlaps " + " and ".join(named) + (f" and {more} more" if more > 0 else "") + "."


def _resolve(value: str | None, what: str) -> datetime:
    dt = dateparse.parse_when(value or "")
    if dt is None:
        raise ToolError(f"I couldn't tell the {what} from '{value}'. Say a day and a time")
    return dt


def _resolve_end(value: str, begin: datetime) -> datetime:
    """The end, read against the start: "5 pm" with a Friday 4 pm start is Friday 5 pm, not today."""
    found = dateparse.parse_tail(" " + value.strip(" .,"), begin)
    if found and not found[0] and not found[2]:
        dt = datetime.combine(begin.date(), found[1].time())
        return dt if dt > begin else dt + timedelta(days=1)
    return _resolve(value, "end")


@tool("add_event", "Add a calendar event. start is local time as 'YYYY-MM-DD HH:MM' (or words like "
      "'Friday at 4 pm'), with no Z or time-zone offset. end is optional (default one hour later): local "
      "time in the same format as start, or just a time like '5 pm' on the start's day.",
      {"title": {"type": "string"}, "start": {"type": "string"}, "end": {"type": "string"},
       "notes": {"type": "string"}}, ["title", "start"])
async def add_event(title: str, start: str, end: str | None = None, notes: str | None = None) -> str:
    title = _title(title or "")
    if not title:
        raise ToolError("the event needs a name")
    begin = _resolve(start, "start")
    if begin < dateparse.now() - timedelta(minutes=1):
        raise ToolError(f"{spoken_when(begin.timestamp())} has already passed")
    finish = _resolve_end(end, begin) if end else begin + timedelta(seconds=DEFAULT_LENGTH)
    if finish <= begin:
        raise ToolError("the event must end after it starts")
    clashes = db.event_overlaps(begin.timestamp(), finish.timestamp())
    ev = db.event_add(title, begin.timestamp(), finish.timestamp(), (notes or "").strip()[:2000] or None)
    await bus.emit("notes.state", db.notes_state())
    return f"Added {ev['title']} {spoken_when(ev['start_at'])}." + clash_text(clashes)


RANGES = ("today", "tomorrow", "week", "upcoming")


def _range(name: str, now: datetime) -> tuple[float, float, str]:
    midnight = datetime.combine(now.date(), dtime(0, 0))
    if name == "today":
        return now.timestamp(), (midnight + timedelta(days=1)).timestamp(), "today"
    if name == "tomorrow":
        return (midnight + timedelta(days=1)).timestamp(), (midnight + timedelta(days=2)).timestamp(), "tomorrow"
    if name == "week":
        return now.timestamp(), (midnight + timedelta(days=8)).timestamp(), "this week"
    return now.timestamp(), float("inf"), "coming up"


def describe(events: list[dict], label: str, now: datetime, limit: int = 6) -> str:
    """A short spoken list: "Today you have Dentist at 4 pm and Call with Riya at 6 pm."."""
    if not events:
        return f"Nothing on your calendar {label}." if label != "coming up" else "Nothing on your calendar."
    same_day = label in ("today", "tomorrow")
    parts = []
    for e in events[:limit]:
        dt = datetime.fromtimestamp(e["start_at"])
        parts.append(f"{e['title']} at {spoken_time(dt)}" if same_day else f"{e['title']} {spoken_when(e['start_at'], now)}")
    more = len(events) - len(parts)
    listed = ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if more <= 0 \
        else ", ".join(parts) + f" and {more} more"
    lead = {"today": "Today you have", "tomorrow": "Tomorrow you have", "this week": "This week you have"}
    return f"{lead.get(label, 'Coming up:')} {listed}."


@tool("list_events", "List calendar events. range: today, tomorrow, week or upcoming.",
      {"range": {"type": "string", "enum": list(RANGES)}})
def list_events(range: str = "upcoming") -> str:  # noqa: A002 (the argument name models see)
    now = dateparse.now()
    start, end, label = _range(range if range in RANGES else "upcoming", now)
    rows = db.event_between(start, end, 50) if end != float("inf") else db.event_upcoming(start, 50)
    return describe(rows, label, now)


def find_events(title: str | None = None, event_id: int | None = None) -> list[dict]:
    """Events not over yet that match: by id, or every word of the title (whole words)."""
    if event_id is not None:
        ev = db.event_get(int(event_id))
        return [ev] if ev else []
    words = [w for w in re.findall(r"\w+", (title or "").lower()) if w not in {"the", "a", "an", "my", "with"}]
    if not words:
        return []
    out = []
    for ev in db.event_upcoming(dateparse.now().timestamp(), 200):
        have = set(re.findall(r"\w+", ev["title"].lower()))
        if all(w in have for w in words):
            out.append(ev)
    return out


def _delete_summary(args: dict) -> str:
    try:
        found = find_events(args.get("title"), args.get("event_id"))
    except (TypeError, ValueError):
        found = []
    if len(found) == 1:
        return f"Delete from the calendar:\n{found[0]['title']}, {spoken_when(found[0]['start_at'])}"
    return f"Delete from the calendar:\n{args.get('title') or args.get('event_id')}\n({len(found)} events match)"


@tool("delete_event", "Delete one calendar event, found by words in its title (or its id).",
      {"title": {"type": "string"}, "event_id": {"type": "integer"}}, model_risk="confirm",
      summary_fn=_delete_summary)
async def delete_event(title: str | None = None, event_id: int | None = None) -> str:
    found = find_events(title, event_id)
    if not found:
        raise ToolError(f"I couldn't find an event called {title or event_id}")
    if len(found) > 1:
        names = ", ".join(f"{e['title']} {spoken_when(e['start_at'])}" for e in found[:3])
        raise ToolError(f"several events match: {names}. Say which one")
    db.event_delete(found[0]["id"])
    await bus.emit("notes.state", db.notes_state())
    return f"Deleted {found[0]['title']}."
