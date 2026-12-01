import pytest

from buddy.router import rules
from buddy.tools import apps, browser


@pytest.fixture(autouse=True)
def fake_apps(monkeypatch):
    installed = {"chrome": {"Name": "Google Chrome", "AppID": "Chrome"},
                 "notepad": {"Name": "Notepad", "AppID": "notepad"},
                 "spotify": {"Name": "Spotify", "AppID": "Spotify"},
                 "vs code": {"Name": "Visual Studio Code", "AppID": "code"}}
    monkeypatch.setattr(rules, "resolve_app", lambda n: installed.get(n.lower()))
    monkeypatch.setattr(browser.bridge, "ws", object())  # pretend the extension is connected


@pytest.mark.parametrize("text,expected", [
    ("Hey Buddy, open YouTube.", [("open_website", {"site": "youtube"})]),
    ("hey buddy open chrome", [("open_app", {"name": "chrome"})]),
    ("open spotify", [("open_app", {"name": "spotify"})]),
    ("close YouTube", [("close_tabs", {"match": "youtube"})]),
    ("close chrome", [("close_app", {"name": "chrome"})]),
    ("open a new tab", [("new_tab", {})]),
    ("new tab", [("new_tab", {})]),
    ("close this tab", [("close_tabs", {"match": "current"})]),
    ("search for best pizza near me", [("web_search", {"query": "best pizza near me", "engine": "google"})]),
    ("search youtube for lofi beats", [("web_search", {"query": "lofi beats", "engine": "youtube"})]),
    ("play lofi beats on youtube", [("youtube_play", {"query": "lofi beats"})]),
    ("set volume to 40", [("set_volume", {"percent": 40})]),
    ("volume 40 percent", [("set_volume", {"percent": 40})]),
    ("mute", [("mute", {"on": True})]),
    ("next song", [("media_control", {"action": "next"})]),
    ("pause", [("media_control", {"action": "pause"})]),
    ("lock the screen", [("lock_screen", {})]),
    ("remind me in 20 minutes to call mom", [("set_timer", {"duration": "20 minutes", "label": "call mom"})]),
    ("add a todo buy milk", [("add_todo", {"text": "buy milk"})]),
    ("note that the wifi password is on the fridge", [("add_note", {"text": "the wifi password is on the fridge"})]),
    ("switch to notepad", [("focus_app", {"name": "notepad"})]),
    ("open chrome and search for cats", [("open_app", {"name": "chrome"}),
                                         ("web_search", {"query": "cats", "engine": "google"})]),
    ("Hey buddy, open YouTube and search for Lofi Beats.", [("web_search", {"query": "Lofi Beats", "engine": "youtube"})]),
])
def test_rules(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("text", [
    "what's the capital of France",
    "write me an email to my boss about leave",
    "open the thing I was working on yesterday",
    "how do I fix a memory leak in react",
])
def test_rules_defer_to_model(text):
    assert rules.parse(text) is None


YT = "youtube"


@pytest.mark.parametrize("text,expected", [
    # Real transcripts that used to wait 7 s on Claude.
    ("Hey buddy Open Chrome and YouTube and search for Diljit Dosanjh",
     [("web_search", {"query": "Diljit Dosanjh", "engine": YT})]),
    # YouTube, every way people say it
    ("open youtube and search lofi", [("web_search", {"query": "lofi", "engine": YT})]),
    ("open YouTube, then search for Arijit Singh", [("web_search", {"query": "Arijit Singh", "engine": YT})]),
    ("search arijit singh on youtube", [("web_search", {"query": "arijit singh", "engine": YT})]),
    ("search for cat videos on YouTube", [("web_search", {"query": "cat videos", "engine": YT})]),
    ("youtube diljit dosanjh", [("web_search", {"query": "diljit dosanjh", "engine": YT})]),
    ("youtube search lo-fi beats", [("web_search", {"query": "lo-fi beats", "engine": YT})]),
    ("search youtube coldplay", [("web_search", {"query": "coldplay", "engine": YT})]),
    ("play despacito on youtube", [("youtube_play", {"query": "despacito"})]),
    ("open youtube and play despacito", [("youtube_play", {"query": "despacito"})]),
    ("put on some jazz on youtube", [("youtube_play", {"query": "some jazz"})]),
    ("can you play Kesariya on YouTube please", [("youtube_play", {"query": "Kesariya"})]),
    ("open chrome and youtube", [("open_website", {"site": "youtube"})]),
    ("open chrome and go to youtube", [("open_website", {"site": "youtube"})]),
    ("YouTube", [("open_website", {"site": "youtube"})]),
    # other engines
    ("search amazon for headphones", [("web_search", {"query": "headphones", "engine": "amazon"})]),
    ("search for headphones on amazon", [("web_search", {"query": "headphones", "engine": "amazon"})]),
    ("open amazon and search for running shoes", [("web_search", {"query": "running shoes", "engine": "amazon"})]),
    ("search wikipedia for alan turing", [("web_search", {"query": "alan turing", "engine": "wikipedia"})]),
    ("look up black holes on wikipedia", [("web_search", {"query": "black holes", "engine": "wikipedia"})]),
    ("search github for fastapi", [("web_search", {"query": "fastapi", "engine": "github"})]),
    ("google maps cafes near me", [("web_search", {"query": "cafes near me", "engine": "maps"})]),
    ("search for petrol pumps on google maps", [("web_search", {"query": "petrol pumps", "engine": "maps"})]),
    ("google best biryani in pune", [("web_search", {"query": "best biryani in pune", "engine": "google"})]),
    ("look up the weather in pune", [("web_search", {"query": "the weather in pune", "engine": "google"})]),
    ("search for salt and pepper", [("web_search", {"query": "salt and pepper", "engine": "google"})]),
    ("open chrome and search for salt and pepper", [("open_app", {"name": "chrome"}),
                                                    ("web_search", {"query": "salt and pepper", "engine": "google"})]),
    # open, close, go to
    ("launch spotify", [("open_app", {"name": "spotify"})]),
    ("fire up vs code", [("open_app", {"name": "vs code"})]),
    ("start notepad", [("open_app", {"name": "notepad"})]),
    ("run the notepad app", [("open_app", {"name": "notepad"})]),
    ("quit spotify", [("close_app", {"name": "spotify"})]),
    ("kill chrome", [("close_app", {"name": "chrome"})]),
    ("exit the notepad app", [("close_app", {"name": "notepad"})]),
    ("close chrome and notepad", [("close_app", {"name": "chrome"}), ("close_app", {"name": "notepad"})]),
    ("open notepad and spotify", [("open_app", {"name": "notepad"}), ("open_app", {"name": "spotify"})]),
    ("go to github.com", [("open_website", {"site": "github.com"})]),
    ("go to the example.org website", [("open_website", {"site": "example.org"})]),
    ("visit wikipedia", [("open_website", {"site": "wikipedia"})]),
    # filler around a command
    ("can you open youtube please", [("open_website", {"site": "youtube"})]),
    ("could you open spotify for me", [("open_app", {"name": "spotify"})]),
    ("would you please open notepad", [("open_app", {"name": "notepad"})]),
    ("will you mute", [("mute", {"on": True})]),
    ("I want you to open notepad", [("open_app", {"name": "notepad"})]),
    ("i want to open spotify", [("open_app", {"name": "spotify"})]),
    ("go ahead and mute", [("mute", {"on": True})]),
    ("just open youtube", [("open_website", {"site": "youtube"})]),
    ("quickly set a timer for 5 minutes", [("set_timer", {"duration": "5 minutes", "label": "Timer"})]),
    ("open spotify now", [("open_app", {"name": "spotify"})]),
    ("so open chrome", [("open_app", {"name": "chrome"})]),
    ("Okay, open chrome.", [("open_app", {"name": "chrome"})]),
    ("open youtube, okay?", [("open_website", {"site": "youtube"})]),
    ("open notepad, thanks", [("open_app", {"name": "notepad"})]),
    ("Buddy open the chrome", [("open_app", {"name": "chrome"})]),
    # compounds
    ("open notepad then set volume to 20", [("open_app", {"name": "notepad"}), ("set_volume", {"percent": 20})]),
    ("open notepad and then open spotify", [("open_app", {"name": "notepad"}), ("open_app", {"name": "spotify"})]),
    ("mute and lock the screen", [("mute", {"on": True}), ("lock_screen", {})]),
    ("open spotify, then pause the music", [("open_app", {"name": "spotify"}),
                                            ("media_control", {"action": "pause"})]),
    # volume
    ("volume up", [("change_volume", {"delta": 10})]),
    ("volume down", [("change_volume", {"delta": -10})]),
    ("louder", [("change_volume", {"delta": 10})]),
    ("a bit louder", [("change_volume", {"delta": 10})]),
    ("quieter", [("change_volume", {"delta": -10})]),
    ("turn it up", [("change_volume", {"delta": 10})]),
    ("turn it down", [("change_volume", {"delta": -10})]),
    ("turn up the volume a bit", [("change_volume", {"delta": 10})]),
    ("turn the volume down", [("change_volume", {"delta": -10})]),
    ("set the volume to forty", [("set_volume", {"percent": 40})]),
    ("volume to 40%", [("set_volume", {"percent": 40})]),
    ("mute it", [("mute", {"on": True})]),
    ("unmute the sound", [("mute", {"on": False})]),
    # brightness
    ("brightness to 70", [("set_brightness", {"percent": 70})]),
    ("set screen brightness to 30 percent", [("set_brightness", {"percent": 30})]),
    # media
    ("pause the music", [("media_control", {"action": "pause"})]),
    ("resume the song", [("media_control", {"action": "play"})]),
    ("play", [("media_control", {"action": "play"})]),
    ("stop the music", [("media_control", {"action": "stop"})]),
    ("skip this song", [("media_control", {"action": "next"})]),
    ("skip", [("media_control", {"action": "next"})]),
    ("next track", [("media_control", {"action": "next"})]),
    ("play the next song", [("media_control", {"action": "next"})]),
    ("previous track", [("media_control", {"action": "previous"})]),
    ("play the previous song", [("media_control", {"action": "previous"})]),
    # time, notes
    ("can you tell me the time", [("current_time", {})]),
    ("what's the time", [("current_time", {})]),
    ("add milk to my todo list", [("add_todo", {"text": "milk"})]),
    ("set a timer for 10 minutes", [("set_timer", {"duration": "10 minutes", "label": "Timer"})]),
])
def test_everyday_phrasings(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("text", [
    # questions belong to the AI, even when they name an app or a site
    # ("who is diljit dosanjh" is an obvious web answer now: tests/test_web_answer.py)
    "what is youtube", "why is the sky blue", "how do I open chrome on a mac",
    "explain recursion", "what's your name", "is spotify better than youtube music", "tell me a joke",
    "can you explain how volume works", "when does the next train leave", "where is notepad saved",
    "should I close chrome", "do you like music",
    # chit-chat and open-ended requests
    "hey buddy what's up", "I want to learn piano", "open the pod bay doors please hal",
    "open the file I was editing", "close everything", "google chrome", "play something nice",
    "turn it into a poem", "search", "youtube and", "write a note to my boss explaining why I'm late, then send it",
])
def test_unclear_or_questions_go_to_the_ai(text):
    assert rules.parse(text) is None


def test_odd_input_does_not_crash():
    for text in ["", "   ", "...", "?!", "and", "then and", ", , ,", "open", "close", "open and close",
                 "a" * 2000, "open " + "and " * 50 + "chrome", "émoji 🎵 play"]:
        rules.parse(text)


def test_site_url():
    assert browser.site_url("youtube") == "https://www.youtube.com"
    assert browser.site_url("example.com") == "https://example.com"
    assert browser.site_host("youtube") == "youtube.com"


def test_duration_parse():
    from buddy.tools.data import parse_duration

    assert parse_duration("20 minutes") == 1200
    assert parse_duration("1 hour 30 minutes") == 5400
    assert parse_duration("45 seconds") == 45
    assert parse_duration("soon") is None


def test_memory_rules():
    assert rules.parse("Hey Buddy, remember that my editor is Cursor") == [("remember", {"fact": "my editor is Cursor"})]
    assert rules.parse("forget about my editor") == [("forget", {"about": "my editor"})]


async def test_memory_and_routines():
    from buddy import db, memory

    db.connect()
    db.set_setting("memory.facts", [])
    await memory.remember("My editor is Cursor.")
    await memory.remember("my editor is cursor")  # duplicate, different case
    assert memory.facts() == ["my editor is cursor"]
    assert "my editor is cursor" in memory.context_block()
    await memory.forget("editor")
    assert memory.facts() == []

    db.set_setting("routines", {"work mode": ["open vs code", "set volume to 20"]})
    assert memory.find_routine("start work mode") == ("work mode", ["open vs code", "set volume to 20"])
    assert memory.find_routine("work") == ("work mode", ["open vs code", "set volume to 20"])
    assert memory.find_routine("open work") is None
    db.set_setting("routines", {})


def test_wake_confirmation():
    from buddy.voice.pipeline import _mentions_buddy_early

    for ok in ["Hey buddy, open YouTube.", "Hey, Buddy. What time is it?", "Hey body open chrome", "Buddy, mute"]:
        assert _mentions_buddy_early(ok), ok
    for bad in ["I went to the shop with my friend", "open youtube please", "and then my buddy said hello"]:
        assert not _mentions_buddy_early(bad), bad


@pytest.mark.parametrize("text", ["Hey buddy.", "Hey, buddies.", "Hey buddy. Hey buddy.", "Okay Buddy!", "buddy"])
def test_wake_phrase_alone_cleans_to_nothing(text):
    # A bare wake phrase must open the command window, not go to the router as a request.
    assert rules.clean(text) == ""


def test_wake_phrase_stripped_from_command():
    assert rules.clean("Hey, buddy, what time is it?") == "what time is it"


@pytest.mark.parametrize("text", [
    "Hey buddy, open Claude and there is your code, find ways what we can do better in this",
    "change this in your own code: make the chime quieter",
    "improve yourself",
    "look at Buddy's code and fix the timer bug",
    "review your source code",
    "Buddy's code needs a quieter chime, fix it",
])
def test_own_code_requests_open_claude_code(text):
    assert rules.parse(text) == [("work_on_my_code", {"request": rules.clean(text)})]


@pytest.mark.parametrize("text", ["what is your source for that", "what's your name", "open claude",
                                  "update windows", "fix the volume",
                                  "note that your code review is at 5", "remind me in 5 minutes to check your code"])
def test_everyday_requests_dont_open_claude_code(text):
    steps = rules.parse(text) or []
    assert all(name != "work_on_my_code" for name, _ in steps)


# --- review fixes: personal statements, closers, splits, sites, Hindi, number words ---
@pytest.mark.parametrize("text", [
    "I want to kill myself", "I need to quit smoking", "let's forget it", "I want to close this deal",
    "I want to kill him", "I need to exit this relationship", "let's go to the beach", "I want to start a business",
    "I want to switch to a new job", "I need to forget her", "lets quit", "I want to die",
])
def test_personal_statements_are_never_actions(text):
    assert rules.parse(text) is None


def test_wish_with_a_safe_command_still_works():
    assert rules.parse("I want to open youtube") == [("open_website", {"site": "youtube"})]
    assert rules.parse("I want you to close chrome") == [("close_app", {"name": "chrome"})]


@pytest.mark.parametrize("text", ["Thank you.", "Okay.", "thanks", "ok"])
def test_closers_do_not_clean_to_nothing(text):
    assert rules.clean(text) != ""


def test_trailing_thanks_removed_after_words():
    assert rules.clean("open chrome, thanks") == "open chrome"


def test_search_then_command_splits():
    assert rules.parse("search for cats and then close chrome") == [
        ("web_search", {"query": "cats", "engine": "google"}), ("close_app", {"name": "chrome"})]


@pytest.mark.parametrize("text,site", [("go to youtube", "youtube"), ("go to gmail", "gmail")])
def test_go_to_site_opens_it(text, site):
    assert rules.parse(text) == [("open_website", {"site": site})]


def test_sentences_hesitations_and_number_words():
    assert rules.parse("Um, open notepad.") == [("open_app", {"name": "notepad"})]
    assert rules.parse("Wait, actually, mute") == [("mute", {"on": True})]
    assert rules.parse("set a timer for five minutes") == [("set_timer", {"duration": "5 minutes", "label": "Timer"})]
    assert rules.parse("Open notepad. Set volume to 20.") == [("open_app", {"name": "notepad"}),
                                                              ("set_volume", {"percent": 20})]


@pytest.mark.parametrize("text", ["youtube music", "youtube studio", "youtube shorts", "youtube kids",
                                  "youtube pe gaana lagao", "youtube band karo"])
def test_bare_youtube_is_not_a_search(text):
    steps = rules.parse(text)
    assert not steps or steps[0][0] != "web_search"


@pytest.mark.parametrize("text", ["close my eyes", "go to the gym", "go to sleep", "switch to decaf", "start over"])
def test_unknown_targets_are_not_app_actions(text):
    assert rules.parse(text) is None


def test_app_match_needs_a_word_start():
    from buddy.tools.apps import resolve_app
    assert resolve_app("over") is None or "over" in resolve_app("over")["Name"].lower().split()


# --- review fixes: near-miss app names, memory, Claude ---
@pytest.fixture
def fuzzy_apps(monkeypatch):
    """A realistic Start menu where resolve_app finds near matches, like the real one does."""
    near = {"pain": "Paint", "paint": "Paint", "window": "Windows Security", "life": "Lifeline", "work": "Word",
            "word": "Word", "family": "Family", "heart": "Health", "spotify": "Spotify"}
    monkeypatch.setattr(rules, "resolve_app",
                        lambda n: {"Name": near[n.lower()], "AppID": "x"} if n.lower() in near else None)
    monkeypatch.setattr(rules, "_proc_names", lambda: {"mspaint", "windowsterminal", "chrome", "spotify"})
    monkeypatch.setattr(rules, "_running", lambda n: True)  # the old prefix check would say yes to anything


@pytest.mark.parametrize("text", ["Kill the pain.", "Close the window.", "Quit life.", "Exit life.", "close windows",
                                  "Go to work.", "Go to my family.", "Switch to my wife"])
def test_near_miss_app_names_are_not_actions(fuzzy_apps, text):
    assert rules.parse(text) is None


@pytest.mark.parametrize("text,expected", [
    ("close paint", [("close_app", {"name": "paint"})]),
    ("close spotify", [("close_app", {"name": "spotify"})]),
    ("close word", [("close_app", {"name": "word"})]),
    ("go to notepad", [("focus_app", {"name": "notepad"})]),
    ("go to word", [("focus_app", {"name": "word"})]),
    ("go to the next song", [("media_control", {"action": "next"})]),
])
def test_exact_app_names_still_work(fuzzy_apps, text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("text", [
    "Forget all of it.", "Forget it, I hate myself.", "Forget life.", "Forget the world.", "forget everything",
    "forget about her birthday", "forget my ex",
])
def test_forget_needs_a_clean_name(text):
    assert rules.parse(text) is None


@pytest.mark.parametrize("text", [
    "Remember when we went to Goa?", "Remember the time we met?", "Remember me?", "Remember that I want to die",
    "remember when I said that", "Remember my birthday?", "remember that time in Paris",
])
def test_reminiscing_is_not_saved(text):
    assert rules.parse(text) is None


def test_plain_memory_rules_still_work():
    assert rules.parse("remember my car is the blue one") == [("remember", {"fact": "my car is the blue one"})]
    assert rules.parse("forget about my old phone number") == [("forget", {"about": "my old phone number"})]


@pytest.mark.parametrize("text", [
    "Claude, search for flights to Goa and compare prices.", "Claude, remember that I like tea.",
    "Claude, play some lofi on YouTube.", "Search the web for the best laptops using Claude.",
    "Look up the latest AI news through Claude.", "Google the best laptop for coding, via Claude.",
    "Search Claude for my old chats",
])
def test_requests_for_claude_are_not_local(monkeypatch, text):
    monkeypatch.setattr(rules, "resolve_app", lambda n: None)  # no Claude desktop app
    assert rules.parse(text) is None
