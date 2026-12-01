import asyncio

import pytest

from buddy import api, db
from buddy.agents import hub, installer, launch
from buddy.bus import bus
from buddy.tools.registry import ToolError


def _post_tool(sid: str) -> dict:
    # The shape Claude Code sends for PostToolUse.
    return {"hook_event_name": "PostToolUse", "session_id": sid, "cwd": "C:/work/proj",
            "tool_name": "Bash", "tool_input": {"command": "npm test"}, "tool_response": {"stdout": "ok"}}


class Events:
    def __init__(self):
        self.seen: list[dict] = []
        self.sid = None

    async def __call__(self, ev):
        self.seen.append(ev)

    def __enter__(self):
        self.sid = bus.subscribe(self)
        return self

    def __exit__(self, *a):
        bus.unsubscribe(self.sid)

    def of(self, kind):
        return [e["payload"] for e in self.seen if e["type"] == kind]


async def test_message_delivered_once_on_post_tool_use():
    db.connect()
    with Events() as ev:
        m = await hub.queue_message("m1", "  use the staging database  ")
        assert m["text"] == "use the staging database"
        assert any(q["id"] == m["id"] and q["delivered"] is False for q in hub.queued())
        out = await hub.handle_hook("claude", _post_tool("m1"))
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PostToolUse"
    assert "from the user" in hso["additionalContext"] and "use the staging database" in hso["additionalContext"]
    assert ev.of("agent.message.queued")[0]["id"] == m["id"]
    assert ev.of("agent.message.delivered") == [{"session_id": "m1", "id": m["id"]}]
    # The status update still happened for that hook.
    assert ev.of("agent.session")[0]["status"] == "working"
    assert [r for r in hub.sessions() if r["id"] == "m1"][0]["last_action"] == "Run: npm test"
    # Only once.
    assert await hub.handle_hook("claude", _post_tool("m1")) == {}
    assert not [q for q in hub.queued() if q["session_id"] == "m1"]


async def test_message_on_user_prompt_submit_and_not_other_agents():
    db.connect()
    await hub.queue_message("m2", "also update the README")
    # PreToolUse can't carry it, and neither can another agent's hook.
    assert await hub.handle_hook("claude", {"hook_event_name": "PreToolUse", "session_id": "m2",
                                            "tool_name": "Bash", "tool_input": {"command": "ls"}}) == {}
    assert await hub.handle_hook("codex", _post_tool("m2")) == {}
    out = await hub.handle_hook("claude", {"hook_event_name": "UserPromptSubmit", "session_id": "m2",
                                           "prompt": "go on"})
    assert out["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"


async def test_old_messages_expire_and_ended_sessions_drop_them(monkeypatch):
    db.connect()
    await hub.queue_message("m3", "too late")
    real = hub.time.time
    monkeypatch.setattr(hub.time, "time", lambda: real() + hub.MESSAGE_TTL + 1)
    assert await hub.handle_hook("claude", _post_tool("m3")) == {}
    monkeypatch.setattr(hub.time, "time", real)

    await hub.queue_message("m4", "bye")
    await hub.handle_hook("claude", {"hook_event_name": "SessionEnd", "session_id": "m4"})
    assert not [q for q in hub.queued() if q["session_id"] == "m4"]

    with pytest.raises(ValueError):
        await hub.queue_message("m5", "   ")


async def _ask(sid: str, choice: str, note: str | None) -> dict:
    async def answer(ev):
        if ev["type"] == "agent.permission":
            hub.answer(ev["payload"]["id"], choice, source="test", note=note)

    s = bus.subscribe(answer)
    try:
        return await hub.handle_hook("claude", {"hook_event_name": "PermissionRequest", "session_id": sid,
                                                "cwd": "C:/work/proj", "tool_name": "Bash",
                                                "tool_input": {"command": "rm -rf build"}})
    finally:
        bus.unsubscribe(s)


async def test_deny_note_becomes_the_decision_message():
    db.connect()
    bus.loop = asyncio.get_running_loop()
    out = await _ask("p1", "deny", "  delete only the dist folder ")
    d = out["hookSpecificOutput"]["decision"]
    assert d["behavior"] == "deny"
    assert d["message"] == "The user declined this in Atlas and said: delete only the dist folder"
    out = await _ask("p2", "deny", None)
    assert out["hookSpecificOutput"]["decision"]["message"] == "The user denied this from Atlas."


async def test_allow_note_is_queued_for_after_the_tool():
    db.connect()
    out = await _ask("p3", "allow", "then run the tests")
    assert out["hookSpecificOutput"]["decision"] == {"behavior": "allow"}
    assert [q["text"] for q in hub.queued() if q["session_id"] == "p3"] == ["then run the tests"]
    out = await hub.handle_hook("claude", _post_tool("p3"))
    assert "then run the tests" in out["hookSpecificOutput"]["additionalContext"]
    # No note: nothing queued.
    await _ask("p4", "allow", "   ")
    assert not [q for q in hub.queued() if q["session_id"] == "p4"]


def test_terminal_command_quoting():
    exe = r"C:\Users\me\.local\bin\claude.exe"
    argv, wt = launch.build_terminal_command(exe, ["--resume", "abc", 'say "hi" it\'s fine\\'], r"C:\work\proj",
                                             "Claude: proj", r"C:\wt.exe")
    assert wt and argv[:7] == [r"C:\wt.exe", "-w", "new", "--title", "Claude: proj", "-d", r"C:\work\proj"]
    assert argv[-4:-1] == ["-NoLogo", "-NoExit", "-Command"]
    assert argv[-1] == f"& '{exe}' '--resume' 'abc' 'say ''hi'' it''s fine'"


def test_terminal_command_semicolon_and_no_wt():
    exe = r"C:\claude.exe"
    argv, wt = launch.build_terminal_command(exe, ["fix a; b"], r"C:\w", "T", r"C:\wt.exe")
    assert not wt and argv[0] == "powershell" and argv[1:4] == ["-NoLogo", "-NoExit", "-Command"]
    assert argv[-1].endswith(f"& '{exe}' 'fix a; b'")
    argv, wt = launch.build_terminal_command(exe, ["hello", ""], r"C:\w", "T", None)
    assert not wt and argv[-1].endswith(f"& '{exe}' 'hello'")
    argv, wt = launch.build_terminal_command(exe, ["line one\nline two"], r"C:\w;x", "T", r"C:\wt.exe")
    assert not wt and "'line one line two'" in argv[-1]


def test_continue_session_validation(tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(launch, "open_claude_terminal", lambda cwd, args, title: opened.append((cwd, args)))
    for bad in ("", "a b", "x;rm", "../x", "a" * 129):
        with pytest.raises(ToolError):
            launch.continue_session(bad, str(tmp_path), "")
    with pytest.raises(ToolError):
        launch.continue_session("abc-123", str(tmp_path / "missing"), "")
    msg = launch.continue_session("abc-123", str(tmp_path), "")
    launch.continue_session("abc_123", str(tmp_path), "--keep going")
    assert msg == "Opened a copy of this chat in a new window."
    assert opened[0] == (str(tmp_path), ["--resume", "abc-123", "--fork-session"])
    assert opened[1][1] == ["--resume", "abc_123", "--fork-session", " --keep going"]


def test_curly_quotes_cannot_break_out_of_quoting():
    exe = r"C:\claude.exe"
    for q in ("\u2018", "\u2019", "\u201a", "\u201b"):
        # Without doubling, PowerShell ends the string at q and runs what follows.
        argv, _ = launch.build_terminal_command(exe, [f"it{q}s fine{q}; calc"], r"C:\w", f"T{q}x", None)
        assert f"'it{q}{q}s fine{q}{q}; calc'" in argv[-1]
        # The title has the quote removed, not doubled.
        assert argv[-1].startswith("$Host.UI.RawUI.WindowTitle = 'Tx'; ")
    assert launch._ps_quote("a\u2019'b") == "'a\u2019\u2019''b'"
    assert launch._clean_title("Bob\u2019s \u2018proj\u2019") == "Bobs proj"


async def test_subagent_hooks_leave_the_queue_for_the_main_agent():
    db.connect()
    m = await hub.queue_message("s1", "check the logs")
    sub = {**_post_tool("s1"), "agent_id": "ag-1", "agent_type": "Explore"}
    assert hub.normalise("claude", sub)["agent_id"] == "ag-1"
    assert hub.normalise("claude", sub)["agent_type"] == "Explore"
    assert await hub.handle_hook("claude", sub) == {}
    assert [q["id"] for q in hub.queued() if q["session_id"] == "s1"] == [m["id"]]
    out = await hub.handle_hook("claude", _post_tool("s1"))
    assert "check the logs" in out["hookSpecificOutput"]["additionalContext"]


async def test_post_tool_use_failure_counts_as_a_step():
    db.connect()
    await hub.queue_message("f1", "try the other port")
    failed = {**_post_tool("f1"), "hook_event_name": "PostToolUseFailure", "error": "exit 1"}
    failed.pop("tool_response")
    with Events() as ev:
        out = await hub.handle_hook("claude", failed)
    assert out["hookSpecificOutput"]["hookEventName"] == "PostToolUseFailure"
    assert "try the other port" in out["hookSpecificOutput"]["additionalContext"]
    assert ev.of("agent.session")[0]["status"] == "working"
    assert ev.of("agent.session")[0]["last_action"] == "Run: npm test"
    assert "PostToolUseFailure" in installer.claude_hooks_block("t", 60)
    assert installer.claude_hooks_block("t", 60)["PostToolUseFailure"][0]["hooks"][0]["timeout"] == 5


async def test_expired_messages_are_announced(monkeypatch):
    db.connect()
    bus.loop = asyncio.get_running_loop()
    a = await hub.queue_message("e1", "stale one")
    b = await hub.queue_message("e2", "stale two")
    real = hub.time.time
    monkeypatch.setattr(hub.time, "time", lambda: real() + hub.MESSAGE_TTL + 1)
    with Events() as ev:
        # Any hook runs the expiry, even one for another session.
        await hub.handle_hook("claude", {"hook_event_name": "PreToolUse", "session_id": "other",
                                         "tool_name": "Bash", "tool_input": {"command": "ls"}})
    assert {"session_id": "e1", "id": a["id"]} in ev.of("agent.message.expired")
    assert {"session_id": "e2", "id": b["id"]} in ev.of("agent.message.expired")
    monkeypatch.setattr(hub.time, "time", real)

    c = await hub.queue_message("e3", "stale three")
    monkeypatch.setattr(hub.time, "time", lambda: real() + hub.MESSAGE_TTL + 1)
    with Events() as ev:
        assert not [q for q in hub.queued() if q["session_id"] == "e3"]
        await asyncio.sleep(0.05)  # queued() is sync, so its event goes out as a task
    assert {"session_id": "e3", "id": c["id"]} in ev.of("agent.message.expired")


async def test_terminal_note_is_queued_for_claude():
    db.connect()
    out = await _ask("t1", "terminal", "use the smaller test set")
    assert out == {}
    assert [q["text"] for q in hub.queued() if q["session_id"] == "t1"] == ["use the smaller test set"]


def test_first_cwd_is_kept():
    db.connect()
    db.agent_session_upsert("c1", "claude", "C:/first", "working", None)
    db.agent_session_upsert("c1", "claude", "C:/first/sub", "working", None)
    db.agent_session_upsert("c1", "claude", None, "done", None)
    assert db.agent_session_get("c1")["cwd"] == "C:/first"
    # A session first seen without a folder takes the first one that arrives.
    db.agent_session_upsert("c2", "claude", None, "idle", None)
    db.agent_session_upsert("c2", "claude", "C:/later", "working", None)
    assert db.agent_session_get("c2")["cwd"] == "C:/later"


async def test_agent_message_by_status():
    db.connect()
    for sid, status in (("a1", "working"), ("a2", "waiting"), ("a3", "done"), ("a4", "idle")):
        db.agent_session_upsert(sid, "claude", "C:/w", status, None)
    for sid in ("a1", "a2"):
        assert await api._agent_message(sid, "hi") == {"ok": True, "message": "Claude reads it at its next step"}
    for sid in ("a3", "a4"):
        assert await api._agent_message(sid, "hi") == {"ok": True,
                                                       "message": "Sent when you next type in that window"}
    # A done session gets it when the user next types there.
    out = await hub.handle_hook("claude", {"hook_event_name": "UserPromptSubmit", "session_id": "a3",
                                           "prompt": "carry on"})
    assert "hi" in out["hookSpecificOutput"]["additionalContext"]
    assert "error" in await api._agent_message("a1", "   ")
    assert "error" in await api._agent_message("nope", "hi")
