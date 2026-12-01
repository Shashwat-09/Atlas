"""Settings > Apps and sites: spoken names for apps and sites (the 'aliases' setting), and its Test button.

The Start menu is a fake. apps.preview only says what "open <name>" would open: nothing is launched, and these tests
fail if anything tries to start an app, a browser or a window."""
import asyncio

import pytest

from buddy import api, db
from buddy.router import rules
from buddy.tools import apps, browser

START_MENU = [
    {"Name": "Visual Studio Code", "AppID": "Microsoft.VisualStudioCode"},
    {"Name": "Google Chrome", "AppID": "Chrome"},
    {"Name": "Spotify", "AppID": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"},
    {"Name": "Notepad", "AppID": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"},
]


@pytest.fixture(autouse=True)
def start_menu(monkeypatch):
    db.connect()
    db.set_setting("aliases", {"my editor": "code", "browser": "chrome"})
    monkeypatch.setattr(apps, "_load_index", lambda *a, **k: START_MENU)
    monkeypatch.setattr(rules, "_proc_names", lambda: set())
    monkeypatch.setattr(rules, "_running", lambda n: False)

    def never(*a, **k):
        raise AssertionError("a test of the Test button tried to open something")

    monkeypatch.setattr(apps.subprocess, "Popen", never)
    monkeypatch.setattr(browser, "open_in", never)
    yield
    db.set_setting("aliases", {"my editor": "code", "browser": "chrome"})


def msg(t, payload, trust="core"):
    return asyncio.run(api._handle_client_msg(None, {"type": t, "payload": payload}, "settings", trust=trust))


def test_a_saved_name_opens_its_app():
    r = msg("apps.preview", {"name": "my editor"})
    assert r["ok"] and r["kind"] == "app" and r["label"] == "Visual Studio Code"
    assert r["text"] == "Opens Visual Studio Code"


def test_a_row_not_saved_yet_is_tested_with_its_target():
    r = msg("apps.preview", {"name": "music", "target": "spotify"})
    assert r["ok"] and r["label"] == "Spotify"
    # Nothing was saved by testing it.
    assert "music" not in db.get_setting("aliases")


def test_sites_folders_and_unknown_names():
    r = msg("apps.preview", {"name": "tube", "target": "youtube"})
    assert r["ok"] and r["kind"] == "site" and r["label"] == "youtube.com"
    r = msg("apps.preview", {"name": "gh", "target": "github.com"})
    assert r["kind"] == "site" and r["url"] == "https://github.com"
    r = msg("apps.preview", {"name": "dl", "target": "downloads"})
    assert r["kind"] == "folder"
    r = msg("apps.preview", {"name": "zz", "target": "zzqx nothing"})
    assert not r["ok"] and r["kind"] == "none" and "ask the AI" in r["text"]


def test_only_the_laptop_can_test_names():
    r = msg("apps.preview", {"name": "my editor"}, trust="phone")
    assert "error" in r


@pytest.mark.parametrize("value", [
    ["code"], {"x": 3}, {"": "code"}, {"Editor": "code"}, {"a": " "}, {"n" * 61: "code"},
    {f"n{i}": "code" for i in range(201)},
])
def test_bad_alias_lists_are_refused_and_the_old_one_kept(value):
    before = db.get_setting("aliases")
    r = msg("settings.set", {"key": "aliases", "value": value})
    assert r and "error" in r
    assert db.get_setting("aliases") == before


def test_a_good_alias_list_is_saved_and_used():
    r = msg("settings.set", {"key": "aliases", "value": {"my editor": "code", "music": "spotify"}})
    assert not (r and r.get("error"))
    assert db.get_setting("aliases")["music"] == "spotify"
    assert apps.resolve_app("music")["Name"] == "Spotify"


def test_settings_page_saves_aliases_by_request_and_tests_them():
    from buddy import config

    src = (config.REPO_DIR / "apps" / "island" / "src" / "settings" / "AppsSettings.tsx").read_text(encoding="utf-8")
    assert '"apps.preview"' in src
    assert 'saveSetting(core, "aliases"' in src  # waits for the core, so a refusal shows


def test_about_gets_the_version_and_data_folder_on_the_laptop_only():
    from buddy import __version__, config

    r = msg("app.info", {})
    assert r["version"] == __version__ and r["data_dir"] == str(config.DATA_DIR)
    assert "data_dir" not in msg("app.info", {}, trust="phone")
