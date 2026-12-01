"""The assistant's own windows are off limits to a model's clicks, typing and keys, under both names: the dev
build (buddy-island.exe) and the installed Atlas.exe. The notch is where approval cards are answered."""

import pytest

from buddy.tools import apps, input as keys, screen, windows
from buddy.tools.windows import Win


@pytest.mark.parametrize("proc", ["buddy-island.exe", "atlas.exe"])
def test_own_windows_are_protected_under_both_names(proc, monkeypatch):
    assert proc in windows.OWN_PROCS
    assert proc in screen.PROTECTED_PROCS and proc in keys.ASK_PROCS and proc in windows.IGNORED_PROCS
    assert proc.removesuffix(".exe") in apps.PROTECTED_PROCS
    # Keys pressed with the notch in front ask first.
    monkeypatch.setattr(windows, "foreground_window", lambda: Win(1, "Atlas", 1, proc))
    monkeypatch.setattr(keys, "_target", lambda: (None, False))
    assert keys._ask_here() is True


def test_the_mcp_server_is_pointed_at_this_core():
    from buddy import config
    from buddy.agents import installer

    args = installer.mcp_add_args("claude")
    assert f"BUDDY_DATA_DIR={config.DATA_DIR}" in args and f"BUDDY_PORT={config.PORT}" in args
    assert args.index("buddy") > args.index(f"BUDDY_PORT={config.PORT}")  # options before the name


def test_front_window_skips_the_installed_notch(monkeypatch):
    atlas = Win(1, "Atlas", 1, "atlas.exe")
    chrome = Win(3, "x - Google Chrome", 3, "chrome.exe")
    monkeypatch.setattr(windows, "foreground_window", lambda: atlas)
    monkeypatch.setattr(windows, "list_windows", lambda frames=False: [chrome])
    monkeypatch.setattr(windows.win32gui, "IsIconic", lambda h: False)
    assert windows.front_window() is chrome
