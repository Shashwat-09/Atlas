"""The phone gateway (127.0.0.1:GATEWAY_PORT): the only part of Atlas the phone link publishes.

Tailscale Funnel forwards https://<laptop>.<tailnet>.ts.net here. The core's own port, its master
key, hooks, settings and everything else stay on this laptop. Here there is only:

  /                     the phone web app (an allowlist of built files; nothing else on disk)
  /api/session          am I signed in? (no sign-in needed)
  /api/login            password, then a one-time OK on the laptop (no sign-in needed, rate-limited)
  /api/logout
  /api/ws               the phone's event stream: a fixed list of messages (PHONE_MESSAGES)
  /api/voice            a recording from the phone's mic
  /api/shelf/<id>       a file the owner put on the shelf
  /api/push/*           notifications
  /api/screen/*         the laptop's screen, live (screenshare.py); taps only when the laptop allows them

Every request needs the session cookie (HttpOnly, Secure, SameSite=Strict) except the app's files,
/api/session and /api/login. Every POST and the WebSocket must come from this site's own pages
(Origin check), and the Host must be this laptop's link or localhost (no DNS rebinding).
Risky actions asked for from the phone still ask first, on the phone and in the notch.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import math
import re
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from starlette.datastructures import Headers
from starlette.requests import HTTPConnection
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response

from . import config, confirm, db, phone_auth, push, screenshare, shelf
from .bus import bus, make_event

log = logging.getLogger("buddy.gateway")

JSON_LIMIT = 64 * 1024
VOICE_LIMIT = 10 * 1024 * 1024
WS_MAX_MESSAGE = 512 * 1024
WS_RATE = (60, 10.0)  # at most 60 messages every 10 seconds per connection
MAX_CONNECTIONS = 24
MAX_PER_DEVICE = 4
# A body has this long to arrive in full (voice gets more for a bigger recording on a slow
# network), so a client that starts a request and never finishes it can't hold a connection.
BODY_SECONDS = 10.0
VOICE_BODY_SECONDS = 30.0
VOICE_BODY_RATE = 50_000  # bytes a second on top of VOICE_BODY_SECONDS
# Sign-in requests read their body before anyone is signed in: at most this many at once, from
# one address (an IPv6 /64 counts as one) and in all. More are refused at once, never queued.
LOGIN_PER_ADDRESS = 4
LOGIN_TOTAL = 20

# What the phone may ask for over its WebSocket. Not here (laptop only): settings and secrets,
# hooks, history, phone setup, shelf.add (laptop paths), clipboard.restore, model downloads...
PHONE_MESSAGES = {
    "command.text", "assistant.stop", "voice.stop_speaking", "media.control",
    "confirm.answer", "agent.permission.answer", "agent.message", "agent.continue", "agent.session.remove",
    "notes.upsert", "notes.delete", "todo.add", "todo.set", "todo.delete", "timer.cancel",
    "clipboard.set_text", "clipboard.use",
    "remote.status", "remote.setup",
    "snapshot", "phone.visible",
    # The Atlas tab's chats and research (api._chat_msg; replies trimmed for the phone there: no laptop paths).
    "chat.send", "chat.conversations", "chat.messages", "research.stop",
}

# Events the phone receives (payloads are trimmed in phone_event).
PHONE_EVENTS = {
    "voice.state", "voice.transcript", "voice.partial",
    "assistant.thinking", "assistant.tier", "assistant.partial", "assistant.step", "assistant.stopped",
    "assistant.reply",
    "confirm.request", "confirm.closed", "agent.permission", "agent.permission.closed",
    "agent.session", "agent.session.removed", "agent.message.queued", "agent.message.delivered",
    "agent.message.expired", "usage.state",
    "clipboard.added", "clipboard.changed", "notes.state", "remote.state", "media.state", "shelf.changed",
    "notify", "settings.changed",
    "research.started", "research.progress", "research.done", "research.failed", "chat.changed",
}

# The phone app's own files. Anything else in the build folder (the notch, Settings) isn't served.
PUBLIC_FILES = {
    "manifest.webmanifest": "application/manifest+json",
    "sw.js": "text/javascript",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
    "icon-180.png": "image/png",
    "icon-maskable-512.png": "image/png",
}
_ASSET = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(js|css|woff2|png|svg|webp)")
_ASSET_TYPES = {"js": "text/javascript", "css": "text/css", "woff2": "font/woff2", "png": "image/png",
                "svg": "image/svg+xml", "webp": "image/webp"}
_HOST = re.compile(r"(?:[a-z0-9-]{1,63}\.)*[a-z0-9-]{1,63}(?::\d{1,5})?|\[::1\](?::\d{1,5})?")
_TS_NAME = re.compile(r"[a-z0-9-]{1,63}\.[a-z0-9-]{1,63}\.ts\.net")
_LOOPBACK = ("127.0.0.1", "localhost", "[::1]")


# ---------------- who is asking, and from where ----------------

def client_ip(client: Any, headers: Headers) -> str:
    """The phone's address. Behind Tailscale the peer is 127.0.0.1 and Tailscale adds the real
    address as the last X-Forwarded-For entry (earlier entries come from the client: ignored)."""
    peer = client[0] if client else ""
    if peer in ("127.0.0.1", "::1"):
        xff = headers.get("x-forwarded-for", "")
        last = xff.split(",")[-1].strip() if xff else ""
        try:
            return str(ipaddress.ip_address(last))
        except ValueError:
            pass
    return peer


def _split_host(host: str) -> tuple[str, str]:
    if host.startswith("["):
        end = host.find("]")
        return host[:end + 1], host[end + 2:]
    name, _, port = host.partition(":")
    return name, port


def host_ok(host: str | None) -> bool:
    """This laptop's link name, or localhost on the gateway's port. Blocks DNS rebinding."""
    host = (host or "").lower()
    if not _HOST.fullmatch(host):
        return False
    name, port = _split_host(host)
    if name in _LOOPBACK:
        return port == str(config.GATEWAY_PORT)
    if port not in ("", "443"):
        return False
    known = db.get_setting("phone.link_host")
    if known:
        return name == str(known).lower()
    return bool(_TS_NAME.fullmatch(name))  # before Settings > Phone first looked it up


def origin_ok(origin: str | None, host: str | None) -> bool:
    """A page of this site, and nothing else (another site, a file, a missing Origin)."""
    if not origin or not host or not host_ok(host):
        return False
    host = host.lower()
    name, port = _split_host(host)
    allowed = {f"https://{host}", f"https://{name}" if port in ("", "443") else ""}
    if name in _LOOPBACK:
        allowed.add(f"http://{host}")
    return origin.lower() in allowed - {""}


def _csp(host: str) -> str:
    name, _ = _split_host(host)
    sockets = f"wss://{host}" + (f" ws://{host}" if name in _LOOPBACK else "")
    return ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            f"font-src 'self' data:; connect-src 'self' {sockets}; manifest-src 'self'; worker-src 'self'; "
            "media-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'")


class _SlowBody(Exception):
    """The request body didn't arrive in time."""


def _timed_receive(receive, seconds: float):
    """receive(), but the whole body must arrive within `seconds`. After the body, unchanged."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + seconds
    done = False

    async def timed():
        nonlocal done
        if done:
            return await receive()
        left = deadline - loop.time()
        if left <= 0:
            raise _SlowBody
        try:
            message = await asyncio.wait_for(receive(), left)
        except asyncio.TimeoutError:
            raise _SlowBody from None
        if message.get("type") != "http.request" or not message.get("more_body", False):
            done = True
        return message

    return timed


class Guard:
    """Runs before every request: Host check, methods, body size and time, Origin on POST, how
    many sign-ins may run at once, and the security headers on every answer."""

    def __init__(self, app) -> None:
        self.app = app
        self.logins: dict[str, int] = {}

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        host = headers.get("host", "")
        if scope["type"] == "websocket":
            # The endpoint checks Origin and the session; a wrong Host is refused here.
            if not host_ok(host):
                await receive()
                await send({"type": "websocket.close", "code": 4403})
                return
            return await self.app(scope, receive, send)

        extra = [(b"referrer-policy", b"no-referrer"), (b"x-content-type-options", b"nosniff"),
                 (b"x-frame-options", b"DENY"), (b"cross-origin-opener-policy", b"same-origin"),
                 (b"cross-origin-resource-policy", b"same-origin"),
                 (b"permissions-policy", b"microphone=(self), camera=(), geolocation=(), payment=(), usb=()")]
        if host_ok(host):
            extra.append((b"content-security-policy", _csp(host.lower()).encode()))
            if _split_host(host.lower())[0] not in _LOOPBACK:
                extra.append((b"strict-transport-security", b"max-age=31536000"))
        path = scope.get("path", "")

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                hs = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"server"]
                if path.startswith("/api/") and not any(k.lower() == b"cache-control" for k, _ in hs):
                    hs.append((b"cache-control", b"no-store"))
                message = {**message, "headers": hs + extra}
            await send(message)

        async def refuse(status: int, text: str) -> None:
            await PlainTextResponse(text, status_code=status)(scope, receive, send_with_headers)

        if not host_ok(host):
            return await refuse(421, "Unknown address")
        method = scope["method"]
        if method not in ("GET", "HEAD", "POST"):
            return await refuse(405, "Not allowed")
        if method == "POST":
            length = headers.get("content-length")
            if length is None or not length.isdigit():
                return await refuse(411, "Length required")
            if int(length) > (VOICE_LIMIT if path == "/api/voice" else JSON_LIMIT):
                return await refuse(413, "Too large")
            if not origin_ok(headers.get("origin"), host):
                return await refuse(403, "Wrong origin")
            seconds = (VOICE_BODY_SECONDS + int(length) / VOICE_BODY_RATE) if path == "/api/voice" else BODY_SECONDS
            receive = _timed_receive(receive, seconds)

        started = False

        async def send_tracked(message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send_with_headers(message)

        key = None
        if method == "POST" and path == "/api/login":
            key = phone_auth.ip_key(client_ip(scope.get("client"), headers))
            if self.logins.get(key, 0) >= LOGIN_PER_ADDRESS or sum(self.logins.values()) >= LOGIN_TOTAL:
                return await JSONResponse({"error": "Too many sign-ins at once. Try again in a few seconds.",
                                           "retry_after": 5}, status_code=429,
                                          headers={"Retry-After": "5"})(scope, receive, send_with_headers)
            self.logins[key] = self.logins.get(key, 0) + 1
        try:
            await self.app(scope, receive, send_tracked)
        except _SlowBody:
            if not started:
                await JSONResponse({"error": "That took too long. Try again."}, status_code=408,
                                   headers={"Connection": "close"})(scope, receive, send_with_headers)
        finally:
            if key is not None:
                n = self.logins.get(key, 0) - 1
                if n > 0:
                    self.logins[key] = n
                else:
                    self.logins.pop(key, None)


# No trailing-slash redirects: every path the link answers is exact (Chrome refuses a redirect
# for assetlinks.json anyway).
app = FastAPI(title="Atlas phone", docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
app.add_middleware(Guard)


def _device(request: Request) -> dict[str, Any]:
    row = phone_auth.session(request.cookies.get(phone_auth.COOKIE))
    if row is None:
        raise HTTPException(401, "Sign in again")
    return row


def _set_cookie(resp: Response, token: str, max_age: int) -> None:
    resp.set_cookie(phone_auth.COOKIE, token, max_age=max_age, path="/", secure=True, httponly=True,
                    samesite="strict")


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = json.loads(await request.body() or b"{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(400, "Bad request")
    if not isinstance(body, dict):
        raise HTTPException(400, "Bad request")
    return body


def _wait_words(seconds: float) -> str:
    s = math.ceil(seconds)
    if s < 60:
        return f"{s} seconds"
    m = math.ceil(s / 60)
    return "1 minute" if m == 1 else f"{m} minutes"


# ---------------- sign in ----------------

_approvals: set[asyncio.Task] = set()
_tasks: set[asyncio.Task] = set()


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


@app.get("/api/session")
async def session_state(request: Request):
    """{state: none | pending | approved, password_set, device}. Sends the cookie again for
    another 180 days while the phone keeps using Atlas."""
    token = request.cookies.get(phone_auth.COOKIE)
    row = phone_auth.lookup(token)
    if row is None:
        return {"state": "none", "password_set": phone_auth.password_set()}
    if row["status"] != "approved":
        return {"state": "pending", "password_set": True}
    phone_auth.touch(row)
    resp = JSONResponse({"state": "approved", "password_set": True, "device": row["name"],
                         "push": push.subscribed(row["id"])})
    _set_cookie(resp, token, phone_auth.SESSION_SECONDS)
    return resp


@app.post("/api/login")
async def login(request: Request):
    ip = client_ip(request.client, request.headers)
    body = await _json(request)
    password = body.get("password")
    if not isinstance(password, str) or not password or len(password) > phone_auth.PASSWORD_MAX:
        return JSONResponse({"error": "Type your phone password."}, status_code=400)
    if not phone_auth.password_set():
        return JSONResponse({"error": "Set a phone password on your laptop first: Settings > Phone."}, status_code=403)
    limiter = phone_auth.limiter
    wait, why = limiter.start(ip)
    if wait > 0:
        if why == "busy":
            error = "Atlas is busy checking another sign-in. Try again in a few seconds."
        elif why == "paused" and limiter.state()["leaked"]:
            error = "Sign-in is paused because the laptop didn't allow the last one. " + phone_auth.PAUSED_HELP
        elif why == "paused":
            error = "Sign-in is paused after many wrong passwords. " + phone_auth.PAUSED_HELP
        else:
            error = f"Too many tries. Try again in {_wait_words(wait)}."
        return JSONResponse({"error": error, "retry_after": math.ceil(wait)},
                            status_code=429, headers={"Retry-After": str(math.ceil(wait))})
    # The try already counts as a miss (start), so tries sent at the same moment can't all be checked.
    ok = False
    try:
        ok = await phone_auth.check_password_async(password)
    finally:
        limiter.finish(ip, ok)
    if not ok:
        if limiter.paused() > 0:
            _spawn(phone_auth.warn_laptop())
            # Settings > Phone shows the pause and its Let a Phone Sign In button at once.
            _spawn(bus.emit("phone.signin", {"signin": limiter.state()}))
        return JSONResponse({"error": "That password isn't right."}, status_code=401)
    if phone_auth.session(request.cookies.get(phone_auth.COOKIE)):
        return {"state": "approved"}
    if phone_auth.pending_from(ip):
        # One card per address: asking again while one waits would only stack up cards on the laptop.
        return JSONResponse({"error": "This phone is already waiting for an OK on the laptop. Answer the card there."},
                            status_code=429)
    if phone_auth.pending_count() >= phone_auth.MAX_PENDING:
        return JSONResponse({"error": "Other phones are waiting for an OK on the laptop. Deny the ones that aren't "
                                      "yours there, then try again."}, status_code=429)
    name = phone_auth.device_name(request.headers.get("user-agent", ""))
    device_id, token = phone_auth.start_pending(name, ip)
    # The right password brought up the laptop's card: Let a Phone Sign In has done its job, so a
    # stranger guessing at the same time gets no more of it.
    if limiter.close_opening():
        _spawn(bus.emit("phone.signin", {"signin": limiter.state()}))
    task = asyncio.create_task(phone_auth.ask_laptop(device_id, name, ip))
    _approvals.add(task)
    task.add_done_callback(_approvals.discard)
    resp = JSONResponse({"state": "pending"})
    _set_cookie(resp, token, phone_auth.APPROVE_SECONDS + 30)
    return resp


@app.post("/api/logout")
async def logout(request: Request):
    row = phone_auth.lookup(request.cookies.get(phone_auth.COOKIE))
    if row:
        phone_auth.revoke(row["id"])
        await kick(row["id"])
        await bus.emit("phone.devices", {"devices": phone_auth.devices()})
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(phone_auth.COOKIE, path="/", secure=True, httponly=True, samesite="strict")
    return resp


# ---------------- what the phone sees ----------------

def _clip(item: dict[str, Any]) -> dict[str, Any] | None:
    if not item or item.get("kind") == "image":
        return None
    return {k: item.get(k) for k in ("id", "kind", "text", "source_app", "pinned", "created_at")} | {"file_path": None}


def _clips(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in (_clip(i) for i in items or []) if c]


def _shelf(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{k: i.get(k) for k in ("id", "name", "size", "added_at")} | {"path": ""} for i in items or []]


# An agent session as the phone sees it: what the Agents tab and the office show, without the
# folder on the laptop it runs in.
_AGENT_FIELDS = ("id", "agent", "project", "status", "last_action", "last_event_at", "subagents", "turn_over",
                 "last_tool")


def _agent(a: dict[str, Any]) -> dict[str, Any]:
    return {k: a[k] for k in _AGENT_FIELDS if k in a} | {"cwd": None}


def _settings() -> dict[str, Any]:
    return {"sounds.enabled": db.get_setting("sounds.enabled")}


def phone_snapshot(device: dict[str, Any] | None = None) -> dict[str, Any]:
    from .api import snapshot

    s = snapshot()
    return {
        "version": s["version"], "settings": _settings(), "voice": s["voice"],
        "clipboard": _clips(s["clipboard"]),
        "notes": s["notes"], "todos": s["todos"], "timers": s["timers"], "events": s.get("events", []),
        "agents": [_agent(a) for a in s["agents"] or []], "usage": s["usage"], "permissions": s["permissions"],
        "agent_messages": s["agent_messages"],
        "confirms": [c for c in s["confirms"] if not c.get("laptop_only")],
        "remote": s["remote"], "media": s["media"], "shelf": _shelf(s["shelf"]),
        "research": [{**j, "path": ""} for j in s.get("research") or []],
        "phone": {"device": device["name"] if device else None,
                  "push": push.subscribed(device["id"]) if device else False},
    }


def phone_event(event: dict[str, Any]) -> dict[str, Any] | None:
    """The event as the phone may see it, or None when it isn't for the phone."""
    t, p = event.get("type"), event.get("payload") or {}
    if t not in PHONE_EVENTS:
        return None
    if t == "confirm.request" and p.get("laptop_only"):
        return None
    if t == "clipboard.added":
        item = _clip(p.get("item") or {})
        return {**event, "payload": {"item": item}} if item else None
    if t == "clipboard.changed":
        return {**event, "payload": {"items": _clips(p.get("items") or [])}}
    if t == "shelf.changed":
        return {**event, "payload": {"items": _shelf(p.get("items") or [])}}
    if t == "settings.changed":
        return {**event, "payload": {"settings": _settings()}}
    if t == "agent.session":
        return {**event, "payload": _agent(p)}
    if t == "research.done":
        # The report's name, never where it is on the laptop.
        msg = dict(p.get("message") or {})
        if isinstance(msg.get("research"), dict):
            msg["research"] = {k: v for k, v in msg["research"].items() if k != "path"}
        return {**event, "payload": {**p, "path": "", "message": msg}}
    return event


# ---------------- the phone's WebSocket ----------------

VISIBLE_FOR = 75.0  # the app on screen says so every 30 s (Phone.tsx); older word than this is stale


class Conn:
    """One open phone app. It counts as on screen only after it said so, and only for a while:
    a socket that reconnected in the background, or a page that stopped talking, gets pushes."""

    def __init__(self, ws: WebSocket, device_id: int, visible: bool = False) -> None:
        self.ws, self.device_id = ws, device_id
        self.visible_at = 0.0
        self.times: list[float] = []
        self.set_visible(visible)

    def set_visible(self, visible: bool, now: float | None = None) -> None:
        self.visible_at = (time.time() if now is None else now) if visible else 0.0

    def on_screen(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return bool(self.visible_at) and now - self.visible_at < VISIBLE_FOR


CONNS: set[Conn] = set()


async def kick(device_id: int | None) -> None:
    """Closes the open connections of a revoked phone (all phones with None)."""
    for c in list(CONNS):
        if device_id is None or c.device_id == device_id:
            CONNS.discard(c)
            try:
                await c.ws.close(code=4401)
            except Exception:
                pass


async def _phone_message(conn: Conn, msg: dict[str, Any]) -> Any:
    from .api import _handle_client_msg

    t, p = msg.get("type"), msg.get("payload")
    if t not in PHONE_MESSAGES:
        return {"error": "That isn't available on the phone."}
    if p is not None and not isinstance(p, dict):
        return {"error": "Bad request"}
    p = p or {}
    if t == "phone.visible":
        conn.set_visible(p.get("visible") is True)
        return {"ok": True}
    if t == "snapshot":
        return phone_snapshot(phone_auth.session_by_id(conn.device_id))
    if t == "confirm.answer" and confirm.laptop_only(str(p.get("id", ""))):
        return {"ok": False, "error": "Answer that one on the laptop."}
    # trust="phone": this is a phone session, so laptop-only settings are refused whatever it asks.
    return await _handle_client_msg(conn.ws, {"type": t, "payload": p}, "phone", trust="phone")


@app.websocket("/api/ws")
async def phone_ws(ws: WebSocket):
    host = ws.headers.get("host", "")
    if not origin_ok(ws.headers.get("origin"), host):
        await ws.close(code=4403)
        return
    row = phone_auth.session(ws.cookies.get(phone_auth.COOKIE))
    if row is None:
        await ws.close(code=4401)
        return
    if len(CONNS) >= MAX_CONNECTIONS:
        await ws.close(code=4429)
        return
    mine = sorted((c for c in CONNS if c.device_id == row["id"]), key=lambda c: id(c))
    for old in mine[: max(0, len(mine) - MAX_PER_DEVICE + 1)]:
        CONNS.discard(old)
        try:
            await old.ws.close(code=4000)
        except Exception:
            pass
    phone_auth.touch(row)
    token = ws.cookies.get(phone_auth.COOKIE)
    await ws.accept()
    conn = Conn(ws, row["id"], visible=ws.query_params.get("visible") == "1")
    CONNS.add(conn)
    lock = asyncio.Lock()

    async def send(event: dict[str, Any]) -> None:
        out = phone_event(event) if event.get("type") not in ("hello", "reply") else event
        if out is None:
            return
        async with lock:
            await ws.send_json(out)

    async def run(msg: dict[str, Any]) -> None:
        try:
            result = await _phone_message(conn, msg)
        except Exception:
            log.exception("phone message failed: %s", msg.get("type"))
            result = {"error": "That didn't work."}
        if isinstance(msg.get("id"), str) and len(msg["id"]) <= 64:
            try:
                await send({"type": "reply", "id": msg["id"], "payload": result or {}})
            except Exception:
                pass

    tasks: set[asyncio.Task] = set()
    sid = bus.subscribe(send)
    try:
        await send(make_event("hello", phone_snapshot(row)))
        while True:
            raw = await ws.receive_text()
            # Revoked or expired since it connected: stop at once.
            if phone_auth.session(token) is None:
                await ws.close(code=4401)
                break
            now = time.time()
            conn.times = [x for x in conn.times if now - x < WS_RATE[1]] + [now]
            if len(conn.times) > WS_RATE[0]:
                await ws.close(code=4429)
                break
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
                continue
            task = asyncio.create_task(run(msg))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("phone websocket error")
    finally:
        bus.unsubscribe(sid)
        CONNS.discard(conn)


# ---------------- the laptop's screen, live (screenshare.py) ----------------

def _screen_viewer(conn: HTTPConnection) -> str | None:
    """Who may watch the screen: a signed-in, approved phone (the session cookie). The stream must
    also come from this site's own pages (Origin), like /api/ws. Taps need more: the laptop-only
    setting screen.allow_input, which a phone session can never change (api.LAPTOP_ONLY_SETTINGS)."""
    if conn.scope.get("type") == "websocket" and not origin_ok(conn.headers.get("origin"), conn.headers.get("host")):
        return None
    row = phone_auth.session(conn.cookies.get(phone_auth.COOKIE))
    if row is None:
        return None
    return str(row.get("name") or "Phone")


def _screen_signed_in(conn: HTTPConnection) -> bool:
    """Asked every second while a stream runs: a phone signed out (or expired) stops seeing the screen."""
    return phone_auth.session(conn.cookies.get(phone_auth.COOKIE)) is not None


screenshare.mount(app, _screen_viewer, _screen_signed_in)  # /api/screen/status and /api/screen/stream


# ---------------- voice, shelf files, notifications ----------------

@app.post("/api/voice")
async def phone_voice(request: Request):
    _device(request)
    from .api import answer_voice, transcribe_voice

    raw = await request.body()
    if not raw:
        raise HTTPException(400, "Nothing was recorded")
    # ?only=text: just the words, for the Atlas tab to send into the open chat (chat.send).
    if request.query_params.get("only") == "text":
        return await transcribe_voice(raw)
    return await answer_voice(raw)


@app.get("/api/shelf/{item_id}")
async def phone_shelf(item_id: int, request: Request):
    _device(request)
    path = shelf.get(item_id)
    if path is None:
        raise HTTPException(404, "That file is no longer on the shelf")
    return FileResponse(path, filename=path.name)


@app.get("/api/push/key")
async def push_key(request: Request):
    _device(request)
    return {"key": push.public_key()}


@app.post("/api/push/subscribe")
async def push_subscribe(request: Request):
    row = _device(request)
    body = await _json(request)
    res = push.subscribe(row["id"], body.get("subscription"))
    return JSONResponse(res, status_code=200 if res["ok"] else 400)


@app.post("/api/push/unsubscribe")
async def push_unsubscribe(request: Request):
    row = _device(request)
    body = await _json(request)
    endpoint = body.get("endpoint")
    push.unsubscribe(row["id"], endpoint if isinstance(endpoint, str) else None)
    return {"ok": True}


def push_message(event: dict[str, Any]) -> dict[str, Any] | None:
    """The notification for an event, when the phone should hear about it while Atlas is closed."""
    t, p = event.get("type"), event.get("payload") or {}
    if t == "confirm.request" and not p.get("laptop_only"):
        return {"title": "Atlas needs your OK", "body": str(p.get("title", ""))[:160], "tab": "agents",
                "tag": f"confirm-{p.get('id', '')}"}
    if t == "agent.permission":
        agent = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}.get(p.get("agent"), "An agent")
        return {"title": f"{agent} needs your OK", "body": str(p.get("summary", ""))[:160], "tab": "agents",
                "tag": f"perm-{p.get('id', '')}"}
    if t == "notify" and p.get("kind") in ("timer", "todo", "agent_done"):
        tab = "agents" if p["kind"] == "agent_done" else "notes"
        return {"title": str(p.get("title", ""))[:80], "body": str(p.get("body", ""))[:160], "tab": tab,
                "tag": f"{p['kind']}-{event.get('id', '')}"}
    if t == "notify" and p.get("kind") == "research":
        # A research report is ready (research_job.py): it opens in the Atlas tab.
        return {"title": str(p.get("title", ""))[:80], "body": str(p.get("body", ""))[:160], "tab": "buddy",
                "tag": f"research-{p.get('research', '')}"}
    return None


_push_tasks: set[asyncio.Task] = set()


async def _on_event(event: dict[str, Any]) -> None:
    msg = push_message(event)
    # The app on screen shows it already; a push then would only buzz twice.
    now = time.time()
    if msg is None or any(c.on_screen(now) for c in CONNS):
        return
    task = asyncio.create_task(push.send_all(msg))
    _push_tasks.add(task)
    task.add_done_callback(_push_tasks.discard)


def start_push() -> str:
    """Pushes follow the bus from now on. Returns the subscription id."""
    return bus.subscribe(_on_event, {"confirm.request", "agent.permission", "notify"})


# ---------------- the app's files ----------------

def _dist() -> Path:
    return config.PHONE_DIST


def _static(path: Path, media_type: str, cache: str) -> Response:
    try:
        root = _dist().resolve()
        target = path.resolve()
    except (OSError, ValueError):
        raise HTTPException(404)
    if root not in target.parents or not target.is_file():
        raise HTTPException(404)
    return FileResponse(target, media_type=media_type, headers={"cache-control": cache})


@app.get("/")
async def index():
    page = _dist() / "phone.html"
    if not page.exists():
        return PlainTextResponse("The phone app isn't built yet. Run npm run build in apps/island.", status_code=503)
    return _static(page, "text/html; charset=utf-8", "no-cache")


@app.get("/phone")
@app.get("/phone/")
async def old_link():
    return RedirectResponse("/", status_code=308)


# The Android app (apps/android): Chrome checks this file to open Atlas full screen as an app,
# and the phone downloads the app from here. Exact paths, no sign-in; every other /.well-known or
# /download path is a 404.
def _android_dir() -> Path:
    return config.REPO_DIR / "apps" / "android"


def _apk_path() -> Path:
    """apps/android/tools/build-apk.ps1 writes Atlas.apk; Buddy.apk is what it wrote before the rename."""
    folder = config.REPO_DIR / ".buddy-requests"
    new = folder / "Atlas.apk"
    return new if new.exists() or not (folder / "Buddy.apk").exists() else folder / "Buddy.apk"


ASSETLINKS_MAX = 64 * 1024
APK_MAX = 200 * 1024 * 1024


def _android_file(path: Path, max_bytes: int) -> Path:
    """The real file at exactly `path`, or 404. A link or junction there (which could point at any
    file on the laptop), a folder, an empty or oversized file are never served."""
    try:
        if path.is_symlink() or not path.is_file():
            raise HTTPException(404)
        real = path.resolve(strict=True)
        if real.parent != path.parent.resolve(strict=True) or real.name != path.name:
            raise HTTPException(404)
        size = real.stat().st_size
    except (OSError, ValueError):
        raise HTTPException(404)
    if not 0 < size <= max_bytes:
        raise HTTPException(404)
    return real


@app.get("/.well-known/assetlinks.json")
async def assetlinks():
    path = _android_file(_android_dir() / "assetlinks.json", ASSETLINKS_MAX)
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError):
        raise HTTPException(404)
    if not isinstance(data, list):
        raise HTTPException(404)
    # Re-encoded from the parsed JSON, so only JSON ever goes out here.
    return Response(json.dumps(data).encode(), media_type="application/json", headers={"cache-control": "no-cache"})


@app.get("/download/atlas.apk")
@app.get("/download/buddy.apk")  # the link phones were given before the rename
async def android_app():
    path = _android_file(_apk_path(), APK_MAX)
    try:
        with path.open("rb") as f:
            magic = f.read(4)
    except OSError:
        raise HTTPException(404)
    if magic != b"PK\x03\x04":  # an APK is a zip; anything else in that spot isn't sent
        raise HTTPException(404)
    return FileResponse(path, media_type="application/vnd.android.package-archive", filename="Atlas.apk",
                        headers={"cache-control": "no-cache"})


@app.get("/assets/{name}")
async def asset(name: str):
    m = _ASSET.fullmatch(name)
    if not m or ".." in name:
        raise HTTPException(404)
    return _static(_dist() / "assets" / name, _ASSET_TYPES[m.group(1)], "public, max-age=31536000, immutable")


@app.get("/{name}")
async def public_file(name: str):
    media = PUBLIC_FILES.get(name)
    if media is None:
        raise HTTPException(404)
    return _static(_dist() / name, media, "no-cache")
