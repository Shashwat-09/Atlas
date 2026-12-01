"""The screen, live on the phone (buddy/screenshare.py), mounted in the phone gateway behind the
phone's signed-in session. Fakes only: no real screen is read and no real tap, key or scroll
reaches the desktop."""

import asyncio
import ctypes
import json
import struct
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect

from buddy import api, config, db, gateway, phone_auth, screenshare, security
from buddy.bus import bus
from buddy.screenshare import Pacer, Rect


class Src(screenshare.FakeScreen):
    """A screen whose picture changes on every grab (or never, when `same`)."""
    same: bool = False

    def grab(self, mon):
        self.frames += 1
        shade = 0 if self.same else (self.frames * 37) % 256
        return Image.new("RGB", (mon.width, mon.height), (shade, 40, 90))


@pytest.fixture
def fake(monkeypatch):
    db.connect()
    db.set_setting("screen.allow_input", False)
    src = Src()
    state = {"locked": False}
    old = screenshare.configure(source=lambda: src, input=src, locked=lambda: state["locked"])
    src.state = state
    screenshare.hub.viewers.clear()
    db.x("DELETE FROM phone_devices")
    db.set_setting("phone.link_host", None)
    yield src
    screenshare.LAYER = old
    screenshare.hub.viewers.clear()
    db.x("DELETE FROM phone_devices")


GW = config.GATEWAY_PORT
BASE = f"https://127.0.0.1:{GW}"
STREAM = f"wss://127.0.0.1:{GW}/api/screen/stream"


def signed_in_phone(name: str = "Owner's iPhone") -> tuple[int, str]:
    """A phone that signed in and was approved on the laptop: (device id, session cookie)."""
    device_id, token = phone_auth.start_pending(name, "100.64.0.7")
    phone_auth.settle(device_id, True)
    return device_id, token


def gw(token: str | None = None) -> TestClient:
    """The phone gateway, as a signed-in phone (or with the given cookie; "" for none)."""
    c = TestClient(gateway.app, base_url=BASE)
    c.phone_token = signed_in_phone()[1] if token is None else token
    return c


def cookie(token: str | None) -> dict[str, str]:
    return {"cookie": f"{phone_auth.COOKIE}={token}"} if token else {}


def header(b: bytes):
    seq, w, h, fmt = struct.unpack(">IHHB", b[:9])
    return seq, w, h, fmt, b[9:]


def open_stream(client, token=None, origin=BASE):
    tok = client.phone_token if token is None else token
    headers = cookie(tok) | ({"origin": origin} if origin else {})
    return client.websocket_connect(STREAM, headers=headers)


def next_json(ws):
    """The next text message (pictures in between are skipped)."""
    while True:
        m = ws.receive()
        if m.get("text"):
            return json.loads(m["text"])


def next_picture(ws):
    while True:
        m = ws.receive()
        if m.get("bytes"):
            return header(m["bytes"])


# ------------------------------------------------------------ login

def test_status_needs_a_signed_in_phone(fake):
    c = gw("")
    assert c.get("/api/screen/status").status_code == 401
    assert c.get("/api/screen/status", headers=cookie("nope")).status_code == 401
    # The core's key means nothing here: only the phone's own session opens the screen.
    assert c.get(f"/api/screen/status?token={security.TOKEN}").status_code == 401
    assert c.get("/api/screen/status", headers={"X-Buddy-Token": security.TOKEN}).status_code == 401
    # A phone still waiting for its OK on the laptop isn't signed in yet.
    _, pending = phone_auth.start_pending("New phone", "100.64.0.9")
    assert c.get("/api/screen/status", headers=cookie(pending)).status_code == 401
    r = c.get("/api/screen/status", headers=cookie(signed_in_phone()[1]))
    assert r.status_code == 200
    body = r.json()
    assert body["allow_input"] is False and body["locked"] is False and body["viewers"] == 0
    assert [m["width"] for m in body["monitors"]] == [1920, 1280]
    assert body["monitor"] == 0 and body["monitors"][0]["primary"] is True


def test_stream_refuses_without_a_session_or_from_another_site(fake):
    c = gw()
    _, pending = phone_auth.start_pending("New phone", "100.64.0.9")
    for token, origin in (("", BASE), ("nope", BASE), (pending, BASE), (security.TOKEN, BASE),
                          (c.phone_token, "https://evil.example"), (c.phone_token, None)):
        with pytest.raises(WebSocketDisconnect) as e:
            with open_stream(c, token, origin) as ws:
                ws.receive_json()
        assert e.value.code == 4401, (token, origin)
    assert fake.frames == 0 and not screenshare.hub.viewers


def test_the_core_itself_does_not_serve_the_screen(fake):
    """Only the phone gateway mounts the stream; the core's port has no screen routes at all."""
    c = TestClient(api.app)
    assert c.get("/api/screen/status", headers={"X-Buddy-Token": security.TOKEN}).status_code == 404
    with pytest.raises(WebSocketDisconnect):
        with c.websocket_connect(f"/api/screen/stream?token={security.TOKEN}") as ws:
            ws.receive_json()
    assert fake.frames == 0 and not screenshare.hub.viewers


def test_the_viewer_is_named_after_the_signed_in_phone(fake):
    c = gw()
    with open_stream(c) as ws:
        assert ws.receive_json()["type"] == "hello"
        assert screenshare.hub.state()["who"] == ["Owner's iPhone"]


def test_signing_the_phone_out_ends_its_stream(fake):
    device_id, token = signed_in_phone()
    c = gw(token)
    with open_stream(c) as ws:
        ws.receive_json()
        phone_auth.revoke(device_id)  # Settings > Phone > Sign Out
        for _ in range(200):
            m = ws.receive()
            if m["type"] == "websocket.close":
                break
            if m.get("bytes"):
                ws.send_json({"type": "ack", "seq": header(m["bytes"])[0]})
        assert m["type"] == "websocket.close" and m["code"] == 4401
    assert screenshare.hub.viewers == {}


def test_router_mounts_behind_another_login(fake):
    """The phone gateway mounts the same routes behind its own session check."""
    async def gateway_session(conn):
        return "Owner's iPhone" if conn.cookies.get("atlas_session") == "good" else None

    gw = FastAPI()
    gw.include_router(screenshare.make_router(gateway_session), prefix="/g/screen")
    c = TestClient(gw)
    assert c.get("/g/screen/status").status_code == 401
    # The core's own key is not what this mount checks.
    assert c.get(f"/g/screen/status?token={security.TOKEN}").status_code == 401
    with pytest.raises(WebSocketDisconnect) as e:
        with c.websocket_connect("/g/screen/stream") as ws:
            ws.receive_json()
    assert e.value.code == 4401
    c.cookies.set("atlas_session", "good")
    assert c.get("/g/screen/status").status_code == 200
    with c.websocket_connect("/g/screen/stream") as ws:
        assert ws.receive_json()["type"] == "hello"
        assert screenshare.hub.state()["who"] == ["Owner's iPhone"]


def test_a_failing_login_check_refuses():
    def broken(conn):
        raise RuntimeError("session store down")

    c = TestClient(FastAPI())
    c.app.include_router(screenshare.make_router(broken), prefix="/s")
    assert c.get("/s/status").status_code == 401


# ------------------------------------------------------------ the picture

def test_stream_sends_a_small_jpeg_of_the_main_monitor(fake):
    c = gw()
    with open_stream(c) as ws:
        hello = ws.receive_json()
        assert hello["type"] == "hello" and hello["monitor"] == 0 and hello["allow_input"] is False
        seq, w, h, fmt, data = header(ws.receive_bytes())
        assert (seq, w, h, fmt) == (1, 720, 405, 0)
        assert data[:3] == b"\xff\xd8\xff"  # JPEG
        ws.send_json({"type": "ack", "seq": seq})
        seq2, *_ = header(ws.receive_bytes())
        assert seq2 == 2


def test_no_more_than_two_pictures_wait_for_the_phone(fake):
    c = gw()
    with open_stream(c) as ws:
        ws.receive_json()
        ws.receive_bytes()
        ws.receive_bytes()
        time.sleep(0.8)  # the server may not grab a third until the phone acks one
        assert fake.frames == 2
        ws.send_json({"type": "ack", "seq": 2})  # also settles 1
        assert next_picture(ws)[0] == 3  # (a late ack also lowers the level: a "state" may come first)


def test_an_unchanged_screen_is_not_sent_again(fake):
    fake.same = True
    c = gw()
    with open_stream(c) as ws:
        ws.receive_json()
        seq, *_ = header(ws.receive_bytes())
        ws.send_json({"type": "ack", "seq": seq})
        time.sleep(0.8)
        assert fake.frames >= 3  # it kept looking
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}  # and nothing but the answer to the ping came


def test_second_monitor_and_bigger_pictures(fake):
    c = gw()
    with open_stream(c) as ws:
        ws.receive_json()
        header(ws.receive_bytes())
        ws.send_json({"type": "monitor", "index": 1})
        lay = next_json(ws)
        assert lay["type"] == "layout" and lay["monitor"] == 1 and lay["monitors"][1]["left"] == -1280
        ws.send_json({"type": "config", "width": 4000, "format": "webp"})
        ws.send_json({"type": "ack", "seq": 2})
        for _ in range(4):
            seq, w, h, fmt, data = next_picture(ws)
            ws.send_json({"type": "ack", "seq": seq})
            if w == 1280:
                break
        assert (w, h, fmt) == (1280, 1024, 1)  # never wider than the monitor itself
        assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"


def test_zoomed_in_the_phone_gets_the_monitors_full_width(fake):
    # Zoomed in on a big screen, the phone asks for as many pixels as it shows: up to the monitor's own
    # width (1920 here), not a fixed 1280 or 1600 that leaves small text blurry.
    c = gw()
    with open_stream(c) as ws:
        ws.receive_json()
        header(ws.receive_bytes())
        ws.send_json({"type": "config", "width": 3840})
        ws.send_json({"type": "ack", "seq": 1})
        for _ in range(4):
            seq, w, h, fmt, data = next_picture(ws)
            ws.send_json({"type": "ack", "seq": seq})
            if w == 1920:
                break
        assert (w, h) == (1920, 1080)
    assert screenshare.MAX_WIDTH >= 2560


def test_no_picture_while_the_laptop_is_locked(fake):
    fake.state["locked"] = True
    c = gw()
    with open_stream(c) as ws:
        assert ws.receive_json()["locked"] is True
        time.sleep(0.5)
        assert fake.frames == 0
        fake.state["locked"] = False
        st = next_json(ws)
        assert st["type"] == "state" and st["locked"] is False
        assert next_picture(ws)[0] == 1


# ------------------------------------------------------------ input

def tap(ws, **kw):
    ws.send_json({"type": "input", "id": "t1", **kw})
    while True:
        msg = next_json(ws)
        if msg["type"] == "input.result":
            return msg


def test_input_is_refused_while_the_switch_is_off(fake):
    c = gw()
    with open_stream(c) as ws:
        ws.receive_json()
        res = tap(ws, action="tap", x=0.5, y=0.5)
        assert res == {"type": "input.result", "id": "t1", "ok": False, "error": screenshare.REFUSE_OFF}
        assert tap(ws, action="key", key="enter")["ok"] is False
        assert tap(ws, action="text", text="hi")["ok"] is False
    assert fake.log == []


def test_input_is_refused_while_the_laptop_is_locked(fake):
    db.set_setting("screen.allow_input", True)
    fake.state["locked"] = True
    c = gw()
    with open_stream(c) as ws:
        ws.receive_json()
        res = tap(ws, action="tap", x=0.5, y=0.5)
        assert res["ok"] is False and res["error"] == screenshare.REFUSE_LOCKED
    assert fake.log == []


def test_taps_land_on_the_real_screen_point(fake):
    db.set_setting("screen.allow_input", True)
    c = gw()
    with open_stream(c) as ws:
        ws.receive_json()
        assert tap(ws, action="tap", x=0.5, y=0.5)["ok"] is True
        assert tap(ws, action="double_tap", x=0, y=0)["ok"] is True
        assert tap(ws, action="long_press", x=1, y=1)["ok"] is True
        ws.send_json({"type": "monitor", "index": 1})
        assert tap(ws, action="tap", x=0.25, y=0.5)["ok"] is True
        assert tap(ws, action="scroll", x=0.5, y=0.5, dy=-2)["ok"] is True
        assert tap(ws, action="text", text="namaste 🙏")["ok"] is True
        assert tap(ws, action="key", key="win")["ok"] is True
        assert tap(ws, action="key", key="alt+f4")["ok"] is False
    # The desktop spans x -1280..1919 and y 0..1079 (the second monitor sits 56 px lower, 1024 tall).
    clicks = [(e["action"], e["x"], e["y"]) for e in fake.log if "x" in e]
    assert clicks == [("tap", 960, 540), ("double_tap", 0, 0), ("long_press", 1919, 1079),
                      ("tap", -960, 568), ("scroll", -640, 568)]
    assert fake.log[0]["ax"] == round((960 + 1280) * 65535 / 3199)
    assert {"action": "text", "text": "namaste 🙏"} in fake.log and {"action": "key", "key": "win"} in fake.log
    assert screenshare.hub.viewers == {}


def test_bad_input_is_refused(fake):
    db.set_setting("screen.allow_input", True)
    mon, desk = Rect(0, 0, 100, 100), Rect(0, 0, 100, 100)
    for msg in ({"action": "tap", "x": 2, "y": 0.5}, {"action": "tap", "x": "nan", "y": 0.5},
                {"action": "tap"}, {"action": "key", "key": "ctrl+alt+del"}, {"action": "launch"},
                {"action": "text", "text": "x" * 501}, {"action": "scroll", "dy": "inf"}):
        with pytest.raises(screenshare.InputRefused):
            screenshare.run_input(msg, mon, desk, fake)
    assert fake.log == []
    screenshare.run_input({"action": "scroll", "x": 0.5, "y": 0.5, "dy": 999}, mon, desk, fake)
    assert fake.log[-1]["dy"] == 15.0  # one scroll can't run away


# ------------------------------------------------------------ geometry (multi-monitor, scaling)

def test_frame_points_map_to_monitor_pixels():
    left = Rect(-2560, -200, 2560, 1440)  # a 4K-ish monitor at 150 % sits left of and above the main one
    assert screenshare.frame_to_screen(0, 0, left) == (-2560, -200)
    assert screenshare.frame_to_screen(1, 1, left) == (-1, 1239)
    assert screenshare.frame_to_screen(0.5, 0.25, left) == (-1280, 160)
    assert screenshare.frame_to_screen(1.005, -0.005, left) == (-1, -200)  # a finger just off the edge
    for bad in ((1.2, 0.5), (0.5, -0.5), (float("inf"), 0), (None, 0)):
        with pytest.raises(screenshare.InputRefused):
            screenshare.frame_to_screen(*bad, left)


def test_screen_pixels_map_to_sendinput_coordinates():
    desk = screenshare.bounding([Rect(0, 0, 1920, 1080), Rect(-2560, -200, 2560, 1440)])
    assert desk == Rect(-2560, -200, 4480, 1440)
    assert screenshare.screen_to_absolute(-2560, -200, desk) == (0, 0)
    assert screenshare.screen_to_absolute(1919, 1239, desk) == (65535, 65535)
    ax, ay = screenshare.screen_to_absolute(0, 0, desk)
    assert ax == round(2560 * 65535 / 4479) and ay == round(200 * 65535 / 1439)


def test_picture_size_and_main_monitor():
    assert screenshare.frame_size(Rect(0, 0, 2880, 1800), 720) == (720, 450)  # real pixels, any scaling
    assert screenshare.frame_size(Rect(0, 0, 640, 480), 720) == (640, 480)
    assert screenshare.primary_index([Rect(-1280, 0, 1280, 1024), Rect(0, 0, 1920, 1080)]) == 1
    desc = screenshare.describe([Rect(-1280, 0, 1280, 1024), Rect(0, 0, 1920, 1080)])
    assert desc[1]["primary"] and desc[1]["label"] == "Screen 2 (main)"


def test_sendinput_structure_matches_windows():
    assert ctypes.sizeof(screenshare._INPUT) == (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28)


# ------------------------------------------------------------ pacing

def test_pacer_waits_for_acks_and_spaces_pictures():
    p = Pacer(0.0)
    assert p.wait(0.0) == 0
    s1 = p.sent(0.0)
    assert p.wait(0.0) == pytest.approx(p.interval)
    s2 = p.sent(p.interval)
    assert p.wait(10.0) is None  # two on their way: wait for the phone
    p.acked(s1, 0.25)
    assert p.wait(10.0) == 0
    p.acked(s2, 0.3)
    assert p.inflight == {}


def test_pacer_climbs_when_the_phone_keeps_up():
    p, now = Pacer(0.0), 0.0
    for _ in range(400):
        seq = p.sent(now)
        p.acked(seq, now + 0.02)  # 20 ms to arrive and show
        now += p.interval
    assert (p.fps, p.quality) == screenshare.LEVELS[0] == (8, 75)


def test_pacer_drops_when_the_phone_lags():
    p, now = Pacer(0.0), 0.0
    for _ in range(100):
        seq = p.sent(now)
        p.acked(seq, now + 1.2)  # a slow phone: over a second per picture
        now += 1.2
    assert (p.fps, p.quality) == screenshare.LEVELS[-1] == (2, 35)
    assert 2 <= p.fps <= 8


def test_pacer_holds_a_steady_level():
    p, now = Pacer(0.0), 0.0
    start = p.level
    for _ in range(100):
        seq = p.sent(now)
        p.acked(seq, now + p.interval)  # exactly as fast as it sends
        now += p.interval
    assert p.level == start


def test_pacer_notices_a_stuck_phone():
    p = Pacer(0.0)
    p.sent(0.0)
    assert not p.stalled(5.0)
    assert p.stalled(screenshare.STALL_SECONDS + 0.1)
    p.acked("junk", 1.0)  # ignored


# ------------------------------------------------------------ viewers, the notch indicator, disconnects

def test_viewing_shows_in_the_notch_and_ends_with_the_phone(fake):
    seen = []

    async def on_event(e):
        if e["type"] == "screen.viewing":
            seen.append(e["payload"]["viewers"])

    sid = bus.subscribe(on_event)
    try:
        c = gw()
        with open_stream(c) as ws:
            ws.receive_json()
            assert screenshare.hub.state()["viewers"] == 1
            assert api.snapshot()["screen"]["viewers"] == 1
        for _ in range(100):
            if not screenshare.hub.viewers and seen and seen[-1] == 0:
                break
            time.sleep(0.02)
        assert screenshare.hub.viewers == {}
        assert seen[:1] == [1] and seen[-1] == 0
    finally:
        bus.unsubscribe(sid)
    rows = [r for r in db.action_recent(5) if r["tool"] == "screen_view"]
    assert rows and rows[0]["result"].startswith("Phone viewed the screen")


def test_a_silent_phone_is_dropped(fake, monkeypatch):
    monkeypatch.setattr(screenshare, "STALE_SECONDS", 0.6)
    c = gw()
    with open_stream(c) as ws:
        ws.receive_json()
        for _ in range(100):
            m = ws.receive()  # never acks or pings
            if m["type"] == "websocket.close":
                break
        assert m["type"] == "websocket.close" and m["code"] == 4408
    assert screenshare.hub.viewers == {}


def test_stop_in_the_notch_cuts_every_viewer(fake):
    class FakeWs:
        closed = None

        async def close(self, code=1000, reason=None):
            self.closed = code

    async def go():
        a, b = FakeWs(), FakeWs()
        await screenshare.hub.join("phone", a)
        await screenshare.hub.join("tablet", b)
        assert screenshare.hub.state()["viewers"] == 2
        res = await api._handle_client_msg(None, {"type": "screen.stop", "payload": {}}, "notch")
        return res, a.closed, b.closed

    res, ca, cb = asyncio.run(go())
    assert res == {"ok": True, "stopped": 2} and ca == cb == 4000
    assert screenshare.hub.viewers == {}


def test_too_many_viewers_are_turned_away(fake, monkeypatch):
    monkeypatch.setattr(screenshare, "MAX_VIEWERS", 1)
    c = gw()
    with open_stream(c) as ws:
        ws.receive_json()
        with pytest.raises(WebSocketDisconnect) as e:
            with open_stream(c) as ws2:
                ws2.receive_json()
        assert e.value.code == 4409


def test_input_switch_is_off_by_default():
    from buddy import config

    assert config.DEFAULTS["screen.allow_input"] is False


def test_the_phone_cannot_turn_on_tapping_itself(fake):
    def set_from(trust, value, client="settings"):
        msg = {"type": "settings.set", "payload": {"key": "screen.allow_input", "value": value}}
        return asyncio.run(api._handle_client_msg(None, msg, client, trust=trust))

    # What counts is the session the message came in on (the gateway's phone session is "phone"),
    # never the label the client gives itself.
    assert "error" in set_from("phone", True)
    assert "error" in set_from("phone", True, client="notch")
    assert "error" in set_from("phone", True, client="settings")
    assert screenshare.input_allowed() is False
    set_from("core", True)  # the laptop's Settings window (/ws with the core's key)
    assert screenshare.input_allowed() is True


def _phone_ws_send(c: TestClient, type_: str, payload: dict) -> dict:
    with c.websocket_connect(f"wss://127.0.0.1:{GW}/api/ws?client=settings",
                             headers=cookie(c.phone_token) | {"origin": BASE}) as ws:
        ws.receive_json()  # hello
        ws.send_json({"type": type_, "id": "s1", "payload": payload})
        while True:
            m = ws.receive_json()
            if m.get("type") == "reply" and m.get("id") == "s1":
                return m["payload"]


def test_a_phone_session_cannot_turn_on_tapping_even_if_the_message_got_through(fake, monkeypatch):
    c = gw()
    msg = {"key": "screen.allow_input", "value": True}
    # The gateway doesn't take settings from the phone at all...
    assert "error" in _phone_ws_send(c, "settings.set", msg)
    assert screenshare.input_allowed() is False
    # ...and were that list ever widened, the phone session itself is still refused (trust="phone"),
    # whatever ?client= the page claims.
    monkeypatch.setattr(gateway, "PHONE_MESSAGES", gateway.PHONE_MESSAGES | {"settings.set"})
    res = _phone_ws_send(c, "settings.set", msg)
    assert "error" in res and "laptop" in res["error"]
    assert screenshare.input_allowed() is False


# ---------------- review fixes (1 Dec 2026): pasting from the phone, and taps after sign-out

@pytest.fixture
def paste(monkeypatch):
    """clipboard.use that records the Ctrl+V it would press, never pressing it."""
    from buddy import clipboard

    keys: list[tuple[int, int]] = []
    monkeypatch.setattr(clipboard, "set_text", lambda t: None)
    monkeypatch.setattr(clipboard.win32api, "keybd_event", lambda vk, sc, fl, ex: keys.append((vk, fl)))
    item = db.clip_add("text", "powershell -c calc\r\n", None, "phone", f"h-paste-{time.time()}")
    return keys, item


def test_the_phone_cannot_paste_on_the_laptop_with_taps_off(fake, paste):
    """Paste presses Ctrl+V in whatever window has focus: from the phone it follows the laptop-only switch."""
    keys, item = paste
    c = gw()
    res = _phone_ws_send(c, "clipboard.use", {"id": item["id"], "paste": True})
    assert res.get("ok") is False and "Tapping from the phone is off" in res["error"] and keys == []
    db.set_setting("screen.allow_input", True)
    fake.state["locked"] = True
    res = _phone_ws_send(c, "clipboard.use", {"id": item["id"], "paste": True})
    assert res.get("ok") is False and "locked" in res["error"] and keys == []


def test_the_phone_can_still_copy_to_the_laptop_and_paste_when_allowed(fake, paste):
    keys, item = paste
    c = gw()
    assert _phone_ws_send(c, "clipboard.use", {"id": item["id"], "paste": False}).get("error") is None
    assert keys == []
    db.set_setting("screen.allow_input", True)
    assert _phone_ws_send(c, "clipboard.use", {"id": item["id"], "paste": True}).get("error") is None
    assert keys  # Ctrl+V, as the owner allowed


def test_a_signed_out_phone_cannot_tap_on(fake):
    """Signed out in Settings > Phone: its next tap is refused and the stream ends, without waiting for the
    sender's once-a-second check."""
    db.set_setting("screen.allow_input", True)
    device_id, token = signed_in_phone()
    c = gw(token)
    ok = 0
    with open_stream(c) as ws:
        assert ws.receive_json()["type"] == "hello"
        time.sleep(1.2)  # the stream's own session check has just run
        assert phone_auth.revoke(device_id)
        for i in range(20):
            ws.send_text(json.dumps({"type": "input", "id": i, "action": "tap", "x": 0.5, "y": 0.5}))
        closed = None
        for _ in range(400):
            m = ws.receive()
            if m["type"] == "websocket.close":
                closed = m["code"]
                break
            if m.get("text"):
                d = json.loads(m["text"])
                if d.get("type") == "input.result" and d.get("ok"):
                    ok += 1
            elif m.get("bytes"):
                ws.send_json({"type": "ack", "seq": header(m["bytes"])[0]})
    assert ok == 0 and [e for e in fake.log if e.get("action") == "tap" or "x" in e] == []
    assert closed == 4401
