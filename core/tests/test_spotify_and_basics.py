"""Spotify requests stay in Spotify, and everyday actions don't ask. From the owner's report of 24 Nov 2026."""

import asyncio

import pytest

from buddy import confirm, db, media
from buddy.router import rules
from buddy.router.router import Router
from buddy.tools import input as input_tools
from buddy.tools import registry, spotify
from buddy.tools.windows import Win


@pytest.fixture(autouse=True)
def fake_apps(monkeypatch):
    db.connect()
    db.set_setting("confirm.basic_actions", False)
    names = {"chrome": "Google Chrome", "spotify": "Spotify", "whatsapp": "WhatsApp", "notepad": "Notepad"}
    monkeypatch.setattr(rules, "resolve_app", lambda n: {"Name": names[n.lower()], "AppID": "x"} if n.lower() in names else None)
    monkeypatch.setattr(registry, "_tainted_until", 0.0)


def play(q):
    return [("spotify_play", {"query": q})]


def search(q):
    return [("spotify_search", {"query": q})]


@pytest.mark.parametrize("text,expected", [
    # the sentences that went to Google or only toggled play
    ("open Spotify and search for the song name Kabira", search("Kabira")),
    ("Hey buddy, open Spotify and search Varu V-A-R-O-O-N.", search("Varoon")),
    ("Hey buddy, open Spotify and search Varu and play that song.", play("Varu")),
    ("But I said open Spotify and play Varu song in Spotify.", play("Varu")),
    ("Hey buddy, I said open Spotify and play Varu song in Spotify. V-A-R-O-N", play("Varon")),
    ("Open Spotify and search a song.", search("a song")),
    # other ways to say it
    ("open spotify and play kabira", play("kabira")),
    ("open spotify, then play Kesariya by Arijit Singh", play("Kesariya by Arijit Singh")),
    ("open spotify and search for kabira and play it", play("kabira")),
    ("play Kabira on Spotify", play("Kabira")),
    ("search Tum Hi Ho in spotify", search("Tum Hi Ho")),
    ("search spotify for arijit singh", search("arijit singh")),
    ("spotify play kun faya kun", play("kun faya kun")),
    ("play the song Kabira", play("Kabira")),
    ("open spotify and play my liked songs", play("my liked songs")),
    ("open spotify and play some music", play("some music")),
    ("can you play Salt and Pepper on spotify please", play("Salt and Pepper")),
    ("open spotify and play kabira and set volume to 30", play("kabira") + [("set_volume", {"percent": 30})]),
    # not Spotify's business
    ("play the next song", [("media_control", {"action": "next"})]),
    ("open spotify", [("open_app", {"name": "spotify"})]),
    ("play despacito on youtube", [("youtube_play", {"query": "despacito"})]),
    ("play the song despacito on youtube", [("youtube_play", {"query": "the song despacito"})]),
    ("open chrome and search for cats", [("open_app", {"name": "chrome"}), ("web_search", {"query": "cats", "engine": "google"})]),
    # "search" after opening some other app means inside it (tools/appsearch.py), never Google
    ("open whatsapp and search Rahul", [("app_search", {"app": "whatsapp", "query": "Rahul"})]),
    ("open notepad and search google for cats", [("open_app", {"name": "notepad"}), ("web_search", {"query": "cats", "engine": "google"})]),
])
def test_spotify_requests(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("said,query", [
    ("the song name kabira", "kabira"), ("for the song called Kabira", "Kabira"), ("Varu V-A-R-O-O-N", "Varoon"),
    ("V A R U N", "Varun"), ("kabira song", "kabira"), ("“Kabira”.", "Kabira"), ("Song 2", "Song 2"),
    ("a song", "a song"), ("my liked songs", "my liked songs"), ("Songs of Faith", "Songs of Faith"),
    ("AC/DC Back in Black", "AC/DC Back in Black"), ("Vitamin C", "Vitamin C"),
])
def test_clean_query(said, query):
    assert spotify.clean_query(said) == query


@pytest.fixture
def fake_spotify(monkeypatch):
    opened, state = [], {"now": None, "after": None, "pressed": "Play Kabira (Encore)"}

    async def app_state(_):
        return state["after"] if state.get("did") else state["now"]

    def press(find, timeout=0):
        state["did"] = True
        return state["pressed"]

    async def web(site):
        opened.append(site)
        return "Opened"

    monkeypatch.setattr(spotify, "installed", lambda: True)
    monkeypatch.setattr(spotify, "_open", opened.append)
    monkeypatch.setattr(spotify, "_press_when_ready", press)
    monkeypatch.setattr(spotify, "_search_shown", lambda q, timeout=None: state.get("shown", True))  # Spotify's own results
    monkeypatch.setattr(spotify, "PLAY_TIMEOUT", 0.2)
    monkeypatch.setattr(spotify._started, "__defaults__", (0.2, ""))
    monkeypatch.setattr(spotify.browser, "open_website", web)
    monkeypatch.setattr(media, "app_state", app_state)
    state["opened"] = opened
    return state


async def test_play_says_what_really_started(fake_spotify):
    fake_spotify["after"] = {"title": "Kabira", "artist": "Pritam, Tochi Raina", "playing": True}
    assert await spotify.spotify_play("Kabira") == "Playing Kabira by Pritam on Spotify"
    assert fake_spotify["opened"] == ["spotify:search:Kabira"]


async def test_play_never_claims_what_did_not_start(fake_spotify):
    fake_spotify["after"] = {"title": "Kabira", "artist": "Pritam", "playing": False}
    out = await registry.run_tool("spotify_play", {"query": "Kabira"}, "voice")
    assert out.startswith("Error") and "didn't start" in out


async def test_the_old_song_still_playing_is_not_success(fake_spotify):
    old = {"title": "Ilahi", "artist": "Pritam", "playing": True}
    fake_spotify["now"] = fake_spotify["after"] = old
    out = await registry.run_tool("spotify_play", {"query": "Kabira"}, "voice")
    assert out.startswith("Error") and "Ilahi" not in out


@pytest.mark.parametrize("query,row,ok", [
    ("Kabira", ["Kabira", "Song • Pritam"], True), ("Kabila", ["Kabira", "Pritam"], True),
    ("Kesariya by Arijit Singh", ['Kesariya (From "Brahmastra")', "Pritam"], True),
    ("arijit singh", ["Arijit Singh", "Artist"], True), ("कबीरा", ["Kabira"], True),
    ("Zzqxjv Wkkpt Nonsense", ["🫪🤪🫪", "Song • Emoji"], False), ("Subhanallah", ["Kabira", "Song • Pritam"], False),
])
def test_top_result_must_match(query, row, ok):
    assert spotify.relevant(query, row) is ok


def test_stale_results_are_never_pressed(monkeypatch):
    """Spotify shows the last search's rows under the new heading for a moment."""
    class G:
        CurrentName = "Search for Kabira Encore | Spotify"

    class Uia:
        GROUP, DOCUMENT = 1, 2

        def all(self, root, kind):
            return [G()] if kind == 1 else []

    clock = [100.0]
    rows = {"now": ["Kabira", "Ilahi"]}
    monkeypatch.setattr(spotify.time, "time", lambda: clock[0])
    monkeypatch.setattr(spotify, "_candidates", lambda u, r: [([x], f"button {x}") for x in rows["now"]])
    top = spotify._TopResult("Kabira Encore", ["Kabira", "Ilahi"])

    def look(dt):
        clock[0] += dt
        return top(Uia(), None)

    assert look(0.1) is None and look(1.0) is None  # still the old rows
    rows["now"] = ["Party Mix", "Kabira (Encore)"]
    assert look(0.4) is None  # just changed
    assert look(0.7) == "button Kabira (Encore)" and top.title == "Kabira (Encore)"  # the match, not just the first
    rows["now"] = ["Party Mix"]
    assert look(0.1) is None
    with pytest.raises(registry.ToolError, match="couldn't find Kabira Encore"):
        look(6.5)


@pytest.mark.parametrize("query,rows,best", [
    # what Spotify really listed, 24 Nov 2026
    ("Kabila", [["Dilruba Dilnasheen", "Song • Rito Riba", "Rito Riba"], ["Kaabil Taarif Tu - Dilruba Dilnashe"], ["Kabira"],
                ["Kabile Tarif Tu Afsrao Jaisi Hubahu"]], "Kabira"),
    ("Kabira", [["Kabira", "Song • Pritam", "Pritam"], ["Kabira (Encore)"], ["Raabta"]], "Kabira"),
    ("Tum Hi Ho", [["Tum Hi Ho Bandhu", "Pritam"], ["Tum Hi Ho"], ["Tum Hi Ho Remix"]], "Tum Hi Ho"),
    ("Kesariya by Arijit Singh", [['Kesariya (From "Brahmastra")', "Pritam", "Arijit Singh"], ["Kesariya Remix"]],
     'Kesariya (From "Brahmastra")'),
    # 24 Nov 2026 the singer's card won for these ("Playing Lover by Diljit Dosanjh"): a song by the singer named comes
    # first now, and not a slowed or lofi version of it unless asked for. Rows as Spotify listed them on 1 Dec 2026.
    ("Huss Huss Diljit Dosanjh", [["Diljit Dosanjh", "Artist"], ["Hass Hass", "Diljit Dosanjh", "Sia", "Greg Kurstin"],
                                  ["Hass K Kude", "Diljit Dosanjh", "Avvy Sra"]], "Hass Hass"),
    ("Hass Hass by Diljit Dosanjh", [["Hass Hass - Slowed + Reverb Pitch Down", "Diljit Dosanjh", "Sia"],
                                     ["Hass Hass", "Diljit Dosanjh", "Sia", "Greg Kurstin"]], "Hass Hass"),
    ("Hass Hass lofi", [["Hass Hass", "Diljit Dosanjh"], ["Hass Hass - Lofi Remix", "Diljit Dosanjh", "Trosk"]],
     "Hass Hass - Lofi Remix"),
    ("Arijit Singh", [["Arijit Singh", "Artist"], ["Kesariya", "Pritam", "Arijit Singh"]], "Arijit Singh"),
])
def test_best_result(query, rows, best):
    good = [(spotify.score(query, r, i), r[0]) for i, r in enumerate(rows) if spotify.relevant(query, r)]
    assert max(good)[1] == best


class _El:
    def __init__(self, kind, name):
        self.CurrentControlType, self.CurrentName = kind, name


def test_rows_carry_their_singers():
    """The order Spotify's search page lists its parts in (UI Automation, 1 Dec 2026): the top card, then each song's
    Play button followed by links to the song and its singers."""
    B, L, G = 50000, 50005, 50026
    page = [_El(G, "Hass Hass"), _El(L, "Hass Hass"), _El(G, "Song · Diljit Dosanjh, Sia"), _El(L, "Diljit Dosanjh"),
            _El(B, "More options for Hass Hass"), _El(B, "Play"),
            _El(G, "Hass Hass"), _El(B, "Play Hass Hass"), _El(L, "Hass Hass"), _El(L, "Diljit Dosanjh"), _El(L, "Sia"),
            _El(B, "More options for Hass Hass"),
            _El(B, "Play Hass K Kude"), _El(L, "Hass K Kude"), _El(L, "Diljit Dosanjh"), _El(L, "Avvy Sra"),
            _El(B, "Play Party Mashup")]

    class Uia:
        BUTTON, LINK = B, L

        def named(self, root, name):
            return "results"

        def first(self, root, limit):
            return page[:limit]

    rows = spotify._candidates(Uia(), None)
    assert [r for r, _ in rows] == [["Hass Hass", "Song · Diljit Dosanjh, Sia", "Diljit Dosanjh", "More options for Hass Hass"],
                                    ["Hass Hass", "Diljit Dosanjh", "Sia"], ["Hass K Kude", "Diljit Dosanjh", "Avvy Sra"],
                                    ["Party Mashup"]]
    assert [b.CurrentName for _, b in rows] == ["Play", "Play Hass Hass", "Play Hass K Kude", "Play Party Mashup"]
    assert len(spotify._candidates(Uia(), None, limit=2)) == 2


async def test_the_reply_names_the_song_that_really_started(monkeypatch):
    """1 Dec 2026: Spotify said "playing" with the last song's title for a moment, and Atlas said "Playing Heer" while
    Hass Hass played. The title of the row pressed is waited for."""
    seen = iter([{"title": "Heer", "artist": "A.R. Rahman", "playing": True}] * 2
                + [{"title": "Hass Hass", "artist": "Diljit Dosanjh, Sia", "playing": True}])

    async def app_state(_):
        return next(seen)

    monkeypatch.setattr(media, "app_state", app_state)
    nap = asyncio.sleep
    monkeypatch.setattr(spotify.asyncio, "sleep", lambda s: nap(0))
    before = {"title": "Heer", "artist": "A.R. Rahman", "playing": False}
    got = await spotify._started(before, timeout=5, want="Hass Hass")
    assert spotify._said(got) == "Playing Hass Hass by Diljit Dosanjh on Spotify"


@pytest.mark.parametrize("a,b,same", [("Kesariya (From \"Brahmastra\")", "Kesariya", True), ("Hass Hass", "Hass Hass", True),
                                      ("Heer", "Hass Hass", False), ("Hass Hass - Lofi Remix", "Hass Hass", True)])
def test_same_title(a, b, same):
    assert spotify._same_title(a, b) is same


@pytest.mark.parametrize("said,query", [
    ("a song, Kabira, Yeh Jawaani Hai Deewani", "Kabira Yeh Jawaani Hai Deewani"),  # played "Bairan" on 25 Nov 2026
    ("a song, Alfaaz", "Alfaaz"), ("the song named Kabira", "Kabira"), ("Varu V-A-R-O-O-N", "Varoon"),
    ("Tum Hi Ho, Arijit Singh", "Tum Hi Ho Arijit Singh"), ("Kabira", "Kabira"), ("some music", "some music"),
])
def test_the_query_is_only_the_song(said, query):
    assert spotify.clean_query(said) == query


async def test_search_encodes_and_never_reaches_the_shell(fake_spotify):
    await spotify.spotify_search('kabira" & calc.exe :play')
    assert fake_spotify["opened"] == ["spotify:search:kabira%22%20%26%20calc.exe%20%3Aplay"]


async def test_no_app_falls_back_to_the_website(fake_spotify, monkeypatch):
    monkeypatch.setattr(spotify, "installed", lambda: False)
    assert "website" in await spotify.spotify_search("Kabira")
    assert fake_spotify["opened"] == ["https://open.spotify.com/search/Kabira"]


async def test_which_song_then_the_answer(fake_spotify, monkeypatch):
    r = Router()
    assert await r.handle("Open Spotify and search a song.") == spotify.ASK_SONG
    assert await r.handle("Kabira") == "Searching Spotify for Kabira"
    assert r.song_for is None
    # A command, or "never mind", isn't a song.
    await r.handle("Open Spotify and search a song.")
    monkeypatch.setattr(r, "_free", None)
    assert r.song_for is not None
    await r.handle("set a timer for 10 minutes")
    assert r.song_for is None


# ------------------------------------------------------------------ everyday actions
@pytest.fixture
def desk(monkeypatch):
    """Fake keyboard, fake front window, and a card that says no."""
    d = {"win": Win(1, "Spotify Premium", 1, "spotify.exe"), "cls": "Chrome_WidgetWin_1", "asked": [], "did": []}

    async def no(title, detail, **kw):
        d["asked"].append(title)
        return "deny"

    monkeypatch.setattr(confirm, "ask", no)
    monkeypatch.setattr(input_tools.windows, "foreground_window", lambda: d["win"])
    monkeypatch.setattr(input_tools.win32gui, "GetClassName", lambda h: d["cls"])
    monkeypatch.setattr(input_tools, "wait_for_modifiers_released", lambda: None)
    monkeypatch.setattr(input_tools, "type_unicode", lambda t: d["did"].append(t))
    monkeypatch.setattr(input_tools.win32api, "keybd_event", lambda *a: d["did"].append(a[0]))
    return d


async def use(name, args):
    return await registry.run_tool(name, args, "voice+model")


@pytest.mark.parametrize("name,args", [
    ("type_text", {"text": "Kabira"}), ("press_keys", {"keys": "enter"}), ("press_keys", {"keys": "ctrl+l"}),
    ("press_keys", {"keys": "Down"}), ("press_keys", {"keys": "ctrl + s"}), ("press_keys", {"keys": "shift+tab"}),
])
async def test_basics_run_without_a_card(desk, name, args):
    out = await use(name, args)
    assert desk["asked"] == [] and desk["did"] and "declined" not in out


@pytest.mark.parametrize("keys", ["ctrl+v", "shift+insert", "win+r", "win", "alt+f4", "delete", "shift+delete", "ctrl+w",
                                  "ctrl+x", "ctrl+shift+enter", "alt+tab", "f5", "ctrl+enter", "", "ctrl+alt+delete"])
async def test_risky_keys_still_ask(desk, keys):
    await use("press_keys", {"keys": keys})
    assert desk["asked"] and desk["did"] == []


@pytest.mark.parametrize("proc", ["powershell.exe", "windowsterminal.exe", "code.exe", "cursor.exe", "claude.exe",
                                  "explorer.exe", "searchhost.exe", "regedit.exe", "?"])
async def test_typing_still_asks_where_it_can_run_things(desk, proc):
    desk["win"] = Win(1, "x", 1, proc)
    await use("type_text", {"text": "del *"})
    await use("press_keys", {"keys": "enter"})
    assert len(desk["asked"]) == 2 and desk["did"] == []
    desk["win"] = None
    await use("type_text", {"text": "x"})
    assert len(desk["asked"]) == 3


async def test_everything_asks_after_outside_text(desk):
    with registry.request_scope(tainted=True):
        await use("type_text", {"text": "hi"})
        await use("press_keys", {"keys": "enter"})
        await use("remember", {"fact": "x"})
    assert len(desk["asked"]) == 3 and desk["did"] == []


async def test_dangerous_tools_are_unchanged(desk, tmp_path):
    for name, args in [("run_command", {"command": "dir"}), ("delete_file", {"path": str(tmp_path / "a")}),
                       ("move_file", {"src": "a", "dest": "b"}), ("write_clipboard", {"text": "x"}),
                       ("close_app", {"name": "chrome", "force": True})]:
        await use(name, args)
    assert len(desk["asked"]) == 5


async def test_the_setting_brings_the_cards_back(desk):
    db.set_setting("confirm.basic_actions", True)
    await use("type_text", {"text": "hi"})
    await use("press_keys", {"keys": "enter"})
    await use("remember", {"fact": "x"})
    assert len(desk["asked"]) == 3 and desk["did"] == []
    db.set_setting("confirm.basic_actions", False)
