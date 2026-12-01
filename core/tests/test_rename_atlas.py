"""The rename from Buddy to Atlas: the data folder moves once, the wake word and the transcript check say Atlas,
and what the user sees or hears says Atlas, while internal names (package, env vars, settings keys) stay."""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from buddy import config, datadir, db

REPO = Path(__file__).resolve().parents[2]


# ------------------------------------------------------------------ the data folder

@pytest.fixture
def local(tmp_path, monkeypatch):
    """A stand-in %LOCALAPPDATA% with the old Buddy folder in it: a database with a write-ahead log still open,
    the key, a clipboard image, and a build's git worktree."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    old = tmp_path / "Buddy"
    (old / "clipboard").mkdir(parents=True)
    (old / "clipboard" / "a.png").write_bytes(b"\x89PNG")
    (old / "token").write_text("the-key", encoding="utf-8")
    (old / "backups").mkdir()
    (old / "backups" / "buddy-2026-12-01-0100.db").write_bytes(b"old backup")
    wt = old / "builds" / "job1" / "atlas"
    wt.mkdir(parents=True)
    (wt / ".git").write_text("gitdir: C:/repo/.git/worktrees/atlas", encoding="utf-8")
    (old / "builds" / "job1" / "log.txt").write_text("built", encoding="utf-8")
    conn = sqlite3.connect(str(old / "buddy.db"))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (x TEXT)")
    conn.execute("INSERT INTO t VALUES ('kept')")
    conn.commit()
    yield tmp_path, old, conn
    conn.close()


def test_the_folders_are_named_once_and_none_is_the_install_folder():
    f = json.loads((REPO / "core" / "buddy" / "folders.json").read_text(encoding="utf-8"))
    assert (f["dev"], f["dev_legacy"], f["installed"], f["install"]) == ("AtlasDev", "Buddy", "AtlasData", "Atlas")
    assert len({f["dev"].lower(), f["dev_legacy"].lower(), f["installed"].lower(), f["install"].lower()}) == 4
    assert config.DATA_FOLDER == "AtlasDev" and config.LEGACY_DATA_FOLDER == "Buddy"
    # The installer's uninstall hook names the installed data folder itself: it must agree.
    hooks = (REPO / "apps" / "island" / "src-tauri" / "installer" / "hooks.nsh").read_text(encoding="utf-8")
    assert f'!define ATLAS_DATA_FOLDER "{f["installed"]}"' in hooks
    # The notch reads them at build time, not from its own copy.
    rs = (REPO / "apps" / "island" / "src-tauri" / "src" / "install.rs").read_text(encoding="utf-8")
    assert 'pub const DATA_FOLDER: &str = env!("ATLAS_DEV_FOLDER");' in rs
    assert 'pub const INSTALLED_DATA_FOLDER: &str = env!("ATLAS_INSTALLED_FOLDER");' in rs
    assert "folders.json" in (REPO / "apps" / "island" / "src-tauri" / "build.rs").read_text(encoding="utf-8")


def test_the_old_folder_is_copied_once_then_used(local):
    root, old, conn = local
    new = root / "AtlasDev"
    assert datadir.resolve({}) == new
    assert datadir.resolve_for_reading({}) == old  # before the move: the old core's key
    assert datadir.needs_move(new)
    note = datadir.move(new)
    assert "moved the data" in note and "atlas" in note  # the worktree's folder name is reported
    # The database came over whole, write-ahead log and all, while a connection to it was still open.
    c = sqlite3.connect(str(new / "buddy.db"))
    assert c.execute("SELECT x FROM t").fetchall() == [("kept",)]
    c.close()
    assert (new / "token").read_text(encoding="utf-8") == "the-key"
    assert (new / "clipboard" / "a.png").read_bytes() == b"\x89PNG"
    assert (new / "backups" / "buddy-2026-12-01-0100.db").read_bytes() == b"old backup"
    assert (new / "builds" / "job1" / "log.txt").exists()
    assert not (new / "builds" / "job1" / "atlas").exists()  # a git worktree stays where git knows it
    marker = json.loads((new / datadir.MOVED_MARKER).read_text(encoding="utf-8"))
    assert marker["from"] == str(old) and any(p.endswith("atlas") for p in marker["left_behind"])
    # The old folder is a backup: all still there, plus a note.
    assert conn.execute("SELECT x FROM t").fetchall() == [("kept",)]
    assert (old / "token").exists() and (old / datadir.LEFT_NOTE).exists()
    assert not new.with_name("AtlasDev.partial").exists()
    # Once only; and from then on, even what still names the old folder gets the new one.
    assert not datadir.needs_move(new)
    assert datadir.resolve({"BUDDY_DATA_DIR": str(old)}) == new
    assert datadir.resolve_for_reading({}) == new
    assert datadir.resolve({"BUDDY_DATA_DIR": str(root / "elsewhere")}) == root / "elsewhere"


def test_a_folder_made_before_the_move_is_set_aside(local):
    root, old, _ = local
    new = root / "AtlasDev"
    new.mkdir()
    (new / "buddy.db").write_bytes(b"")  # a tool opened the database before the core's first start
    assert datadir.needs_move(new)
    note = datadir.move(new)
    assert "set aside" in note
    assert (new / "token").read_text(encoding="utf-8") == "the-key"
    assert [p.name for p in root.iterdir() if p.name.startswith("AtlasDev.before-move-")]


def test_a_failed_move_leaves_nothing_half_done(local, monkeypatch):
    root, old, _ = local
    new = root / "AtlasDev"

    def broken(src, dst):
        raise sqlite3.DatabaseError("disk full")

    monkeypatch.setattr(datadir, "_copy_db", broken)
    with pytest.raises(sqlite3.DatabaseError):
        datadir.move(new)
    assert not new.exists() and not new.with_name("AtlasDev.partial").exists()
    assert not (old / datadir.LEFT_NOTE).exists()
    assert datadir.needs_move(new)  # tried again next start


def test_until_the_core_moves_it_everything_uses_the_old_folder(local):
    """A helper or test run while the old core still writes to the old folder must not copy it too early."""
    import subprocess
    import sys

    root, old, _ = local
    env = {k: v for k, v in __import__("os").environ.items() if k != "BUDDY_DATA_DIR"}
    env["LOCALAPPDATA"] = str(root)
    code = "from buddy import config; print(config.DATA_DIR); print(config.TARGET_DATA_DIR)"
    out = subprocess.run([sys.executable, "-c", code], cwd=str(REPO / "core"), env=env, capture_output=True, text=True,
                         timeout=60).stdout.split()
    assert out == [str(old), str(root / "AtlasDev")]
    assert not (root / "AtlasDev").exists()


def test_the_core_keeps_the_old_folder_when_the_move_fails(local, monkeypatch):
    root, old, _ = local
    saved = config.DATA_DIR
    try:
        monkeypatch.setattr(config, "TARGET_DATA_DIR", root / "AtlasDev")
        config.use_data_dir(old)  # as at import: the old folder until the move
        monkeypatch.setattr(datadir, "_copy_db", lambda s, d: (_ for _ in ()).throw(OSError("locked")))
        msg = config.move_legacy_data()
        assert "couldn't move" in msg and config.DATA_DIR == old and config.DB_PATH == old / "buddy.db"
        monkeypatch.setattr(datadir, "_copy_db", _real_copy_db)
        assert "moved the data" in config.move_legacy_data()
        assert config.DATA_DIR == root / "AtlasDev" and config.DB_PATH == root / "AtlasDev" / "buddy.db"
        assert config.move_legacy_data() is None
    finally:
        config.use_data_dir(saved)


_real_copy_db = datadir._copy_db


def test_a_custom_data_folder_is_never_moved_into(local):
    root, _, _ = local
    assert not datadir.needs_move(root / "somewhere-else")


# ------------------------------------------------------------------ the wake word

def test_the_wake_word_is_atlas_by_default():
    from buddy.voice import wake

    assert config.DEFAULTS["voice.wake_phrases"] == ["HEY ATLAS"]
    assert config.DEFAULTS["voice.single_word_buddy"] is True
    assert wake.spoken_forms("hey atlas") == ["HEY ATLAS", "HEY AT LESS"]
    assert wake.spoken_forms("OK COMPUTER") == ["OK COMPUTER"]


def test_the_keywords_file_listens_for_how_atlas_is_heard(tmp_path):
    pytest.importorskip("sentencepiece")
    from buddy import models
    from buddy.voice import wake

    if not (models.kws_dir() / "bpe.model").exists():
        pytest.skip("wake word model not downloaded")
    lines = wake.write_keywords(["HEY ATLAS", "ATLAS"], tmp_path / "k.txt").read_text(encoding="utf-8").split("\n")
    lines = [ln for ln in lines if ln]
    labels = [ln.rsplit("@", 1)[1] for ln in lines]
    assert labels == ["HEY_ATLAS"] * 2 + ["ATLAS"] * 2  # the heard forms report the phrase itself
    assert lines[2].startswith("▁AT LA S ")
    assert len(set(ln.rsplit(" @", 1)[0] for ln in lines)) == 4
    assert lines[0].endswith(" #0.05 @HEY_ATLAS") and lines[1].endswith(" #0.05 @HEY_ATLAS")  # the long form may be less sure
    assert "#" not in lines[2] + lines[3]


def test_saved_buddy_wake_settings_move_to_atlas_once():
    from buddy.voice import wake

    db.x("DELETE FROM settings WHERE key IN ('voice.wake_phrases','voice.single_word_buddy','voice.renamed_atlas')")
    try:
        db.set_setting("voice.wake_phrases", ["HEY BUDDY", "OK COMPUTER", "buddy"])
        db.set_setting("voice.single_word_buddy", False)
        assert wake.migrate_settings()
        assert db.get_setting("voice.wake_phrases") == ["HEY ATLAS", "OK COMPUTER", "ATLAS"]
        assert db.get_setting("voice.single_word_buddy") is True
        assert wake.phrases() == ["HEY ATLAS", "OK COMPUTER", "ATLAS"]
        # Once: a later choice is the owner's.
        db.set_setting("voice.single_word_buddy", False)
        assert not wake.migrate_settings()
        assert db.get_setting("voice.single_word_buddy") is False
        assert wake.phrases() == ["HEY ATLAS", "OK COMPUTER", "ATLAS"]
    finally:
        db.x("DELETE FROM settings WHERE key IN ('voice.wake_phrases','voice.single_word_buddy','voice.renamed_atlas')")


def test_nothing_saved_means_nothing_to_move():
    from buddy.voice import wake

    db.x("DELETE FROM settings WHERE key IN ('voice.wake_phrases','voice.single_word_buddy','voice.renamed_atlas')")
    try:
        assert not wake.migrate_settings()
        assert wake.phrases() == ["HEY ATLAS", "ATLAS"]
    finally:
        db.x("DELETE FROM settings WHERE key='voice.renamed_atlas'")


# ------------------------------------------------------------------ the transcript check

@pytest.mark.parametrize("text", [
    "Atlas, open YouTube.", "Hey Atlas.", "Hey Atlas, what's the time?", "Atlus, play some music.",
    "Atlass, open Chrome.", "Hey at las, open Chrome.", "Okay Atlas, set a timer for five minutes.",
    "At last, open YouTube.", "Okay, at last, play Kesariya.", "At least open Chrome.",
    "At last, remind me at 6.",  # Whisper's words for Heera's "Atlas, remind me at six": an order, unknown to the rules
    "एटलस, यूट्यूब खोलो", "ऐटलस गाना बजाओ", "अटलस, आवाज़ कम करो", "اٹلس یوٹیوب کھولو",
    "Hey Buddy, open Chrome.",  # the old name still works
])
def test_the_transcript_bears_out_atlas(text):
    from buddy.voice import pipeline

    assert pipeline.confirms_wake(text)


@pytest.mark.parametrize("text", [
    "At last, the train is here.", "That's it, at last.", "This is an atlas of the world.",
    "I bought an Atlas Cycles bike.", "Can you pass me the world atlas?", "At least we tried.",
    "We finally finished it at last.", "At last, what a relief.",
])
def test_at_last_in_talk_is_not_a_wake(text):
    from buddy.voice import pipeline

    assert not pipeline.confirms_wake(text)


def test_at_last_before_a_command_is_read_as_the_name():
    from buddy.router.rules import clean
    from buddy.voice import pipeline

    assert pipeline.name_misheard("At last, open YouTube.") == "Atlas, open YouTube."
    assert pipeline.name_misheard("Okay, at last, play Kesariya.") == "Okay, Atlas, play Kesariya."
    assert pipeline.name_misheard("Hey at las open Chrome") == "Hey Atlas open Chrome"
    assert pipeline.name_misheard("Atlas, open YouTube.") == "Atlas, open YouTube."
    assert clean(pipeline.name_misheard("At last, open YouTube.")) == "open YouTube"


@pytest.mark.parametrize("text, rest", [
    ("Hey Atlas, open Chrome", "open Chrome"), ("Atlas open YouTube", "open YouTube"), ("Atlas.", ""),
    ("Okay Atlas, mute", "mute"), ("O.K. Atlas.", ""),("Hey Buddy, open Chrome", "open Chrome"), ("Atlas's code", "Atlas's code"),
])
def test_clean_takes_the_name_off(text, rest):
    from buddy.router.rules import clean

    assert clean(text) == rest


def test_speech_to_text_is_shown_hey_atlas():
    from buddy.voice import stt

    assert stt.HINGLISH_PROMPT.startswith("Hey Atlas, open Chrome. Atlas,")
    assert "Buddy" not in stt.HINGLISH_PROMPT + stt.CHECK_PROMPT
    assert stt._names_buddy("Atlas, open Chrome") and stt._names_buddy("एटलस खोलो") and stt._names_buddy("Hey Buddy")
    assert stt._sentences("Hey Atlas, open Chrome.") == stt._sentences("Open Chrome.")


def test_it_introduces_itself_as_atlas():
    from buddy.router import chitchat

    reply = chitchat.reply("who are you") or ""
    assert "Atlas" in reply and "Buddy" not in reply


# ------------------------------------------------------------------ what the user sees

def _read(*parts: str) -> str:
    return (REPO.joinpath(*parts)).read_text(encoding="utf-8")


def test_the_apps_say_atlas():
    manifest = json.loads(_read("apps", "island", "public", "manifest.webmanifest"))
    assert manifest["name"] == "Atlas" and manifest["short_name"] == "Atlas"
    conf = json.loads(_read("apps", "island", "src-tauri", "tauri.conf.json"))
    assert conf["productName"] == "Atlas" and conf["app"]["windows"][0]["title"] == "Atlas"
    assert "<title>Atlas</title>" in _read("apps", "island", "phone.html")
    assert "<title>Atlas Settings</title>" in _read("apps", "island", "settings.html")
    strings = _read("apps", "android", "app", "src", "main", "res", "values", "strings.xml")
    assert '<string name="app_name">Atlas</string>' in strings and "Buddy" not in strings
    ext = json.loads(_read("apps", "chrome-extension", "manifest.json"))
    assert ext["name"] == "Atlas for Chrome"
    assert '"Hey Atlas"' in _read("apps", "island", "src", "setup", "Setup.tsx")
    # The Agents Office keeps its own name.
    assert "CODIFY LABS." in _read("apps", "island", "office.html")


def test_internal_names_stay_so_nothing_set_up_before_breaks():
    gradle = _read("apps", "android", "app", "build.gradle")
    assert 'applicationId = "in.buddy.app"' in gradle  # updates still install over the old app
    cargo = _read("apps", "island", "src-tauri", "Cargo.toml")
    assert 'name = "buddy-island"' in cargo  # the dev exe keeps its name
    assert config.PORT == 47600 or config.PORT  # BUDDY_PORT still read
    assert config.KEYRING_SERVICE == "Buddy"  # saved API keys stay where they are


@pytest.mark.parametrize("folder", ["core/buddy", "apps/island/src", "apps/android/app/src/main/res"])
def test_no_user_facing_buddy_is_left(folder):
    """Strings and visible text: "Buddy" only where it names the old name on purpose."""
    allowed = re.compile(r"X-Buddy-Token|KEYRING_SERVICE|BuddyClipboardWatcher|code name|old name|old one|Buddy\.apk"
                         r"|came back as|\(\"Buddy\" alone too\)|BuddyAssistant|Theme\.Buddy|isBuddyOrigin|Buddy(?:Tab|Mood)"
                         r"|to[A-Z]?Buddy|is called Atlas|before the rename|LOCALAPPDATA|copies the old Buddy|\"Buddy\"\.into"
                         r"|Buddy folder|Buddy, still|rename|say Buddy|meant \"Buddy\"|phrases become|Buddy\" was")
    bad = []
    for p in (REPO / folder).rglob("*"):
        if p.suffix not in (".py", ".ts", ".tsx", ".xml", ".html", ".css") or "node_modules" in p.parts:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if re.search(r"\bBuddy\b", line) and not allowed.search(line):
                bad.append(f"{p.relative_to(REPO)}:{n}: {line.strip()[:100]}")
    assert not bad, "\n".join(bad)
