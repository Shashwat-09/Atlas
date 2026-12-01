"""Did the website really open? open_website asks here before it says so.

With the Atlas Chrome extension, Chrome's own tab list says it: a tab on that site. Without it, the
browser's window title says it once the page has loaded: the browser in front, with the site's name or
the searched words in its title. When neither shows it in time, open_website says it tried.
"""

from __future__ import annotations

import asyncio
import re
import time
import urllib.parse

TAB_TIMEOUT = 5.0
TITLE_TIMEOUT = 6.0
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "arc.exe"}
_NOT_A_NAME = {"www", "com", "org", "net", "in", "co", "io", "ai", "dev", "app", "me", "tv", "http", "https", "html",
               "search", "the", "and", "for"}


def _host(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")


def _domain(host: str) -> str:
    """The site's own part of a host: mail.google.com and accounts.google.com are both google.com."""
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov", "ac") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])  # amazon.co.uk
    return ".".join(parts[-2:])


def same_site(opened: str, now: str) -> bool:
    """A tab is on the site opened when its host is the same, or the same site (a sign-in redirect)."""
    a, b = _host(opened), _host(now)
    return bool(a) and bool(b) and (a == b or _domain(a) == _domain(b))


async def tab_shows(url: str, timeout: float = TAB_TIMEOUT, *, page: bool = False) -> bool:
    """True once Chrome lists a tab on that site. page: the very page (a search's own words), not just the site."""
    from .browser import bridge, same_page

    end = time.monotonic() + timeout
    while True:
        try:
            tabs = await bridge.call("list_tabs")
        except Exception:
            tabs = []
        test = (lambda u: same_page(url, u)) if page else (lambda u: same_site(url, u))
        if any(test(str(t.get("url") or "")) for t in tabs or [] if isinstance(t, dict)):
            return True
        if time.monotonic() >= end:
            return False
        await asyncio.sleep(0.4)


# Where sites put the words searched for: Google's q, YouTube's search_query, Amazon's k, LinkedIn's keywords...
_QUERY_KEYS = ("q", "search_query", "k", "search", "keywords", "phrase", "rawQuery", "query", "p")


def hints(url: str, site: str, by_name: bool = False) -> set[str]:
    """Words the page's title is likely to have: the words searched for, else the site's name.
    by_name: the site's name even for a search (sites whose results page title doesn't show the words)."""
    words: set[str] = set()
    parts = urllib.parse.urlsplit(url)
    q = urllib.parse.parse_qs(parts.query)
    for key in _QUERY_KEYS:
        for v in q.get(key, []):
            words |= {w for w in re.findall(r"\w+", v.lower()) if len(w) >= 3}
    if not words and "/search/" in parts.path + "/":
        # The words in the path: open.spotify.com/search/<words>, google.com/maps/search/<words>
        tail = urllib.parse.unquote(parts.path.split("/search/", 1)[-1])
        words |= {w for w in re.findall(r"\w+", tail.lower()) if len(w) >= 3}
    if not words or by_name:
        words |= {w for w in re.findall(r"[a-z0-9]+", _host(url)) if len(w) >= 3 and w not in _NOT_A_NAME}
        words |= {w for w in re.findall(r"[a-z0-9]+", site.lower()) if len(w) >= 3 and w not in _NOT_A_NAME}
    return words


def title_matches(title: str, words: set[str]) -> bool:
    t = title.lower()
    return any(re.search(rf"(?<![a-z0-9]){re.escape(w)}", t) for w in words)


async def browser_shows(url: str, site: str, timeout: float = TITLE_TIMEOUT, *, procs: set[str] | None = None,
                        by_name: bool = False) -> bool:
    """True once a browser window in front has the site's name (or the searched words) in its title.
    procs: only these browsers count ({"brave.exe"} when the page was opened in Brave)."""
    from .windows import foreground_window

    words = hints(url, site, by_name)
    if not words:
        return False
    allowed = procs or BROWSERS
    # The words searched for may show in a browser window behind another (the notch the request was typed in):
    # any window of that browser counts then. A site's name alone counts only in front (an old tab may have it).
    searched = any(k in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query) for k in _QUERY_KEYS)
    end = time.monotonic() + timeout
    while True:
        try:
            w = foreground_window()
        except Exception:
            w = None
        if w is not None and w.proc in allowed and title_matches(w.title, words):
            return True
        if searched and not by_name and _any_window_shows(allowed, words):
            return True
        if time.monotonic() >= end:
            return False
        await asyncio.sleep(0.3)


def _any_window_shows(procs: set[str], words: set[str]) -> bool:
    from . import windows

    try:
        return any(w.proc in procs and title_matches(w.title, words) for w in windows.list_windows())
    except Exception:
        return False


# A private window says so in its title: "New Incognito Tab - Google Chrome (Incognito)", "[InPrivate]".
_PRIVATE_TITLE = re.compile(r"incognito|inprivate|private", re.I)


async def private_window_shows(procs: set[str], timeout: float = TITLE_TIMEOUT) -> bool:
    """True once a private window of one of these browsers is in front."""
    from .windows import foreground_window

    end = time.monotonic() + timeout
    while True:
        try:
            w = foreground_window()
        except Exception:
            w = None
        if w is not None and w.proc in procs and _PRIVATE_TITLE.search(w.title):
            return True
        if time.monotonic() >= end:
            return False
        await asyncio.sleep(0.3)
