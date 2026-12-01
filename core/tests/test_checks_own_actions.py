"""Buddy checks its own actions before saying they are done: open waits for the app's window, close
for the windows to go (and says when a save prompt keeps one open), switching checks what is in front,
and a website counts as open once Chrome or the browser's title shows it.

Nothing is launched, closed or opened here: Popen, startfile, window lists and the extension are fakes."""

import itertools

import pytest

from buddy.tools import apps, browser, site_check, windows
from buddy.tools.registry import ToolError
from buddy.tools.windows import Win

NOTEPAD = {"Name": "Notepad", "AppID": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"}
CALC = {"Name": "Calculator", "AppID": "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"}
NPP = {"Name": "Notepad++", "AppID": "{6D809377-6AF0-444B-8957-A3773F02200E}\\Notepad++\\notepad++.exe"}


@pytest.fixture
def launch(monkeypatch):
    """open_app with a fake Start menu and a fake launcher; the test says which windows appear."""
    state = {"windows": [], "after": [], "front": None, "launched": [], "running": False}
    monkeypatch.setattr(apps, "OPEN_TIMEOUT", 0.3)
    monkeypatch.setattr(apps.subprocess, "Popen", lambda cmd, **k: state["launched"].append(cmd) or state.update(
        windows=state["windows"] + state["after"]))
    monkeypatch.setattr(apps, "list_windows", lambda frames=False: list(state["windows"]))
    monkeypatch.setattr(apps, "in_front", lambda hwnd: hwnd == state["front"])
    monkeypatch.setattr(apps, "_running", lambda name, app: state["running"])
    return state


def _with(monkeypatch, app):
    monkeypatch.setattr(apps, "resolve_app", lambda n: app)


def test_open_app_says_opened_once_its_window_shows(launch, monkeypatch):
    _with(monkeypatch, NOTEPAD)
    launch["after"] = [Win(7, "Untitled - Notepad", 1, "notepad.exe")]
    assert apps.open_app("notepad") == "Opened Notepad"
    assert launch["launched"] and "shell:AppsFolder" in launch["launched"][0][1]


def test_open_app_already_open_counts_when_it_comes_to_the_front(launch, monkeypatch):
    _with(monkeypatch, NOTEPAD)
    launch["windows"] = [Win(7, "a.txt - Notepad", 1, "notepad.exe")]
    launch["front"] = 7
    assert apps.open_app("notepad") == "Opened Notepad"


def test_open_app_that_shows_nothing_didnt_open(launch, monkeypatch):
    _with(monkeypatch, NOTEPAD)
    with pytest.raises(ToolError, match="Notepad didn't open"):
        apps.open_app("notepad")


def test_open_app_running_without_a_window_says_so(launch, monkeypatch):
    _with(monkeypatch, NOTEPAD)
    launch["running"] = True
    out = apps.open_app("notepad")
    assert out.startswith("I tried to open Notepad") and "no window" in out


def test_a_browser_tab_named_like_the_app_is_not_the_app(launch, monkeypatch):
    _with(monkeypatch, NOTEPAD)
    launch["after"] = [Win(9, "Notepad tips and tricks - Google Chrome", 2, "chrome.exe")]
    with pytest.raises(ToolError, match="didn't open"):
        apps.open_app("notepad")


def test_store_apps_are_known_by_their_frame_title(launch, monkeypatch):
    _with(monkeypatch, CALC)
    launch["after"] = [Win(11, "Calculator", 3, "applicationframehost.exe")]
    assert apps.open_app("calculator") == "Opened Calculator"


def test_belongs_to_uses_the_exe_the_start_menu_runs():
    mine = apps.belongs_to("notepad plus plus", NPP)
    assert mine(Win(1, "new 1 - Notepad++", 1, "notepad++.exe"))
    assert not mine(Win(2, "Untitled - Notepad", 1, "notepad.exe"))


# --- close ---------------------------------------------------------------------------------------------------
def _win(proc, title, hwnd):
    return Win(hwnd, title, 1, proc)


@pytest.fixture
def closing(monkeypatch):
    state = {"open": set(), "posted": [], "prompt": False}
    monkeypatch.setattr(apps, "CLOSE_TIMEOUT", 0.2)
    monkeypatch.setattr(apps.win32gui, "PostMessage", lambda h, *a: state["posted"].append(h))
    monkeypatch.setattr(apps, "_open", lambda w: w.hwnd in state["open"])
    monkeypatch.setattr(apps, "_asks_to_save", lambda hwnd: state["prompt"])
    monkeypatch.setattr(apps, "app_label", lambda name, title: name.title())
    return state


def test_close_app_says_closed_only_when_the_windows_went(closing, monkeypatch):
    wins = [_win("notepad.exe", "a.txt - Notepad", 3)]
    monkeypatch.setattr(apps, "match_windows", lambda q: wins)
    monkeypatch.setattr(apps, "list_windows", lambda: wins)
    assert apps.close_app("notepad") == "Closed Notepad" and closing["posted"] == [3]


def test_close_app_reports_a_save_prompt(closing, monkeypatch):
    wins = [_win("notepad.exe", "*a.txt - Notepad", 3)]
    monkeypatch.setattr(apps, "match_windows", lambda q: wins)
    monkeypatch.setattr(apps, "list_windows", lambda: wins)
    closing["open"], closing["prompt"] = {3}, True
    assert apps.close_app("notepad") == "Notepad is asking whether to save your changes, so it's still open"


def test_close_app_that_stays_open_says_so(closing, monkeypatch):
    wins = [_win("notepad.exe", "a.txt - Notepad", 3)]
    monkeypatch.setattr(apps, "match_windows", lambda q: wins)
    monkeypatch.setattr(apps, "list_windows", lambda: wins)
    closing["open"] = {3}
    out = apps.close_app("notepad")
    assert out == "I asked Notepad to close, but it's still open" and not out.startswith("Closed")


def test_force_quit_that_doesnt_end_says_so(monkeypatch):
    class Proc:
        info = {"name": "game.exe"}

        def kill(self):
            pass

    monkeypatch.setattr(apps, "match_windows", lambda q: [_win("game.exe", "Game", 4)])
    monkeypatch.setattr(apps.psutil, "process_iter", lambda attrs: [Proc()])
    monkeypatch.setattr(apps.psutil, "wait_procs", lambda procs, timeout: ([], procs))
    with pytest.raises(ToolError, match="still running"):
        apps.close_app("game", force=True)
    monkeypatch.setattr(apps.psutil, "wait_procs", lambda procs, timeout: (procs, []))
    assert apps.close_app("game", force=True) == "Force-quit game"


# --- focus and switch ----------------------------------------------------------------------------------------
def test_focus_app_checks_what_is_in_front(monkeypatch):
    w = _win("chrome.exe", "Inbox - Google Chrome", 5)
    monkeypatch.setattr(apps, "match_windows", lambda q: [w])
    monkeypatch.setattr(apps, "bring_to_front", lambda win: True)
    assert apps.focus_app("chrome") == "Switched to Chrome"
    monkeypatch.setattr(apps, "bring_to_front", lambda win: False)
    with pytest.raises(ToolError, match="I tried"):
        apps.focus_app("chrome")


def test_bring_to_front_needs_windows_to_agree(monkeypatch):
    monkeypatch.setattr(windows, "force_foreground", lambda hwnd: None)
    fg = itertools.chain([1, 1], itertools.repeat(5))
    monkeypatch.setattr(windows.win32gui, "GetForegroundWindow", lambda: next(fg))
    monkeypatch.setattr(windows, "_root", lambda h: h)
    assert windows.bring_to_front(_win("chrome.exe", "x", 5), timeout=1.0)
    monkeypatch.setattr(windows.win32gui, "GetForegroundWindow", lambda: 1)
    assert not windows.bring_to_front(_win("chrome.exe", "x", 5), timeout=0.2)


def test_switch_window_says_when_it_failed(monkeypatch):
    monkeypatch.setattr(windows, "match_windows", lambda q: [_win("notepad.exe", "a - Notepad", 3)])
    monkeypatch.setattr(windows, "bring_to_front", lambda w: False)
    with pytest.raises(ToolError, match="kept another window in front of Notepad"):
        windows.switch_window("notepad")
    monkeypatch.setattr(windows, "bring_to_front", lambda w: True)
    assert windows.switch_window("notepad") == "Switched to Notepad"


def test_minimize_is_checked(monkeypatch):
    monkeypatch.setattr(windows, "match_windows", lambda q: [_win("notepad.exe", "a - Notepad", 3)])
    monkeypatch.setattr(windows.win32gui, "ShowWindow", lambda h, how: None)
    monkeypatch.setattr(windows.win32gui, "IsIconic", lambda h: False)
    monkeypatch.setattr(windows.time, "sleep", lambda s: None)
    with pytest.raises(ToolError, match="didn't minimize"):
        windows.minimize_window("notepad")
    monkeypatch.setattr(windows.win32gui, "IsIconic", lambda h: True)
    assert windows.minimize_window("notepad") == "Minimized Notepad"


def test_front_window_skips_buddy_and_minimized_windows(monkeypatch):
    buddy = Win(1, "Buddy", 1, "buddy-island.exe")
    small, chrome = Win(2, "a - Notepad", 2, "notepad.exe"), Win(3, "x - Google Chrome", 3, "chrome.exe")
    monkeypatch.setattr(windows, "foreground_window", lambda: buddy)
    monkeypatch.setattr(windows, "list_windows", lambda frames=False: [small, chrome])
    monkeypatch.setattr(windows.win32gui, "IsIconic", lambda h: h == 2)
    assert windows.front_window() is chrome


def test_front_window_counts_a_store_app_in_front(monkeypatch):
    calc = Win(4, "Calculator", 4, "applicationframehost.exe")
    monkeypatch.setattr(windows, "foreground_window", lambda: calc)
    monkeypatch.setattr(windows, "_is_app_window", lambda h: True)
    assert windows.front_window() is calc


# --- websites ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("opened,now,same", [
    ("https://www.youtube.com", "https://www.youtube.com/", True),
    ("https://mail.google.com", "https://accounts.google.com/signin", True),  # a sign-in redirect
    ("https://www.amazon.in/s?k=x", "https://www.amazon.in/s?k=x&ref=nb", True),
    ("https://github.com", "https://gitlab.com", False),
    ("https://www.youtube.com", "chrome://newtab/", False),
])
def test_same_site(opened, now, same):
    assert site_check.same_site(opened, now) is same


def test_title_hints():
    assert site_check.title_matches("YouTube - Google Chrome", site_check.hints("https://www.youtube.com", "youtube"))
    assert site_check.title_matches("Inbox (3) - me@gmail.com - Gmail - Google Chrome",
                                    site_check.hints("https://mail.google.com", "gmail"))
    search = site_check.hints("https://www.google.com/search?q=best+pizza", "best pizza")
    assert site_check.title_matches("best pizza - Google Search - Google Chrome", search)
    assert not site_check.title_matches("New Tab - Google Chrome", site_check.hints("https://github.com", "github"))


async def test_open_website_with_the_extension_checks_the_tabs(monkeypatch):
    calls, tabs = [], [[], [{"url": "https://www.youtube.com/", "active": True}]]

    async def call(cmd, timeout=6.0, **args):
        calls.append(cmd)
        return tabs.pop(0) if cmd == "list_tabs" and tabs else (True if cmd == "open_url" else [])

    monkeypatch.setattr(browser.bridge, "ws", object())
    monkeypatch.setattr(browser.bridge, "call", call)
    assert await browser.open_website("youtube") == "Opened youtube.com"
    assert calls[0] == "open_url"


async def test_open_website_tab_not_loaded_says_so(monkeypatch):
    async def call(cmd, timeout=6.0, **args):
        return True if cmd == "open_url" else [{"url": "chrome://newtab/"}]

    monkeypatch.setattr(browser.bridge, "ws", object())
    monkeypatch.setattr(browser.bridge, "call", call)
    monkeypatch.setattr(site_check, "TAB_TIMEOUT", 0.1)
    monkeypatch.setattr(site_check.tab_shows, "__defaults__", (0.1,))
    out = await browser.open_website("youtube")
    assert out == "I opened a tab for youtube.com, but it hasn't loaded yet"


async def test_open_website_without_the_extension_checks_the_title(monkeypatch):
    opened = []
    monkeypatch.setattr(browser.bridge, "ws", None)
    monkeypatch.setattr(browser.os, "startfile", opened.append, raising=False)
    monkeypatch.setattr(windows, "foreground_window", lambda: Win(1, "YouTube - Google Chrome", 1, "chrome.exe"))
    assert await browser.open_website("youtube") == "Opened youtube.com" and opened == ["https://www.youtube.com"]


async def test_open_website_unchecked_says_it_tried(monkeypatch):
    monkeypatch.setattr(browser.bridge, "ws", None)
    monkeypatch.setattr(browser.os, "startfile", lambda u: None, raising=False)
    monkeypatch.setattr(windows, "foreground_window", lambda: Win(1, "a.txt - Notepad", 1, "notepad.exe"))
    monkeypatch.setattr(site_check.browser_shows, "__defaults__", (0.1,))
    assert await browser.open_website("github") == "I tried to open github.com"
