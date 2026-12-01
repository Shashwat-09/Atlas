"""Fixes from the apps review (1 Dec 2026): in-app searches said "search in <app> for X", a bare "and play" after a
Spotify search, the browser named in another sentence or Hinglish clause, "<app> kholo aur X dhundo", "open youtube"
just after a browser was opened, "search mom and type hi" in WhatsApp, and Settings > Apps and sites > Test agreeing
with what saying the name does.

Nothing is opened, launched or typed: the Start menu is a fake and parse() only says what would run."""

import asyncio

import pytest

from buddy import api, db, open_preview
from buddy.router import context, rules
from buddy.tools import apps, browser

from test_open_and_search import START_MENU


@pytest.fixture(autouse=True)
def start_menu(monkeypatch):
    db.connect()
    db.set_setting("aliases", {})
    monkeypatch.setattr(apps, "_load_index", lambda *a, **k: START_MENU)
    monkeypatch.setattr(rules, "_proc_names", lambda: set())
    monkeypatch.setattr(rules, "_running", lambda n: False)
    monkeypatch.setattr(browser.bridge, "ws", None)

    def never(*a, **k):
        raise AssertionError("tried to open something")
    monkeypatch.setattr(apps.subprocess, "Popen", never)
    monkeypatch.setattr(browser, "open_in", never)
    yield
    db.set_setting("aliases", {})


# ------------------------------------------------------------------ "search in <app> for X"
@pytest.mark.parametrize("said,where,q", [
    ("search in whatsapp for rahul", "whatsapp", "rahul"),
    ("search in WhatsApp for Rahul", "whatsapp", "Rahul"),  # as "search Rahul in WhatsApp" names it
    ("search in settings for display", "settings", "display"),
    ("search in file explorer for resume", "file explorer", "resume"),
    ("search in vs code for main.py", "vs code", "main.py"),
    ("look in the whatsapp app for mom", "whatsapp", "mom"),
    ("search inside my file explorer for resume", "file explorer", "resume"),
])
def test_search_in_an_app_for_x_searches_inside_it(said, where, q):
    assert rules.parse(said) == [("app_search", {"app": where, "query": q})]


@pytest.mark.parametrize("said,want", [
    # sites and browsers keep what they did
    ("search in youtube for lofi", [("web_search", {"query": "lofi", "engine": "youtube"})]),
    ("search in spotify for kesariya", [("spotify_search", {"query": "kesariya"})]),
    ("search in chrome for cricket score", [("web_search", {"query": "cricket score", "engine": "google",
                                                            "browser": "chrome"})]),
    # not an app: still a web search
    ("search in pune for cafes", [("web_search", {"query": "in pune for cafes", "engine": "google"})]),
])
def test_search_in_a_site_or_browser_for_x_is_unchanged(said, want):
    assert rules.parse(said) == want


# ------------------------------------------------------------------ "... and play" with nothing after it
@pytest.mark.parametrize("said", [
    "search kesariya on spotify and play",
    "open spotify and search kesariya and play",
    "search kesariya on spotify and then play",
    "search kesariya on spotify and play it",
    "open spotify and search kesariya and play it",
])
def test_a_bare_and_play_after_a_spotify_search_plays(said):
    assert rules.parse(said) == [("spotify_play", {"query": "kesariya"})]


def test_play_with_a_title_after_a_spotify_search_is_still_its_own_song():
    assert rules.parse("search for work and play") == [("web_search", {"query": "work and play", "engine": "google"})]


# ------------------------------------------------------------------ the browser named in another sentence or clause
@pytest.mark.parametrize("said,key", [
    ("open edge. search for news", "edge"),
    ("Open Brave. Search for cats.", "brave"),
    ("Atlas, open Brave browser. Open YouTube.", "brave"),
    ("brave kholo aur youtube pe lofi search karo", "brave"),
    ("edge kholo aur google pe news search karo", "edge"),
])
def test_the_browser_named_first_carries_to_the_page(said, key):
    steps = rules.parse(said)
    assert steps, said
    assert all(n in rules.WEB_TOOLS for n, _ in steps), steps  # no empty browser window first
    assert all(a.get("browser") == key for _, a in steps), steps


def test_chrome_and_other_apps_are_not_folded():
    assert rules.parse("open notepad. search for news") == [("open_app", {"name": "notepad"}),
                                                            ("web_search", {"query": "news", "engine": "google"})]
    # a browser then something that isn't a page stays two steps
    st = rules.parse("open brave. set volume to 20")
    assert st == [("open_app", {"name": "brave"}), ("set_volume", {"percent": 20})]


# ------------------------------------------------------------------ "<app> kholo aur X dhundo"
@pytest.mark.parametrize("said,want", [
    ("whatsapp kholo aur rahul dhundo", [("app_search", {"app": "whatsapp", "query": "rahul"})]),
    ("file explorer kholo aur resume dhundo", [("app_search", {"app": "file explorer", "query": "resume"})]),
    ("youtube kholo aur lofi dhundo", [("web_search", {"query": "lofi", "engine": "youtube"})]),
    ("whatsapp kholo aur rahul ko dhundo", [("app_search", {"app": "whatsapp", "query": "rahul"})]),
])
def test_hinglish_dhundo_after_kholo(said, want):
    assert rules.parse(said) == want


# ------------------------------------------------------------------ follow-ups after a browser was opened
def _local(mem, text):
    steps = context.followup(text, mem)
    if steps is None:
        steps = rules.parse(text)
        if steps:
            steps = context.redirect(steps, text, mem)
    if steps is None:
        steps = context.play_here(text, mem)
    return context.correct_steps(steps) if steps else steps


def test_open_a_site_after_opening_brave_opens_it_in_brave():
    mem = context.Memory()
    first = _local(mem, "open brave")
    mem.note(first, ["Opened Brave"], "open brave")
    assert _local(mem, "open youtube") == [("open_website", {"site": "youtube", "browser": "brave"})]
    assert _local(mem, "play lofi on youtube") == [("youtube_play", {"query": "lofi", "browser": "brave"})]


def test_open_a_site_after_opening_chrome_or_an_app_is_unchanged():
    for app in ("chrome", "notepad"):
        mem = context.Memory()
        first = _local(mem, f"open {app}")
        mem.note(first, [f"Opened {app}"], f"open {app}")
        assert _local(mem, "open youtube") == [("open_website", {"site": "youtube"})]


def test_a_site_with_its_own_browser_keeps_it():
    mem = context.Memory()
    first = _local(mem, "open brave")
    mem.note(first, ["Opened Brave"], "open brave")
    assert _local(mem, "open youtube in edge") == [("open_website", {"site": "youtube", "browser": "edge"})]


# ------------------------------------------------------------------ "search mom and type hi" in WhatsApp
# The search box shows results and presses no Enter (tools/appsearch.py), so typing after it would land in the
# search box. Opening the chat and writing there is the AI's (with the usual ask before anything is sent); what
# must never happen is "mom and type hi" typed as the search.
def test_search_then_type_after_opening_an_app_is_not_one_search():
    mem = context.Memory()
    first = _local(mem, "open whatsapp")
    mem.note(first, ["Opened WhatsApp"], "open whatsapp")
    assert _local(mem, "search mom and type hi") is None
    assert _local(mem, "search mom") == [("app_search", {"app": "whatsapp", "query": "mom"})]


def test_open_app_search_and_type_in_one_sentence_is_not_one_search():
    assert rules.parse("open whatsapp and search mom and type hi") is None
    assert rules.parse("open whatsapp and search mom") == [("app_search", {"app": "whatsapp", "query": "mom"})]


def test_a_search_for_words_with_type_in_them_stays_whole():
    assert rules.parse("search for salt and type of pepper") == [
        ("web_search", {"query": "salt and type of pepper", "engine": "google"})]


# ------------------------------------------------------------------ Settings > Apps and sites > Test
def preview(name):
    return asyncio.run(api._handle_client_msg(None, {"type": "apps.preview", "payload": {"name": name}}, "settings"))


ALIASES = [
    ("my code", "github.com"), ("tube", "youtube"), ("work mail", "gmail"), ("my editor", "code"),
    ("tunes", "spotify"), ("dl", "downloads"), ("the browser", "brave"), ("my notes", "notepad"),
]


@pytest.mark.parametrize("name,target", ALIASES)
def test_test_button_agrees_with_saying_the_name(name, target):
    db.set_setting("aliases", {name: target})
    p = preview(name)
    steps = rules.parse(f"open {name}")
    assert p.get("ok") and steps, (p, steps)
    tool = steps[0][0]
    assert {"app": "open_app", "site": "open_website", "folder": "open_path", "settings": "open_settings"}[p["kind"]] == tool


def test_every_saved_name_previews_what_it_opens():
    db.set_setting("aliases", dict(ALIASES))
    for name, _ in ALIASES:
        p = open_preview.preview(name)
        steps = rules.parse(f"open {name}")
        assert bool(p["ok"]) == bool(steps), (name, p, steps)


@pytest.mark.parametrize("name,target,want", [
    ("my code", "github.com", [("open_website", {"site": "github.com"})]),
    ("tube", "youtube", [("open_website", {"site": "youtube"})]),
    ("my editor", "code", [("open_app", {"name": "code"})]),
    ("dl", "downloads", [("open_path", {"path": "Downloads"})]),
    ("tunes", "spotify", [("open_app", {"name": "spotify"})]),
])
def test_saying_a_saved_name_opens_its_target(name, target, want):
    db.set_setting("aliases", {name: target})
    assert rules.parse(f"open {name}") == want
    assert rules.parse(f"launch {name}") == want


def test_my_and_the_still_work_without_a_saved_name():
    assert rules.parse("open my downloads") == [("open_path", {"path": "Downloads"})]
    assert rules.parse("open the spotify app") == [("open_app", {"name": "spotify"})]


def test_an_unsaved_row_is_previewed_with_its_target():
    db.set_setting("aliases", {})
    p = open_preview.preview("my code", "github.com")
    assert p["ok"] and p["kind"] == "site" and p["label"] == "github.com"
    assert db.get_setting("aliases") == {}
