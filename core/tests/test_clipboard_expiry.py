"""Clipboard expiry (unstarred clips go after clipboard.keep_minutes) and the password skip."""

import time

import pytest

from buddy import db
from buddy.clipboard import looks_like_password


@pytest.fixture(autouse=True)
def fresh_clips(monkeypatch):
    from buddy.bus import bus

    monkeypatch.setattr(bus, "loop", None)  # another test's loop; events go nowhere here
    db.connect()
    db.x("DELETE FROM clipboard_items")
    db.set_setting("clipboard.keep_minutes", 60)
    yield
    db.x("DELETE FROM clipboard_items")
    db.set_setting("clipboard.keep_minutes", 60)


def _add(text: str, age_minutes: float, starred: bool = False, file_path: str | None = None) -> int:
    return db.x(
        "INSERT INTO clipboard_items(kind, text, file_path, source_app, hash, pinned, created_at) VALUES(?,?,?,?,?,?,?)",
        ("image" if file_path else "text", text, file_path, "test", f"h-{text}", 1 if starred else 0,
         time.time() - age_minutes * 60))


def test_default_keep_time_is_one_hour():
    db.x("DELETE FROM settings WHERE key='clipboard.keep_minutes'")
    assert db.get_setting("clipboard.keep_minutes") == 60


def test_unstarred_clips_older_than_keep_time_are_deleted():
    _add("fresh", 5)
    _add("old", 61)
    db.clip_prune()
    assert [r["text"] for r in db.clip_list(10)] == ["fresh"]


def test_starred_clips_stay_forever():
    _add("kept", 60 * 24 * 365, starred=True)
    _add("gone", 90)
    assert [r["text"] for r in db.clip_list(10)] == ["kept"]


def test_listing_prunes_without_the_timer():
    _add("old", 120)
    assert db.clip_list(10) == []
    assert db.clip_count() == 0


def test_keep_minutes_setting_is_respected():
    db.set_setting("clipboard.keep_minutes", 15)
    _add("ten", 10)
    _add("twenty", 20)
    assert [r["text"] for r in db.clip_list(10)] == ["ten"]
    db.set_setting("clipboard.keep_minutes", 60 * 24 * 7)
    _add("two days", 60 * 48)
    assert {r["text"] for r in db.clip_list(10)} == {"ten", "two days"}


def test_starred_sort_first():
    _add("newer", 1)
    _add("starred", 30, starred=True)
    assert [r["text"] for r in db.clip_list(10)] == ["starred", "newer"]


def test_star_via_pin_keeps_a_clip():
    rid = _add("star me", 30)
    db.clip_pin(rid, True)
    assert db.clip_prune(now=time.time() + 3600) == []
    assert db.clip_get(rid) is not None


def test_expired_image_file_is_deleted(tmp_path):
    img = tmp_path / "a.png"
    img.write_bytes(b"png")
    _add("pic", 120, file_path=str(img))
    db.clip_expire()
    assert not img.exists()


def test_max_items_still_applies_to_unstarred():
    db.set_setting("clipboard.max_items", 2)
    try:
        for i in range(4):
            _add(f"c{i}", 1)
        _add("star", 1, starred=True)
        texts = {r["text"] for r in db.clip_list(10)}
        assert "star" in texts and len(texts) <= 3
    finally:
        db.x("DELETE FROM settings WHERE key='clipboard.max_items'")


@pytest.fixture
def emitted(monkeypatch):
    from buddy.bus import bus

    events = []
    monkeypatch.setattr(bus, "emit_threadsafe", lambda t, p=None: events.append((t, p)))
    return events


def test_expiry_tells_the_clients(emitted):
    _add("fresh", 5)
    _add("old", 61)
    assert db.clip_expire() == 1
    assert [(t, [r["text"] for r in p["items"]]) for t, p in emitted] == [("clipboard.changed", ["fresh"])]
    emitted.clear()
    assert db.clip_expire() == 0
    assert emitted == []  # nothing went, nothing to send


def test_listing_that_expires_tells_the_clients(emitted):
    # A search or the phone's list can expire clips; the notch must drop them too.
    _add("fresh", 5)
    _add("old", 61)
    assert [r["text"] for r in db.clip_list(10)] == ["fresh"]
    assert [t for t, _ in emitted] == ["clipboard.changed"]
    emitted.clear()
    db.clip_list(10)
    assert emitted == []


def _fake_copy(monkeypatch, text):
    from buddy import clipboard

    monkeypatch.setattr(clipboard, "_read_current", lambda: ("text", text, None, None))
    monkeypatch.setattr(clipboard, "_owner_app", lambda: "test")
    return clipboard


def test_new_copy_that_expires_old_clips_sends_the_whole_list(monkeypatch, emitted):
    _add("old", 61)
    _fake_copy(monkeypatch, "new copy")._record()
    assert [(t, [r["text"] for r in p["items"]]) for t, p in emitted] == [("clipboard.changed", ["new copy"])]


def test_new_copy_alone_is_sent_as_added(monkeypatch, emitted):
    _add("recent", 5)
    _fake_copy(monkeypatch, "new copy")._record()
    assert [(t, p["item"]["text"]) for t, p in emitted] == [("clipboard.added", "new copy")]


def test_starred_clip_is_never_pruned_by_the_delete():
    # The delete itself checks pinned=0, so a clip starred while a prune runs stays.
    rid = _add("starred late", 120)
    db.clip_pin(rid, True)
    assert db.clip_expire() == 0
    assert db.clip_get(rid) is not None


def test_recopied_image_is_written_again_if_its_file_went(tmp_path):
    img = tmp_path / "abc.png"
    img.write_bytes(b"png")
    _add("pic", 120, file_path=str(img))
    db.clip_expire()  # the old row expires and its file is deleted
    assert not img.exists()
    row = db.clip_add("image", None, str(img), "test", "h-new", save_file=lambda: img.write_bytes(b"png2"))
    assert row and img.read_bytes() == b"png2"
    # A file that is still there is left alone.
    db.clip_add("image", None, str(img), "test", "h-newer", save_file=lambda: img.write_bytes(b"png3"))
    assert img.read_bytes() == b"png2"


@pytest.mark.parametrize("text", [
    "Tr0ub4dor&3",
    "hunter2HUNTER",
    "p@ssw0rd!",
    "Xk9#mQ2$vL",
    "  aB3$efgh  ",
])
def test_password_like_tokens_are_skipped(text):
    assert looks_like_password(text)


@pytest.mark.parametrize("text", [
    "hello world, Mr. Smith 42!",   # has spaces: ordinary text
    "https://Example.com/a?b=1",    # URL
    "www.Example.com/X1",           # URL without a scheme
    "John.Doe42@example.com",       # email
    r"C:\Users\Admin\Doc1.txt",     # Windows path
    "src/App2.tsx",                 # relative path
    "~/Notes_2024",                 # home path
    "#1a2B3c",                      # colour
    "#1a2b3c4d",                    # colour with alpha
    "password",                     # one kind of character
    "Password",                     # two kinds
    "abc12345",                     # two kinds
    "Ab1!",                         # too short
    "Aa1!" * 20,                    # too long
    "line1\nLine2!",                # more than one line
    "550e8400-e29b-41d4-a716-446655440000",  # UUID
    "550E8400-E29B-41D4-A716-446655440000",  # UUID in capitals
    "README.md",                    # file name
    "useState()",                   # code call
    "getUserById(42)",              # code call with an argument
    "2026-11-23T10:00:00Z",         # timestamp
    "2026-11-23 10:00:00+05:30",    # timestamp with a zone
    "Example.com",                  # domain
    "x86_64-Linux",                 # identifier joined by _ and -
    "O'Brien,",                     # a name copied with its comma
    "iPhone15",                     # three kinds, short, no symbol
    "Hello123",                     # three kinds, short, no symbol
])
def test_ordinary_text_is_kept(text):
    assert not looks_like_password(text)
