"""Windows Settings pages by name, and searching inside the app the user named.

"open bluetooth settings" opens that page (ms-settings:bluetooth), and the tool says it did only once the Settings
window shows.

app_search("whatsapp", "rahul") searches inside the app named, never on Google instead. Each app is searched the way
it searches best: Spotify, Settings, File Explorer and the Microsoft Store by links of their own, VS Code by its
file search (Ctrl+P), a site by its search page, and any other app by typing in its own search box, found and checked
through UI Automation. When an app has no search box Atlas can find, it says so.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import time
import urllib.parse

from . import registry
from .registry import ToolError, current_call, tool

# Settings pages as people say them -> the page's link.
SETTINGS_PAGES = {
    "bluetooth": "bluetooth", "bluetooth and devices": "bluetooth", "devices": "bluetooth",
    "connected devices": "connecteddevices", "wifi": "network-wifi", "wi-fi": "network-wifi", "wi fi": "network-wifi",
    "wireless": "network-wifi", "network": "network", "internet": "network", "network and internet": "network",
    "ethernet": "network-ethernet", "vpn": "network-vpn", "proxy": "network-proxy", "hotspot": "network-mobilehotspot",
    "mobile hotspot": "network-mobilehotspot", "airplane mode": "network-airplanemode",
    "flight mode": "network-airplanemode", "display": "display", "screen": "display", "brightness": "display",
    "resolution": "display", "night light": "nightlight", "sound": "sound", "audio": "sound", "volume": "sound",
    "notifications": "notifications", "focus": "focus", "do not disturb": "quiethours",
    "power": "powersleep", "power and battery": "batterysaver", "battery": "batterysaver",
    "battery saver": "batterysaver", "sleep": "powersleep", "storage": "storagesense", "multitasking": "multitasking",
    "clipboard": "clipboard", "about": "about", "system info": "about", "pc name": "about", "apps": "appsfeatures",
    "installed apps": "appsfeatures", "apps and features": "appsfeatures", "programs": "appsfeatures",
    "default apps": "defaultapps", "startup apps": "startupapps", "startup": "startupapps",
    "windows update": "windowsupdate", "update": "windowsupdate", "updates": "windowsupdate",
    "personalization": "personalization", "personalisation": "personalization",
    "background": "personalization-background", "wallpaper": "personalization-background", "themes": "themes",
    "theme": "themes", "colors": "colors", "colours": "colors", "dark mode": "colors", "lock screen": "lockscreen",
    "taskbar": "taskbar", "start menu": "personalization-start", "fonts": "fonts", "privacy": "privacy",
    "privacy and security": "privacy", "microphone": "privacy-microphone", "mic": "privacy-microphone",
    "camera": "privacy-webcam", "webcam": "privacy-webcam", "location": "privacy-location",
    "accounts": "yourinfo", "your info": "yourinfo", "sign in options": "signinoptions", "sign-in options": "signinoptions",
    "date and time": "dateandtime", "time and date": "dateandtime", "date": "dateandtime", "time": "dateandtime",
    "language": "regionlanguage", "region": "regionlanguage", "language and region": "regionlanguage",
    "keyboard": "typing", "typing": "typing", "mouse": "mousetouchpad", "touchpad": "devices-touchpad",
    "printers": "printers", "printer": "printers", "printers and scanners": "printers", "gaming": "gaming-gamebar",
    "game mode": "gaming-gamemode", "accessibility": "easeofaccess", "ease of access": "easeofaccess",
    "speech": "speech", "backup": "backup", "recovery": "recovery", "activation": "activation",
    "developer": "developers", "for developers": "developers", "developer mode": "developers",
    "windows security": "windowsdefender", "security": "windowsdefender", "phone": "mobile-devices",
    "mobile devices": "mobile-devices", "troubleshoot": "troubleshoot",
}


def settings_page(said: str) -> str | None:
    """The link of the Settings page said ("Bluetooth" -> "ms-settings:bluetooth"), or None."""
    s = " ".join(re.sub(r"[^\w\s-]", " ", str(said or "").lower()).split())
    s = re.sub(r"^(?:the|my|windows|system|pc|laptop)\s+(?=\w)", "", s)
    s = re.sub(r"\s+(?:settings?|page|options?)$", "", s)
    page = SETTINGS_PAGES.get(s) or SETTINGS_PAGES.get(s.replace(" & ", " and "))
    return f"ms-settings:{page}" if page else None


def _launch(uri: str) -> None:
    """A Windows link (ms-settings:, search-ms:, ms-windows-store:) through Explorer: one argument, never a shell."""
    subprocess.Popen(["explorer.exe", uri], creationflags=subprocess.CREATE_NO_WINDOW)


SHOW_TIMEOUT = 6.0


async def _window_shows(test, timeout: float | None = None) -> bool:
    """True once the window in front passes the test (a process and a title)."""
    from .windows import foreground_window

    end = time.monotonic() + (SHOW_TIMEOUT if timeout is None else timeout)
    while True:
        try:
            w = foreground_window()
        except Exception:
            w = None
        if w is not None and test(w):
            return True
        if time.monotonic() >= end:
            return False
        await asyncio.sleep(0.3)


def _is_settings(w) -> bool:
    return w.proc == "systemsettings.exe" or (w.proc == "applicationframehost.exe" and w.title.strip() == "Settings")


@tool("open_settings", "Open a Windows Settings page by name: bluetooth, wifi, network, display, sound, notifications, "
      "battery, storage, apps, default apps, startup apps, windows update, personalization, background, themes, colors, "
      "lock screen, taskbar, privacy, microphone, camera, location, accounts, date and time, language, keyboard, mouse, "
      "touchpad, printers, vpn, hotspot, airplane mode, night light, accessibility, about...",
      {"page": {"type": "string", "description": "The page, e.g. 'bluetooth' or 'windows update'"}}, ["page"])
async def open_settings(page: str) -> str:
    uri = settings_page(page)
    if uri is None:
        raise ToolError(f"I don't know a Settings page called {page}")
    label = str(page).strip()
    label = re.sub(r"\s+settings?$", "", label, flags=re.I) or "the"
    await asyncio.to_thread(_launch, uri)
    if await _window_shows(_is_settings):
        return f"Opened {label} settings"
    return f"I tried to open {label} settings"


# ================================================================== searching inside an app
# Apps searched by a link of their own or a key, by the names people call them.
_SPOTIFY = {"spotify"}
_SETTINGS = {"settings", "windows settings", "setting", "system settings"}
_EXPLORER = {"file explorer", "explorer", "files", "my files", "file manager", "windows explorer", "this pc",
             "my computer", "computer"}
_STORE = {"microsoft store", "store", "windows store", "app store", "ms store"}
_VSCODE = {"vs code", "vscode", "visual studio code", "code", "vs-code", "visual code"}
MAX_QUERY = 200


def _plain(app: str) -> str:
    n = " ".join(str(app or "").lower().split())
    return re.sub(r"^(?:the|my) (?=\w)|\s+(?:app|application|website|site)$", "", n).strip() or n


def kind(app: str) -> str:
    """How an app is searched: "spotify", "settings", "explorer", "store", "vscode", "site" or "app" (its search box)."""
    n = _plain(app)
    for name, names in (("spotify", _SPOTIFY), ("settings", _SETTINGS), ("explorer", _EXPLORER), ("store", _STORE),
                        ("vscode", _VSCODE)):
        if n in names:
            return name
    from . import apps, browser

    if browser.engine_key(n):
        found = apps.resolve_app(n)
        if found is None or found.get("Match") == "guess":
            return "site"  # no app of that name: the site's own search
    return "app"


def types_keys(args: dict) -> bool:
    """Whether this search types on the laptop (a search box or Ctrl+P), rather than opening a link: from the phone,
    that follows the same switch as tapping and typing (registry.INPUT_TOOLS)."""
    k = kind(str(args.get("app") or ""))
    return k in ("app", "vscode") or (k == "settings" and settings_page(str(args.get("query") or "")) is None)


registry.INPUT_WHEN["app_search"] = types_keys


def _label(app: str, found: dict | None = None) -> str:
    if found and found.get("Name"):
        return str(found["Name"])
    n = _plain(app)
    return {"vs code": "VS Code", "vscode": "VS Code"}.get(n, n[:1].upper() + n[1:])


def _risk(args: dict) -> str:
    """Searching is everyday. Typing in a window where Enter could run something (a terminal, the Run box) asks."""
    if kind(str(args.get("app") or "")) != "app":
        return "safe"
    found = None
    try:
        found = _app_window(str(args.get("app") or ""))
    except Exception:
        pass
    from .input import TERMINAL_PROCS

    return "confirm" if found is not None and found[0].proc in TERMINAL_PROCS else "safe"


def _summary(args: dict) -> str:
    return f"Search in {args.get('app', '')}:\n{args.get('query', '')}"


def _app_window(app: str):
    """(The app's window, the name that finds it) by its spoken name or its program's ("vs code" -> code.exe); None
    when it isn't open. A browser showing a page of that name ("WhatsApp - Google Chrome") is not the app."""
    from . import apps, windows

    wins = windows.list_windows(frames=True)
    for name in dict.fromkeys([app, apps._proc_query(app)]):
        found = windows.match_windows(name, wins) if name else []
        found = [w for w in found if w.proc.removesuffix(".exe") not in apps._BROWSERS
                 or w.proc.removesuffix(".exe").startswith(name.lower().replace(" ", ""))]
        if found:
            return found[0], name
    return None


def _ensure_open(app: str):
    """The app's window, opening the app first when it isn't open. On a worker thread."""
    from . import apps
    from .windows import wait_for

    found = _app_window(app)
    if found is not None:
        return found
    if apps.resolve_app(app) is None:
        raise ToolError(f"I couldn't find an app called {app}")
    apps.open_app(app)  # waits for its window, or says why not
    found = wait_for(lambda: _app_window(app), 3.0, 0.25)
    if not found:
        raise ToolError(f"I opened {app}, but couldn't find its window")
    return found


# Names of a search box as apps write them: "Search", "Search or start a new chat", "Find a setting".
_BOXES = ("search", "find a setting", "find", "filter")


def _type_in_search_box(app: str, query: str, label: str) -> str:
    """Types the words in the app's own search box (UI Automation finds it by its name, and checks they went in).
    No Enter is pressed: the box shows its results, and nothing is opened or sent."""
    from . import screen

    _, where = _ensure_open(app)
    call = current_call.get()
    if call is not None:
        call.acted = True
    for field in _BOXES:
        try:
            said = screen.type_into(query, field=field, app=where)
        except ToolError as e:
            if "couldn't find" in str(e):
                continue
            raise
        if said.startswith("Typed it"):
            return f"I typed {query} in {label}'s search box"
        return f"I tried typing {query} in {label}'s search box, but couldn't check it went in"
    raise ToolError(f"I opened {label}, but couldn't find a search box there")


# VS Code's file search (Ctrl+P), as its box names itself.
_QUICK_OPEN = ("search files by name", "search files", "go to file", "quick open", "type the name of a file")


def _vscode_search(query: str) -> str:
    """VS Code's file search: Ctrl+P, then the words in its box, checked there. No Enter: nothing opens by itself."""
    from . import screen, windows
    from .input import press_keys, wait_for_modifiers_released

    w, _ = _ensure_open("vs code")
    screen._refuse_if_locked("type")
    if not windows.bring_to_front(w):
        raise ToolError("I couldn't bring VS Code to the front to search there")
    call = current_call.get()
    if call is not None:
        if call.stopped:
            raise ToolError("stopped")
        call.acted = True
    wait_for_modifiers_released()
    if not windows.in_front(w.hwnd):
        raise ToolError("VS Code lost the front before I searched, so I stopped")
    press_keys("ctrl+p")
    time.sleep(0.4)
    for field in _QUICK_OPEN:
        try:
            said = screen.type_into(query, field=field, app="code")
        except ToolError as e:
            if "couldn't find" in str(e):
                continue
            raise
        return f"I typed {query} in VS Code's file search" if said.startswith("Typed it") \
            else f"I tried typing {query} in VS Code's file search, but couldn't check it went in"
    raise ToolError("I opened VS Code's file search, but couldn't find its box to type in")


def _explorer_link(query: str) -> str:
    home = os.path.expanduser("~")
    return ("search-ms:query=" + urllib.parse.quote(query, safe="") + "&crumb=location:"
            + urllib.parse.quote(home, safe=""))


def _is_explorer_search(w) -> bool:
    return w.proc == "explorer.exe" and bool(re.search(r"search results", w.title, re.I))


def _is_store(w) -> bool:
    return bool(re.search(r"microsoft store", w.title, re.I)) and \
        w.proc in ("applicationframehost.exe", "winstore.app.exe", "microsoftstore.exe")


@tool("app_search", "Search inside the app or site the user named, never on Google instead: Spotify, Settings, File "
      "Explorer, Microsoft Store, VS Code (its file search), WhatsApp or any app with a search box, or a site like "
      "Flipkart or YouTube. It opens the app when needed and checks the words went in. Use it for 'search X in Y', "
      "'open Y and search X', 'Y pe X search karo'.",
      {"app": {"type": "string", "description": "The app or site as the user named it, e.g. 'whatsapp', 'settings'"},
       "query": {"type": "string", "description": "What to search for in it"}},
      ["app", "query"], risk="confirm", risk_fn=_risk, summary_fn=_summary, basic=True)
async def app_search(app: str, query: str = "") -> str:
    q = re.sub(r"[\x00-\x1f]", " ", " ".join(str(query or "").split())).strip(" \"'“”")[:MAX_QUERY]
    name = str(app or "").strip()
    if not name:
        raise ToolError("Which app should I search in?")
    k = kind(name)
    if not q:
        from . import apps

        found = apps.resolve_app(name)
        raise ToolError(f"What should I search for in {_label(name, found if found and found.get('Match') != 'guess' else None)}?")
    call = current_call.get()
    if k == "spotify":
        from . import spotify

        return await spotify.spotify_search(q)
    if k == "site":
        from . import browser

        return await browser.web_search(q, browser.engine_key(_plain(name)) or "google")
    if k == "settings":
        if settings_page(q):
            return await open_settings(q)
        await asyncio.to_thread(_launch, "ms-settings:")
        await _window_shows(_is_settings)
        return await asyncio.to_thread(_type_in_search_box, "settings", q, "Settings")
    if k in ("explorer", "store"):
        if call is not None:
            call.acted = True
        if k == "explorer":
            await asyncio.to_thread(_launch, _explorer_link(q))
            seen, where = await _window_shows(_is_explorer_search), "File Explorer"
        else:
            await asyncio.to_thread(_launch, "ms-windows-store://search/?query=" + urllib.parse.quote(q, safe=""))
            seen, where = await _window_shows(_is_store), "the Microsoft Store"
        return f"Searching {where} for {q}" if seen else f"I tried to search {where} for {q}"
    if k == "vscode":
        return await asyncio.to_thread(_vscode_search, q)
    from . import apps, browser

    found = apps.resolve_app(name)
    label = _label(name, found if found and found.get("Match") != "guess" else None)
    try:
        return await asyncio.to_thread(_type_in_search_box, name, q, label)
    except ToolError as e:
        engine = browser.engine_key(_plain(name))
        if engine and "search box" in str(e):
            # An app of a site with a search page (Instagram, LinkedIn): the site searches instead, said plainly.
            said = await browser.web_search(q, engine)
            return f"I couldn't find {label}'s search box, so I searched its website. {said}"
        raise
