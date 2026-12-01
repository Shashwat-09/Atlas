"""Opening apps and sites, and searching in them, the many ways it is said (English and Hinglish).

The Start menu is a fake with the apps the owner has (Spotify, WhatsApp, Brave, Edge, Chrome, VS Code, File Explorer,
Settings, Notepad, Word, Excel) and the near names that used to open the wrong app (Filee, Git CMD, WSL Settings).
Nothing is opened, launched or typed here: parse() only says what would run."""

import subprocess
import threading
import time

import pytest

from buddy import db, media
from buddy.router import rules
from buddy.tools import apps, appsearch, browser, site_check, windows
from buddy.tools.registry import ToolError
from buddy.tools.windows import Win

REAL_LOAD_INDEX = apps._load_index

START_MENU = [
    {"Name": "Spotify", "AppID": "SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify"},
    {"Name": "WhatsApp", "AppID": "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"},
    {"Name": "Brave", "AppID": "{6D809377-6AF0-444B-8957-A3773F02200E}\\BraveSoftware\\Brave-Browser\\Application\\brave.exe"},
    {"Name": "Microsoft Edge", "AppID": "MSEdge"},
    {"Name": "Google Chrome", "AppID": "Chrome"},
    {"Name": "Visual Studio Code", "AppID": "Microsoft.VisualStudioCode"},
    {"Name": "File Explorer", "AppID": "Microsoft.Windows.Explorer"},
    {"Name": "Settings", "AppID": "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel"},
    {"Name": "Notepad", "AppID": "Microsoft.WindowsNotepad_8wekyb3d8bbwe!App"},
    {"Name": "Word", "AppID": "Microsoft.Office.WINWORD.EXE.15"},
    {"Name": "Excel", "AppID": "Microsoft.Office.EXCEL.EXE.15"},
    # Near names that fuzzy matching used to pick: "files", "cmd", "wifi settings", "notepad++".
    {"Name": "Filee", "AppID": "Filee.App"},
    {"Name": "Git CMD", "AppID": "{6D809377-6AF0-444B-8957-A3773F02200E}\\Git\\git-cmd.exe"},
    {"Name": "Command Prompt", "AppID": "{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\cmd.exe"},
    {"Name": "WSL Settings", "AppID": "MicrosoftCorporationII.WSL_8wekyb3d8bbwe!WslSettings"},
    {"Name": "Microsoft Store", "AppID": "Microsoft.WindowsStore_8wekyb3d8bbwe!App"},
    {"Name": "This PC", "AppID": "Microsoft.Windows.Computer"},
]


@pytest.fixture(autouse=True)
def start_menu(monkeypatch):
    db.connect()
    db.set_setting("aliases", {})
    monkeypatch.setattr(apps, "_load_index", lambda *a, **k: START_MENU)
    monkeypatch.setattr(rules, "_proc_names", lambda: set())
    monkeypatch.setattr(rules, "_running", lambda n: False)
    monkeypatch.setattr(browser.bridge, "ws", None)


def web(q, engine="google", **kw):
    return [("web_search", {"query": q, "engine": engine, **kw})]


def site(s, **kw):
    return [("open_website", {"site": s, **kw})]


def app(n):
    return [("open_app", {"name": n})]


# ------------------------------------------------------------------ 1. search phrasing
SEARCH_PHRASING = [
    # browser and web words are where to search, never what to search for
    ("search cricket score in chrome", web("cricket score", browser="chrome")),
    ("search cricket score on chrome", web("cricket score", browser="chrome")),
    ("search in chrome for cricket score", web("cricket score", browser="chrome")),
    ("search the web for black holes", web("black holes")),
    ("search online for black holes", web("black holes")),
    ("search on the internet for black holes", web("black holes")),
    ("search black holes on google chrome", web("black holes", browser="chrome")),
    ("search black holes on the web", web("black holes")),
    ("look up black holes online", web("black holes")),
    ("web search black holes", web("black holes")),
    ("internet search for black holes", web("black holes")),
    ("do a google search for black holes", web("black holes")),
    ("do a quick search on black holes", web("black holes")),
    ("google search black holes", web("black holes")),
    ("do a youtube search for lofi", web("lofi", "youtube")),
    # ... unless the words are what the question is about
    ("search how to clear cache in chrome", web("how to clear cache in chrome")),
    ("search how to make money online", web("how to make money online")),
    ("search for best pizza in pune", web("best pizza in pune")),
    ("search for salt and pepper", web("salt and pepper")),
    ("search for x factor", web("x factor")),
    # sites that search for themselves
    ("search iphone 16 on flipkart", web("iphone 16", "flipkart")),
    ("find iphone 16 on flipkart", web("iphone 16", "flipkart")),
    ("open flipkart and search for iphone 16", web("iphone 16", "flipkart")),
    ("search flipkart for iphone 16", web("iphone 16", "flipkart")),
    ("search for shoes on myntra", web("shoes", "myntra")),
    ("search stranger things on netflix", web("stranger things", "netflix")),
    ("open netflix and search stranger things", web("stranger things", "netflix")),
    ("search for stranger things on prime video", web("stranger things", "prime video")),
    ("search panchayat on amazon prime", web("panchayat", "prime video")),
    ("search ipl on hotstar", web("ipl", "hotstar")),
    ("search kabira on youtube music", web("kabira", "youtube music")),
    ("search software jobs on linkedin", web("software jobs", "linkedin")),
    ("search pasta recipes on reddit", web("pasta recipes", "reddit")),
    ("search elon musk on x", web("elon musk", "x")),
    ("search elon musk on twitter", web("elon musk", "x")),
    ("search virat kohli on instagram", web("virat kohli", "instagram")),
    ("search pizza on bing", web("pizza", "bing")),
    ("search privacy tips on duckduckgo", web("privacy tips", "duckduckgo")),
    ("search invoice in gmail", web("invoice", "gmail")),
    ("search the budget sheet in google drive", web("the budget sheet", "drive")),
    ("search black holes on perplexity", web("black holes", "perplexity")),
    ("search for petrol pumps on google maps", web("petrol pumps", "maps")),
    ("search headphones in amazon", web("headphones", "amazon")),
    ("search youtube and in this youtube search any podcast", web("podcast", "youtube")),
    ("open youtube and search lofi there", web("lofi", "youtube")),
    ("search on youtube", site("youtube")),
    ("search youtube", site("youtube")),
    ("search on flipkart", site("flipkart")),
    # sites people open by name
    ("open flipkart", site("flipkart")),
    ("go to flipkart", site("flipkart")),
    ("open prime video", site("prime video")),
    ("open youtube music", site("youtube music")),
    ("open hotstar", site("hotstar")),
    ("open swiggy", site("swiggy")),
    ("open zomato", site("zomato")),
    ("open perplexity", site("perplexity")),
    ("flipkart", site("flipkart")),
    # Hinglish
    ("flipkart pe iphone search karo", web("iphone", "flipkart")),
    ("flipkart kholo", site("flipkart")),
    ("flipkart kholo aur iphone search karo", web("iphone", "flipkart")),
    ("netflix pe stranger things search karo", web("stranger things", "netflix")),
    ("insta pe virat kohli search karo", web("virat kohli", "instagram")),
    ("myntra pe shoes dhundo", web("shoes", "myntra")),
    ("amazon pe headphones search karo", web("headphones", "amazon")),
    ("youtube pe lofi search karo", web("lofi", "youtube")),
]


@pytest.mark.parametrize("text,expected", SEARCH_PHRASING)
def test_search_phrasing(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("text", [
    # an app or a site named at the end is never Googled with its name in the query
    "search for x in zomato", "search for biryani on swiggy",
])
def test_a_site_without_its_own_search_is_not_googled(text):
    assert rules.parse(text) is None


@pytest.mark.parametrize("engine,query,url", [
    ("flipkart", "iphone 16", "https://www.flipkart.com/search?q=iphone+16"),
    ("myntra", "running shoes", "https://www.myntra.com/running-shoes?rawQuery=running+shoes"),
    ("prime video", "the boys", "https://www.primevideo.com/search/?phrase=the+boys"),
    ("hotstar", "ipl", "https://www.hotstar.com/in/explore?search_query=ipl"),
    ("youtube music", "kabira", "https://music.youtube.com/search?q=kabira"),
    ("linkedin", "jobs", "https://www.linkedin.com/search/results/all/?keywords=jobs"),
    ("x", "news", "https://x.com/search?q=news"),
    ("twitter", "news", "https://x.com/search?q=news"),
    ("spotify", "lo fi", "https://open.spotify.com/search/lo%20fi"),
    ("maps", "cafes near me", "https://www.google.com/maps/search/cafes%20near%20me"),
    ("google", "a&b", "https://www.google.com/search?q=a%26b"),
    ("nothing like it", "cats", "https://www.google.com/search?q=cats"),
])
def test_search_links(engine, query, url):
    assert browser.search_url(query, engine) == url


# ------------------------------------------------------------------ 2. the browser named
BROWSER_NAMED = [
    ("open youtube in chrome", site("youtube", browser="chrome")),
    ("open gmail in chrome", site("gmail", browser="chrome")),
    ("open whatsapp in chrome", site("whatsapp", browser="chrome")),  # the site, though the app is installed
    ("open flipkart in brave", site("flipkart", browser="brave")),
    ("open youtube on brave", site("youtube", browser="brave")),
    ("open youtube in brave browser", site("youtube", browser="brave")),
    ("open youtube using microsoft edge", site("youtube", browser="edge")),
    ("open flipkart.com in firefox", site("flipkart.com", browser="firefox")),
    ("open chrome and whatsapp", site("whatsapp")),
    ("launch chrome and spotify", site("spotify")),
    ("open chrome and youtube", site("youtube")),
    ("open brave and youtube", site("youtube", browser="brave")),
    ("open brave and whatsapp", site("whatsapp", browser="brave")),
    ("open edge and go to flipkart", site("flipkart", browser="edge")),
    ("open brave and search for podcasts", web("podcasts", browser="brave")),
    ("open edge and search for news", web("news", browser="edge")),
    ("open brave browser and search youtube and in this youtube search any podcast",
     web("podcast", "youtube", browser="brave")),
    ("search cricket score in brave", web("cricket score", browser="brave")),
    ("search in edge for cricket score", web("cricket score", browser="edge")),
    ("search lofi on youtube in chrome", web("lofi", "youtube", browser="chrome")),
    ("play kesariya on youtube in brave", [("youtube_play", {"query": "kesariya", "browser": "brave"})]),
    ("open youtube on chrome and play kesariya", [("youtube_play", {"query": "kesariya", "browser": "chrome"})]),
    ("open youtube in brave and search lofi", web("lofi", "youtube", browser="brave")),
    # incognito and InPrivate
    ("open chrome in incognito", site("", browser="chrome", private=True)),
    ("open an incognito window", site("", private=True)),
    ("open incognito", site("", private=True)),
    ("open edge inprivate", site("", browser="edge", private=True)),
    ("open a private window in firefox", site("", browser="firefox", private=True)),
    ("open youtube in incognito", site("youtube", private=True)),
    ("open youtube in chrome incognito", site("youtube", browser="chrome", private=True)),
    ("search cats in incognito", web("cats", private=True)),
    # Hinglish
    ("chrome mein youtube kholo", site("youtube", browser="chrome")),
    ("chrome mein flipkart kholo", site("flipkart", browser="chrome")),
    ("brave mein whatsapp kholo", site("whatsapp", browser="brave")),
    ("brave pe lofi search karo", web("lofi", browser="brave")),
    ("chrome incognito mein kholo", site("", browser="chrome", private=True)),
    ("incognito kholo", site("", private=True)),
    # not a page, or no browser to name: as before
    ("open brave", app("brave")),
    ("open brave and set volume to 20", app("brave") + [("set_volume", {"percent": 20})]),
    ("open chrome and search for cats", app("chrome") + web("cats")),
    ("open notepad in chrome", None),
]


@pytest.mark.parametrize("text,expected", BROWSER_NAMED)
def test_the_browser_named(text, expected):
    assert rules.parse(text) == expected


# ------------------------------------------------------------------ the browser tools (nothing is launched)
@pytest.fixture
def launched(monkeypatch):
    """Popen and startfile write down what would start; the front window is whatever the test says."""
    got = {"popen": [], "startfile": [], "front": None, "behind": []}

    class Popen:
        def __init__(self, args, **kw):
            got["popen"].append(list(args))

    monkeypatch.setattr(browser.subprocess, "Popen", Popen)
    monkeypatch.setattr(browser.os, "startfile", got["startfile"].append, raising=False)
    monkeypatch.setattr(windows, "foreground_window", lambda: got["front"])
    monkeypatch.setattr(windows, "list_windows", lambda frames=False: got["behind"])
    monkeypatch.setattr(site_check.browser_shows, "__defaults__", (0.05,))
    monkeypatch.setattr(site_check.private_window_shows, "__defaults__", (0.05,))
    exes = {"brave": r"C:\B\brave.exe", "edge": r"C:\E\msedge.exe", "chrome": r"C:\C\chrome.exe", "firefox": None}
    monkeypatch.setattr(browser, "browser_exe", lambda n: exes.get(browser.browser_name(n)))
    return got


async def test_a_search_in_brave_opens_in_brave_and_is_checked_there(launched):
    launched["front"] = Win(1, "podcasts - Google Search - Brave", 1, "brave.exe")
    out = await browser.web_search("podcasts", browser="brave")
    assert launched["popen"] == [[r"C:\B\brave.exe", "https://www.google.com/search?q=podcasts"]]
    assert out == "Searching Google for podcasts in Brave"


async def test_a_search_shown_in_another_browser_does_not_count(launched):
    launched["front"] = Win(1, "podcasts - Google Search - Google Chrome", 1, "chrome.exe")
    assert await browser.web_search("podcasts", browser="brave") == "I tried to search Google for podcasts in Brave"


async def test_a_search_behind_the_notch_still_counts(launched):
    # Typed in the notch, which stays in front: the results in a browser window behind it are seen there.
    launched["front"] = Win(1, "Atlas", 1, "buddy-island.exe")
    launched["behind"] = [Win(2, "cats - Google Search - Google Chrome", 2, "chrome.exe")]
    assert await browser.web_search("cats") == "Searching Google for cats"
    launched["behind"] = [Win(2, "cats - Google Search - Google Chrome", 2, "chrome.exe")]
    assert await browser.web_search("cats", browser="brave") == "I tried to search Google for cats in Brave"
    # A site's name alone is never enough behind: an old Netflix tab says nothing about this search.
    launched["behind"] = [Win(2, "Netflix - Google Chrome", 2, "chrome.exe")]
    assert await browser.web_search("dark", "netflix") == "I tried to search Netflix for dark"


async def test_a_search_without_a_browser_still_checks_before_saying_so(launched):
    launched["front"] = Win(1, "a.txt - Notepad", 1, "notepad.exe")
    assert await browser.web_search("cats") == "I tried to search Google for cats"
    assert launched["startfile"] == ["https://www.google.com/search?q=cats"]
    launched["front"] = Win(1, "cats - Google Search - Google Chrome", 1, "chrome.exe")
    assert await browser.web_search("cats") == "Searching Google for cats"


async def test_a_site_search_whose_title_has_only_the_site(launched):
    launched["front"] = Win(1, "Netflix - Google Chrome", 1, "chrome.exe")
    assert await browser.web_search("stranger things", "netflix") == "Searching Netflix for stranger things"


async def test_a_search_with_the_extension_checks_the_tab(monkeypatch, launched):
    tabs = [[], [{"url": "https://www.google.com/search?q=cats&sca=1"}]]

    async def call(cmd, timeout=6.0, **args):
        return tabs.pop(0) if cmd == "list_tabs" and tabs else (True if cmd == "open_url" else [])

    monkeypatch.setattr(browser.bridge, "ws", object())
    monkeypatch.setattr(browser.bridge, "call", call)
    assert await browser.web_search("cats") == "Searching Google for cats"


async def test_a_site_in_edge(launched):
    launched["front"] = Win(1, "YouTube - Microsoft Edge", 1, "msedge.exe")
    assert await browser.open_website("youtube", browser="edge") == "Opened youtube.com in Edge"
    assert launched["popen"] == [[r"C:\E\msedge.exe", "https://www.youtube.com"]]


async def test_a_browser_that_is_not_installed_says_so(launched):
    launched["front"] = Win(1, "YouTube - Google Chrome", 1, "chrome.exe")
    out = await browser.open_website("youtube", browser="firefox")
    assert out == "I couldn't find Firefox, so I opened youtube.com in your default browser"
    assert launched["startfile"] == ["https://www.youtube.com"] and launched["popen"] == []


async def test_private_windows(launched):
    launched["front"] = Win(1, "New Incognito Tab - Google Chrome (Incognito)", 1, "chrome.exe")
    assert await browser.open_website("", browser="chrome", private=True) == "Opened an incognito Chrome window"
    assert launched["popen"][-1] == [r"C:\C\chrome.exe", "--incognito"]
    launched["front"] = Win(1, "New InPrivate tab - [InPrivate] - Microsoft Edge", 1, "msedge.exe")
    assert await browser.open_website("", browser="edge", private=True) == "Opened an InPrivate Edge window"
    assert launched["popen"][-1] == [r"C:\E\msedge.exe", "--inprivate"]
    launched["front"] = Win(1, "YouTube - Brave", 1, "brave.exe")
    out = await browser.open_website("youtube", browser="brave", private=True)
    assert launched["popen"][-1] == [r"C:\B\brave.exe", "--incognito", "https://www.youtube.com"]
    assert out == "Opened youtube.com in an incognito window in Brave"


async def test_only_web_addresses_reach_a_browser(launched):
    # A model's "site" that isn't a web address becomes a Google search, never a switch for the browser.
    await browser.open_website("--disable-web-security", browser="brave")
    assert launched["popen"][-1][1].startswith("https://www.google.com/search?q=")
    with pytest.raises(ToolError):
        await browser.open_in("file:///C:/x.html", "brave")


def test_browser_programs_from_the_start_menu(monkeypatch, tmp_path):
    exe = tmp_path / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    monkeypatch.setattr(browser, "_app_path", lambda e: None)
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    monkeypatch.setattr(browser, "_INSTALL_PATHS", {})
    assert browser.browser_exe("brave browser") == str(exe)
    assert browser.browser_exe("netscape") is None
    assert browser.browser_name("Google Chrome") == "chrome" and browser.browser_name("MS Edge") == "edge"


async def test_youtube_plays_in_the_browser_named(monkeypatch, launched):
    async def find(q):
        return {"id": "BddP6PYo2gs", "title": "Kesariya", "channel": "x", "length": "4:28"}

    asked = []

    async def app_state(app):
        asked.append(app)
        return {"title": "Kesariya", "artist": "", "playing": True, "app": app}

    monkeypatch.setattr(browser, "find_video", find)
    monkeypatch.setattr(media, "app_state", app_state)
    assert await browser.youtube_play("kesariya", browser="brave") == "Playing Kesariya on YouTube in Brave"
    assert launched["popen"] == [[r"C:\B\brave.exe", "https://www.youtube.com/watch?v=BddP6PYo2gs"]]
    assert asked == ["brave"]


# ------------------------------------------------------------------ 3. the right app, or none
def settings(page):
    return [("open_settings", {"page": page})]


def folder(name):
    return [("open_path", {"path": name})]


OPENING = [
    ("open files", app("files")), ("open my files", app("files")), ("open cmd", app("cmd")),
    ("open command prompt", app("command prompt")), ("open file explorer", app("file explorer")),
    ("open explorer", app("explorer")), ("open this pc", app("this pc")), ("open my computer", app("computer")),
    ("open vs code", app("vs code")), ("open word", app("word")), ("open excel", app("excel")),
    ("open microsoft store", app("microsoft store")), ("open store", app("store")), ("open edge", app("edge")),
    ("open brave browser", app("brave")), ("open the whatsapp app", app("whatsapp")), ("open settings", app("settings")),
    ("open the settings app", app("settings")), ("launch spotify", app("spotify")),
    # websites, never an app with a near name
    ("open google", site("google")), ("open whatsapp web", site("whatsapp web")), ("open youtube", site("youtube")),
    # look-alikes are for a model to decide, never a wrong app
    ("open notepad++", None), ("open notepad plus", None),
    # Settings pages
    ("open wifi settings", settings("wifi")), ("open bluetooth settings", settings("bluetooth")),
    ("open settings for bluetooth", settings("bluetooth")), ("open windows update", settings("windows update")),
    ("open display settings", settings("display")), ("open sound settings", settings("sound")),
    ("open the apps settings", settings("apps")), ("show me battery settings", settings("battery")),
    ("open privacy settings", settings("privacy")), ("open personalization settings", settings("personalization")),
    ("open network settings", settings("network")), ("go to bluetooth settings", settings("bluetooth")),
    ("bluetooth settings kholo", settings("bluetooth")), ("wifi settings kholo", settings("wifi")),
    # the user's folders
    ("open downloads", folder("Downloads")), ("open my downloads folder", folder("Downloads")),
    ("open documents folder", folder("Documents")), ("open the pictures folder", folder("Pictures")),
    ("open my music", folder("Music")), ("open desktop", folder("Desktop")), ("open my videos", folder("Videos")),
    ("downloads folder kholo", folder("Downloads")), ("open music", None),
    # an app said on its own, by its own name
    ("spotify", app("spotify")), ("whatsapp", app("whatsapp")), ("chrome", app("chrome")), ("notepad", app("notepad")),
    ("Brave.", app("brave")), ("word", None), ("settings", None), ("files", None), ("filee", app("filee")),
    # Hinglish
    ("file explorer kholo", app("file explorer")), ("cmd kholo", app("cmd")),
    ("switch to files", [("focus_app", {"name": "files"})]), ("go to settings", [("focus_app", {"name": "settings"})]),
]


@pytest.mark.parametrize("text,expected", OPENING)
def test_opening_the_right_thing(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("said,name,match", [
    ("files", "File Explorer", "exact"), ("my files", "File Explorer", "exact"), ("cmd", "Command Prompt", "exact"),
    ("explorer", "File Explorer", "exact"), ("edge", "Microsoft Edge", "exact"), ("chrome", "Google Chrome", "exact"),
    ("vs code", "Visual Studio Code", "exact"), ("store", "Microsoft Store", "exact"), ("brave browser", "Brave", "exact"),
    ("whatsapp app", "WhatsApp", "exact"), ("Filee", "Filee", "exact"), ("word", "Word", "exact"),
    ("notepad++", "Notepad", "guess"), ("wifi settings", "WSL Settings", "guess"),
    ("google", None, None), ("whatsapp web", None, None), ("youtube", None, None), ("flipkart.com", None, None),
])
def test_resolve_app_says_how_sure(said, name, match):
    got = apps.resolve_app(said)
    assert (got or {}).get("Name") == name and (got or {}).get("Match") == match


def test_claude_said_alone_is_not_opened(monkeypatch):
    # "Claude" alone may be the start of a request for Claude: the brains work that out. "open claude" opens it.
    monkeypatch.setattr(apps, "_load_index", lambda *a, **k: START_MENU + [{"Name": "Claude", "AppID": "Claude!App"}])
    assert rules.parse("claude") is None
    assert rules.parse("open claude") == app("claude")


def test_a_users_own_alias_comes_first():
    db.set_setting("aliases", {"files": "filee"})
    assert apps.resolve_app("files")["Name"] == "Filee"
    assert rules.parse("open files") == app("filee")  # the saved target, opened as "open filee" would be


@pytest.mark.parametrize("said,uri", [
    ("bluetooth", "ms-settings:bluetooth"), ("Wi-Fi", "ms-settings:network-wifi"), ("wifi settings", "ms-settings:network-wifi"),
    ("the display", "ms-settings:display"), ("windows update", "ms-settings:windowsupdate"),
    ("Sound settings", "ms-settings:sound"), ("installed apps", "ms-settings:appsfeatures"), ("dark mode", "ms-settings:colors"),
    ("my wallet", None), ("", None),
])
def test_settings_pages(said, uri):
    assert appsearch.settings_page(said) == uri


async def test_open_settings_says_it_opened_only_once_settings_shows(monkeypatch):
    launched, front = [], {"w": None}
    monkeypatch.setattr(appsearch, "_launch", launched.append)
    monkeypatch.setattr(windows, "foreground_window", lambda: front["w"])
    monkeypatch.setattr(appsearch, "SHOW_TIMEOUT", 0.05)
    assert await appsearch.open_settings("bluetooth") == "I tried to open bluetooth settings"
    front["w"] = Win(1, "Settings", 1, "systemsettings.exe")
    assert await appsearch.open_settings("Bluetooth settings") == "Opened Bluetooth settings"
    assert launched == ["ms-settings:bluetooth", "ms-settings:bluetooth"]
    with pytest.raises(ToolError):
        await appsearch.open_settings("my wallet")


# ------------------------------------------------------------------ the Start menu is read in the background
@pytest.fixture
def fresh_index(monkeypatch):
    monkeypatch.setattr(apps, "_load_index", REAL_LOAD_INDEX)
    monkeypatch.setattr(apps, "_index", [])
    monkeypatch.setattr(apps, "_index_at", 0.0)
    monkeypatch.setattr(apps, "_failed_at", 0.0)
    monkeypatch.setattr(apps, "_loading", None)
    done = threading.Event()
    done.set()
    monkeypatch.setattr(apps, "_loaded", done)


def test_an_old_list_keeps_serving_while_a_new_one_is_read(monkeypatch, fresh_index):
    gate, reads = threading.Event(), []

    def slow():
        reads.append(1)
        gate.wait(5)
        return [{"Name": "New", "AppID": "n"}]

    monkeypatch.setattr(apps, "_read_start_menu", slow)
    monkeypatch.setattr(apps, "_index", [{"Name": "Old", "AppID": "o"}])
    monkeypatch.setattr(apps, "_index_at", time.time() - apps.INDEX_FRESH - 1)
    started = time.monotonic()
    assert apps._load_index()[0]["Name"] == "Old" and time.monotonic() - started < 0.2
    assert apps._load_index()[0]["Name"] == "Old" and reads == [1]  # one read at a time
    gate.set()
    assert apps._loaded.wait(5)
    assert apps._load_index()[0]["Name"] == "New"


async def test_the_event_loop_waits_only_a_moment_for_the_first_list(monkeypatch, fresh_index):
    gate = threading.Event()
    monkeypatch.setattr(apps, "_read_start_menu", lambda: gate.wait(5) and [{"Name": "Late", "AppID": "l"}])
    monkeypatch.setattr(apps, "FIRST_WAIT_LOOP", 0.2)
    started = time.monotonic()
    assert apps._load_index() == []
    assert time.monotonic() - started < 1.0
    gate.set()
    assert apps._loaded.wait(5) and apps._load_index()[0]["Name"] == "Late"
    # Once there is a list, the event loop never waits: a stale one is served while a new one is read.
    gate.clear()
    monkeypatch.setattr(apps, "_index_at", time.time() - apps.INDEX_FRESH - 1)
    started = time.monotonic()
    assert apps._load_index()[0]["Name"] == "Late" and time.monotonic() - started < 0.1
    gate.set()


async def test_a_list_read_just_after_start_is_waited_for_on_the_event_loop(monkeypatch, fresh_index):
    # The first seconds after the core starts: "open spotify" waits for the list rather than open Spotify's website.
    monkeypatch.setattr(apps, "_read_start_menu", lambda: time.sleep(0.3) or [{"Name": "Spotify", "AppID": "s"}])
    apps.preload()
    assert apps._load_index()[0]["Name"] == "Spotify"


def test_a_failed_read_is_remembered_for_a_minute(monkeypatch, fresh_index):
    reads = []
    monkeypatch.setattr(apps, "_read_start_menu", lambda: reads.append(1))
    assert apps._load_index() == []
    assert apps._load_index() == [] and reads == [1]
    monkeypatch.setattr(apps, "_failed_at", time.time() - apps.RETRY_AFTER - 1)
    apps._load_index()
    assert reads == [1, 1]


def test_a_powershell_timeout_is_caught(monkeypatch):
    def slow(*a, **k):
        raise subprocess.TimeoutExpired("powershell", 30)

    monkeypatch.setattr(apps.subprocess, "run", slow)
    assert apps._read_start_menu() is None


# ------------------------------------------------------------------ 4. searching inside the app named
def find(app_, q):
    return [("app_search", {"app": app_, "query": q})]


IN_APP = [
    ("open whatsapp and search rahul", find("whatsapp", "rahul")),
    ("open whatsapp and search for Rahul", find("whatsapp", "Rahul")),
    ("search rahul on whatsapp", find("whatsapp", "rahul")),
    ("search rahul in whatsapp", find("whatsapp", "rahul")),
    ("search for resume in file explorer", find("file explorer", "resume")),
    ("open file explorer and search for resume.pdf", find("file explorer", "resume.pdf")),
    ("search bluetooth in settings", find("settings", "bluetooth")),
    ("open settings and search for bluetooth", find("settings", "bluetooth")),
    ("search for night light in the settings app", find("settings", "night light")),
    ("open vs code and search for main.py", find("vs code", "main.py")),
    ("search main.py in vs code", find("vs code", "main.py")),
    ("open microsoft store and search whatsapp", find("microsoft store", "whatsapp")),
    ("search whatsapp in the store", find("store", "whatsapp")),
    ("search for jobs in word", find("word", "jobs")),
    ("search budget in excel", find("excel", "budget")),
    ("search in whatsapp", app("whatsapp")),
    ("search kabira on spotify", [("spotify_search", {"query": "kabira"})]),
    # typing in the app just opened
    ("open notepad and type hello", app("notepad") + [("type_into", {"text": "hello", "app": "notepad"})]),
    ("open word and type hello world", app("word") + [("type_into", {"text": "hello world", "app": "word"})]),
    ("open notepad and write a poem", None),  # what to write is for the AI
    ("open notepad and type my password", None),  # never typed
    # an app with no search, or the web named: as before
    ("open notepad and search cats", None),
    ("open notepad and search google for cats", app("notepad") + web("cats")),
    ("open zomato and search biryani", None),
    # Hinglish
    ("whatsapp pe rahul search karo", find("whatsapp", "rahul")),
    ("whatsapp mein rahul dhundo", find("whatsapp", "rahul")),
    ("file explorer mein resume search karo", find("file explorer", "resume")),
    ("settings mein bluetooth search karo", find("settings", "bluetooth")),
    ("vs code mein main.py search karo", find("vs code", "main.py")),
    ("whatsapp kholo aur rahul search karo", find("whatsapp", "rahul")),
    ("notepad kholo aur hello likho", app("notepad") + [("type_into", {"text": "hello", "app": "notepad"})]),
    ("notepad kholo aur ek poem likho", None),
]


@pytest.mark.parametrize("text,expected", IN_APP)
def test_searching_inside_the_app_named(text, expected):
    assert rules.parse(text) == expected


def local_steps(mem, text):
    """Router._local_steps without the router: what the local rules would run (nothing is run)."""
    from buddy.router import context

    mem.next_turn()
    steps = context.followup(text, mem)
    if steps is None:
        steps = rules.parse(text)
        if steps:
            steps = context.redirect(steps, text, mem)
    if steps is None:
        steps = context.play_here(text, mem)
    return steps


FOLLOW_UPS = [
    ("open whatsapp", "search rahul", find("whatsapp", "rahul")),
    ("open file explorer", "search resume", find("file explorer", "resume")),
    ("open settings", "search bluetooth", find("settings", "bluetooth")),
    ("open vs code", "search main.py", find("vs code", "main.py")),
    ("search rahul in whatsapp", "search priya", find("whatsapp", "priya")),
    ("whatsapp kholo", "rahul search karo", find("whatsapp", "rahul")),
    ("open notepad", "type hello", [("type_into", {"text": "hello", "app": "notepad"})]),
    ("open notepad", "write a poem", None),
    ("open brave", "search podcasts", web("podcasts", browser="brave")),
    ("open youtube in brave", "search lofi", web("lofi", "youtube", browser="brave")),
    ("search cats in brave", "search dogs", web("dogs", browser="brave")),
    ("open flipkart", "search iphone 16", web("iphone 16", "flipkart")),
    ("open netflix", "search stranger things", web("stranger things", "netflix")),
    ("open spotify", "search kabira", [("spotify_search", {"query": "kabira"})]),
    # the web, as before
    ("open chrome", "search cats", web("cats")),
    ("open whatsapp", "search for the weather in pune", web("the weather in pune")),
    ("open whatsapp", "search google for rahul", web("rahul")),
    ("open notepad", "search for cats", web("cats")),
    ("search rahul in whatsapp", "close it", [("close_app", {"name": "whatsapp"})]),
]


@pytest.mark.parametrize("first,then,expected", FOLLOW_UPS)
def test_follow_ups_stay_in_the_app(first, then, expected):
    from buddy.router import context

    mem = context.Memory()
    steps = local_steps(mem, first)
    mem.note(steps, ["ok"] * len(steps), first)
    assert local_steps(mem, then) == expected


# ------------------------------------------------------------------ the app_search tool (nothing opens or types)
@pytest.fixture
def searched(monkeypatch):
    got = {"launched": [], "typed": [], "front": None, "web": [], "spotify": [], "boxes": {"search"}, "keys": []}
    monkeypatch.setattr(appsearch, "_launch", got["launched"].append)
    monkeypatch.setattr(windows, "foreground_window", lambda: got["front"])
    monkeypatch.setattr(windows, "list_windows", lambda frames=False: [])
    monkeypatch.setattr(appsearch, "SHOW_TIMEOUT", 0.05)
    monkeypatch.setattr(appsearch, "_ensure_open", lambda app_: (Win(7, app_, 7, f"{app_}.exe"), app_))

    def type_into(text, field="", app=""):
        if field not in got["boxes"]:
            raise ToolError(f"I couldn't find the {field} box in {app}")
        got["typed"].append((text, field, app))
        return "Typed it in the search box"

    async def web_search(query, engine="google", browser="", private=False):
        got["web"].append((query, engine))
        return f"Searching {engine} for {query}"

    async def spotify_search(query=""):
        got["spotify"].append(query)
        return f"Searching Spotify for {query}"

    from buddy.tools import screen, spotify

    monkeypatch.setattr(screen, "type_into", type_into)
    monkeypatch.setattr(browser, "web_search", web_search)
    monkeypatch.setattr(spotify, "spotify_search", spotify_search)
    return got


async def test_whatsapp_is_searched_in_its_own_search_box(searched):
    assert await appsearch.app_search("whatsapp", "Rahul") == "I typed Rahul in WhatsApp's search box"
    assert searched["typed"] == [("Rahul", "search", "whatsapp")] and searched["web"] == []


async def test_an_app_without_a_search_box_says_so(searched):
    searched["boxes"] = set()
    with pytest.raises(ToolError, match="couldn't find a search box"):
        await appsearch.app_search("notepad", "hello")
    assert searched["web"] == []  # never Google instead


async def test_settings_pages_open_by_link_and_other_words_go_in_its_search_box(searched):
    searched["front"] = Win(1, "Settings", 1, "systemsettings.exe")
    assert await appsearch.app_search("settings", "bluetooth") == "Opened bluetooth settings"
    assert searched["launched"] == ["ms-settings:bluetooth"] and searched["typed"] == []
    searched["boxes"] = {"find a setting"}
    assert await appsearch.app_search("settings", "focus assist") == "I typed focus assist in Settings's search box"
    assert searched["launched"][-1] == "ms-settings:" and searched["typed"] == [("focus assist", "find a setting", "settings")]


async def test_file_explorer_searches_the_home_folder(searched, monkeypatch):
    monkeypatch.setattr(appsearch.os.path, "expanduser", lambda p: r"C:\Users\Owner")
    searched["front"] = Win(1, "resume - Search Results in Owner", 1, "explorer.exe")
    assert await appsearch.app_search("file explorer", "resume & cv") == "Searching File Explorer for resume & cv"
    assert searched["launched"] == ["search-ms:query=resume%20%26%20cv&crumb=location:C%3A%5CUsers%5COwner"]
    searched["front"] = None
    assert await appsearch.app_search("files", "taxes") == "I tried to search File Explorer for taxes"


async def test_the_store_is_searched_by_its_link(searched):
    searched["front"] = Win(1, "Microsoft Store", 1, "applicationframehost.exe")
    assert await appsearch.app_search("microsoft store", "whatsapp") == "Searching the Microsoft Store for whatsapp"
    assert searched["launched"] == ["ms-windows-store://search/?query=whatsapp"]


async def test_spotify_and_sites_use_their_own_search(searched, monkeypatch):
    assert await appsearch.app_search("spotify", "kabira") == "Searching Spotify for kabira"
    monkeypatch.setattr(apps, "_load_index", lambda *a, **k: [a for a in START_MENU if a["Name"] != "Spotify"])
    assert await appsearch.app_search("flipkart", "iphone 16") == "Searching flipkart for iphone 16"
    assert searched["spotify"] == ["kabira"] and searched["web"] == [("iphone 16", "flipkart")]


async def test_an_installed_app_of_a_site_falls_back_to_its_website(searched, monkeypatch):
    monkeypatch.setattr(apps, "_load_index", lambda *a, **k: START_MENU + [{"Name": "Instagram", "AppID": "Insta!App"}])
    searched["boxes"] = set()
    out = await appsearch.app_search("instagram", "virat kohli")
    assert out == "I couldn't find Instagram's search box, so I searched its website. Searching instagram for virat kohli"
    assert searched["web"] == [("virat kohli", "instagram")]


async def test_vs_code_uses_its_file_search(searched, monkeypatch):
    from buddy.tools import input as input_tools

    monkeypatch.setattr(windows, "bring_to_front", lambda w, timeout=1.5: True)
    monkeypatch.setattr(windows, "in_front", lambda h: True)
    monkeypatch.setattr(input_tools, "press_keys", searched["keys"].append)
    monkeypatch.setattr(input_tools, "wait_for_modifiers_released", lambda timeout=3.0: None)
    from buddy.tools import screen

    monkeypatch.setattr(screen, "_refuse_if_locked", lambda what: None)
    searched["boxes"] = {"search files by name"}
    assert await appsearch.app_search("vs code", "main.py") == "I typed main.py in VS Code's file search"
    assert searched["keys"] == ["ctrl+p"] and searched["typed"] == [("main.py", "search files by name", "code")]


async def test_an_empty_search_asks_what(searched):
    with pytest.raises(ToolError, match="What should I search for in WhatsApp"):
        await appsearch.app_search("whatsapp", "  ")


@pytest.mark.parametrize("args,types", [
    ({"app": "whatsapp", "query": "rahul"}, True), ({"app": "vs code", "query": "x"}, True),
    ({"app": "settings", "query": "focus assist"}, True), ({"app": "settings", "query": "bluetooth"}, False),
    ({"app": "file explorer", "query": "x"}, False), ({"app": "store", "query": "x"}, False),
    ({"app": "spotify", "query": "x"}, False),
])
def test_which_searches_type_on_the_laptop(args, types):
    assert appsearch.types_keys(args) is types


async def test_the_phone_cannot_type_a_search_with_taps_off(searched, monkeypatch):
    from buddy import screenshare
    from buddy.tools import registry

    db.set_setting(screenshare.ALLOW_INPUT_KEY, False)
    db.set_setting("confirm.basic_actions", False)
    monkeypatch.setattr(screenshare.LAYER, "locked", lambda: False)
    out = await registry.run_tool("app_search", {"app": "whatsapp", "query": "rahul"}, initiated_by="phone")
    assert out.startswith("Error: Searching in whatsapp means typing on the laptop, and tapping from the phone is off")
    assert searched["typed"] == []
    # A link types nothing: File Explorer's search still runs from the phone.
    searched["front"] = Win(1, "x - Search Results in Owner", 1, "explorer.exe")
    out = await registry.run_tool("app_search", {"app": "file explorer", "query": "x"}, initiated_by="phone")
    assert out == "Searching File Explorer for x"
    # From the laptop it types, with no card.
    asked = []

    async def ask(*a, **k):
        asked.append(a)
        return "deny"

    from buddy import confirm

    monkeypatch.setattr(confirm, "ask", ask)
    out = await registry.run_tool("app_search", {"app": "whatsapp", "query": "rahul"}, initiated_by="voice")
    assert out == "I typed rahul in WhatsApp's search box" and asked == []


# ------------------------------------------------------------------ 5. small fixes
def sp(q):
    return [("spotify_play", {"query": q})]


def yt(q, **kw):
    return [("youtube_play", {"query": q, **kw})]


SMALL_FIXES = [
    # a Spotify search that should play
    ("search kabira on spotify and play it", sp("kabira")),
    ("search kabira in spotify and play it", sp("kabira")),
    ("search kabira in spotify and play the first song", sp("kabira")),
    ("search kabira on spotify, then play the first one", sp("kabira")),
    ("open spotify, search kabira and play it", sp("kabira")),
    # music with no song named
    ("play some music", sp("some music")), ("play a song", sp("a song")), ("play lofi", sp("lofi")),
    ("play lofi music", sp("lofi music")), ("play some jazz", sp("some jazz")), ("play punjabi songs", sp("punjabi songs")),
    ("play my liked songs", sp("my liked songs")), ("play liked songs", sp("liked songs")),
    ("play some romantic songs", sp("some romantic songs")), ("play music", [("media_control", {"action": "play"})]),
    ("play the next song", [("media_control", {"action": "next"})]), ("play hindi", None), ("play chess", None),
    # videos
    ("play kesariya video", yt("kesariya")), ("play mr beast video", yt("mr beast")),
    ("play the kesariya video", yt("kesariya")), ("watch the kesariya song video", yt("kesariya")),
    ("play the next video", [("media_control", {"action": "next"})]), ("play a video", None),
    ("play kabira on youtube music", yt("kabira", music=True)),
    # the name said after other words
    ("Thank you today. Atlas, open Brave Browser and search YouTube and in this YouTube search any podcast.",
     web("podcast", "youtube", browser="brave")),
    ("Thank you. Atlas, open brave browser and search podcasts", web("podcasts", browser="brave")),
    ("Okay, thanks. Hey Atlas, open spotify", app("spotify")),
    ("the atlas of the world is big", None),
    # speech to text slips
    ("OpenSpotify", app("spotify")), ("Open Spotify for you.", app("spotify")), ("open google", site("google")),
    # Hinglish "X search karo" only for a plain query
    ("iphone 16 ka price search karo", web("iphone 16 ka price")),
    ("whatsapp rahul search karo", None), ("chrome kholo aur phir search karo", None),
    ("chrome kholo aur weather search karo", app("chrome") + web("weather")),
    # a song looked for with no app named: Spotify
    ("search the song kabira", [("spotify_search", {"query": "kabira"})]),
    ("search for kabira song", [("spotify_search", {"query": "kabira"})]),
    ("search the song kabira on youtube", web("the song kabira", "youtube")),
    ("search for a song about rain", web("a song about rain")),
    ("search for kabira song lyrics", web("kabira song lyrics")),
    ("open whatsapp desktop", app("whatsapp desktop")),
]


@pytest.mark.parametrize("text,expected", SMALL_FIXES)
def test_small_fixes(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("text,start", [
    ("Thank you. Atlas, open chrome", "Atlas, open chrome"), ("open chrome", "open chrome"),
    ("Hmm, hey Atlas, play kabira", "Atlas, play kabira"), ("I like the atlas of the world", "I like the atlas of the world"),
    ("Okay. Buddy, mute", "Buddy, mute"), ("my body, my rules", "my body, my rules"),
])
def test_the_request_starts_where_the_name_is_said(text, start):
    assert rules.from_wake(text) == start


async def test_spotify_search_says_it_searched_only_when_spotify_shows_it(monkeypatch):
    from buddy.tools import spotify

    opened, shown = [], {"v": False}
    monkeypatch.setattr(spotify, "installed", lambda: True)
    monkeypatch.setattr(spotify, "_open", opened.append)
    monkeypatch.setattr(spotify, "_search_shown", lambda q, timeout=None: shown["v"])
    assert await spotify.spotify_search("Kabira") == "I tried to search Spotify for Kabira"
    shown["v"] = True
    assert await spotify.spotify_search("Kabira") == "Searching Spotify for Kabira"
    assert opened == ["spotify:search:Kabira"] * 2


def test_spotify_search_reads_the_results_heading(monkeypatch):
    from buddy.tools import spotify

    class Group:
        def __init__(self, name):
            self.CurrentName = name

    class FakeUia:
        GROUP, DOCUMENT = 1, 2
        heading = "Search for kabira"

        def window(self, hwnd):
            return hwnd

        def all(self, root, kind):
            return [Group(self.heading)] if kind == self.GROUP else []

    monkeypatch.setattr(spotify, "_Uia", FakeUia)
    monkeypatch.setattr(spotify, "_hwnd", lambda: 1)
    assert spotify._search_shown("Kabira", 0.5) is True
    FakeUia.heading = "Search for lofi"  # the last search's page, still showing
    assert spotify._search_shown("Kabira", 0.5) is False


# ------------------------------------------------------------------ 6. what the brains are told
def test_the_brains_search_inside_the_app_named():
    from buddy.router import antigravity, chatgpt, router

    for told in (chatgpt.INSTRUCTIONS, antigravity.INSTRUCTIONS):
        assert "never on Google instead" in told
        for name in ("app_search", "open_settings", "spotify_play", "youtube_play", "open_website", "web_search"):
            assert name in told, name
    assert {"app_search", "open_settings"} <= set(router.FREE_TOOLS)  # the brains' tools (api /api/brain/tools)
    assert "app_search" in router.system_prompt()
