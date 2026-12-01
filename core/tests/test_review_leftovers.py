"""Leftovers from the 1 Dec 2026 review, each with the case that showed it.

(a) "write me a poem in notepad" asks for text to be written: the AI writes it, then types it. It was
    typed as "me a poem". Passwords are never typed, by the rules or by an AI.
(b) "latest from Mom" is about someone the user knows, not web news.
(c) "No" in a save-changes dialog throws work away, so it asks.
(d) A card's summary (which may ask File Explorer or a window, for seconds) never blocks the event loop.
(The voice model download, (e), is in test_only_my_voice.py.)
"""

from __future__ import annotations

import asyncio
import dataclasses
import time

import pytest

from buddy import confirm
from buddy.router import rules
from buddy.router.router import Router
from buddy.tools import registry, screen
from test_screen import NOTEPAD, FakeUia, _dialog, fake_apps  # noqa: F401  (fake_apps is a fixture)

# ------------------------------------------------------------------ (a) writing vs typing

WRITE_FOR_ME = ["write me a poem in notepad", "write me an email in outlook", "write him a message in whatsapp",
                "type me a summary in notepad", "write poem in notepad", "write her a short note in notepad",
                "write ravi a reply in whatsapp", "write birthday email in outlook", "Write me a poem in Notepad."]


@pytest.mark.parametrize("text", WRITE_FOR_ME)
def test_a_description_of_what_to_write_is_never_typed_as_it_is(fake_apps, text):
    steps = rules.parse(text)
    assert not steps or not any(n == "type_into" for n, _ in steps), steps
    assert rules.described(rules.clean(text).lower().split(" ", 1)[1].rsplit(" in ", 1)[0])


@pytest.mark.parametrize("text,expected", [
    ("type hello in notepad", {"text": "hello", "app": "notepad"}),
    ("type hi in notepad", {"text": "hi", "app": "notepad"}),
    ("write hello world in notepad", {"text": "hello world", "app": "notepad"}),
    ("type 'see you at 5' in notepad", {"text": "see you at 5", "app": "notepad"}),
    ("type \"write me a poem\" in notepad", {"text": "write me a poem", "app": "notepad"}),
    ("type 'forgot password' in the search box", {"text": "forgot password", "field": "search box"}),
])
def test_short_plain_or_quoted_text_is_still_typed_as_said(fake_apps, text, expected):
    assert rules.parse(text) == [("type_into", expected)]


@pytest.fixture
def ai(monkeypatch):
    """The free AI, faked: records what it was asked, and nothing is typed or clicked for real."""
    asked: list[str] = []

    async def free(self, text, conv, source, allow_escalate=True):
        asked.append(text)
        return "AI wrote it", "free"
    monkeypatch.setattr(Router, "_free", free)
    ran = []
    for name in ("type_into", "type_text", "click"):
        monkeypatch.setitem(registry.TOOLS, name, dataclasses.replace(
            registry.TOOLS[name], func=lambda **a: ran.append(a) or "typed"))
    return {"asked": asked, "ran": ran}


@pytest.mark.parametrize("text", WRITE_FOR_ME[:5])
async def test_writing_requests_go_to_the_ai_which_writes_then_types(fake_apps, ai, text):
    assert await Router().handle(text, source="notch") == "AI wrote it"
    assert ai["asked"] and ai["ran"] == []  # nothing typed by the rules


@pytest.mark.parametrize("text", [
    "enter a password in the box", "type my password in the box", "type hello in the password box",
    "enter my otp", "fill in the PIN", "type my card number in the box", "search box mein password likho",
    "OTP daal do",
])
async def test_passwords_are_never_typed(fake_apps, ai, text):
    assert rules.secret_typing(rules.clean(text))
    steps = rules.parse(text)
    assert not steps or not any(n in ("type_into", "type_text") for n, _ in steps), steps
    assert await Router().handle(text, source="notch") == rules.SECRET_TYPING
    assert ai["asked"] == [] and ai["ran"] == []


@pytest.mark.parametrize("text", ["write an email about my password in outlook", "type 'forgot password' in the search box",
                                  "password ke baare mein email likho", "type hello in notepad"])
def test_writing_about_a_password_is_not_typing_one(text):
    assert not rules.secret_typing(rules.clean(text))


# ------------------------------------------------------------------ (b) news from someone the user knows

@pytest.mark.parametrize("text", ["latest from mom", "latest from ravi", "what's the latest from priya",
                                  "latest update from ravi", "any news from mom", "what's the latest from my brother",
                                  "any updates from dad today"])
async def test_news_from_someone_the_user_knows_goes_to_the_ai(ai, text):
    steps = rules.parse(text)
    assert not steps or not any(n == "web_answer" for n, _ in steps), steps
    assert await Router().handle(text, source="notch") == "AI wrote it"
    assert ai["asked"]


@pytest.mark.parametrize("text", ["latest news", "what's the latest from isro", "latest news from apple",
                                  "latest news about ISRO"])
def test_public_news_is_still_looked_up(text):
    assert [n for n, _ in rules.parse(text) or []] == ["web_answer"]


# ------------------------------------------------------------------ (c) "No" to saving

def test_no_in_a_save_changes_dialog_asks(monkeypatch):
    monkeypatch.setattr(screen.windows, "front_window", lambda: NOTEPAD)
    monkeypatch.setattr(screen, "Uia", FakeUia(_dialog("Do you want to save changes to a.txt?", "Save", "Don't Save",
                                                       "Cancel", "No")))
    assert screen._click_risk({"target": "No"}) == "confirm"
    assert screen._click_risk({"target": "Cancel"}) == "safe"
    assert "throws away unsaved changes" in screen._click_summary({"target": "No"})


@pytest.mark.parametrize("question", ["Your changes may not be saved.", "Unsaved work will be lost. Continue?",
                                      "Discard this draft?"])
def test_yes_to_losing_work_asks(monkeypatch, question):
    monkeypatch.setattr(screen.windows, "front_window", lambda: NOTEPAD)
    monkeypatch.setattr(screen, "Uia", FakeUia(_dialog(question, "OK", "Cancel")))
    assert screen.RISKY_QUESTION.search(screen.norm(question))
    assert screen._click_risk({"target": "OK"}) == "confirm"


def test_no_to_a_harmless_question_runs(monkeypatch):
    monkeypatch.setattr(screen.windows, "front_window", lambda: NOTEPAD)
    monkeypatch.setattr(screen, "Uia", FakeUia(_dialog("Do you want to delete these 3 files?", "Yes", "No")))
    assert screen._click_risk({"target": "No"}) == "safe"


def test_no_when_the_question_cant_be_read_asks(monkeypatch):
    monkeypatch.setattr(screen.windows, "front_window", lambda: NOTEPAD)

    class Broken(FakeUia):
        def snapshot(self, root, limit=5000):
            raise OSError("the window went away")
    monkeypatch.setattr(screen, "Uia", Broken([]))
    assert screen._click_risk({"target": "No"}) == "confirm"


# ------------------------------------------------------------------ (d) the card never blocks the loop

async def test_a_slow_card_summary_does_not_block_the_event_loop(monkeypatch):
    def slow_summary(a):
        time.sleep(0.4)  # File Explorer over COM, a window over UI Automation
        return "Read this file"

    def slow_risk(a):
        time.sleep(0.2)
        return "confirm"
    monkeypatch.setitem(registry.TOOLS, "summarize_file", dataclasses.replace(
        registry.TOOLS["summarize_file"], func=lambda **a: "summary", summary_fn=slow_summary, risk_fn=slow_risk))
    shown = []

    async def allow(title, detail, **kw):
        shown.append(detail)
        return "allow"
    monkeypatch.setattr(confirm, "ask", allow)
    ticks = 0

    async def ticker():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.02)
            ticks += 1
    t = asyncio.create_task(ticker())
    try:
        out = await registry.run_tool("summarize_file", {"which": "selected"}, "voice")
    finally:
        t.cancel()
    assert out == "summary" and shown == ["Read this file"]
    assert ticks >= 15  # the loop kept running through 0.6 s of blocking work
