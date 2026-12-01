"""The router without Claude: small talk is answered locally, and a missing Claude gives a plain sentence."""

import pytest

from buddy import db
from buddy.router import claude, llm, router as router_mod, rules
from buddy.router.router import NETWORK_REPLY, OFF_REPLY, OFFLINE_REPLY, SIGNED_OUT_REPLY, Router


@pytest.fixture
def r(monkeypatch):
    db.connect()
    db.set_setting("llm.claude_enabled", True)
    # These tests cover the automatic mode, where hard requests may go to Claude by themselves.
    db.set_setting("llm.claude_only_when_asked", False)
    # No free AI key: the free tier is never there, like on the user's laptop.
    async def no_free(*a, **k):
        raise llm.NoProvider("no free AI provider has an API key yet")
    monkeypatch.setattr(llm, "chat", no_free)
    yield Router()
    db.set_setting("llm.claude_enabled", True)
    db.set_setting("llm.claude_only_when_asked", None)


def _forbid_ai(monkeypatch, r):
    async def boom(*a, **k):
        raise AssertionError("this should not have reached an AI")
    monkeypatch.setattr(r, "_claude", boom)
    monkeypatch.setattr(llm, "chat", boom)
    monkeypatch.setattr(claude, "ask_claude", boom)


@pytest.mark.parametrize("text", [
    "Okay, done.", "Yeah. Thanks.", "Okay, okay, cool, cool, wait, I'll update you.", "thanks", "Thank you so much!",
    "cool", "got it", "nice", "great", "nothing", "never mind", "no thanks", "that's all", "stop", "wait",
    "one second", "hold on", "I'll update you", "Hey buddy, thanks.", "okay", "all good", "that's it for now",
])
async def test_small_talk_stays_local(monkeypatch, r, text):
    _forbid_ai(monkeypatch, r)
    assert await r.handle(text) == ""


@pytest.mark.parametrize("text", [
    "yes", "no", "yeah", "okay open youtube", "thanks, what's the weather in Pune", "stop the music",
    "what's your name", "cool, tell me a joke", "wait, set a timer for 5 minutes", "I'll update windows",
])
def test_not_small_talk(text):
    assert not rules.is_small_talk(text)


async def test_basic_command_needs_no_ai(monkeypatch, r):
    _forbid_ai(monkeypatch, r)
    ran = []

    async def fake_run_tool(name, args, initiated_by=""):
        ran.append((name, args))
        return "Searching YouTube for Diljit Dosanjh"
    monkeypatch.setattr(router_mod, "run_tool", fake_run_tool)
    reply = await r.handle("Hey buddy Open Chrome and YouTube and search for Diljit Dosanjh")
    assert ran == [("web_search", {"query": "Diljit Dosanjh", "engine": "youtube"})]
    assert reply == "Searching YouTube for Diljit Dosanjh"


@pytest.mark.parametrize("error,expected", [
    ("You've hit your 5-hour limit · resets 3pm", OFFLINE_REPLY),
    ("Claude AI usage limit reached|1760000000", OFFLINE_REPLY),
    ("Invalid API key · Please run /login", SIGNED_OUT_REPLY),
    ("Failed to authenticate. API Error: 401", SIGNED_OUT_REPLY),
    ("getaddrinfo failed: network is unreachable", NETWORK_REPLY),
    ("API Error: 529 Overloaded", OFFLINE_REPLY),
])
async def test_claude_errors_become_a_plain_sentence(monkeypatch, r, error, expected):
    async def fail(*a, **k):
        raise RuntimeError(error)
    monkeypatch.setattr(claude, "ask_claude", fail)
    assert await r.handle("what's the capital of France") == expected


async def test_limit_said_as_an_answer_is_caught(monkeypatch, r):
    async def limit_text(*a, **k):
        return "You've hit your 5-hour limit · resets 3pm (Asia/Calcutta)"
    monkeypatch.setattr(claude, "ask_claude", limit_text)
    assert await r.handle("ask claude to write a poem") == OFFLINE_REPLY


async def test_claude_turned_off_in_settings(r):
    db.set_setting("llm.claude_enabled", False)
    # Said plainly, not blamed on the usage limit, and not remembered as Claude failing.
    assert await r.handle("why is the sky blue") == OFF_REPLY
    assert r.claude_down_until == 0.0


async def test_claude_not_retried_right_after_a_limit(monkeypatch, r):
    calls = []

    async def fail(*a, **k):
        calls.append(1)
        raise RuntimeError("You've hit your 5-hour limit")
    monkeypatch.setattr(claude, "ask_claude", fail)
    assert await r.handle("why is the sky blue") == OFFLINE_REPLY
    assert await r.handle("who wrote hamlet") == OFFLINE_REPLY
    assert len(calls) == 1


async def test_other_errors_still_reported(monkeypatch, r):
    async def fail(*a, **k):
        raise ValueError("bad tool arguments")
    monkeypatch.setattr(claude, "ask_claude", fail)
    reply = await r.handle("why is the sky blue")
    assert reply.startswith("Sorry, that didn't work")


async def test_slow_claude_is_not_called_unavailable(monkeypatch, r):
    async def slow(*a, **k):
        raise TimeoutError("Claude took longer than 180 s")
    monkeypatch.setattr(claude, "ask_claude", slow)
    assert await r.handle("why is the sky blue") != OFFLINE_REPLY


async def test_okay_after_a_question_is_an_answer(monkeypatch, r):
    asked = []

    async def fake_claude(text, conv, quick=False):
        asked.append(text)
        return "Shall I open it?" if len(asked) == 1 else "Opening it."
    monkeypatch.setattr(r, "_claude", fake_claude)
    await r.handle("ask claude about the report")
    assert await r.handle("okay") == "Opening it."


@pytest.mark.parametrize("reply", [
    "You're not logged in to Netflix on this PC, so sign in there first.",
    "Your phone plan says you have hit your data limit for the month, so streaming may be slow.",
    "The API key you need is in the settings page.",
])
async def test_ordinary_replies_are_not_unavailable(monkeypatch, r, reply):
    async def answer(*a, **k):
        return reply
    monkeypatch.setattr(claude, "ask_claude", answer)
    assert await r.handle("ask claude a question") == reply


async def test_free_model_answers_when_claude_is_down(monkeypatch, r):
    async def fail(*a, **k):
        raise RuntimeError("You've hit your 5-hour limit · resets 3pm")
    monkeypatch.setattr(claude, "ask_claude", fail)
    seen = {}

    async def free_chat(messages, tools=None, **k):
        seen["tools"] = [t["function"]["name"] for t in tools or []]
        return {"content": "Paris."}, "groq"
    monkeypatch.setattr(llm, "chat", free_chat)
    # The user asked for Claude, so the reply says it came from the free AI instead.
    assert await r.handle("ask claude what's the capital of France") == router_mod.NOT_CLAUDE_NOTE + "Paris."
    assert "escalate_to_claude" not in seen["tools"]


def test_recent_dirs_from_sql(tmp_path):
    import time as _t
    from buddy.agents import hub
    db.connect()
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(); b.mkdir()
    now = _t.time()
    for sid, cwd, t in [("s1", str(a), now - 100), ("s2", str(b), now - 50), ("s3", str(a), now - 10)]:
        db.x("INSERT OR REPLACE INTO agent_sessions(id, agent, cwd, status, last_action, last_event_at) "
             "VALUES(?,?,?,?,?,?)", (sid, "claude", cwd, "done", "", t))
    dirs = hub.recent_dirs()
    assert dirs[:2] == [str(a), str(b)]



# --- the default: Claude only when the user names it ---
@pytest.fixture
def asked(monkeypatch):
    db.connect()
    db.set_setting("llm.claude_enabled", True)
    db.set_setting("llm.claude_only_when_asked", None)  # the default
    yield Router()


@pytest.mark.parametrize("text", [
    "Open VS Code and create an H1 tag and an HTML file on the desktop", "write code for a todo app",
    # ("research the best laptops" is a research job now: tests/test_chat_research.py.)
    "pros and cons of the best laptops", "write me an essay about rain", "debug this error", "what model are you",
])
async def test_free_ai_handles_everything_not_naming_claude(monkeypatch, asked, text):
    async def boom(*a, **k):
        raise AssertionError("Claude must not be used unless asked")
    monkeypatch.setattr(claude, "ask_claude", boom)
    seen = {}

    async def free_chat(messages, tools=None, **k):
        seen["tools"] = [t["function"]["name"] for t in tools or []]
        return {"content": "Okay."}, "kilo"
    monkeypatch.setattr(llm, "chat", free_chat)
    assert await asked.handle(text) == "Okay."
    assert "escalate_to_claude" not in seen["tools"]
    assert {"write_file", "read_file", "list_folder", "run_command", "delete_file"} <= set(seen["tools"])


@pytest.mark.parametrize("text", ["ask Claude to write a poem", "use claude to plan my trip", "Claude, explain black holes"])
async def test_naming_claude_uses_claude(monkeypatch, asked, text):
    async def answer(t, **k):
        return "from claude"
    monkeypatch.setattr(claude, "ask_claude", answer)

    async def boom(*a, **k):
        raise AssertionError("should have gone to Claude")
    monkeypatch.setattr(llm, "chat", boom)
    assert await asked.handle(text) == "from claude"


async def test_no_free_ai_does_not_fall_back_to_claude(monkeypatch, asked):
    async def boom(*a, **k):
        raise AssertionError("Claude must not be used unless asked")
    monkeypatch.setattr(claude, "ask_claude", boom)

    async def no_free(*a, **k):
        raise llm.NoProvider("no key")
    monkeypatch.setattr(llm, "chat", no_free)
    assert await asked.handle("what's the capital of France") == router_mod.NO_FREE_REPLY


# --- requests that name Claude, or say not to use it ---
def _claude_only(monkeypatch):
    """Claude answers; the free AI and every local tool are off limits."""
    async def answer(t, **k):
        return "from claude"
    monkeypatch.setattr(claude, "ask_claude", answer)

    async def boom(*a, **k):
        raise AssertionError("should have gone to Claude")
    monkeypatch.setattr(llm, "chat", boom)
    monkeypatch.setattr(router_mod, "run_tool", boom)
    monkeypatch.setattr(rules, "resolve_app", lambda n: None)  # no Claude desktop app installed


@pytest.mark.parametrize("text", [
    "Claude, search for flights to Goa and compare prices.", "Claude, remember that I like tea.",
    "Claude, play some lofi on YouTube.", "Claude remember that I like tea",
    "Search the web for the best laptops under 1 lakh using Claude.", "Look up the latest AI news through Claude.",
    "Google the best laptop for coding, via Claude.",
    "Ask Claude Code to fix the bug in my project", "use claude ai to write an essay",
    "summarize my notes with Claude",
])
async def test_requests_for_claude_skip_the_local_rules(monkeypatch, asked, text):
    _claude_only(monkeypatch)
    assert await asked.handle(text) == "from claude"


def test_search_claude_is_not_a_google_search(monkeypatch):
    monkeypatch.setattr(rules, "resolve_app", lambda n: None)
    assert rules.parse("Search Claude for my old chats") is None


@pytest.mark.parametrize("text", ["Don't ask Claude, just tell me a joke", "Do not use Claude for this, tell me a joke"])
@pytest.mark.parametrize("auto", [False, True])
async def test_dont_use_claude_keeps_claude_out(monkeypatch, asked, text, auto):
    db.set_setting("llm.claude_only_when_asked", not auto)

    async def boom(*a, **k):
        raise AssertionError("the user said not to use Claude")
    monkeypatch.setattr(claude, "ask_claude", boom)
    seen = {}

    async def free_chat(messages, tools=None, **k):
        seen["tools"] = [t["function"]["name"] for t in tools or []]
        return {"content": "A joke."}, "kilo"
    monkeypatch.setattr(llm, "chat", free_chat)
    try:
        assert await asked.handle(text) == "A joke."
        assert "escalate_to_claude" not in seen["tools"]
    finally:
        db.set_setting("llm.claude_only_when_asked", None)


async def test_failed_escalation_does_not_redo_the_work(monkeypatch, r):
    async def fail(*a, **k):
        raise RuntimeError("You've hit your 5-hour limit · resets 3pm")
    monkeypatch.setattr(claude, "ask_claude", fail)
    ran, tool_lists = [], []

    async def fake_run_tool(name, args, initiated_by=""):
        ran.append((name, args))
        return "Typed it"
    monkeypatch.setattr(router_mod, "run_tool", fake_run_tool)
    replies = [
        {"tool_calls": [{"id": "1", "function": {"name": "type_text", "arguments": '{"text": "hi"}'}}]},
        {"tool_calls": [{"id": "2", "function": {"name": "escalate_to_claude", "arguments": '{"request": "x"}'}}]},
        {"content": "I typed it."},
    ]

    async def free_chat(messages, tools=None, **k):
        tool_lists.append([t["function"]["name"] for t in tools or []])
        return replies[len(tool_lists) - 1], "groq"
    monkeypatch.setattr(llm, "chat", free_chat)
    assert await r.handle("type hi somewhere clever") == "I typed it."
    assert ran == [("type_text", {"text": "hi"})]  # typed once, not again from the start
    assert "escalate_to_claude" in tool_lists[0] and "escalate_to_claude" not in tool_lists[2]
