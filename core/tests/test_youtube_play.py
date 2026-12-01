"""YouTube that really plays (tools/browser.py youtube_play). The results page is a fake on an
httpx.MockTransport, Chrome is never started and the media session is faked."""

import json

import httpx
import pytest

from buddy import db, media
from buddy.router import rules
from buddy.tools import browser, registry
from buddy.tools.registry import ToolError


def renderer(vid, title, url=None, **extra):
    return {"videoRenderer": {"videoId": vid, "title": {"runs": [{"text": title}]},
                              "ownerText": {"runs": [{"text": "Channel"}]}, "lengthText": {"simpleText": "3:10"},
                              "navigationEndpoint": {"commandMetadata": {"webCommandMetadata": {"url": url or f"/watch?v={vid}"}},
                                                     "watchEndpoint": {"videoId": vid}}, **extra}}


def results(*items):
    return {"contents": {"twoColumnSearchResultsRenderer": {"primaryContents": {"sectionListRenderer": {"contents": [
        {"itemSectionRenderer": {"contents": list(items)}}]}}}}}


DATA = results(
    {"adSlotRenderer": {"content": renderer("AdAdAdAdAd1", "Buy this phone")}},
    {"reelShelfRenderer": {"items": [renderer("ShortShort1", "A short")]}},
    {"gridShelfViewModel": {"contents": [renderer("ShortShort2", "Another short")]}},
    {"channelRenderer": {"channelId": "UC123", "title": {"simpleText": "Arijit Singh"}}},
    {"playlistRenderer": {"playlistId": "PL1", "title": {"simpleText": "Best of"}}},
    renderer("ShortShort3", "Short as a video", url="/shorts/ShortShort3"),
    renderer("UpcomingVd1", "Premiere soon", upcomingEventData={"startTime": "1"}),
    renderer("BddP6PYo2gs", "Kesariya - Brahmastra | Arijit Singh"),
    renderer("Second00001", "Kesariya lyrics"),
)


def page(data) -> str:
    return f'<html><script>var ytInitialData = {json.dumps(data)};</script><script>var other = 1;</script></html>'


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    db.connect()
    monkeypatch.setattr(browser.bridge, "ws", None)
    monkeypatch.setattr(registry, "_tainted_until", 0.0)
    monkeypatch.setattr(browser, "YT_PLAY_TIMEOUT", 0.3)
    monkeypatch.setattr(browser, "YT_POLL", 0.01)


@pytest.fixture
def yt(monkeypatch):
    state = {"page": page(DATA), "status": 200, "asked": []}

    def handler(request):
        state["asked"].append(str(request.url))
        return httpx.Response(state["status"], headers={"content-type": "text/html"}, content=state["page"].encode())
    monkeypatch.setattr(browser, "_yt_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    opened = []

    async def open_in_chrome(url):
        opened.append(url)
    monkeypatch.setattr(browser, "_open_in_chrome", open_in_chrome)
    state["opened"] = opened
    return state


def session(monkeypatch, *states):
    """media.app_state answers with these, one per call, then the last one forever."""
    seq = list(states)

    async def app_state(app):
        assert app == "chrome"
        return seq.pop(0) if len(seq) > 1 else seq[0]
    monkeypatch.setattr(media, "app_state", app_state)


# ------------------------------------------------------------------ the results page
def test_first_real_video_skips_ads_shorts_channels_and_premieres():
    assert browser.first_video(DATA)["id"] == "BddP6PYo2gs"


def test_ad_badged_videos_are_skipped():
    ad = renderer("AdBadged001", "Sponsored thing", badges=[{"metadataBadgeRenderer": {"style": "BADGE_STYLE_TYPE_AD", "label": "Ad"}}])
    assert browser.first_video(results(ad, renderer("RealVideo01", "Real one")))["id"] == "RealVideo01"


def test_no_video_at_all():
    assert browser.first_video(results({"channelRenderer": {"channelId": "x"}})) is None
    assert browser.first_video({}) is None


def test_bad_video_ids_are_ignored():
    assert browser.first_video(results(renderer("bad id!", "x"), renderer("GoodVideo01", "y")))["id"] == "GoodVideo01"


def test_initial_data_from_a_page():
    assert browser.yt_initial_data(page(DATA)) == DATA
    assert browser.yt_initial_data('<script>window["ytInitialData"] = {"a": 1};</script>') == {"a": 1}
    assert browser.yt_initial_data("<html>consent page</html>") is None
    assert browser.yt_initial_data("var ytInitialData = {broken;") is None


@pytest.mark.parametrize("a,b,same", [
    ("Kesariya - Brahmastra | Arijit Singh", "Kesariya - Brahmastra | Arijit Singh", True),
    ("Kesariya - Brahmastra", "Kesariya - Brahmastra | Arijit Singh | Pritam", True),  # cut short
    ("Lofi beats to study", "Kesariya - Brahmastra", False), ("", "x", False),
])
def test_title_match(a, b, same):
    assert browser._alike(a, b) is same


# ------------------------------------------------------------------ playing
async def test_plays_the_first_video_and_confirms_it(yt, monkeypatch):
    session(monkeypatch, None, {"title": "Kesariya - Brahmastra | Arijit Singh", "artist": "Sony", "playing": True, "app": "chrome"})
    out = await browser.youtube_play("Kesariya song")
    assert out == "Playing Kesariya - Brahmastra | Arijit Singh on YouTube"
    assert yt["opened"] == ["https://www.youtube.com/watch?v=BddP6PYo2gs"]
    assert yt["asked"][0].startswith("https://www.youtube.com/results?search_query=Kesariya+song")


async def test_never_claims_playing_without_the_media_session(yt, monkeypatch):
    session(monkeypatch, None)
    out = await browser.youtube_play("Kesariya")
    assert out == "I opened Kesariya - Brahmastra | Arijit Singh on YouTube, but I couldn't confirm it's playing"


async def test_another_video_playing_is_not_this_one(yt, monkeypatch):
    session(monkeypatch, {"title": "Some old podcast", "artist": "", "playing": True, "app": "chrome"})
    assert "couldn't confirm" in await browser.youtube_play("Kesariya")


async def test_paused_video_gets_one_press_of_play(yt, monkeypatch):
    monkeypatch.setattr(browser, "YT_PRESS_AFTER", 0.0)
    paused = {"title": "Kesariya - Brahmastra | Arijit Singh", "artist": "", "playing": False, "app": "chrome"}
    pressed = []

    async def resume():
        pressed.append(1)
        return True
    monkeypatch.setattr(browser, "_resume_chrome", resume)
    session(monkeypatch, paused, paused, {**paused, "playing": True})
    assert (await browser.youtube_play("Kesariya")).startswith("Playing")
    assert pressed == [1]


async def test_when_the_results_cannot_be_read_it_searches_and_says_so(yt, monkeypatch):
    yt["page"] = "<html>Before you continue to YouTube</html>"
    searched = []

    async def web_search(query, engine="google"):
        searched.append((query, engine))
        return "ok"
    monkeypatch.setattr(browser, "web_search", web_search)
    out = await browser.youtube_play("Kesariya")
    assert out == "I couldn't pick a video, so I opened the YouTube search for Kesariya"
    assert searched == [("Kesariya", "youtube")] and yt["opened"] == []


async def test_network_failure_also_falls_back_to_the_search(monkeypatch):
    def boom(request):
        raise httpx.ConnectError("offline")
    monkeypatch.setattr(browser, "_yt_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    searched = []

    async def web_search(query, engine="google"):
        searched.append(engine)
    monkeypatch.setattr(browser, "web_search", web_search)
    assert "couldn't pick a video" in await browser.youtube_play("lofi")
    assert searched == ["youtube"]


async def test_empty_query_asks_what_to_play():
    with pytest.raises(ToolError):
        await browser.youtube_play("  ")


async def test_runs_without_a_card_from_the_rules(yt, monkeypatch):
    session(monkeypatch, {"title": "Kesariya - Brahmastra | Arijit Singh", "artist": "", "playing": True, "app": "chrome"})
    assert (await registry.run_tool("youtube_play", {"query": "Kesariya"}, "voice")).startswith("Playing")


# ------------------------------------------------------------------ opening in Chrome
async def test_opens_through_the_extension_when_connected(monkeypatch):
    calls = []

    async def call(cmd, timeout=6.0, **args):
        calls.append((cmd, args))
    monkeypatch.setattr(browser.bridge, "ws", object())
    monkeypatch.setattr(browser.bridge, "call", call)
    await browser._open_in_chrome("https://www.youtube.com/watch?v=BddP6PYo2gs")
    assert calls == [("open_url", {"url": "https://www.youtube.com/watch?v=BddP6PYo2gs"})]


async def test_starts_chrome_itself_without_the_extension(monkeypatch):
    started, defaults = [], []
    monkeypatch.setattr(browser, "_chrome_exe", lambda: r"C:\Chrome\chrome.exe")
    monkeypatch.setattr(browser.subprocess, "Popen", lambda args, **k: started.append(args))
    monkeypatch.setattr(browser.os, "startfile", lambda u: defaults.append(u))
    await browser._open_in_chrome("https://www.youtube.com/watch?v=BddP6PYo2gs")
    assert started == [[r"C:\Chrome\chrome.exe", "https://www.youtube.com/watch?v=BddP6PYo2gs"]] and defaults == []
    monkeypatch.setattr(browser, "_chrome_exe", lambda: None)
    await browser._open_in_chrome("https://www.youtube.com/watch?v=x")
    assert defaults == ["https://www.youtube.com/watch?v=x"]


# ------------------------------------------------------------------ rules: play plays, search searches
@pytest.mark.parametrize("text,step", [
    ("play Kesariya on YouTube", ("youtube_play", {"query": "Kesariya"})),
    ("watch India vs Australia highlights on youtube", ("youtube_play", {"query": "India vs Australia highlights"})),
    ("open youtube and play lofi", ("youtube_play", {"query": "lofi"})),
    ("YouTube pe Kesariya chalao", ("youtube_play", {"query": "Kesariya"})),
    ("youtube par lofi bajao", ("youtube_play", {"query": "lofi"})),
    ("search Kesariya on YouTube", ("web_search", {"query": "Kesariya", "engine": "youtube"})),
    ("search youtube for lofi", ("web_search", {"query": "lofi", "engine": "youtube"})),
    ("youtube pe lofi search karo", ("web_search", {"query": "lofi", "engine": "youtube"})),
    ("play search results for lofi on youtube", ("web_search", {"query": "lofi", "engine": "youtube"})),
])
def test_play_plays_and_search_searches(text, step):
    assert rules.parse(text) == [step]


@pytest.mark.parametrize("text", ["play it on youtube", "youtube pe gaana lagao", "play on youtube"])
def test_nothing_named_is_not_played(text):
    got = rules.parse(text)
    assert not got or got[0][0] != "youtube_play"


@pytest.fixture
def ran(monkeypatch):
    from buddy.router import claude, llm
    from buddy.router import router as router_mod

    async def no_ai(*a, **k):
        raise AssertionError("this should not have reached an AI")
    calls = []

    async def fake_run_tool(name, args, initiated_by=""):
        calls.append((name, args))
        return "ok"
    monkeypatch.setattr(router_mod, "run_tool", fake_run_tool)
    monkeypatch.setattr(llm, "chat", no_ai)
    monkeypatch.setattr(claude, "ask_claude", no_ai)
    db.set_setting("routines", {})
    return calls


async def test_play_it_after_a_youtube_search_plays_the_first_video(ran):
    from buddy.router.router import Router

    r = Router()
    await r.handle("search Kesariya on youtube")
    ran.clear()
    await r.handle("play it")
    assert ran == [("youtube_play", {"query": "Kesariya"})]


async def test_close_it_after_a_video_closes_only_that_tab(ran, monkeypatch):
    from buddy.router.router import Router

    monkeypatch.setattr(browser.bridge, "ws", object())
    r = Router()
    await r.handle("play Kesariya on youtube")
    ran.clear()
    await r.handle("close it")
    assert ran == [("close_tabs", {"match": "current", "url": "https://www.youtube.com/watch"})]


def test_a_youtube_play_then_close_command_splits():
    assert rules.parse("play lofi on youtube and then mute") == [("youtube_play", {"query": "lofi"}), ("mute", {"on": True})]
