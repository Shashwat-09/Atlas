"""The database survives damage: backups, rotation, and restore-at-start instead of a crash loop."""
import sqlite3

import pytest

from buddy import config, db


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "buddy.db")
    db.close()
    monkeypatch.setattr(db, "recovered_from", None)
    yield tmp_path
    db.close()


def damage(path):
    # Overwrite the start of page 1 after the header: SQLite reports "malformed" on open.
    with open(path, "r+b") as f:
        f.seek(100)
        f.write(b"\x05" + b"\x00" * 200)


def test_backup_and_rotation(fresh):
    db.connect()
    db.set_setting("memory.facts", ["kept"])
    paths = set()
    for i in range(db.BACKUPS_KEEP + 3):
        p = (fresh / "backups" / f"buddy-2026-01-{i + 1:02d}-0000.db")
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(b"x")
        paths.add(p)
    newest = db.backup()
    files = sorted((fresh / "backups").glob("buddy-*.db"))
    assert len(files) == db.BACKUPS_KEEP and newest in [str(f) for f in files]
    c = sqlite3.connect(newest)
    assert "kept" in c.execute("select value_json from settings where key='memory.facts'").fetchone()[0]
    c.close()


def test_damaged_database_is_restored_from_the_newest_good_backup(fresh):
    db.connect()
    db.set_setting("memory.facts", ["from backup"])
    db.backup()
    db.set_setting("memory.facts", ["after backup"])
    db.close()
    damage(fresh / "buddy.db")
    db.connect()  # must not raise
    assert db.get_setting("memory.facts") == ["from backup"]
    assert db.recovered_from and "restored" in db.recovered_from
    assert list(fresh.glob("buddy-damaged-*.db")), "the damaged file is kept, never deleted"


def test_damaged_database_with_no_backup_starts_fresh(fresh):
    db.connect()
    db.set_setting("memory.facts", ["lost"])
    db.close()
    damage(fresh / "buddy.db")
    db.connect()
    assert db.get_setting("memory.facts") in ([], None)
    assert "fresh" in db.recovered_from
    assert list(fresh.glob("buddy-damaged-*.db"))


def test_bad_backups_are_skipped(fresh):
    (fresh / "backups").mkdir()
    (fresh / "backups" / "buddy-2099-12-31-2359.db").write_bytes(b"not a database")
    db.connect()
    db.set_setting("memory.facts", ["good"])
    db.backup()
    db.close()
    damage(fresh / "buddy.db")
    db.connect()
    assert db.get_setting("memory.facts") == ["good"]
