"""Open, close and focus apps.

The app index comes from the Start menu (Get-StartApps), which covers classic and
Store apps alike; launching through shell:AppsFolder works for both.

Each tool checks its own work before it answers: open waits for the app's window, close waits for
the windows to go (and says when a "save changes?" prompt keeps one open), focus checks what is in
front. Nothing is called done that wasn't seen done.
"""

from __future__ import annotations

import ctypes
import difflib
import json
import re
import subprocess
import threading
import time

import psutil
import win32con
import win32gui

from .. import db
from .registry import ToolError, tool
from .windows import Win, bring_to_front, in_front, list_windows, match_windows, wait_for

# How long open_app waits for the app's window. A cold start of a big app here took 3-5 s.
OPEN_TIMEOUT = 8.0
# How long close_app waits for the windows to go before it looks for a reason they stayed.
CLOSE_TIMEOUT = 3.0

# Spoken name -> process name, for apps whose exe name differs from what people say.
PROC_ALIASES = {
    "vs code": "code", "vscode": "code", "visual studio code": "code", "code": "code",
    "word": "winword", "microsoft word": "winword", "excel": "excel", "powerpoint": "powerpnt",
    "outlook": "olk", "edge": "msedge", "microsoft edge": "msedge", "chrome": "chrome", "google chrome": "chrome",
    "file explorer": "explorer", "explorer": "explorer", "files": "explorer", "terminal": "windowsterminal",
    "task manager": "taskmgr", "calculator": "calculatorapp", "settings": "systemsettings",
    "spotify": "spotify", "discord": "discord", "whatsapp": "whatsapp", "teams": "ms-teams",
    "notepad": "notepad", "paint": "mspaint", "cursor": "cursor", "claude": "claude",
}
PRONOUNS = {"it", "this", "that", "them", "these", "those", "everything", "all"}

# Never kill these: they would take the desktop or Atlas down with them.
PROTECTED_PROCS = {"explorer", "dwm", "winlogon", "csrss", "lsass", "services", "svchost", "python", "uv",
                   "buddy-island", "atlas"}

# The Start menu's apps, read by PowerShell (about 2 s) in a thread of its own: once at start, then again every
# INDEX_FRESH seconds while the old list keeps serving. Parsing a request never waits for PowerShell.
INDEX_FRESH = 600
RETRY_AFTER = 60  # a failed read is not tried again sooner
# With no list read yet (only in the first seconds after the core starts, as preload reads it), the event loop waits at
# most this long for it, rather than answer "open spotify" without knowing Spotify is installed; a worker thread longer.
FIRST_WAIT_LOOP = 2.0
_index: list[dict] = []
_index_at = 0.0
_failed_at = 0.0
_index_lock = threading.Lock()
_loading: threading.Thread | None = None
_loaded = threading.Event()
_loaded.set()


def _read_start_menu() -> list[dict] | None:
    """The Start menu's apps (Name, AppID), or None when PowerShell couldn't say."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        data = json.loads(out.stdout or "")
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None
    found = [d for d in (data if isinstance(data, list) else [data]) if isinstance(d, dict) and d.get("Name") and d.get("AppID")]
    return found or None


def _refresh() -> None:
    global _index, _index_at, _failed_at, _loading
    found = _read_start_menu()
    with _index_lock:
        if found:
            _index, _index_at = found, time.time()
        else:
            _failed_at = time.time()
        _loading = None
    _loaded.set()


def _start_refresh() -> None:
    global _loading
    with _index_lock:
        if _loading is not None or time.time() - _failed_at < RETRY_AFTER:
            return
        _loaded.clear()
        _loading = threading.Thread(target=_refresh, name="start-menu", daemon=True)
        _loading.start()


def _on_event_loop() -> bool:
    import asyncio

    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


def _load_index() -> list[dict]:
    if _index and time.time() - _index_at < INDEX_FRESH:
        return _index
    _start_refresh()
    if _index:
        return _index  # the old list while the new one loads
    # Nothing read yet: a tool's thread waits for the first read, the event loop (parsing) only a moment.
    _loaded.wait(FIRST_WAIT_LOOP if _on_event_loop() else 35)
    return _index


def preload() -> None:
    """Read the Start menu now, in the background, so the first request finds the list ready."""
    _start_refresh()


# Spoken name -> the app's Start-menu name, for names that don't look like it ("vs code" scores well under
# the cut-off against "Visual Studio Code"). Looked up before the fuzzy match; the user's own aliases come first.
SPOKEN_NAMES = {
    "vs code": "visual studio code", "vscode": "visual studio code", "vs-code": "visual studio code",
    "visual code": "visual studio code", "ms word": "word", "ms excel": "excel", "ms powerpoint": "powerpoint",
    "ppt": "powerpoint", "ms edge": "microsoft edge", "ms teams": "microsoft teams",
    # Near names used to win here: "files" opened "Filee", "cmd" opened "Git CMD".
    "files": "file explorer", "my files": "file explorer", "file manager": "file explorer",
    "windows explorer": "file explorer", "explorer": "file explorer", "cmd": "command prompt",
    "command line": "command prompt", "my computer": "this pc", "this computer": "this pc", "computer": "this pc",
    "calc": "calculator",
    "store": "microsoft store", "app store": "microsoft store", "windows store": "microsoft store",
    "edge": "microsoft edge", "chrome": "google chrome", "notepad plus plus": "notepad++",
    "control panel": "control panel", "task manager": "task manager", "whatsapp desktop": "whatsapp",
}
# Said for a website, never an app with a near name: "google" is not Google Chrome, "whatsapp web" not the app.
NOT_APPS = {"google", "the internet", "internet", "web", "the web", "browser", "web browser"}


def _found(app: dict, match: str) -> dict:
    """A copy of the Start-menu entry, with how sure the match is: "exact" (its own name, or a name we know for it),
    "close" (its name starts or ends with the words said, or has them as a word) or "guess" (only alike)."""
    return {**app, "Match": match}


def resolve_app(name: str) -> dict | None:
    """Best Start-menu match for a spoken app name, with "Match" saying how sure it is."""
    try:
        aliases = db.get_setting("aliases") or {}
    except Exception:
        aliases = {}
    said = " ".join(str(name or "").lower().split())
    q = " ".join(str(aliases.get(said, said)).lower().split())
    q = re.sub(r" (?:app|application|program|browser)$", "", q) or q
    index = _load_index()
    exact = next((a for a in index if a["Name"].lower() == q), None)
    if exact is not None:
        return _found(exact, "exact")
    from .browser import SITES

    if q in NOT_APPS or q in SITES or re.search(r"\b(?:web|website|site)$|\.(?:com|in|org|net|io|ai)$", q):
        return None  # a website: "open google" opens the site
    if q in SPOKEN_NAMES:
        app, score = _best_match(SPOKEN_NAMES[q])
        if app is not None and score >= 0.6:
            return _found(app, "exact")
    if q in PROC_ALIASES:
        app = _by_program(PROC_ALIASES[q], index)
        if app is not None:
            return _found(app, "exact")
    if len(q) < 3 or q in PRONOUNS:
        return None  # exact names only
    best, best_s, how = _best_match(q, with_how=True)
    return _found(best, how) if best is not None and best_s >= 0.6 else None


def _by_program(proc: str, index: list[dict]) -> dict | None:
    """The entry whose ID names this program ("msedge" in "MSEdge", "explorer" in "Microsoft.Windows.Explorer")."""
    pat = re.compile(rf"(?:^|[\\.!_]){re.escape(proc)}(?:\.exe)?(?:$|[\\.!_])", re.I)
    found = [a for a in index if _exe_of(a) == proc or pat.search(str(a.get("AppID") or ""))]
    found.sort(key=lambda a: any(w in a["Name"].lower() for w in ("uninstall", "help", "readme")))
    return found[0] if found else None


def _best_match(q: str, with_how: bool = False):
    """The Start-menu entry that fits `q` best, with its score (0 to 1), and with_how: "exact", "close" or "guess"."""
    apps = _load_index()
    best, best_s, best_how = None, 0.0, "guess"
    for a in apps:
        n = a["Name"].lower()
        how = "close"
        if n == q:
            s, how = 1.0, "exact"
        elif n.startswith(q + " ") or n.endswith(" " + q):
            s = 0.92
        elif q in n.split():
            s = 0.88
        elif re.search(r"(?:^|[\s._-])" + re.escape(q), n):
            # Only at the start of a word: "over" must not pick "Recovery Drive".
            s = 0.8 - min(len(n) - len(q), 30) / 200
        else:
            s, how = difflib.SequenceMatcher(None, q, n).ratio() * 0.85, "guess"
        # Prefer real apps over uninstallers, help files and docs.
        if any(w in n for w in ("uninstall", "help", "readme", "documentation", "release notes")):
            s -= 0.3
        if s > best_s:
            best, best_s, best_how = a, s, how
    return (best, best_s, best_how) if with_how else (best, best_s)


@tool("open_app", "Open (launch) an installed app by name, e.g. 'chrome', 'spotify', 'notepad', 'vs code'.",
      {"name": {"type": "string", "description": "App name as the user said it"}}, ["name"])
def open_app(name: str) -> str:
    app = resolve_app(name)
    if app is None:
        raise ToolError(f"I couldn't find an app called '{name}'")
    mine = belongs_to(name, app)
    before = {w.hwnd for w in list_windows(frames=True)}
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['AppID']}"], creationflags=subprocess.CREATE_NO_WINDOW)
    if wait_for(lambda: _shown(mine, before), OPEN_TIMEOUT, 0.25):
        return f"Opened {app['Name']}"
    if _running(name, app):
        # Some apps start in the tray, or are still loading: it runs, but nothing showed to say it opened.
        return f"I tried to open {app['Name']}. It's running, but no window showed up"
    raise ToolError(f"{app['Name']} didn't open")


def _exe_of(app: dict) -> str:
    """The program a Start-menu entry runs, when its ID names one ("...\\Notepad++\\notepad++.exe")."""
    m = re.search(r"([^\\/]+)\.exe$", str(app.get("AppID") or ""), re.I)
    return m.group(1).lower() if m else ""


def belongs_to(name: str, app: dict | None):
    """A test for "this window is that app's": by program name, by the exe the Start menu runs, or by the
    app's name in the title (Store apps all run in ApplicationFrameHost, so their title is all there is)."""
    q = _proc_query(name).replace(" ", "")
    exe = _exe_of(app) if app else ""
    label = (app or {}).get("Name", "").lower()
    # A title match must be the whole name ("Notepad" in "Untitled - Notepad"), and never a short one.
    in_title = re.compile(rf"(?<!\w){re.escape(label)}(?!\w)", re.I) if len(label) >= 4 else None

    def test(w: Win) -> bool:
        proc = w.proc.removesuffix(".exe")
        if proc == q or (len(q) >= 3 and proc.startswith(q)) or (exe and proc == exe):
            return True
        frame = proc in ("applicationframehost", "systemsettings")
        return bool(in_title and (frame or proc not in _BROWSERS) and in_title.search(w.title))
    return test


# A page title names whatever it likes: "Notepad tips - Google Chrome" is not Notepad.
_BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc"}


def _shown(mine, before: set[int]) -> Win | None:
    """The app's window, once a new one appeared or one of its windows came to the front."""
    wins = [w for w in list_windows(frames=True) if mine(w)]
    for w in wins:
        if w.hwnd not in before:
            return w
    for w in wins:
        if in_front(w.hwnd):
            return w
    return None


def _running(name: str, app: dict | None) -> bool:
    q = _proc_query(name).replace(" ", "")
    exe = _exe_of(app) if app else ""
    for p in psutil.process_iter(["name"]):
        proc = (p.info["name"] or "").lower().removesuffix(".exe")
        if proc and (proc == q or proc == exe):
            return True
    return False


def app_label(spoken: str, window_title: str) -> str:
    """A natural name for replies: the Start-menu name when known, else the spoken one."""
    app = resolve_app(spoken)
    return app["Name"] if app else spoken.strip().title()


def _proc_query(name: str) -> str:
    aliases = db.get_setting("aliases") or {}
    n = aliases.get(name.lower().strip(), name).lower().strip()
    return PROC_ALIASES.get(n, n)


def _close_risk(args: dict) -> str:
    return "confirm" if args.get("force") else "safe"


@tool("close_app", "Close an open app (all its windows). Use force only if a normal close did not work.",
      {"name": {"type": "string"}, "force": {"type": "boolean", "description": "Kill the process (unsaved work is lost)"}},
      ["name"], risk_fn=_close_risk,
      summary_fn=lambda a: f"Force-quit {a.get('name')} (unsaved work will be lost)")
def close_app(name: str, force: bool = False) -> str:
    q = _proc_query(name)
    wins = match_windows(q)
    if not wins:
        raise ToolError(f"{name} doesn't seem to be open")
    # Closing is only as precise as the match. The app's own name closes the app. Words that only
    # appear in a window title ("pain" in a page title) close just that window, and a fuzzy guess
    # closes nothing: a loose name from an AI must never shut a whole browser.
    proc = wins[0].proc.removesuffix(".exe")
    by_name = q == proc or (len(q) >= 3 and (proc.startswith(q) or q in proc.split()))
    if not by_name:
        in_title = [w for w in wins if re.search(rf"(?<!\w){re.escape(q)}(?!\w)", w.title, re.I)]
        if not in_title:
            raise ToolError(f"I couldn't find an app called {name}")
        if force:
            raise ToolError(f"I'll only force-quit an app by its own name, not by a window title ({name})")
        win32gui.PostMessage(in_title[0].hwnd, win32con.WM_CLOSE, 0, 0)
        stuck = _still_open([in_title[0]])
        if stuck:
            return _why_open(stuck, "the window")
        return f"Closed the window “{in_title[0].title[:60]}”"
    if force:
        if proc in PROTECTED_PROCS:
            raise ToolError(f"I won't force-quit {proc}; it is part of Windows or Atlas")
        killed: list[psutil.Process] = []
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower().removesuffix(".exe") == proc:
                try:
                    p.kill()
                    killed.append(p)
                except psutil.Error:
                    pass
        if not killed:
            return f"{name} wasn't running"
        _, alive = psutil.wait_procs(killed, timeout=CLOSE_TIMEOUT)
        if alive:
            raise ToolError(f"I tried to force-quit {name}, but it's still running")
        return f"Force-quit {name}"
    # Graceful: ask every window of that process to close, like clicking X.
    targets = [w for w in list_windows() if w.proc.removesuffix(".exe") == proc] if proc != "explorer" else wins
    for w in targets:
        win32gui.PostMessage(w.hwnd, win32con.WM_CLOSE, 0, 0)
    label = app_label(name, wins[0].title)
    stuck = _still_open(targets)
    if stuck:
        return _why_open(stuck, label)
    return f"Closed {label}"


def _open(w) -> bool:
    return bool(win32gui.IsWindow(w.hwnd) and win32gui.IsWindowVisible(w.hwnd))


def _still_open(targets: list) -> list:
    """The windows that are still there after a close, or [] once they have all gone."""
    if wait_for(lambda: not any(_open(w) for w in targets), CLOSE_TIMEOUT, 0.2):
        return []
    return [w for w in targets if _open(w)]


def _why_open(stuck: list, label: str) -> str:
    """Said when a close didn't close: usually the app is asking about unsaved work."""
    if any(_asks_to_save(w.hwnd) for w in stuck):
        return f"{label} is asking whether to save your changes, so it's still open"
    return f"I asked {label} to close, but it's still open"


# Every "save changes?" prompt has one of these; an ordinary Save button on a toolbar is not a prompt.
_SAVE_BUTTONS = re.compile(r"(?:don'?t save|do not save|discard(?: changes)?|close without saving)", re.I)


def _asks_to_save(hwnd: int) -> bool:
    """A dialog in front of the window: its own popup, or a prompt drawn inside it (Windows 11 Notepad
    does that) with a Don't save button."""
    try:
        popup = ctypes.windll.user32.GetLastActivePopup(hwnd)
        if popup and popup != hwnd and win32gui.IsWindowVisible(popup):
            return True
    except Exception:
        pass
    try:
        from . import screen
        return screen.has_button(hwnd, _SAVE_BUTTONS)
    except Exception:
        return False


@tool("focus_app", "Bring an app that is already open to the front; opens it if it is not running.",
      {"name": {"type": "string"}}, ["name"])
def focus_app(name: str) -> str:
    wins = match_windows(_proc_query(name))
    if wins:
        if not bring_to_front(wins[0]):
            raise ToolError(f"I tried, but Windows kept another window in front of {wins[0].label}")
        return f"Switched to {wins[0].label}"
    return open_app(name)


@tool("list_running_apps", "List the app windows that are currently open.")
def list_running_apps() -> list[dict]:
    return [w.as_dict() for w in list_windows()]
