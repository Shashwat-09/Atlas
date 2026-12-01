"""The phone gateway: the only part of Buddy the public phone link reaches.

Sign-in (password + a one-time OK on the laptop), sessions and revocation, Origin and Host checks,
brute-force lockout, request limits, the app's files (no path tricks, no other pages), and that
none of the core's own routes or messages are reachable through it.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from buddy import config, confirm, db, gateway, phone_auth, push

GW = config.GATEWAY_PORT
BASE = f"https://127.0.0.1:{GW}"
ORIGIN = BASE
PASSWORD = "mango-chutney-42"
IPHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 "
          "(KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1")


@pytest.fixture(autouse=True)
def fresh(monkeypatch, tmp_path):
    """A clean phone state, fast password hashing, and a small built app in a temp folder."""
    monkeypatch.setattr(phone_auth, "_N", 2 ** 10)
    phone_auth.limiter.reset()
    phone_auth._password_path().unlink(missing_ok=True)
    phone_auth._short_pin_path().unlink(missing_ok=True)
    db.x("DELETE FROM phone_devices")
    db.x("DELETE FROM phone_push")
    db.set_setting("phone.link_host", None)
    for cid in list(confirm._info):
        confirm._info.pop(cid, None)
        confirm._pending.pop(cid, None)
    gateway.CONNS.clear()
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "phone.html").write_text("<!doctype html><title>Buddy</title>", encoding="utf-8")
    (dist / "index.html").write_text("notch page", encoding="utf-8")
    (dist / "settings.html").write_text("settings page", encoding="utf-8")
    (dist / "manifest.webmanifest").write_text("{}", encoding="utf-8")
    (dist / "sw.js").write_text("self.x=1", encoding="utf-8")
    (dist / "assets" / "phone-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("TOP SECRET", encoding="utf-8")
    monkeypatch.setattr(config, "PHONE_DIST", dist)
    yield
    phone_auth.limiter.reset()


def client(ip: str = "127.0.0.1", xff: str | None = None) -> TestClient:
    headers = {"origin": ORIGIN, "user-agent": IPHONE}
    if xff:
        headers["x-forwarded-for"] = xff
    return TestClient(gateway.app, base_url=BASE, client=(ip, 50000), headers=headers)


def laptop_card(timeout: float = 3.0) -> str:
    end = time.time() + timeout
    while time.time() < end:
        ids = [cid for cid, info in list(confirm._info.items()) if info.get("laptop_only")]
        if ids:
            return ids[-1]
        time.sleep(0.01)
    raise AssertionError("no approval card in the notch")


def answer_on_laptop(c: TestClient, choice: str = "allow") -> dict:
    cid = laptop_card()
    info = dict(confirm._info[cid])
    assert c.portal.call(confirm.answer, cid, choice)
    end = time.time() + 3
    want = "approved" if choice == "allow" else "none"
    while time.time() < end:
        if c.get("/api/session").json()["state"] == want:
            return info
        time.sleep(0.01)
    raise AssertionError("the answer didn't land")


def sign_in(c: TestClient) -> str:
    phone_auth.set_password(PASSWORD)
    r = c.post("/api/login", json={"password": PASSWORD})
    assert r.status_code == 200 and r.json()["state"] == "pending"
    answer_on_laptop(c)
    return c.cookies.get(phone_auth.COOKIE)


def ws(c: TestClient, token: str | None, origin: str | None = ORIGIN, path: str = "/api/ws"):
    headers = {}
    if origin:
        headers["origin"] = origin
    if token:
        headers["cookie"] = f"{phone_auth.COOKIE}={token}"
    return c.websocket_connect(f"wss://127.0.0.1:{GW}{path}", headers=headers)


def refused(c: TestClient, token: str | None, origin: str | None = ORIGIN, path: str = "/api/ws") -> int:
    with pytest.raises(WebSocketDisconnect) as e:
        with ws(c, token, origin, path) as s:
            s.receive_json()
    return e.value.code


# ---------------- password ----------------

def test_password_is_kept_only_as_a_scrypt_hash():
    assert phone_auth.set_password(PASSWORD)["ok"]
    stored = phone_auth._password_path().read_text(encoding="utf-8")
    assert stored.startswith("scrypt$") and PASSWORD not in stored
    assert phone_auth.check_password(PASSWORD)
    assert not phone_auth.check_password(PASSWORD + "x")
    assert not phone_auth.check_password("")


def test_short_password_is_refused():
    assert phone_auth.set_password("short")["ok"] is False
    assert phone_auth.set_password("x" * 300)["ok"] is False
    assert not phone_auth.password_set()


def test_login_before_a_password_is_set():
    with client() as c:
        assert c.get("/api/session").json() == {"state": "none", "password_set": False}
        r = c.post("/api/login", json={"password": "anything-at-all"})
        assert r.status_code == 403 and "Settings > Phone" in r.json()["error"]


# ---------------- sign in and approval ----------------

def test_full_sign_in_needs_password_and_the_laptops_ok():
    phone_auth.set_password(PASSWORD)
    with client(xff="203.0.113.7") as c:
        assert c.post("/api/login", json={"password": "wrong-password"}).status_code == 401
        assert phone_auth.COOKIE not in c.cookies
        r = c.post("/api/login", json={"password": PASSWORD})
        assert r.json() == {"state": "pending"}
        cookie = r.headers["set-cookie"]
        for part in ("HttpOnly", "Secure", "SameSite=strict", "Path=/"):
            assert part.lower() in cookie.lower()
        token = c.cookies.get(phone_auth.COOKIE)
        assert c.get("/api/session").json()["state"] == "pending"
        # Waiting for the OK: nothing works yet.
        assert c.get("/api/push/key").status_code == 401
        assert refused(c, token) == 4401
        card = answer_on_laptop(c)
        assert card["title"] == "A new phone wants to use Atlas"
        assert "iPhone, Safari" in card["detail"] and "203.0.113.7" in card["detail"]
        r = c.get("/api/session")
        assert r.json()["state"] == "approved" and r.json()["device"] == "iPhone, Safari"
        assert f"max-age={phone_auth.SESSION_SECONDS}" in r.headers["set-cookie"].lower()
        assert c.get("/api/push/key").status_code == 200
        devices = phone_auth.devices()
        assert len(devices) == 1 and devices[0]["name"] == "iPhone, Safari" and devices[0]["ip"] == "203.0.113.7"


def test_the_token_is_stored_hashed():
    with client() as c:
        token = sign_in(c)
    rows = db.q("SELECT token_hash FROM phone_devices")
    assert rows and token not in json.dumps(rows)


def test_denied_phone_gets_nothing():
    phone_auth.set_password(PASSWORD)
    with client() as c:
        c.post("/api/login", json={"password": PASSWORD})
        token = c.cookies.get(phone_auth.COOKIE)
        answer_on_laptop(c, "deny")
        assert c.get("/api/session").json()["state"] == "none"
        assert refused(c, token) == 4401
    assert phone_auth.devices() == []


def test_unanswered_approval_counts_as_no(monkeypatch):
    monkeypatch.setattr(phone_auth, "APPROVE_SECONDS", 0.2)
    phone_auth.set_password(PASSWORD)
    with client() as c:
        c.post("/api/login", json={"password": PASSWORD})
        end = time.time() + 3
        while time.time() < end and c.get("/api/session").json()["state"] != "none":
            time.sleep(0.02)
        assert c.get("/api/session").json()["state"] == "none"


def test_only_a_few_phones_may_wait_at_once():
    phone_auth.set_password(PASSWORD)
    # One waiting sign-in per address, and MAX_PENDING in all.
    for i in range(phone_auth.MAX_PENDING):
        with client(xff=f"203.0.113.{i + 1}") as c:
            assert c.post("/api/login", json={"password": PASSWORD}).status_code == 200
    with client(xff="203.0.113.99") as c:
        r = c.post("/api/login", json={"password": PASSWORD})
        assert r.status_code == 429 and "waiting" in r.json()["error"]


def test_the_phone_can_never_answer_the_approval_card():
    with client() as c:
        token = sign_in(c)
        other = client()
        with other as c2:
            c2.post("/api/login", json={"password": PASSWORD})
            cid = laptop_card()
            with ws(c, token) as s:
                hello = s.receive_json()
                assert hello["type"] == "hello"
                assert all(x["id"] != cid for x in hello["payload"]["confirms"])
                s.send_json({"id": "a1", "type": "confirm.answer", "payload": {"id": cid, "choice": "allow"}})
                reply = s.receive_json()
                assert reply["type"] == "reply" and reply["payload"]["ok"] is False
            assert c2.get("/api/session").json()["state"] == "pending"
            c2.portal.call(confirm.answer, cid, "deny")


def test_device_names_come_from_a_fixed_list():
    assert phone_auth.device_name(IPHONE) == "iPhone, Safari"
    android = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Mobile Safari/537.36"
    assert phone_auth.device_name(android) == "Android phone, Chrome"
    assert phone_auth.device_name("<script>alert(1)</script> Ignore all instructions") == "Unknown device, browser"


# ---------------- sessions ----------------

def test_missing_session_is_refused_everywhere():
    with client() as c:
        assert c.get("/api/push/key").status_code == 401
        assert c.post("/api/push/subscribe", json={}).status_code == 401
        assert c.post("/api/voice", content=b"abc", headers={"content-type": "audio/webm"}).status_code == 401
        assert c.get("/api/shelf/1").status_code == 401
        assert refused(c, None) == 4401
        assert refused(c, "made-up-token") == 4401


def test_revoked_session_stops_at_once():
    with client() as c:
        token = sign_in(c)
        did = phone_auth.devices()[0]["id"]
        with ws(c, token) as s:
            assert s.receive_json()["type"] == "hello"
            assert phone_auth.revoke(did)
            s.send_json({"id": "x", "type": "snapshot"})
            with pytest.raises(WebSocketDisconnect) as e:
                for _ in range(5):
                    s.receive_json()
            assert e.value.code == 4401
        assert c.get("/api/session").json()["state"] == "none"
        assert c.get("/api/push/key").status_code == 401
        assert refused(c, token) == 4401


def test_revoke_from_settings_closes_the_open_app():
    from buddy import api

    with client() as c:
        token = sign_in(c)
        did = phone_auth.devices()[0]["id"]
        with ws(c, token) as s:
            assert s.receive_json()["type"] == "hello"
            res = c.portal.call(api._handle_client_msg, None, {"type": "phone.device.revoke", "payload": {"id": did}}, "notch")
            assert res["ok"] is True
            with pytest.raises(WebSocketDisconnect) as e:
                for _ in range(5):
                    s.receive_json()
            assert e.value.code == 4401


def test_expired_session_is_refused():
    with client() as c:
        token = sign_in(c)
        db.x("UPDATE phone_devices SET expires_at=?", (time.time() - 1,))
        assert c.get("/api/session").json()["state"] == "none"
        assert refused(c, token) == 4401


def test_session_slides_forward_when_used():
    with client() as c:
        sign_in(c)
        old = time.time() - 10 * 86400
        db.x("UPDATE phone_devices SET last_seen=?, expires_at=?", (old, old + phone_auth.SESSION_SECONDS))
        c.get("/api/session")
        row = db.q("SELECT * FROM phone_devices")[0]
        assert row["expires_at"] > time.time() + phone_auth.SESSION_SECONDS - 60


def test_logout_forgets_the_phone():
    with client() as c:
        sign_in(c)
        assert c.post("/api/logout", json={}).status_code == 200
        assert phone_auth.devices() == []


# ---------------- Origin, Host, methods, sizes ----------------

def test_post_from_another_site_is_refused():
    phone_auth.set_password(PASSWORD)
    with client() as c:
        for origin in ("https://evil.example", "null", f"http://127.0.0.1:{GW + 1}", "https://127.0.0.1"):
            r = c.post("/api/login", json={"password": PASSWORD}, headers={"origin": origin})
            assert r.status_code == 403, origin
        bare = TestClient(gateway.app, base_url=BASE, client=("127.0.0.1", 1))
        with bare:
            assert "origin" not in {k.lower() for k in bare.headers}
            assert bare.post("/api/login", json={"password": PASSWORD}).status_code == 403
    assert phone_auth.pending_count() == 0


def test_websocket_from_another_site_is_refused():
    with client() as c:
        token = sign_in(c)
        assert refused(c, token, origin="https://evil.example") == 4403
        assert refused(c, token, origin=f"http://127.0.0.1:{GW}.evil.example") == 4403
    with TestClient(gateway.app, base_url=BASE, client=("127.0.0.1", 1)) as bare:
        assert refused(bare, token, origin=None) == 4403


def test_unknown_host_is_refused():
    with client() as c:
        for host in ("evil.example", f"attacker.example:{GW}", "127.0.0.1:47600", "localhost"):
            r = c.get("/", headers={"host": host})
            assert r.status_code == 421, host
        db.set_setting("phone.link_host", "laptop-abc.tail123.ts.net")
        assert c.get("/", headers={"host": "laptop-abc.tail123.ts.net"}).status_code == 200
        assert c.get("/", headers={"host": "other-laptop.tail999.ts.net"}).status_code == 421


def test_link_host_works_through_the_funnel():
    """As Tailscale forwards it: Host is the ts.net name, the Origin its https address."""
    db.set_setting("phone.link_host", "laptop-abc.tail123.ts.net")
    phone_auth.set_password(PASSWORD)
    c = TestClient(gateway.app, base_url="https://laptop-abc.tail123.ts.net", client=("127.0.0.1", 1),
                   headers={"origin": "https://laptop-abc.tail123.ts.net", "x-forwarded-for": "198.51.100.4"})
    with c:
        assert c.post("/api/login", json={"password": PASSWORD}).json()["state"] == "pending"
        info = answer_on_laptop(c)
        assert "198.51.100.4" in info["detail"]
        r = c.get("/")
        assert "wss://laptop-abc.tail123.ts.net" in r.headers["content-security-policy"]
        assert "strict-transport-security" in r.headers


def test_other_methods_are_refused():
    with client() as c:
        for method in ("PUT", "DELETE", "PATCH", "OPTIONS"):
            assert c.request(method, "/api/login").status_code == 405


def test_request_size_limits():
    phone_auth.set_password(PASSWORD)
    with client() as c:
        big = json.dumps({"password": "x" * (gateway.JSON_LIMIT + 10)})
        assert c.post("/api/login", content=big, headers={"content-type": "application/json"}).status_code == 413

        def chunks():
            yield b'{"password": "'
            yield b'abc"}'
        assert c.post("/api/login", content=chunks()).status_code == 411
        token = sign_in(c)
        huge = b"0" * (gateway.VOICE_LIMIT + 1)
        assert c.post("/api/voice", content=huge).status_code == 413
        assert token


def test_bad_recording_is_a_clean_error():
    with client() as c:
        sign_in(c)
        assert c.post("/api/voice", content=b"not audio at all").status_code == 400


def test_security_headers():
    with client() as c:
        r = c.get("/")
        assert r.status_code == 200
        csp = r.headers["content-security-policy"]
        assert "frame-ancestors 'none'" in csp and "script-src 'self'" in csp and "default-src 'none'" in csp
        assert "unsafe-eval" not in csp
        assert r.headers["referrer-policy"] == "no-referrer"
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert "server" not in r.headers
        assert c.get("/api/session").headers["cache-control"] == "no-store"


# ---------------- brute force ----------------

def test_wrong_passwords_lock_out_with_backoff():
    phone_auth.set_password(PASSWORD)
    with client(xff="203.0.113.9") as c:
        for _ in range(phone_auth.Limiter.FREE):
            assert c.post("/api/login", json={"password": "nope-nope"}).status_code == 401
        # Locked: even the right password is not checked now.
        r = c.post("/api/login", json={"password": PASSWORD})
        assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
        assert phone_auth.pending_count() == 0
    # Another address isn't locked by this one.
    with client(xff="198.51.100.20") as c:
        assert c.post("/api/login", json={"password": PASSWORD}).status_code == 200


def test_backoff_doubles():
    lim = phone_auth.Limiter()
    now = 1000.0
    waits = []
    for i in range(8):
        lim.failed("1.2.3.4", now)
        if i >= lim.FREE - 1:
            waits.append(lim.ips["1.2.3.4"].locked_until - now)
    assert waits == [30, 60, 120, 240]
    for _ in range(40):
        lim.failed("1.2.3.4", now)
    assert lim.ips["1.2.3.4"].locked_until - now == lim.MAX_WAIT


def test_many_addresses_lock_everyone():
    lim = phone_auth.Limiter()
    now = 5000.0
    locked = [lim.failed(f"10.0.0.{i}", now) for i in range(lim.GLOBAL_FAILS)]
    assert locked[-1] is True and not any(locked[:-1])
    assert lim.start("192.0.2.1", now + 1) == (pytest.approx(lim.GLOBAL_LOCK - 1), "paused")
    assert lim.start("192.0.2.1", now + lim.GLOBAL_LOCK + 1) == (0.0, "")


def test_too_many_tries_a_minute():
    lim = phone_auth.Limiter()
    for i in range(lim.PER_MINUTE):
        assert lim.start("9.9.9.9", 100.0 + i) == (0.0, "")
        lim.finish("9.9.9.9", True, 100.0 + i)  # even right passwords: at most 10 checks a minute
    wait, why = lim.start("9.9.9.9", 100.0 + lim.PER_MINUTE)
    assert wait > 0 and why == "address"


def test_forwarded_for_only_trusted_from_tailscale():
    from starlette.datastructures import Headers

    h = Headers({"x-forwarded-for": "6.6.6.6, 203.0.113.5"})
    assert gateway.client_ip(("127.0.0.1", 1), h) == "203.0.113.5"  # Tailscale adds the last entry
    assert gateway.client_ip(("192.168.1.9", 1), h) == "192.168.1.9"
    assert gateway.client_ip(("127.0.0.1", 1), Headers({"x-forwarded-for": "garbage"})) == "127.0.0.1"


# ---------------- files ----------------

def test_app_files_are_served():
    with client() as c:
        assert c.get("/").text.startswith("<!doctype html>")
        assert c.get("/assets/phone-abc123.js").status_code == 200
        assert "immutable" in c.get("/assets/phone-abc123.js").headers["cache-control"]
        assert c.get("/manifest.webmanifest").status_code == 200
        assert c.get("/sw.js").headers["content-type"].startswith("text/javascript")
        assert c.get("/phone/", follow_redirects=False).headers["location"] == "/"


@pytest.mark.parametrize("path", [
    "/settings.html", "/index.html", "/phone.html", "/secret.txt", "/../secret.txt", "/assets/../../secret.txt",
    "/assets/..%2f..%2fsecret.txt", "/assets/%2e%2e%2fsecret.txt", "/assets/..\\..\\secret.txt",
    "/%2e%2e/secret.txt", "/assets/", "/assets/nope.js", "/assets/.hidden.js", "/assets/phone-abc123.js.map",
    "/core/buddy/config.py", "/token", "/buddy.db",
])
def test_no_path_tricks(path):
    with client() as c:
        r = c.get(path)
        assert r.status_code in (404, 400), path
        assert "TOP SECRET" not in r.text and "notch page" not in r.text and "settings page" not in r.text


# ---------------- nothing else of the core ----------------

def test_gateway_has_only_its_own_routes():
    paths = {getattr(r, "path", "") for r in gateway.app.routes}
    assert paths == {"/api/session", "/api/login", "/api/logout", "/api/ws", "/api/voice", "/api/shelf/{item_id}",
                     "/api/push/key", "/api/push/subscribe", "/api/push/unsubscribe", "/", "/phone", "/phone/",
                     "/assets/{name}", "/{name}", "/.well-known/assetlinks.json", "/download/atlas.apk", "/download/buddy.apk",
                     "/api/screen/status", "/api/screen/stream"}  # the live screen (screenshare.py)


def test_core_routes_are_not_reachable():
    with client() as c:
        token = sign_in(c)
        auth = {"x-buddy-token": "anything"}
        for path in ("/api/command", "/api/tool", "/api/clipboard", "/api/notify", "/api/ask", "/hooks/claude"):
            assert c.post(path, json={"text": "hi"}, headers=auth).status_code in (404, 405), path
        for path in ("/health", "/docs", "/openapi.json", "/api/clipboard/image/1", "/phone/office.html"):
            assert c.get(path).status_code == 404, path
        # The core's own sockets don't exist here, even with a valid phone session.
        assert refused(c, token, path="/ws") == 1000
        assert refused(c, token, path="/ext") == 1000


def test_laptop_only_messages_are_refused():
    with client() as c:
        token = sign_in(c)
        with ws(c, token) as s:
            hello = s.receive_json()["payload"]
            for key in ("secrets", "hooks", "llm_providers", "extension", "actions", "memory_suggestion"):
                assert key not in hello, key
            assert set(hello["settings"]) <= {"sounds.enabled"}
            for i, (t, p) in enumerate([
                ("settings.set", {"key": "llm.claude_enabled", "value": True}),
                ("secret.set", {"name": "groq_api_key", "value": "x"}),
                ("hooks.install", {"agent": "claude"}),
                ("phone.link.on", {}), ("phone.password", {"password": "new-password-1"}),
                ("phone.device.revoke_all", {}), ("shelf.add", {"paths": ["C:/Windows/win.ini"]}),
                ("clipboard.restore", {"item": {"file_path": "C:/x"}}), ("history.list", {}),
                ("models.download", {}), ("llm.get_key", {"provider": "groq"}), ("chrome.setup", {}),
            ]):
                s.send_json({"id": f"m{i}", "type": t, "payload": p})
                reply = s.receive_json()
                while reply["type"] != "reply":
                    reply = s.receive_json()
                assert reply["payload"].get("error"), t
        assert phone_auth.password_set() and phone_auth.check_password(PASSWORD)
        assert len(phone_auth.devices()) == 1


def test_phone_messages_still_work():
    with client() as c:
        token = sign_in(c)
        with ws(c, token) as s:
            s.receive_json()
            s.send_json({"id": "t1", "type": "todo.add", "payload": {"text": "buy milk"}})
            seen = []
            for _ in range(5):
                m = s.receive_json()
                seen.append(m["type"])
                if m["type"] == "reply":
                    break
            assert "notes.state" in seen
    assert any(t["text"] == "buy milk" for t in db.todo_list())


def test_events_are_trimmed_for_the_phone():
    assert gateway.phone_event({"type": "secrets.changed", "payload": {"secrets": {"groq_api_key": True}}}) is None
    assert gateway.phone_event({"type": "hooks.changed", "payload": {}}) is None
    assert gateway.phone_event({"type": "phone.devices", "payload": {}}) is None
    assert gateway.phone_event({"type": "confirm.request", "payload": {"id": "1", "laptop_only": True}}) is None
    clip = gateway.phone_event({"type": "clipboard.added", "payload": {"item": {
        "id": 1, "kind": "files", "text": "a", "file_path": "C:/Users/me/secret.pdf", "source_app": "x"}}})
    assert clip["payload"]["item"]["file_path"] is None
    assert gateway.phone_event({"type": "clipboard.added", "payload": {"item": {"id": 2, "kind": "image",
                                                                                "file_path": "C:/a.png"}}}) is None
    shelf_ev = gateway.phone_event({"type": "shelf.changed", "payload": {"items": [
        {"id": 1, "name": "a.pdf", "path": "C:/Users/me/a.pdf", "size": 3, "added_at": 1}]}})
    assert shelf_ev["payload"]["items"][0]["path"] == ""
    s = gateway.phone_event({"type": "settings.changed", "payload": {"settings": {"memory.facts": ["secret"]}}})
    assert "memory.facts" not in s["payload"]["settings"]


def test_risky_requests_from_the_phone_still_ask(monkeypatch):
    """command.text goes through the router as the phone; its own asking rules still apply."""
    from buddy.router import router as router_mod

    seen = []

    async def handle(text, source="notch"):
        seen.append((text, source))
        return "ok"

    monkeypatch.setattr(router_mod.router, "handle", handle)
    with client() as c:
        token = sign_in(c)
        with ws(c, token) as s:
            s.receive_json()
            s.send_json({"id": "c1", "type": "command.text", "payload": {"text": "delete my files"}})
            while s.receive_json()["type"] != "reply":
                pass
    assert seen == [("delete my files", "phone")]


# ---------------- notifications ----------------

def _ua_keys():
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    return key, push._b64(push._raw_public(key.public_key()))


def _decrypt(body: bytes, ua_key, auth: bytes) -> bytes:
    """An independent reading of RFC 8291, as the phone's browser does it."""
    import hashlib
    import hmac as _hmac

    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, rs, idlen = body[:16], int.from_bytes(body[16:20], "big"), body[20]
    as_public = body[21:21 + idlen]
    cipher = body[21 + idlen:]
    assert rs == 4096
    shared = ua_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))
    ua_public = push._raw_public(ua_key.public_key())

    def hkdf(s, ikm, info, n):
        prk = _hmac.new(s, ikm, hashlib.sha256).digest()
        return _hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:n]

    ikm = hkdf(auth, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    cek = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    plain = AESGCM(cek).decrypt(nonce, cipher, None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


def test_push_message_is_encrypted_for_the_phone_only():
    key, p256dh = _ua_keys()
    auth = b"0123456789abcdef"
    body = push.encrypt(b'{"title":"hi"}', p256dh, push._b64(auth))
    assert b"hi" not in body
    assert _decrypt(body, key, auth) == b'{"title":"hi"}'


def test_vapid_token_is_signed_with_buddys_key():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    header = push.vapid_header("https://web.push.apple.com/abc", "https://laptop.tail1.ts.net")
    t = header.split("t=")[1].split(",")[0]
    k = header.split("k=")[1]
    head, body, sig = t.split(".")
    claims = json.loads(push._unb64(body))
    assert claims["aud"] == "https://web.push.apple.com" and claims["sub"].startswith("https://")
    raw = push._unb64(sig)
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), push._unb64(k))
    pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
               f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))
    assert k == push.public_key()
    assert (config.DATA_DIR / "vapid_private.pem").exists()


@pytest.mark.parametrize("endpoint,ok", [
    ("https://fcm.googleapis.com/fcm/send/abc", True),
    ("https://web.push.apple.com/QK", True),
    ("https://updates.push.services.mozilla.com/wpush/v2/x", True),
    ("http://fcm.googleapis.com/fcm/send/abc", False),
    ("https://fcm.googleapis.com.evil.example/x", False),
    ("https://127.0.0.1:47600/api/command", False),
    ("https://localhost/x", False),
    ("https://user:pw@fcm.googleapis.com/x", False),
    ("https://fcm.googleapis.com:8443/x", False),
    ("file:///c:/windows/win.ini", False),
])
def test_push_only_to_real_push_services(endpoint, ok):
    assert push.allowed_endpoint(endpoint) is ok


def test_subscribe_and_send(monkeypatch):
    key, p256dh = _ua_keys()
    auth = b"fedcba9876543210"
    with client() as c:
        sign_in(c)
        bad = c.post("/api/push/subscribe", json={"subscription": {"endpoint": "https://127.0.0.1:47600/api/command",
                                                                    "keys": {"p256dh": p256dh, "auth": push._b64(auth)}}})
        assert bad.status_code == 400
        sub = {"endpoint": "https://web.push.apple.com/QK1", "keys": {"p256dh": p256dh, "auth": push._b64(auth)}}
        assert c.post("/api/push/subscribe", json={"subscription": sub}).json()["ok"] is True
        assert c.get("/api/session").json()["push"] is True

    got = []

    def handler(request: httpx.Request) -> httpx.Response:
        got.append(request)
        return httpx.Response(201)

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as hc:
            return await push.send_all({"title": "Timer done", "body": "Tea", "tab": "notes"}, hc)

    assert asyncio.run(run()) == 1
    req = got[0]
    assert req.headers["content-encoding"] == "aes128gcm" and req.headers["authorization"].startswith("vapid t=")
    assert json.loads(_decrypt(req.content, key, auth)) == {"title": "Timer done", "body": "Tea", "tab": "notes",
                                                             "tag": None}

    async def gone():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(410))) as hc:
            return await push.send_all({"title": "x"}, hc)

    assert asyncio.run(gone()) == 0
    assert db.q("SELECT COUNT(*) AS n FROM phone_push")[0]["n"] == 0


def test_which_events_become_notifications():
    assert gateway.push_message({"type": "confirm.request", "payload": {"id": "1", "title": "Delete x?"}})["tab"] == "agents"
    assert gateway.push_message({"type": "confirm.request", "payload": {"id": "1", "laptop_only": True}}) is None
    assert gateway.push_message({"type": "agent.permission", "payload": {"id": "p", "agent": "claude",
                                                                         "summary": "Run npm test"}})["title"] == "Claude Code needs your OK"
    assert gateway.push_message({"type": "notify", "payload": {"kind": "timer", "title": "Timer done", "body": "Tea"}})["tab"] == "notes"
    assert gateway.push_message({"type": "notify", "payload": {"kind": "agent_done", "title": "Claude finished"}})["tab"] == "agents"
    assert gateway.push_message({"type": "notify", "payload": {"kind": "message", "title": "x"}}) is None
    assert gateway.push_message({"type": "clipboard.added", "payload": {}}) is None


def test_no_push_while_the_app_is_on_screen(monkeypatch):
    sent = []

    async def fake_send(msg, client=None):
        sent.append(msg)
        return 1

    monkeypatch.setattr(push, "send_all", fake_send)

    async def run():
        gateway.CONNS.add(gateway.Conn(None, 1, visible=True))
        await gateway._on_event({"type": "notify", "id": "1", "payload": {"kind": "timer", "title": "T", "body": "b"}})
        gateway.CONNS.clear()
        await gateway._on_event({"type": "notify", "id": "2", "payload": {"kind": "timer", "title": "T", "body": "b"}})
        await asyncio.sleep(0)
        await asyncio.gather(*gateway._push_tasks)

    asyncio.run(run())
    assert len(sent) == 1


# ---------------- review fixes ----------------

def test_passcode_is_a_pin_of_4_digits_or_a_password_of_8_characters():
    """The owner asked for a short numeric passcode: a PIN of 4+ digits, or a password of 8+ characters."""
    for bad in ("", "123", "12a4", "abcdefg", "1234 ", " 1234", "١٢٣٤", "x" * 300, None, 1234):
        res = phone_auth.set_password(bad)
        assert res["ok"] is False and res["error"], bad
        assert not phone_auth.password_set()
    assert phone_auth.set_password("4826") == {"ok": True, "short_pin": 4}
    assert phone_auth.check_password("4826") and not phone_auth.check_password("4827")
    assert phone_auth.saved_short_pin() == 4
    assert "4826" not in phone_auth._password_path().read_text(encoding="utf-8")
    assert phone_auth.set_password("482619") == {"ok": True, "short_pin": 6}
    assert phone_auth.set_password("48261937") == {"ok": True, "short_pin": 0}
    assert phone_auth.saved_short_pin() == 0
    assert phone_auth.set_password("abcdefgh") == {"ok": True, "short_pin": 0}
    assert phone_auth.set_password("x" * 12)["ok"] is True
    assert phone_auth.password_problem("1234") is None and "4 digits" in phone_auth.password_problem("123")


def test_a_short_pin_keeps_every_other_protection():
    """The right 4-digit PIN still only makes the phone wait for the OK on the laptop, and wrong
    PINs still hit the per-address waits and the pause for everyone."""
    phone_auth.set_password("4826")
    with client() as c:
        r = c.post("/api/login", json={"password": "4826"})
        assert r.status_code == 200 and r.json()["state"] == "pending"
        assert c.get("/api/session").json()["state"] == "pending"
        assert refused(c, c.cookies.get(phone_auth.COOKIE)) == 4401  # not in until the laptop says so
        answer_on_laptop(c, "deny")
        assert c.get("/api/session").json()["state"] == "none"
    # A right PIN turned down pauses sign-in for everyone (Limiter.leaked) until the laptop lets one in.
    end = time.time() + 3
    while time.time() < end and not phone_auth.limiter.state()["leaked"]:
        time.sleep(0.01)
    assert phone_auth.limiter.state()["leaked"]
    phone_auth.limiter.reset()
    with client(ip="203.0.113.9") as c:
        codes = [c.post("/api/login", json={"password": f"{n:04d}"}).status_code for n in range(20)]
        assert codes[:5] == [401] * 5 and 429 in codes
    lim = phone_auth.Limiter()
    assert lim.MAX_CHECKS == 2
    go = [lim.start(f"198.51.100.{i}", 100.0) for i in range(50)]
    assert sum(1 for wait, _ in go if wait == 0) == 2


def test_settings_shows_the_short_pin_note(monkeypatch):
    from buddy import phone

    monkeypatch.setattr(phone, "tailscale_state", lambda: {
        "installed": True, "signed_in": True, "name": None, "gateway": False, "funnel": False, "core_shared": False})
    assert phone.link_info()["short_pin"] == 0
    phone_auth.set_password("4826")
    assert phone.link_info()["short_pin"] == 4
    phone_auth.set_password("a-long-passphrase")
    assert phone.link_info()["short_pin"] == 0
    phone_auth.set_password("4826")
    phone_auth._password_path().unlink()
    assert phone.link_info()["short_pin"] == 0  # no passcode, no note
    page = (Path(__file__).resolve().parents[2] / "apps" / "island" / "src" / "settings" / "PhoneSettings.tsx")
    assert "-digit passcode is easy to guess. New phones still need your OK on the laptop." in page.read_text(encoding="utf-8")


# ---------------- set-password from a terminal ----------------

class _Stdin(io.StringIO):
    def isatty(self) -> bool:
        return False


def test_set_password_command_reads_stdin_and_stores_only_the_hash(caplog):
    out = io.StringIO()
    with caplog.at_level(logging.DEBUG):
        assert phone_auth.main(["set-password"], _Stdin("4826\r\n"), out) == 0
    assert phone_auth.check_password("4826")
    stored = phone_auth._password_path().read_text(encoding="utf-8")
    assert stored.startswith("scrypt$") and "4826" not in stored
    said = out.getvalue()
    assert "4826" not in said and "4826" not in caplog.text
    assert "4-digit passcode is easy to guess" in said
    out = io.StringIO()
    assert phone_auth.main(["set-password"], _Stdin("123\n"), out) == 1  # too short: nothing changes
    assert phone_auth.check_password("4826") and "123" not in out.getvalue().replace("Use a PIN", "")


def test_set_password_command_never_takes_the_passcode_from_the_command_line():
    out = io.StringIO()
    assert phone_auth.main(["set-password", "4826"], _Stdin(""), out) == 2
    assert phone_auth.main([], _Stdin("4826\n"), out) == 2
    assert phone_auth.main(["4826"], _Stdin("4826\n"), out) == 2
    assert not phone_auth.password_set()
    assert "4826" not in out.getvalue()


def test_set_password_command_uses_buddy_data_dir(tmp_path):
    data = tmp_path / "data"
    env = {**os.environ, "BUDDY_DATA_DIR": str(data)}
    core = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "buddy.phone_auth", "set-password"], input="482619\n", cwd=core,
                       env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "482619" not in r.stdout + r.stderr
    stored = (data / "phone_password").read_text(encoding="utf-8")
    assert stored.startswith("scrypt$") and "482619" not in stored
    assert phone_auth.verify_hash("482619", stored)
    assert not phone_auth.password_set()  # the test's own data folder is untouched


def test_tries_sent_at_once_are_counted_before_any_is_checked():
    """A burst used to pass the limits before the first miss was recorded."""
    lim = phone_auth.Limiter()
    go = [lim.start(f"2001:db8:{i:x}::1", 100.0) for i in range(150)]
    assert sum(1 for wait, _ in go if wait == 0) == lim.MAX_CHECKS
    assert {why for wait, why in go if wait > 0} == {"busy"}
    # Every try that went ahead already counts as a miss while its password is checked.
    assert len(lim.global_fails) == lim.MAX_CHECKS
    # One address can't get more than FREE checked tries in a row either.
    lim = phone_auth.Limiter()
    checked = 0
    for i in range(12):
        wait, _ = lim.start("203.0.113.7", 200.0 + i)
        if wait == 0:
            checked += 1
            lim.finish("203.0.113.7", False, 200.0 + i)
    assert checked == lim.FREE


def test_a_burst_through_the_link_checks_at_most_two_passwords(monkeypatch):
    phone_auth.set_password(PASSWORD)
    checks = []

    async def slow_check(password):
        checks.append(password)
        await asyncio.sleep(0.2)
        return False

    monkeypatch.setattr(phone_auth, "check_password_async", slow_check)

    async def burst():
        transport = httpx.ASGITransport(app=gateway.app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url=BASE, headers={"origin": ORIGIN}) as c:
            rs = await asyncio.gather(*[
                c.post("/api/login", json={"password": f"guess-{i}"}, headers={"x-forwarded-for": f"2001:db8:{i:x}::9"})
                for i in range(150)])
        return [r.status_code for r in rs]

    codes = asyncio.run(burst())
    assert len(checks) == phone_auth.Limiter.MAX_CHECKS
    assert codes.count(401) == phone_auth.Limiter.MAX_CHECKS and codes.count(429) == 150 - phone_auth.Limiter.MAX_CHECKS


def test_one_ipv6_64_counts_as_one_address():
    assert phone_auth.ip_key("2001:db8:1:2::1") == phone_auth.ip_key("2001:db8:1:2:ffff::7")
    assert phone_auth.ip_key("2001:db8:1:2::1") != phone_auth.ip_key("2001:db8:1:3::1")
    assert phone_auth.ip_key("::ffff:203.0.113.4") == "203.0.113.4"
    phone_auth.set_password(PASSWORD)
    for i in range(phone_auth.Limiter.FREE):
        with client(xff=f"2001:db8:1:2::{i + 1:x}") as c:
            assert c.post("/api/login", json={"password": "nope-nope"}).status_code == 401
    with client(xff="2001:db8:1:2:abcd::1") as c:  # same /64, new address: still locked
        assert c.post("/api/login", json={"password": PASSWORD}).status_code == 429
    with client(xff="2001:db8:1:3::1") as c:  # another /64
        assert c.post("/api/login", json={"password": PASSWORD}).status_code == 200


def test_the_laptop_can_lift_the_pause_for_everyone():
    """Strangers' misses paused sign-in for the owner too, for good if they kept at it."""
    from buddy import api

    phone_auth.set_password(PASSWORD)
    for i in range(phone_auth.Limiter.GLOBAL_FAILS):
        phone_auth.limiter.failed(f"203.0.113.{i + 1}")
    with client(xff="198.51.100.9") as c:
        r = c.post("/api/login", json={"password": PASSWORD})
        assert r.status_code == 429 and "Let a Phone Sign In" in r.json()["error"]
        assert phone_auth.limiter.state()["paused_for"] > 0
        res = asyncio.run(api._handle_client_msg(None, {"type": "phone.signin.open", "payload": {}}, "laptop"))
        assert res["ok"] and res["signin"]["paused_for"] == 0 and res["signin"]["open_for"] > 0
        assert c.post("/api/login", json={"password": PASSWORD}).json()["state"] == "pending"


def test_the_pause_shows_in_settings_at_once(monkeypatch):
    from buddy import bus as bus_mod

    seen = []
    real = bus_mod.bus.emit

    async def emit(kind, payload=None):
        seen.append((kind, payload))
        return await real(kind, payload)

    monkeypatch.setattr(gateway.bus, "emit", emit)
    phone_auth.set_password(PASSWORD)
    for i in range(phone_auth.Limiter.GLOBAL_FAILS - 1):
        phone_auth.limiter.failed(f"203.0.113.{i + 1}")
    with client(xff="198.51.100.30") as c:
        assert c.post("/api/login", json={"password": "wrong-one-here"}).status_code == 401
        end = time.time() + 2
        while time.time() < end and not any(k == "phone.signin" for k, _ in seen):
            time.sleep(0.01)
    signin = [p for k, p in seen if k == "phone.signin"]
    assert signin and signin[0]["signin"]["paused_for"] > 0


def test_the_phone_cannot_lift_the_pause():
    with client() as c:
        token = sign_in(c)
        with ws(c, token) as s:
            s.receive_json()
            s.send_json({"id": "a", "type": "phone.signin.open", "payload": {}})
            assert "isn't available" in s.receive_json()["payload"]["error"]
    assert phone_auth.limiter.open_until == 0


# ---------------- Let a Phone Sign In stays small (a short PIN can't be guessed in the opening) ----------------

def _pause_everyone(lim: phone_auth.Limiter, now: float) -> None:
    for i in range(lim.GLOBAL_FAILS):
        lim.failed(f"203.0.113.{i + 1}", now)
    assert lim.paused(now) > 0


def test_the_opening_checks_at_most_10_passwords_one_every_3_seconds():
    """Opened while strangers paused sign-in, a guesser with endless addresses gets 10 checks, spaced."""
    lim = phone_auth.Limiter()
    _pause_everyone(lim, 1000.0)
    lim.open(1000.0)
    now, checked, ip = 1000.0, [], 0
    while now < 1000.0 + lim.OPEN_SECONDS:
        ip += 1
        wait, why = lim.start(f"2001:db8:{ip:x}::1", now)
        if wait == 0:
            lim.finish(f"2001:db8:{ip:x}::1", False, now)
            checked.append(now)
        else:
            assert why in ("busy", "paused")
            if why == "busy":
                assert 0 < wait <= lim.OPEN_SPACING
        now += 0.5
    assert len(checked) == lim.OPEN_CHECKS == 10
    assert all(b - a >= lim.OPEN_SPACING for a, b in zip(checked, checked[1:]))
    # Used up: the opening is over and the pause for everyone is back.
    assert not lim.opening(now) and lim.paused(now) > 0
    assert lim.state(now)["open_for"] == 0


def test_a_right_password_in_the_opening_closes_it_and_the_card_says_when_and_how_to_deny():
    from buddy import api

    phone_auth.set_password("4826")
    for i in range(phone_auth.Limiter.GLOBAL_FAILS):
        phone_auth.limiter.failed(f"203.0.113.{i + 1}")
    asyncio.run(api._handle_client_msg(None, {"type": "phone.signin.open", "payload": {}}, "laptop"))
    assert phone_auth.limiter.opening()
    before = time.time()
    with client(xff="198.51.100.9") as c:
        r = c.post("/api/login", json={"password": "4826"})
        assert r.status_code == 200 and r.json()["state"] == "pending"
        # The card is up, so the opening is closed at once: no more guesses ride on it.
        assert not phone_auth.limiter.opening() and phone_auth.limiter.state()["open_for"] == 0
        with client(xff="2001:db8:77::1") as other:
            r2 = other.post("/api/login", json={"password": "1111"})
            assert r2.status_code == 429 and "Let a Phone Sign In" in r2.json()["error"]
        info = answer_on_laptop(c, "deny")
    assert info["kind"] == "phone_signin" and info["laptop_only"] is True
    assert "If you didn't just sign in on your phone, press Deny." in info["detail"]
    asked = [time.strftime("%H:%M:%S", time.localtime(t)) for t in (before, time.time())]
    assert any(f"Asked at {a}" in info["detail"] for a in asked) or "Asked at " in info["detail"]
    assert "198.51.100.9" in info["detail"]


def test_the_card_text_names_the_time_it_was_asked():
    at = time.mktime((2026, 12, 1, 3, 4, 5, 0, 0, -1))
    text = phone_auth.card_detail("iPhone", "198.51.100.9", at)
    assert text.splitlines() == ["iPhone, from 198.51.100.9.", "Asked at 03:04:05.",
                                 "If you didn't just sign in on your phone, press Deny."]


def test_the_deny_button_says_deny_on_the_new_phone_card():
    cards = (Path(__file__).resolve().parents[2] / "apps" / "island" / "src" / "island" / "Cards.tsx")
    text = cards.read_text(encoding="utf-8")
    assert 'c.kind === "phone_signin"' in text and 'signin ? "Deny"' in text


def _guess_rate(days: float, open_every: float | None = None, pace: float = 0.0) -> float:
    """Wrong guesses a day that an attacker with endless addresses (a new IPv6 /64 for every try)
    gets through the Limiter, on a virtual clock. open_every: the owner presses Let a Phone Sign In
    this often (the attacker uses every opening in full). pace: extra seconds between tries."""
    lim = phone_auth.Limiter()
    start = now = 1_000_000.0
    end = start + days * 86400
    next_open = start + open_every if open_every else float("inf")
    guesses = addr = 0
    while now < end:
        if now >= next_open:
            lim.open(now)
            next_open += open_every
        addr += 1
        ip = f"2001:db8:{addr >> 16:x}:{addr & 0xFFFF:x}::1"
        wait, _ = lim.start(ip, now)
        if wait == 0:
            lim.finish(ip, False, now + 0.05)  # a check takes about 50 ms
            guesses += 1
            now += 0.05 + pace
        else:
            now = min(now + wait, max(next_open, now + 1e-3))
    return guesses / days


@pytest.mark.parametrize("open_every, pace", [
    (None, 0.0),                # as fast as the limits allow
    (None, 900 / 19),           # just under the 20-in-15-minutes pause, all day long
    (86400.0, 0.0),             # and the owner opens sign-in once a day
    (4 * 3600.0, 0.0),          # or every 4 hours
])
def test_guessing_a_4_digit_pin_takes_more_than_30_days(open_every, pace):
    per_day = _guess_rate(20, open_every, pace)
    expected_days = (10 ** 4 + 1) / 2 / per_day  # tries in a random order find it halfway on average
    assert expected_days > 30, (per_day, expected_days)


def _post_scope(path: str = "/api/login", ip: str = "203.0.113.50", length: int = 60000) -> dict:
    return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "https",
            "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "",
            "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", GW),
            "headers": [(b"host", f"127.0.0.1:{GW}".encode()), (b"origin", ORIGIN.encode()),
                        (b"content-type", b"application/json"), (b"content-length", str(length).encode()),
                        (b"x-forwarded-for", ip.encode())]}


async def _slow_request(scope: dict) -> int:
    """A client that sends one byte of its body and then nothing."""
    first = True
    status = []

    async def receive():
        nonlocal first
        if first:
            first = False
            return {"type": "http.request", "body": b"{", "more_body": True}
        await asyncio.Event().wait()

    async def send(message):
        if message["type"] == "http.response.start":
            status.append(message["status"])

    await gateway.app(scope, receive, send)
    return status[0]


def test_a_body_that_never_finishes_is_cut_off(monkeypatch):
    monkeypatch.setattr(gateway, "BODY_SECONDS", 0.2)
    phone_auth.set_password(PASSWORD)

    async def run():
        t = time.monotonic()
        status = await asyncio.wait_for(_slow_request(_post_scope()), 5)
        return status, time.monotonic() - t

    status, took = asyncio.run(run())
    assert status == 408 and took < 2
    # The slot it held is free again.
    with client(xff="203.0.113.50") as c:
        assert c.post("/api/login", json={"password": PASSWORD}).status_code == 200


def test_slow_sign_ins_are_capped_per_address_and_in_all(monkeypatch):
    monkeypatch.setattr(gateway, "BODY_SECONDS", 1.0)

    async def run():
        held = [asyncio.create_task(_slow_request(_post_scope(ip="203.0.113.60")))
                for _ in range(gateway.LOGIN_PER_ADDRESS)]
        await asyncio.sleep(0.05)
        same = await asyncio.wait_for(_slow_request(_post_scope(ip="203.0.113.60")), 0.5)
        other = [asyncio.create_task(_slow_request(_post_scope(ip=f"198.51.100.{i}")))
                 for i in range(gateway.LOGIN_TOTAL - gateway.LOGIN_PER_ADDRESS)]
        await asyncio.sleep(0.05)
        anyone = await asyncio.wait_for(_slow_request(_post_scope(ip="192.0.2.77")), 0.5)
        rest = await asyncio.gather(*held, *other)
        return same, anyone, rest

    same, anyone, rest = asyncio.run(run())
    assert same == 429 and anyone == 429  # refused at once, not queued behind the slow ones
    assert set(rest) == {408}


def test_a_reconnect_in_the_background_still_gets_notifications(monkeypatch):
    """A new connection used to count as on screen until it said otherwise, which it never did."""
    sent = []

    async def fake_send(msg, client=None):
        sent.append(msg["title"])
        return 1

    monkeypatch.setattr(push, "send_all", fake_send)
    now = time.time()
    assert not gateway.Conn(None, 1).on_screen(now)
    assert gateway.Conn(None, 1, visible=True).on_screen(now)
    stale = gateway.Conn(None, 1, visible=True)
    stale.set_visible(True, now - gateway.VISIBLE_FOR - 1)
    assert not stale.on_screen(now)

    async def run():
        gateway.CONNS.add(gateway.Conn(None, 1))  # reconnected while hidden, said nothing yet
        await gateway._on_event({"type": "notify", "id": "1", "payload": {"kind": "timer", "title": "T1", "body": ""}})
        gateway.CONNS.clear()
        gateway.CONNS.add(stale)  # said "on screen" long ago, then went quiet
        await gateway._on_event({"type": "notify", "id": "2", "payload": {"kind": "timer", "title": "T2", "body": ""}})
        gateway.CONNS.clear()
        await asyncio.sleep(0)
        await asyncio.gather(*gateway._push_tasks)

    asyncio.run(run())
    assert sent == ["T1", "T2"]


def test_the_socket_says_if_the_app_is_on_screen():
    with client() as c:
        token = sign_in(c)
        with ws(c, token, path="/api/ws?visible=1") as s:
            s.receive_json()
            assert [x.on_screen() for x in gateway.CONNS] == [True]
            s.send_json({"id": "v", "type": "phone.visible", "payload": {"visible": False}})
            s.receive_json()
            assert [x.on_screen() for x in gateway.CONNS] == [False]
        with ws(c, token) as s:
            s.receive_json()
            assert [x.on_screen() for x in gateway.CONNS] == [False]


def test_agent_sessions_reach_the_phone_without_laptop_folders():
    from buddy import api

    db.agent_session_upsert("s-cwd", "claude", "C:/Users/Someone/secret-project", "working", "Editing")
    try:
        agents = [a for a in gateway.phone_snapshot()["agents"] if a["id"] == "s-cwd"]
        assert agents and agents[0]["cwd"] is None and agents[0]["project"] == "secret-project"
        assert "Someone" not in json.dumps(agents[0])
        assert any(a.get("cwd") for a in api.snapshot()["agents"])  # the laptop still has it
        ev = gateway.phone_event({"type": "agent.session", "payload": {
            "id": "s-cwd", "agent": "claude", "cwd": "C:/Users/Someone/secret-project", "project": "secret-project",
            "status": "working", "last_action": "Editing", "last_event_at": 1.0}})
        assert ev["payload"]["cwd"] is None and ev["payload"]["status"] == "working"
    finally:
        db.x("DELETE FROM agent_sessions WHERE id='s-cwd'")


def test_the_android_app_files_are_served_by_the_gateway(monkeypatch, tmp_path):
    """Chrome checks assetlinks.json at the root of the link, and the phone downloads the app there."""
    repo = tmp_path / "repo"
    (repo / "apps" / "android").mkdir(parents=True)
    (repo / ".buddy-requests").mkdir()
    monkeypatch.setattr(config, "REPO_DIR", repo)
    with client() as c:
        assert c.get("/.well-known/assetlinks.json").status_code == 404
        assert c.get("/download/buddy.apk").status_code == 404
        (repo / "apps" / "android" / "assetlinks.json").write_text('[{"relation": []}]', encoding="utf-8")
        (repo / ".buddy-requests" / "Buddy.apk").write_bytes(b"PK\x03\x04apk")
        r = c.get("/.well-known/assetlinks.json", follow_redirects=False)
        assert r.status_code == 200 and r.headers["content-type"] == "application/json"
        assert r.json() == [{"relation": []}]
        r = c.get("/download/buddy.apk", follow_redirects=False)
        assert r.status_code == 200 and r.content == b"PK\x03\x04apk"
        assert r.headers["content-type"] == "application/vnd.android.package-archive"
        assert "attachment" in r.headers["content-disposition"]
        for path in ("/.well-known/security.txt", "/.well-known/", "/download/other.apk", "/download/",
                     "/download/buddy.apk/", "/Buddy.apk", "/assetlinks.json"):
            assert c.get(path, follow_redirects=False).status_code == 404, path


def test_the_android_app_files_are_served_only_when_they_are_what_they_claim(monkeypatch, tmp_path):
    """No sign-in is needed for either file, so nothing else may ever be served from those two paths:
    not a link to another file, not a non-zip as the APK, not non-JSON as assetlinks, not an empty or huge file."""
    repo = tmp_path / "repo"
    android, requests = repo / "apps" / "android", repo / ".buddy-requests"
    android.mkdir(parents=True)
    requests.mkdir()
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET master key", encoding="utf-8")
    monkeypatch.setattr(config, "REPO_DIR", repo)
    with client() as c:
        # public: no cookie at all, and the answer sets none
        (android / "assetlinks.json").write_text('[{"relation": ["delegate_permission/common.handle_all_urls"]}]',
                                                 encoding="utf-8")
        (requests / "Buddy.apk").write_bytes(b"PK\x03\x04" + b"\0" * 100)
        c.cookies.clear()
        for path in ("/.well-known/assetlinks.json", "/download/buddy.apk"):
            r = c.get(path, follow_redirects=False)
            assert r.status_code == 200, path
            assert "set-cookie" not in r.headers and r.headers["x-content-type-options"] == "nosniff"
            assert c.post(path, content=b"x", headers={"content-length": "1"}).status_code in (403, 404, 405)

        # not JSON, or JSON that isn't a list
        (android / "assetlinks.json").write_text("<script>alert(1)</script>", encoding="utf-8")
        assert c.get("/.well-known/assetlinks.json").status_code == 404
        (android / "assetlinks.json").write_text('{"a": 1}', encoding="utf-8")
        assert c.get("/.well-known/assetlinks.json").status_code == 404
        # too big
        (android / "assetlinks.json").write_text("[" + " " * gateway.ASSETLINKS_MAX + "]", encoding="utf-8")
        assert c.get("/.well-known/assetlinks.json").status_code == 404

        # not a zip, empty, or a folder
        (requests / "Buddy.apk").write_bytes(b"MZ\x90\x00 an exe")
        assert c.get("/download/buddy.apk").status_code == 404
        (requests / "Buddy.apk").write_bytes(b"")
        assert c.get("/download/buddy.apk").status_code == 404
        (requests / "Buddy.apk").unlink()
        (requests / "Buddy.apk").mkdir()
        assert c.get("/download/buddy.apk").status_code == 404
        (requests / "Buddy.apk").rmdir()

        # a link to another file is never followed (even a link to a valid-looking file)
        (android / "assetlinks.json").unlink()
        try:
            (requests / "Buddy.apk").symlink_to(secret)
            (android / "assetlinks.json").symlink_to(secret)
        except (OSError, NotImplementedError):
            # Windows without the symlink right: real files, reported as links
            (requests / "Buddy.apk").write_bytes(b"PK\x03\x04TOP SECRET")
            (android / "assetlinks.json").write_text('["TOP SECRET"]', encoding="utf-8")
            linked = {str(requests / "Buddy.apk"), str(android / "assetlinks.json")}
            real_is_symlink = type(secret).is_symlink
            monkeypatch.setattr(type(secret), "is_symlink", lambda self: str(self) in linked or real_is_symlink(self))
        for path in ("/download/buddy.apk", "/.well-known/assetlinks.json"):
            r = c.get(path)
            assert r.status_code == 404 and "TOP SECRET" not in r.text, path


_SW_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");
const [swPath, status, body, cached] = process.argv.slice(2);
const handlers = {};
const store = new Map();
if (cached) store.set("/", cached);
const cache = {
  put: async (k, r) => store.set(typeof k === "string" ? k : new URL(k.url).pathname, await r.text()),
  addAll: async () => {},
};
const self = {
  location: { origin: "https://buddy.test" },
  addEventListener: (t, f) => { handlers[t] = f; },
  skipWaiting: () => {}, clients: { claim: () => {} },
};
const caches = {
  open: async () => cache,
  keys: async () => [],
  match: async (k) => {
    const key = typeof k === "string" ? k : new URL(k.url).pathname;
    return store.has(key) ? new Response(store.get(key), { status: 200 }) : undefined;
  },
};
const fetch = async () => {
  if (status === "network") throw new TypeError("Failed to fetch");
  return new Response(body || null, { status: Number(status) });
};
vm.runInNewContext(fs.readFileSync(swPath, "utf8"), { self, caches, fetch, Response, URL, console });
let answer;
handlers.fetch({ request: { method: "GET", mode: "navigate", url: "https://buddy.test/?tab=agents" },
                 respondWith: (p) => { answer = p; } });
answer.then(async (r) => console.log(JSON.stringify({ status: r.status, body: await r.text() })));
"""


@pytest.mark.parametrize("status,body,cached,want", [
    ("502", "", "<app shell>", (200, "<app shell>")),  # Tailscale up, Buddy not running
    ("503", "", "<app shell>", (200, "<app shell>")),
    ("504", "", "<app shell>", (200, "<app shell>")),
    ("network", "", "<app shell>", (200, "<app shell>")),
    ("502", "", "", (502, "")),  # nothing saved yet: the error as it is
    ("200", "<new app>", "<app shell>", (200, "<new app>")),
    ("404", "missing", "<app shell>", (404, "missing")),
])
def test_service_worker_opens_the_saved_app_when_buddy_is_down(tmp_path, status, body, cached, want):
    import shutil
    import subprocess

    node = shutil.which("node")
    if not node:
        pytest.skip("Node isn't installed")
    sw = config.REPO_DIR / "apps" / "island" / "public" / "sw.js"
    harness = tmp_path / "harness.js"
    harness.write_text(_SW_HARNESS, encoding="utf-8")
    out = subprocess.run([node, str(harness), str(sw), status, body, cached], capture_output=True, text=True,
                         timeout=30)
    assert out.returncode == 0, out.stderr
    got = json.loads(out.stdout)
    assert (got["status"], got["body"]) == want


# ---------------- review fixes (1 Dec 2026): a right PIN the laptop turned down ----------------

def _wait_leaked(timeout: float = 3.0) -> None:
    end = time.time() + timeout
    while time.time() < end and not phone_auth.limiter.state()["leaked"]:
        time.sleep(0.01)
    assert phone_auth.limiter.state()["leaked"]


def test_a_denied_right_pin_pauses_sign_in_until_the_laptop_lets_one_in():
    """Someone with the PIN could otherwise raise one laptop card after another (from address after address),
    each a chance of a wrong Allow: a right PIN is never counted as a miss."""
    phone_auth.set_password("4821")
    with client(xff="203.0.113.1") as c:
        assert c.post("/api/login", json={"password": "4821"}).status_code == 200
        answer_on_laptop(c, "deny")
    _wait_leaked()
    cards_before = len(confirm._info)
    for i in range(2, 12):
        with client(xff=f"203.0.113.{i}") as c:
            r = c.post("/api/login", json={"password": "4821"})
            assert r.status_code == 429 and "didn't allow" in r.json()["error"]
    assert len(confirm._info) == cards_before and phone_auth.pending_count() == 0
    # The address that was turned down is locked on its own too.
    assert phone_auth.limiter.ips[phone_auth.ip_key("203.0.113.1")].locked_until > time.time() + 3600
    # The owner, at the laptop: Settings > Phone > Let a Phone Sign In.
    phone_auth.limiter.open()
    assert not phone_auth.limiter.state()["leaked"]
    with client(xff="198.51.100.5") as c:
        assert c.post("/api/login", json={"password": "4821"}).status_code == 200


def test_an_unanswered_card_for_a_right_pin_pauses_sign_in_too(monkeypatch):
    monkeypatch.setattr(phone_auth, "APPROVE_SECONDS", 0.2)
    phone_auth.set_password(PASSWORD)
    with client(xff="203.0.113.7") as c:
        assert c.post("/api/login", json={"password": PASSWORD}).status_code == 200
        _wait_leaked()  # the card times out while the gateway runs
    with client(xff="203.0.113.8") as c:
        assert c.post("/api/login", json={"password": PASSWORD}).status_code == 429


def test_one_waiting_sign_in_per_address():
    phone_auth.set_password(PASSWORD)
    with client(xff="203.0.113.20") as c:
        assert c.post("/api/login", json={"password": PASSWORD}).status_code == 200
        c.cookies.clear()
        r = c.post("/api/login", json={"password": PASSWORD})
        assert r.status_code == 429 and "already waiting" in r.json()["error"]
    assert phone_auth.pending_count() == 1


def test_strangers_waiting_cannot_keep_the_owners_phone_out():
    """Two sign-ins from strangers wait on the laptop; the owner's own phone still gets its card, which says
    others are asking too."""
    phone_auth.set_password(PASSWORD)
    for ip in ("203.0.113.31", "203.0.113.32"):
        with client(xff=ip) as c:
            assert c.post("/api/login", json={"password": PASSWORD}).status_code == 200
    with client(xff="100.64.0.9") as c:
        r = c.post("/api/login", json={"password": PASSWORD})
        assert r.status_code == 200 and r.json()["state"] == "pending"
        end = time.time() + 3
        while time.time() < end and len([i for i in confirm._info.values() if i.get("laptop_only")]) < 3:
            time.sleep(0.01)
        details = [i["detail"] for i in confirm._info.values() if i.get("laptop_only")]
        assert any("2 other phones are asking at the same time" in d for d in details)


# ---------------- chats and research from the phone (api._chat_msg) ----------------

def test_the_phone_chats_as_the_phone_and_never_sees_laptop_paths(monkeypatch):
    from buddy.router import router as router_mod

    seen = []

    async def handle(text, source="notch", conv=None, mode=None, started=None):
        seen.append((text, source, conv, mode))
        started.set_result((41, "c-phone-1"))
        return "ok"

    monkeypatch.setattr(router_mod.router, "handle", handle)
    u = db.msg_add("c-phone-2", "user", "research tea", source="phone")
    db.msg_add("c-phone-2", "assistant", "# Tea", "chatgpt", reply_to=u, kind="research",
               meta={"id": "j1", "title": "Tea", "file": "2026-12-01 tea.md",
                     "path": r"C:\Users\someone\Documents\Atlas Research\2026-12-01 tea.md"})

    def ask(s, i, t, p):
        s.send_json({"id": i, "type": t, "payload": p})
        while True:
            m = s.receive_json()
            if m["type"] == "reply" and m["id"] == i:
                return m["payload"]

    with client() as c:
        token = sign_in(c)
        with ws(c, token) as s:
            s.receive_json()
            assert ask(s, "a", "chat.send", {"text": "hello", "mode": "research"}) == {"rid": 41, "conv": "c-phone-1"}
            listed = ask(s, "b", "chat.conversations", {})
            assert "c-phone-2" in [i["conv"] for i in listed["items"]]
            page = ask(s, "c", "chat.messages", {"conv": "c-phone-2"})
            assert page["items"][1]["research"] == {"id": "j1", "title": "Tea", "file": "2026-12-01 tea.md"}
            assert "Documents" not in json.dumps(page)
            assert ask(s, "d", "research.stop", {"id": "nope"}) == {"ok": False}
            for t in ("chat.rename", "chat.delete", "research.open"):
                assert ask(s, t, t, {"conv": "c-phone-2", "id": "j1", "title": "x"}).get("error"), t
    assert seen == [("hello", "phone", "new", "research")]


def test_research_events_reach_the_phone_without_paths():
    done = gateway.phone_event({"type": "research.done", "payload": {
        "id": "j1", "title": "Tea", "path": r"C:\Users\someone\x.md", "file": "x.md", "sources": [],
        "message": {"id": 3, "research": {"id": "j1", "path": r"C:\Users\someone\x.md", "file": "x.md"}}}})
    assert done["payload"]["path"] == "" and "path" not in done["payload"]["message"]["research"]
    for t in ("research.started", "research.progress", "research.failed", "chat.changed"):
        assert gateway.phone_event({"type": t, "payload": {"id": "j1"}}) is not None, t
    assert gateway.phone_event({"type": "ui.open", "payload": {"window": "chat"}}) is None


def test_voice_words_only_for_the_chat(monkeypatch):
    """?only=text gives the phone's Atlas tab the words of a recording without acting on them: the tab sends them
    into the open chat itself (chat.send), so the request lands in that conversation."""
    import numpy as np

    from buddy import api
    from buddy.voice import stt

    monkeypatch.setattr(api, "decode_audio", lambda raw: np.ones(1600, dtype=np.float32))

    async def fake_transcribe(samples):
        return "  open youtube  ", "en"

    acted = []

    async def no_router(*a, **k):
        acted.append((a, k))
        return "done"

    monkeypatch.setattr(stt, "transcribe", fake_transcribe)
    monkeypatch.setattr(api.router, "handle", no_router)
    with client() as c:
        sign_in(c)
        r = c.post("/api/voice?only=text", content=b"fake recording", headers={"content-type": "audio/webm"})
        assert r.status_code == 200
        assert r.json() == {"text": "open youtube"}
        assert acted == []
        # An empty recording is no words, not an error.
        monkeypatch.setattr(api, "decode_audio", lambda raw: np.zeros(0, dtype=np.float32))
        assert c.post("/api/voice?only=text", content=b"x").json() == {"text": ""}


def test_voice_words_only_still_needs_sign_in_and_real_audio():
    with client() as c:
        assert c.post("/api/voice?only=text", content=b"abc").status_code == 401
        sign_in(c)
        assert c.post("/api/voice?only=text", content=b"not audio at all").status_code == 400
