"""Claude's questions (AskUserQuestion) and plan approvals (ExitPlanMode) answered from the notch."""

import json

from buddy import api, db
from buddy.agents import hub
from buddy.bus import bus

QUESTIONS = [
    {"question": "Which database should the tests use?", "header": "Database", "multiSelect": False,
     "options": [{"label": "SQLite", "description": "Fast, in memory"},
                 {"label": "Postgres", "description": "Same as production"}]},
    {"question": "Which checks should run?", "header": "Checks", "multiSelect": True,
     "options": [{"label": "Lint", "description": ""}, {"label": "Types", "description": "mypy"}]},
]


def _hook(tool: str, tool_input: dict, sid: str = "q1") -> dict:
    return {"hook_event_name": "PermissionRequest", "session_id": sid, "cwd": "C:/work/proj",
            "tool_name": tool, "tool_input": tool_input}


async def _ask(tool: str, tool_input: dict, choice: str, *, note=None, answers=None, seen=None, sid="q1") -> dict:
    """Run a PermissionRequest and answer it as soon as the notch is told about it."""
    async def sub(ev):
        if ev["type"] == "agent.permission":
            ok = hub.answer(ev["payload"]["id"], choice, source="test", note=note, answers=answers)
            if seen is not None:
                seen.append((ev["payload"], ok))
                if not ok:  # a refused answer leaves the request open, so close it here
                    hub.answer(ev["payload"]["id"], "terminal", source="test")

    s = bus.subscribe(sub)
    try:
        return await hub.handle_hook("claude", _hook(tool, tool_input, sid))
    finally:
        bus.unsubscribe(s)


def _is_json(text: str) -> bool:
    try:
        json.loads(text)
    except ValueError:
        return False
    return True


def test_summary_and_detail_are_plain_text():
    summary, detail = hub.summarise_tool("AskUserQuestion", {"questions": QUESTIONS})
    assert summary == "Claude asks: Which database should the tests use?"
    assert not _is_json(detail) and "{" not in detail
    assert "Database: Which database should the tests use?" in detail
    assert "  - Postgres: Same as production" in detail and "  - Lint" in detail
    long = hub.summarise_tool("AskUserQuestion", {"questions": [{"question": "word " * 60, "options": []}]})[0]
    assert len(long) < 110 and long.endswith("…") and not long.endswith(" …")
    # A plan still reads as a plan.
    assert hub.summarise_tool("ExitPlanMode", {"plan": "1. Do it"}) == ("Approve the plan", "1. Do it")


async def test_answers_build_the_exact_updated_input():
    db.connect()
    seen = []
    answers = {"Which database should the tests use?": "Postgres", "Which checks should run?": "Lint, Types"}
    out = await _ask("AskUserQuestion", {"questions": QUESTIONS}, "answer", answers=answers, seen=seen)
    info, ok = seen[0]
    assert ok
    assert info["kind"] == "question" and info["can_always"] is False
    assert info["questions"][1] == {"question": "Which checks should run?", "header": "Checks", "multiSelect": True,
                                    "options": [{"label": "Lint", "description": ""},
                                                {"label": "Types", "description": "mypy"}]}
    assert out == {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {
        "behavior": "allow", "updatedInput": {"questions": QUESTIONS, "answers": answers}}}}


async def test_missing_or_empty_answers_are_refused():
    db.connect()
    q = "Which database should the tests use?"
    bad = [
        None,
        {q: "SQLite"},  # one question left unanswered
        {q: "SQLite", "Which checks should run?": "   "},
        {q: "SQLite", "Which checks should run?": "x" * 2001},
        {q: "SQLite", "Which checks should run?": 3},
        {q: "SQLite", "Which checks should run?": "Lint", "Something else?": "no"},
    ]
    for i, answers in enumerate(bad):
        seen = []
        out = await _ask("AskUserQuestion", {"questions": QUESTIONS}, "answer", answers=answers, seen=seen, sid=f"bad{i}")
        assert seen[0][1] is False, answers
        assert out == {}  # closed with "terminal": Claude asks in its own prompt


async def test_plain_allow_on_a_question_gives_no_decision():
    db.connect()
    for choice in ("allow", "always"):
        assert await _ask("AskUserQuestion", {"questions": QUESTIONS}, choice) == {}
    # Skip is a deny, and the note is the message.
    out = await _ask("AskUserQuestion", {"questions": QUESTIONS}, "deny", note="The user skipped this question.")
    d = out["hookSpecificOutput"]["decision"]
    assert d["behavior"] == "deny" and "skipped this question" in d["message"] and "updatedInput" not in d


async def test_plan_allow_echoes_tool_input_and_deny_keeps_message():
    db.connect()
    ti = {"plan": "1. Add the test\n2. Fix the bug"}
    seen = []
    out = await _ask("ExitPlanMode", ti, "allow", seen=seen)
    assert seen[0][0]["kind"] == "plan"
    assert out["hookSpecificOutput"]["decision"] == {"behavior": "allow", "updatedInput": ti}
    out = await _ask("ExitPlanMode", ti, "deny", note="use a smaller first step")
    d = out["hookSpecificOutput"]["decision"]
    assert d == {"behavior": "deny", "message": "The user declined this in Atlas and said: use a smaller first step"}
    # "answer" only fits a question.
    seen = []
    assert await _ask("ExitPlanMode", ti, "answer", answers={"x": "y"}, seen=seen) == {}
    assert seen[0][1] is False


async def test_other_tools_behave_as_before():
    db.connect()
    seen = []
    out = await _ask("Bash", {"command": "npm test"}, "allow", seen=seen)
    assert seen[0][0]["kind"] == "permission" and "questions" not in seen[0][0]
    assert out["hookSpecificOutput"]["decision"] == {"behavior": "allow"}
    out = await _ask("Bash", {"command": "npm test"}, "deny")
    assert out["hookSpecificOutput"]["decision"] == {"behavior": "deny", "message": "The user denied this from Atlas."}
    seen = []
    assert await _ask("Bash", {"command": "ls"}, "answer", answers={}, seen=seen) == {}
    assert seen[0][1] is False
    # An allow note still waits for Claude's next step.
    await _ask("Bash", {"command": "ls"}, "allow", note="then run the linter", sid="note1")
    assert [m["text"] for m in hub.queued() if m["session_id"] == "note1"] == ["then run the linter"]


async def test_api_passes_answers_through():
    db.connect()
    answers = {"Which database should the tests use?": "SQLite", "Which checks should run?": "my own pick"}
    results = []

    async def sub(ev):
        if ev["type"] == "agent.permission":
            results.append(await api._handle_client_msg(None, {"type": "agent.permission.answer", "payload": {
                "id": ev["payload"]["id"], "choice": "answer", "answers": answers}}, "test"))

    s = bus.subscribe(sub)
    try:
        out = await hub.handle_hook("claude", _hook("AskUserQuestion", {"questions": QUESTIONS}, "api1"))
    finally:
        bus.unsubscribe(s)
    assert results == [{"ok": True}]
    assert out["hookSpecificOutput"]["decision"]["updatedInput"]["answers"] == answers
