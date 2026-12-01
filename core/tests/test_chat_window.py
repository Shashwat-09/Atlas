"""Atlas Chat, the desktop chat window: Read aloud (voice.say_text), and the pieces that wire the window up
(the page, the shell's open_chat command and Ctrl+Alt+C, the notch's ways in), plus its solid look and contrast."""
import asyncio
import json
import re

from buddy import api, config, gateway
from buddy.voice import tts

ISLAND = config.REPO_DIR / "apps" / "island"
SRC = ISLAND / "src"
LIB_RS = ISLAND / "src-tauri" / "src" / "lib.rs"


def _text(p) -> str:
    return p.read_text(encoding="utf-8")


class FakeSpeaker:
    def __init__(self):
        self.said = []
        self.stops = 0

    def say(self, text, voice=None, max_chars=260):
        self.said.append((text, max_chars))

    def stop(self):
        self.stops += 1


def _voice(monkeypatch):
    speaker = FakeSpeaker()

    class Voice:
        pass

    Voice.speaker = speaker
    monkeypatch.setitem(api.STATE, "voice", Voice)
    return speaker


def _say(payload, trust="core"):
    return asyncio.run(api._handle_client_msg(None, {"type": "voice.say_text", "payload": payload}, "chat", trust=trust))


def test_read_aloud_says_the_whole_answer_on_the_laptop(monkeypatch):
    monkeypatch.delenv("BUDDY_NO_SOUND", raising=False)
    speaker = _voice(monkeypatch)
    long = "First sentence here. " * 40
    assert _say({"text": long}) == {"ok": True}
    assert speaker.stops == 1  # whatever Atlas was saying stops first
    text, most = speaker.said[0]
    assert most == api.SAY_TEXT_MAX and text == " ".join(long.split())
    # Not cut to the first sentence or two like a spoken answer.
    assert len(tts.speakable(text, most)) > 600 > len(tts.speakable(text))


def test_read_aloud_is_quiet_where_sound_is_off(monkeypatch):
    monkeypatch.setenv("BUDDY_NO_SOUND", "1")
    speaker = _voice(monkeypatch)
    out = _say({"text": "Hello there."})
    assert out["ok"] is False and "Sound is off" in out["error"]
    assert speaker.said == [] and speaker.stops == 0


def test_read_aloud_is_laptop_only_and_needs_text(monkeypatch):
    monkeypatch.delenv("BUDDY_NO_SOUND", raising=False)
    speaker = _voice(monkeypatch)
    assert "laptop only" in _say({"text": "Hi."}, trust="phone")["error"]
    assert "nothing to read" in _say({"text": "   "})["error"]
    assert speaker.said == []
    # The phone gateway doesn't pass it on at all.
    assert "voice.say_text" not in gateway.PHONE_MESSAGES
    monkeypatch.setitem(api.STATE, "voice", None)
    assert "isn't running" in _say({"text": "Hi."})["error"]


def test_the_chat_page_is_built_and_opened_by_the_shell():
    assert (ISLAND / "chat.html").is_file()
    assert "src/chat/main.tsx" in _text(ISLAND / "chat.html")
    assert re.search(r'chat: resolve\(__dirname, "chat\.html"\)', _text(ISLAND / "vite.config.ts"))
    cap = json.loads(_text(ISLAND / "src-tauri" / "capabilities" / "chat.json"))
    assert cap["windows"] == ["chat"] and "core:default" in cap["permissions"]
    lib = _text(LIB_RS)
    assert re.search(r"async fn open_chat\(app: AppHandle, conv: Option<String>", lib)
    assert re.search(r'open_window\(app, CHAT_LABEL, "chat\.html", "Atlas Chat", CHAT_SIZE, CHAT_MIN\)', lib)
    assert "const CHAT_SIZE: (f64, f64) = (1000.0, 720.0);" in lib
    assert "const CHAT_MIN: (f64, f64) = (560.0, 480.0);" in lib
    handler = re.search(r"generate_handler!\[(.*?)\]", lib, re.S).group(1)
    assert "open_chat" in handler and "chat_take_pending" in handler
    # Ctrl+Alt+C opens it, and can't be taken as the listen key; the tray has "Open chat".
    assert "Code::KeyC => \"open_chat\"" in lib
    assert re.search(r"fn reserved\(.*?Code::KeyC", lib, re.S)
    assert '"Open chat"' in lib and '"chat" => spawn_open_chat(app)' in lib
    # The page asks the core over its own connection.
    assert "client=chat" in _text(SRC / "chat" / "main.tsx")


def test_the_notch_opens_the_chat_and_keeps_chat_requests_quiet():
    island = _text(SRC / "island" / "Island.tsx")
    assert 'e.type === "ui.open" && e.payload?.window === "chat"' in island
    assert 'id === "open_chat"' in island and '"research.open"' in island
    assert "Continue in chat" in island
    panels = _text(SRC / "island" / "Panels.tsx")
    assert 'invoke("open_chat"' in panels and 'aria-label="Open chat"' in panels
    assert '}, true, ["chat"]);' in _text(SRC / "island" / "main.tsx")
    core_ts = _text(SRC / "lib" / "core.ts")
    assert "this.quiet.includes(p.source)" in core_ts


CHAT_UI = [*(SRC / "chat").glob("*.tsx"), *(SRC / "lib" / "chat").glob("*.ts*"),
           SRC / "styles" / "chat.css", SRC / "styles" / "chat-thread.css"]


def test_the_chat_window_is_solid():
    assert len(CHAT_UI) >= 7
    for p in CHAT_UI:
        t = _text(p)
        assert "backdrop-filter" not in t, f"{p.name} blurs what is behind it"
        assert not re.search(r"\bblur\(\d", t), f"{p.name} blurs content"
        assert "Liquid Glass" not in t


def test_answers_are_never_parsed_as_html():
    for p in [*(SRC / "chat").glob("*.tsx"), *(SRC / "lib" / "chat").glob("*.tsx")]:
        t = _text(p)
        assert "dangerouslySetInnerHTML" not in t and "innerHTML" not in t.replace("no innerHTML", ""), p.name
        assert "href=" not in t, f"{p.name}: links open through the core, never a plain href"


def _lum(h: str) -> float:
    def ch(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(h[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _contrast(a: str, b: str) -> float:
    x, y = sorted((_lum(a), _lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


def test_chat_text_meets_wcag_aa_in_light_and_dark():
    css = _text(SRC / "styles" / "chat.css")
    dark = re.search(r"\nbody\.chat-body \{(.*?)\n\}", css, re.S).group(1)
    light = re.search(r"prefers-color-scheme: light\) \{\s*body\.chat-body \{(.*?)\n  \}", css, re.S).group(1)
    for block in (dark, light):
        tok = dict(re.findall(r"--([a-z0-9-]+): (#[0-9a-f]{6});", block))
        for surface in ("bg", "sidebar", "surface", "surface-2"):
            for text in ("text", "text-2"):
                assert _contrast(tok[text], tok[surface]) >= 4.5, f"--{text} on --{surface}"
        for surface in ("bg", "sidebar", "surface"):
            for text in ("accent", "bad", "warn"):
                assert _contrast(tok[text], tok[surface]) >= 4.5, f"--{text} on --{surface}"
        assert _contrast(tok["accent-ink"], tok["accent"]) >= 4.5
        # The Undo toast is the page's text colour with the background colour on it.
        assert _contrast(tok["bg"], tok["text"]) >= 4.5
