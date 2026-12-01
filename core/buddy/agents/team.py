"""Who is working next to whom: the subagents ("helpers") of each running session.

Fed by the same hook events as the rest of the hub and kept in memory only. Helpers last
minutes, and after a core restart the next hook events fill it in again.
"""

from __future__ import annotations

import time
from typing import Any

DONE_KEEP_S = 45         # a finished helper stays visible this long, so you see it finish
SILENT_DROP_S = 15 * 60  # an interrupted helper sends no SubagentStop; don't keep it forever
MAX_HELPERS = 24
MAX_LAUNCHES = 16
LAUNCH_TOOLS = ("Agent", "Task")

_helpers: dict[str, dict[str, dict[str, Any]]] = {}  # session id -> helper id -> helper
_launches: dict[str, list[tuple[str, str]]] = {}     # session id -> (type, description) not started yet
_turn_over: set[str] = set()                         # sessions whose main agent has stopped
_last_tool: dict[str, str | None] = {}


def is_helper(n: dict[str, Any]) -> bool:
    """True when a subagent, not the main conversation, sent this hook."""
    return bool(n["agent_id"]) or n["event"] in ("SubagentStart", "SubagentStop")


def main_step(n: dict[str, Any]) -> None:
    """Note what the main agent's hook says about the session."""
    sid, ev = n["session_id"], n["event"]
    if ev == "Stop":
        _turn_over.add(sid)
    elif ev in ("SessionStart", "UserPromptSubmit"):
        _turn_over.discard(sid)
        _last_tool[sid] = None
    elif ev != "SessionEnd" and n["tool"]:
        _turn_over.discard(sid)
        _last_tool[sid] = n["tool"]


def note_launch(n: dict[str, Any]) -> None:
    """Keep the description of a helper being launched: SubagentStart only carries its type.
    Claude Code sends SubagentStart right after the launching PreToolUse, and the tool's
    result names the exact helper, which settles any mix-up between parallel launches."""
    if n["tool"] not in LAUNCH_TOOLS or not isinstance(n["tool_input"], dict):
        return
    sid, ti = n["session_id"], n["tool_input"]
    title = " ".join(str(ti.get("description") or "").split())[:80]
    if not title:
        return
    if n["event"] == "PreToolUse":
        kind = str(ti.get("subagent_type") or "")
        _launches[sid] = [*_launches.get(sid, []), (kind, title)][-MAX_LAUNCHES:]
    elif n["event"] == "PostToolUse" and isinstance(n["tool_response"], dict):
        h = _helpers.get(sid, {}).get(str(n["tool_response"].get("agentId")))
        if h:
            h["title"] = title


def _take_title(sid: str, kind: str) -> str:
    waiting = _launches.get(sid, [])
    for i, (k, title) in enumerate(waiting):
        # A launch without a type starts the general-purpose helper.
        if k == kind or (not k and kind == "general-purpose"):
            waiting.pop(i)
            return title
    return ""


def helper_step(n: dict[str, Any], action: str | None, status: str = "working") -> bool:
    """Record a helper's hook. Returns False when it is a helper nobody saw start: Claude Code
    runs short internal ones that only send SubagentStop, and those aren't shown."""
    sid, hid, ev = n["session_id"], n["agent_id"], n["event"]
    if not hid:
        return False
    h = _helpers.get(sid, {}).get(hid)
    now = time.time()
    if h is None:
        if ev == "SubagentStop":
            return False
        kind = n["agent_type"] or ""
        h = {"id": hid, "type": kind, "title": _take_title(sid, kind) if ev == "SubagentStart" else "",
             "status": status, "last_action": None, "tool": None, "started_at": now, "last_event_at": now}
        team = _helpers.setdefault(sid, {})
        team[hid] = h
        while len(team) > MAX_HELPERS:
            # Finished ones make room first, then the one silent the longest.
            team.pop(min((k for k in team if k != hid),
                         key=lambda k: (team[k]["status"] != "done", team[k]["last_event_at"])))
    h["status"] = "done" if ev == "SubagentStop" else status
    h["last_event_at"] = now
    if action:
        h["last_action"] = action
    if n["tool"]:
        h["tool"] = n["tool"]
    return True


def _prune(sid: str) -> None:
    team = _helpers.get(sid)
    if not team:
        return
    now = time.time()
    for hid, h in list(team.items()):
        if now - h["last_event_at"] > (DONE_KEEP_S if h["status"] == "done" else SILENT_DROP_S):
            team.pop(hid)
    if not team:
        _helpers.pop(sid, None)


def live(sid: str) -> bool:
    _prune(sid)
    return any(h["status"] != "done" for h in _helpers.get(sid, {}).values())


def turn_over(sid: str) -> bool:
    return sid in _turn_over


def of(sid: str) -> list[dict[str, Any]]:
    _prune(sid)
    return [dict(h) for h in sorted(_helpers.get(sid, {}).values(), key=lambda h: h["started_at"])]


def decorate(row: dict[str, Any]) -> dict[str, Any]:
    """Add what Agents Office draws to a session row on its way to the clients."""
    sid = row["id"]
    row["subagents"] = of(sid)
    row["turn_over"] = turn_over(sid)
    row["last_tool"] = _last_tool.get(sid)
    return row


def forget(sid: str) -> None:
    _helpers.pop(sid, None)
    _launches.pop(sid, None)
    _turn_over.discard(sid)
    _last_tool.pop(sid, None)
