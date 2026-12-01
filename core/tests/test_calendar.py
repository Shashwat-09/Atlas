"""Calendar events: date parsing, the local rules, clashes, and heads-ups that come once."""

import asyncio
import time
from datetime import datetime, timedelta

import pytest

from buddy import dateparse, db
from buddy.router import rules
from buddy.tools import events, run_tool

# Tuesday 24 November 2026, 11:00.
NOW = datetime(2026, 11, 24, 11, 0)


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(dateparse, "now", lambda: NOW)


@pytest.fixture
def empty_calendar():
    db.x("DELETE FROM events")
    yield
    db.x("DELETE FROM events")


def at(text, now=NOW):
    found = dateparse.parse_tail(text, now)
    return None if found is None else (found[0], found[1])


# ---------- date parsing ----------

@pytest.mark.parametrize("text,title,when", [
    ("dentist on Friday at 4", "dentist", datetime(2026, 11, 27, 16, 0)),
    ("dentist Friday at 4 pm", "dentist", datetime(2026, 11, 27, 16, 0)),
    ("dentist at 4 on Friday", "dentist", datetime(2026, 11, 27, 16, 0)),
    ("meeting tomorrow at 10:30 am", "meeting", datetime(2026, 11, 25, 10, 30)),
    ("meeting tomorrow at 10.30", "meeting", datetime(2026, 11, 25, 10, 30)),
    ("meeting tomorrow at 16:00", "meeting", datetime(2026, 11, 25, 16, 0)),
    ("meeting tomorrow at 09:00", "meeting", datetime(2026, 11, 25, 9, 0)),
    ("call on 25 November at 3 pm", "call", datetime(2026, 11, 25, 15, 0)),
    ("call on the 25th of November at 3 p.m", "call", datetime(2026, 11, 25, 15, 0)),
    ("call on November 25th at 3pm", "call", datetime(2026, 11, 25, 15, 0)),
    ("call on 25/11 at 3 pm", "call", datetime(2026, 11, 25, 15, 0)),
    ("call on 5/1 at 3 pm", "call", datetime(2027, 1, 5, 15, 0)),  # day/month; January is next year
    ("trip on 10 March 2027 at 7 am", "trip", datetime(2027, 3, 10, 7, 0)),
    ("doctor next Monday at 9", "doctor", datetime(2026, 11, 30, 9, 0)),
    ("lunch tomorrow at noon", "lunch", datetime(2026, 11, 25, 12, 0)),
    ("lunch at noon tomorrow", "lunch", datetime(2026, 11, 25, 12, 0)),
    ("dinner tomorrow evening", "dinner", datetime(2026, 11, 25, 18, 0)),
    ("dinner tomorrow at 8 in the evening", "dinner", datetime(2026, 11, 25, 20, 0)),
    ("gym tomorrow at 7 in the morning", "gym", datetime(2026, 11, 25, 7, 0)),
    ("party tonight at 9", "party", datetime(2026, 11, 24, 21, 0)),
    ("party tonight", "party", datetime(2026, 11, 24, 20, 0)),
    ("review this evening", "review", datetime(2026, 11, 24, 18, 0)),
    ("call day after tomorrow at 5", "call", datetime(2026, 11, 26, 17, 0)),
    ("call tomorrow at four", "call", datetime(2026, 11, 25, 16, 0)),
    ("call tomorrow at 4 o'clock", "call", datetime(2026, 11, 25, 16, 0)),
    ("standup tomorrow at 12", "standup", datetime(2026, 11, 25, 12, 0)),
    ("Call with Riya, tomorrow, at 6 pm", "Call with Riya", datetime(2026, 11, 25, 18, 0)),
])
def test_parse_tail(text, title, when):
    assert at(text) == (title, when)


@pytest.mark.parametrize("text,when", [
    # Bare hours: 1-6 are afternoon, 7-11 morning.
    ("x tomorrow at 4", datetime(2026, 11, 25, 16, 0)),
    ("x tomorrow at 6", datetime(2026, 11, 25, 18, 0)),
    ("x tomorrow at 9", datetime(2026, 11, 25, 9, 0)),
    ("x tomorrow at 11:15", datetime(2026, 11, 25, 11, 15)),
    # Today at 11:00: "at 9" has passed in the morning, so 9 pm; "at 11:30" is still ahead.
    ("x today at 9", datetime(2026, 11, 24, 21, 0)),
    ("x today at 11:30", datetime(2026, 11, 24, 11, 30)),
    # No date: the next time it comes round.
    ("x at 3 pm", datetime(2026, 11, 24, 15, 0)),
    ("x at 10 am", datetime(2026, 11, 25, 10, 0)),  # past today: tomorrow
    ("x at 10", datetime(2026, 11, 24, 22, 0)),     # 10 am has passed, 10 pm hasn't
    # Tuesday said on a Tuesday: today while the time is ahead, else next week.
    ("x on Tuesday at 3 pm", datetime(2026, 11, 24, 15, 0)),
    ("x on Tuesday at 9 am", datetime(2026, 12, 1, 9, 0)),
    ("x next Tuesday at 3 pm", datetime(2026, 12, 1, 15, 0)),
    ("x on Wednesday at 3 pm", datetime(2026, 11, 25, 15, 0)),
    ("x this Friday at 3 pm", datetime(2026, 11, 27, 15, 0)),
])
def test_parse_tail_picks_the_sensible_time(text, when):
    assert at(text)[1] == when


@pytest.mark.parametrize("text", [
    "dentist on Friday",            # no time
    "dentist tomorrow",
    "dentist on Friday 4",          # a bare number needs "at"
    "room 5",
    "x today at 9 am",              # already past today
    "x on 24 November at 9 am",     # today, already past
    "x on 31 February at 3 pm",     # no such day
    "x on 13/13 at 3 pm",
    "x on 5 March 2020 at 3 pm",    # a year already past
    "x tomorrow at 25:00",
    "x tomorrow at 13 pm",
    "x tomorrow at 2 at night",     # unclear
    "x tonight in the morning",
])
def test_parse_tail_unclear_gives_none(text):
    assert at(text) is None


def test_parse_tail_keeps_the_users_casing():
    assert at("Meeting with Rahul tomorrow at 10:30 am")[0] == "Meeting with Rahul"


def test_parse_when_whole_phrases_and_iso():
    assert dateparse.parse_when("tomorrow at 4 pm") == datetime(2026, 11, 25, 16, 0)
    assert dateparse.parse_when("2026-12-01 09:30") == datetime(2026, 12, 1, 9, 30)
    assert dateparse.parse_when("2026-12-01T09:30:00") == datetime(2026, 12, 1, 9, 30)
    assert dateparse.parse_when("2026-12-01") is None  # a day with no time
    assert dateparse.parse_when("dentist tomorrow at 4") is None  # not only a time
    assert dateparse.parse_when("") is None


def test_parse_late_in_the_day_rolls_over():
    late = datetime(2026, 11, 24, 23, 30)
    assert at("x at 4", late)[1] == datetime(2026, 11, 25, 16, 0)
    assert at("x at 11 pm", late)[1] == datetime(2026, 11, 25, 23, 0)


def test_parse_new_year():
    eve = datetime(2026, 12, 31, 20, 0)
    assert at("party on 1 January at 1 pm", eve)[1] == datetime(2027, 1, 1, 13, 0)
    assert at("brunch tomorrow at 11 am", eve)[1] == datetime(2027, 1, 1, 11, 0)


# ---------- rules ----------

def _ev(title, when):
    return [("add_event", {"title": title, "start": when})]


@pytest.mark.parametrize("text,expected", [
    ("dentist on Friday at 4", _ev("Dentist", "2026-11-27 16:00")),
    ("Hey Buddy, dentist on Friday at 4.", _ev("Dentist", "2026-11-27 16:00")),
    ("add a meeting with Rahul tomorrow at 10:30 am", _ev("Meeting with Rahul", "2026-11-25 10:30")),
    ("remind me about the call on 25 November at 3 pm", _ev("Call", "2026-11-25 15:00")),
    ("I have a doctor's appointment next Monday at 9", _ev("Doctor's appointment", "2026-11-30 09:00")),
    ("I’ve got a doctor’s appointment next Monday at 9", _ev("Doctor’s appointment", "2026-11-30 09:00")),
    ("put dentist on my calendar for Friday at 4", _ev("Dentist", "2026-11-27 16:00")),
    ("add lunch with Sam to my calendar tomorrow at noon", _ev("Lunch with Sam", "2026-11-25 12:00")),
    ("schedule a call with Riya at 4 pm", _ev("Call with Riya", "2026-11-24 16:00")),
    ("please add an event for team sync on 25/11 at 16:00", _ev("Team sync", "2026-11-25 16:00")),
    ("remind me of the standup tomorrow at 9", _ev("Standup", "2026-11-25 09:00")),
    ("there's a party tonight at 9", _ev("Party", "2026-11-24 21:00")),
])
def test_event_rules(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("text", [
    "dentist on Friday",                 # no time: the AI asks
    "dentist at 4",                      # no day and no introduction
    "I have a meeting at 4",             # "I have" needs a day too
    "I will be late tomorrow at 9",      # not an event
    "I have to go tomorrow at 9",
    "remind me to call mom at 5 pm",     # a reminder at that time, not an event
    "add a todo buy milk tomorrow at 4",
    "add milk to my todo list tomorrow at 4",
    "is there a meeting tomorrow at 4",  # a question
    "add a meeting with Rahul tomorrow", # no time
    "add a meeting on 31 February at 3 pm",
    "Tuesday standup at 9",              # the day first: left to the AI
])
def test_event_rules_leave_unclear_to_the_ai(text):
    steps = rules.parse(text)
    assert not steps or all(name != "add_event" for name, _ in steps)


def test_event_rules_dont_break_other_commands():
    assert rules.parse("search for flights on friday at 4") == [
        ("web_search", {"query": "flights on friday at 4", "engine": "google"})]
    assert rules.parse("remind me in 20 minutes to call mom") == [
        ("set_timer", {"duration": "20 minutes", "label": "call mom"})]
    assert rules.parse("add a todo buy milk") == [("add_todo", {"text": "buy milk"})]
    assert rules.parse("what time is it") == [("current_time", {})]


@pytest.mark.parametrize("text,rng", [
    ("what's on my calendar today", "today"),
    ("What’s on my calendar today?", "today"),
    ("what is on my calendar tomorrow", "tomorrow"),
    ("what's on my calendar this week", "week"),
    ("what's on my calendar", "upcoming"),
    ("show me my schedule for tomorrow", "tomorrow"),
    ("check my calendar", "upcoming"),
    ("what's on today", "today"),
    ("what's on tonight", "today"),
    ("what's coming up", "upcoming"),
    ("what do I have tomorrow", "tomorrow"),
    ("do I have any meetings today", "today"),
    ("do I have anything this week", "week"),
    ("any events tomorrow", "tomorrow"),
    ("my agenda for the week", "week"),
])
def test_agenda_rules(text, rng):
    assert rules.parse(text) == [("list_events", {"range": rng})]


def test_agenda_vague_question_goes_to_the_ai():
    assert rules.parse("what do I have") is None
    assert rules.parse("what's on netflix") is None


# ---------- clashes and the tools ----------

def _ts(dt):
    return dt.timestamp()


def run(coro):
    return asyncio.run(coro)


def test_add_event_reports_a_clash(empty_calendar):
    db.event_add("Call with Riya", _ts(datetime(2026, 11, 27, 16, 0)), _ts(datetime(2026, 11, 27, 17, 0)))
    reply = run(run_tool("add_event", {"title": "Dentist", "start": "2026-11-27 16:30"}))
    assert reply == "Added Dentist on Friday at 4:30 pm. Heads up: it overlaps 'Call with Riya' at 4 pm."
    ev = [e for e in db.event_upcoming(_ts(NOW), 10) if e["title"] == "Dentist"][0]
    assert ev["end_at"] - ev["start_at"] == 3600  # one hour by default


def test_add_event_back_to_back_is_no_clash(empty_calendar):
    db.event_add("Call", _ts(datetime(2026, 11, 27, 15, 0)), _ts(datetime(2026, 11, 27, 16, 0)))
    reply = run(run_tool("add_event", {"title": "Dentist", "start": "2026-11-27 16:00"}))
    assert reply == "Added Dentist on Friday at 4 pm."


def test_overlap_detection(empty_calendar):
    a = db.event_add("A", 1000, 2000)
    assert [e["id"] for e in db.event_overlaps(1500, 2500)] == [a["id"]]
    assert [e["id"] for e in db.event_overlaps(500, 1001)] == [a["id"]]
    assert [e["id"] for e in db.event_overlaps(1200, 1300)] == [a["id"]]  # inside
    assert [e["id"] for e in db.event_overlaps(900, 2100)] == [a["id"]]   # around
    assert db.event_overlaps(2000, 3000) == []
    assert db.event_overlaps(0, 1000) == []
    assert db.event_overlaps(1500, 2500, exclude_id=a["id"]) == []


def test_clash_text_names_at_most_two():
    evs = [{"title": t, "start_at": _ts(datetime(2026, 11, 27, 16, m))} for t, m in (("A", 0), ("B", 30), ("C", 45))]
    assert events.clash_text(evs) == " Heads up: it overlaps 'A' at 4 pm and 'B' at 4:30 pm and 1 more."


def test_add_event_rejects_bad_times(empty_calendar):
    assert run(run_tool("add_event", {"title": "X", "start": "someday"})).startswith("Error: I couldn't tell")
    assert "already passed" in run(run_tool("add_event", {"title": "X", "start": "2026-11-24 09:00"}))
    assert "end after" in run(run_tool("add_event", {"title": "X", "start": "2026-11-25 10:00",
                                                     "end": "2026-11-25 09:00"}))
    assert run(run_tool("add_event", {"title": "  ", "start": "2026-11-25 10:00"})).startswith("Error")
    assert db.event_upcoming(_ts(NOW)) == []


def test_add_event_accepts_words_and_an_end(empty_calendar):
    reply = run(run_tool("add_event", {"title": "review", "start": "tomorrow at 2 pm", "end": "tomorrow at 4 pm"}))
    assert reply == "Added Review tomorrow at 2 pm."
    ev = db.event_upcoming(_ts(NOW))[0]
    assert ev["end_at"] - ev["start_at"] == 2 * 3600


def test_list_events(empty_calendar):
    db.event_add("Dentist", _ts(datetime(2026, 11, 24, 16, 0)), _ts(datetime(2026, 11, 24, 17, 0)))
    db.event_add("Call with Riya", _ts(datetime(2026, 11, 24, 18, 30)), _ts(datetime(2026, 11, 24, 19, 0)))
    db.event_add("Standup", _ts(datetime(2026, 11, 25, 9, 0)), _ts(datetime(2026, 11, 25, 9, 15)))
    db.event_add("Old", _ts(datetime(2026, 11, 24, 8, 0)), _ts(datetime(2026, 11, 24, 9, 0)))  # over
    assert events.list_events("today") == "Today you have Dentist at 4 pm and Call with Riya at 6:30 pm."
    assert events.list_events("tomorrow") == "Tomorrow you have Standup at 9 am."
    assert events.list_events("week") == ("This week you have Dentist today at 4 pm, Call with Riya today at 6:30 pm "
                                          "and Standup tomorrow at 9 am.")
    db.x("DELETE FROM events WHERE title != 'Old'")
    assert events.list_events("today") == "Nothing on your calendar today."
    assert events.list_events("upcoming") == "Nothing on your calendar."


def test_rule_answers_the_calendar_question_locally(empty_calendar):
    db.event_add("Dentist", _ts(datetime(2026, 11, 24, 16, 0)), _ts(datetime(2026, 11, 24, 17, 0)))
    steps = rules.parse("what's on my calendar today")
    assert run(run_tool(*steps[0])) == "Today you have Dentist at 4 pm."


def test_delete_event_by_title(empty_calendar):
    db.event_add("Call with Riya", _ts(datetime(2026, 11, 27, 16, 0)), _ts(datetime(2026, 11, 27, 17, 0)))
    db.event_add("Dentist", _ts(datetime(2026, 11, 27, 10, 0)), _ts(datetime(2026, 11, 27, 11, 0)))
    assert run(run_tool("delete_event", {"title": "riya"})) == "Deleted Call with Riya."
    assert [e["title"] for e in db.event_upcoming(_ts(NOW))] == ["Dentist"]
    assert run(run_tool("delete_event", {"title": "gym"})).startswith("Error: I couldn't find")


def test_delete_event_with_several_matches_asks(empty_calendar):
    db.event_add("Call with Riya", _ts(datetime(2026, 11, 27, 16, 0)), _ts(datetime(2026, 11, 27, 17, 0)))
    db.event_add("Call with Sam", _ts(datetime(2026, 11, 28, 16, 0)), _ts(datetime(2026, 11, 28, 17, 0)))
    assert "several events match" in run(run_tool("delete_event", {"title": "call"}))
    assert len(db.event_upcoming(_ts(NOW))) == 2


def test_model_delete_needs_a_confirm_card(empty_calendar, monkeypatch):
    from buddy import confirm

    db.event_add("Dentist", _ts(datetime(2026, 11, 27, 16, 0)), _ts(datetime(2026, 11, 27, 17, 0)))
    asked = []

    async def deny(title, detail, **kw):
        asked.append((title, detail))
        return "deny"

    monkeypatch.setattr(confirm, "ask", deny)
    assert run(run_tool("delete_event", {"title": "dentist"}, initiated_by="voice+model")) == \
        "The user declined this action."
    assert asked and "Dentist, on Friday at 4 pm" in asked[0][1]
    assert len(db.event_upcoming(_ts(NOW))) == 1
    # Adding and listing stay safe for a model.
    assert run(run_tool("list_events", {"range": "week"}, initiated_by="voice+model")).startswith("This week")
    assert len(asked) == 1


def test_free_ai_and_claude_get_the_tools():
    from buddy.router.router import FREE_TOOLS
    from buddy.tools import TOOLS
    from buddy.tools.registry import OUTBOUND

    for name in ("add_event", "list_events", "delete_event"):
        assert name in FREE_TOOLS and name in TOOLS
    assert TOOLS["delete_event"].model_risk == "confirm"
    assert TOOLS["add_event"].model_risk == "safe" and TOOLS["list_events"].model_risk == "safe"
    assert "add_event" in OUTBOUND  # after reading untrusted text, a model must ask first


def test_notes_state_lists_the_next_five(empty_calendar, monkeypatch):
    base = datetime.now() + timedelta(days=1)
    for i in range(7):
        db.event_add(f"E{i}", (base + timedelta(hours=i)).timestamp(), (base + timedelta(hours=i, minutes=30)).timestamp())
    db.event_add("Over", (datetime.now() - timedelta(hours=2)).timestamp(), (datetime.now() - timedelta(hours=1)).timestamp())
    assert [e["title"] for e in db.notes_state()["events"]] == ["E0", "E1", "E2", "E3", "E4"]


# ---------- heads-ups ----------

def _event(start, created, sent=0):
    return {"id": 1, "title": "Dentist", "start_at": _ts(start), "end_at": _ts(start) + 3600,
            "created_at": _ts(created), "sent": sent}


def test_headsup_moments_for_an_event_added_days_ahead():
    ev = _event(datetime(2026, 11, 27, 16, 0), datetime(2026, 11, 24, 11, 0))
    m = events.headsup_moments(ev)
    assert m[db.HEADSUP_DAY] == (_ts(datetime(2026, 11, 26, 20, 0)), "Tomorrow")
    assert m[db.HEADSUP_HOUR] == (_ts(datetime(2026, 11, 27, 15, 0)), "In 1 hour")
    assert m[db.HEADSUP_QUARTER] == (_ts(datetime(2026, 11, 27, 15, 45)), "In 15 minutes")


def test_headsup_added_after_8pm_comes_the_same_morning():
    ev = _event(datetime(2026, 11, 25, 16, 0), datetime(2026, 11, 24, 22, 0))
    assert events.headsup_moments(ev)[db.HEADSUP_DAY] == (_ts(datetime(2026, 11, 25, 8, 0)), "Today")


def test_headsup_added_the_same_day_skips_the_day_one():
    ev = _event(datetime(2026, 11, 24, 16, 0), datetime(2026, 11, 24, 11, 0))
    assert db.HEADSUP_DAY not in events.headsup_moments(ev)


def test_headsup_added_shortly_before_skips_what_already_passed():
    ev = _event(datetime(2026, 11, 24, 16, 0), datetime(2026, 11, 24, 15, 30))
    m = events.headsup_moments(ev)
    assert db.HEADSUP_HOUR not in m and db.HEADSUP_QUARTER in m


def test_due_headsup_in_order():
    ev = _event(datetime(2026, 11, 27, 16, 0), datetime(2026, 11, 24, 11, 0))
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 26, 19, 59))) is None
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 26, 20, 0))) == (db.HEADSUP_DAY, db.HEADSUP_DAY, "Tomorrow")
    ev["sent"] = db.HEADSUP_DAY
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 27, 14, 0))) is None
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 27, 15, 0))) == (db.HEADSUP_HOUR, db.HEADSUP_HOUR, "In 1 hour")
    ev["sent"] |= db.HEADSUP_HOUR
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 27, 15, 45)))[1:] == (db.HEADSUP_QUARTER, "In 15 minutes")
    # A minute late (a tick, a busy laptop): the title says what is true now.
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 27, 15, 46)))[1:] == (db.HEADSUP_QUARTER, "In 14 minutes")
    ev["sent"] |= db.HEADSUP_QUARTER
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 27, 15, 50))) is None


def test_due_headsup_after_sleep_shows_only_the_latest_and_none_once_started():
    ev = _event(datetime(2026, 11, 27, 16, 0), datetime(2026, 11, 24, 11, 0))
    bits, show, title = events.due_headsup(ev, _ts(datetime(2026, 11, 27, 15, 50)))
    assert bits == db.HEADSUP_DAY | db.HEADSUP_HOUR | db.HEADSUP_QUARTER
    assert (show, title) == (db.HEADSUP_QUARTER, "In 10 minutes")
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 27, 16, 0))) is None


def test_take_due_headsups_gives_each_once_and_survives_a_restart(empty_calendar):
    start = datetime(2026, 11, 27, 16, 0)
    ev = db.event_add("Dentist", _ts(start), _ts(start) + 3600, created_at=_ts(NOW))
    got = events.take_due_headsups(_ts(datetime(2026, 11, 27, 15, 0)))
    assert [(e["id"], bit, title) for e, bit, title in got] == [(ev["id"], db.HEADSUP_HOUR, "In 1 hour")]
    assert events.take_due_headsups(_ts(datetime(2026, 11, 27, 15, 0, 10))) == []
    # A restart: a new connection reads what was recorded.
    path = db.config.DB_PATH
    db.close()
    db.connect(path)
    assert events.take_due_headsups(_ts(datetime(2026, 11, 27, 15, 1))) == []
    got = events.take_due_headsups(_ts(datetime(2026, 11, 27, 15, 45)))
    assert [(bit, title) for _, bit, title in got] == [(db.HEADSUP_QUARTER, "In 15 minutes")]
    assert events.take_due_headsups(_ts(datetime(2026, 11, 27, 15, 46))) == []
    assert db.event_get(ev["id"])["sent"] == db.HEADSUP_DAY | db.HEADSUP_HOUR | db.HEADSUP_QUARTER


def test_event_mark_sent_only_once(empty_calendar):
    ev = db.event_add("X", 1000, 2000)
    assert db.event_mark_sent(ev["id"], db.HEADSUP_HOUR) is True
    assert db.event_mark_sent(ev["id"], db.HEADSUP_HOUR) is False


def test_headsup_notice():
    ev = _event(datetime(2026, 11, 27, 16, 30), NOW)
    assert events.headsup_notice(ev, "In 15 minutes") == {"kind": "event", "title": "In 15 minutes",
                                                          "body": "Dentist at 4:30 pm"}


def test_scheduler_notifies_and_speaks_the_15_minute_one(empty_calendar, monkeypatch):
    from buddy import __main__ as main
    from buddy.api import STATE
    from buddy.bus import bus

    soon = datetime.now() + timedelta(minutes=10)
    db.event_add("Dentist", soon.timestamp(), soon.timestamp() + 3600, created_at=(soon - timedelta(days=3)).timestamp())
    emitted, said = [], []

    async def emit(kind, payload=None):
        emitted.append((kind, payload))

    class Speaker:
        def say(self, text):
            said.append(text)

    class Voice:
        speaker = Speaker()

    monkeypatch.setattr(bus, "emit", emit)
    monkeypatch.setitem(STATE, "voice", Voice())
    db.set_setting("voice.speak_replies", True)
    run(main.event_headsups())
    notices = [p for k, p in emitted if k == "notify"]
    # The event starts in 10 minutes: the (late) quarter heads-up says what is true now, aloud too.
    assert len(notices) == 1 and notices[0]["kind"] == "event" and notices[0]["title"] == "In 10 minutes"
    assert said == ["In 10 minutes: Dentist."]
    run(main.event_headsups())  # nothing twice
    assert len([1 for k, _ in emitted if k == "notify"]) == 1 and len(said) == 1


def test_scheduler_stays_quiet_when_replies_are_not_spoken(empty_calendar, monkeypatch):
    from buddy import __main__ as main
    from buddy.api import STATE
    from buddy.bus import bus

    soon = datetime.now() + timedelta(minutes=10)
    db.event_add("Dentist", soon.timestamp(), soon.timestamp() + 3600, created_at=(soon - timedelta(days=3)).timestamp())
    said = []

    async def emit(kind, payload=None):
        pass

    class Voice:
        class speaker:
            @staticmethod
            def say(text):
                said.append(text)

    monkeypatch.setattr(bus, "emit", emit)
    monkeypatch.setitem(STATE, "voice", Voice())
    db.set_setting("voice.speak_replies", False)
    try:
        run(main.event_headsups())
    finally:
        db.set_setting("voice.speak_replies", True)
    assert said == []


def test_scheduler_refreshes_the_notch_when_an_event_ends(empty_calendar, monkeypatch):
    from buddy import __main__ as main
    from buddy.bus import bus

    emitted = []

    async def emit(kind, payload=None):
        emitted.append(kind)

    monkeypatch.setattr(bus, "emit", emit)
    ids = run(main.event_headsups([999]))
    assert ids == [] and emitted == ["notes.state"]
    emitted.clear()
    run(main.event_headsups([]))
    assert emitted == []


def test_migration_adds_the_events_table_to_an_old_database(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, conversation_id TEXT, role TEXT, content TEXT, "
                "tier TEXT, created_at REAL)")
    old.commit()
    old.close()
    keep = db.config.DB_PATH
    db.close()
    try:
        conn = db.connect(path)
        assert conn.execute("PRAGMA user_version").fetchone()[0] >= 1  # 2 since conversations (chat window)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(events)")}
        assert {"title", "start_at", "end_at", "notes", "sent", "created_at"} <= cols
    finally:
        db.close()
        db.connect(keep)


# ---------- review fixes ----------

# Tuesday 24 November 2026, 15:30.
AFTERNOON = datetime(2026, 11, 24, 15, 30)


@pytest.fixture
def afternoon(monkeypatch):
    monkeypatch.setattr(dateparse, "now", lambda: AFTERNOON)


@pytest.mark.parametrize("text", [
    "Cancel my meeting tomorrow at 4.", "Delete the meeting tomorrow at 4", "Remove my meeting tomorrow at 4",
    "Move my meeting to tomorrow at 5", "Reschedule the dentist to Friday at 4", "Postpone the call to tomorrow at 5",
    "Push the standup to tomorrow at 11", "Don't add the meeting tomorrow at 4", "Not the meeting tomorrow at 4",
    "Clear my meeting tomorrow at 4", "Shift the call to Friday at 3 pm",
])
def test_cancel_move_and_negated_requests_never_add_an_event(afternoon, text):
    steps = rules.parse(text)
    assert not steps or all(name != "add_event" for name, _ in steps)


@pytest.mark.parametrize("text,when", [
    ("Dinner tomorrow at 8", "2026-11-25 20:00"),
    ("Dinner with my wife tomorrow at 8", "2026-11-25 20:00"),
    ("I have a date with my girlfriend tomorrow at 8", "2026-11-25 20:00"),
    ("Movie on Friday at 9", "2026-11-27 21:00"),
    ("Standup tomorrow at 9", "2026-11-25 09:00"),       # a daytime event keeps the morning
    ("Breakfast tomorrow at 8", "2026-11-25 08:00"),
])
def test_bare_7_to_11_on_a_named_day_follows_the_event(afternoon, text, when):
    [(name, args)] = rules.parse(text)
    assert name == "add_event" and args["start"] == when


def test_bare_7_to_11_with_no_clue_goes_to_the_ai(afternoon):
    steps = rules.parse("I have plans tomorrow at 7")
    assert not steps or all(name != "add_event" for name, _ in steps)


@pytest.mark.parametrize("text", ["Wake me up tomorrow at 6.", "Get me up tomorrow at 6", "wake up tomorrow at 7",
                                  "Alarm tomorrow at 6", "Breakfast tomorrow at 6"])
def test_wake_up_is_not_an_evening_event(afternoon, text):
    steps = rules.parse(text)
    assert not steps or all(name != "add_event" for name, _ in steps)


def test_bare_1_to_6_stays_afternoon_for_ordinary_events(afternoon):
    assert rules.parse("Yoga tomorrow at 6") == _ev("Yoga", "2026-11-25 18:00")


@pytest.mark.parametrize("text", [
    "Put the laptop to sleep at 11", "Schedule shutdown at 11", "Create a folder at 5", "Put on some music at 5",
    "Put the kettle on at 5", "Add Rahul to the meeting at 5", "Set up the lights at 7 pm",
])
def test_device_commands_are_not_events(afternoon, text):
    steps = rules.parse(text)
    assert not steps or all(name != "add_event" for name, _ in steps)


def test_verb_introduction_with_no_day_needs_a_calendar_cue(afternoon):
    assert rules.parse("schedule a call with Riya at 4 pm") == _ev("Call with Riya", "2026-11-24 16:00")
    assert rules.parse("put gardening on my calendar at 5 pm") == _ev("Gardening", "2026-11-24 17:00")
    steps = rules.parse("put gardening at 5 pm")
    assert not steps or all(name != "add_event" for name, _ in steps)


def test_weekday_said_that_same_day_keeps_the_morning():
    assert at("x Tuesday at 10", AFTERNOON)[1] == datetime(2026, 12, 1, 10, 0)
    assert at("x on Tuesday at 9", AFTERNOON)[1] == datetime(2026, 12, 1, 9, 0)
    assert at("x on Tuesday at 5", AFTERNOON)[1] == datetime(2026, 11, 24, 17, 0)  # still ahead today


def test_two_events_in_one_sentence_go_to_the_ai(afternoon):
    steps = rules.parse("Meeting on Monday at 9 a.m. and Tuesday at 10.")
    assert not steps or all(name != "add_event" for name, _ in steps)
    assert rules.parse("Meeting Tuesday at 10") == _ev("Meeting", "2026-12-01 10:00")


@pytest.mark.parametrize("text", [
    "See you tomorrow at 4.", "Let's meet tomorrow at 4.", "Meet me tomorrow at 4.", "Picnic in the sun at 4.",
    "I have a doubt about tomorrow at 4", "Remind me about it tomorrow at 5", "Talk to you tomorrow at 4",
])
def test_conversation_is_not_an_event(afternoon, text):
    steps = rules.parse(text)
    assert not steps or all(name != "add_event" for name, _ in steps)


def test_trailing_is_dropped_from_the_title(afternoon):
    assert rules.parse("My meeting is tomorrow at 4") == _ev("Meeting", "2026-11-25 16:00")


def test_short_weekday_needs_on():
    assert at("picnic in the sun at 4", AFTERNOON) == ("picnic in the sun", datetime(2026, 11, 24, 16, 0))
    assert at("dentist on sun at 4", AFTERNOON)[1] == datetime(2026, 11, 29, 16, 0)
    assert at("dentist sunday at 4", AFTERNOON)[1] == datetime(2026, 11, 29, 16, 0)


def test_late_headsup_titles_say_what_is_true_now():
    # Added Monday afternoon for Tuesday 3 pm; the laptop slept from 7 pm Monday to 7 am Tuesday.
    ev = _event(datetime(2026, 11, 25, 15, 0), datetime(2026, 11, 24, 14, 0))
    bits, show, title = events.due_headsup(ev, _ts(datetime(2026, 11, 25, 7, 0)))
    assert (show, title) == (db.HEADSUP_DAY, "Today")
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 24, 20, 0)))[2] == "Tomorrow"
    # Woken 2 minutes before the start: not "In 15 minutes".
    ev["sent"] = db.HEADSUP_DAY | db.HEADSUP_HOUR
    assert events.due_headsup(ev, _ts(datetime(2026, 11, 25, 14, 58)))[2] == "In 2 minutes"
    assert events.headsup_title(db.HEADSUP_HOUR, _ts(datetime(2026, 11, 25, 15, 0)),
                                _ts(datetime(2026, 11, 25, 14, 0))) == "In 1 hour"
    assert events.headsup_title(db.HEADSUP_QUARTER, 600.0, 540.0) == "In 1 minute"


def test_undo_restore_never_repeats_a_headsup_already_due(empty_calendar):
    from buddy import api

    start = time.time() + 30 * 60  # in 30 minutes: the day and hour heads-ups are already past
    created = start - 3 * 86400
    ev = {"title": "Dentist", "start_at": start, "end_at": start + 3600, "created_at": created, "sent": 0}
    run(api._handle_client_msg(None, {"type": "event.restore", "payload": {"event": ev}}, "notch"))
    [row] = db.event_upcoming(time.time())
    assert row["sent"] & db.HEADSUP_DAY and row["sent"] & db.HEADSUP_HOUR
    assert not row["sent"] & db.HEADSUP_QUARTER  # still to come
    assert events.take_due_headsups(time.time()) == []


def test_add_event_end_is_read_against_the_start(empty_calendar):
    reply = run(run_tool("add_event", {"title": "Review", "start": "Friday at 4 pm", "end": "5 pm"}))
    assert reply == "Added Review on Friday at 4 pm."
    ev = db.event_upcoming(_ts(NOW))[0]
    assert ev["end_at"] - ev["start_at"] == 3600
    db.x("DELETE FROM events")
    run(run_tool("add_event", {"title": "Late", "start": "Friday at 11 pm", "end": "1 am"}))
    ev = db.event_upcoming(_ts(NOW))[0]
    assert ev["end_at"] - ev["start_at"] == 2 * 3600  # past midnight: the next day


def test_iso_time_with_z_is_local():
    assert dateparse.parse_when("2026-11-25T16:00:00Z") == datetime(2026, 11, 25, 16, 0)
    assert dateparse.parse_when("2026-11-25 16:00Z") == datetime(2026, 11, 25, 16, 0)
