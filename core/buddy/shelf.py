"""The shelf: files you drag onto the notch, kept handy (and downloadable on the phone).

Only references are stored: the files stay where they are. Taking a file off the
shelf never deletes it.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from . import db

MAX_ITEMS = 30


def _ensure_table() -> None:
    db.connect().executescript("""CREATE TABLE IF NOT EXISTS shelf (
      id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL UNIQUE, added_at REAL NOT NULL);""")


def items() -> list[dict]:
    _ensure_table()
    out = []
    for r in db.q("SELECT * FROM shelf ORDER BY added_at DESC"):
        p = Path(r["path"])
        if p.is_file():
            out.append({"id": r["id"], "path": str(p), "name": p.name, "size": p.stat().st_size, "added_at": r["added_at"]})
        else:
            db.x("DELETE FROM shelf WHERE id=?", (r["id"],))  # moved or deleted since
    return out


def add(paths: list[str]) -> int:
    _ensure_table()
    added = 0
    for raw in paths:
        p = Path(raw)
        if p.is_file():
            db.x("INSERT INTO shelf(path, added_at) VALUES(?, ?) ON CONFLICT(path) DO UPDATE SET added_at=excluded.added_at",
                 (str(p.resolve()), time.time()))
            added += 1
    # Keep the newest MAX_ITEMS.
    db.x("DELETE FROM shelf WHERE id NOT IN (SELECT id FROM shelf ORDER BY added_at DESC LIMIT ?)", (MAX_ITEMS,))
    return added


def get(item_id: int) -> Path | None:
    _ensure_table()
    rows = db.q("SELECT path FROM shelf WHERE id=?", (item_id,))
    if not rows:
        return None
    p = Path(rows[0]["path"])
    return p if p.is_file() else None


def remove(item_id: int) -> None:
    _ensure_table()
    db.x("DELETE FROM shelf WHERE id=?", (item_id,))


def open_item(item_id: int) -> bool:
    p = get(item_id)
    if p:
        os.startfile(str(p))
    return bool(p)


def reveal(item_id: int) -> bool:
    p = get(item_id)
    if p:
        subprocess.Popen(["explorer.exe", f"/select,{p}"])
    return bool(p)
