"""The ChatGPT brain (router/chatgpt.py) against a fake `codex app-server` (tests/fake_codex.py), and the
split of requests between brains (router/kinds.py): no real Codex, no plan used, no network."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from buddy import db
from buddy.router import antigravity, chatgpt, kinds, llm
from buddy.router.router import Router
from buddy.tools import TOOLS, research
from buddy.tools.registry import Tool, ToolError, request_scope

FAKE = str(Path(__file__).with_name("fake_codex.py"))
FAKE_AGY = str(Path(__file__).with_name("fake_agy.py"))
BRAIN_SETTINGS = ("brain.normal", "brain.code", "brain.chatgpt_model", "brain.chatgpt_effort",
                  "brain.antigravity_model", "brain.antigravity_effort")


@pytest.fixture
async def cx(monkeypatch, tmp_path):
    log = tmp_path / "codex.log"
    home = tmp_path / "codex-home"
    home.mkdir()
    # The user's own Codex settings: a model and an MCP server of theirs, which Atlas's sessions turn off.
    (home / "config.toml").write_text('model = "gpt-test-sol"\n\n[mcp_servers.node_repl]\ncommand = "x.exe"\n'
                                      '\n[mcp_servers."my server"]\ncommand = "y.exe"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    monkeypatch.setattr(chatgpt, "exe_path", lambda: sys.executable)
    real_command = chatgpt.command
    monkeypatch.setattr(chatgpt, "command", lambda exe, tools=True: [sys.executable, "-u", FAKE,
                                                                      *real_command("codex", tools=tools)[1:]])
    monkeypatch.setattr(chatgpt, "WORK_DIR", tmp_path / "work")
    brain = chatgpt.Brain()
    monkeypatch.setattr(chatgpt, "brain", brain)
    db.connect()
    for k in BRAIN_SETTINGS:
        db.set_setting(k, None)

    def sent(method=None):
        if not log.exists():
            return []
        msgs = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [m for m in msgs if method is None or m.get("method") == method]

    async def reached(method, wait=3.0):
        """The fake writes its log from its own process, so a message just sent can take a moment to show."""
        for _ in range(int(wait / 0.02)):
            if sent(method):
                return sent(method)
            await asyncio.sleep(0.02)
        return sent(method)

    brain.sent = sent
    brain.reached = reached
    yield brain
    await brain.close()


@pytest.fixture
async def agy(monkeypatch, tmp_path):
    monkeypatch.setattr(antigravity, "exe_path", lambda: sys.executable)
    monkeypatch.setattr(antigravity, "command", lambda exe: [sys.executable, "-u", FAKE_AGY])
    monkeypatch.setattr(antigravity, "GEMINI_DIR", tmp_path / "gemini")
    monkeypatch.setattr(antigravity, "WORK_DIR", tmp_path / "agy-work")
    brain = antigravity.Brain()
    monkeypatch.setattr(antigravity, "brain", brain)
    yield brain
    await brain.close()


@pytest.fixture
def free(monkeypatch):
    asked = []

    async def answer(self, text, conv, source, allow_escalate=True):
        asked.append(text)
        return "free answer", "kilo"
    monkeypatch.setattr(Router, "_free", answer)
    return asked


# ------------------------------------------------------------------ the brain itself

async def test_answers_streams_and_starts_safely(cx):
    pieces = []

    async def on_text(t):
        pieces.append(t)
    assert await cx.ask("hi", "c1", on_text=on_text) == "Hello from ChatGPT. How can I help?"
    assert " ".join(pieces) == "Hello from ChatGPT. How can I help?" and pieces[0].startswith("Hello from ChatGPT.")
    first = cx.sent()[0]
    argv = " ".join(first["argv"])
    # Its own key reaches the MCP bridge through the environment, never the command line.
    assert first["key"] == chatgpt.BRAIN_KEY and chatgpt.BRAIN_KEY not in argv
    assert first["url"].startswith("http://127.0.0.1:")
    for needed in ("features.hooks=false", "features.shell_tool=false", "features.plugins=false",
                   "features.apps=false", "features.computer_use=false", 'web_search="live"', "notify=[]",
                   'sandbox_mode="read-only"', 'approval_policy="never"', 'history.persistence="none"',
                   "mcp_servers.atlas.command=", 'mcp_servers.atlas.env_vars=["BUDDY_BRAIN_URL", "BUDDY_BRAIN_KEY"]',
                   "mcp_servers.node_repl.enabled=false", 'mcp_servers."my server".enabled=false',
                   'mcp_servers.atlas.disabled_tools=["web_answer"]'):
        assert needed in argv, needed
    start = cx.sent("thread/start")[0]["params"]
    assert start["ephemeral"] is True and start["sandbox"] == "read-only" and start["approvalPolicy"] == "never"
    assert start["cwd"] == str(chatgpt.WORK_DIR) and "You are Atlas" in start["developerInstructions"]
    turn = cx.sent("turn/start")[0]["params"]
    # The fast model the account has (not the one in the user's config, which it doesn't have), at low effort.
    assert turn["model"] == "gpt-test-luna" and turn["effort"] == "low"
    # The time comes first, marked as not to be repeated.
    assert turn["input"][0]["text"].startswith("(Now: ") and turn["input"][0]["text"].endswith(")\nhi")
    st = await cx.status()
    assert st["signed_in"] is True and st["plan"] == "plus" and st["running"] and st["using"] == "gpt-test-luna"
    assert st["latency"] is not None, st
    assert st["first_words"] is not None, st
    assert [m["id"] for m in st["models"]] == ["gpt-test-terra", "gpt-test-luna"]


async def test_a_follow_up_uses_the_same_thread_and_settings_pick_the_model(cx):
    await cx.ask("hi", "c1")
    db.set_setting("brain.chatgpt_model", "gpt-test-terra")
    db.set_setting("brain.chatgpt_effort", "high")
    await cx.ask("and again", "c1")
    starts = cx.sent("turn/start")
    assert len(cx.sent("thread/start")) == 1 and starts[0]["params"]["threadId"] == starts[1]["params"]["threadId"]
    assert starts[1]["params"]["model"] == "gpt-test-terra" and starts[1]["params"]["effort"] == "high"
    # A level the model doesn't have: low.
    db.set_setting("brain.chatgpt_model", "gpt-test-luna")
    await cx.ask("once more", "c1")
    assert cx.sent("turn/start")[2]["params"]["effort"] == "low"


async def test_working_words_are_not_spoken_and_a_reply_without_deltas_still_comes(cx):
    pieces = []

    async def on_text(t):
        pieces.append(t)
    assert await cx.ask("COMMENTARY", "c1", on_text=on_text) == "Done."
    assert pieces == ["Done."]
    assert await cx.ask("NODELTA", "c1") == "Said all at once."


async def test_an_echoed_time_stamp_is_never_said(cx):
    pieces = []

    async def on_text(t):
        pieces.append(t)
    assert await cx.ask("STAMP", "c1", on_text=on_text) == "The capital is Canberra."
    assert "".join(pieces) == "The capital is Canberra."
    assert await cx.ask("BRACKET", "c1") == "(Short answer) yes."


async def test_its_web_search_marks_the_request_and_the_thread_untrusted(cx):
    with request_scope() as req:
        assert await cx.ask("WEBSEARCH weather", "c1", req=req) == "It is sunny."
    assert req.tainted
    with request_scope() as later:
        await cx.ask("thanks, and tomorrow?", "c1", req=later)
    assert later.tainted  # the page text is still in the thread
    with request_scope() as other:
        await cx.ask("hello", "c2", req=other)
    assert not other.tainted


async def test_limit_reached_hands_on_and_rests(cx):
    with pytest.raises(chatgpt.Unavailable) as e:
        await cx.ask("LIMIT", "c1")
    assert e.value.kind == "limit"
    n = len(cx.sent("turn/start"))
    with pytest.raises(chatgpt.Unavailable):
        await cx.ask("hello", "c1")  # not asked again for a while
    assert len(cx.sent("turn/start")) == n


async def test_a_model_the_account_lacks_is_swapped_for_one_it_has(cx):
    assert await cx.ask("BADMODEL", "c1") == "Using gpt-test-terra."
    assert "gpt-test-luna" in cx.bad_models


async def test_signed_out(monkeypatch, cx):
    monkeypatch.setenv("FAKE_CODEX_SIGNED_OUT", "1")
    with pytest.raises(chatgpt.Unavailable) as e:
        await cx.ask("hello", "c1")
    assert e.value.kind == "signed_out"
    st = await cx.status()
    assert st["signed_in"] is False and not cx.sent("thread/start")


async def test_stop_interrupts_and_the_next_request_works(cx):
    task = asyncio.create_task(cx.ask("SLOW", "c1"))
    for _ in range(200):
        if cx.turn is not None and cx.turn.chunks:
            break
        await asyncio.sleep(0.02)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await cx.ask("hello", "c1") == "Hello from ChatGPT. How can I help?"
    assert await cx.reached("turn/interrupt")


async def test_silence_hands_on_to_the_next_brain(monkeypatch, cx):
    monkeypatch.setattr(chatgpt, "STALL_TIMEOUT", 0.5)
    with pytest.raises(chatgpt.Unavailable) as e:
        await cx.ask("SILENT", "c1")
    assert e.value.kind == "timeout" and await cx.reached("turn/interrupt")


async def test_commands_and_file_changes_are_turned_down_and_logged(cx):
    assert await cx.ask("CMD", "c1", source="voice") == "Decision: decline."
    rows = db.q("SELECT tool, result, initiated_by FROM actions_log WHERE tool = 'chatgpt_permission'")
    assert rows and rows[-1]["result"] == "declined" and rows[-1]["initiated_by"] == "voice+model"
    assert (await cx._on_request("item/fileChange/requestApproval", {}))["decision"] == "decline"


async def test_only_atlas_tools_are_let_through_elicitations(cx):
    cx.turn = chatgpt.Turn("t1")
    ok = await cx._on_request("mcpServer/elicitation/request", {"serverName": "atlas", "mode": "form"})
    assert ok["action"] == "accept"
    other = await cx._on_request("mcpServer/elicitation/request", {"serverName": "evil", "mode": "form"})
    assert other["action"] == "decline"
    cx.turn = None
    assert (await cx._on_request("mcpServer/elicitation/request", {"serverName": "atlas"}))["action"] == "decline"
    with pytest.raises(antigravity.AcpError):
        await cx._on_request("item/tool/call", {})


async def test_atlas_tools_run_inside_the_request_and_never_for_page_reading(cx, monkeypatch):
    seen = {}

    async def fake_tool(x: int) -> str:
        from buddy.tools.registry import current_request

        seen["req"] = current_request()
        return f"got {x}"
    monkeypatch.setitem(TOOLS, "fake_tool", Tool("fake_tool", "test", fake_tool, {"x": {"type": "integer"}}))
    assert await cx.run_tool("fake_tool", {"x": 1}) == "Error: there is no request in progress."
    with request_scope() as req:
        cx.turn = chatgpt.Turn("t1", req=req, source="phone")
        assert await cx.run_tool("fake_tool", {"x": 2}) == "got 2"
        assert seen["req"] is req
        cx.turn = chatgpt.Turn("t2", req=req, oneshot=True)
        assert (await cx.run_tool("fake_tool", {"x": 3})).startswith("Error: no tools")
        cx.turn = None


async def test_phone_requests_keep_the_phone_limits(cx, monkeypatch):
    """A tool asked for by ChatGPT for a request from the phone runs as "phone+model": the registry's phone
    checks (typing on the laptop from the phone) apply exactly as for the other brains."""
    from buddy.tools import registry

    calls = []

    async def fake_run(name, args, initiated_by="voice"):
        calls.append(initiated_by)
        return "ok"
    monkeypatch.setattr("buddy.tools.run_tool", fake_run)
    with request_scope() as req:
        cx.turn = chatgpt.Turn("t1", req=req, source="phone")
        await cx.run_tool("type_text", {"text": "hi"})
        cx.turn = None
    assert calls == ["phone+model"] and registry.from_phone(calls[0])


async def test_web_pages_are_read_by_chatgpt_first(cx, agy):
    msgs = [{"role": "system", "content": "Read these."}, {"role": "user", "content": "Question: x\n\nSources: y"}]
    assert await research._read_sources(msgs) == "Hello from ChatGPT. How can I help?"
    start = cx.sent("thread/start")[-1]["params"]
    assert start["config"] == {"web_search": "disabled"} and start["cwd"].endswith("oneshot")


async def test_status_and_login_without_codex(monkeypatch):
    monkeypatch.setattr(chatgpt, "exe_path", lambda: None)
    st = await chatgpt.Brain().status(check=True)
    assert st["installed"] is False and st["running"] is False
    assert "isn't installed" in chatgpt.open_login()["error"]
    assert not chatgpt.wanted()


# ------------------------------------------------------------------ pieces

def test_pick_model_and_effort():
    models = [{"id": "big", "description": "Balanced.", "isDefault": True},
              {"id": "quick", "description": "Legacy fast model for simpler tasks."},
              {"id": "hidden-one", "description": "fast", "hidden": True}]
    assert chatgpt.pick_model("", models, "big") == "quick"
    assert chatgpt.pick_model("big", models) == "big"
    assert chatgpt.pick_model("gone", models[:1], "big") == "big"
    assert chatgpt.pick_model("", [{"id": "a"}, {"id": "b", "isDefault": True}], "zzz") == "b"
    assert chatgpt.pick_model("x", []) == "x"
    m = {"supportedReasoningEfforts": [{"reasoningEffort": "low"}, {"reasoningEffort": "high"}],
         "defaultReasoningEffort": "high"}
    assert chatgpt.pick_effort("high", m) == "high" and chatgpt.pick_effort("xhigh", m) == "low"
    assert chatgpt.pick_effort("medium", {"supportedReasoningEfforts": [{"reasoningEffort": "high"}],
                                          "defaultReasoningEffort": "high"}) == "high"


def test_time_stamps_are_taken_out():
    assert chatgpt.unstamp("The capital is Canberra. [12:14 PM]") == "The capital is Canberra."
    assert chatgpt.unstamp("[Tuesday 01 December 2026, 12:14 PM] Hi.") == "Hi."
    assert chatgpt.unstamp("(9:05 am) Done.") == "Done."
    assert chatgpt.unstamp("Meet at 10:30 in room [B].") == "Meet at 10:30 in room [B]."


def test_error_kinds():
    assert chatgpt.error_kind("usageLimitExceeded") == "limit"
    assert chatgpt.error_kind("unauthorized") == "signed_out"
    assert chatgpt.error_kind({"httpConnectionFailed": {"httpStatusCode": None}}) == "network"
    assert chatgpt.error_kind("other", '{"code":"model_not_found"}') == "model"
    assert chatgpt.error_kind("other", "something odd") == "failed"


def test_its_own_codex_hooks_are_not_agents(monkeypatch, tmp_path):
    from buddy.agents import hub

    monkeypatch.setattr(chatgpt, "WORK_DIR", tmp_path / "cx")
    assert hub._own_brain(str(tmp_path / "cx" / "oneshot"), "codex")
    assert not hub._own_brain(str(tmp_path / "elsewhere"), "codex")


async def test_codex_hook_from_its_folder_is_ignored(monkeypatch, tmp_path):
    from buddy.agents import hub

    monkeypatch.setattr(chatgpt, "WORK_DIR", tmp_path / "cx")
    out = await hub.handle_hook("codex", {"hook_event_name": "SessionStart", "session_id": "abc",
                                          "cwd": str(tmp_path / "cx")})
    assert out == {}
    assert "abc" not in str(db.q("SELECT * FROM agent_sessions")) if db.q(
        "SELECT name FROM sqlite_master WHERE name = 'agent_sessions'") else True


async def test_bridge_key_picks_the_brain():
    from fastapi import HTTPException

    from buddy import api

    assert api._brain_auth(chatgpt.BRAIN_KEY) is chatgpt.brain
    assert api._brain_auth(antigravity.BRAIN_KEY) is antigravity.brain
    with pytest.raises(HTTPException):
        api._brain_auth("nope")
    assert await api.api_brain_tool({"tool": "open_app", "args": {}}, chatgpt.BRAIN_KEY) == {
        "result": "Error: there is no request in progress."}


def test_builder_follows_the_brain_for_code(monkeypatch):
    from buddy.agents import builder

    db.connect()
    monkeypatch.setattr(builder, "agent_exe", lambda a: "x.exe")
    db.set_setting("build.agent", None)
    db.set_setting("brain.code", None)
    assert builder.pick_agent() == "antigravity"
    db.set_setting("brain.code", "chatgpt")
    assert builder.pick_agent() == "codex"
    assert builder.pick_agent("with claude code") == "claude"
    db.set_setting("brain.code", None)


# ------------------------------------------------------------------ which brain answers

async def test_normal_requests_go_to_chatgpt_and_code_to_antigravity(cx, agy, free):
    r = Router()
    assert await r.handle("what is the meaning of life", source="typed") == "Hello from ChatGPT. How can I help?"
    assert await r.handle("write a python script to rename files", source="typed") == "Hello there. How can I help?"
    assert await r.handle("tell me about the best laptops under 80000", source="typed") == \
        "Hello from ChatGPT. How can I help?"
    assert not free
    rows = db.q("SELECT tier FROM messages WHERE role = 'assistant' ORDER BY id DESC LIMIT 3")
    assert [x["tier"] for x in rows] == ["chatgpt", "antigravity", "chatgpt"]
    # "research X" is a research job of its own now (tests/test_chat_research.py), answered at once.
    from buddy import research_job

    reply = await r.handle("research the best laptops under 80000", source="typed")
    assert reply == "Researching the best laptops under 80000. I'll tell you when it's ready."
    research_job.stop_all()
    for job in list(research_job.JOBS.values()):
        assert (await research_job.wait(job, 10)).state in ("stopped", "done", "failed")


async def test_choices_in_settings(cx, agy, free):
    r = Router()
    db.set_setting("brain.code", "chatgpt")
    assert await r.handle("fix the bug in my app", source="typed") == "Hello from ChatGPT. How can I help?"
    db.set_setting("brain.normal", "antigravity")
    assert await r.handle("tell me a joke", source="typed") == "Hello there. How can I help?"
    db.set_setting("brain.normal", "free")
    assert await r.handle("tell me a joke", source="typed") == "free answer"


async def test_chatgpt_down_hands_on_quietly(monkeypatch, cx, agy, free):
    monkeypatch.setenv("FAKE_CODEX_SIGNED_OUT", "1")
    r = Router()
    # No word about ChatGPT: Antigravity just answers.
    assert await r.handle("what is the meaning of life", source="typed") == "Hello there. How can I help?"
    monkeypatch.setattr(antigravity, "exe_path", lambda: None)
    assert await r.handle("what is the meaning of life", source="typed") == "free answer"


async def test_code_hands_on_to_chatgpt_when_antigravity_is_down(monkeypatch, cx, agy, free):
    monkeypatch.setenv("FAKE_AGY_SIGNED_OUT", "1")
    assert await Router().handle("debug this function for me", source="typed") == "Hello from ChatGPT. How can I help?"


async def test_nothing_answers_says_why(monkeypatch, cx):
    monkeypatch.setenv("FAKE_CODEX_SIGNED_OUT", "1")

    async def none(self, text, conv, source, allow_escalate=True):
        raise llm.NoProvider("none", kind="no_key")
    monkeypatch.setattr(Router, "_free", none)
    reply = await Router().handle("what is the meaning of life", source="typed")
    assert reply.startswith("ChatGPT isn't signed in, and no free AI is set up")


async def test_local_rules_and_claude_stay_first(cx, agy, free, monkeypatch):
    r = Router()
    asked = []

    async def claude(self, text, conv, quick=False):
        asked.append(text)
        return "from Claude"
    monkeypatch.setattr(Router, "_claude", claude)
    assert await r.handle("ask claude what is the meaning of life", source="typed") == "from Claude"
    assert await r.handle("use claude to fix the bug in my app", source="typed") == "from Claude"
    assert len(asked) == 2 and not cx.sent("turn/start")
    ran = []

    async def run(self, name, args, by):
        ran.append(name)
        return "Opened VS Code"
    monkeypatch.setattr(Router, "_run", run)
    assert await r.handle("code kholo", source="typed") == "Opened VS Code"
    assert ran == ["open_app"] and not cx.sent("turn/start")


async def test_web_questions_go_to_chatgpts_own_search(cx, agy, monkeypatch):
    ran = []

    async def atlas_search(question: str, query: str = "") -> str:
        ran.append(question)
        return "Atlas's own answer."
    monkeypatch.setattr(TOOLS["web_answer"], "func", atlas_search)
    r = Router()
    assert await r.handle("weather in Pune today", source="typed") == "Hello from ChatGPT. How can I help?"
    asked = cx.sent("turn/start")[-1]["params"]["input"][0]["text"]
    assert "weather in pune today" in asked.lower() and "web search tool" in asked and not ran
    # ChatGPT can't right now (its limit, say): Atlas's own search answers, as before.
    cx.down_until, cx.down_kind = __import__("time").time() + 60, "limit"
    assert await r.handle("weather in Pune today", source="typed") == "Atlas's own answer."
    assert ran == ["weather in Pune today"]


async def test_web_answer_finding_nothing_goes_to_the_next_brain(cx, agy, monkeypatch):
    async def nothing(question: str, query: str = "") -> str:
        raise ToolError(research.NO_RESULTS)
    monkeypatch.setattr(TOOLS["web_answer"], "func", nothing)
    cx.down_until, cx.down_kind = __import__("time").time() + 60, "limit"
    # ChatGPT is resting, so Antigravity searches with its own tools (and nothing is said about ChatGPT).
    assert await Router().handle("weather in Pune today", source="typed") == "Hello there. How can I help?"


# ------------------------------------------------------------------ code or normal

CODE = [
    "fix the bug in my app", "write a python script to rename files", "add a feature to yourself: dark mode",
    "create a new project called notes that saves notes", "explain this code",
    "my code is throwing a null pointer exception", "debug this function", "how does a for loop work in python",
    "write a function that sorts a list", "make an app for my notes", "build a website for my bakery",
    "refactor the router module", "git commit karo", "mera code chal nahi raha", "python mein ek script likho",
    "ek website banao mere business ke liye", "code likho jo files rename kare", "bug fix karo",
    "what does this error in my react component mean", "set up a fastapi backend", "write unit tests for the parser",
    "review my pull request", "create a regex for emails", "apne aap mein dark mode add karo",
    "convert this javascript to typescript", "naya project banao todo app ka",
]
NORMAL = [
    "code kholo", "open vs code", "vs code kholo", "close vs code", "what's the weather",
    "search diljit dosanjh new song", "research best laptops under 80000", "tell me a joke",
    "write an email to my boss", "write a story about a python", "what is my wifi password",
    "spotify pe arijit ka song chalao", "scan this qr code", "what is the pin code of andheri",
    "apply the promo code", "who won the match", "make a playlist of sad songs", "update spotify",
    "write me a poem in notepad", "set a timer for 10 minutes", "how do i lose weight", "open the app",
    "translate this to hindi", "what time is it", "explain quantum computing", "error code 0x80070005 kya hai",
    "start writing my essay", "tell me about yourself", "mujhe ek joke sunao", "latest news about india",
    "play some music", "", "   ",
]


@pytest.mark.parametrize("text", CODE)
def test_code_requests(text):
    assert kinds.is_code(text) and kinds.classify(text) == "code"


@pytest.mark.parametrize("text", NORMAL)
def test_normal_requests(text):
    assert not kinds.is_code(text) and kinds.classify(text) == "normal"


def test_brain_order():
    db.connect()
    for k in ("brain.normal", "brain.code"):
        db.set_setting(k, None)
    assert kinds.order("normal") == ["chatgpt", "antigravity", "free"]
    assert kinds.order("code") == ["antigravity", "chatgpt", "free"]
    db.set_setting("brain.normal", "antigravity")
    db.set_setting("brain.code", "chatgpt")
    assert kinds.order("normal") == ["antigravity", "chatgpt", "free"]
    assert kinds.order("code") == ["chatgpt", "antigravity", "free"]
    db.set_setting("brain.code", "free")  # not a choice for code
    assert kinds.choice("code") == "antigravity"
    for k in ("brain.normal", "brain.code"):
        db.set_setting(k, None)


# ------------------------------------------------------------------ the internet check

async def test_one_failed_check_is_not_an_outage(monkeypatch):
    results = iter([False, True])

    async def check(timeout=3.0):
        return next(results)
    monkeypatch.setattr(llm, "check_internet", check)
    assert await llm.internet_up(gap=0) is True


async def test_three_failed_checks_in_a_row_are(monkeypatch):
    calls = []

    async def check(timeout=3.0):
        calls.append(1)
        return False
    monkeypatch.setattr(llm, "check_internet", check)
    assert await llm.internet_up(gap=0) is False and len(calls) == 3


async def test_a_held_up_check_says_nothing(monkeypatch):
    # The check itself came back 100 s after it started: Atlas was busy, not the network.
    t = iter([0.0])
    monkeypatch.setattr(llm, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(t, 100.0))}))

    async def check(timeout=3.0):
        return False
    monkeypatch.setattr(llm, "check_internet", check)
    assert await llm.internet_up(gap=0) is None


async def test_check_internet_is_up_when_any_probe_answers(monkeypatch):
    async def connect(host, port):
        if host == "208.67.222.222":
            class W:
                def close(self):
                    pass
            return None, W()
        raise OSError("unreachable")
    monkeypatch.setattr(llm.asyncio, "open_connection", connect)
    assert await llm.check_internet(0.5) is True

    async def never(host, port):
        raise OSError("unreachable")
    monkeypatch.setattr(llm.asyncio, "open_connection", never)
    assert await llm.check_internet(0.5) is False


async def test_watch_keeps_online_through_a_blip(monkeypatch):
    """The loop that used to flip "internet looks down" / "is back" on one failed check."""
    monkeypatch.setattr(llm, "_online", True)
    results = iter([False, True])

    async def check(timeout=3.0):
        return next(results, True)
    monkeypatch.setattr(llm, "check_internet", check)
    monkeypatch.setattr(llm, "RECHECK", 0)

    async def no_local():
        return llm.local_status()
    monkeypatch.setattr(llm, "refresh_local", no_local)
    task = asyncio.create_task(llm.watch_local(every=0.01))
    await asyncio.sleep(0.1)
    task.cancel()
    assert llm.offline() is False


def test_without_ollama_the_offline_brain_is_never_in_the_way(monkeypatch):
    monkeypatch.setattr(llm, "_online", False)
    monkeypatch.setitem(llm._local, "running", False)
    monkeypatch.setitem(llm._local, "models", [])
    assert not llm.local_ready()
    assert llm.LOCAL not in llm.available()
