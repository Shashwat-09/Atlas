"""Agent bridge: status and permission requests from Claude Code, Codex, Antigravity.

Every agent's hook payload is normalised into one shape. Permission requests wait
(up to the hold time) for an answer from the notch or the phone. With no answer
the hook returns no decision, so the agent shows its own prompt as usual:
nothing is ever approved automatically.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from typing import Any

from .. import db
from ..bus import bus
from . import team

log = logging.getLogger("buddy.agents")

_pending: dict[str, dict[str, Any]] = {}
ANTIGRAVITY_GATED = {"run_command"}

# Messages typed in the notch for a running Claude Code session. Claude Code can't take
# typed input from outside its terminal, so they wait here and ride along on the
# session's next hook that can carry text back (its next step).
_messages: dict[str, list[dict[str, Any]]] = {}
MESSAGE_TTL = 30 * 60  # an old message would arrive out of context, so it's dropped
# A failed tool call is still a step Claude reacts to, so it can carry a message too.
DELIVER_EVENTS = ("PostToolUse", "PostToolUseFailure", "UserPromptSubmit")


def _get(d: dict, *keys, default=None):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return default


def normalise(agent: str, payload: dict[str, Any], event_hint: str | None = None) -> dict[str, Any]:
    """Map an agent's hook JSON (snake_case or camelCase) to Atlas's shape."""
    event = event_hint or _get(payload, "hook_event_name", "hookEventName", default="")
    call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tool_input = _get(payload, "tool_input", "toolInput", default=None) or call.get("args") or {}
    if isinstance(tool_input, str):
        try:
            tool_input = json.loads(tool_input)
        except json.JSONDecodeError:
            tool_input = {"command": tool_input}
    return {
        "agent": agent,
        "event": event,
        "session_id": str(_get(payload, "session_id", "sessionId", "conversationId", default="unknown")),
        "cwd": _get(payload, "cwd", "workspace", "workspaceRoot") or (payload.get("workspacePaths") or [None])[0],
        "tool": _get(payload, "tool_name", "toolName", default=None) or call.get("name"),
        "tool_input": tool_input,
        "tool_response": payload.get("tool_response"),
        "prompt": _get(payload, "prompt", default=None),
        "message": _get(payload, "message", "last_assistant_message", default=None),
        "notification_type": payload.get("notification_type"),
        "suggestions": payload.get("permission_suggestions") or [],
        # Set only when a subagent (Task tool) made the call, not the main conversation.
        "agent_id": _get(payload, "agent_id", "agentId", default=None),
        "agent_type": _get(payload, "agent_type", "agentType", default=None),
    }


def summarise_tool(tool: str | None, ti: dict[str, Any]) -> tuple[str, str]:
    """(one-line summary, detail) for a tool call, for the approval card."""
    tool = tool or "tool"
    if tool in ("Bash", "PowerShell", "run_command", "shell") or isinstance(ti.get("command") or ti.get("CommandLine"), str):
        cmd = str(ti.get("command") or ti.get("CommandLine") or "")
        return f"Run: {cmd.splitlines()[0][:90] if cmd else tool}", cmd[:2000]
    if tool in ("Edit", "MultiEdit"):
        path = ti.get("file_path", "")
        old, new = str(ti.get("old_string", "")), str(ti.get("new_string", ""))
        diff = "\n".join(["- " + l for l in old.splitlines()[:12]] + ["+ " + l for l in new.splitlines()[:12]])
        return f"Edit {os.path.basename(path)}", f"{path}\n{diff}"[:2000]
    if tool in ("Write", "write_to_file", "replace_file_content", "multi_replace_file_content"):
        path = ti.get("file_path") or ti.get("TargetFile") or ""
        body = str(ti.get("content") or ti.get("CodeContent") or ti.get("ReplacementContent") or "")
        return f"Write {os.path.basename(path)}", f"{path}\n{body[:800]}"
    if tool in ("WebFetch", "WebSearch"):
        return f"{tool}: {ti.get('url') or ti.get('query', '')}"[:100], json.dumps(ti)[:1000]
    if tool == "ExitPlanMode":
        return "Approve the plan", str(ti.get("plan", ""))[:2000]
    if tool == "AskUserQuestion":
        qs = _questions(ti)
        first = qs[0]["question"] if qs else "a question"
        return f"Claude asks: {_cut(first, 90)}", _questions_text(qs)[:2000]
    detail = json.dumps(ti, default=str)[:1500]
    path = ti.get("file_path") or ti.get("notebook_path") or ti.get("AbsolutePath")
    if tool in ("Read", "view_file") and path:
        return f"Read {os.path.basename(str(path))}", detail
    if tool == "NotebookEdit" and path:
        return f"Edit {os.path.basename(str(path))}", detail
    if tool in ("Grep", "Glob") and ti.get("pattern"):
        return f"{'Search for' if tool == 'Grep' else 'Find'} {_cut(str(ti['pattern']), 70)}", detail
    if tool in team.LAUNCH_TOOLS and ti.get("description"):
        return f"Start a helper: {_cut(str(ti['description']), 70)}", detail
    if tool == "Skill" and ti.get("skill"):
        return f"Use the {_cut(str(ti['skill']), 60)} skill", detail
    if tool in ("TodoWrite", "TaskCreate", "TaskUpdate"):
        return "Update its to-do list", detail
    if tool.startswith("mcp__") and tool.count("__") >= 2:
        server, name = tool[5:].split("__", 1)
        return _cut(f"Use {name} ({server})", 100), detail
    return f"Use {tool}", detail


def _cut(text: str, limit: int) -> str:
    """Shorten to the last whole word that fits, so a summary never ends mid-word."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    head = text[: limit - 1]
    if " " in head:
        head = head.rsplit(" ", 1)[0]
    return head.rstrip(" ,;:") + "…"


def _questions(ti: dict[str, Any]) -> list[dict[str, Any]]:
    """AskUserQuestion's questions in a fixed shape. The question text is kept exactly,
    because Claude Code matches answers to questions by that text."""
    out = []
    for q in ti.get("questions") or []:
        if not isinstance(q, dict) or not isinstance(q.get("question"), str) or not q["question"].strip():
            continue
        opts = [{"label": str(o.get("label") or ""), "description": str(o.get("description") or "")}
                for o in (q.get("options") or []) if isinstance(o, dict) and o.get("label")]
        out.append({"question": q["question"], "header": str(q.get("header") or ""),
                    "multiSelect": bool(q.get("multiSelect")), "options": opts})
    return out


def _questions_text(qs: list[dict[str, Any]]) -> str:
    """Plain-text list of the questions and their options, for the phone and the history."""
    blocks = []
    for q in qs:
        lines = [f"{q['header']}: {q['question']}" if q["header"] else q["question"]]
        if q["multiSelect"]:
            lines[0] += " (pick any)"
        lines += [f"  - {o['label']}" + (f": {o['description']}" if o["description"] else "") for o in q["options"]]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _project(cwd: str | None) -> str:
    return os.path.basename(cwd.rstrip("\\/")) if cwd else ""


def _public(row: dict[str, Any]) -> dict[str, Any]:
    """A session row as the clients see it."""
    row["project"] = _project(row.get("cwd"))
    return team.decorate(row)


def _helper_event(n: dict[str, Any], action: str | None) -> str:
    """Record a subagent's hook; returns the status it leaves its session in."""
    sid = n["session_id"]
    known = team.helper_step(n, action)
    if n["event"] != "SubagentStop" or team.live(sid):
        return "working"
    # The last helper finishing doesn't mean the session is busy: it may have stopped already.
    if team.turn_over(sid):
        return "done"
    if known:
        return "working"
    row = db.agent_session_get(sid)
    return row["status"] if row else "working"


usage: dict[str, Any] = {}


async def _usage(payload: dict[str, Any]) -> dict[str, Any]:
    """Plan usage forwarded by Atlas's status-line wrapper (Claude Code, Max plans)."""
    rl = payload.get("rate_limits") or {}
    new = {k: {"used": float(v.get("used_percentage") or 0), "resets_at": v.get("resets_at")}
           for k, v in rl.items() if isinstance(v, dict) and v.get("used_percentage") is not None}
    if new:
        new["model"] = payload.get("model")
        new["at"] = time.time()
        if new != usage:
            usage.clear()
            usage.update(new)
            await bus.emit("usage.state", {"usage": dict(usage)})
    return {}


def _own_brain(cwd: Any, agent: str = "antigravity") -> bool:
    """True for a hook from inside the work folder of one of Atlas's own brains (Antigravity's, or ChatGPT's
    for Codex: its hooks are turned off, this is in case a Codex version ignores that)."""
    if not cwd:
        return False
    try:
        from pathlib import Path

        if agent == "codex":
            from ..router.chatgpt import WORK_DIR
        else:
            from ..router.antigravity import WORK_DIR

        p, root = Path(str(cwd)).resolve(), WORK_DIR.resolve()
        return p == root or root in p.parents
    except (OSError, ValueError):
        return False


async def handle_hook(agent: str, payload: dict[str, Any], event_hint: str | None = None) -> dict[str, Any]:
    if agent == "claude" and event_hint == "StatusLine":
        return await _usage(payload)
    n = normalise(agent, payload, event_hint)
    ev, sid = n["event"], n["session_id"]
    await expire_old()  # every hook is a chance to tell the notch a message went stale

    if agent == "antigravity" and _own_brain(n.get("cwd")):
        # Atlas's own Antigravity brain (router/antigravity.py), not an agent the user started: its
        # permissions already come as Atlas cards, and it isn't shown in the Agents Office.
        return {"decision": "allow"} if ev in ("PreToolUse", "Stop") else {}
    if agent == "codex" and _own_brain(n.get("cwd"), "codex"):
        # Atlas's own ChatGPT brain (router/chatgpt.py): not an agent in the Office, and it never runs
        # commands (read-only, no shell), so nothing here is put to the user.
        return {}

    if ev == "PermissionRequest":
        return await _permission(n)

    # Antigravity has no permission event: when you opt in, its terminal commands
    # are put to you in the notch before they run. Allow -> auto_approve; no answer ->
    # "allow", which hands the call back to Antigravity's own policy and prompt.
    if agent == "antigravity" and ev == "PreToolUse" and n["tool"] in ANTIGRAVITY_GATED \
            and db.get_setting("agents.antigravity_approvals"):
        out = await _permission(n)
        decision = out.get("hookSpecificOutput", {}).get("decision", {}).get("behavior")
        if decision == "allow":
            return {"decision": "auto_approve"}
        if decision == "deny":
            return {"decision": "deny", "reason": out["hookSpecificOutput"]["decision"].get(
                "message", "The user denied this from Atlas.")}
        return {"decision": "allow"}

    status, action = None, None
    helper = team.is_helper(n)
    if not helper:
        team.main_step(n)
    team.note_launch(n)
    if ev == "SessionStart":
        status = "idle"
    elif ev == "UserPromptSubmit":
        status, action = "working", f"“{_cut(n['prompt'] or '', 80)}”"
    elif ev in ("PreToolUse", "PostToolUse", "PostToolUseFailure", "SubagentStart", "SubagentStop"):
        status = "working"
        if n["tool"]:
            action = summarise_tool(n["tool"], n["tool_input"])[0]
        if helper:
            status, action = _helper_event(n, action), None  # the session's own line stays its own
    elif ev == "Notification":
        if n["notification_type"] in ("permission_prompt", "agent_needs_input", "elicitation_dialog"):
            status, action = "waiting", (n["message"] or "Needs your input")[:100]
        elif n["notification_type"] == "idle_prompt":
            status = "done"
    elif ev == "Stop":
        status = "done"
    elif ev == "SessionEnd":
        await remove_session(sid)
        return {}

    if status:
        row = db.agent_session_upsert(sid, agent, n["cwd"], status, action)
        await bus.emit("agent.session", _public(row))
        if ev == "Stop":
            last = (n["message"] or "").strip().splitlines()
            await bus.emit("notify", {"kind": "agent_done", "title": f"{agent.title()} finished",
                                      "body": row["project"] or (last[0][:90] if last else ""), "session_id": sid})
    # A subagent's hooks share the session id, but text added there goes to the subagent,
    # not the main conversation the user wrote to, so the queue waits for the main agent.
    if agent == "claude" and ev in DELIVER_EVENTS and not n["agent_id"]:
        return await _deliver(sid, ev)
    return {}


# ---------------- messages from the notch ----------------

_emit_tasks: set[asyncio.Task] = set()


def _drop_old() -> list[dict[str, Any]]:
    """Remove messages older than MESSAGE_TTL from every session; returns the ones removed."""
    cutoff = time.time() - MESSAGE_TTL
    dropped: list[dict[str, Any]] = []
    for sid in list(_messages):
        kept = []
        for m in _messages[sid]:
            (kept if m["at"] > cutoff else dropped).append(m)
        if kept:
            _messages[sid] = kept
        else:
            _messages.pop(sid, None)
    return dropped


def _expired_event(m: dict[str, Any]) -> dict[str, Any]:
    return {"session_id": m["session_id"], "id": m["id"]}


async def expire_old() -> None:
    for m in _drop_old():
        await bus.emit("agent.message.expired", _expired_event(m))


def _emit_soon(type_: str, payload: dict[str, Any]) -> None:
    """Emit from sync code: as a task when on the event loop, else through the bus's loop."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        bus.emit_threadsafe(type_, payload)
        return
    task = loop.create_task(bus.emit(type_, payload))
    _emit_tasks.add(task)  # held so it isn't garbage-collected before it runs
    task.add_done_callback(_emit_tasks.discard)


async def queue_message(session_id: str, text: str) -> dict[str, Any]:
    """Hold a message for a Claude Code session until its next step picks it up."""
    text = text.strip()
    if not text:
        raise ValueError("The message is empty")
    await expire_old()
    msg = {"session_id": session_id, "id": uuid.uuid4().hex[:12], "text": text, "at": time.time()}
    _messages.setdefault(session_id, []).append(msg)
    await bus.emit("agent.message.queued", dict(msg))
    return dict(msg)


def queued() -> list[dict[str, Any]]:
    # Read by snapshot(), which is sync, so stale messages are announced without awaiting.
    for m in _drop_old():
        _emit_soon("agent.message.expired", _expired_event(m))
    out = [{**m, "delivered": False} for msgs in _messages.values() for m in msgs]
    return sorted(out, key=lambda m: m["at"])


async def _deliver(sid: str, event: str) -> dict[str, Any]:
    await expire_old()
    msgs = _messages.get(sid, [])
    if not msgs:
        return {}
    _messages.pop(sid, None)  # taken now, so each one arrives once only
    # Said plainly, so Claude treats it as the user speaking, not as tool output.
    context = "\n\n".join(f"Message from the user, sent from Atlas (their assistant):\n{m['text']}" for m in msgs)
    for m in msgs:
        await bus.emit("agent.message.delivered", {"session_id": sid, "id": m["id"]})
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": context}}


async def remove_session(sid: str) -> None:
    db.agent_session_remove(sid)
    team.forget(sid)
    _messages.pop(sid, None)  # nobody is left to read them
    await bus.emit("agent.session.removed", {"session_id": sid})


def recent_dirs(limit: int = 8) -> list[str]:
    """Folders recent agent sessions ran in, newest first, then the home folder."""
    seen: set[str] = set()
    out: list[str] = []
    # More than `limit` rows, since the same folder can be spelled two ways or no longer exist.
    for cwd in db.agent_recent_dirs(limit * 4):
        if len(out) >= limit:
            break
        key = os.path.normcase(os.path.normpath(cwd))
        if key not in seen and os.path.isdir(cwd):
            seen.add(key)
            out.append(cwd)
    home = os.path.expanduser("~")
    if os.path.normcase(os.path.normpath(home)) not in seen:
        out.append(home)
    return out


async def _permission(n: dict[str, Any]) -> dict[str, Any]:
    pid = uuid.uuid4().hex[:12]
    summary, detail = summarise_tool(n["tool"], n["tool_input"])
    # Never hold longer than the timeout written into the agents' hook settings.
    from .installer import PERMISSION_TIMEOUT

    hold = min(float(db.get_setting("agents.permission_hold_seconds")), PERMISSION_TIMEOUT - 20)
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    can_always = n["agent"] == "claude" and bool(n["suggestions"])
    helper = team.is_helper(n)
    info = {"id": pid, "agent": n["agent"], "session_id": n["session_id"], "agent_id": n["agent_id"],
            "project": _project(n["cwd"]),
            "tool": n["tool"], "summary": summary, "detail": detail, "can_always": can_always,
            "expires_at": time.time() + hold, "kind": "permission"}
    # Questions and plans aren't yes/no permissions, so the notch shows its own card for them.
    if n["tool"] == "AskUserQuestion":
        info["kind"], info["questions"] = "question", _questions(n["tool_input"])
        info["can_always"] = False
    elif n["tool"] == "ExitPlanMode":
        info["kind"] = "plan"
    _pending[pid] = {"info": info, "future": fut, "n": n}
    db.agent_perm_add(pid, n["agent"], n["session_id"], n["tool"], detail)
    row = db.agent_session_upsert(n["session_id"], n["agent"], n["cwd"], "waiting", None if helper else summary)
    if helper:
        team.helper_step(n, summary, "waiting")
    else:
        team.main_step(n)
    await bus.emit("agent.session", _public(row))
    await bus.emit("agent.permission", info)
    try:
        choice, source, note, answers = await asyncio.wait_for(fut, hold)
    except asyncio.TimeoutError:
        await bus.emit("agent.permission.closed", {"id": pid, "decision": None})
        return {}  # no decision: the agent shows its own prompt
    finally:
        _pending.pop(pid, None)
    db.agent_perm_decide(pid, choice, source)
    await bus.emit("agent.permission.closed", {"id": pid, "decision": choice})
    if helper:
        team.helper_step(n, None, "waiting" if choice == "terminal" else "working")
    if db.agent_session_get(n["session_id"]):  # gone if it ended while the card was up
        # Left to the agent's own prompt, or with another request open, it still needs you.
        more = any(p["n"]["session_id"] == n["session_id"] for p in _pending.values())
        status = "waiting" if choice == "terminal" or more else "idle" if choice == "deny" and not helper else "working"
        row = db.agent_session_upsert(n["session_id"], n["agent"], n["cwd"], status, None)
        await bus.emit("agent.session", _public(row))
    if choice == "terminal":
        # The user answers in the terminal; the note still reaches Claude at its next step.
        if note and n["agent"] == "claude":
            await queue_message(n["session_id"], note)
        return {}
    decision: dict[str, Any] = {"behavior": "deny" if choice == "deny" else "allow"}
    if choice == "deny":
        decision["message"] = f"The user declined this in Atlas and said: {note}" if note \
            else "The user denied this from Atlas."
    elif note and n["agent"] == "claude":
        # An allow decision can't carry text, so the note waits for the tool's PostToolUse
        # and reaches Claude right after the allowed step runs.
        await queue_message(n["session_id"], note)
    if choice == "always" and n["agent"] == "claude":
        decision["updatedPermissions"] = n["suggestions"]
    # Claude Code ignores an allow without updatedInput for these two tools: the answers
    # (or, for a plan, the plan itself) have to come back in the tool's input.
    if choice == "answer":
        decision["updatedInput"] = {**n["tool_input"], "answers": answers}
    elif n["tool"] == "ExitPlanMode" and choice != "deny":
        decision["updatedInput"] = n["tool_input"]
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}


MAX_ANSWER = 2000


def _valid_answers(p: dict[str, Any], answers: Any) -> dict[str, str] | None:
    """The answers, cleaned, if they answer every question and nothing else; else None.
    Claude Code needs all of them or none, so a partial set is refused."""
    texts = [q["question"] for q in p["info"].get("questions") or []]
    if not texts or not isinstance(answers, dict) or set(answers) != set(texts):
        return None
    out = {}
    for q in texts:
        a = answers[q]
        if not isinstance(a, str) or not a.strip() or len(a.strip()) > MAX_ANSWER:
            return None
        out[q] = a.strip()
    return out


def answer(pid: str, choice: str, source: str = "notch", note: str | None = None,
           answers: dict[str, str] | None = None) -> bool:
    """choice: allow | deny | always | terminal (leave it to the agent's own prompt), or
    answer (Claude's AskUserQuestion, with answers: question text -> chosen label or typed text).
    note: optional words for the agent, sent along with the answer."""
    if choice not in ("allow", "deny", "always", "terminal", "answer"):
        return False
    p = _pending.get(pid)
    if p is None or p["future"].done():
        return False
    asking = p["info"].get("kind") == "question"
    clean = None
    if choice == "answer":
        if not asking:
            return False
        clean = _valid_answers(p, answers)
        if clean is None:
            return False
    elif asking and choice in ("allow", "always"):
        # A plain yes (say, from the Ctrl+Alt+Y shortcut) answers nothing, so the
        # question is left to Claude's own prompt instead.
        choice = "terminal"
    if choice == "always" and not p["info"]["can_always"]:
        choice = "allow"
    note = (note or "").strip()[:2000] or None
    p["future"].set_result((choice, source, note, clean))
    return True


def pending() -> list[dict[str, Any]]:
    return [p["info"] for p in _pending.values()]


def sessions() -> list[dict[str, Any]]:
    return [_public(r) for r in db.agent_sessions()]
