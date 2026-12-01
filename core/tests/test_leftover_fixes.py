"""Leftovers from the review: case-only renames, whole-word forget, precise close_app."""
from types import SimpleNamespace

import pytest

from buddy import db, memory
from buddy.tools import apps, files
from buddy.tools.registry import ToolError


def test_case_only_rename_is_allowed(tmp_path, monkeypatch):
    src = tmp_path / "notes.txt"
    src.write_text("hi", encoding="utf-8")
    monkeypatch.setattr(files, "resolve_path", lambda p, **k: tmp_path / p if not str(p).startswith(str(tmp_path)) else __import__("pathlib").Path(p))
    monkeypatch.setattr(files, "_protected", lambda p: False)
    monkeypatch.setattr(files, "_move_dest", lambda s, d: tmp_path / d)
    out = files.move_file(str(src), "Notes.txt")
    assert "Moved" in out and (tmp_path / "Notes.txt").exists()
    other = tmp_path / "other.txt"
    other.write_text("x", encoding="utf-8")
    with pytest.raises(ToolError, match="already exists"):
        files.move_file(str(other), "Notes.txt")


@pytest.fixture
def facts():
    db.connect()
    db.set_setting("memory.facts", ["My car is a red Swift", "I collect old cards", "Oscar is my cat"])
    yield
    db.set_setting("memory.facts", [])


async def test_forget_matches_whole_words(facts):
    assert await memory.forget("car") == "Forgotten"
    assert memory.facts() == ["I collect old cards", "Oscar is my cat"]


async def test_forget_several_asks_first(facts, monkeypatch):
    db.set_setting("memory.facts", ["Mom likes tea", "Mom's birthday is in May", "Dad likes coffee"])
    asked = []

    async def deny(title, detail, **k):
        asked.append(detail)
        return "deny"
    monkeypatch.setattr("buddy.confirm.ask", deny)
    assert "nothing was forgotten" in await memory.forget("mom")
    assert len(memory.facts()) == 3 and "Mom likes tea" in asked[0]


async def test_forget_filler_only_matches_nothing(facts):
    with pytest.raises(ToolError):
        await memory.forget("all of it")


def _win(proc, title, hwnd=1):
    return SimpleNamespace(proc=proc, title=title, hwnd=hwnd)


def test_close_app_by_title_word_closes_only_that_window(monkeypatch):
    posted = []
    wins = [_win("chrome.exe", "Pain relief tips - Google Chrome", 7), _win("chrome.exe", "Gmail - Google Chrome", 8)]
    monkeypatch.setattr(apps, "match_windows", lambda q: [wins[0]])
    monkeypatch.setattr(apps, "list_windows", lambda: wins)
    monkeypatch.setattr(apps.win32gui, "PostMessage", lambda h, *a: posted.append(h))
    out = apps.close_app("pain")
    assert posted == [7] and "window" in out  # not every Chrome window


def test_close_app_fuzzy_guess_closes_nothing(monkeypatch):
    posted = []
    monkeypatch.setattr(apps, "match_windows", lambda q: [_win("chrome.exe", "Kill Bill trailer - YouTube")])
    monkeypatch.setattr(apps.win32gui, "PostMessage", lambda h, *a: posted.append(h))
    with pytest.raises(ToolError, match="couldn't find an app"):
        apps.close_app("kil")
    assert posted == []


def test_close_app_by_name_still_closes_the_app(monkeypatch):
    posted = []
    wins = [_win("notepad.exe", "a.txt - Notepad", 3), _win("notepad.exe", "b.txt - Notepad", 4)]
    monkeypatch.setattr(apps, "match_windows", lambda q: wins)
    monkeypatch.setattr(apps, "list_windows", lambda: wins)
    monkeypatch.setattr(apps.win32gui, "PostMessage", lambda h, *a: posted.append(h))
    apps.close_app("notepad")
    assert posted == [3, 4]


def test_dinner_said_on_the_same_weekday_is_tonight(monkeypatch):
    from datetime import datetime
    from buddy import dateparse
    from buddy.router import rules
    monkeypatch.setattr(dateparse, "now", lambda: datetime(2026, 11, 24, 15, 30))  # Tuesday afternoon
    steps = rules.parse("Dinner Tuesday at 8")
    assert steps and steps[0][0] == "add_event" and steps[0][1]["start"] == "2026-11-24 20:00"


def test_lone_closing_tag_hides_the_reasoning():
    from buddy.router.llm import strip_reasoning
    assert strip_reasoning("the user wants the capital, so</think>Paris.") == "Paris."
    assert strip_reasoning("Use `</think>` in your template.") == "Use `</think>` in your template."


def test_access_codes_are_secret_but_code_editors_are_not():
    from buddy import memory_suggest as ms
    assert ms._SECRET.search("My door code is 4471")
    assert ms._SECRET.search("the wifi code is on the fridge")
    assert not ms._SECRET.search("My editor is Visual Studio Code")
