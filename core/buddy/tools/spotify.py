"""Spotify: search and play inside the Spotify app.

Opens the search through Spotify's own links (spotify:search:...), then presses the top result's
Play button through UI Automation. No keystrokes and no focus needed, so nothing can be typed
into the wrong window. A play only counts as done once Windows reports Spotify playing it.
"""

from __future__ import annotations

import asyncio
import difflib
import re
import subprocess
import time
import urllib.parse

import psutil
import win32con
import win32gui
import win32process

from .. import media
from . import apps, browser
from .registry import ToolError, current_call, tool

ASK_SONG = "Which song should I look for on Spotify?"
# A cold start of Spotify plus its search took about 5 s here; slow networks get longer.
RESULTS_TIMEOUT = 15.0
PLAY_TIMEOUT = 8.0

# "some music": nothing to search for.
GENERIC = re.compile(r"(?:(?:a|any|some|the|my) )?(?:songs?|music|tracks?|something|anything)(?: nice| good)?|it|this|that", re.I)
LIKED = re.compile(r"(?:my |the )?(?:liked|saved|favou?rite) (?:songs?|music|tracks)", re.I)
# Whisper writes a spelled name after the word: "Varu V-A-R-O-O-N". The spelling is the better one.
_SPELLED = re.compile(r"^(?P<word>.*?)[\s,.]*\b(?P<letters>(?:[A-Za-z][-.\s]+){2,}[A-Za-z])\.?$")
_SONG_WORDS = [
    # "a song, Kabira": the comma too, or Spotify is asked for "a song, Kabira" and plays something else.
    re.compile(r"^(?:for )?(?:the |a |one |any )?(?:song|track|music)(?:'s)?(?: name| title)?(?:,? (?:called|named|titled|is|of))?"
               r"(?:[,:]? |[,:](?=\S))(?=\S{2})", re.I),
    re.compile(r"^(?:called|named|titled) ", re.I),
    re.compile(r"\s+(?:song|track)$", re.I),
]


def clean_query(q: str) -> str:
    q = " ".join((q or "").split()).strip(" ,.!?\"'“”")
    if GENERIC.fullmatch(q) or LIKED.fullmatch(q):
        return q
    for pat in _SONG_WORDS:
        q = pat.sub("", q).strip(" ,.!?\"'“”")
    m = _SPELLED.match(q)
    if m:
        q = re.sub(r"[^A-Za-z]", "", m.group("letters")).capitalize()
    # "Kabira, Yeh Jawaani Hai Deewani": the commas of a spoken list are not part of any title.
    q = re.sub(r"\s*,\s*", " ", q).strip()
    return q[:120]


def installed() -> bool:
    app = apps.resolve_app("spotify")
    return bool(app) and app["Name"].lower().startswith("spotify")


def _open(uri: str) -> None:
    subprocess.Popen(["explorer.exe", uri], creationflags=subprocess.CREATE_NO_WINDOW)


def _hwnd() -> int | None:
    found: list[int] = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h) and win32gui.GetClassName(h).startswith("Chrome_WidgetWin"):
            _, pid = win32process.GetWindowThreadProcessId(h)
            try:
                if psutil.Process(pid).name().lower() == "spotify.exe":
                    found.append(h)
            except psutil.Error:
                pass
        return True

    win32gui.EnumWindows(cb, None)
    return found[0] if found else None


class _Uia:
    """The few UI Automation calls needed, on the calling thread."""

    BUTTON, DOCUMENT, GROUP, LINK = 50000, 50030, 50026, 50005
    INVOKE = 10000

    def __init__(self) -> None:
        import comtypes
        import comtypes.client

        comtypes.CoInitialize()
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U

        self.U = U
        self.api = comtypes.CoCreateInstance(comtypes.GUID("{ff48dba4-60ef-4201-aa87-54103eef594e}"),
                                             interface=U.IUIAutomation)

    def window(self, hwnd: int):
        return self.api.ElementFromHandle(hwnd)

    def all(self, root, control_type: int) -> list:
        found = root.FindAll(self.U.TreeScope_Descendants,
                             self.api.CreatePropertyCondition(self.U.UIA_ControlTypePropertyId, control_type))
        return [found.GetElement(i) for i in range(found.Length)]

    def first(self, root, limit: int) -> list:
        found = root.FindAll(self.U.TreeScope_Descendants, self.api.CreateTrueCondition())
        return [found.GetElement(i) for i in range(min(found.Length, limit))]

    def named(self, root, name: str):
        return root.FindFirst(self.U.TreeScope_Descendants,
                              self.api.CreatePropertyCondition(self.U.UIA_NamePropertyId, name)) or None

    def press(self, el) -> None:
        el.GetCurrentPattern(self.INVOKE).QueryInterface(self.U.IUIAutomationInvokePattern).Invoke()


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 1 and w not in ("by", "the", "from", "of")]


def _closest(word: str, words: list[str]) -> float:
    return max((difflib.SequenceMatcher(None, word, w).ratio() for w in words), default=0.0)


def relevant(query: str, row: list[str]) -> bool:
    """True when a result has something to do with the request. Spotify always returns something, even for
    nonsense, and shows the last search's results for a moment. A near miss counts (Kabila for Kabira)."""
    if not query.isascii():
        return True  # titles may be in another script
    want = _words(query) or re.findall(r"\w+", query.lower())
    return any(_closest(w, _words(" ".join(row))) >= 0.7 for w in want)


def score(query: str, row: list[str], rank: int) -> float:
    """How well a result answers the request: its words found in the result (title and singers), then how alike
    the title is to the song asked for ("Hass Hass" in "Hass Hass by Diljit Dosanjh"), then Spotify's own order.
    So a song by the singer named beats the singer's own card, which only has the singer's name."""
    want = _words(query) or [query.lower()]
    have = _words(" ".join(row))
    found = sum(_closest(w, have) for w in want) / len(want)
    title = re.sub(r"\s*(?:[(\[]| - ).*", "", row[0]).lower()
    song = re.split(r"\s+(?:by|from|of)\s+", query.lower(), maxsplit=1)[0]
    # The words left once the singers on the row are taken out: "huss huss" of "Huss Huss Diljit Dosanjh".
    singers = _words(" ".join(row[1:]))
    rest = " ".join(w for w in want if not singers or _closest(w, singers) < 0.8)
    alike = max(difflib.SequenceMatcher(None, q, title).ratio() for q in {query.lower(), song, rest or song})
    # "Hass Hass - Slowed + Reverb" only when a version like that was asked for.
    other = _VERSION.search(row[0]) and not _VERSION.search(query)
    return found + alike - 0.03 * rank - (0.3 if other else 0.0)


_VERSION = re.compile(r"\b(?:remix|lo-?fi|slowed|reverb|sped|speed up|8d|karaoke|instrumental|cover|mashup|reprise|unplugged|"
                      r"live|acoustic|female version|male version|mix|flip|edit)\b", re.I)


class _TopResult:
    """Finds the Play (or Pause) button of the best result, once the results are really for this
    query: the heading names it, and the list has stopped changing."""

    SETTLE = 0.6
    STALE = 3.0  # a list identical to the one before the search may still be the old one this long

    def __init__(self, query: str, stale: list[str] | None) -> None:
        self.query, self.stale = query, stale
        self.titles: list[str] = []
        self.title = ""
        self.since = self.opened = time.time()

    def __call__(self, uia, root):
        want = f"search for {self.query}".lower()
        if not any((g.CurrentName or "").replace("+", " ").lower().startswith(want)
                   for kind in (uia.GROUP, uia.DOCUMENT) for g in uia.all(root, kind)):
            return None  # still the previous page
        found = _candidates(uia, root)
        titles = [row[0] for row, _ in found]
        if titles != self.titles:
            self.titles, self.since = titles, time.time()
            return None
        settled, waited = time.time() - self.since, time.time() - self.opened
        if not titles or settled < self.SETTLE or (titles == self.stale and waited < self.STALE):
            return None
        good = [(score(self.query, row, i), i) for i, (row, _) in enumerate(found) if relevant(self.query, row)]
        if good:
            row, button = found[max(good)[1]]
            self.title = row[0]
            return button
        # Give up early only on a list that is surely this search's own.
        if settled > 2 and waited > 6 and titles != self.stale:
            raise ToolError(f"I couldn't find {self.query} on Spotify")
        return None


def _candidates(uia, root, limit: int = 8) -> list[tuple[list[str], object]]:
    """(names, Play button) of the first results: the top card with everything on it, then each row by its title
    and the singers linked after its button ("Hass Hass", "Diljit Dosanjh", "Sia"), as Spotify lists them."""
    results = uia.named(root, "Search results")
    if results is None:
        return []
    card: list[str] = []
    out: list[tuple[list[str], object]] = []
    row: list[str] | None = None
    seen_play = False
    for e in uia.first(results, 60 + 40 * limit):
        name = (e.CurrentName or "").strip()
        kind = e.CurrentControlType
        m = re.match(r"(?:play|pause)\b ?(.*)", name, re.I) if kind == uia.BUTTON else None
        if m:
            if len(out) >= limit:
                break
            if not seen_play and card:
                out.append((card, e))  # the top card's own button (it carries no name)
                if not m.group(1):
                    seen_play = True
                    continue
            seen_play = True
            if m.group(1):
                row = [m.group(1)]
                out.append((row, e))
            continue
        if not seen_play:
            if name and name not in card and not re.fullmatch(r"(?:play|pause|explicit)", name, re.I):
                card.append(name)
        elif row is not None and kind == uia.LINK and name and name not in row:
            row.append(name)  # the title's own link, then the singers
    return out[:limit]


def _current_titles() -> list[str] | None:
    """What the results list shows before a new search replaces it."""
    try:
        hwnd = _hwnd()
        if hwnd:
            uia = _Uia()
            return [row[0] for row, _ in _candidates(uia, uia.window(hwnd))]
    except Exception:
        pass
    return None


def _liked_button(uia, root):
    for b in uia.all(root, uia.BUTTON):
        if re.match(r"(?:play|pause) liked songs\b", b.CurrentName or "", re.I):
            return b
    return None


def _resume_button(uia, root):
    bar = uia.named(root, "Player controls")
    for b in uia.all(bar, uia.BUTTON) if bar is not None else []:
        if (b.CurrentName or "").lower() in ("play", "pause"):
            return b
    return None


def _press_when_ready(find, timeout: float = RESULTS_TIMEOUT) -> str:
    """Wait for a button and press it; returns its name. A button that says Pause is already playing.
    Stop can't end this thread, so it looks for itself whether the request was stopped."""
    call = current_call.get()
    uia = _Uia()
    end = time.time() + timeout
    while time.time() < end:
        hwnd = _hwnd()
        if call is not None and call.stopped:
            raise ToolError("stopped")
        if hwnd:
            try:
                b = find(uia, uia.window(hwnd))
                if b is not None:
                    name = b.CurrentName or ""
                    if not name.lower().startswith("pause"):
                        if call is not None:
                            if call.stopped:  # finding it can take a second
                                raise ToolError("stopped")
                            call.acted = True
                        uia.press(b)
                    return name
            except ToolError:
                raise
            except Exception:  # the page changed under us; look again
                pass
        time.sleep(0.4)
    raise ToolError("Spotify opened, but I couldn't find the song there")


async def _started(before: dict | None, timeout: float = PLAY_TIMEOUT, want: str = "") -> dict | None:
    """What Spotify is playing, once Windows says it is. The title changing matters only if it was playing already.
    want: the title of the row pressed. Spotify says "playing" a moment before the new title reaches Windows (1 Dec
    2026: "Playing Heer" said, Hass Hass playing), so the old title, or another, is waited out for a few seconds."""
    end = time.time() + timeout
    patient = time.time() + min(timeout, TITLE_WAIT)
    now = None
    while time.time() < end:
        now = await media.app_state("spotify")
        if now and now["playing"] and now["title"] and not (before and before["playing"] and before["title"] == now["title"]):
            if not want or _same_title(now["title"], want) or time.time() > patient:
                return now
        await asyncio.sleep(0.4)
    return now if now and now["playing"] else None


TITLE_WAIT = 4.0


def _same_title(a: str, b: str) -> bool:
    """The media session's title is the row's ("Kesariya (From "Brahmastra")" and "Kesariya")."""
    x, y = (" ".join(_words(re.sub(r"\s*(?:[(\[]| - ).*", "", s))) for s in (a, b))
    return bool(x and y) and (x in y or y in x or difflib.SequenceMatcher(None, x, y).ratio() >= 0.8)


def _said(state: dict) -> str:
    """Title and artist for the reply: one short line, since other people write them."""
    one = lambda s: re.sub(r"[\x00-\x1f]", " ", s or "").strip()[:70]
    artist = one(state.get("artist", "")).split(",")[0]
    return f"Playing {one(state['title'])}" + (f" by {artist}" if artist else "") + " on Spotify"


async def _web(query: str) -> str:
    await browser.open_website("https://open.spotify.com/search/" + urllib.parse.quote(query, safe=""))
    return f"The Spotify app isn't installed, so I searched for {query} on Spotify's website"


@tool("spotify_search", "Search for a song, artist, album or playlist inside the Spotify app (does not play it). "
      "Always use this instead of web_search or typing when the user says Spotify.",
      {"query": {"type": "string", "description": "Song, artist, album or playlist name only"}}, ["query"])
async def spotify_search(query: str = "") -> str:
    q = clean_query(query)
    if not q or GENERIC.fullmatch(q):
        if installed():
            await asyncio.to_thread(_open, "spotify:search")
        return ASK_SONG
    if not installed():
        return await _web(q)
    await asyncio.to_thread(_open, "spotify:search:" + urllib.parse.quote(q, safe=""))
    # Said once Spotify shows this search's own results ("Search for <q>"), not before.
    if await asyncio.to_thread(_search_shown, q):
        return f"Searching Spotify for {q}"
    return f"I tried to search Spotify for {q}"


SEARCH_SHOW_TIMEOUT = 10.0  # a cold start of Spotify and its search took about 5 s here


def _search_shown(query: str, timeout: float | None = None) -> bool:
    """True once Spotify's window shows the results of this search: its heading names the words searched for."""
    want = f"search for {query}".lower()
    call = current_call.get()
    end = time.time() + (SEARCH_SHOW_TIMEOUT if timeout is None else timeout)
    uia = None
    while time.time() < end:
        if call is not None and call.stopped:
            return False
        hwnd = _hwnd()
        if hwnd:
            try:
                uia = uia or _Uia()
                root = uia.window(hwnd)
                if any((g.CurrentName or "").replace("+", " ").lower().startswith(want)
                       for kind in (uia.GROUP, uia.DOCUMENT) for g in uia.all(root, kind)):
                    return True
            except Exception:  # the page changed under us; look again
                pass
        time.sleep(0.4)
    return False


@tool("spotify_play", "Play a song, artist, album or playlist in the Spotify app. Use this whenever the user asks to play "
      "music and doesn't name another app. Leave query empty to resume what was playing.",
      {"query": {"type": "string", "description": "Song, artist, album or playlist name only, e.g. 'Kabira Pritam'"}})
async def spotify_play(query: str = "") -> str:
    q = clean_query(query)
    if not installed():
        if not q or GENERIC.fullmatch(q) or LIKED.fullmatch(q):
            raise ToolError("the Spotify app isn't installed")
        return await _web(q)
    before = await media.app_state("spotify")
    want = ""  # the title of the song pressed, when a search found one
    if not q or GENERIC.fullmatch(q):
        if before and before["playing"]:
            return _said(before)
        await asyncio.to_thread(_open, "spotify:")
        pressed = await asyncio.to_thread(_press_when_ready, _resume_button)
    elif LIKED.fullmatch(q):
        await asyncio.to_thread(_open, "spotify:collection:tracks")
        pressed = await asyncio.to_thread(_press_when_ready, _liked_button)
    else:
        top = _TopResult(q, await asyncio.to_thread(_current_titles))
        await asyncio.to_thread(_open, "spotify:search:" + urllib.parse.quote(q, safe=""))
        pressed = await asyncio.to_thread(_press_when_ready, top)
        if pressed.lower() in ("play", "pause"):
            pressed = f"{pressed} {top.title}"  # the top card's button carries no name
        want = top.title
    if pressed.lower().startswith("pause"):
        before = None  # it was already this one
    state = await _started(before, want=want)
    name = re.sub(r"^play\s*", "", pressed, flags=re.I).lower()
    if state and before and before["playing"] and state["title"] == before["title"] and name and before["title"].lower() not in name:
        state = None  # the old song is simply still going
    if state is None:
        raise ToolError("I found it on Spotify, but it didn't start playing")
    return _said(state)
