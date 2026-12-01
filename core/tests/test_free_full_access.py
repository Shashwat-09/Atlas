"""The free AI's full computer access stays safe, and Claude is used only when the user names it."""

import pytest

from buddy import db
from buddy.router import claude, llm
from buddy.router.router import EXPLICIT_CLAUDE, Router
from buddy.tools import files
from buddy.tools.registry import ToolError


@pytest.mark.parametrize("text", [
    "ask Claude to write a poem", "use claude to plan my trip", "Claude, explain black holes",
    "Claude: summarize this", "claude write me a story", "tell claude what happened today",
    "send this to claude", "answer this using claude",
    "ask Claude Code to fix the bug", "use claude ai to write an essay", "have claude code look at the repo",
    "summarize this with Claude", "claude remember that I like tea", "claude note that the meeting moved",
])
def test_naming_claude(text):
    assert EXPLICIT_CLAUDE.search(text)


@pytest.mark.parametrize("text", [
    "open claude", "close claude", "claude kholo", "is this written by claude", "make claude the default app",
    "claude is great", "I told my friend about claude", "use claude app", "open VS code and write code",
    "Claude", "ask claude", "ask claude code", "use claude ai", "use claude app to chat", "use claude desktop",
])
def test_not_naming_claude(text):
    assert not EXPLICIT_CLAUDE.search(text)


# --- file risks ------------------------------------------------------------------------------------
@pytest.mark.parametrize("path", ["Desktop/page.html", "page.html", "Documents/notes/todo.md", "Downloads/data.csv"])
def test_plain_files_in_own_folders_need_no_card(path):
    assert files._write_risk({"path": path + ".buddytest-none"}) == "confirm"  # unknown extension asks
    assert files._write_risk({"path": path.replace(".", "-buddytest-none.")}) == "safe"


@pytest.mark.parametrize("path", [
    "~/.bashrc", "Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1", "Desktop/run.bat",
    "Desktop/x.ps1", "Desktop/.env", "Desktop/my-token.txt", "~/AppData/Roaming/x.txt", "C:/Windows/x.txt",
    "~/notes.txt", "//server/share/x.txt",
])
def test_risky_writes_ask(path):
    assert files._write_risk({"path": path}) == "confirm"


@pytest.mark.parametrize("path", ["~/.claude.json", "~/.mcp-auth/token", "~/.docker/config.json",
                                  "Documents/passwords.txt", "~/.git-credentials", "C:/Windows/win.ini"])
def test_secret_reads_ask(path):
    assert files._read_risk({"path": path}) == "confirm"


def test_own_folder_reads_need_no_card():
    assert files._read_risk({"path": "Desktop"}) == "safe"
    assert files._read_risk({"path": "Documents/report.txt"}) == "safe"


def test_network_paths_ask_even_when_quoted():
    assert files._open_risk({"path": ' "\\\\evil\\share\\x.html"'}) == "confirm"
    assert files._open_risk({"path": "//evil/share/x.html"}) == "confirm"


def test_empty_path_is_refused_not_the_desktop():
    with pytest.raises(ToolError):
        files.resolve_path("  ")
    assert files._write_risk({"path": ""}) == "safe"  # the tool refuses it, so nothing to approve


def test_main_folders_are_protected():
    assert files._protected(files.resolve_path("Desktop"))
    assert files._protected(files.HOME)
    assert not files._protected(files.resolve_path("Desktop/some-file.txt"))


def test_bare_name_renames_in_place():
    src = files.resolve_path("Documents/a.txt")
    assert files._move_dest(src, "b.txt") == src.parent / "b.txt"
    assert files._move_dest(src, "Desktop/b.txt") == files.resolve_path("Desktop/b.txt")


def test_write_then_append_and_overwrite_own_file(tmp_path, monkeypatch):
    target = tmp_path / "page.html"
    monkeypatch.setattr(files, "resolve_path", lambda raw: target)
    monkeypatch.setattr(files, "_in_content_folder", lambda p: True)  # tmp_path stands in for Desktop
    assert files.write_file("x", "<h1>")
    with pytest.raises(ToolError):
        files.write_file("x", "again")  # exists, no overwrite or append
    files.write_file("x", "Hi</h1>", append=True)
    assert target.read_text(encoding="utf-8") == "<h1>Hi</h1>"
    # A file Buddy made itself can be changed again without a card.
    assert files._write_risk({"path": "x", "append": True}) == "safe"


# --- the free-model loop ---------------------------------------------------------------------------
@pytest.fixture
def r():
    db.connect()
    db.set_setting("llm.claude_only_when_asked", None)
    yield Router()


async def test_cut_off_arguments_never_run_a_tool(monkeypatch, r):
    from buddy.router import router as rm
    ran = []

    async def fake_run_tool(name, args, initiated_by=""):
        ran.append((name, args))
        return "ok"
    monkeypatch.setattr(rm, "run_tool", fake_run_tool)
    replies = iter([
        {"tool_calls": [{"id": "1", "function": {"name": "write_file", "arguments": '{"path": "a.html", "content": "<h'}}]},
        {"content": "I couldn't finish."},
    ])

    async def chat(messages, tools=None, **k):
        return next(replies), "kilo"
    monkeypatch.setattr(llm, "chat", chat)
    assert await r.handle("make a page") == "I couldn't finish."
    assert ran == []


async def test_partial_work_is_reported_when_the_free_ai_stops(monkeypatch, r):
    from buddy.router import router as rm

    async def fake_run_tool(name, args, initiated_by=""):
        return "Saved C:\\Users\\x\\Desktop\\a.html (10 characters)"
    monkeypatch.setattr(rm, "run_tool", fake_run_tool)
    calls = {"n": 0}

    async def chat(messages, tools=None, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            return {"tool_calls": [{"id": "1", "function": {"name": "write_file",
                                                             "arguments": '{"path": "a.html", "content": "x"}'}}]}, "kilo"
        raise llm.NoProvider("rate limited")
    monkeypatch.setattr(llm, "chat", chat)

    async def boom(*a, **k):
        raise AssertionError("no Claude")
    monkeypatch.setattr(claude, "ask_claude", boom)
    reply = await r.handle("make a page")
    assert "a.html" in reply and reply.startswith("I did part of it")
