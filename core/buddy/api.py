"""HTTP + WebSocket API (localhost only).

/ws        notch and phone: event stream in both directions
/ext       Chrome extension bridge
/hooks/*   agent hooks (Claude Code HTTP hooks, relay for Codex)
/api/*     small request/response endpoints (phone, health)
/phone     the phone web app (static files; it authenticates with the token)
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, File, Header, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from . import (__version__, clipboard, remote, config, confirm, db, media, memory, memory_suggest, models, phone,
               phone_auth, screenshare, security, shelf)
from .agents import hub, installer, launch
from .bus import bus, make_event
from .router import antigravity, chatgpt, llm
from .router.router import FREE_TOOLS, router
from .tools import browser, power
from .tools.registry import ToolError

log = logging.getLogger("buddy.api")
_background: set[asyncio.Task] = set()  # long jobs started from Settings (the offline model's download)

app = FastAPI(title="Atlas", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
STATE: dict[str, Any] = {"voice": None}


def _in_clip_dir(path: str) -> bool:
    try:
        return Path(path).resolve().parent == config.CLIP_IMG_DIR.resolve()
    except (OSError, ValueError):
        return False


def _auth(token: str | None) -> None:
    if not security.check_token(token):
        raise HTTPException(status_code=401, detail="bad token")


# ---------------- snapshot ----------------

def snapshot() -> dict[str, Any]:
    voice = STATE.get("voice")
    return {
        "version": __version__,
        "settings": db.all_settings(),
        "secrets": security.secret_status(),
        "llm_providers": llm.catalog(),
        "llm_local": llm.local_status(),
        "power": power.pending(),
        "voice": {"state": voice.state if voice else "off", "error": voice.error if voice else "voice disabled",
                  "muted": voice.muted if voice else False, "level": round(getattr(voice, "level", 0.0), 4)},
        "models": models.status(),
        "clipboard": db.clip_list(60),
        **db.notes_state(),
        "agents": hub.sessions(),
        "usage": dict(hub.usage),
        "permissions": hub.pending(),
        "agent_messages": hub.queued(),
        "confirms": confirm.pending(),
        "hooks": installer.status(),
        "extension": browser.bridge.connected,
        "actions": db.action_recent(30),
        # Cached: the fresh check runs sc and powercfg, which must not block the event loop.
        "remote": {**remote.cached_status(), "tailscale": bool(phone.tailscale_exe())},
        "media": media.current,
        "shelf": shelf.items(),
        "memory_suggestion": memory_suggest.current(),
        # Phones viewing the screen now: the notch says "Phone is viewing your screen" (screenshare.py).
        "screen": screenshare.hub.state(),
        # Research jobs running or waiting (research_job.py), for the chat window and the notch.
        "research": _research_jobs(True),
    }


def _research_jobs(laptop: bool) -> list[dict[str, Any]]:
    from . import research_job

    return [j.view(laptop) for j in research_job.active()]


# ---------------- history (Settings > History) ----------------

def tier_label(tier: str | None) -> str:
    """How a reply's tier reads in the History list: Local, Claude, or the free provider's name."""
    if not tier:
        return ""
    fixed = {"local": "Local", "claude": "Claude", "vision": "Vision", "error": "Error", "free": "Free AI",
             "antigravity": "Antigravity", "chatgpt": "ChatGPT"}
    if tier in fixed:
        return fixed[tier]
    prov = llm.PROVIDERS.get(tier)
    return (prov.label or prov.name) if prov else tier


def history_items(search: str | None = None, limit: Any = 50, before: Any = None) -> list[dict[str, Any]]:
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 50
    try:
        before = float(before) if before is not None else None
    except (TypeError, ValueError):
        before = None
    rows = db.history_list(str(search)[:200] if search else None, limit, before)
    return [{"id": r["id"], "conv": r["conv"], "request": r["request"], "reply": r["reply"],
             "tier": r["tier"], "tier_label": tier_label(r["tier"]), "at": r["at"],
             **({"sources": _sources(r.get("sources"))} if r.get("sources") else {})} for r in rows]


def _sources(raw: Any) -> list[dict[str, Any]]:
    """A web answer's stored links, as the notch shows them (bad rows are dropped)."""
    try:
        items = json.loads(raw) if isinstance(raw, str) else []
    except ValueError:
        return []
    return [{k: c[k] for k in ("n", "title", "url", "site", "quote") if k in c}
            for c in items if isinstance(c, dict) and str(c.get("url", "")).startswith(("https://", "http://"))]


def correction_items(limit: Any = 200) -> list[dict[str, Any]]:
    """Times the user said Atlas got it wrong, newest first."""
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 200
    return [{"id": r["id"], "request": r["request"], "reply": r["reply"], "tier": r["tier"],
             "tier_label": tier_label(r["tier"]), "correction": r["correction"], "at": r["created_at"]}
            for r in db.correction_list(limit)]


def actions_items(limit: Any = 100) -> list[dict[str, Any]]:
    try:
        limit = max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 100
    out = []
    for r in db.action_recent(limit):
        try:
            args = json.loads(r.get("args_json") or "{}")
        except json.JSONDecodeError:
            args = {}
        out.append({"id": r["id"], "tool": r["tool"], "args": args, "risk": r["risk"], "result": r["result"],
                    "ok": bool(r["ok"]), "by": r["initiated_by"], "at": r["created_at"]})
    return out


# ---------------- WebSocket for notch / phone ----------------

# Settings only the laptop itself may change. The phone gateway calls _handle_client_msg with
# trust="phone" (its signed-in session), whatever the client calls itself.
LAPTOP_ONLY_SETTINGS = {screenshare.ALLOW_INPUT_KEY, "research.folder"}


# ---------------- the chat window and research (router.handle, research_job.py) ----------------

CHAT_TEXT_MAX = 8000
TITLE_MAX = 80
CHAT_SEND_WAIT = 10.0  # seconds chat.send waits for the request to be stored before it answers


# chat.send's client ids seen lately ("<trust>:<cid>" -> (when, the request's (rid, conv) future)), so a message
# sent again after a dropped connection is answered with the first one's rid and conv instead of running twice.
SENT_TTL = 600.0
SENT_MAX = 500
_SENT: dict[str, tuple[float, asyncio.Future]] = {}


def _sent_before(key: str) -> asyncio.Future | None:
    """The (rid, conv) future of a chat.send with this client id in the last SENT_TTL seconds, else None."""
    now = time.monotonic()
    for k in [k for k, (at, _) in _SENT.items() if now - at > SENT_TTL]:
        del _SENT[k]
    while len(_SENT) >= SENT_MAX:
        del _SENT[next(iter(_SENT))]
    hit = _SENT.get(key) if key else None
    if hit and hit[1].get_loop() is not asyncio.get_running_loop():
        del _SENT[key]  # from an event loop that has ended (the core restarted in the same process)
        return None
    return hit[1] if hit else None


def _num(v: Any, kind: type, default: Any = None) -> Any:
    try:
        return kind(v) if v is not None and v != "" else default
    except (TypeError, ValueError):
        return default


def _preview(text: str | None, n: int = 160) -> str:
    """One line of a message for the chat list: no Markdown marks, no links."""
    t = re.sub(r"\[([^\]]*)\]\((?:https?://)[^)]*\)", r"\1", text or "")
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|>\s*|\|)", "", t, flags=re.M)
    t = " ".join(re.sub(r"[*_`|#]+", "", t).split())
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def conversation_item(row: dict[str, Any]) -> dict[str, Any]:
    """A conversation as the chat window's list shows it."""
    return {"conv": row["conv"], "title": row.get("title") or "New chat", "created_at": row["created_at"],
            "updated_at": row["updated_at"], "last_at": row.get("last_at") or row["updated_at"],
            "preview": _preview(row.get("preview")), "count": int(row.get("count") or 0),
            "research": bool(row.get("research")), "pinned": bool(row.get("pinned")),
            "source": row.get("source") or "voice"}


async def chat_changed(conv: str, change: str) -> None:
    """Tell the chat windows (and the phone) a conversation was made, changed or deleted.
    change: created | updated | renamed | pinned | deleted | restored."""
    try:
        row = db.conv_one(conv) if change != "deleted" else None
    except Exception:
        log.exception("couldn't read conversation %s", conv)
        return
    await bus.emit("chat.changed", {"conv": conv, "change": change,
                                    **({"item": conversation_item(row)} if row else {})})


async def _chat_msg(t: str, p: dict[str, Any], client: str, trust: str) -> Any:
    from . import research_job
    from .router.router import NEW_CHAT

    laptop = trust == "core"
    if t == "chat.send":
        # A request typed in the chat window (or the phone's Atlas tab). The answer streams as events with this
        # rid and conv; the reply comes as soon as the request is stored.
        text = str(p.get("text") or "").strip()
        if not text:
            return {"error": "Type something first."}
        if len(text) > CHAT_TEXT_MAX:
            return {"error": f"That's too long ({CHAT_TEXT_MAX} characters at most)."}
        mode = p.get("mode") or "chat"
        if mode not in ("chat", "research"):
            return {"error": "mode is 'chat' or 'research'"}
        conv = str(p.get("conv") or "").strip()
        if conv:
            row = db.conv_get(conv)
            if row is None or row["deleted"]:
                return {"error": "That chat isn't there any more."}
        source = "phone" if trust == "phone" else "chat"
        # The window's own id for this message: sent again after a dropped connection, it is the same request,
        # answered with what the first one got (never run twice).
        cid = str(p.get("cid") or "")[:100]
        key = f"{trust}:{cid}" if cid else ""
        started = _sent_before(key)
        repeat = started is not None
        if started is None:
            started = asyncio.get_running_loop().create_future()
            if key:
                _SENT[key] = (time.monotonic(), started)
            task = asyncio.create_task(router.handle(text, source=source, conv=conv or NEW_CHAT,
                                                     mode="research" if mode == "research" else None, started=started))
            _background.add(task)
            task.add_done_callback(_background.discard)
        try:
            rid, conv_id = await asyncio.wait_for(asyncio.shield(started), CHAT_SEND_WAIT)
        except asyncio.TimeoutError:
            return {"error": "Atlas is busy; try again in a moment."}
        again = {"repeat": True} if repeat else {}
        if not rid:
            return {"rid": 0, "conv": conv_id or conv, "ignored": True, **again}
        return {"rid": rid, "conv": conv_id, **again}
    if t == "chat.conversations":
        rows, more = await asyncio.to_thread(db.conv_list, str(p.get("q") or "")[:200] or None,
                                             _num(p.get("before"), float), _num(p.get("limit"), int, 30))
        return {"items": [conversation_item(r) for r in rows], "more": more}
    if t == "chat.messages":
        conv = str(p.get("conv") or "")
        row = db.conv_get(conv) if conv else None
        if row is None or row["deleted"]:
            return {"error": "That chat isn't there any more."}
        rows, more = await asyncio.to_thread(db.conv_messages, conv, _num(p.get("before"), int),
                                             _num(p.get("limit"), int, 50))
        return {"conv": conv, "title": row["title"] or "New chat", "source": row["source"], "more": more,
                "items": [research_job.message_view(r, laptop=laptop) for r in rows],
                "research": [j.view(laptop) for j in research_job.active() if j.conv == conv]}
    if t == "chat.rename":
        conv = str(p.get("conv") or "")
        title = " ".join(str(p.get("title") or "").split())[:TITLE_MAX]
        if not title:
            return {"error": "Give it a name first."}
        if not db.conv_rename(conv, title):
            return {"error": "That chat isn't there any more."}
        await chat_changed(conv, "renamed")
        return {"ok": True, "title": title}
    if t == "chat.pin":
        conv = str(p.get("conv") or "")
        if not db.conv_pin(conv, bool(p.get("pinned"))):
            return {"error": "That chat isn't there any more."}
        await chat_changed(conv, "pinned")
        return {"ok": True}
    if t in ("chat.delete", "chat.restore"):
        conv = str(p.get("conv") or "")
        deleting = t == "chat.delete"
        if not db.conv_set_deleted(conv, deleting):
            return {"error": "That chat isn't there any more." if deleting else "That chat can't be brought back."}
        if deleting:
            if conv == router.conversation_id:
                router.new_conversation()  # the next voice request starts a new conversation
            chatgpt.brain.forget(conv)
        await chat_changed(conv, "deleted" if deleting else "restored")
        return {"ok": True}
    if t == "research.stop":
        return {"ok": research_job.stop(str(p.get("id") or ""))}
    if t == "research.list":
        return {"items": [j.view(laptop) for j in research_job.active()]}
    if t == "research.open":
        # Open a saved report on the laptop: by the job's id, from the file the core saved (never a client's path).
        if not laptop:
            return {"error": "Open it on the laptop."}
        path = _report_path(str(p.get("id") or ""))
        if path is None:
            return {"error": "That report's file isn't there any more."}
        await asyncio.to_thread(os.startfile, str(path))
        return {"ok": True}
    return {"error": f"unknown message type {t}"}


def _report_path(job_id: str) -> Path | None:
    """The file a research job saved, if it is still in the research folder."""
    from . import research_job

    if not job_id:
        return None
    job = research_job.get(job_id)
    path = job.path if job is not None else ""
    if not path:
        for r in db.q("SELECT meta FROM messages WHERE kind='research' AND meta LIKE ? ORDER BY id DESC LIMIT 5",
                      (f'%"{job_id}"%',)):
            try:
                meta = json.loads(r["meta"] or "{}")
            except ValueError:
                continue
            if meta.get("id") == job_id and meta.get("path"):
                path = str(meta["path"])
                break
    if not path:
        return None
    p = Path(path)
    try:
        if p.suffix.lower() != ".md" or not p.is_file():
            return None
        folder = research_job.research_folder().resolve()
        return p if p.resolve().parent == folder else None
    except OSError:
        return None


SAY_TEXT_MAX = 6000  # characters of one "Read aloud" (a long report is cut, not refused)


def _say_text(text: Any, voice: Any, trust: str) -> dict[str, Any]:
    """voice.say_text: Read aloud from the chat window. Stops what Atlas is saying first, like Settings' samples."""
    if trust != "core":
        return {"error": "Read aloud plays on the laptop only."}
    t = " ".join(str(text or "").split())[:SAY_TEXT_MAX]
    if not t:
        return {"error": "There's nothing to read."}
    if os.environ.get("BUDDY_NO_SOUND") == "1":
        return {"ok": False, "error": "Sound is off for this copy of Atlas."}
    if voice is None or getattr(voice, "speaker", None) is None:
        return {"error": "Atlas's voice isn't running."}
    voice.speaker.stop()
    voice.speaker.say(t, max_chars=SAY_TEXT_MAX)
    return {"ok": True}


def setting_error(key: Any, value: Any) -> str | None:
    """Why a value can't be saved for this setting, or None. Only settings with a fixed set of values are checked."""
    if key == "notch.hover_open" and value not in config.NOTCH_HOVER_OPEN:
        return 'The notch opens on "rest" or "click".'
    if key == "notch.hover_delay_ms":
        lo, hi = config.NOTCH_HOVER_DELAY_MS
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not lo <= value <= hi:
            return f"The rest time is {lo} to {hi} ms."
    if key == "aliases":
        from .open_preview import alias_error

        return alias_error(value)
    return None


async def _handle_client_msg(ws: WebSocket, msg: dict[str, Any], client: str, trust: str = "core") -> Any:
    """trust: "core" (this laptop, with the core's key: /ws and /api/command) or "phone" (a phone
    session through the gateway). It comes from the route the message arrived on, never from `client`."""
    t, p = msg.get("type", ""), msg.get("payload") or {}
    voice = STATE.get("voice")

    # --- "Only my voice": the voiceprint in Settings > Voice (voice/speaker.py)
    if t.startswith("voiceprint."):
        from .voice import speaker

        return await speaker.command(t, p, voice)
    # ---

    if t == "command.text":
        asyncio.create_task(router.handle(p.get("text", ""), source=client))
    elif t.startswith(("chat.", "research.")):
        return await _chat_msg(t, p, client, trust)
    elif t == "voice.ptt" and voice:
        voice.push_to_talk(bool(p.get("down")), p.get("mode", "command"))
    elif t == "voice.listen" and voice:
        voice.listen_toggle()
    elif t == "media.control":
        from .tools.system import media_control

        await media_control(p.get("action", "play_pause"))
    elif t == "voice.mute" and voice:
        voice.set_muted(bool(p.get("muted")))
    elif t == "assistant.stop":
        # Voice first: it must not speak or listen on when the request under it ends.
        heard = voice.stop_everything() if voice else False
        answering = router.busy  # each of these says itself that it stopped
        stopped = router.stop_all(voice.requests if voice else None)
        if not answering:
            await bus.emit("assistant.stopped", {"request": "", "source": client})
        return {"ok": bool(heard or stopped)}
    elif t == "voice.stop_speaking" and voice:
        voice.speaker.stop()
    elif t == "confirm.answer":
        return {"ok": confirm.answer(p.get("id", ""), p.get("choice", "deny"))}
    elif t == "agent.permission.answer":
        # answers: Claude's questions answered in the notch (question text -> answer).
        answers = p.get("answers") if isinstance(p.get("answers"), dict) else None
        return {"ok": hub.answer(p.get("id", ""), p.get("choice", "deny"), source=client,
                                 note=str(p.get("note") or ""), answers=answers)}
    elif t == "agent.message":
        return await _agent_message(str(p.get("session_id", "")), str(p.get("text") or ""))
    elif t == "agent.continue":
        return await _agent_continue(str(p.get("session_id", "")), str(p.get("text") or ""))
    elif t == "agent.new":
        return await _agent_new(str(p.get("target", "")), str(p.get("text") or ""), p.get("cwd"))
    elif t == "agent.session.remove":
        await hub.remove_session(str(p.get("session_id", "")))
    elif t == "agent.recent_dirs":
        return {"dirs": await asyncio.to_thread(hub.recent_dirs)}
    elif t == "chrome.setup":
        try:
            return {"ok": True, "message": await asyncio.to_thread(launch.chrome_setup)}
        except Exception as e:
            return {"error": str(e)}
    elif t == "clipboard.use":
        paste = bool(p.get("paste"))
        if paste and trust != "core":
            # Pasting presses Ctrl+V in whatever window has focus: from the phone that is typing on the laptop,
            # so it follows the laptop-only "Allow tapping and scrolling from the phone" switch (and the lock).
            reason = await asyncio.to_thread(screenshare.refusal)
            if reason:
                return {"ok": False, "error": reason}
        ok = await asyncio.to_thread(clipboard.use_item, int(p["id"]), paste)
        return {"ok": ok}
    elif t == "clipboard.pin":
        # "Pin" is the old name for star: starred clips never expire.
        db.clip_pin(int(p["id"]), bool(p.get("pinned")))
        await bus.emit("clipboard.changed", {"items": db.clip_list(60)})
    elif t == "clipboard.delete":
        # The image file stays until the next start, so Undo can bring the item back.
        db.clip_delete(int(p["id"]))
        await bus.emit("clipboard.changed", {"items": db.clip_list(60)})
    elif t == "clipboard.set_text":
        # Text sent from the phone onto the laptop's clipboard (it then shows in the history too).
        await asyncio.to_thread(clipboard.set_text, str(p.get("text", ""))[:100_000])
    elif t == "shelf.add":
        n = await asyncio.to_thread(shelf.add, [str(x) for x in (p.get("paths") or [])][:20])
        await bus.emit("shelf.changed", {"items": shelf.items()})
        return {"added": n}
    elif t == "shelf.remove":
        shelf.remove(int(p["id"]))
        await bus.emit("shelf.changed", {"items": shelf.items()})
    elif t == "shelf.open":
        return {"ok": await asyncio.to_thread(shelf.open_item, int(p["id"]))}
    elif t == "shelf.reveal":
        return {"ok": await asyncio.to_thread(shelf.reveal, int(p["id"]))}
    elif t == "clipboard.restore":
        it = dict(p.get("item") or {})
        if it.get("file_path") and not _in_clip_dir(it["file_path"]):
            it["file_path"] = None  # only Atlas's own clipboard images may be restored
        db.clip_restore(it)
        await bus.emit("clipboard.changed", {"items": db.clip_list(60)})
    elif t == "todo.restore":
        row = db.todo_add(p.get("text", ""), p.get("due_at"))
        if p.get("done"):
            db.todo_set(row["id"], True)
        await bus.emit("notes.state", db.notes_state())
    elif t == "notes.restore":
        db.note_upsert(p.get("body", ""))
        await bus.emit("notes.state", db.notes_state())
    elif t == "clipboard.search":
        return {"items": db.clip_list(100, p.get("q") or None)}
    elif t == "notes.upsert":
        db.note_upsert(p.get("body", ""), p.get("id"))
        await bus.emit("notes.state", db.notes_state())
    elif t == "notes.delete":
        db.note_delete(int(p["id"]))
        await bus.emit("notes.state", db.notes_state())
    elif t == "todo.add":
        db.todo_add(p.get("text", ""), p.get("due_at"))
        await bus.emit("notes.state", db.notes_state())
    elif t == "todo.set":
        db.todo_set(int(p["id"]), p.get("done"), p.get("text"))
        await bus.emit("notes.state", db.notes_state())
    elif t == "todo.delete":
        db.todo_delete(int(p["id"]))
        await bus.emit("notes.state", db.notes_state())
    elif t == "event.delete":
        db.event_delete(int(p["id"]))
        await bus.emit("notes.state", db.notes_state())
    elif t == "event.restore":
        # Undo: the same event back, with the heads-ups it already gave, so none repeats.
        ev = p.get("event") or {}
        title = str(ev.get("title") or "").strip()[:120]
        start, end = float(ev.get("start_at") or 0), float(ev.get("end_at") or 0)
        if title and 0 < start < end:
            from .tools import events as events_tool

            created = float(ev.get("created_at") or time.time())
            sent = int(ev.get("sent") or 0)
            # The island's copy of "sent" can be stale (it isn't refreshed after each heads-up), so the
            # server decides: every heads-up whose moment has already passed counts as given.
            now = time.time()
            moments = events_tool.headsup_moments({"start_at": start, "created_at": created})
            sent |= sum(bit for bit, (moment, _label) in moments.items() if moment <= now)
            db.event_add(title, start, end, ev.get("notes"), created, sent)
        await bus.emit("notes.state", db.notes_state())
    elif t == "timer.cancel":
        db.timer_cancel(int(p["id"]))
        await bus.emit("notes.state", db.notes_state())
    elif t == "app.info":
        # Settings > About. Laptop paths, so never to a phone.
        if trust != "core":
            return {"error": "Only on the laptop."}
        return {"version": __version__, "data_dir": str(config.DATA_DIR), "log": str(config.LOG_PATH)}
    elif t == "apps.preview":
        # Settings > Apps and sites > Test: what "open <name>" would open. Reads only; opens nothing.
        if trust != "core":
            return {"error": "Test names in Settings on the laptop."}
        from .open_preview import preview

        return await asyncio.to_thread(preview, p.get("name"), p.get("target"))
    elif t == "history.list":
        return {"items": history_items(p.get("q") or None, p.get("limit") or 50, p.get("before"))}
    elif t == "actions.list":
        return {"items": actions_items(p.get("limit") or 100)}
    elif t == "memory.suggestion.keep":
        return await memory_suggest.keep(p.get("id"))
    elif t == "memory.suggestion.dismiss":
        return await memory_suggest.dismiss(p.get("id"))
    elif t == "history.clear":
        on_show = memory_suggest.current()
        n = db.history_clear()
        if on_show:
            await bus.emit("memory.suggestion.closed", {"id": on_show["id"]})
        # Cleared means forgotten: the next request starts a new conversation, and Claude's
        # saved sessions for the old ones are not resumed.
        from .router import claude as claude_tier

        router.new_conversation()
        claude_tier._sessions.clear()
        antigravity.brain.sessions.clear()
        chatgpt.brain.threads.clear()
        await bus.emit("history.cleared", {"count": n})
        return {"ok": True, "count": n}
    elif t == "corrections.list":
        return {"items": correction_items(p.get("limit") or 200)}
    elif t == "corrections.delete":
        db.correction_delete(int(p["id"]))
        await bus.emit("corrections.changed", {})
        return {"ok": True}
    elif t == "corrections.clear":
        n = db.correction_clear()
        await bus.emit("corrections.changed", {})
        return {"ok": True, "count": n}
    elif t == "settings.set":
        if trust != "core" and p.get("key") in LAPTOP_ONLY_SETTINGS:
            return {"error": "Turn this on in Settings on the laptop."}
        if (bad := setting_error(p.get("key"), p.get("value"))):
            return {"error": bad}
        if p.get("key") == "routines":
            loop = memory.routine_loop(p.get("value"))
            if loop:
                # It would run its own steps again and again (a scheduled one with nobody watching).
                return {"error": f"{loop.capitalize()} runs itself, so it wasn't saved. Take out the step that "
                                 f"starts {loop} again."}
        db.set_setting(p["key"], p.get("value"))
        if voice and p["key"] in ("voice.wake_phrases", "voice.single_word_buddy", "voice.wake_threshold"):
            voice.reload_wake()  # takes effect now, not at the next restart
        await bus.emit("settings.changed", {"settings": db.all_settings()})
        if p["key"] == "clipboard.keep_minutes":
            # A shorter keep time applies now, so the list matches the new setting at once.
            await bus.emit("clipboard.changed", {"items": db.clip_list(60)})
    elif t == "secret.set":
        security.set_secret(p["name"], p.get("value"))
        await bus.emit("secrets.changed", {"secrets": security.secret_status()})
    elif t == "llm.get_key":
        # Open the provider's key page. Only catalog URLs, never one sent by the client.
        prov = llm.PROVIDERS.get(p.get("provider", ""))
        if prov is None or not prov.key_url.startswith("https://"):
            return {"error": "unknown provider"}
        await asyncio.to_thread(os.startfile, prov.key_url)
    elif t == "source.open":
        # A web answer's source link, clicked in the notch or History. Only links Atlas itself gave as
        # sources open, never any address a client sends.
        from .tools import browser, research

        url = str(p.get("url") or "")
        if not url.startswith(("https://", "http://")) or not research.was_given(url):
            return {"error": "unknown link"}
        await browser.open_website(url)
    elif t == "llm.order":
        # The user's failover order: the ids they put first, then everything else.
        order = [n for n in p.get("order", []) if n in llm.PROVIDERS]
        db.set_setting("llm.providers", order)
        await bus.emit("llm.providers", {"providers": llm.catalog()})
    elif t == "secret.test":
        result = await llm.test_key(p["provider"])
        # The test may have picked a model: let the Settings screen show it.
        await bus.emit("llm.providers", {"providers": llm.catalog()})
        return {"result": result}
    elif t == "llm.local.refresh":
        st = await llm.refresh_local()
        await bus.emit("llm.local", {"local": st})
        return st
    elif t == "llm.local.start":
        res = await asyncio.to_thread(llm.start_local)

        async def look_again() -> None:
            for _ in range(6):  # Ollama takes a few seconds to answer
                await asyncio.sleep(2.5)
                st = await llm.refresh_local()
                await bus.emit("llm.local", {"local": st})
                if st["running"]:
                    return
        job = asyncio.create_task(look_again())
        _background.add(job)
        job.add_done_callback(_background.discard)
        return res
    elif t == "llm.local.pull":
        # Minutes long: it runs on its own and reports progress and the result as "llm.local" events.
        job = asyncio.create_task(llm.pull_local())
        _background.add(job)
        job.add_done_callback(_background.discard)
    elif t == "llm.local.test":
        return await llm.local_selftest()
    elif t == "routine.schedule":
        from . import routines

        name = str(p.get("name") or "")
        if p.get("schedule") is not None and name not in memory.routines():
            return {"error": "no routine with that name"}
        try:
            saved = routines.set_schedule(name, p.get("schedule"))
        except ToolError as e:
            return {"error": str(e)}
        await bus.emit("settings.changed", {"settings": db.all_settings()})
        return {"ok": True, "text": routines.describe(saved) if saved else ""}
    elif t == "power.cancel":
        return {"message": await power.power("cancel")}
    elif t == "hooks.install":
        hold = int(db.get_setting("agents.permission_hold_seconds"))
        fn = {"claude": installer.install_claude, "codex": installer.install_codex,
              "antigravity": installer.install_antigravity, "mcp": installer.install_mcp,
              "statusline": installer.install_statusline}[p["agent"]]
        res = await asyncio.to_thread(fn, hold)
        await bus.emit("hooks.changed", {"hooks": installer.status(), "message": res})
        return {"message": res}
    elif t == "hooks.uninstall":
        fn = {"claude": installer.uninstall_claude, "codex": installer.uninstall_codex,
              "antigravity": installer.uninstall_antigravity, "mcp": installer.uninstall_mcp,
              "statusline": installer.uninstall_statusline}[p["agent"]]
        res = await asyncio.to_thread(fn)
        await bus.emit("hooks.changed", {"hooks": installer.status(), "message": res})
        return {"message": res}
    elif t == "models.download":
        res = await asyncio.to_thread(models.ensure)
        if voice and voice.state == "off":
            await asyncio.to_thread(voice.start)
        return {"models": res}
    # --- natural voice (voice/tts.py) ---
    elif t == "models.download_tts":
        # About 330 MB: answered at once, and "models.changed" says how it goes.
        if not models.tts_ready() and not models.tts_job()["running"]:
            asyncio.create_task(_download_tts())
        return {"models": models.status(), "job": models.tts_job()}
    elif t == "voice.preview" and voice:
        # Settings > Voice: hear the chosen voice, or the one whose Play sample was pressed (`voice`).
        # Hindi when asked for the Hindi voice. Only ever on a press: nothing plays by itself.
        from .voice.tts import VOICES

        voice.speaker.stop()
        sample = VOICE_SAMPLES["hi" if p.get("lang") == "hi" else "en"]
        if p.get("voice") in VOICES:
            voice.speaker.say(sample, p["voice"])
        else:
            voice.speaker.say(sample)
        return {"ok": True}
    elif t == "voice.say_text":
        # The chat window's "Read aloud": say this text on the laptop, in the chosen voice, only on a press.
        # Laptop clients only (the phone gateway doesn't pass it, and its trust is checked here too); never a
        # sound where sound is off (BUDDY_NO_SOUND, tests).
        return _say_text(p.get("text"), voice, trust)
    elif t == "voice.voices":
        from .voice.tts import FEMALE_VOICES, HINDI_VOICES, MALE_VOICES

        return {"female": list(FEMALE_VOICES), "male": list(MALE_VOICES), "hindi": list(HINDI_VOICES)}
    # --- the notch's glance: weather, and a quick timer ---
    elif t == "weather.now":
        from . import weather

        return {"weather": await weather.now(force=bool(p.get("force")))}
    elif t == "timer.add":
        secs = int(p.get("seconds") or 0)
        if not 1 <= secs <= 24 * 3600:
            return {"error": "A timer is 1 second to 24 hours"}
        db.timer_add(str(p.get("label") or "Timer")[:60], time.time() + secs)
        await bus.emit("notes.state", db.notes_state())
        return {"ok": True}
    # --- end glance ---
    # --- end natural voice ---
    elif t == "screen.stop":
        # Stop in the notch: every phone viewing the screen is cut off.
        return {"ok": True, "stopped": await screenshare.hub.stop_all()}
    # Settings > Phone. Only on this channel (the laptop, with Atlas's key); the phone gateway
    # never accepts these.
    elif t == "phone.status":
        return await asyncio.to_thread(phone.link_info)
    elif t == "phone.enable":
        return await asyncio.to_thread(phone.open_enable_page)
    elif t == "phone.password":
        res = await asyncio.to_thread(phone_auth.set_password, p.get("password"))
        return {**res, "link": await asyncio.to_thread(phone.link_info)} if res["ok"] else res
    elif t == "phone.link.on":
        pw = p.get("password")
        return await asyncio.to_thread(phone.turn_on, pw if isinstance(pw, str) and pw else None)
    elif t == "phone.link.off":
        return await asyncio.to_thread(phone.turn_off)
    elif t == "phone.signin.open":
        # Lifts the pause on sign-ins after many wrong passwords, for a while (Limiter.open).
        phone_auth.limiter.open()
        return {"ok": True, "signin": phone_auth.limiter.state()}
    elif t == "phone.device.revoke":
        ok = phone_auth.revoke(int(p["id"]))
        from . import gateway

        await gateway.kick(int(p["id"]))
        await bus.emit("phone.devices", {"devices": phone_auth.devices()})
        return {"ok": ok}
    elif t == "phone.device.revoke_all":
        n = phone_auth.revoke_all()
        from . import gateway

        await gateway.kick(None)
        await bus.emit("phone.devices", {"devices": phone_auth.devices()})
        return {"ok": True, "count": n}
    elif t in ("remote.start", "remote.setup"):
        # Opens Google's setup page on the laptop; the install and the PIN are the user's to do there.
        res = await asyncio.to_thread(remote.open_setup)
        await bus.emit("remote.state", {"remote": {**res, "tailscale": bool(phone.tailscale_exe())}})
        return res
    elif t == "remote.status":
        st = {**await asyncio.to_thread(remote.status), "tailscale": bool(phone.tailscale_exe())}
        st["tip"] = remote.phone_tip(st)
        await bus.emit("remote.state", {"remote": st})
        return st
    # --- the brains (router/antigravity.py, router/chatgpt.py), Settings > Brain
    elif t == "brain.status":
        # Antigravity's fields at the top (as before), ChatGPT's under "chatgpt", and the choice per kind.
        from .router import kinds

        check = bool(p.get("check"))
        ag, cx = await asyncio.gather(antigravity.brain.status(check=check), chatgpt.brain.status(check=check))
        return {**ag, "chatgpt": cx, "normal": kinds.choice("normal"), "code": kinds.choice("code")}
    elif t == "brain.restart":
        from .router import kinds

        if p.get("which") in (None, "antigravity"):
            await antigravity.brain.close()
        if p.get("which") in (None, "chatgpt"):
            await chatgpt.brain.close()
            chatgpt.brain.down_until = 0.0
        ag, cx = await asyncio.gather(antigravity.brain.status(check=True), chatgpt.brain.status(check=True))
        return {**ag, "chatgpt": cx, "normal": kinds.choice("normal"), "code": kinds.choice("code")}
    elif t == "brain.chatgpt.login":
        # `codex login` in a terminal on the laptop (not offered to the phone: it isn't in PHONE_MESSAGES).
        return await asyncio.to_thread(chatgpt.open_login)
    elif t == "build.status":
        # Settings > Brain > Building: which coding agents are installed, the projects folder, the jobs.
        from .agents import builder

        return {"agents": {a: builder.agent_exe(a) is not None for a in builder.AGENTS},
                "agent": db.get_setting("build.agent"), "picked": builder.pick_agent(),
                "projects_dir": db.get_setting("build.projects_dir") or "",
                "suggested_dir": str(builder.default_projects_dir()), "jobs": builder.jobs()}
    elif t == "build.stop":
        # Settings > Brain > Building: stop every build and new project still running (the agent too).
        from .agents import builder

        return {"stopped": builder.stop_all()}
    # ---
    elif t == "snapshot":
        return snapshot()
    else:
        return {"error": f"unknown message type {t}"}
    return {"ok": True}


# ---------------- the natural voice (voice/tts.py) ----------------

VOICE_SAMPLES = {
    "en": "Hi, I'm Atlas. This is how I sound when I answer you.",
    "hi": "Namaste! Main Atlas hoon. Aaj aapke liye kya karun?",
}


async def _download_tts() -> None:
    """Fetch the natural voice in the background, telling Settings how far it got every couple of seconds."""
    loop = asyncio.get_running_loop()
    last = [0.0]

    def progress(done: int, total: int) -> None:
        now = time.monotonic()
        if now - last[0] >= 2:
            last[0] = now
            asyncio.run_coroutine_threadsafe(
                bus.emit("models.changed", {"models": models.status(), "job": models.tts_job()}), loop)

    await bus.emit("models.changed", {"models": models.status(), "job": models.tts_job()})
    ok = await asyncio.to_thread(models.ensure_tts, progress)
    job = models.tts_job()
    await bus.emit("models.changed", {"models": models.status(), "job": job})
    if ok:
        await bus.emit("notify", {"kind": "message", "title": "Natural voice ready", "body": "Atlas now speaks with it."})
    else:
        await bus.emit("notify", {"kind": "message", "title": "Natural voice didn't download",
                                  "body": job.get("error") or "Try again."})


# ---------------- driving agents from the notch ----------------

MESSAGE_MAX = 4000


def _claude_session(sid: str) -> dict[str, Any] | None:
    row = db.agent_session_get(sid) if sid else None
    return row if row and row.get("agent") == "claude" else None


async def _agent_message(sid: str, text: str) -> dict[str, Any]:
    """A message for a Claude Code session: it arrives at the session's next step, or with the
    user's next prompt when the session has finished or is idle."""
    text = text.strip()
    if not text:
        return {"error": "Type a message first"}
    if len(text) > MESSAGE_MAX:
        return {"error": f"That message is too long ({MESSAGE_MAX} characters at most)"}
    row = _claude_session(sid)
    if row is None:
        return {"error": "Messages only work for Claude Code sessions"}
    status = row.get("status")
    if status in ("working", "waiting"):
        message = "Claude reads it at its next step"
    elif status in ("done", "idle"):
        # Nothing runs until the user types in that terminal; the text rides on that prompt.
        message = "Sent when you next type in that window"
    else:
        return {"error": "That session isn't running. Continue it instead."}
    await hub.queue_message(sid, text)
    return {"ok": True, "message": message}


async def _agent_continue(sid: str, text: str) -> dict[str, Any]:
    text = text.strip()
    if len(text) > MESSAGE_MAX:
        return {"error": f"That message is too long ({MESSAGE_MAX} characters at most)"}
    row = _claude_session(sid)
    if row is None:
        return {"error": "Only Claude Code sessions can be continued"}
    if not row.get("cwd"):
        return {"error": "I don't know which folder that session was in"}
    try:
        return {"ok": True, "message": await asyncio.to_thread(launch.continue_session, sid, row["cwd"], text)}
    except Exception as e:
        return {"error": str(e)}


async def _agent_new(target: str, text: str, cwd: Any) -> dict[str, Any]:
    text = text.strip()
    if len(text) > MESSAGE_MAX:
        return {"error": f"That message is too long ({MESSAGE_MAX} characters at most)"}
    try:
        if target == "code":
            msg = await asyncio.to_thread(launch.new_desktop_code, str(cwd) if cwd else None, text)
        elif target == "chat":
            msg = await asyncio.to_thread(launch.new_desktop_chat, text)
        else:
            return {"error": "Choose Claude Code or Claude"}
    except Exception as e:
        return {"error": str(e)}
    return {"ok": True, "message": msg}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket, token: str = Query(""), client: str = Query("notch")):
    if not security.check_token(token):
        await ws.close(code=4401)
        return
    await ws.accept()
    send_lock = asyncio.Lock()

    async def send(event: dict[str, Any]) -> None:
        async with send_lock:
            await ws.send_json(event)

    async def run(msg: dict[str, Any]) -> None:
        try:
            result = await _handle_client_msg(ws, msg, client, trust="core")  # the core's own key
        except Exception as e:
            log.exception("client message failed: %s", msg.get("type"))
            result = {"error": str(e)}
        if msg.get("id"):
            try:
                await send({"type": "reply", "id": msg["id"], "payload": result or {}})
            except Exception:
                pass

    tasks: set[asyncio.Task] = set()
    sid = bus.subscribe(send)
    try:
        await send(make_event("hello", snapshot()))
        while True:
            msg = await ws.receive_json()
            # Each message runs on its own, so a slow one (a download, a key test) never
            # holds up an Allow click from the same client.
            task = asyncio.create_task(run(msg))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("websocket error")
    finally:
        bus.unsubscribe(sid)


# ---------------- Chrome extension ----------------

_pairing = asyncio.Lock()


async def _pair_extension(ws: WebSocket) -> bool:
    """First run: ask in the notch before handing the extension Atlas's key."""
    await ws.send_json({"type": "pair_required"})
    try:
        msg = await asyncio.wait_for(ws.receive_json(), 10)
    except Exception:
        return False
    if msg.get("type") != "pair_request" or _pairing.locked():
        return False
    origin = ws.headers.get("origin", "")
    known = db.get_setting("extension.origin")
    note = "" if not known or known == origin else "\n\nThis is a different extension from the one connected before."
    async with _pairing:
        choice = await confirm.ask("Connect Atlas's Chrome extension?",
                                   f"It will be able to open, switch, close and read your Chrome tabs.\n{origin}{note}",
                                   kind="action", timeout=60, laptop_only=True)
    if choice != "allow":
        await ws.send_json({"type": "pair_denied"})
        return False
    db.set_setting("extension.origin", origin)
    # A key that only works for the extension channel, never Atlas's main key.
    await ws.send_json({"type": "paired", "token": security.EXT_TOKEN})
    return True


@app.websocket("/ext")
async def ext_endpoint(ws: WebSocket, token: str = Query("")):
    origin = ws.headers.get("origin", "")
    authed = security.check_ext_token(token) or security.check_token(token)
    # Only a Chrome extension may ask to pair; web pages can't.
    if not authed and not origin.startswith("chrome-extension://"):
        await ws.close(code=4401)
        return
    await ws.accept()
    if not authed and not await _pair_extension(ws):
        await ws.close(code=4401)
        return
    browser.bridge.ws = ws
    await bus.emit("extension.state", {"connected": True})
    try:
        while True:
            msg = await ws.receive_json()
            if msg.get("type") == "ping":
                await ws.send_json({"type": "pong"})
            else:
                browser.bridge.on_message(msg)
    except WebSocketDisconnect:
        pass
    finally:
        if browser.bridge.ws is ws:
            browser.bridge.ws = None
            await bus.emit("extension.state", {"connected": False})


# ---------------- agent hooks ----------------

@app.post("/hooks/{agent}")
async def hooks(agent: str, request: Request, event: str | None = Query(None),
                x_buddy_token: str | None = Header(None)):
    _auth(x_buddy_token)
    if agent not in ("claude", "codex", "antigravity", "gemini", "cursor", "agent"):
        raise HTTPException(404)
    try:
        payload = await request.json()
    except json.JSONDecodeError:
        payload = {}
    return JSONResponse(await hub.handle_hook(agent, payload if isinstance(payload, dict) else {}, event))


# ---------------- plain HTTP ----------------

@app.get("/health")
async def health():
    return {"ok": True, "app": "buddy", "version": __version__}


@app.post("/api/command")
async def api_command(body: dict, x_buddy_token: str | None = Header(None)):
    _auth(x_buddy_token)
    return {"reply": await router.handle(str(body.get("text", "")), source=str(body.get("source", "phone")))}


# Tools other local programs (the MCP server) may run. Risky tools still ask in the notch.
EXTERNAL_TOOLS = {"add_note", "add_todo", "list_todos", "set_timer", "open_website", "web_search"}


@app.post("/api/tool")
async def api_tool(body: dict, x_buddy_token: str | None = Header(None)):
    _auth(x_buddy_token)
    name = str(body.get("tool", ""))
    if name not in EXTERNAL_TOOLS:
        raise HTTPException(403, f"tool {name} isn't available to other programs")
    from .tools import run_tool

    return {"result": await run_tool(name, body.get("args") or {}, initiated_by="mcp")}


# ---------------- Antigravity's bridge to Atlas's tools (brain_mcp.py) ----------------

def _brain_auth(key: str | None) -> Any:
    """The brain whose key this is (each brain's MCP bridge has its own): Antigravity's or ChatGPT's."""
    import secrets as _secrets

    if key:
        if _secrets.compare_digest(key, antigravity.BRAIN_KEY):
            return antigravity.brain
        if _secrets.compare_digest(key, chatgpt.BRAIN_KEY):
            return chatgpt.brain
    raise HTTPException(status_code=401, detail="bad key")


@app.post("/api/brain/tools")
async def api_brain_tools(x_brain_key: str | None = Header(None)):
    _brain_auth(x_brain_key)
    from .tools import TOOLS

    return {"tools": [{"name": n, "description": TOOLS[n].description, "inputSchema": TOOLS[n].schema()}
                      for n in FREE_TOOLS if n in TOOLS]}


@app.post("/api/brain/tool")
async def api_brain_tool(body: dict, x_brain_key: str | None = Header(None)):
    brain = _brain_auth(x_brain_key)
    name = str(body.get("tool", ""))
    if name not in FREE_TOOLS:
        raise HTTPException(403, f"{name} isn't one of Atlas's tools for its brains")
    args = body.get("args") if isinstance(body.get("args"), dict) else {}
    return {"result": await brain.run_tool(name, args)}


@app.post("/api/clipboard")
async def api_clipboard(body: dict, x_buddy_token: str | None = Header(None)):
    _auth(x_buddy_token)
    rows = db.clip_list(int(body.get("limit", 10)), body.get("search") or None)
    return {"items": [{"text": r["text"], "app": r["source_app"], "kind": r["kind"]} for r in rows if r["text"]]}


@app.post("/api/notify")
async def api_notify(body: dict, x_buddy_token: str | None = Header(None)):
    _auth(x_buddy_token)
    await bus.emit("notify", {"kind": "message", "title": str(body.get("title", ""))[:120],
                              "body": str(body.get("body", ""))[:300]})
    return {"ok": True}


@app.post("/api/ask")
async def api_ask(body: dict, x_buddy_token: str | None = Header(None)):
    _auth(x_buddy_token)
    choice = await confirm.ask(str(body.get("question", ""))[:200], str(body.get("detail", ""))[:1500],
                               kind="question", timeout=float(body.get("timeout", 120)), options=["allow", "deny"])
    return {"answer": "yes" if choice == "allow" else "no" if choice == "deny" else "no answer"}


@app.post("/api/voice")
async def api_voice(audio: UploadFile = File(...), x_buddy_token: str | None = Header(None)):
    """Audio recorded on the phone (webm/ogg/wav) -> transcript -> reply."""
    _auth(x_buddy_token)
    return await answer_voice(await audio.read())


async def answer_voice(raw: bytes) -> dict[str, str]:
    """Recorded audio -> transcript -> Atlas's reply (also used by the phone gateway)."""
    try:
        samples = await asyncio.to_thread(decode_audio, raw)
    except Exception:
        raise HTTPException(400, "Atlas couldn't read that recording")
    voice = STATE.get("voice")

    async def answer() -> dict[str, str]:
        if voice is None:
            from .voice.stt import transcribe

            text, _ = await transcribe(samples)
            return {"text": text, "reply": await router.handle(text, source="phone") if text else ""}
        return {"reply": await voice.process_samples(samples, source="phone")}

    # A task of its own, so Stop ends the answer and not this request, which still has to be answered.
    task = asyncio.create_task(answer())
    router.tasks.add(task)  # so Stop also ends it while the recording is still being read
    task.add_done_callback(router.tasks.discard)
    try:
        return await task
    except asyncio.CancelledError:
        if not task.cancelled():
            task.cancel()
            raise
        return {"reply": "Stopped."}


async def transcribe_voice(raw: bytes) -> dict[str, str]:
    """Recorded audio -> its words only, nothing done with them. The phone's Atlas tab sends the words to the open
    chat itself (chat.send), so the request lands in that conversation like a typed one."""
    try:
        samples = await asyncio.to_thread(decode_audio, raw)
    except Exception:
        raise HTTPException(400, "Atlas couldn't read that recording")
    if not samples.size:
        return {"text": ""}
    from .voice.stt import transcribe

    text, _ = await transcribe(samples)
    return {"text": (text or "").strip()}


def decode_audio(raw: bytes) -> np.ndarray:
    import av

    out = []
    with av.open(io.BytesIO(raw)) as container:
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        for frame in container.decode(audio=0):
            for f in resampler.resample(frame):
                out.append(f.to_ndarray().reshape(-1))
    return np.concatenate(out).astype(np.float32) if out else np.zeros(0, dtype=np.float32)


@app.get("/api/shelf/{item_id}")
async def shelf_download(item_id: int, token: str = Query("")):
    """Download a shelf file (the phone app's Download link)."""
    _auth(token)
    path = shelf.get(item_id)
    if path is None:
        raise HTTPException(404, "That file is no longer on the shelf")
    return FileResponse(path, filename=path.name)


@app.get("/api/clipboard/image/{item_id}")
async def clip_image(item_id: int, token: str = Query("")):
    _auth(token)
    item = db.clip_get(item_id)
    if not item or not item.get("file_path") or not _in_clip_dir(item["file_path"]) \
            or not Path(item["file_path"]).exists():
        raise HTTPException(404)
    return FileResponse(item["file_path"], media_type="image/png")


# ---------------- phone pairing and remote desktop ----------------

# ---------------- phone web app ----------------

@app.get("/phone")
async def phone_redirect():
    return RedirectResponse("/phone/")


@app.get("/phone/")
async def phone_index():
    # The phone app now lives on the phone gateway (cookie sign-in, no key in links). The other
    # built pages stay here for local use (office.html with ?token=).
    gw = f"http://127.0.0.1:{config.GATEWAY_PORT}/"
    return HTMLResponse(f'<p>The phone app moved. On this laptop open <a href="{gw}">{gw}</a>; '
                        "on your phone use the link in Settings &gt; Phone.</p>")


app.mount("/phone", StaticFiles(directory=config.PHONE_DIST, check_dir=False), name="phone")
