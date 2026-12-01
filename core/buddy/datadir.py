"""Where the core keeps its data (database, key, log), and the move to the Atlas folder.

The assistant was called Buddy, and the dev copy kept its data in %LOCALAPPDATA%\\Buddy. It is Atlas now, and the
dev copy's folder is %LOCALAPPDATA%\\AtlasDev (folders.json "dev"; not %LOCALAPPDATA%\\Atlas, where the per-user
installer puts the installed app, and not AtlasData, the installed app's own data). On the first start after the
rename the core copies the old folder over, then uses the copy; the old folder stays as it was, as a backup.

Standard library only: the hook relays and the MCP server read the folder through this file without loading
the rest of the core.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
import time
from pathlib import Path

_FOLDERS = json.loads(Path(__file__).with_name("folders.json").read_text(encoding="utf-8"))
FOLDER = _FOLDERS["dev"]
LEGACY_FOLDER = _FOLDERS["dev_legacy"]
INSTALLED_FOLDER = _FOLDERS["installed"]
INSTALL_FOLDER = _FOLDERS["install"]

# Written into the new folder once the copy is complete; its presence means "moved" (the notch checks it too).
MOVED_MARKER = _FOLDERS["moved_marker"]
# Left in the old folder, for whoever opens it.
LEFT_NOTE = "MOVED TO ATLAS.txt"
DB_NAME = "buddy.db"
_PARTIAL = ".partial"

log = logging.getLogger("buddy.datadir")


def _local() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home())


def default_dir() -> Path:
    return _local() / FOLDER


def legacy_dir() -> Path:
    return _local() / LEGACY_FOLDER


def _same(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (OSError, ValueError):
        return False


def moved(new: Path | None = None) -> bool:
    return ((new or default_dir()) / MOVED_MARKER).exists()


def resolve(env: dict | None = None) -> Path:
    """The data folder: BUDDY_DATA_DIR, else %LOCALAPPDATA%\\AtlasDev.

    Things set up before the rename still name the old folder in BUDDY_DATA_DIR (Claude Code's MCP entry, for one):
    once its data was moved, they get the new folder too, so nothing keeps writing into the backup."""
    env = os.environ if env is None else env
    raw = env.get("BUDDY_DATA_DIR")
    if raw:
        p = Path(raw)
        if _same(p, legacy_dir()) and moved():
            return default_dir()
        return p
    return default_dir()


def resolve_for_reading(env: dict | None = None) -> Path:
    """For the relays and the MCP server, which only read the key: the old folder while the move hasn't happened
    yet (an old core still running), so they keep working through the switch."""
    d = resolve(env)
    if _same(d, default_dir()) and not moved(d) and (legacy_dir() / "token").exists():
        return legacy_dir()
    return d


def _has_data(d: Path) -> bool:
    return d.is_dir() and ((d / DB_NAME).exists() or (d / "token").exists())


def needs_move(target: Path) -> bool:
    """The default folder, not moved into yet, and the old one has data in it.

    "Not moved into" rather than "not there": a tool run before the core's first start after the rename (a test,
    a command-line helper) may have made the new folder with an empty database already. That one is set aside,
    not used (move)."""
    return _same(target, default_dir()) and not moved(target) and _has_data(legacy_dir())


def _is_link(p: Path) -> bool:
    try:
        return p.is_symlink() or os.path.isjunction(p)
    except OSError:
        return True


def _copy_tree(src: Path, dst: Path, left: list[str]) -> None:
    """Copies files and folders. Never follows a link or junction (a build's node_modules), and leaves out git
    worktrees (a build of Atlas itself): their .git file names the old place, and a copy would be a stray checkout.
    Those stay in the old folder."""
    dst.mkdir(parents=True, exist_ok=True)
    for entry in sorted(src.iterdir()):
        target = dst / entry.name
        if _is_link(entry):
            left.append(str(entry))
            continue
        if entry.is_dir():
            if (entry / ".git").exists():
                left.append(str(entry))
                continue
            _copy_tree(entry, target, left)
        elif entry.is_file():
            shutil.copy2(entry, target)


def _copy_db(src: Path, dst: Path) -> None:
    """SQLite's online backup: a consistent copy even with a write-ahead log beside it, or a core still running."""
    source = None
    try:
        source = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True, timeout=30)
        source.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.OperationalError:
        if source is not None:
            source.close()
        source = sqlite3.connect(str(src), timeout=30)  # read only can't open some write-ahead logs
    try:
        dest = sqlite3.connect(str(dst))
        try:
            source.backup(dest)
            ok = dest.execute("PRAGMA quick_check").fetchone()[0]
            if ok != "ok":
                raise sqlite3.DatabaseError(f"the copy failed its check: {ok}")
        finally:
            dest.close()
    finally:
        source.close()


def move(target: Path) -> str:
    """Copy the old folder into `target`, then switch: the copy is made beside it and renamed into place only once
    it is complete, so a failed or interrupted move leaves no half folder. The old folder is not changed, except
    for a note saying where the data went. Raises on failure (the caller then keeps using the old folder)."""
    old = legacy_dir()
    tmp = target.with_name(target.name + _PARTIAL)
    if tmp.exists():
        shutil.rmtree(tmp, ignore_errors=True)
    aside = None
    if target.exists():
        # Made before the move by something that found no data (see needs_move): kept, out of the way.
        aside = target.with_name(f"{target.name}.before-move-{time.strftime('%Y%m%d-%H%M%S')}")
        os.replace(target, aside)
    left: list[str] = []
    try:
        tmp.mkdir(parents=True)
        for entry in sorted(old.iterdir()):
            name = entry.name
            if name in (DB_NAME, DB_NAME + "-wal", DB_NAME + "-shm", LEFT_NOTE, MOVED_MARKER):
                continue
            if _is_link(entry) or (entry.is_dir() and (entry / ".git").exists()):
                left.append(str(entry))
            elif entry.is_dir():
                _copy_tree(entry, tmp / name, left)
            elif entry.is_file():
                shutil.copy2(entry, tmp / name)
        if (old / DB_NAME).exists():
            _copy_db(old / DB_NAME, tmp / DB_NAME)
        (tmp / MOVED_MARKER).write_text(json.dumps(
            {"from": str(old), "at": time.strftime("%Y-%m-%d %H:%M:%S"), "left_behind": left}, indent=2),
            encoding="utf-8")
        os.replace(tmp, target)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        if aside is not None and not target.exists():
            os.replace(aside, target)
        raise
    try:
        (old / LEFT_NOTE).write_text(
            f"Buddy is called Atlas now. On {time.strftime('%d %b %Y')} its data was copied to\r\n{target}\r\n"
            "and Atlas uses that copy. This folder is kept as it was, as a backup: you can delete it once Atlas "
            "has run well for a while.\r\n", encoding="utf-8")
    except OSError:
        pass
    note = f"moved the data from {old} to {target}"
    if left:
        note += f" (left in the old folder: {', '.join(Path(p).name for p in left)})"
    if aside is not None:
        note += f"; a folder made there before the move was set aside as {aside.name}"
    return note
