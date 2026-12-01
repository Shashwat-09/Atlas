import asyncio
import json

from buddy import db
from buddy.agents import hub, installer
from buddy.bus import bus


def test_clipboard_dedupe_and_move_to_top():
    db.connect()
    a = db.clip_add("text", "alpha", None, "notepad", "h-a")
    b = db.clip_add("text", "beta", None, "notepad", "h-b")
    assert a and b
    assert db.clip_add("text", "beta", None, "notepad", "h-b") is None  # same as newest: skipped
    again = db.clip_add("text", "alpha", None, "notepad", "h-a")  # older item copied again: moves to top
    items = db.clip_list(10)
    assert items[0]["text"] == "alpha" and again is not None
    assert [i["text"] for i in items].count("alpha") == 1


def test_settings_defaults_and_override():
    db.connect()
    assert db.get_setting("voice.follow_up_seconds") == 8
    db.set_setting("voice.follow_up_seconds", 3)
    assert db.get_setting("voice.follow_up_seconds") == 3
    db.set_setting("voice.follow_up_seconds", 8)


def test_due_timers():
    db.connect()
    t = db.timer_add("tea", 1.0)
    timers, _ = db.due_items(2.0)
    assert any(x["id"] == t["id"] for x in timers)
    timers, _ = db.due_items(3.0)
    assert not any(x["id"] == t["id"] for x in timers)  # fires once


async def test_permission_allow_flow():
    db.connect()
    bus.loop = asyncio.get_running_loop()
    seen = []

    async def sub(ev):
        seen.append(ev)
        if ev["type"] == "agent.permission":
            hub.answer(ev["payload"]["id"], "allow", source="test")

    sid = bus.subscribe(sub)
    try:
        out = await hub.handle_hook("claude", {"hook_event_name": "PermissionRequest", "session_id": "s1",
                                               "cwd": "C:/work/proj", "tool_name": "Bash",
                                               "tool_input": {"command": "npm test"}})
    finally:
        bus.unsubscribe(sid)
    assert out["hookSpecificOutput"]["decision"]["behavior"] == "allow"
    perm = next(e for e in seen if e["type"] == "agent.permission")["payload"]
    assert perm["summary"] == "Run: npm test" and perm["project"] == "proj"


async def test_permission_deny_and_timeout():
    db.connect()
    db.set_setting("agents.permission_hold_seconds", 0.3)

    async def deny(ev):
        if ev["type"] == "agent.permission":
            hub.answer(ev["payload"]["id"], "deny")

    sid = bus.subscribe(deny)
    out = await hub.handle_hook("codex", {"hook_event_name": "PermissionRequest", "session_id": "s2",
                                          "tool_name": "Bash", "tool_input": {"command": "rm -rf build"}})
    bus.unsubscribe(sid)
    assert out["hookSpecificOutput"]["decision"]["behavior"] == "deny"
    # Nobody answers: no decision, so the agent falls back to its own prompt.
    out = await hub.handle_hook("claude", {"hook_event_name": "PermissionRequest", "session_id": "s3",
                                           "tool_name": "Write", "tool_input": {"file_path": "a.txt"}})
    assert out == {}
    db.set_setting("agents.permission_hold_seconds", 60)


async def test_status_events_and_camelcase():
    db.connect()
    await hub.handle_hook("antigravity", {"sessionId": "g1", "toolName": "run_command",
                                          "toolInput": {"command": "ls"}, "workspace": "C:/x/app"}, "PreToolUse")
    s = [r for r in hub.sessions() if r["id"] == "g1"][0]
    assert s["status"] == "working" and s["project"] == "app"
    await hub.handle_hook("antigravity", {"sessionId": "g1"}, "Stop")
    assert [r for r in hub.sessions() if r["id"] == "g1"][0]["status"] == "done"


def test_installer_merges_and_removes(tmp_path):
    settings = tmp_path / "settings.json"
    other = {"type": "command", "command": "echo mine"}
    settings.write_text(json.dumps({"model": "opus", "hooks": {"Stop": [{"hooks": [other]}]}}))
    installer.install_claude(60, settings)
    installer.install_claude(60, settings)  # twice: must not duplicate
    data = json.loads(settings.read_text())
    assert data["model"] == "opus"
    stop_hooks = [h for g in data["hooks"]["Stop"] for h in g["hooks"]]
    assert other in stop_hooks and sum(1 for h in stop_hooks if installer._claude_is_ours(h)) == 1
    assert data["hooks"]["PermissionRequest"][0]["hooks"][0]["timeout"] == installer.PERMISSION_TIMEOUT
    assert list(tmp_path.glob("settings.json.buddy-backup-*"))
    installer.uninstall_claude(settings)
    data = json.loads(settings.read_text())
    assert data["hooks"] == {"Stop": [{"hooks": [other]}]}


async def test_antigravity_payloads_and_gating():
    db.connect()
    payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": "npm test", "Cwd": "C:/w/app"}},
               "conversationId": "ag1", "workspacePaths": ["C:/w/app"], "hookEventName": "PreToolUse"}
    # Approvals off (default): status only, and no decision so the relay answers "allow".
    assert await hub.handle_hook("antigravity", payload) == {}
    s = [r for r in hub.sessions() if r["id"] == "ag1"][0]
    assert s["project"] == "app" and s["last_action"] == "Run: npm test"

    db.set_setting("agents.antigravity_approvals", True)

    async def allow(ev):
        if ev["type"] == "agent.permission":
            hub.answer(ev["payload"]["id"], "allow")

    sid = bus.subscribe(allow)
    try:
        assert await hub.handle_hook("antigravity", payload) == {"decision": "auto_approve"}
    finally:
        bus.unsubscribe(sid)
        db.set_setting("agents.antigravity_approvals", False)


def test_antigravity_installer(tmp_path):
    hooks = tmp_path / "config" / "hooks.json"
    hooks.parent.mkdir()
    hooks.write_text(json.dumps({"mine": {"Stop": [{"command": "echo hi"}]}}))
    installer.install_antigravity(60, hooks)
    data = json.loads(hooks.read_text())
    assert data["mine"] == {"Stop": [{"command": "echo hi"}]}
    assert data["buddy"]["PreToolUse"][0]["matcher"] == "*"
    assert "antigravity PreToolUse" in data["buddy"]["PreToolUse"][0]["hooks"][0]["command"]
    installer.uninstall_antigravity(hooks)
    assert json.loads(hooks.read_text()) == {"mine": {"Stop": [{"command": "echo hi"}]}}
