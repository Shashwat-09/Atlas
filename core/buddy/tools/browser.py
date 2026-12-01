"""Chrome control through the Atlas Chrome extension.

The extension (apps/chrome-extension) keeps a WebSocket open to the core and
answers commands. Without it, Atlas can still open URLs in the default browser,
but cannot see or close tabs.
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import time
import urllib.parse
import uuid
from typing import Any

from . import site_check
from .registry import ToolError, tool

SITES = {
    "youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
    "github": "https://github.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai",
    "whatsapp": "https://web.whatsapp.com", "instagram": "https://www.instagram.com", "twitter": "https://x.com",
    "x": "https://x.com", "linkedin": "https://www.linkedin.com", "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.in", "maps": "https://maps.google.com", "google maps": "https://maps.google.com",
    "drive": "https://drive.google.com", "google drive": "https://drive.google.com", "calendar": "https://calendar.google.com",
    "reddit": "https://www.reddit.com", "spotify": "https://open.spotify.com", "gemini": "https://gemini.google.com",
    "notion": "https://www.notion.so", "stack overflow": "https://stackoverflow.com", "wikipedia": "https://www.wikipedia.org",
    "docs": "https://docs.google.com", "google docs": "https://docs.google.com", "sheets": "https://sheets.google.com",
    # Shopping, films and food sites people open by name.
    "flipkart": "https://www.flipkart.com", "myntra": "https://www.myntra.com", "prime video": "https://www.primevideo.com",
    "amazon prime": "https://www.primevideo.com", "hotstar": "https://www.hotstar.com/in",
    "jio hotstar": "https://www.hotstar.com/in", "jiohotstar": "https://www.hotstar.com/in",
    "youtube music": "https://music.youtube.com", "swiggy": "https://www.swiggy.com", "zomato": "https://www.zomato.com",
    "perplexity": "https://www.perplexity.ai", "bing": "https://www.bing.com", "duckduckgo": "https://duckduckgo.com",
    "facebook": "https://www.facebook.com", "whatsapp web": "https://web.whatsapp.com",
    "web whatsapp": "https://web.whatsapp.com",
}

# Where each site searches. {q} is the query for a URL's query string, {path} the query inside a path, {slug} the
# query as a page name ("running-shoes").
SEARCH_ENGINES = {
    "google": "https://www.google.com/search?q={q}", "youtube": "https://www.youtube.com/results?search_query={q}",
    "amazon": "https://www.amazon.in/s?k={q}", "github": "https://github.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}", "maps": "https://www.google.com/maps/search/{path}",
    "flipkart": "https://www.flipkart.com/search?q={q}", "myntra": "https://www.myntra.com/{slug}?rawQuery={q}",
    "netflix": "https://www.netflix.com/search?q={q}", "prime video": "https://www.primevideo.com/search/?phrase={q}",
    "hotstar": "https://www.hotstar.com/in/explore?search_query={q}",
    "youtube music": "https://music.youtube.com/search?q={q}",
    "linkedin": "https://www.linkedin.com/search/results/all/?keywords={q}",
    "reddit": "https://www.reddit.com/search/?q={q}", "x": "https://x.com/search?q={q}",
    "instagram": "https://www.instagram.com/explore/search/keyword/?q={q}", "bing": "https://www.bing.com/search?q={q}",
    "duckduckgo": "https://duckduckgo.com/?q={q}", "gmail": "https://mail.google.com/mail/u/0/#search/{q}",
    "drive": "https://drive.google.com/drive/search?q={q}", "perplexity": "https://www.perplexity.ai/search?q={q}",
    "spotify": "https://open.spotify.com/search/{path}",
}
# Spoken names of those sites -> the name above. Each engine is also its own spoken name.
ENGINE_NAMES = {
    "you tube": "youtube", "git hub": "github", "google maps": "maps", "flip kart": "flipkart",
    "amazon prime": "prime video", "amazon prime video": "prime video", "prime": "prime video",
    "jio hotstar": "hotstar", "jiohotstar": "hotstar", "disney hotstar": "hotstar", "disney plus hotstar": "hotstar",
    "yt music": "youtube music", "you tube music": "youtube music", "linked in": "linkedin", "twitter": "x",
    "insta": "instagram", "duck duck go": "duckduckgo", "google drive": "drive", "my drive": "drive",
    "perplexity ai": "perplexity", "wiki": "wikipedia",
}
# Engines whose results page title doesn't carry the words searched for: the site's name is all a title shows.
TITLE_WITHOUT_QUERY = {"netflix", "prime video", "hotstar", "instagram", "gmail", "drive", "x", "spotify",
                       "youtube music"}


def engine_key(name: str) -> str | None:
    """The engine a spoken site name means ("flip kart" -> "flipkart"), or None when it has no search."""
    n = " ".join(str(name or "").lower().split()).removeprefix("the ")
    n = ENGINE_NAMES.get(n, n)
    return n if n in SEARCH_ENGINES else None


def site_url(name_or_url: str) -> str:
    s = name_or_url.strip()
    if re.match(r"^https?://", s):
        return s
    key = s.lower().removeprefix("www.")
    if key in SITES:
        return SITES[key]
    if re.match(r"^[\w-]+(\.[\w-]+)+(/.*)?$", s):
        return "https://" + s
    return SITES.get(key.split()[0], f"https://www.google.com/search?q={urllib.parse.quote_plus(s)}")


def site_host(name_or_url: str) -> str:
    """Host fragment used to match tabs ('youtube' -> 'youtube.com')."""
    url = site_url(name_or_url)
    host = urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")
    return host if "google.com/search" not in url else name_or_url.lower()


def search_url(query: str, engine: str = "google") -> str:
    pattern = SEARCH_ENGINES.get(engine_key(engine) or "google", SEARCH_ENGINES["google"])
    slug = re.sub(r"[^\w]+", "-", query.lower()).strip("-") or "search"
    return pattern.format(q=urllib.parse.quote_plus(query), path=urllib.parse.quote(query, safe=""),
                          slug=urllib.parse.quote(slug, safe="-"))


def engine_label(engine: str) -> str:
    """How a reply names the site: "Google", "YouTube", "Prime Video"."""
    key = engine_key(engine) or "google"
    return {"youtube": "YouTube", "github": "GitHub", "linkedin": "LinkedIn", "youtube music": "YouTube Music",
            "duckduckgo": "DuckDuckGo", "x": "X", "maps": "Google Maps", "drive": "Google Drive"}.get(key, key.title())


def same_page(opened: str, now: str) -> bool:
    """Whether a tab still shows the page Atlas opened there: the same site (a site's own pages count when the
    whole site was opened), and for a search the same words. Sites add to the address, so more is allowed."""
    a, b = urllib.parse.urlsplit(opened), urllib.parse.urlsplit(now)
    host = lambda u: (u.hostname or "").removeprefix("www.")
    asked, shown = urllib.parse.parse_qs(a.query), urllib.parse.parse_qs(b.query)
    path = a.path.rstrip("/")
    return bool(host(a)) and host(a) == host(b) and (b.path.rstrip("/") == path or b.path.startswith(path + "/")) \
        and all(shown.get(k) == v for k, v in asked.items())


class ExtensionBridge:
    def __init__(self) -> None:
        self.ws: Any = None
        self._waiting: dict[str, asyncio.Future] = {}

    @property
    def connected(self) -> bool:
        return self.ws is not None

    async def call(self, cmd: str, timeout: float = 6.0, **args) -> Any:
        if self.ws is None:
            raise ToolError("the Atlas Chrome extension is not connected")
        rid = uuid.uuid4().hex[:10]
        fut = asyncio.get_running_loop().create_future()
        self._waiting[rid] = fut
        try:
            await self.ws.send_json({"id": rid, "cmd": cmd, "args": args})
            res = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise ToolError("Chrome didn't answer in time")
        finally:
            self._waiting.pop(rid, None)
        if isinstance(res, dict) and res.get("error"):
            raise ToolError(res["error"])
        return res.get("result") if isinstance(res, dict) else res

    def on_message(self, msg: dict) -> None:
        fut = self._waiting.get(msg.get("id", ""))
        if fut and not fut.done():
            fut.set_result(msg)


bridge = ExtensionBridge()


# ================================================================== which browser
# The browsers a page can be opened in by name, as the rules name them, with the program each runs.
BROWSER_EXES = {"chrome": "chrome.exe", "edge": "msedge.exe", "brave": "brave.exe", "firefox": "firefox.exe",
                "opera": "opera.exe"}
BROWSER_LABELS = {"chrome": "Chrome", "edge": "Edge", "brave": "Brave", "firefox": "Firefox", "opera": "Opera"}
_BROWSER_ALIASES = {"google chrome": "chrome", "microsoft edge": "edge", "ms edge": "edge", "mozilla firefox": "firefox",
                    "mozilla": "firefox", "brave browser": "brave", "chrome browser": "chrome", "edge browser": "edge"}
# A private window: Chrome and Brave say incognito, Edge InPrivate, Firefox a private window.
_PRIVATE_FLAG = {"chrome": ["--incognito"], "brave": ["--incognito"], "edge": ["--inprivate"],
                 "firefox": ["-private-window"], "opera": ["--private"]}
# Where each is installed when the registry doesn't say.
_INSTALL_PATHS = {
    "chrome": [r"%ProgramFiles%\Google\Chrome\Application\chrome.exe", r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
               r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"],
    "edge": [r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe", r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"],
    "brave": [r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
              r"%ProgramFiles(x86)%\BraveSoftware\Brave-Browser\Application\brave.exe",
              r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"],
    "firefox": [r"%ProgramFiles%\Mozilla Firefox\firefox.exe", r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe"],
    "opera": [r"%LOCALAPPDATA%\Programs\Opera\opera.exe", r"%LOCALAPPDATA%\Programs\Opera\launcher.exe"],
}
# The folders Start-menu IDs name by GUID ("{6D809377-...}\BraveSoftware\...\brave.exe").
_KNOWN_FOLDERS = {"{6d809377-6af0-444b-8957-a3773f02200e}": "%ProgramFiles%",
                  "{905e63b6-c1bf-494e-b29c-65b732d3d21a}": "%ProgramFiles%",
                  "{7c5a40ef-a0fb-4bfc-874a-c0f2e0b9fa8e}": "%ProgramFiles(x86)%",
                  "{f1b32785-6fba-4fcf-9d55-7b8e7f157091}": "%LOCALAPPDATA%"}
# Default-browser ProgIds (the https link's handler) -> browser.
_PROGIDS = {"chromehtml": "chrome", "msedgehtm": "edge", "bravehtml": "brave", "firefoxurl": "firefox", "operastable": "opera"}


def browser_name(name: str) -> str:
    """ "Google Chrome" -> "chrome", "brave browser" -> "brave"; "" when it names no browser we know."""
    n = " ".join(str(name or "").lower().split())
    n = _BROWSER_ALIASES.get(n, n.removesuffix(" browser"))
    return n if n in BROWSER_EXES else ""


def _app_path(exe: str) -> str | None:
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                path = str(winreg.QueryValue(k, None) or "").strip('"')
                if path and os.path.exists(path):
                    return path
        except OSError:
            continue
    return None


def browser_exe(name: str) -> str | None:
    """The program of a browser named ("brave"): Windows' App Paths, the Start menu, then where it usually is."""
    key = browser_name(name)
    if not key:
        return None
    exe = BROWSER_EXES[key]
    if key == "chrome":
        found = _chrome_exe()
        if found:
            return found
    found = _app_path(exe)
    if found:
        return found
    try:
        from .apps import _load_index

        for a in _load_index():
            aid = str(a.get("AppID") or "")
            if aid.lower().endswith("\\" + exe):
                head, _, rest = aid.partition("\\")
                path = os.path.expandvars(_KNOWN_FOLDERS.get(head.lower(), head) + "\\" + rest)
                if os.path.exists(path):
                    return path
    except Exception:
        pass
    for p in _INSTALL_PATHS.get(key, []):
        path = os.path.expandvars(p)
        if "%" not in path and os.path.exists(path):
            return path
    return None


def default_browser() -> str:
    """The browser that opens links ("chrome"), read from Windows' own setting; "" when it's another one."""
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice") as k:
            prog = str(winreg.QueryValueEx(k, "ProgId")[0] or "").lower()
    except OSError:
        return ""
    return next((b for p, b in _PROGIDS.items() if prog.startswith(p)), "")


async def open_in(url: str, name: str = "", private: bool = False) -> tuple[str, str]:
    """Open a page (or, with no url, a new window) in the browser named, else the usual way: Chrome's extension, else
    the default browser. Returns (the browser it went to, how): how is "extension", "exe", or "default" when the
    named browser wasn't found and the default one took it."""
    if url and not re.match(r"https?://", url):
        raise ToolError("I only open web addresses")
    key = browser_name(name)
    if not key and private:
        key = default_browser() or "edge"  # a private window needs to know whose: Edge is on every PC
    if not key:
        if bridge.connected:
            await bridge.call("open_url", url=url)
            return "chrome", "extension"
        os.startfile(url)
        return "", "default"
    if key == "chrome" and bridge.connected and url and not private:
        await bridge.call("open_url", url=url)
        return "chrome", "extension"
    exe = await asyncio.to_thread(browser_exe, key)
    if exe is None:
        if key == "edge" and url and not private:
            os.startfile("microsoft-edge:" + url)  # Edge is always there: its own link opens it
            return "edge", "exe"
        if url:
            os.startfile(url)
        return key, "default"
    args = [exe]
    if private:
        args += _PRIVATE_FLAG.get(key, [])
    elif not url:
        args.append("-new-window" if key == "firefox" else "--new-window")
    if url:
        args.append(url)
    subprocess.Popen(args, creationflags=subprocess.CREATE_NO_WINDOW)
    return key, "exe"


def _in(key: str) -> str:
    return f" in {BROWSER_LABELS[key]}" if key in BROWSER_LABELS else ""


async def _shown(url: str, site: str, key: str, how: str, search: bool = False, by_name: bool = False) -> bool:
    """Whether the page opened really shows: Chrome's tab list through the extension, else the browser's title
    (only that browser's windows when one was named)."""
    if how == "extension":
        return await site_check.tab_shows(url, page=search)
    procs = {BROWSER_EXES[key]} if key in BROWSER_EXES and how == "exe" else None
    return await site_check.browser_shows(url, site, procs=procs, by_name=by_name)


_BROWSER_PARAMS = {
    "browser": {"type": "string", "description": "Only when the user named a browser: chrome, edge, brave or firefox"},
    "private": {"type": "boolean", "description": "Incognito / InPrivate window, only when the user asked for one"},
}


@tool("open_website", "Open a website or URL in a new tab (Chrome, or the browser the user named). Accepts names like "
      "'youtube' or full URLs. When the user names a browser ('open youtube in brave'), pass it; a site the user asks "
      "for in a browser opens there even if an app of that name is installed.",
      {"site": {"type": "string", "description": "Site name or URL; empty for just a new (private) window"},
       **_BROWSER_PARAMS}, ["site"])
async def open_website(site: str, browser: str = "", private: bool = False) -> str:
    key = browser_name(browser)
    if not str(site or "").strip():
        if not key and not private:
            raise ToolError("Which website should I open?")
        got, how = await open_in("", key, private)
        label = BROWSER_LABELS.get(got, "the browser")
        kind = "an InPrivate" if got == "edge" and private else "a private" if got == "firefox" and private \
            else "an incognito" if private else "a new"
        if how == "default":
            raise ToolError(f"I couldn't find {BROWSER_LABELS.get(key, browser)} on this laptop")
        if private and await site_check.private_window_shows({BROWSER_EXES[got]}):
            return f"Opened {kind} {label} window"
        return f"I tried to open {kind} {label} window"
    url = site_url(site)
    said = site_host(site) if 'google.com/search' not in url else site
    # Checked before it is said: Chrome's own tab list through the extension, else the browser's title.
    if not key and not private:
        if bridge.connected:
            await bridge.call("open_url", url=url)
            if await site_check.tab_shows(url):
                return f"Opened {said}"
            return f"I opened a tab for {said}, but it hasn't loaded yet"
        os.startfile(url)
        if await site_check.browser_shows(url, site):
            return f"Opened {said}"
        return f"I tried to open {said}"
    got, how = await open_in(url, key, private)
    where = " in an incognito window" + _in(got) if private else _in(got)
    if how == "default":
        lead = f"I couldn't find {BROWSER_LABELS.get(key, browser)}, so "
        if await _shown(url, site, got, how):
            return f"{lead}I opened {said} in your default browser"
        return f"{lead}I tried to open {said} in your default browser"
    if await _shown(url, site, got, how):
        return f"Opened {said}{where}"
    return f"I tried to open {said}{where}"


@tool("new_tab", "Open a new empty tab in Chrome.")
async def new_tab() -> str:
    if bridge.connected:
        await bridge.call("new_tab")
    else:
        # Without the extension, starting Chrome again opens a new tab in the last window.
        subprocess.Popen(["cmd", "/c", "start", "", "chrome"], creationflags=subprocess.CREATE_NO_WINDOW)
    return "Opened a new tab"


async def _in_front(url: str) -> bool:
    tabs = await bridge.call("list_tabs")
    active = [str(t.get("url") or "") for t in tabs or [] if t.get("active")]
    showing = [same_page(url, u) for u in active]
    if not any(showing) or all(showing):
        return any(showing)
    # One tab is active in each window; the page's own text says which of them is in front.
    try:
        lines = str(await bridge.call("page_text", timeout=10) or "").split("\n")
    except ToolError:
        return False  # not a web page, so not the one Atlas opened
    return len(lines) > 1 and same_page(url, lines[1])


@tool("close_tabs", "Close Chrome tabs matching a site or title, e.g. 'youtube'. Use 'current' for the active tab.",
      {"match": {"type": "string"}}, ["match"])
async def close_tabs(match: str, url: str = "") -> str:
    """url (from Atlas's own rules): close the tab in front, and only if it shows that page."""
    if url and not await _in_front(url):
        raise ToolError("the page I opened isn't in front any more. Say \"close this tab\" to close the one that is")
    m = "current" if match.lower() in ("current", "this", "this tab", "active") else site_host(match)
    n = await bridge.call("close_tabs", match=m)
    if not n:
        raise ToolError(f"no open tab matches '{match}'")
    return "Closed the tab" if n == 1 else f"Closed {n} tabs"


@tool("switch_tab", "Switch to a Chrome tab whose site or title matches.", {"match": {"type": "string"}}, ["match"])
async def switch_tab(match: str) -> str:
    title = await bridge.call("switch_tab", match=site_host(match))
    if not title:
        raise ToolError(f"no open tab matches '{match}'")
    return f"Switched to {title}"


@tool("web_search", "Search a website in a new tab (Chrome, or the browser the user named). engine: google, youtube, "
      "amazon, flipkart, myntra, netflix, prime video, hotstar, youtube music, linkedin, reddit, x, instagram, bing, "
      "duckduckgo, gmail, drive, perplexity, github, wikipedia or maps. Use the site the user named, never Google "
      "instead; for a desktop app (WhatsApp, Settings, File Explorer, VS Code) use app_search.",
      {"query": {"type": "string"}, "engine": {"type": "string"}, **_BROWSER_PARAMS}, ["query"])
async def web_search(query: str, engine: str = "google", browser: str = "", private: bool = False) -> str:
    url = search_url(query, engine)
    label = engine_label(engine)
    key = browser_name(browser)
    if not key and not private:
        if bridge.connected:
            await bridge.call("open_url", url=url)
            how, got = "extension", "chrome"
        else:
            os.startfile(url)
            how, got = "default", ""
    else:
        got, how = await open_in(url, key, private)
    where = (" in an incognito window" if private else "") + (_in(got) if key or private else "")
    by_name = (engine_key(engine) or "google") in TITLE_WITHOUT_QUERY
    # Said once it shows: the search's own page in Chrome's tabs, or its words (or the site) in the browser's title.
    seen = await _shown(url, label, got, how, search=True, by_name=by_name)
    lead = f"I couldn't find {BROWSER_LABELS.get(key, browser)}, so " if key and how == "default" else ""
    if lead:
        where = " in your default browser"
    if seen:
        return f"{lead}{'I searched' if lead else 'Searching'} {label} for {query}{where}"
    return f"{lead}I tried to search {label} for {query}{where}"


@tool("list_tabs", "List open Chrome tabs (title and URL).")
async def list_tabs() -> Any:
    return await bridge.call("list_tabs")


@tool("read_current_page", "Read the visible text of the active Chrome tab (to summarise or answer questions about it).")
async def read_current_page() -> str:
    text = await bridge.call("page_text", timeout=10)
    return (text or "")[:12000]


# ================================================================== YouTube: really play a video
# "play X on YouTube" opens the first real video of YouTube's own results (read from the results page's
# ytInitialData, skipping ads, Shorts, channels, playlists and mixes) in Chrome, and says "Playing" only once
# Windows' media session shows Chrome playing it. "search X on YouTube" still only searches (web_search).
YT_TIMEOUT = 8.0
YT_PLAY_TIMEOUT = 12.0  # Chrome's start, the page and the first frames
YT_PRESS_AFTER = 3.0  # the video is there but paused this long: press Play once
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
# Parts of the results page that are never a plain video to play.
_YT_SKIP = {"adSlotRenderer", "promotedVideoRenderer", "promotedSparklesWebRenderer", "searchPyvRenderer",
            "reelShelfRenderer", "gridShelfViewModel", "shortsLockupViewModel", "reelItemRenderer",
            "channelRenderer", "playlistRenderer", "radioRenderer", "movieRenderer", "shelfRenderer",
            "horizontalCardListRenderer", "richShelfRenderer", "backgroundPromoRenderer", "showingResultsForRenderer"}


def _yt_client() -> Any:
    """Tests replace this with a client on an httpx.MockTransport."""
    import httpx

    from .research import HEADERS

    return httpx.AsyncClient(timeout=httpx.Timeout(YT_TIMEOUT, connect=5.0), follow_redirects=True,
                             headers={**HEADERS, "Cookie": "CONSENT=YES+; SOCS=CAI"})


def yt_initial_data(page: str) -> dict | None:
    """The ytInitialData object of a YouTube page, or None."""
    import json

    m = re.search(r"(?:var\s+|window\[\"|window\.)ytInitialData\"?\]?\s*=\s*", page)
    if not m:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(page, m.end())
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _text(v: Any) -> str:
    if isinstance(v, dict):
        if "simpleText" in v:
            return str(v["simpleText"])
        return "".join(str(r.get("text", "")) for r in v.get("runs", []) if isinstance(r, dict))
    return str(v or "")


def _playable(r: dict) -> dict | None:
    """A videoRenderer that is an ordinary video (not a Short, an upcoming premiere or a paid movie)."""
    vid = str(r.get("videoId") or "")
    if not _VIDEO_ID.fullmatch(vid):
        return None
    nav = r.get("navigationEndpoint") or {}
    url = str(((nav.get("commandMetadata") or {}).get("webCommandMetadata") or {}).get("url") or "")
    if "reelWatchEndpoint" in nav or url.startswith("/shorts/") or r.get("upcomingEventData"):
        return None
    badges = " ".join(_text((b.get("metadataBadgeRenderer") or {}).get("label")) + " " +
                      str((b.get("metadataBadgeRenderer") or {}).get("style", "")) for b in r.get("badges") or [])
    if re.search(r"\b(?:ad|sponsored|BADGE_STYLE_TYPE_AD)\b", badges, re.I):
        return None
    owner = r.get("ownerText") or r.get("longBylineText") or r.get("shortBylineText")
    return {"id": vid, "title": _text(r.get("title")).strip(), "channel": _text(owner).strip(),
            "length": _text(r.get("lengthText")).strip()}


def first_video(data: dict) -> dict | None:
    """The first real video in YouTube's search results, in page order."""
    def walk(o: Any) -> dict | None:
        if isinstance(o, dict):
            for k, v in o.items():
                if k in _YT_SKIP:
                    continue
                if k == "videoRenderer" and isinstance(v, dict):
                    got = _playable(v)
                    if got:
                        return got
                    continue
                found = walk(v)
                if found:
                    return found
        elif isinstance(o, list):
            for x in o:
                found = walk(x)
                if found:
                    return found
        return None

    contents = ((data.get("contents") or {}).get("twoColumnSearchResultsRenderer") or {}).get("primaryContents")
    return walk(contents if contents is not None else data.get("contents"))


async def find_video(query: str) -> dict | None:
    """The first real video YouTube gives for the query, or None when the page couldn't be read."""
    url = "https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": query, "hl": "en", "gl": "IN"})
    try:
        async with _yt_client() as c:
            r = await c.get(url)
    except Exception as e:  # network down, a timeout: the caller falls back to the search page
        import logging

        logging.getLogger("buddy.youtube").info("YouTube results failed: %s", e.__class__.__name__)
        return None
    if r.status_code != 200:
        return None
    data = yt_initial_data(r.text)
    return first_video(data) if data else None


def _chrome_exe() -> str | None:
    import winreg

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe") as k:
                path = winreg.QueryValue(k, None)
                if path and os.path.exists(path):
                    return path
        except OSError:
            continue
    return None


async def _open_in_chrome(url: str) -> None:
    """In Chrome: through the extension when it is connected, else by starting chrome.exe with the address
    (a new tab in the open window). Without Chrome, the default browser."""
    if bridge.connected:
        await bridge.call("open_url", url=url)
        return
    exe = await asyncio.to_thread(_chrome_exe)
    if exe:
        subprocess.Popen([exe, url], creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        os.startfile(url)


def _alike(a: str, b: str) -> bool:
    """A media-session title that is this video's (Chrome reports the page's title, sometimes cut short)."""
    norm = lambda s: " ".join(re.findall(r"\w+", s.lower()))
    a, b = norm(a), norm(b)
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    import difflib

    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.6


async def _resume_chrome(app: str = "chrome") -> bool:
    """Press Play on the browser's media session (it may hold back autoplay in a tab opened from outside)."""
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager

        for s in (await Manager.request_async()).get_sessions():
            if app in (s.source_app_user_model_id or "").lower():
                return bool(await s.try_play_async())
    except Exception:
        pass
    return False


# The name each browser's media session carries (Edge's is MSEdge).
_MEDIA_APP = {"chrome": "chrome", "edge": "msedge", "brave": "brave", "firefox": "firefox", "opera": "opera"}


async def _chrome_playing(title: str, app: str = "chrome") -> dict | None:
    """The browser's media session once it plays this video, or None when Windows never shows that. When the video
    is there but paused for a few seconds (autoplay held back), Play is pressed once."""
    from .. import media

    start = time.time()
    pressed = False
    while time.time() - start < YT_PLAY_TIMEOUT:
        now = await media.app_state(app)
        if now and _alike(now["title"], title):
            if now["playing"]:
                return now
            if not pressed and time.time() - start >= YT_PRESS_AFTER:
                pressed = True
                await (_resume_chrome(app) if app != "chrome" else _resume_chrome())
        await asyncio.sleep(YT_POLL)
    return None


YT_POLL = 0.5


def _one_line(s: str, n: int = 80) -> str:
    return re.sub(r"[\x00-\x1f]", " ", s or "").strip()[:n]


@tool("youtube_play", "Play a video on YouTube: opens the first real video for the query in Chrome (not ads, Shorts or "
      "channels) and checks that it plays. Use it whenever the user says play or watch something on YouTube (or a "
      "video: 'play the Kesariya video'); use web_search with engine youtube only when they say search.",
      {"query": {"type": "string", "description": "What to play, e.g. 'Kesariya song' or 'India vs Australia highlights'"},
       "browser": _BROWSER_PARAMS["browser"],
       "music": {"type": "boolean", "description": "Play it on YouTube Music (only when the user said YouTube Music)"}},
      ["query"])
async def youtube_play(query: str, browser: str = "", music: bool = False) -> str:
    q = " ".join(str(query or "").split()).strip(" ,.!?\"'")[:150]
    if not q:
        raise ToolError("what should I play on YouTube?")
    from .registry import current_call

    video = await find_video(q)
    call = current_call.get()
    if call is not None:
        call.acted = True  # a Stop from here on may come after Chrome has opened it
    key = browser_name(browser)
    site = "YouTube Music" if music else "YouTube"
    if video is None:
        await web_search(q, "youtube music" if music else "youtube", **({"browser": key} if key else {}))
        return f"I couldn't pick a video, so I opened the {site} search for {q}"
    watch = f"https://{'music' if music else 'www'}.youtube.com/watch?v={video['id']}"
    app = "chrome"
    if key and key != "chrome":
        got, how = await open_in(watch, key)
        app = _MEDIA_APP.get(got, "chrome") if how != "default" else (default_browser() or "chrome")
    else:
        await _open_in_chrome(watch)
    title = _one_line(video["title"]) or q
    state = await _chrome_playing(video["title"] or q, _MEDIA_APP.get(app, app))
    where = f" on {site}" + (_in(key) if key and key != "chrome" else "")
    if state is None:
        return f"I opened {title}{where}, but I couldn't confirm it's playing"
    return f"Playing {title}{where}"
