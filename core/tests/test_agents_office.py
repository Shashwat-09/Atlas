"""Agents Office: what the session stream says about helpers (subagents) and approvals.
The payload shapes are the ones Claude Code 2.1.330 sent to a recorder."""

import asyncio

import pytest

from buddy import db
from buddy.agents import hub, team
from buddy.bus import bus


@pytest.fixture(autouse=True)
def _clean():
    db.connect()
    for store in (team._helpers, team._launches, team._turn_over, team._last_tool):
        store.clear()


async def send(event, sid="o1", **kw):
    return await hub.handle_hook("claude", {"hook_event_name": event, "session_id": sid, "cwd": "C:/work/proj", **kw})


def row(sid="o1"):
    return next(r for r in hub.sessions() if r["id"] == sid)


def launch(desc, kind="Explore"):
    return {"tool_name": "Agent", "tool_input": {"description": desc, "prompt": "p", "subagent_type": kind}}


async def test_helpers_sit_next_to_their_session():
    await send("UserPromptSubmit", prompt="look around")
    await send("PreToolUse", **launch("Read calc"))
    await send("SubagentStart", agent_id="a", agent_type="Explore")
    await send("PreToolUse", **launch("Read notes"))
    await send("SubagentStart", agent_id="b", agent_type="Explore")
    await send("PreToolUse", agent_id="a", agent_type="Explore", tool_name="Read", tool_input={"file_path": "C:/w/calc.py"})
    r = row()
    assert [(h["id"], h["title"], h["status"]) for h in r["subagents"]] == [
        ("a", "Read calc", "working"), ("b", "Read notes", "working")]
    assert r["subagents"][0]["last_action"] == "Read calc.py" and r["subagents"][0]["tool"] == "Read"
    # The session's own line is its own step, not its helper's.
    assert r["last_action"] == "Start a helper: Read notes" and r["last_tool"] == "Agent"
    await send("SubagentStop", agent_id="a", agent_type="Explore")
    r = row()
    assert [h["status"] for h in r["subagents"]] == ["done", "working"] and r["status"] == "working"


async def test_the_tool_result_settles_parallel_names():
    await send("PreToolUse", **launch("First"))
    await send("PreToolUse", **launch("Second"))
    await send("SubagentStart", agent_id="b", agent_type="Explore")  # really the second one
    await send("SubagentStart", agent_id="a", agent_type="Explore")
    await send("PostToolUse", **launch("Second"), tool_response={"status": "async_launched", "agentId": "b"})
    await send("PostToolUse", **launch("First"), tool_response={"status": "async_launched", "agentId": "a"})
    assert {h["id"]: h["title"] for h in row()["subagents"]} == {"a": "First", "b": "Second"}


async def test_background_helpers_after_the_turn_is_over():
    await send("UserPromptSubmit", prompt="go")
    await send("SubagentStart", agent_id="a", agent_type="Explore")
    await send("Stop")
    assert row()["status"] == "done" and row()["turn_over"] is True
    await send("PreToolUse", agent_id="a", agent_type="Explore", tool_name="Bash", tool_input={"command": "ls"})
    assert row()["status"] == "working" and row()["turn_over"] is True
    await send("SubagentStop", agent_id="a", agent_type="Explore")
    assert row()["status"] == "done"
    await send("UserPromptSubmit", prompt="next")
    assert row()["status"] == "working" and row()["turn_over"] is False


async def test_internal_helpers_are_not_shown_and_do_not_wake_the_session():
    await send("UserPromptSubmit", prompt="go")
    await send("Stop")
    await send("SubagentStop", agent_id="internal", agent_type="")
    assert row()["status"] == "done" and row()["subagents"] == []


async def test_helpers_leave_when_finished_silent_or_the_session_ends(monkeypatch):
    real = team.time.time
    await send("SubagentStart", agent_id="a", agent_type="Explore")
    await send("SubagentStop", agent_id="a", agent_type="Explore")
    await send("SubagentStart", agent_id="b", agent_type="Explore")
    monkeypatch.setattr(team.time, "time", lambda: real() + team.DONE_KEEP_S + 1)
    assert [h["id"] for h in team.of("o1")] == ["b"]
    monkeypatch.setattr(team.time, "time", lambda: real() + team.SILENT_DROP_S + 1)
    assert team.of("o1") == []
    monkeypatch.setattr(team.time, "time", real)
    await send("SubagentStart", agent_id="c", agent_type="Explore")
    await send("SessionEnd")
    assert team.of("o1") == [] and not any(r["id"] == "o1" for r in hub.sessions())


async def test_helpers_are_capped():
    for i in range(team.MAX_HELPERS + 3):
        await send("SubagentStart", agent_id=f"h{i}", agent_type="Explore")
    ids = [h["id"] for h in team.of("o1")]
    assert len(ids) == team.MAX_HELPERS and ids[-1] == f"h{team.MAX_HELPERS + 2}"


async def ask(choice, sid="p1", during=None, **kw):
    """Send a permission request, answer it, and return every event that went out."""
    seen = []

    async def watch(ev):
        seen.append(ev)
        if ev["type"] == "agent.permission":
            if during:
                await during()
            assert hub.answer(ev["payload"]["id"], choice, source="office")
    s = bus.subscribe(watch)
    try:
        out = await asyncio.wait_for(send("PermissionRequest", sid, tool_name="Bash", tool_input={"command": "npm test"}, **kw), 5)
    finally:
        bus.unsubscribe(s)
    return out, seen


@pytest.mark.parametrize("choice,status", [("allow", "working"), ("deny", "idle"), ("terminal", "waiting")])
async def test_the_answer_reaches_the_desk_at_once(choice, status):
    out, seen = await ask(choice)
    sessions = [e["payload"] for e in seen if e["type"] == "agent.session"]
    assert sessions[0]["status"] == "waiting" and sessions[-1]["status"] == status
    if choice != "terminal":
        assert out["hookSpecificOutput"]["decision"]["behavior"] == choice


async def test_a_helpers_request_is_marked_as_its_own():
    await send("SubagentStart", "p2", agent_id="a", agent_type="Explore")
    _, seen = await ask("deny", "p2", agent_id="a", agent_type="Explore")
    info = next(e["payload"] for e in seen if e["type"] == "agent.permission")
    assert info["session_id"] == "p2" and info["agent_id"] == "a"
    sessions = [e["payload"] for e in seen if e["type"] == "agent.session"]
    assert sessions[0]["subagents"][0]["status"] == "waiting"
    assert sessions[-1]["subagents"][0]["status"] == "working"
    assert sessions[-1]["status"] == "working"  # only the helper was told no


async def test_an_answer_does_not_bring_back_an_ended_session():
    async def end():
        await send("SessionEnd", "p3")
    await ask("allow", "p3", during=end)
    assert not any(r["id"] == "p3" for r in hub.sessions())


@pytest.mark.parametrize("tool,ti,expected", [
    ("Read", {"file_path": "C:/w/hub.py"}, "Read hub.py"),
    ("Grep", {"pattern": "def main"}, "Search for def main"),
    ("Glob", {"pattern": "**/*.py"}, "Find **/*.py"),
    ("Skill", {"skill": "apple-design"}, "Use the apple-design skill"),
    ("TodoWrite", {"todos": []}, "Update its to-do list"),
    ("mcp__buddy__add_note", {"text": "x"}, "Use add_note (buddy)"),
    ("Mystery", {}, "Use Mystery"),
])
def test_plain_words_for_tools(tool, ti, expected):
    assert hub.summarise_tool(tool, ti)[0] == expected
