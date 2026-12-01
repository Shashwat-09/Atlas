"""The phone app (apps/island/phone.html, src/phone): dark only, the shared chat on the Atlas tab, the keyboard and
safe areas, the notch's tokens mapped onto the phone's, the same approval cards as the notch, faster reconnects,
the installed-app files (manifest, service worker), and only messages the gateway lets through.

These read the sources: the phone's behaviour in a browser is checked with the fake gateway and screenshots.
"""
import json
import re

from buddy import config, gateway

ISLAND = config.REPO_DIR / "apps" / "island"
SRC = ISLAND / "src"
PHONE = SRC / "phone"
CSS = SRC / "styles" / "phone.css"


def _text(p) -> str:
    return p.read_text(encoding="utf-8")


def _phone_tsx() -> str:
    return "\n".join(_text(p) for p in sorted(PHONE.glob("*.tsx")))


def _block(css: str, selector: str) -> str:
    m = re.search(r"\n" + re.escape(selector) + r" \{(.*?)\n\}", css, re.S)
    assert m, f"no {selector} block"
    return m.group(1)


def _sent(text: str) -> set[str]:
    return set(re.findall(r"core\.(?:request|send)(?:<[^()]*?>)?\(\s*\"([\w.]+)\"", text))


# ------------------------------------------------------------------ look

def test_the_phone_is_dark_only():
    css = _text(CSS)
    assert "prefers-color-scheme" not in css, "the phone app is dark only (no light variant)"
    tokens = _block(css, "body.phone-body")
    assert re.search(r"--bg: #000;", tokens)
    assert re.search(r"--bar: #0e0e10;", tokens)
    assert re.search(r"--accent: #8b9cff;", tokens)
    html = _text(ISLAND / "phone.html")
    themes = re.findall(r'<meta name="theme-color" content="([^"]+)"', html)
    assert themes == ["#000000"], themes
    assert '<meta name="color-scheme" content="dark" />' in html
    assert "prefers-color-scheme: light" not in html


def test_the_notch_tokens_do_not_leak_onto_the_phone():
    """Shared parts (chat thread, sources, approval cards) read the notch's token names. On the phone every one of
    them is set from the phone's own palette, with phone-sized text, so nothing renders in the notch's 11-12 px."""
    tokens = _block(_text(CSS), "body.phone-body")
    for name in ("--text", "--text-2", "--text-3", "--accent", "--accent-ink", "--surface", "--surface-2", "--hairline",
                 "--fs-caption", "--fs-small", "--fs-body", "--fs-title", "--chat-row", "--chat-text-size"):
        assert re.search(rf"\n?\s*{re.escape(name)}:", tokens), f"{name} isn't set for the phone"
    # The 44 px rows for sources and chat buttons.
    assert re.search(r"--chat-row: 44px;", tokens)


def test_the_tab_bar_is_opaque_and_hides_while_typing():
    css = _text(CSS)
    assert "background: var(--bar);" in _block(css, ".tabbar")
    assert re.search(r"\.typing \.tabbar \{[^}]*display: none;", css)
    assert "env(safe-area-inset-left)" in css and "env(safe-area-inset-right)" in css
    assert "env(safe-area-inset-top)" in css and "env(safe-area-inset-bottom)" in css
    shell = _text(PHONE / "Phone.tsx")
    assert '"app typing"' in shell and "visualViewport" in _phone_tsx() + _text(PHONE / "viewport.ts")


def test_the_keyboard_resizes_the_page():
    html = _text(ISLAND / "phone.html")
    viewport = re.search(r'<meta name="viewport" content="([^"]+)"', html).group(1)
    assert "interactive-widget=resizes-content" in viewport
    assert "viewport-fit=cover" in viewport
    css = _text(CSS)
    assert "100dvh" in css and "var(--vvh" in css


# ------------------------------------------------------------------ the Atlas tab

def test_the_atlas_tab_is_the_shared_chat():
    tsx = _phone_tsx()
    for name in ("ChatStore", "Thread", "Composer", "EmptyState", "useChat"):
        assert re.search(rf"\b{name}\b", tsx), f"the Atlas tab doesn't use {name}"
    assert 'from "../lib/chat"' in tsx
    assert "<Sources" not in tsx, "sources come from the shared thread (44 px rows), not the notch's list"
    # History and the conversation switcher.
    assert "loadConversations" in tsx and "groupConvs" in tsx and "store.open(" in tsx and "store.newChat()" in tsx
    # No Open file on the phone (reports live on the laptop), and no laptop-only list changes or Read aloud.
    assert "openFile" not in tsx and "readAloud" not in tsx
    for laptop_only in ("chat.rename", "chat.pin", "chat.delete", "chat.restore", "research.open", "source.open",
                        "voice.say_text"):
        assert laptop_only not in tsx


def test_the_mic_sends_its_words_into_the_open_chat():
    tsx = _phone_tsx()
    assert '"/api/voice?only=text"' in tsx
    assert re.search(r"store\.send\(", tsx)


def test_every_message_the_phone_sends_is_allowed_there():
    sources = [*PHONE.glob("*.tsx"), *PHONE.glob("*.ts"), *(SRC / "lib" / "chat").glob("*.ts*"), SRC / "island" / "Cards.tsx"]
    sent = set()
    for p in sources:
        text = _text(p)
        if p.name == "Cards.tsx":
            # Only the two cards the phone shows; the memory suggestion card is the notch's.
            text = text[:text.index("export function SuggestionCard(")]
        sent |= _sent(text)
    # The chat store also renames, pins, deletes and restores chats for the desktop window; the phone never asks it to.
    tsx = _phone_tsx()
    for method in ("rename", "pin", "remove", "restore"):
        assert not re.search(rf"store\.{method}\(", tsx), method
    sent -= {"chat.rename", "chat.pin", "chat.delete", "chat.restore"}
    assert {"chat.send", "chat.conversations", "chat.messages", "agent.permission.answer", "timer.cancel",
            "notes.delete"} <= sent, sent
    assert sent <= gateway.PHONE_MESSAGES, sent - gateway.PHONE_MESSAGES


# ------------------------------------------------------------------ the other tabs

def test_agents_use_the_notch_cards():
    tsx = _phone_tsx()
    assert re.search(r"<PermissionCard\b", tsx), "questions and plans need the notch's card"
    assert re.search(r"<ConfirmCard\b", tsx)
    assert "Answer in Terminal" not in tsx  # the old hand-written card


def test_notes_edit_and_delete_and_timers_cancel():
    tsx = _phone_tsx()
    assert re.search(r'core\.send\("notes\.upsert", \{ id:', tsx), "editing a note keeps its id"
    assert 'core.send("notes.delete"' in tsx
    assert 'core.send("timer.cancel"' in tsx


def test_in_app_notices():
    tsx = _phone_tsx()
    assert "s.notices" in tsx and "dismissNotice" in tsx


def test_reconnect_at_once_when_the_phone_wakes_or_gets_signal():
    core = _text(SRC / "lib" / "core.ts")
    assert re.search(r"\n  kick\(\) \{", core)
    tsx = _phone_tsx()
    assert '"online"' in tsx and '"visibilitychange"' in tsx and "core.kick()" in tsx


def test_sign_in_and_out():
    gate = _text(PHONE / "Gate.tsx")
    assert 'inputMode={pin ? "numeric" : "text"}' in gate, "a PIN gets the number pad"
    # Signing out offline says so instead of an unhandled rejection.
    start = gate.index("const signOut = async")
    body = gate[start:gate.index("\n  };", start)]
    assert "try {" in body and "catch" in body


# ------------------------------------------------------------------ the installed app

def test_manifest_lets_the_phone_rotate():
    manifest = json.loads(_text(ISLAND / "public" / "manifest.webmanifest"))
    assert manifest["orientation"] == "any"
    assert manifest["theme_color"] == "#000000" and manifest["background_color"] == "#000000"


def test_service_worker_cache_is_versioned_and_prunes_old_files():
    sw = _text(ISLAND / "public" / "sw.js")
    assert "buddy-shell-v1" not in sw
    assert re.search(r'const SHELL = "atlas-shell-v\d+";', sw)
    # Old caches go on activate, and old hashed assets go once a newer page is saved.
    assert "caches.delete(k)" in sw
    assert re.search(r"function prune\(", sw) and ".delete(" in sw
