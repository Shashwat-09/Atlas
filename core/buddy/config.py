"""Paths, ports and user settings.

Settings live in the SQLite `settings` table once the database is open; DEFAULTS
gives every key a value so the rest of the code never has to guess.
"""

from __future__ import annotations

import os
from pathlib import Path

from . import datadir

HOST = "127.0.0.1"
PORT = int(os.environ.get("BUDDY_PORT", "47600"))
# The phone gateway: the only part of Atlas the phone link (Tailscale Funnel) may reach.
# The core on PORT is never published.
GATEWAY_PORT = int(os.environ.get("BUDDY_GATEWAY_PORT", str(PORT + 10)))

CORE_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = CORE_DIR.parent
MODELS_DIR = Path(os.environ.get("BUDDY_MODELS_DIR", CORE_DIR / "models"))

# The dev copy's data folder under %LOCALAPPDATA% (AtlasDev, datadir.py; it was "Buddy" before the rename, and
# that folder is copied over on the first start). The installed app (Atlas) has its own folder and port
# (INSTALLED_DATA_FOLDER "AtlasData" and 47620 in apps/island/src-tauri/src/install.rs) and always passes
# BUDDY_DATA_DIR and BUDDY_PORT, so the two never share a database or a core on one PC. File and variable names
# (buddy.db, buddy.log, BUDDY_*) stay as they were, so nothing set up before the rename breaks.
DATA_FOLDER = datadir.FOLDER
LEGACY_DATA_FOLDER = datadir.LEGACY_FOLDER


def use_data_dir(path: Path) -> None:
    """Point every data path at `path` (at import, and by __main__ when moving the old folder failed)."""
    global DATA_DIR, DB_PATH, TOKEN_PATH, CLIP_IMG_DIR, CAPTURE_DIR, LOG_PATH
    DATA_DIR = Path(path)
    DB_PATH = DATA_DIR / "buddy.db"
    TOKEN_PATH = DATA_DIR / "token"
    CLIP_IMG_DIR = DATA_DIR / "clipboard"
    CAPTURE_DIR = DATA_DIR / "captures"
    LOG_PATH = DATA_DIR / "buddy.log"


# The folder this process should end up in. Until the core has moved the old Buddy folder there, everything
# (a command-line helper, the old core still running) keeps using the old folder: only the core's start moves it,
# so nothing written meanwhile is left behind in a copy made too early.
TARGET_DATA_DIR = datadir.resolve()
use_data_dir(datadir.legacy_dir() if datadir.needs_move(TARGET_DATA_DIR) else TARGET_DATA_DIR)


def claim_port(host: str, port: int, wait: float = 10.0):
    """Bind the core's listening socket, before anything else happens at start (above all move_legacy_data).
    While another core holds the port (an older one still running, still writing to the old folder) this raises
    OSError: copying the data then would leave out everything that core writes afterwards, and the copy would
    count as done. Tries again for `wait` seconds, for a restart where the old core is just stopping.
    The socket is handed to uvicorn (main), so nothing can take the port in between."""
    import socket
    import time

    deadline = time.monotonic() + wait
    while True:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                # Windows: without it a second socket could bind the same port alongside the first.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((host, port))
            sock.listen(128)
            sock.set_inheritable(False)
            return sock
        except OSError:
            sock.close()
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.5)


def move_legacy_data() -> str | None:
    """The core's start, on the first start after the rename: copy %LOCALAPPDATA%\\Buddy into the new folder before
    anything opens the database (datadir.move), then use it. Returns what happened, or None when there was nothing
    to do. If the copy fails, the core keeps using the old folder this time and tries again next start."""
    if not datadir.needs_move(TARGET_DATA_DIR):
        return None
    try:
        note = datadir.move(TARGET_DATA_DIR)
    except Exception as e:  # noqa: BLE001
        use_data_dir(datadir.legacy_dir())
        return f"couldn't move the data to the Atlas folder ({e}); using {DATA_DIR} for now"
    use_data_dir(TARGET_DATA_DIR)
    return note

# Built phone web app (apps/island builds it into this folder).
PHONE_DIST = REPO_DIR / "apps" / "island" / "dist"

DEFAULTS: dict[str, object] = {
    # Voice
    "voice.enabled": True,
    "voice.wake_phrases": ["HEY ATLAS"],
    # "Atlas" alone wakes it too (the key keeps its old name). voice/wake.py migrate_settings moved saved settings.
    "voice.single_word_buddy": True,
    # 0.15: catches quiet, distant speech; the transcript check filters false triggers.
    "voice.wake_threshold": 0.15,
    "voice.follow_up_seconds": 8,
    "voice.speak_replies": True,
    "voice.stt_provider": "auto",  # auto | groq | local
    "voice.local_stt_model": "large-v3-turbo",  # best on the GPU; falls back to "small"
    "voice.translate_to_english": False,
    # "hinglish": English and Hindi mixed, written in Roman letters (fast, good with Indian names).
    # "auto": Whisper guesses the language of every command.
    "voice.language": "hinglish",
    # Names the user taught Atlas ("my name is ...", "it's spelled ..."): speech to text listens for them.
    "voice.names": [],
    "voice.input_device": None,
    # Press once to start listening (as after "Hey Atlas"), again to send. The notch registers it.
    "voice.listen_shortcut": "Ctrl+Alt+Space",
    # --- Natural voice and talking over Atlas (voice/tts.py, voice/bargein.py) ---
    "voice.tts_engine": "natural",     # natural (Kokoro, once downloaded; else Windows) | windows
    "voice.tts_voice": "hf_alpha",     # the English voice (tts.ENGLISH_VOICES); Atlas is a woman, Indian voice
    "voice.tts_hindi_voice": "hf_alpha",  # for Hindi and Hinglish replies (tts.HINDI_VOICES)
    "voice.tts_speed": 1.0,
    "voice.barge_in": True,            # talking over Atlas stops it and starts listening
    # --- end natural voice ---
    # Brains
    # Free AI: an empty list means the catalog order (core/buddy/router/llm.py). Each provider's
    # model ("llm.<id>_model") is chosen when its key is saved; None means its first preferred one.
    "llm.providers": [],
    "llm.claude_enabled": True,
    "llm.claude_only_when_asked": True,  # Claude only for "ask Claude ..."; everything else uses free AI
    "llm.claude_model": None,  # None = Claude Code's default
    "llm.claude_quick_model": "haiku",  # everyday requests: fast and light on the plan's limits
    # The offline brain: Ollama on this laptop, used last, or first when there is no internet (router/llm.py).
    "llm.local_enabled": True,
    "llm.ollama_local_model": None,  # None: the best model Ollama has
    # The brains (router/kinds.py). Normal requests (chat, questions, search, research): "chatgpt" (the
    # user's ChatGPT plan through Codex, router/chatgpt.py), "antigravity" or "free". Code requests:
    # "antigravity" (router/antigravity.py) or "chatgpt". Each hands on to the others, the free AI last.
    "brain.normal": "chatgpt",
    "brain.code": "antigravity",
    "brain.chatgpt_model": None,  # None: a fast model the account has, else the one in ~/.codex/config.toml
    "brain.chatgpt_effort": "low",  # minimal | low | medium | high | xhigh (when the model has it)
    "brain.chatgpt_path": None,  # None: %LOCALAPPDATA%\Programs\OpenAI\Codex\bin\codex.exe, else codex on PATH
    "brain.antigravity_model": "gemini-3.8-flash",
    "brain.antigravity_effort": "low",  # low | medium | high | xhigh (when the model has levels)
    "brain.antigravity_path": None,  # None: %LOCALAPPDATA%\agy\bin\agy.exe, else agy on PATH
    # Building itself and new projects (agents/builder.py)
    "research.folder": None,  # None: Documents\Atlas Research (research_job.py saves reports there)
    "build.agent": None,  # None: Claude Code if installed, else Antigravity, else Codex
    "build.projects_dir": None,  # asked on first use, then remembered
    "vision.private": False,
    "vision.gemini_model": "gemini-2.5-flash",
    # Sounds in the notch
    "sounds.enabled": True,
    # How the pointer opens the notch: "rest" (it stays still on the notch for notch.hover_delay_ms) or "click"
    # (only a click). Passing over it never opens it (apps/island/src-tauri/src/hover.rs).
    "notch.hover_open": "rest",
    "notch.hover_delay_ms": 450,
    # Memory and routines
    "memory.facts": [],
    # Now and then (at most once a day) the notch asks "Remember this?" about something you said.
    # Uses free AI only, never Claude.
    "memory.suggest": True,
    "routines": {"work mode": ["open vs code", "open chrome", "set volume to 25"]},
    # When routines run on their own, and what happened last time (routines.py).
    "routines.schedule": {},
    "routines.runs": {},
    # Safety
    "confirm.timeout_seconds": 30,
    # Off: typing, key presses and remembering run without a card (tools/input.py lists what still asks).
    "confirm.basic_actions": False,
    # Agents
    "agents.permission_hold_seconds": 60,
    "agents.antigravity_approvals": False,
    # Clipboard
    "clipboard.max_items": 500,
    # Unstarred clips are deleted after this many minutes; starred ones stay.
    "clipboard.keep_minutes": 60,
    "clipboard.max_days": 30,
    # Phone
    "phone.enabled": True,
    # Taps, scrolling and typing from the phone's live screen view (screenshare.py). Off until the
    # owner turns it on in Settings > Phone on the laptop; refused while the laptop is locked.
    "screen.allow_input": False,
    # Aliases spoken name -> app / site
    "aliases": {"my editor": "code", "browser": "chrome"},
}

# What the notch can use for its hover settings (the shell keeps the rest time within the same bounds).
NOTCH_HOVER_OPEN = ("rest", "click")
NOTCH_HOVER_DELAY_MS = (150, 2000)

# Secrets are stored in Windows Credential Manager under this service name.
KEYRING_SERVICE = "Buddy"
SECRET_KEYS = ("groq_api_key", "gemini_api_key", "openrouter_api_key")


def ensure_dirs() -> None:
    for d in (DATA_DIR, CLIP_IMG_DIR, CAPTURE_DIR, MODELS_DIR):
        d.mkdir(parents=True, exist_ok=True)
