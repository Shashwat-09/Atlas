"""Settings > History: conversations (request + answer pairs) and the action log."""

import asyncio

from buddy import api, db
from buddy.router import llm


def _fresh():
    db.connect()
    db.x("DELETE FROM messages")
    db.x("DELETE FROM actions_log")


def _cmd(t, payload=None):
    return asyncio.run(api._handle_client_msg(None, {"type": t, "payload": payload or {}}, "settings"))


def test_pairs_each_request_with_its_answer_newest_first():
    _fresh()
    db.msg_add("c1", "user", "open chrome")
    db.msg_add("c1", "assistant", "Chrome is ready", "local")
    db.msg_add("c2", "user", "what is the capital of France")
    db.msg_add("c1", "user", "thanks")  # no answer (small talk) in c1
    db.msg_add("c2", "assistant", "Paris.", "claude")
    items = _cmd("history.list")["items"]
    assert [i["request"] for i in items] == ["thanks", "what is the capital of France", "open chrome"]
    assert items[0]["reply"] is None and items[0]["conv"] == "c1"
    assert items[1]["reply"] == "Paris." and items[1]["tier_label"] == "Claude"  # answer from its own conversation
    assert items[2]["reply"] == "Chrome is ready" and items[2]["tier_label"] == "Local"
    assert all(isinstance(i["at"], float) for i in items)


def test_answer_after_the_next_request_is_not_paired():
    _fresh()
    db.msg_add("c1", "user", "first")
    db.msg_add("c1", "user", "second")
    db.msg_add("c1", "assistant", "answer to second", "local")
    items = _cmd("history.list")["items"]
    assert {i["request"]: i["reply"] for i in items} == {"first": None, "second": "answer to second"}


def test_free_tier_shows_the_provider_name():
    _fresh()
    prov = llm.CATALOG[0]
    db.msg_add("c1", "user", "hi there")
    db.msg_add("c1", "assistant", "Hello!", prov.name)
    item = _cmd("history.list")["items"][0]
    assert item["tier"] == prov.name and item["tier_label"] == (prov.label or prov.name)


def test_search_limit_and_before():
    _fresh()
    for i in range(5):
        db.msg_add("c1", "user", f"request {i}")
        db.msg_add("c1", "assistant", "the weather is sunny" if i == 3 else f"reply {i}", "local")
    assert [i["request"] for i in _cmd("history.list", {"q": "sunny"})["items"]] == ["request 3"]
    assert [i["request"] for i in _cmd("history.list", {"q": "request 1"})["items"]] == ["request 1"]
    assert _cmd("history.list", {"q": "100%"})["items"] == []  # LIKE wildcards are literal
    page = _cmd("history.list", {"limit": 2})["items"]
    assert [i["request"] for i in page] == ["request 4", "request 3"]
    older = _cmd("history.list", {"limit": 2, "before": page[-1]["at"]})["items"]
    assert all(i["at"] < page[-1]["at"] for i in older)


def test_actions_list():
    _fresh()
    db.action_log("open_app", {"name": "chrome"}, "safe", "Opened Chrome", True, "voice")
    db.action_log("delete_file", {"path": "x"}, "confirm", "Error: denied", False, "notch")
    items = _cmd("actions.list", {"limit": 10})["items"]
    assert [i["tool"] for i in items] == ["delete_file", "open_app"]
    assert items[0]["ok"] is False and items[1]["ok"] is True
    assert items[1]["args"] == {"name": "chrome"} and items[1]["result"] == "Opened Chrome"
    assert items[1]["by"] == "voice" and isinstance(items[1]["at"], float)
    assert len(_cmd("actions.list", {"limit": 1})["items"]) == 1


def test_clear_history():
    _fresh()
    db.msg_add("c1", "user", "hello")
    db.msg_add("c1", "assistant", "hi", "local")
    db.action_log("open_app", {}, "safe", "ok", True, "voice")
    res = _cmd("history.clear")
    assert res == {"ok": True, "count": 1}
    assert _cmd("history.list")["items"] == []
    assert _cmd("actions.list")["items"] == []


def test_overlapping_requests_keep_their_own_answers():
    # A slow Claude request A, and a quick local request B answered in between.
    _fresh()
    a = db.msg_add("c1", "user", "request A")
    b = db.msg_add("c1", "user", "request B")
    db.msg_add("c1", "assistant", "answer B", "local", reply_to=b)
    db.msg_add("c1", "assistant", "answer A", "claude", reply_to=a)
    items = {i["request"]: (i["reply"], i["tier"]) for i in _cmd("history.list")["items"]}
    assert items == {"request A": ("answer A", "claude"), "request B": ("answer B", "local")}


def test_answers_in_request_order_are_not_swapped():
    _fresh()
    a = db.msg_add("c1", "user", "request A")
    b = db.msg_add("c1", "user", "request B")
    db.msg_add("c1", "assistant", "answer A", "claude", reply_to=a)
    db.msg_add("c1", "assistant", "answer B", "local", reply_to=b)
    items = {i["request"]: i["reply"] for i in _cmd("history.list")["items"]}
    assert items == {"request A": "answer A", "request B": "answer B"}


def test_a_linked_answer_is_never_borrowed_by_an_unanswered_request():
    _fresh()
    db.msg_add("c1", "user", "still waiting")
    b = db.msg_add("c1", "user", "quick one")
    db.msg_add("c1", "assistant", "quick answer", "local", reply_to=b)
    items = {i["request"]: i["reply"] for i in _cmd("history.list")["items"]}
    assert items == {"still waiting": None, "quick one": "quick answer"}


def test_old_database_gets_the_reply_to_column(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL, "
                "role TEXT NOT NULL, content TEXT NOT NULL, tier TEXT, created_at REAL NOT NULL)")
    old.execute("INSERT INTO messages(conversation_id, role, content, created_at) VALUES('c', 'user', 'hi', 1)")
    old.commit()
    old.close()
    db.close()
    try:
        db.connect(path)
        assert db.msg_add("c", "assistant", "hello", "local", reply_to=1) == 2
        assert db.history_list()[0]["reply"] == "hello"
    finally:
        db.close()
        db.connect()


def test_router_links_the_answer_to_its_request(monkeypatch):
    from buddy.router import router as router_mod

    _fresh()
    r = router_mod.Router()

    async def route(text, conv, source):
        return f"done: {text}", "local"

    async def no_emit(*a, **k):
        return None

    monkeypatch.setattr(r, "_route", route)
    monkeypatch.setattr(router_mod.bus, "emit", no_emit)
    asyncio.run(r.handle("open notepad", "test"))
    rows = db.q("SELECT id, role, reply_to FROM messages ORDER BY id")
    assert rows[1]["role"] == "assistant" and rows[1]["reply_to"] == rows[0]["id"]


def test_clear_history_starts_a_new_conversation():
    from buddy.router import claude
    from buddy.router.router import router

    _fresh()
    router._conv()
    old = router.conversation_id
    claude._sessions[old] = ("session-1", 0.0)
    _cmd("history.clear")
    assert old not in claude._sessions
    assert router.last_at == 0.0  # the next request gets a fresh conversation id
