"""Dates and times as people say them: "Friday at 4", "tomorrow at 10:30 am", "on 25 November at 3 pm".

parse_tail() finds a date and a time at the END of a sentence and returns the words before
them and the datetime. Anything unclear (no time, an impossible date, a time already past on a
day the user named) gives None, so the request goes to the AI instead of being guessed.

Rules for times said without am or pm:
- 1 to 6 mean the afternoon or evening ("at 4" is 4 pm); 7 to 11 mean the morning; 12 is noon.
- On today's date the next sensible one wins: "at 9" said at 10 am is 9 pm.
- With no date at all, a time already past today means tomorrow.
- A weekday said on that same weekday is today if the time is still ahead, else next week. The
  morning reading is kept: "Tuesday at 10" said on Tuesday afternoon is next Tuesday at 10 am.
- parse_tail_ex() also says when a bare 7 to 11 on a named day was read as the morning, so a caller
  can pick the evening from the words, or leave it to the AI.

A short weekday ("sun", "mon") counts only after "on", "next" or "this": "in the sun" is not Sunday.
Dates like 25/11 are day/month. Times are local; no time zones.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta

WEEKDAYS = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
            "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5,
            "sunday": 6, "sun": 6}
MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4, "may": 5,
          "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sept": 9, "sep": 9,
          "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12}
HOUR_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
              "ten": 10, "eleven": 11, "twelve": 12}
# Times used when only a part of the day is said: "tomorrow evening".
PERIOD_DEFAULT = {"morning": dtime(9, 0), "afternoon": dtime(14, 0), "evening": dtime(18, 0), "night": dtime(20, 0),
                  "noon": dtime(12, 0), "midday": dtime(12, 0)}


def _alt(words) -> str:
    return "|".join(sorted(words, key=len, reverse=True))


_ORD = r"(?:st|nd|rd|th)?"
DATE_RE = re.compile(
    r"(?:^|\s)(?P<all>(?:on |for )?(?:"
    r"(?P<rel>today|tonight|tomorrow|(?:the )?day after tomorrow)"
    rf"|(?P<next>next |this |coming |this coming )?(?P<wd>{_alt(WEEKDAYS)})"
    rf"|(?:the )?(?P<d1>\d{{1,2}}){_ORD}(?: of)? (?P<m1>{_alt(MONTHS)})(?:,? (?P<y1>\d{{4}}))?"
    rf"|(?P<m2>{_alt(MONTHS)}) (?:the )?(?P<d2>\d{{1,2}}){_ORD}(?:,? (?P<y2>\d{{4}}))?"
    r"|(?P<d3>\d{1,2})/(?P<m3>\d{1,2})(?:/(?P<y3>\d{4}|\d{2}))?"
    r"))$")
CLOCK_RE = re.compile(
    r"(?:^|\s)(?P<all>(?P<at>(?:at|around|@) ?)?"
    rf"(?P<h>\d{{1,2}}|{_alt(HOUR_WORDS)})(?:[:.](?P<m>\d{{2}}))?\s*"
    r"(?P<ap>[ap]\.?\s?m\b\.?|o'?\s?clock)?)$")
PERIOD_RE = re.compile(
    r"(?:^|\s)(?P<all>(?P<this>this )?(?:at |in the |around )?(?P<p>morning|afternoon|evening|night|noon|midday))$")


def now() -> datetime:
    """The current local time (tests replace this)."""
    return datetime.now()


def _year(y: str | None) -> int | None:
    if not y:
        return None
    n = int(y)
    return n + 2000 if n < 100 else n


def _date(m: re.Match, today: date) -> tuple[date, str] | None:
    """The day a date expression names, and what kind it is: "today", "weekday", "next", or "fixed"."""
    rel = m.group("rel")
    if rel:
        if rel in ("today", "tonight"):
            return today, "today"
        if rel == "tomorrow":
            return today + timedelta(days=1), "fixed"
        return today + timedelta(days=2), "fixed"
    wd = m.group("wd")
    if wd:
        delta = (WEEKDAYS[wd] - today.weekday()) % 7
        if (m.group("next") or "").strip() == "next" and delta == 0:
            return today + timedelta(days=7), "fixed"
        return today + timedelta(days=delta), "weekday" if delta == 0 else "fixed"
    for d, mo, y in (("d1", "m1", "y1"), ("d2", "m2", "y2"), ("d3", "m3", "y3")):
        if m.group(d):
            month = MONTHS[m.group(mo)] if not m.group(mo).isdigit() else int(m.group(mo))
            year = _year(m.group(y))
            try:
                day = date(year or today.year, month, int(m.group(d)))
            except ValueError:
                return None  # 31 February, 13/13
            if day < today:
                if year:
                    return None  # a named year already past
                try:
                    day = day.replace(year=today.year + 1)
                except ValueError:
                    return None  # 29 February next year
            return day, "today" if day == today else "fixed"
    return None


def _hours(clock: re.Match | None, period: str | None) -> list[dtime] | None:
    """The times meant, most likely first. More than one only when am or pm wasn't said."""
    if clock is None:
        return [PERIOD_DEFAULT[period]] if period else None
    raw = clock.group("h")
    h = HOUR_WORDS.get(raw) if raw in HOUR_WORDS else int(raw)
    mi = int(clock.group("m") or 0)
    if h > 23 or mi > 59:
        return None
    ap = (clock.group("ap") or "").replace(".", "").replace(" ", "")
    if ap in ("am", "pm"):
        if h == 0 or h > 12:
            return None
        return [dtime(h % 12 + (12 if ap == "pm" else 0), mi)]
    if period in ("noon", "midday"):
        return [dtime(12, mi)] if h == 12 else None
    if h == 0 or h >= 13 or (raw.startswith("0") and len(raw) == 2):
        return [dtime(h, mi)]  # 24-hour clock: "16:00", "09:30"
    if period == "morning":
        return [dtime(h % 12, mi)]
    if period in ("afternoon", "evening"):
        return [dtime(h % 12 + 12, mi)]
    if period == "night":
        return [dtime(h + 12, mi)] if 5 <= h <= 11 else None  # "2 at night" is unclear
    am, pm = dtime(h % 12, mi), dtime(h % 12 + 12, mi)
    if h == 12:
        return [dtime(12, mi)]
    if 7 <= h <= 11:
        return [am, pm]
    return [pm]


FULL_WEEKDAYS = {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}


def _short_weekday_alone(m: re.Match) -> bool:
    """ "in the sun", "a mon": a weekday abbreviation with no "on", "next" or "this" before it."""
    wd = m.group("wd")
    if not wd or wd in FULL_WEEKDAYS:
        return False
    return not (m.group("all").startswith("on ") or m.group("next"))


@dataclass(frozen=True)
class Parsed:
    rest: str            # the words before the date and time
    start: datetime
    has_date: bool       # a day was said
    bare: bool           # the hour was said with no am, pm, 24-hour form or part of the day
    am_guess: bool       # a bare 7 to 11 on a named day, read as the morning (it could be the evening)


def parse_tail(text: str, when: datetime | None = None) -> tuple[str, datetime, bool] | None:
    """Split "dentist on Friday at 4" into ("dentist", <Friday 16:00>, True).

    The last value says whether a date was said. None when there is no clear time."""
    found = parse_tail_ex(text, when)
    return None if found is None else (found.rest, found.start, found.has_date)


def parse_tail_ex(text: str, when: datetime | None = None) -> Parsed | None:
    """parse_tail, plus how sure the hour is."""
    when = when or now()
    s = text.lower()
    if len(s) != len(text):
        text = s  # a character changed length when lowercased: keep positions right
    end = len(s)
    date_m = clock_m = period_m = None
    for _ in range(4):
        head = s[:end].rstrip(" ,")
        end = len(head)
        if date_m is None:
            m = DATE_RE.search(head)
            if m and not _short_weekday_alone(m):
                date_m, end = m, m.start("all")
                continue
        if clock_m is None:
            m = CLOCK_RE.search(head)
            # A bare number needs "at", minutes or am/pm: "room 5" is not a time.
            if m and (m.group("at") or m.group("m") or m.group("ap")):
                clock_m, end = m, m.start("all")
                continue
        if period_m is None:
            m = PERIOD_RE.search(head)
            if m:
                period_m, end = m, m.start("all")
                continue
        break
    period = period_m.group("p") if period_m else None
    if date_m and date_m.group("rel") == "tonight":
        if period not in (None, "night", "evening"):
            return None
        period = period or "night"
    times = _hours(clock_m, period)
    if not times:
        return None

    today = when.date()
    kind = "free"
    if date_m:
        found = _date(date_m, today)
        if found is None:
            return None
        day, kind = found
    elif period_m and period_m.group("this"):
        day, kind = today, "today"  # "this evening"
    else:
        day = today

    def first_future(d: date) -> datetime | None:
        for t in times:
            dt = datetime.combine(d, t)
            if dt > when:
                return dt
        return None

    if kind == "fixed":
        start = datetime.combine(day, times[0])
    elif kind == "weekday":
        # Said on that same weekday: the usual reading (the morning for a bare 7 to 11), today if
        # still ahead, else next week. Never 10 pm tonight for "Tuesday at 10".
        start = datetime.combine(day, times[0])
        if start <= when:
            start += timedelta(days=7)
    else:
        start = first_future(day)
        if start is None:
            if kind == "today":
                return None  # "today at 9 am" said at 10: unclear
            start = datetime.combine(day + timedelta(days=7 if kind == "weekday" else 1), times[0])
    rest = text[:end].strip(" ,")
    bare = False
    if clock_m is not None and period is None:
        raw = clock_m.group("h")
        h = HOUR_WORDS.get(raw) if raw in HOUR_WORDS else int(raw)
        said_ap = re.match(r"[ap]", clock_m.group("ap") or "")
        bare = not said_ap and 1 <= h <= 12 and not (raw.startswith("0") and len(raw) == 2)
    am_guess = kind in ("fixed", "weekday") and len(times) > 1 and start.time() == times[0]
    return Parsed(rest, start, date_m is not None, bare, am_guess)


def parse_when(phrase: str, when: datetime | None = None) -> datetime | None:
    """A whole phrase that is only a date and time ("tomorrow at 4 pm"), or an ISO time ("2026-11-27 16:00")."""
    p = (phrase or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p):
        return None  # a day with no time
    # Models often add a "Z" to a local time they mean as-is; Atlas's times are always local, so a
    # bare "Z" is dropped rather than read as UTC. A real offset ("+05:30") is still converted.
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*[zZ]", p):
        p = p[:-1].rstrip()
    try:
        dt = datetime.fromisoformat(p)
        return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        pass
    found = parse_tail(" " + p.strip(" .,"), when)
    if found and not found[0]:
        return found[1]
    return None
