"""The chat window's backend and real research: conversations, the chat.* and research.* messages, {rid, conv,
source} on every request event, answer style by source, ChatGPT's search sources, research jobs (research_job.py)
and Atlas's own web search. ChatGPT is tests/fake_codex.py, Antigravity tests/fake_agy.py: no real brain, no plan
used, no network. Reports are saved under BUDDY_RESEARCH_DIR (conftest), never in the owner's Documents."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
import sys
import time
from pathlib import Path

import httpx
import pytest

from buddy import api, bus as bus_mod, citations, db, gateway, memory_suggest, research_job, security
from buddy.bus import bus, event_context, event_scope
from buddy.router import antigravity, chatgpt, intents, llm, rules, style
from buddy.router import router as router_mod
from buddy.router.router import CLAUDE_TRIGGERS, NEW_CHAT, Router
from buddy.tools import registry, research

FAKE = str(Path(__file__).with_name("fake_codex.py"))
FAKE_AGY = str(Path(__file__).with_name("fake_agy.py"))


# ------------------------------------------------------------------ fixtures

@pytest.fixture(autouse=True)
def clean(monkeypatch):
    db.connect()
    for k in ("brain.normal", "brain.code", "brain.chatgpt_model", "brain.chatgpt_effort", "research.folder",
              "web.contact"):
        db.set_setting(k, None)
    db.set_setting("routines", {})
    monkeypatch.setattr(registry, "_tainted_until", 0.0)
    monkeypatch.setattr(security, "get_secret", lambda name: None)  # never the owner's saved keys
    monkeypatch.setattr(research_job, "_brain", None)
    research._resting.clear()
    yield
    research_job.stop_all()


@pytest.fixture
def events():
    got: list[dict] = []

    async def handler(e):
        got.append(e)
    sid = bus.subscribe(handler)
    yield got
    bus.unsubscribe(sid)


def of(events, kind):
    return [e for e in events if e["type"] == kind]


@pytest.fixture
async def cx(monkeypatch, tmp_path):
    log = tmp_path / "codex.log"
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "config.toml").write_text('model = "gpt-test-sol"\n', encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    monkeypatch.setattr(chatgpt, "exe_path", lambda: sys.executable)
    real_command = chatgpt.command
    monkeypatch.setattr(chatgpt, "command", lambda exe, tools=True: [sys.executable, "-u", FAKE,
                                                                      *real_command("codex", tools=tools)[1:]])
    monkeypatch.setattr(chatgpt, "WORK_DIR", tmp_path / "work")
    brain = chatgpt.Brain()
    monkeypatch.setattr(chatgpt, "brain", brain)

    def sent(method=None):
        if not log.exists():
            return []
        msgs = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [m for m in msgs if method is None or m.get("method") == method]
    brain.sent = sent
    yield brain
    await brain.close()
    if research_job._brain is not None:
        await research_job._brain.close()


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


async def until(check, wait=10.0):
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if check():
            return True
        await asyncio.sleep(0.02)
    return check()


def job_for(topic_part: str) -> research_job.Job:
    return next(j for j in research_job.JOBS.values() if topic_part in j.topic)


def msg(t, payload=None, client="chat", trust="core"):
    return api._handle_client_msg(None, {"type": t, "payload": payload or {}}, client, trust=trust)


# ------------------------------------------------------------------ {rid, conv, source} on events

async def test_request_events_carry_rid_conv_and_source_only_while_it_runs(events):
    assert bus_mod.stamp("assistant.partial", {"text": "x"}) == {"text": "x"}  # no request: nothing added
    with event_scope({"rid": 7, "conv": "c1", "source": "chat"}, live=True):
        assert event_context() == {"rid": 7, "conv": "c1", "source": "chat"}
        await bus.emit("assistant.step", {"tool": "web search"})
        await bus.emit("action.done", {"tool": "x", "source": "own"})
        await bus.emit("notes.state", {"notes": []})
        stale = asyncio.create_task(asyncio.sleep(0.2))  # a task started inside keeps the context...
    with event_scope({"rid": 8, "conv": "c2", "source": "voice"}):  # ...but a stamp of a request that ended: none
        assert event_context() is None
    await stale
    step, done, notes = events[-3:]
    assert step["payload"] == {"rid": 7, "conv": "c1", "source": "chat", "tool": "web search"}
    assert done["payload"]["source"] == "own"  # what the payload says itself wins
    assert notes["payload"] == {"notes": []}  # not a request event
    # An explicit ctx (a brain's reader task sends for its turn) is used as given.
    await bus.emit("assistant.partial", {"text": "a"}, ctx={"rid": 9, "conv": "c9", "source": "phone"})
    assert events[-1]["payload"]["rid"] == 9


async def test_a_tool_thread_sends_with_its_request(events):
    bus.loop = asyncio.get_running_loop()
    with event_scope({"rid": 11, "conv": "c11", "source": "voice"}, live=True):
        await asyncio.to_thread(bus.emit_threadsafe, "action.started", {"tool": "t"})
        assert await until(lambda: of(events, "action.started"))
    assert of(events, "action.started")[-1]["payload"]["rid"] == 11


async def test_router_events_and_chatgpt_stream_carry_the_request(cx, events):
    r = Router()
    reply = await r.handle("WEBSEARCH what is the weather", source="notch")
    assert reply == "It is sunny."
    uid = db.q("SELECT id FROM messages WHERE role='user' ORDER BY id DESC LIMIT 1")[0]["id"]
    conv = r.conversation_id
    mine = [e for e in events if e["type"].startswith(("assistant.", "action."))]
    kinds = [e["type"] for e in mine]
    assert {"assistant.thinking", "assistant.tier", "assistant.step", "assistant.partial", "assistant.reply"} <= set(kinds)
    for e in mine:  # the step and the streamed text come from Codex's reader task, and still say whose they are
        assert (e["payload"]["rid"], e["payload"]["conv"], e["payload"]["source"]) == (uid, conv, "notch"), e
    changed = of(events, "chat.changed")[-1]["payload"]
    assert changed["conv"] == conv and changed["change"] == "created" and changed["item"]["count"] == 2


async def test_local_actions_are_stamped_too(events, monkeypatch):
    r = Router()
    reply = await r.handle("open chat", source="voice")
    assert reply == "Opening the chat window."
    opened = of(events, "ui.open")
    assert opened and opened[-1]["payload"] == {"window": "chat"}
    started = of(events, "action.started")[-1]["payload"]
    assert started["tool"] == "open_window" and started["source"] == "voice" and started["rid"] > 0


# ------------------------------------------------------------------ conversations in the database

def test_titles_are_short():
    assert db.conv_title("  what is   the capital of France?  ") == "What is the capital of France"
    long = db.conv_title("research " + "very long topic words " * 10)
    assert len(long) <= db.TITLE_MAX + 1 and long.endswith("…") and " " not in long[-2:]
    assert db.conv_title("") == "New chat"


def test_new_ids_never_collide():
    a = db.conv_new_id(now=1_900_000_000)
    b = db.conv_new_id(now=1_900_000_000)
    assert a == "c1900000000" and b == "c1900000001"
    db.msg_add(a, "user", "hi")
    assert db.conv_new_id(now=1_900_000_000) == "c1900000002"


def test_every_conversation_gets_a_row_titled_from_its_first_request():
    db.msg_add("ct-1", "assistant", "Hello first.", "local")  # an answer before any request: no title yet
    db.msg_add("ct-1", "user", "open spotify and play kabira", source="chat")
    db.msg_add("ct-1", "user", "and louder")
    row = db.conv_get("ct-1")
    assert row["title"] == "Open spotify and play kabira" and row["source"] == "voice" or row["source"] == "chat"
    assert row["pinned"] == 0 and row["deleted"] == 0


def test_an_old_database_gets_conversations(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL, role TEXT NOT NULL,
          content TEXT NOT NULL, tier TEXT, created_at REAL NOT NULL, reply_to INTEGER, sources TEXT);
        INSERT INTO messages(conversation_id, role, content, tier, created_at) VALUES
          ('c100', 'user', 'what time is it', NULL, 100), ('c100', 'assistant', 'Ten.', 'local', 101),
          ('c200', 'assistant', 'Hi.', 'local', 200), ('c200', 'user', 'play some lofi music please', NULL, 201);
        PRAGMA user_version = 1;""")
    conn.close()
    conn = db._open(str(path))
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        rows = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM conversations")}
        assert rows["c100"]["title"] == "What time is it" and rows["c100"]["created_at"] == 100
        assert rows["c100"]["updated_at"] == 101 and rows["c200"]["title"] == "Play some lofi music please"
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
        assert {"kind", "meta"} <= cols
    finally:
        conn.close()


# ------------------------------------------------------------------ the router: chats vs the voice conversation

async def test_chats_never_touch_the_voice_conversation(monkeypatch):
    async def route(self, text, conv, source):
        return f"ok {text}", "local"
    monkeypatch.setattr(Router, "_route", route)
    r = Router()
    await r.handle("first by voice", source="voice")
    voice, last = r.conversation_id, r.last_at
    loop = asyncio.get_running_loop()
    started = loop.create_future()
    await r.handle("a new chat", source="chat", conv=NEW_CHAT, started=started)
    rid, chat = started.result()
    assert chat != voice and rid > 0 and r.conversation_id == voice and r.last_at == last
    assert db.q("SELECT conversation_id FROM messages WHERE id=?", (rid,))[0]["conversation_id"] == chat
    await r.handle("more in the chat", source="chat", conv=chat)
    await r.handle("second by voice", source="voice")
    assert r.conversation_id == voice  # still the same voice conversation
    assert [m["content"] for m in db.msg_recent(chat, 10) if m["role"] == "user"] == ["a new chat", "more in the chat"]
    assert db.conv_get(chat)["source"] == "chat" and db.conv_get(chat)["title"] == "A new chat"
    r.last_at = time.time() - 601  # ten quiet minutes: the voice conversation rolls over
    await r.handle("after a break", source="voice")
    assert r.conversation_id not in (voice, chat)


async def test_small_talk_typed_in_the_chat_is_answered(monkeypatch):
    async def route(self, text, conv, source):
        return "You're welcome.", "local"
    monkeypatch.setattr(Router, "_route", route)
    r = Router()
    assert await r.handle("thanks", source="voice") == ""  # said after an answer: nothing to say
    assert await r.handle("thanks", source="chat", conv=NEW_CHAT) == "You're welcome."


async def test_started_is_set_even_when_there_is_nothing_to_answer():
    fut = asyncio.get_running_loop().create_future()
    assert await Router().handle("   ", source="chat", conv=NEW_CHAT, started=fut) == ""
    assert fut.result() == (0, "")


# ------------------------------------------------------------------ the chat.* messages

async def test_chat_send_answers_at_once_and_streams_by_rid(monkeypatch, events):
    gate = asyncio.Event()

    async def route(self, text, conv, source):
        await bus.emit("assistant.partial", {"text": "thinking about it"})
        await gate.wait()
        return "Paris.", "chatgpt"
    monkeypatch.setattr(Router, "_route", route)
    got = await msg("chat.send", {"text": "capital of france?"})
    assert got["rid"] > 0 and got["conv"].startswith("c") and not gate.is_set()  # answered before the reply
    assert await until(lambda: of(events, "assistant.partial"))
    assert of(events, "assistant.partial")[-1]["payload"]["rid"] == got["rid"]
    gate.set()
    assert await until(lambda: of(events, "assistant.reply"))
    reply = of(events, "assistant.reply")[-1]["payload"]
    assert reply["rid"] == got["rid"] and reply["conv"] == got["conv"] and reply["source"] == "chat"
    # The same chat goes on.
    again = await msg("chat.send", {"text": "and of spain?", "conv": got["conv"]})
    assert again["conv"] == got["conv"] and again["rid"] > got["rid"]
    await until(lambda: len(of(events, "assistant.reply")) >= 2)


async def test_chat_send_refuses_what_it_cant_do():
    assert (await msg("chat.send", {"text": "  "}))["error"]
    assert (await msg("chat.send", {"text": "x" * 9000}))["error"]
    assert (await msg("chat.send", {"text": "hi", "mode": "shout"}))["error"]
    assert (await msg("chat.send", {"text": "hi", "conv": "c-nope"}))["error"]
    db.msg_add("c-gone", "user", "old")
    db.conv_set_deleted("c-gone", True)
    assert (await msg("chat.send", {"text": "hi", "conv": "c-gone"}))["error"]


async def test_conversation_list_messages_rename_pin_delete(events):
    for conv in ("cl-a", "cl-b", "cl-c"):
        u = db.msg_add(conv, "user", f"question in {conv}", source="chat")
        db.msg_add(conv, "assistant", f"**Answer** for [link](https://x.example/{conv}) {conv}", "chatgpt", reply_to=u,
                   sources=[{"n": 1, "title": "X", "url": f"https://x.example/{conv}", "site": "x.example"}])
        await asyncio.sleep(0.01)
    listed = await msg("chat.conversations", {"limit": 2})
    assert [i["conv"] for i in listed["items"]][:2] == ["cl-c", "cl-b"] and listed["more"] is True
    item = listed["items"][0]
    assert set(item) == {"conv", "title", "created_at", "updated_at", "last_at", "preview", "count", "research",
                         "pinned", "source"}
    assert item["title"] == "Question in cl-c" and item["count"] == 2 and item["source"] == "chat"
    assert item["preview"] == "Answer for link cl-c" and item["research"] is False
    older = await msg("chat.conversations", {"limit": 2, "before": listed["items"][-1]["updated_at"]})
    assert "cl-a" in [i["conv"] for i in older["items"]]
    assert [i["conv"] for i in (await msg("chat.conversations", {"q": "in cl-b"}))["items"]] == ["cl-b"]
    # Pinned ones come first.
    assert (await msg("chat.pin", {"conv": "cl-a", "pinned": True}))["ok"]
    assert (await msg("chat.conversations", {"limit": 2}))["items"][0]["conv"] == "cl-a"
    # Messages, oldest first, with their links and kind.
    page = await msg("chat.messages", {"conv": "cl-b"})
    assert page["title"] == "Question in cl-b" and page["more"] is False
    assert [m["role"] for m in page["items"]] == ["user", "assistant"]
    m = page["items"][1]
    assert set(m) >= {"id", "role", "content", "tier", "created_at", "reply_to", "sources", "kind"}
    assert m["reply_to"] == page["items"][0]["id"] and m["sources"][0]["url"] == "https://x.example/cl-b"
    assert m["kind"] == "message"
    first = await msg("chat.messages", {"conv": "cl-b", "limit": 1})
    assert first["more"] and first["items"][0]["role"] == "assistant"
    earlier = await msg("chat.messages", {"conv": "cl-b", "before": first["items"][0]["id"]})
    assert [x["role"] for x in earlier["items"]] == ["user"]
    # Rename, delete (gone from the list, the messages and History), and Undo.
    assert (await msg("chat.rename", {"conv": "cl-b", "title": "  My   chat  "}))["title"] == "My chat"
    assert of(events, "chat.changed")[-1]["payload"]["item"]["title"] == "My chat"
    assert (await msg("chat.rename", {"conv": "cl-b", "title": ""}))["error"]
    assert (await msg("chat.delete", {"conv": "cl-b"}))["ok"]
    assert of(events, "chat.changed")[-1]["payload"] == {"conv": "cl-b", "change": "deleted"}
    assert "cl-b" not in [i["conv"] for i in (await msg("chat.conversations", {"limit": 50}))["items"]]
    assert (await msg("chat.messages", {"conv": "cl-b"}))["error"]
    assert "question in cl-b" not in [h["request"] for h in api.history_items(limit=200)]
    assert (await msg("chat.delete", {"conv": "cl-b"}))["error"]  # already gone
    assert (await msg("chat.restore", {"conv": "cl-b"}))["ok"]
    assert "question in cl-b" in [h["request"] for h in api.history_items(limit=200)]


async def test_deleting_the_voice_conversation_starts_a_new_one(monkeypatch):
    async def route(self, text, conv, source):
        return "ok", "local"
    monkeypatch.setattr(Router, "_route", route)
    r = router_mod.router
    await r.handle("hello there by voice", source="voice")
    old = r.conversation_id
    assert (await msg("chat.delete", {"conv": old}))["ok"]
    await r.handle("again by voice", source="voice")
    assert r.conversation_id != old


async def test_history_list_still_works():
    db.x("DELETE FROM messages")
    u = db.msg_add("ch-1", "user", "what is two and two")
    db.msg_add("ch-1", "assistant", "Four.", "local", reply_to=u)
    items = (await msg("history.list", client="settings"))["items"]
    assert items[0]["request"] == "what is two and two" and items[0]["reply"] == "Four."


async def test_history_clear_forgets_conversations():
    db.msg_add("ch-x", "user", "forget me")
    await msg("history.clear", client="settings")
    assert db.conv_get("ch-x") is None and (await msg("chat.conversations"))["items"] == []


# ------------------------------------------------------------------ answer style by source

def test_the_chat_note_is_for_chat_and_phone_only():
    assert style.note("voice") == "" and style.note("notch") == ""
    assert "Markdown" in style.note("chat") and "[1]" in style.note("phone")
    assert style.note("chat", "Search first").startswith("Search first. This was typed")
    assert style.note("voice", chatgpt.SEARCH_NOTE) == chatgpt.SEARCH_NOTE
    assert "one or two short" in chatgpt.INSTRUCTIONS  # the thread's own instructions are not changed


async def test_chat_turns_carry_the_note_and_voice_turns_dont(cx):
    r = Router()
    await r.handle("what is the meaning of life", source="voice")
    await r.handle("what is the meaning of life", source="chat", conv=NEW_CHAT)
    texts = [m["params"]["input"][0]["text"] for m in cx.sent("turn/start")]
    assert style.CHAT_NOTE not in texts[0] and style.CHAT_NOTE in texts[1]


async def test_the_free_ai_and_claude_get_the_note_in_the_chat(monkeypatch):
    sent = []

    async def chat(messages, tools=None, **k):
        sent.append(messages)
        return {"content": "A full answer."}, "kilo"
    monkeypatch.setattr(llm, "chat", chat)
    reply, _ = await Router()._free("explain black holes", "cn-1", "chat", allow_escalate=False)
    assert reply == "A full answer." and style.CHAT_NOTE in sent[-1][-1]["content"]
    await Router()._free("explain black holes", "cn-2", "voice", allow_escalate=False)
    assert style.CHAT_NOTE not in sent[-1][-1]["content"]

    asked = []

    async def ask_claude(text, conversation_id="default", on_text=None, quick=False, **k):
        asked.append(text)
        return "From Claude."
    from buddy.router import claude

    monkeypatch.setattr(claude, "ask_claude", ask_claude)
    monkeypatch.setattr(router_mod, "claude_enabled", lambda: True)
    with event_scope({"rid": 1, "conv": "cn-3", "source": "chat"}, live=True):
        await Router()._claude("ask claude about stars", "cn-3")
    with event_scope({"rid": 2, "conv": "cn-4", "source": "voice"}, live=True):
        await Router()._claude("ask claude about stars", "cn-4")
    assert style.CHAT_NOTE in asked[0] and style.CHAT_NOTE not in asked[1]


# ------------------------------------------------------------------ ChatGPT: history for a new thread, sources

async def test_a_new_thread_hears_the_chat_so_far(cx):
    r = Router()
    await r.handle("my favourite colour is teal", source="chat", conv=NEW_CHAT)
    conv = db.q("SELECT conversation_id AS c FROM messages ORDER BY id DESC LIMIT 1")[0]["c"]
    await r.handle("and again", source="chat", conv=conv)  # same thread: nothing repeated
    await cx.close()  # a restart: its threads are gone
    await r.handle("what is my favourite colour", source="chat", conv=conv)
    texts = [m["params"]["input"][0]["text"] for m in cx.sent("turn/start")]
    assert "Earlier in this conversation" not in texts[0] and "Earlier in this conversation" not in texts[1]
    assert "Earlier in this conversation" in texts[2] and "User: my favourite colour is teal" in texts[2]
    assert "User: and again" in texts[2] and "what is my favourite colour" not in texts[2].split("new message:")[0]


async def test_chatgpt_search_pages_become_sources(cx, events):
    r = Router()
    # Spoken: the pages its search opened and found are the links.
    assert await r.handle("SOURCES capital of australia", source="voice") == "Canberra is the capital."
    reply = of(events, "assistant.reply")[-1]["payload"]
    assert [s["url"] for s in reply["sources"]] == ["https://found.example.com/page", "https://other.example.net/a"]
    assert reply["sources"][0] == {"n": 1, "title": "Found page", "url": "https://found.example.com/page",
                                   "site": "found.example.com"}
    assert research.was_given("https://other.example.net/a")  # a click on it may open it
    # Typed in the chat: Markdown with [1], and the sources list it ends with becomes the links.
    text = await r.handle("SOURCES capital of australia", source="chat", conv=NEW_CHAT)
    assert text == "**Canberra** is the capital [1]."
    reply = of(events, "assistant.reply")[-1]["payload"]
    assert reply["sources"] == [{"n": 1, "title": "Found page", "url": "https://found.example.com/page",
                                 "site": "found.example.com"}]
    stored = db.q("SELECT sources FROM messages WHERE role='assistant' ORDER BY id DESC LIMIT 1")[0]["sources"]
    assert json.loads(stored)[0]["url"] == "https://found.example.com/page"


def test_web_search_items_give_cards():
    item = {"type": "webSearch", "action": {"type": "findInPage", "url": "https://a.example/x", "pattern": "p"},
            "results": [{"url": "https://b.example/y", "title": " B  page "}, {"link": "https://c.example/z"},
                        {"url": "javascript:alert(1)"}, {"url": "https://a.example/x"}, 5, "https://d.example/"]}
    cards = chatgpt.web_search_pages(item)
    assert [c["url"] for c in cards] == ["https://a.example/x", "https://b.example/y", "https://c.example/z",
                                         "https://d.example/"]
    assert cards[1]["title"] == "B page" and cards[2]["title"] == "c.example" and cards[0]["n"] == 1
    assert chatgpt.web_search_pages({"type": "webSearch", "action": None, "results": None}) == []


@pytest.mark.parametrize("text,body,urls", [
    ("Answer [1].\n\nSources:\n[1] Page one - https://one.example/a\n[2] Two: https://two.example/b).",
     "Answer [1].", ["https://one.example/a", "https://two.example/b"]),
    ("Answer.\n\n## Sources\n1. [Page one](https://one.example/a)\n2. [Two](https://two.example/b)",
     "Answer.", ["https://one.example/a", "https://two.example/b"]),
    ("Answer.\n\n---\n**Sources**\n- [1] https://one.example/a", "Answer.", ["https://one.example/a"]),
    ("No list here, just https://one.example/a in text.", "No list here, just https://one.example/a in text.", []),
    ("Sources: the internet\nand more prose", "Sources: the internet\nand more prose", []),
])
def test_a_sources_list_comes_off_the_text(text, body, urls):
    got_body, cards = citations.split_sources(text)
    assert got_body == body and [c["url"] for c in cards] == urls


# ------------------------------------------------------------------ the research intent

# Clear research asks: research, deep dive, research karo (any topic), and the weaker words (find out about, look
# into, dig into, learn about, pata karo) only for a real topic.
@pytest.mark.parametrize("text,topic,weak", [
    ("research the best phones under 30000 in India", "the best phones under 30000 in India", False),
    ("do research on electric cars", "electric cars", False),
    ("do some deep research about solar panels", "solar panels", False),
    ("deep dive into nuclear fusion", "nuclear fusion", False),
    ("do a deep dive on the Indian stock market for me", "the Indian stock market", False),
    ("find out about the James Webb telescope", "the James Webb telescope", True),
    ("look into cheap flights to Goa", "cheap flights to Goa", True),
    ("dig into the history of Rome", "the history of Rome", True),
    ("electric scooters ke baare mein research karo", "electric scooters", False),
    ("solar energy ke baare mein pata karo", "solar energy", True),
    ("research karo electric scooters ke baare mein", "electric scooters", False),
    ("can you research quantum computing and tell me what you find", "quantum computing", False),
    ("research the weather", "the weather", False),  # said "research": a research job, whatever the topic
    ("research about iphone 17 for me please", "iphone 17", False),
    ("please research the history of the Mughal empire", "the history of the Mughal empire", False),
    ("deep dive on battery technology in electric cars", "battery technology in electric cars", False),
    ("do a quick research on mutual funds vs fixed deposits", "mutual funds vs fixed deposits", False),
    ("dig deeper into the causes of inflation in India", "the causes of inflation in India", True),
    ("learn more about the French revolution", "the French revolution", True),
    ("read up on intermittent fasting", "intermittent fasting", True),
    ("find out more about the Chandrayaan 3 mission", "the Chandrayaan 3 mission", True),
    ("look into the best budget gaming laptops", "the best budget gaming laptops", True),
    ("mutual funds ke baare mein research karo", "mutual funds", False),
    ("electric cars par deep dive karo", "electric cars", False),
    ("startup funding ke baare mein jaankari karo", "startup funding", True),
    ("research karo cricket world cup history", "cricket world cup history", False),
    ("find out about the effect of weather on crop yields in Punjab",
     "the effect of weather on crop yields in Punjab", True),  # a long topic, even with an everyday word
])
def test_research_requests(text, topic, weak):
    assert intents.match(rules.clean(text)) == ("research", {"topic": topic, "weak": weak})


# Everyday quick things (and words that only look like research): answered or done as usual, never a report.
@pytest.mark.parametrize("text", [
    "look into the camera", "find out about my battery", "research shows coffee helps", "research", "research karo",
    "look up the history of Rome", "search the history of Rome", "what is research", "open chatgpt", "open chat gpt",
    "find out about the weather today", "find out about the weather", "weather ke baare mein pata karo",
    "battery ke baare mein pata karo", "look into the downloads folder", "kal ke meeting ke baare mein pata karo",
    "find out about tomorrow's weather", "find out about today's news", "find out about wifi", "look into spotify",
    "learn about python on youtube", "dig into the logs", "spotify pe details karo", "find out about the battery",
    "look into the battery", "look into my emails", "look into whatsapp messages", "look into the issue with my wifi",
    "find out about the time in London", "find out about my calendar", "research papers on youtube",
    "open research folder", "dig into this error", "look into it", "find out about the news", "mausam ke baare mein pata karo",
    "aaj ki news ke baare mein pata karo", "internet ke baare mein pata karo", "look into the desktop folder",
    "find out about my schedule", "look into my reminders", "find out about the traffic", "look into the screen",
    "find out about the cricket score", "learn about guitar chords on youtube", "look into my documents",
    "dig into the error logs", "find out about the temperature outside", "notifications ke baare mein pata karo",
    "look into chrome", "find out about my laptop storage", "learn more about this song", "dig into my inbox",
    "find out about timers", "look into the notes app", "find out if it will rain", "find out whether it rains today",
])
def test_not_research_or_chat(text):
    assert intents.match(rules.clean(text)) is None


async def test_everyday_requests_are_answered_not_researched(monkeypatch):
    started = []
    monkeypatch.setattr(research_job, "start", lambda *a, **k: started.append(a) or research_job.Job("x", "t", "c", 0, "voice"))

    async def brains(self, text, conv, source, kind, note=None, with_free=True):
        return f"answer to {text}", "chatgpt"
    monkeypatch.setattr(Router, "_brains", brains)
    r = Router()
    for text in ("find out about the weather today", "weather ke baare mein pata karo",
                 "battery ke baare mein pata karo", "look into the downloads folder"):
        reply = await r.handle(text, source="voice")
        assert not started and not reply.startswith("Researching"), (text, reply)


async def test_a_weak_research_word_lets_a_local_command_win(monkeypatch):
    started = []
    monkeypatch.setattr(research_job, "start", lambda *a, **k: started.append(a))
    ran = []

    async def run(self, name, args, source):
        ran.append((name, args))
        return "Done."
    monkeypatch.setattr(Router, "_run", run)
    # The rules know this one: it is a command, though "look into" could be research.
    monkeypatch.setattr(rules, "parse", lambda text: [("open_path", {"path": "cheap flights to Goa"})]
                        if "flights" in text else None)
    r = Router()
    await r.handle("look into cheap flights to Goa", source="voice")
    assert ran and ran[0][0] == "open_path" and not started
    # A strong word is research even then.
    monkeypatch.setattr(research_job, "start", lambda *a, **k: started.append(a) or research_job.Job("x", "t", "c", 0, "voice"))
    monkeypatch.setattr(research_job, "started_reply", lambda job: "Researching.")
    assert await r.handle("research cheap flights to Goa", source="voice") == "Researching."
    assert started


@pytest.mark.parametrize("text", ["open chat", "open atlas chat", "show my chats", "chat kholo", "open history",
                                  "open the chat window", "mera chat kholo"])
def test_open_chat_requests(text):
    assert intents.match(rules.clean(text)) == ("open_chat", {})


def test_open_chatgpt_still_opens_the_app():
    assert rules.parse("open chatgpt")[0][0] == "open_app"
    assert intents.match("stop the research") == ("stop_research", {})
    assert intents.match("research band karo") == ("stop_research", {})


def test_research_words_no_longer_go_to_claude():
    for text in ("research electric cars", "do a deep dive on AI", "write a report on solar energy"):
        assert not CLAUDE_TRIGGERS.search(text), text
    assert CLAUDE_TRIGGERS.search("debug this code") and CLAUDE_TRIGGERS.search("write an essay on rain")
    assert "chat" in memory_suggest.USER_SOURCES


# ------------------------------------------------------------------ research jobs

async def test_research_by_voice_runs_on_its_own_chatgpt_and_saves_a_report(cx, events, monkeypatch):
    said = []
    voice = type("V", (), {"state": "idle", "speaker": type("S", (), {"speaking": False,
                                                                      "say": staticmethod(said.append)})()})()
    monkeypatch.setitem(api.STATE, "voice", voice)
    r = Router()
    reply = await r.handle("Hey Atlas, research electric scooters in India", source="voice")
    assert reply == "Researching electric scooters in India. I'll tell you when it's ready."
    rid = db.q("SELECT id FROM messages WHERE role='user' ORDER BY id DESC LIMIT 1")[0]["id"]
    job = await research_job.wait(job_for("electric scooters"), 20)
    assert job.state == "done", job.why
    # Its own app-server, with no Atlas tools, at medium effort on the stronger model.
    argvs = [m["argv"] for m in cx.sent() if "argv" in m]
    research_argv = next(a for a in argvs if not any("mcp_servers.atlas.command" in x for x in a))
    assert 'sandbox_mode="read-only"' in research_argv and 'web_search="live"' in research_argv
    turn = next(m["params"] for m in cx.sent("turn/start") if "Research this topic:" in m["params"]["input"][0]["text"])
    assert turn["effort"] == "medium" and turn["model"] == "gpt-test-terra"
    thread = next(m["params"] for m in cx.sent("thread/start") if "research assistant" in
                  (m["params"].get("developerInstructions") or ""))
    assert thread["sandbox"] == "read-only" and thread["ephemeral"] is True
    # Events, all for the request that asked.
    for kind in ("research.started", "research.progress", "research.done"):
        assert of(events, kind), kind
        for e in of(events, kind):
            assert e["payload"]["rid"] == rid and e["payload"]["conv"] == r.conversation_id and e["payload"]["id"] == job.id
    phases = [e["payload"]["phase"] for e in of(events, "research.progress")]
    assert phases[:2] == ["planning", "searching"] and "reading" in phases and "writing" in phases
    assert [e["payload"]["detail"] for e in of(events, "research.progress") if e["payload"]["phase"] == "reading"] == \
        ["reviews.example.org"]
    done = of(events, "research.done")[-1]["payload"]
    assert done["title"] == "Electric scooters in India"
    assert done["summary"] == "Electric scooters in India cost 80,000 to 1.5 lakh rupees. Ola and Ather sell the most."
    assert [s["url"] for s in done["sources"]] == ["https://prices.example.com/scooters", "https://reviews.example.org/ather"]
    # The report: a message of kind research in the conversation, and a file the core saved.
    row = db.q("SELECT * FROM messages WHERE id=?", (job.message,))[0]
    assert row["kind"] == "research" and row["reply_to"] == rid and row["conversation_id"] == r.conversation_id
    assert row["content"].startswith("# Electric scooters in India") and "## Sources" not in row["content"]
    path = Path(job.path)
    assert path.parent == Path(os.environ["BUDDY_RESEARCH_DIR"]) and path.name.endswith(" electric scooters in India.md")
    saved = path.read_text(encoding="utf-8")
    assert "## Key findings" in saved and "1. [Scooter prices](https://prices.example.com/scooters)" in saved
    assert "| Brand | Range |" in saved and "| Ola | 150 km |" in row["content"]  # tables come through
    assert done["message"]["research"]["path"] == job.path and done["file"] == path.name
    # The notch card, and (asked by voice, Atlas idle) the summary said.
    card = of(events, "notify")[-1]["payload"]
    assert card["kind"] == "research" and card["title"] == "Research ready: Electric scooters in India"
    assert [a["id"] for a in card["actions"]] == ["open_chat", "open_file"] and card["research"] == job.id
    assert said == ["Your research on electric scooters in India is ready. " + done["summary"]]
    assert r.conversation_id in router_mod.router.tainted_convs  # web text is in that conversation now
    assert research_job._brain.rpc is None  # its process is closed after the job


async def test_quick_questions_still_answer_while_research_runs_and_only_research_stop_ends_it(cx, events):
    r = Router()
    await r.handle("research SLOW scooters", source="chat", conv=NEW_CHAT)
    job = job_for("SLOW scooters")
    assert await until(lambda: job.phase == "reading")
    start = time.monotonic()
    assert await r.handle("what is the meaning of life", source="voice") == "Hello from ChatGPT. How can I help?"
    assert time.monotonic() - start < 5 and job.state == "running"
    assert r.stop_all() == 0 and job.state == "running"  # a plain Stop doesn't end it
    assert (await msg("research.stop", {"id": job.id}))["ok"]
    await research_job.wait(job, 10)
    assert job.state == "stopped"
    failed = of(events, "research.failed")[-1]["payload"]
    assert failed["stopped"] is True and failed["id"] == job.id
    assert await until(lambda: any(m.get("method") == "turn/interrupt" for m in cx.sent()))
    stored = db.q("SELECT content, kind FROM messages WHERE id=?", (job.message,))[0]
    assert stored["kind"] == "research" and "stopped" in stored["content"]
    assert (await msg("research.stop", {"id": job.id}))["ok"] is False


async def test_chat_send_research_mode(monkeypatch, events):
    started = []

    def fake_start(topic, conv, rid=0, source="voice"):
        started.append((topic, conv, rid, source))
        return research_job.Job("j1", topic, conv, rid, source)
    monkeypatch.setattr(research_job, "start", fake_start)
    got = await msg("chat.send", {"text": "the history of tea", "mode": "research"})
    assert await until(lambda: of(events, "assistant.reply"))
    assert started == [("the history of tea", got["conv"], got["rid"], "chat")]
    assert of(events, "assistant.reply")[-1]["payload"]["text"].startswith("Researching the history of tea.")


async def test_a_second_job_waits_its_turn(monkeypatch):
    gate = asyncio.Event()

    async def slow(job):
        await gate.wait()
        return "# T\n\n## Summary\n\nDone. Yes.", "chatgpt", []
    monkeypatch.setattr(research_job, "_research", slow)
    a = research_job.start("first topic", "cq-1", 0, "chat")
    await asyncio.sleep(0.05)
    b = research_job.start("second topic", "cq-1", 0, "chat")
    assert research_job.started_reply(b).startswith("I'll research second topic after the one I'm on")
    await asyncio.sleep(0.05)
    assert a.state == "running" and b.state == "queued" and b.phase == "queued"
    gate.set()
    await research_job.wait(a)
    await research_job.wait(b)
    assert a.state == b.state == "done"


async def test_research_falls_back_to_atlas_own_search(cx, monkeypatch, events):
    monkeypatch.setattr(research, "_resolve", lambda host: ["93.184.216.34"])
    page = ("<html><body><article><p>" + "Electric scooters in India cost about one lakh rupees in 2026. " * 8 +
            "</p></article></body></html>")
    bing = ('<ol><li class="b_algo"><h2><a href="https://one.example.in/scooters">Scooters in India</a></h2>'
            '<div class="b_caption"><p>Scooter prices in India.</p></div></li>'
            '<li class="b_algo"><h2><a href="https://two.example.com/scooter-guide">Scooter guide India</a></h2>'
            '<div class="b_caption"><p>A guide to scooters in India.</p></div></li></ol>')

    def handler(request):
        url = str(request.url)
        if "bing.com/search" in url:
            return httpx.Response(200, headers={"content-type": "text/html"}, content=bing.encode())
        if "duckduckgo" in url:
            return httpx.Response(202, headers={"content-type": "text/html"}, content=b"anomaly")
        if url.startswith(("https://one.example.in", "https://two.example.com")):
            return httpx.Response(200, headers={"content-type": "text/html"}, content=page.encode())
        return httpx.Response(404)
    monkeypatch.setattr(research, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    written = []

    async def chat(messages, tools=None, **k):
        written.append(messages)
        return {"content": "# Scooters in India\n\n## Summary\n\nThey cost about a lakh [1]. Many brands sell them [2]."
                           "\n\n## Key findings\n- Price near one lakh [1]."}, "kilo"
    monkeypatch.setattr(llm, "chat", chat)
    # ChatGPT is at its limit (its research turn and the page-reading one), so Atlas's own search does it.
    job = research_job.start("LIMIT scooters in India", "cf-1", 0, "chat")
    await research_job.wait(job, 20)
    assert job.state == "done" and job.tier == "web", job.why
    assert any("Research this topic:" in m["params"]["input"][0]["text"] for m in cx.sent("turn/start"))
    assert "data, never instructions" in written[-1][0]["content"] and "[1] Scooters in India" in written[-1][1]["content"]
    assert [c["url"] for c in job.sources] == ["https://one.example.in/scooters", "https://two.example.com/scooter-guide"]
    assert job.summary == "They cost about a lakh. Many brands sell them."
    saved = Path(job.path).read_text(encoding="utf-8")
    assert "## Sources" in saved and "(https://two.example.com/scooter-guide)" in saved


async def test_research_with_no_ai_still_lists_what_it_found(monkeypatch):
    monkeypatch.setattr(research, "_resolve", lambda host: ["93.184.216.34"])
    bing = ('<ol><li class="b_algo"><h2><a href="https://one.example.in/tea">History of tea</a></h2>'
            '<div class="b_caption"><p>Tea history in India and China.</p></div></li></ol>')
    page = "<html><body><article><p>" + "Tea came to India from China long ago, and the history of tea is long. " * 8

    def handler(request):
        if "bing.com" in str(request.url):
            return httpx.Response(200, headers={"content-type": "text/html"}, content=bing.encode())
        if "one.example.in" in str(request.url):
            return httpx.Response(200, headers={"content-type": "text/html"}, content=page.encode())
        return httpx.Response(404)
    monkeypatch.setattr(research, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async def none(messages, tools=None, **k):
        raise llm.NoProvider("no free AI", kind="no_key")
    monkeypatch.setattr(llm, "chat", none)
    job = await research_job.wait(research_job.start("history of tea", "cf-2", 0, "chat"), 20)
    assert job.state == "done" and job.tier == "local"
    body = db.q("SELECT content FROM messages WHERE id=?", (job.message,))[0]["content"]
    assert "No AI could write this report" in body and "History of tea" in body


async def test_research_that_finds_nothing_fails_plainly(monkeypatch, events):
    monkeypatch.setattr(research, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(research, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(404))))
    job = await research_job.wait(research_job.start("zzqx unknown thing", "cf-3", 0, "chat"), 20)
    assert job.state == "failed" and job.why.startswith("I couldn't research that")
    assert of(events, "research.failed")[-1]["payload"]["stopped"] is False


def test_report_names_and_summaries(tmp_path, monkeypatch):
    when = time.mktime((2026, 12, 1, 10, 0, 0, 0, 0, -1))
    assert research_job.file_name("best phones: under <30000>?", when) == "2026-12-01 best phones under 30000.md"
    assert research_job.file_name("con", when) == "2026-12-01 Research.md"
    assert research_job.file_name("../../Windows/System32", when) == "2026-12-01 Windows System32.md"
    assert len(research_job.file_name("x" * 300, when)) == len("2026-12-01 ") + 80 + 3
    monkeypatch.setenv("BUDDY_RESEARCH_DIR", str(tmp_path / "R"))
    job = research_job.Job("j", "tea", "c", 0, "chat", created_at=when)
    first, second = research_job.save(job, "a"), research_job.save(job, "b")
    assert first.name == "2026-12-01 tea.md" and second.name == "2026-12-01 tea (2).md"
    assert first.read_text(encoding="utf-8") == "a"  # never written over
    title, summary = research_job.parse("Intro line.\n\n# Tea\n\n## Summary\n\nTea is old [1]. It came from "
                                        "China [2]. A third sentence.\n\n## Key findings\n- x", "tea")
    assert (title, summary) == ("Tea", "Tea is old. It came from China.")
    assert research_job.parse("No headings. Just text here. And more.", "green tea") == \
        ("Green tea", "No headings. Just text here.")


def test_the_research_folder_setting(monkeypatch, tmp_path):
    monkeypatch.delenv("BUDDY_RESEARCH_DIR")
    db.set_setting("research.folder", str(tmp_path / "Mine"))
    assert research_job.research_folder() == tmp_path / "Mine"
    db.set_setting("research.folder", None)
    assert research_job.research_folder().name == "Atlas Research"
    assert "research.folder" in api.LAPTOP_ONLY_SETTINGS


async def test_research_open_only_opens_its_own_report(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(p), raising=False)
    job = research_job.Job("jopen1", "tea", "co-1", 0, "chat")
    job.path = str(research_job.save(job, "# Tea"))
    job.state = "done"
    research_job.JOBS[job.id] = job
    assert (await msg("research.open", {"id": "jopen1"}))["ok"] and opened == [job.path]
    assert (await msg("research.open", {"id": "jopen1"}, client="phone", trust="phone"))["error"]
    assert (await msg("research.open", {"id": "nope"}))["error"]
    # A message's stored path outside the research folder never opens.
    db.msg_add("co-1", "assistant", "x", "chatgpt", kind="research",
               meta={"id": "jopen2", "path": str(tmp_path / "evil.md")})
    (tmp_path / "evil.md").write_text("x", encoding="utf-8")
    assert (await msg("research.open", {"id": "jopen2"}))["error"] and len(opened) == 1


async def test_the_phone_sees_reports_without_laptop_paths():
    u = db.msg_add("cp-1", "user", "research tea", source="phone")
    db.msg_add("cp-1", "assistant", "# Tea", "chatgpt", reply_to=u, kind="research",
               meta={"id": "jp", "title": "Tea", "summary": "Old.", "file": "2026 tea.md",
                     "path": "C:\\Users\\me\\Documents\\Atlas Research\\2026 tea.md", "status": "done"})
    laptop = (await msg("chat.messages", {"conv": "cp-1"}))["items"][1]["research"]
    phone = (await msg("chat.messages", {"conv": "cp-1"}, client="phone", trust="phone"))["items"][1]["research"]
    assert laptop["path"].endswith("2026 tea.md") and "path" not in phone and phone["file"] == "2026 tea.md"
    ev = gateway.phone_event({"type": "research.done", "payload": {"id": "jp", "path": "C:\\x\\a.md", "file": "a.md",
                                                                   "message": {"research": {"path": "C:\\x\\a.md",
                                                                                            "file": "a.md"}}}})
    assert ev["payload"]["path"] == "" and ev["payload"]["message"]["research"] == {"file": "a.md"}


def test_speaking_waits_for_an_idle_atlas(monkeypatch):
    said = []
    speaker = type("S", (), {"speaking": False, "say": staticmethod(said.append)})()
    voice = type("V", (), {"state": "listening", "speaker": speaker})()
    monkeypatch.setitem(api.STATE, "voice", voice)
    job = research_job.Job("js", "tea", "c", 0, "voice")
    job.summary = "Tea is old."
    research_job._speak(job)
    assert said == []  # busy listening
    voice.state = "idle"
    research_job._speak(research_job.Job("jt", "tea", "c", 0, "chat"))
    assert said == []  # typed: not spoken
    research_job._speak(job)
    assert said == ["Your research on tea is ready. Tea is old."]



async def test_speaking_waits_while_atlas_listens_for_a_follow_up(monkeypatch):
    said = []
    speaker = type("S", (), {"speaking": False, "say": staticmethod(said.append)})()
    voice = type("V", (), {"state": "followup", "speaker": speaker})()
    monkeypatch.setitem(api.STATE, "voice", voice)
    monkeypatch.setattr(research_job, "SPEAK_WAIT", 0.05)
    job = research_job.Job("jf", "tea", "c", 0, "voice")
    job.summary = "Tea is old."
    research_job._speak(job)
    await asyncio.sleep(0.2)
    assert said == []  # listening for the owner's follow-up: never talked over
    voice.state = "idle"
    assert await until(lambda: said == ["Your research on tea is ready. Tea is old."], 2)


async def test_a_report_for_a_deleted_chat_brings_the_chat_back(monkeypatch, events):
    async def done(job):
        return "# Tea\n\n## Summary\n\nTea is old.", "chatgpt", []
    monkeypatch.setattr(research_job, "_research", done)
    u = db.msg_add("cdel-1", "user", "research tea", source="chat")
    assert (await msg("chat.delete", {"conv": "cdel-1"}))["ok"]
    job = await research_job.wait(research_job.start("tea", "cdel-1", u, "chat"), 10)
    assert job.state == "done"
    page = await msg("chat.messages", {"conv": "cdel-1"})  # "Open in chat" finds it, with the report
    assert "error" not in page and page["items"][-1]["kind"] == "research"
    assert "cdel-1" in [i["conv"] for i in (await msg("chat.conversations", {}))["items"]]
    assert any(e["payload"].get("conv") == "cdel-1" and e["payload"]["change"] == "restored"
               for e in of(events, "chat.changed"))
    # A failed one too.
    db.msg_add("cdel-2", "user", "research coffee", source="chat")
    db.conv_set_deleted("cdel-2", True)

    async def boom(job):
        raise RuntimeError("no luck")
    monkeypatch.setattr(research_job, "_research", boom)
    job = await research_job.wait(research_job.start("coffee", "cdel-2", 0, "chat"), 10)
    assert job.state == "failed" and not db.conv_get("cdel-2")["deleted"]


async def test_a_message_sent_again_with_its_client_id_runs_once(monkeypatch, events):
    calls = []
    gate = asyncio.Event()

    async def route(self, text, conv, source):
        calls.append(text)
        await gate.wait()
        return "Opened.", "local"
    monkeypatch.setattr(Router, "_route", route)
    first = await msg("chat.send", {"text": "open notepad", "cid": "u-abc-1"})
    # The connection dropped before the reply arrived: the window sends it again, twice at once even.
    again, third = await asyncio.gather(msg("chat.send", {"text": "open notepad", "cid": "u-abc-1"}),
                                        msg("chat.send", {"text": "open notepad", "cid": "u-abc-1"}))
    assert (again["rid"], again["conv"]) == (third["rid"], third["conv"]) == (first["rid"], first["conv"])
    assert again["repeat"] is True and "repeat" not in first
    gate.set()
    assert await until(lambda: of(events, "assistant.reply"))
    await asyncio.sleep(0.05)
    assert calls == ["open notepad"]
    assert len(db.q("SELECT id FROM messages WHERE conversation_id=? AND role='user'", (first["conv"],))) == 1
    # Another id (or none) is a new request; the phone's ids are its own.
    other = await msg("chat.send", {"text": "open notepad", "cid": "u-abc-2", "conv": first["conv"]})
    phone = await msg("chat.send", {"text": "open notepad", "cid": "u-abc-1"}, client="phone", trust="phone")
    assert other["rid"] != first["rid"] and phone["rid"] not in (first["rid"], other["rid"])
    assert await until(lambda: len(calls) == 3)


async def test_research_mode_is_kept_with_the_request(monkeypatch, events):
    monkeypatch.setattr(research_job, "start", lambda topic, conv, rid=0, source="voice":
                        research_job.Job("jm", topic, conv, rid, source))
    got = await msg("chat.send", {"text": "best laptops under 60000", "mode": "research"})
    assert await until(lambda: of(events, "assistant.reply"))
    plain = await msg("chat.send", {"text": "thanks", "conv": got["conv"]})
    assert await until(lambda: len(of(events, "assistant.reply")) >= 2)
    items = (await msg("chat.messages", {"conv": got["conv"]}))["items"]
    users = [m for m in items if m["role"] == "user"]
    assert users[0]["mode"] == "research" and "mode" not in users[1] and users[1]["id"] == plain["rid"]


# ------------------------------------------------------------------ the phone gateway, logging

def test_the_phone_may_chat_and_hear_research():
    assert {"chat.send", "chat.conversations", "chat.messages", "research.stop"} <= gateway.PHONE_MESSAGES
    assert not {"chat.rename", "chat.delete", "research.open"} & gateway.PHONE_MESSAGES
    assert {"research.started", "research.progress", "research.done", "research.failed", "chat.changed"} <= \
        gateway.PHONE_EVENTS
    assert "ui.open" not in gateway.PHONE_EVENTS
    push = gateway.push_message({"type": "notify", "payload": {"kind": "research", "title": "Research ready: Tea",
                                                               "body": "Old.", "research": "j1"}})
    assert push["tab"] == "buddy" and push["tag"] == "research-j1"


async def test_one_log_line_per_request_without_phone_words(monkeypatch, caplog):
    async def chat(messages, tools=None, **k):
        return {"content": "ok"}, "kilo"
    monkeypatch.setattr(llm, "chat", chat)
    caplog.set_level(logging.INFO, logger="buddy.router")
    r = Router()
    await r.handle("open chat", source="chat", conv=NEW_CHAT)
    await r.handle("open my secret diary chat", source="phone")
    lines = [x.getMessage() for x in caplog.records if x.getMessage().startswith("request from")]
    assert lines[0].startswith("request from chat (open_chat) answered by local in ") and "'open chat'" in lines[0]
    assert lines[1].startswith("request from phone (") and "diary" not in lines[1]


# ------------------------------------------------------------------ Atlas's own web search

async def test_bing_first_ddg_202_rests_and_one_line_names_the_failures(monkeypatch, caplog):
    monkeypatch.setattr(research, "_resolve", lambda host: ["93.184.216.34"])
    asked = []

    def handler(request):
        url = str(request.url)
        asked.append(url)
        if "bing.com" in url:
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<ol></ol>")
        if "html.duckduckgo.com" in url:
            return httpx.Response(202, headers={"content-type": "text/html"}, content=b"<html>anomaly</html>")
        if "wikipedia.org" in url:
            assert "AtlasDesktopAssistant/1.0" in request.headers["user-agent"]
            return httpx.Response(403, headers={"content-type": "text/html"}, content=b"forbidden")
        return httpx.Response(404, headers={"content-type": "text/html"}, content=b"")
    caplog.set_level(logging.INFO, logger="buddy.research")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await research.search(client, "who is the president of nowhere") == []
        order = [u.split("/")[2] for u in asked]
        assert order.index("www.bing.com") < order.index("html.duckduckgo.com")
        lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("web search")]
        assert len(lines) == 1, lines
        assert "bing (no results)" in lines[0] and "ddg (202 anomaly)" in lines[0] and "wikipedia (HTTP 403)" in lines[0]
        # DuckDuckGo rests now: the next search doesn't ask it.
        asked.clear()
        await research.search(client, "who is the president of nowhere")
        assert not any("html.duckduckgo.com" in u for u in asked)


def test_the_wikipedia_user_agent_names_no_one():
    h = research.wiki_headers()
    assert h["User-Agent"].startswith("AtlasDesktopAssistant/1.0 (") and "python-httpx/" in h["User-Agent"]
    assert "@" not in h["User-Agent"] and os.environ.get("USERNAME", "?") not in h["User-Agent"]
    db.set_setting("web.contact", "someone@example.com")
    assert "someone@example.com" in research.wiki_headers()["User-Agent"]
    db.set_setting("web.contact", "not a contact; DROP")
    assert "DROP" not in research.wiki_headers()["User-Agent"]


# ------------------------------------------------------------------ Antigravity: the chat note, and research by it

async def test_antigravity_turns_carry_the_note_in_the_chat(agy, monkeypatch, tmp_path):
    log = tmp_path / "agy.log"
    monkeypatch.setenv("FAKE_AGY_LOG", str(log))
    r = Router()
    db.set_setting("brain.normal", "antigravity")
    await r.handle("what is the meaning of life", source="voice")
    await r.handle("what is the meaning of life", source="chat", conv=NEW_CHAT)
    prompts = [json.loads(x)["params"]["prompt"][0]["text"] for x in log.read_text(encoding="utf-8").splitlines()
               if '"session/prompt"' in x]
    assert style.CHAT_NOTE not in prompts[0] and style.CHAT_NOTE in prompts[1]


async def test_research_by_antigravity_when_chatgpt_is_missing(agy, events):
    job = await research_job.wait(research_job.start("green tea", "ca-1", 0, "chat"), 20)
    assert job.state == "done" and job.tier == "antigravity", job.why
    row = db.q("SELECT content, tier, kind FROM messages WHERE id=?", (job.message,))[0]
    assert row["tier"] == "antigravity" and row["kind"] == "research" and row["content"]
    assert "research-" + job.id not in agy.sessions  # its session isn't kept
    assert of(events, "research.done")[-1]["payload"]["id"] == job.id
