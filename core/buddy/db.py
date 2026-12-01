"""SQLite storage (one file). All access goes through this module.

sqlite3 is used from several threads (clipboard listener, voice), so every call
takes a lock and uses one shared connection with check_same_thread off.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any, Callable

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS clipboard_items (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,            -- text | link | image | files | color
  text TEXT,
  file_path TEXT,
  source_app TEXT,
  hash TEXT,
  pinned INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS clip_created ON clipboard_items(created_at DESC);
CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  body_md TEXT NOT NULL,
  created_at REAL NOT NULL,
  updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS todos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  text TEXT NOT NULL,
  done INTEGER NOT NULL DEFAULT 0,
  due_at REAL,
  notified INTEGER NOT NULL DEFAULT 0,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS timers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  label TEXT NOT NULL,
  fires_at REAL NOT NULL,
  done INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  conversation_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  tier TEXT,
  created_at REAL NOT NULL,
  reply_to INTEGER               -- for an assistant message: the id of the user message it answers
);
CREATE TABLE IF NOT EXISTS actions_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tool TEXT NOT NULL,
  args_json TEXT NOT NULL,
  risk TEXT NOT NULL,
  result TEXT,
  ok INTEGER,
  initiated_by TEXT,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_sessions (
  id TEXT PRIMARY KEY,
  agent TEXT NOT NULL,
  cwd TEXT,
  status TEXT NOT NULL,
  last_action TEXT,
  last_event_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_permissions (
  id TEXT PRIMARY KEY,
  agent TEXT NOT NULL,
  session_id TEXT,
  tool TEXT,
  detail TEXT,
  decision TEXT,
  decided_from TEXT,
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS corrections (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  request TEXT NOT NULL,         -- what the user had asked before
  reply TEXT NOT NULL,           -- Atlas's answer to it
  tier TEXT,                     -- who answered: local, claude, vision or a free provider
  correction TEXT NOT NULL,      -- what the user said, e.g. "no, that's wrong"
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memory_suggestions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  fact TEXT NOT NULL,
  norm TEXT NOT NULL,            -- lowercased, punctuation-free form, for duplicate checks
  status TEXT NOT NULL,          -- pending | shown | kept | dismissed | expired
  conversation_id TEXT,
  created_at REAL NOT NULL,
  shown_at REAL,
  decided_at REAL
);
CREATE TABLE IF NOT EXISTS memory_suggest_checks (
  conversation_id TEXT PRIMARY KEY,
  last_msg_id INTEGER NOT NULL,  -- the newest message the check looked at
  checked_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS phone_devices (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  token_hash TEXT NOT NULL UNIQUE,  -- sha256 of the session cookie; the cookie itself is never stored
  name TEXT NOT NULL,               -- "iPhone, Safari": from a fixed list, never client text
  ip TEXT,
  status TEXT NOT NULL,             -- pending (waiting for the OK on the laptop) | approved
  created_at REAL NOT NULL,
  last_seen REAL NOT NULL,
  expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS phone_push (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  device_id INTEGER NOT NULL,
  endpoint TEXT NOT NULL UNIQUE,
  p256dh TEXT NOT NULL,
  auth TEXT NOT NULL,
  created_at REAL NOT NULL
);
"""

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


BACKUPS_KEEP = 7
recovered_from: str | None = None  # set when a damaged database was replaced at startup (the notch says so)


def _open(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        # FULL: every commit reaches the disk before it returns, so a sudden stop can't leave a
        # half-written database (this once cost the user their data).
        conn.execute("PRAGMA synchronous=FULL")
        conn.executescript(SCHEMA)
        _migrate(conn)
    except BaseException:
        conn.close()  # Windows can't rename a damaged file that is still open
        raise
    return conn


def _backup_dir():
    return config.DATA_DIR / "backups"


def _good(path) -> bool:
    try:
        c = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        finally:
            c.close()
    except sqlite3.Error:
        return False


def _recover(db_path) -> str:
    """The database is damaged: keep it (renamed, with its -wal/-shm), and put the newest good
    backup in its place. Returns what happened, in plain words."""
    from pathlib import Path

    db_path = Path(db_path)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(db_path) + suffix)
        if f.exists():
            f.replace(db_path.with_name(f"buddy-damaged-{stamp}.db{suffix}"))
    for b in sorted(_backup_dir().glob("buddy-*.db"), reverse=True):
        if _good(b):
            import shutil

            shutil.copy2(b, db_path)
            return f"restored from the backup of {b.stem.removeprefix('buddy-')}"
    return "no good backup was found, so Atlas started a fresh database"


def connect(path=None) -> sqlite3.Connection:
    global _conn, recovered_from
    with _lock:
        if _conn is None:
            config.ensure_dirs()
            target = str(path or config.DB_PATH)
            try:
                _conn = _open(target)
                if _conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("quick_check failed")
            except sqlite3.DatabaseError as e:
                # Never refuse to start over a damaged file: the notch would just restart a core
                # that dies at once, forever. Keep the damaged copy and carry on from a backup.
                if _conn is not None:
                    _conn.close()
                    _conn = None
                import logging

                recovered_from = _recover(target)
                logging.getLogger("buddy.db").error("database damaged (%s): %s", e, recovered_from)
                _conn = _open(target)
        return _conn


def backup() -> str | None:
    """Copy the database to backups/ with SQLite's online backup (safe while Atlas runs).
    Keeps the newest BACKUPS_KEEP copies. Returns the new file's path."""
    conn = connect()
    d = _backup_dir()
    d.mkdir(parents=True, exist_ok=True)
    dest = d / f"buddy-{time.strftime('%Y-%m-%d-%H%M')}.db"
    with _lock:
        out = sqlite3.connect(str(dest))
        try:
            conn.backup(out)
        finally:
            out.close()
    for old in sorted(d.glob("buddy-*.db"), reverse=True)[BACKUPS_KEEP:]:
        try:
            old.unlink()
        except OSError:
            pass
    return str(dest)


def _migrate(conn: sqlite3.Connection) -> None:
    """Columns added after the first release. CREATE TABLE IF NOT EXISTS leaves old tables alone."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
    if "reply_to" not in cols:
        conn.execute("ALTER TABLE messages ADD COLUMN reply_to INTEGER")
    if "sources" not in cols:
        # Web answers: the pages behind an answer, as JSON [{n, title, url, site, quote?}], shown as links.
        conn.execute("ALTER TABLE messages ADD COLUMN sources TEXT")
    conn.execute("CREATE INDEX IF NOT EXISTS msg_reply_to ON messages(reply_to)")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version < 1:
        # Calendar events. sent holds the heads-ups already given (HEADSUP_* bits), so a restart
        # never repeats one.
        conn.execute("CREATE TABLE IF NOT EXISTS events ("
                     " id INTEGER PRIMARY KEY AUTOINCREMENT,"
                     " title TEXT NOT NULL,"
                     " start_at REAL NOT NULL,"
                     " end_at REAL NOT NULL,"
                     " notes TEXT,"
                     " sent INTEGER NOT NULL DEFAULT 0,"
                     " created_at REAL NOT NULL)")
        conn.execute("CREATE INDEX IF NOT EXISTS events_start ON events(start_at)")
        conn.execute("PRAGMA user_version = 1")
    if version < 2:
        # Conversations for the chat window: a title (from the first request), where it started, pinned, and a
        # soft delete. Messages get a kind ("research" for a report) and meta (a report's id, title and file).
        conn.execute("CREATE TABLE IF NOT EXISTS conversations ("
                     " id TEXT PRIMARY KEY,"
                     " title TEXT NOT NULL DEFAULT '',"
                     " created_at REAL NOT NULL,"
                     " updated_at REAL NOT NULL,"
                     " source TEXT NOT NULL DEFAULT 'voice',"
                     " pinned INTEGER NOT NULL DEFAULT 0,"
                     " deleted INTEGER NOT NULL DEFAULT 0)")
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)")}
        if "kind" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN kind TEXT")
        if "meta" not in cols:
            conn.execute("ALTER TABLE messages ADD COLUMN meta TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS msg_conv ON messages(conversation_id, id)")
        # Every conversation so far gets a row, titled from its first request. They were the one shared
        # voice and notch conversation.
        for r in conn.execute("SELECT conversation_id AS id, MIN(created_at) AS first, MAX(created_at) AS last "
                              "FROM messages GROUP BY conversation_id").fetchall():
            first = conn.execute("SELECT content FROM messages WHERE conversation_id=? AND role='user' "
                                 "ORDER BY id LIMIT 1", (r["id"],)).fetchone()
            conn.execute("INSERT OR IGNORE INTO conversations(id, title, created_at, updated_at, source) "
                         "VALUES(?,?,?,?, 'voice')", (r["id"], conv_title(first["content"] if first else ""),
                                                      r["first"], r["last"]))
        conn.execute("CREATE INDEX IF NOT EXISTS conv_updated ON conversations(updated_at)")
        conn.execute("PRAGMA user_version = 2")


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def q(sql: str, args: tuple = ()) -> list[dict[str, Any]]:
    with _lock:
        cur = connect().execute(sql, args)
        return [dict(r) for r in cur.fetchall()]


def x(sql: str, args: tuple = ()) -> int:
    """Execute a write; returns lastrowid."""
    with _lock:
        cur = connect().execute(sql, args)
        return cur.lastrowid or 0


# ---------- settings ----------

def get_setting(key: str) -> Any:
    rows = q("SELECT value_json FROM settings WHERE key=?", (key,))
    if rows:
        return json.loads(rows[0]["value_json"])
    return config.DEFAULTS.get(key)


def set_setting(key: str, value: Any) -> None:
    x("INSERT INTO settings(key, value_json) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json",
      (key, json.dumps(value)))


def all_settings() -> dict[str, Any]:
    out = dict(config.DEFAULTS)
    for r in q("SELECT key, value_json FROM settings"):
        out[r["key"]] = json.loads(r["value_json"])
    return out


# ---------- clipboard ----------

def clip_add(kind: str, text: str | None, file_path: str | None, source_app: str | None, hash_: str,
             save_file: Callable[[], None] | None = None) -> dict | None:
    """Insert unless identical to the newest item. Returns the new row or None.

    save_file writes file_path; it is called under the lock when the file is missing, so an
    image whose old row was just pruned (and its file deleted) is written again before the
    new row points at it."""
    from pathlib import Path

    with _lock:
        if file_path and save_file is not None and not Path(file_path).exists():
            save_file()
        last = q("SELECT hash FROM clipboard_items ORDER BY id DESC LIMIT 1")
        if last and last[0]["hash"] == hash_:
            return None
        # Re-copying an older item moves it to the top instead of duplicating it.
        old = q("SELECT id, pinned FROM clipboard_items WHERE hash=?", (hash_,))
        pinned = 1 if any(r["pinned"] for r in old) else 0
        for r in old:
            x("DELETE FROM clipboard_items WHERE id=?", (r["id"],))
        rid = x("INSERT INTO clipboard_items(kind, text, file_path, source_app, hash, pinned, created_at) "
                "VALUES(?,?,?,?,?,?,?)", (kind, text, file_path, source_app, hash_, pinned, time.time()))
        return q("SELECT * FROM clipboard_items WHERE id=?", (rid,))[0]


def clip_list(limit: int = 100, search: str | None = None) -> list[dict]:
    # Expired clips must never be shown, even if the timer has not run yet. If any went,
    # clip_expire tells the clients, so the notch drops them too.
    clip_expire()
    return _clip_rows(limit, search)


def _clip_rows(limit: int = 100, search: str | None = None) -> list[dict]:
    """The clips as stored, without expiring any (clip_expire uses it to tell the clients)."""
    if search:
        return q("SELECT * FROM clipboard_items WHERE text LIKE ? ORDER BY pinned DESC, created_at DESC, id DESC LIMIT ?",
                 (f"%{search}%", limit))
    return q("SELECT * FROM clipboard_items ORDER BY pinned DESC, created_at DESC, id DESC LIMIT ?", (limit,))


def clip_get(item_id: int) -> dict | None:
    rows = q("SELECT * FROM clipboard_items WHERE id=?", (item_id,))
    return rows[0] if rows else None


def clip_restore(item: dict) -> None:
    """Put back an item deleted moments ago (Undo), keeping its original time and pin."""
    x("INSERT INTO clipboard_items(kind, text, file_path, source_app, hash, pinned, created_at) VALUES(?,?,?,?,?,?,?)",
      (item.get("kind", "text"), item.get("text"), item.get("file_path"), item.get("source_app"), item.get("hash"),
       1 if item.get("pinned") else 0, float(item.get("created_at") or time.time())))


def clip_orphan_files(folder) -> list:
    """Clipboard images on disk that no item refers to any more."""
    used = {r["file_path"] for r in q("SELECT file_path FROM clipboard_items WHERE file_path IS NOT NULL")}
    return [f for f in folder.glob("*.png") if str(f) not in used]


def clip_pin(item_id: int, pinned: bool) -> None:
    x("UPDATE clipboard_items SET pinned=? WHERE id=?", (1 if pinned else 0, item_id))


def clip_delete(item_id: int) -> None:
    x("DELETE FROM clipboard_items WHERE id=?", (item_id,))


def _prune(now: float | None = None) -> tuple[list[int], list[str]]:
    """Delete unstarred items past the keep time or the count/age limits.
    Returns (deleted ids, image paths no item uses any more). Call with _lock held."""
    now = time.time() if now is None else now
    max_items = int(get_setting("clipboard.max_items"))
    cutoff = now - float(get_setting("clipboard.max_days")) * 86400
    try:
        keep_minutes = float(get_setting("clipboard.keep_minutes"))
    except (TypeError, ValueError):
        keep_minutes = float(config.DEFAULTS["clipboard.keep_minutes"])
    if keep_minutes > 0:
        cutoff = max(cutoff, now - keep_minutes * 60)
    # One statement under the lock: a clip starred in the meantime (pinned=1) is never deleted.
    doomed = q("DELETE FROM clipboard_items WHERE pinned=0 AND (created_at < ? OR id NOT IN "
               "(SELECT id FROM clipboard_items ORDER BY id DESC LIMIT ?)) RETURNING id, file_path",
               (cutoff, max_items))
    # Another item may still use the same image (same picture copied twice), so only orphans go.
    paths = {r["file_path"] for r in doomed if r["file_path"]}
    if paths:
        used = {r["file_path"] for r in q("SELECT file_path FROM clipboard_items WHERE file_path IS NOT NULL")}
        paths -= used
    return [r["id"] for r in doomed], sorted(paths)


def clip_prune(now: float | None = None) -> list[str]:
    """Drop unstarred items past the keep time or the count/age limits; returns image paths to delete.

    The "pinned" column means starred: starred items are never removed here.
    """
    with _lock:
        return _prune(now)[1]


def clip_expire(now: float | None = None, notify: bool = True) -> int:
    """Prune, delete the removed items' image files, and (with notify) send the clients the new
    list when anything went. Returns how many items were removed."""
    from pathlib import Path

    with _lock:  # files are removed under the lock, so a new clip can't claim one being deleted
        ids, paths = _prune(now)
        for p in paths:
            try:
                Path(p).unlink(missing_ok=True)
            except OSError:
                pass  # a viewer may hold the file open; the startup sweep removes it later
        items = _clip_rows(60) if ids and notify else None
    if items is not None:
        from .bus import bus

        if bus.loop is not None and bus.loop.is_closed():
            return len(ids)  # shutting down: nobody to tell
        bus.emit_threadsafe("clipboard.changed", {"items": items})
    return len(ids)


def clip_count() -> int:
    return q("SELECT COUNT(*) AS n FROM clipboard_items")[0]["n"]


# ---------- notes and to-dos ----------

def note_upsert(body: str, note_id: int | None = None) -> dict:
    now = time.time()
    if note_id:
        x("UPDATE notes SET body_md=?, updated_at=? WHERE id=?", (body, now, note_id))
    else:
        note_id = x("INSERT INTO notes(body_md, created_at, updated_at) VALUES(?,?,?)", (body, now, now))
    return q("SELECT * FROM notes WHERE id=?", (note_id,))[0]


def note_list() -> list[dict]:
    return q("SELECT * FROM notes ORDER BY updated_at DESC LIMIT 200")


def note_delete(note_id: int) -> None:
    x("DELETE FROM notes WHERE id=?", (note_id,))


def todo_add(text: str, due_at: float | None = None) -> dict:
    tid = x("INSERT INTO todos(text, due_at, created_at) VALUES(?,?,?)", (text, due_at, time.time()))
    return q("SELECT * FROM todos WHERE id=?", (tid,))[0]


def todo_list(include_done: bool = True) -> list[dict]:
    if include_done:
        return q("SELECT * FROM todos ORDER BY done ASC, COALESCE(due_at, 1e12) ASC, id DESC LIMIT 300")
    return q("SELECT * FROM todos WHERE done=0 ORDER BY COALESCE(due_at, 1e12) ASC, id DESC")


def todo_set(todo_id: int, done: bool | None = None, text: str | None = None) -> None:
    if done is not None:
        x("UPDATE todos SET done=? WHERE id=?", (1 if done else 0, todo_id))
    if text is not None:
        x("UPDATE todos SET text=? WHERE id=?", (text, todo_id))


def todo_delete(todo_id: int) -> None:
    x("DELETE FROM todos WHERE id=?", (todo_id,))


def timer_add(label: str, fires_at: float) -> dict:
    tid = x("INSERT INTO timers(label, fires_at) VALUES(?,?)", (label, fires_at))
    return q("SELECT * FROM timers WHERE id=?", (tid,))[0]


def timer_list() -> list[dict]:
    return q("SELECT * FROM timers WHERE done=0 ORDER BY fires_at")


def timer_cancel(timer_id: int) -> None:
    x("UPDATE timers SET done=1 WHERE id=?", (timer_id,))


def notes_state() -> dict[str, Any]:
    return {"notes": note_list(), "todos": todo_list(), "timers": timer_list(), "events": event_upcoming(time.time())}


# ---------- calendar events ----------

HEADSUP_DAY, HEADSUP_HOUR, HEADSUP_QUARTER = 1, 2, 4


def event_add(title: str, start_at: float, end_at: float, notes: str | None = None,
              created_at: float | None = None, sent: int = 0) -> dict:
    eid = x("INSERT INTO events(title, start_at, end_at, notes, sent, created_at) VALUES(?,?,?,?,?,?)",
            (title, float(start_at), float(end_at), notes, int(sent), float(created_at or time.time())))
    return q("SELECT * FROM events WHERE id=?", (eid,))[0]


def event_get(event_id: int) -> dict | None:
    rows = q("SELECT * FROM events WHERE id=?", (event_id,))
    return rows[0] if rows else None


def event_between(start: float, end: float, limit: int = 100) -> list[dict]:
    """Events that are on at any moment in [start, end), earliest first."""
    return q("SELECT * FROM events WHERE end_at > ? AND start_at < ? ORDER BY start_at, id LIMIT ?",
             (start, end, limit))


def event_upcoming(now: float, limit: int = 5) -> list[dict]:
    """Events not over yet, earliest first."""
    return q("SELECT * FROM events WHERE end_at > ? ORDER BY start_at, id LIMIT ?", (now, limit))


def event_overlaps(start_at: float, end_at: float, exclude_id: int | None = None) -> list[dict]:
    """Events that share some time with [start_at, end_at). Touching end to start is no clash."""
    return [e for e in event_between(start_at, end_at) if e["id"] != exclude_id]


def event_delete(event_id: int) -> None:
    x("DELETE FROM events WHERE id=?", (event_id,))


def event_mark_sent(event_id: int, bits: int) -> bool:
    """Record heads-ups as given. False when another caller already recorded all of them."""
    with _lock:
        cur = connect().execute("UPDATE events SET sent = sent | ? WHERE id=? AND (sent & ?) != ?",
                                (bits, event_id, bits, bits))
        return cur.rowcount > 0


def due_items(now: float) -> tuple[list[dict], list[dict]]:
    timers = q("SELECT * FROM timers WHERE done=0 AND fires_at<=?", (now,))
    for t in timers:
        x("UPDATE timers SET done=1 WHERE id=?", (t["id"],))
    todos = q("SELECT * FROM todos WHERE done=0 AND notified=0 AND due_at IS NOT NULL AND due_at<=?", (now,))
    for t in todos:
        x("UPDATE todos SET notified=1 WHERE id=?", (t["id"],))
    return timers, todos


# ---------- conversation and action log ----------

def msg_add(conversation_id: str, role: str, content: str, tier: str | None = None,
            reply_to: int | None = None, sources: list[dict] | None = None, kind: str | None = None,
            meta: dict | None = None, source: str | None = None) -> int:
    """Store a message; returns its id. An answer passes reply_to=<the request's id>, so History
    pairs them even when requests overlap and answers arrive out of order. sources: a web answer's links.
    kind: "research" for a research report (meta: its id, title and file). The conversation gets a row the
    first time (titled from its first request; source: where that request came from)."""
    now = time.time()
    with _lock:
        _conv_touch(conversation_id, role, content, source, now)
        return x("INSERT INTO messages(conversation_id, role, content, tier, created_at, reply_to, sources, kind, meta) "
                 "VALUES(?,?,?,?,?,?,?,?,?)",
                 (conversation_id, role, content, tier, now, reply_to,
                  json.dumps(sources, ensure_ascii=False) if sources else None, kind,
                  json.dumps(meta, ensure_ascii=False) if meta else None))


# ---------- conversations (the chat window) ----------

TITLE_MAX = 60
_reserved: set[str] = set()  # new conversation ids handed out but not yet holding a message


def conv_title(text: str) -> str:
    """A short title from a request: its first words, at most TITLE_MAX characters."""
    t = " ".join(str(text or "").split()).strip(" .,!?")
    if not t:
        return "New chat"
    if len(t) > TITLE_MAX:
        cut = t[:TITLE_MAX + 1].rsplit(" ", 1)[0] if " " in t[:TITLE_MAX + 1] else t[:TITLE_MAX]
        t = cut.rstrip(" ,.;:-") + "…"
    return t[:1].upper() + t[1:]


def _conv_touch(conv: str, role: str, content: str, source: str | None, now: float) -> None:
    """The conversation's row: made with the first message, then its time moves with every message."""
    _reserved.discard(conv)
    x("INSERT INTO conversations(id, title, created_at, updated_at, source) VALUES(?,?,?,?,?) "
      "ON CONFLICT(id) DO UPDATE SET updated_at=MAX(conversations.updated_at, excluded.updated_at), "
      "title=CASE WHEN conversations.title='' THEN excluded.title ELSE conversations.title END",
      (conv, conv_title(content) if role == "user" else "", now, now, source or "voice"))


def conv_new_id(now: float | None = None) -> str:
    """A new conversation id, 'c<epoch seconds>', never one in use (two new chats in one second get two)."""
    with _lock:
        n = int(time.time() if now is None else now)
        while f"c{n}" in _reserved or q("SELECT 1 FROM conversations WHERE id=? UNION ALL "
                                        "SELECT 1 FROM messages WHERE conversation_id=? LIMIT 1", (f"c{n}", f"c{n}")):
            n += 1
        _reserved.add(f"c{n}")
        return f"c{n}"


def conv_get(conv: str) -> dict | None:
    rows = q("SELECT id AS conv, title, created_at, updated_at, source, pinned, deleted FROM conversations WHERE id=?",
             (str(conv),))
    return rows[0] if rows else None


_CONV_ITEM = (
    "SELECT c.id AS conv, c.title, c.created_at, c.updated_at, c.source, c.pinned, "
    " (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS count, "
    " (SELECT MAX(m.created_at) FROM messages m WHERE m.conversation_id = c.id) AS last_at, "
    " (SELECT m.content FROM messages m WHERE m.conversation_id = c.id ORDER BY m.id DESC LIMIT 1) AS preview, "
    " EXISTS(SELECT 1 FROM messages m WHERE m.conversation_id = c.id AND m.kind = 'research') AS research "
    "FROM conversations c WHERE c.deleted = 0 "
    " AND EXISTS(SELECT 1 FROM messages m WHERE m.conversation_id = c.id)")


def _like(search: str) -> str:
    return "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def conv_list(search: str | None = None, before: float | None = None, limit: int = 30) -> tuple[list[dict], bool]:
    """Conversations for the chat window's list: pinned ones first (on the first page only), then the
    rest by their last message, newest first. before: the updated_at of the last unpinned one already
    shown. Returns (rows, whether there are more)."""
    limit = max(1, min(int(limit or 30), 200))
    where, args = "", []
    if search:
        where = (" AND (c.title LIKE ? ESCAPE '\\' OR EXISTS(SELECT 1 FROM messages s WHERE s.conversation_id = c.id "
                 "AND s.content LIKE ? ESCAPE '\\'))")
        args = [_like(search), _like(search)]
    pinned = [] if before is not None else q(_CONV_ITEM + where + " AND c.pinned = 1 ORDER BY c.updated_at DESC "
                                                                 "LIMIT ?", (*args, limit))
    sql = _CONV_ITEM + where + " AND c.pinned = 0"
    rest_args = list(args)
    if before is not None:
        sql += " AND c.updated_at < ?"
        rest_args.append(float(before))
    rows = q(sql + " ORDER BY c.updated_at DESC LIMIT ?", (*rest_args, limit + 1))
    return pinned + rows[:limit], len(rows) > limit


def conv_one(conv: str) -> dict | None:
    """One conversation as conv_list gives it (None when it is deleted or empty)."""
    rows = q(_CONV_ITEM + " AND c.id = ?", (str(conv),))
    return rows[0] if rows else None


def conv_messages(conv: str, before: int | None = None, limit: int = 50) -> tuple[list[dict], bool]:
    """A conversation's messages, oldest first: the newest `limit` before message id `before`.
    Returns (rows, whether older ones are left)."""
    limit = max(1, min(int(limit or 50), 200))
    sql = ("SELECT id, role, content, tier, created_at, reply_to, sources, kind, meta FROM messages "
           "WHERE conversation_id = ?")
    args: list[Any] = [str(conv)]
    if before is not None:
        sql += " AND id < ?"
        args.append(int(before))
    rows = q(sql + " ORDER BY id DESC LIMIT ?", (*args, limit + 1))
    return list(reversed(rows[:limit])), len(rows) > limit


def conv_rename(conv: str, title: str) -> bool:
    with _lock:
        cur = connect().execute("UPDATE conversations SET title=? WHERE id=? AND deleted=0", (title, str(conv)))
        return cur.rowcount > 0


def conv_pin(conv: str, pinned: bool) -> bool:
    with _lock:
        cur = connect().execute("UPDATE conversations SET pinned=? WHERE id=? AND deleted=0",
                                (1 if pinned else 0, str(conv)))
        return cur.rowcount > 0


def conv_set_deleted(conv: str, deleted: bool) -> bool:
    """Soft delete (and Undo): the messages stay, but the conversation is out of the list and History."""
    with _lock:
        cur = connect().execute("UPDATE conversations SET deleted=? WHERE id=? AND deleted=?",
                                (1 if deleted else 0, str(conv), 0 if deleted else 1))
        return cur.rowcount > 0


def msg_context(conversation_id: str, limit: int = 12) -> list[dict]:
    """The newest messages of a conversation, oldest first, with their links and kind (for a new thread)."""
    rows = q("SELECT id, role, content, sources, kind FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?",
             (conversation_id, limit))
    return list(reversed(rows))


def source_known(url: str, recent: int = 2000) -> bool:
    """True when this URL was given as a source of one of the recent answers (so the notch may open it)."""
    if not url:
        return False
    for r in q("SELECT sources FROM messages WHERE sources IS NOT NULL ORDER BY id DESC LIMIT ?", (int(recent),)):
        try:
            if any(isinstance(c, dict) and c.get("url") == url for c in json.loads(r["sources"])):
                return True
        except (ValueError, TypeError):
            continue
    return False


def msg_recent(conversation_id: str, limit: int = 12) -> list[dict]:
    rows = q("SELECT role, content FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?",
             (conversation_id, limit))
    return list(reversed(rows))


def msg_user_since(conversation_id: str, after_id: int, limit: int = 12) -> list[dict]:
    """The user's own messages in a conversation with id > after_id, oldest first (at most `limit`, newest kept)."""
    rows = q("SELECT id, content FROM messages WHERE conversation_id=? AND role='user' AND id>? "
             "ORDER BY id DESC LIMIT ?", (conversation_id, int(after_id), int(limit)))
    return list(reversed(rows))


# ---------- suggested memories ----------

def suggest_checked(conversation_id: str) -> bool:
    return bool(q("SELECT 1 FROM memory_suggest_checks WHERE conversation_id=?", (conversation_id,)))


def suggest_last_checked_msg() -> int:
    """The newest message any check has looked at (0 before the first check)."""
    return int(q("SELECT COALESCE(MAX(last_msg_id), 0) AS m FROM memory_suggest_checks")[0]["m"])


def suggest_mark_checked(conversation_id: str, last_msg_id: int) -> None:
    x("INSERT INTO memory_suggest_checks(conversation_id, last_msg_id, checked_at) VALUES(?,?,?) "
      "ON CONFLICT(conversation_id) DO UPDATE SET last_msg_id=excluded.last_msg_id, checked_at=excluded.checked_at",
      (conversation_id, int(last_msg_id), time.time()))


def suggest_add(fact: str, norm: str, conversation_id: str | None, now: float | None = None) -> int:
    return x("INSERT INTO memory_suggestions(fact, norm, status, conversation_id, created_at) VALUES(?,?,?,?,?)",
             (fact, norm, "pending", conversation_id, time.time() if now is None else now))


def suggest_all() -> list[dict]:
    return q("SELECT * FROM memory_suggestions ORDER BY id")


def suggest_get(sid: int) -> dict | None:
    rows = q("SELECT * FROM memory_suggestions WHERE id=?", (int(sid),))
    return rows[0] if rows else None


def suggest_set_status(sid: int, status: str, now: float | None = None) -> None:
    now = time.time() if now is None else now
    if status == "shown":
        x("UPDATE memory_suggestions SET status=?, shown_at=? WHERE id=?", (status, now, int(sid)))
    else:
        x("UPDATE memory_suggestions SET status=?, decided_at=? WHERE id=?", (status, now, int(sid)))


def suggest_drop_pending(conversation_id: str) -> None:
    """Forget suggestions not yet shown from a conversation (it turned out to carry untrusted text)."""
    x("DELETE FROM memory_suggestions WHERE conversation_id=? AND status='pending'", (conversation_id,))


def history_list(search: str | None = None, limit: int = 50, before: float | None = None) -> list[dict]:
    """Past requests and Atlas's answers, newest first. Each user message is paired with the
    assistant message that names it in reply_to. Rows stored before reply_to existed fall back to
    the unlinked assistant message that follows in the same conversation, before the next request."""
    limit = max(1, min(int(limit or 50), 500))
    sql = ("SELECT u.id, u.conversation_id AS conv, u.content AS request, u.created_at AS at, "
           "a.content AS reply, a.tier AS tier, a.created_at AS reply_at, a.sources AS sources "
           "FROM messages u LEFT JOIN messages a ON a.id = COALESCE("
           "  (SELECT r.id FROM messages r WHERE r.reply_to = u.id AND r.role = 'assistant' ORDER BY r.id LIMIT 1),"
           "  (SELECT m.id FROM messages m WHERE m.conversation_id = u.conversation_id AND m.id > u.id "
           "   AND m.reply_to IS NULL AND m.role = 'assistant' "
           "   AND m.id < COALESCE((SELECT MIN(n.id) FROM messages n WHERE n.conversation_id = u.conversation_id "
           "                        AND n.id > u.id AND n.role = 'user'), 1e18) "
           "   ORDER BY m.id LIMIT 1)) "
           "WHERE u.role = 'user' "
           # A chat deleted in the chat window is gone from History too.
           "AND u.conversation_id NOT IN (SELECT id FROM conversations WHERE deleted = 1)")
    args: list[Any] = []
    if before is not None:
        sql += " AND u.created_at < ?"
        args.append(float(before))
    if search:
        like = _like(search)
        sql += " AND (u.content LIKE ? ESCAPE '\\' OR a.content LIKE ? ESCAPE '\\')"
        args += [like, like]
    sql += " ORDER BY u.id DESC LIMIT ?"
    args.append(limit)
    return q(sql, tuple(args))


SUGGEST_LAST_SHOWN_SETTING = "memory.suggest.last_shown_at"
_history_generation = 0


def history_generation() -> int:
    """Goes up each time History is cleared, so work that read messages before can tell they're gone."""
    return _history_generation


def history_clear() -> int:
    """Forget every conversation, the corrections that quote them, and the action log."""
    global _history_generation
    _history_generation += 1
    n = q("SELECT COUNT(*) AS n FROM messages WHERE role='user'")[0]["n"]
    # The once-a-day limit on suggestion cards must outlive the card being deleted below.
    shown = q("SELECT MAX(shown_at) AS t FROM memory_suggestions WHERE status='shown' AND shown_at IS NOT NULL")
    if shown and shown[0]["t"]:
        prev = get_setting(SUGGEST_LAST_SHOWN_SETTING)
        prev = float(prev) if isinstance(prev, (int, float)) else 0.0
        set_setting(SUGGEST_LAST_SHOWN_SETTING, max(float(shown[0]["t"]), prev))
    x("DELETE FROM messages")
    x("DELETE FROM conversations")
    x("DELETE FROM actions_log")
    x("DELETE FROM corrections")
    # Suggestions not yet answered came from those conversations; answered ones (dismissed) stay,
    # so a dismissed fact is still never suggested again.
    x("DELETE FROM memory_suggestions WHERE status IN ('pending', 'shown')")
    return int(n)


def last_exchange(conversation_id: str) -> dict | None:
    """The newest request in a conversation and the answer to it (reply and tier are None while it's
    still being answered)."""
    rows = q("SELECT id, content FROM messages WHERE conversation_id=? AND role='user' ORDER BY id DESC LIMIT 1",
             (conversation_id,))
    if not rows:
        return None
    ans = q("SELECT content, tier FROM messages WHERE reply_to=? AND role='assistant' ORDER BY id LIMIT 1",
            (rows[0]["id"],))
    return {"request": rows[0]["content"], "reply": ans[0]["content"] if ans else None,
            "tier": ans[0]["tier"] if ans else None}


# ---------- corrections ("no, that's wrong") ----------

CORRECTIONS_KEEP = 500  # older ones are dropped


def correction_add(request: str, reply: str, tier: str | None, correction: str) -> int:
    with _lock:
        cid = x("INSERT INTO corrections(request, reply, tier, correction, created_at) VALUES(?,?,?,?,?)",
                (request[:2000], reply[:4000], tier, correction[:1000], time.time()))
        x("DELETE FROM corrections WHERE id NOT IN (SELECT id FROM corrections ORDER BY id DESC LIMIT ?)",
          (CORRECTIONS_KEEP,))
        return cid


def correction_list(limit: int = 200) -> list[dict]:
    limit = max(1, min(int(limit or 200), CORRECTIONS_KEEP))
    return q("SELECT * FROM corrections ORDER BY created_at DESC, id DESC LIMIT ?", (limit,))


def correction_delete(correction_id: int) -> None:
    x("DELETE FROM corrections WHERE id=?", (correction_id,))


def correction_clear() -> int:
    with _lock:
        n = q("SELECT COUNT(*) AS n FROM corrections")[0]["n"]
        x("DELETE FROM corrections")
        return int(n)


def action_log(tool: str, args: dict, risk: str, result: str | None, ok: bool, initiated_by: str) -> None:
    x("INSERT INTO actions_log(tool, args_json, risk, result, ok, initiated_by, created_at) VALUES(?,?,?,?,?,?,?)",
      (tool, json.dumps(args, default=str)[:4000], risk, (result or "")[:4000], 1 if ok else 0, initiated_by, time.time()))


def action_recent(limit: int = 100) -> list[dict]:
    return q("SELECT * FROM actions_log ORDER BY id DESC LIMIT ?", (limit,))


# ---------- agents ----------

def agent_session_upsert(sid: str, agent: str, cwd: str | None, status: str, last_action: str | None) -> dict:
    # The first folder seen is kept: a session is resumed from the folder it started in, and a
    # `cd` inside the session later must not move it (resume looks the session up by that folder).
    x("INSERT INTO agent_sessions(id, agent, cwd, status, last_action, last_event_at) VALUES(?,?,?,?,?,?) "
      "ON CONFLICT(id) DO UPDATE SET status=excluded.status, cwd=COALESCE(agent_sessions.cwd, excluded.cwd), "
      "last_action=COALESCE(excluded.last_action, agent_sessions.last_action), last_event_at=excluded.last_event_at",
      (sid, agent, cwd, status, last_action, time.time()))
    return q("SELECT * FROM agent_sessions WHERE id=?", (sid,))[0]


def agent_session_get(sid: str) -> dict | None:
    rows = q("SELECT * FROM agent_sessions WHERE id=?", (sid,))
    return rows[0] if rows else None


def agent_session_remove(sid: str) -> None:
    x("DELETE FROM agent_sessions WHERE id=?", (sid,))


# Sessions often end without a Stop or SessionEnd event, so rows would pile up forever.
# A month is long enough to resume a chat or pick its folder again.
AGENT_SESSION_KEEP_S = 30 * 24 * 3600


def agent_sessions(max_age_s: float = 6 * 3600, limit: int = 20) -> list[dict]:
    """The newest sessions seen within max_age_s, at most `limit` of them.
    Also deletes rows older than a month, so the table stays small."""
    now = time.time()
    x("DELETE FROM agent_sessions WHERE last_event_at < ?", (now - AGENT_SESSION_KEEP_S,))
    return q("SELECT * FROM agent_sessions WHERE last_event_at > ? ORDER BY last_event_at DESC LIMIT ?",
             (now - max_age_s, limit))


def agent_recent_dirs(limit: int = 20) -> list[str]:
    """Distinct folders agent sessions ran in, the most recently used first."""
    rows = q("SELECT cwd, MAX(last_event_at) AS t FROM agent_sessions WHERE cwd IS NOT NULL AND cwd != '' "
             "GROUP BY cwd ORDER BY t DESC LIMIT ?", (limit,))
    return [r["cwd"] for r in rows]


def agent_perm_add(pid: str, agent: str, session_id: str | None, tool: str | None, detail: str | None) -> None:
    x("INSERT INTO agent_permissions(id, agent, session_id, tool, detail, created_at) VALUES(?,?,?,?,?,?)",
      (pid, agent, session_id, tool, detail, time.time()))


def agent_perm_decide(pid: str, decision: str, decided_from: str) -> None:
    x("UPDATE agent_permissions SET decision=?, decided_from=? WHERE id=?", (decision, decided_from, pid))
