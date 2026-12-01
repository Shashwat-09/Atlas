"""Misheard Indian names, and teaching Buddy a name."""

import statistics
import time

import pytest

from buddy import confirm, db, names
from buddy.router import rules
from buddy.router import router as router_mod
from buddy.router.router import Router
from buddy.tools import registry


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    db.connect()
    db.set_setting("voice.names", [])
    db.set_setting("memory.facts", [])
    monkeypatch.setattr(rules, "resolve_app", lambda n: None)
    monkeypatch.setattr(rules, "_proc_names", lambda: set())
    monkeypatch.setattr(registry, "_tainted_until", 0.0)
    yield
    db.set_setting("voice.names", [])
    db.set_setting("memory.facts", [])


@pytest.mark.parametrize("said,meant", [
    ("play Huss Huss from Devjit Doshanj", "play Hass Hass from Diljit Dosanjh"),
    ("play Digit Dosanj", "play Diljit Dosanjh"), ("play Dil jeet Dosanjh", "play Diljit Dosanjh"),
    ("play Kabila", "play Kabira"), ("play Arjit Sing", "play Arijit Singh"), ("play songs by Arjeet Singh", "play songs by Arijit Singh"),
    ("play something by Shreya Goshal", "play something by Shreya Ghoshal"), ("play Sidhu Musewala", "play Sidhu Moose Wala"),
    ("play Badsha songs", "play Badshah songs"), ("play Chana Mereya", "play Channa Mereya"), ("play Keseriya", "play Kesariya"),
    ("play Pasuri", "play Pasoori"), ("play Darshan Rawal", "play Darshan Raval"), ("search for Ranbeer Kapoor", "search for Ranbir Kapoor"),
    ("play Apna bana lay", "play Apna Bana Le"), ("Kesriya gaana bajao", "Kesariya gaana bajao"),
    ("play Kesriya on spotify", "play Kesariya on spotify"), ("play songs by Atif Aslaam", "play songs by Atif Aslam"),
])
def test_misheard_names_are_fixed(said, meant):
    assert names.correct(said) == meant


@pytest.mark.parametrize("text", [
    # ordinary English, in and out of the places where names go
    "play rain sounds", "play the body song", "search for sunrise", "search for body rain sunrise", "play something nice",
    "play Shed", "play liver", "play scandal", "search for mature cheese", "search manually", "play classy music", "play Contra",
    "search for best biryani in pune", "play salt and pepper", "search for cabin rentals", "search capital of France",
    "call Rahul", "call mom", "message Priya", "text my brother", "call the dentist", "tell me about love", "play Varu",
    "play despacito", "play Shape of You", "play Blinding Lights", "play Hotel California", "play Believer", "play my liked songs",
    "search for armani watches", "look up diligent meaning", "find a bar near me", "play some jazz", "play lo-fi beats",
    "search for how to sing better", "play more done", "google honey benefits", "play sunny day", "search dish tv recharge",
    # right already
    "play Kabira", "play Arijit Singh", "play Tum Hi Ho", "play Kesariya by Arijit Singh",
    # not a place for a name
    "Kabila is a word", "Devjit Doshanj", "what is the time", "the groom is late", "open the groom", "I like Arjit",
    "note that Kabila is coming", "",
])
def test_everything_else_is_left_alone(text):
    assert names.correct(text) == text


@pytest.mark.parametrize("text,slot,out", [
    ("Kabila", "music", "Kabira"), ("Kabila", "search", "Kabila"), ("Kabila", None, "Kabila"), ("Varu", "music", "Varu"),
    ("Devjit Doshanj", "music", "Diljit Dosanjh"), ("Devjit Doshanj", "search", "Diljit Dosanjh"),
    ("Tum Hi Ho Arjit Singh", "music", "Tum Hi Ho Arijit Singh"),
])
def test_slots(text, slot, out):
    assert names.correct(text, slot=slot) == out


def test_taught_names_win():
    db.set_setting("voice.names", ["Varoon"])
    assert names.correct("play Varu") == "play Varoon"
    assert names.correct("play Waroon") == "play Varoon"
    assert names.correct("play vary") == "play vary" and names.correct("play war") == "play war"


@pytest.mark.parametrize("text", [
    # One real name is never another person's: "Rohan Sharma" was searched as "Rohit Sharma".
    "rohan sharma", "Rohan Sharma linkedin", "amit kapoor", "Ankit Trivedi", "Rahul Sharma", "Ajay Kumar", "Arun Singh", "Anil Singh",
    "Karan Singh", "Arjun Singh", "Ranveer Kapoor", "Anushka Kapoor", "Vikas Mishra", "Vishal Sharma", "Varun", "Varoon", "Varun Sharma",
    "Sachin Pandya", "Neha Kapoor", "Ravi Kumar", "Amit Mishra",
])
@pytest.mark.parametrize("slot", ["search", "person"])
def test_a_real_name_stays(text, slot):
    assert names.correct(text, slot=slot) == text


@pytest.mark.parametrize("text", ["play Varun", "play Varoon", "search for Varun", "call Varoon", "play songs by Varun", "message Varun Mehta"])
def test_varun_stays_until_taught(text):
    assert names.correct(text) == text


def test_a_taught_spelling_wins_over_a_listed_one():
    db.set_setting("voice.names", ["Varoon"])
    assert names.correct("play Varun") == "play Varoon" and names.correct("call Varun") == "call Varoon"
    assert names.correct("play Tarun") == "play Tarun"
    db.set_setting("voice.names", ["Varun", "Varoon"])  # both are real for this user
    assert names.correct("play Varun") == "play Varun"


@pytest.mark.parametrize("said,meant", [
    ("play Husn by Enuvjain", "play Husn by Anuv Jain"), ("play Husn by Anuvjain", "play Husn by Anuv Jain"),
    ("play Tum Hi Ho by arijitsingh", "play Tum Hi Ho by Arijit Singh"), ("play Darshanraval songs", "play Darshan Raval songs"),
])
def test_a_glued_name_comes_apart(said, meant):
    assert names.correct(said) == meant


@pytest.mark.parametrize("word", ["american", "danish", "hawaiian", "understand", "armageddon", "ambassador", "yesterday", "javascript"])
def test_an_ordinary_long_word_is_not_a_glued_name(word):
    assert names.correct(word, slot="music") == word and names.correct("play " + word) == "play " + word


def test_hint_words_put_the_user_first():
    db.set_setting("voice.names", ["Varoon", "Kavisha"])
    db.set_setting("memory.facts", ["My sister is Kashvika", "I like tea"])
    got = names.hint_words(20)
    assert got[:3] == ["Kavisha", "Varoon", "Kashvika"] and "Arijit Singh" in got
    assert len(got) == 20 and len(names.hint_words()) == 60 and names.hint_words(0) == []
    assert len({w.lower() for w in names.hint_words(400)}) == len(names.hint_words(400)) >= 200
    assert "Like" not in got and "My" not in got


@pytest.mark.parametrize("a,b", [
    ("Dosanjh", "Doshanj"), ("Varoon", "Warun"), ("Pooja", "Puja"), ("Deepak", "Dipak"), ("Zoya", "Joya"), ("Aarav", "Arav"),
    ("Bhavya", "Bavya"), ("Dhruv", "Druv"), ("Shashwat", "Sasvat"), ("Priyaa", "Priya"), ("Ghoshal", "Goshal"),
])
def test_indian_english_sounds(a, b):
    assert names.alike(a, b) >= 0.9


@pytest.mark.parametrize("a,b", [("Kabira", "Tum"), ("Varun", "Rahul"), ("Arijit", "Badshah"), ("", "x"), ("!!", "x")])
def test_different_names_sound_different(a, b):
    assert names.alike(a, b) < 0.6


def test_fast_and_never_raises(monkeypatch):
    for t in ["", " ", "play", "play " + "x" * 1000, "play 🎵🎵", "play ...", "search for " + "a " * 60, "by", "प्ले कबीला", None]:
        names.correct(t)
    texts = [f"play huss huss {i} from devjit doshanj and something else by arjit sing" for i in "abcdefghijklmnopqrst"]
    took = []
    for t in texts:
        start = time.perf_counter()
        names.correct(t)
        took.append(time.perf_counter() - start)
    # About 1 ms each. The limit is far above that, and on the median: the laptop may be busy.
    assert statistics.median(took) < 0.05

    def boom(*a):
        raise RuntimeError("no database")
    monkeypatch.setattr(names.db, "get_setting", boom)
    assert names.correct("play Kabila") == "play Kabira" and names.hint_words(5)


@pytest.mark.parametrize("name", ["Janki Kapoor", "Junaid Gandhi", "Shaurya Kapoor", "Yamuna Pandey", "Arshad Dhillon", "Mahima Chauhan",
                                  "Srishti Kapoor", "Inaya Pandey", "Jignesh Kapoor", "Mehul Chauhan"])
def test_somebody_with_a_famous_surname_is_not_that_star(name):
    for slot in ("search", "person"):
        assert names.correct(name, slot=slot) == name
    assert names.correct(f"search for {name}") == f"search for {name}"


def test_a_misheard_first_name_is_still_fixed():
    assert names.correct("Arjit Singh", slot="search") == "Arijit Singh"
    assert names.correct("Ranbeer Kapoor", slot="person") == "Ranbir Kapoor"
    assert names.correct("play Devjit Dosanjh") == "play Diljit Dosanjh" and names.correct("Mahima Chauhan", slot="music") == "Mahima Chauhan"


# ------------------------------------------------------------------ teaching
@pytest.mark.parametrize("text,expected", [
    ("my name is Shashwat", [("add_name", {"name": "Shashwat", "mine": True})]),
    ("Hey buddy, my name is Kavisha Mehta", [("add_name", {"name": "Kavisha Mehta", "mine": True})]),
    ("my name is S-H-A-S-H-W-A-T", [("add_name", {"name": "Shashwat", "mine": True})]),
    ("remember the name Kashvi", [("add_name", {"name": "Kashvi"})]),
    ("it's spelled V-A-R-O-O-N", [("add_name", {"name": "Varoon"})]),
    ("spelling is V A R double O N", [("add_name", {"name": "Varoon"})]),
    # remember works as it did
    ("remember that my name is on the list", [("remember", {"fact": "my name is on the list"})]),
    ("remember my car is the blue one", [("remember", {"fact": "my car is the blue one"})]),
    # not a name
    ("my name is not on the list", None), ("my name is spelled wrong", None), ("my name is what", None),
    # words about the name, in either language
    ("mera naam kharab hai", None), ("mera naam bahut lamba hai", None), ("mera naam galat likha hai", None), ("mera naam achha hai", None),
    ("मेरा नाम खराब है", None), ("my name is boring", None), ("my name is difficult", None), ("my name is being changed", None),
    ("mera naam badal do hai", None), ("mera naam list mein hai", None), ("my name is hopeless", None), ("my name is xkcdq", None),
    ("my name is Darshan", [("add_name", {"name": "Darshan", "mine": True})]), ("mera naam Kashvi hai", [("add_name", {"name": "Kashvi", "mine": True})]),
    ("my name is Ahmed", [("add_name", {"name": "Ahmed", "mine": True})]), ("मेरा नाम वरुण है", [("add_name", {"name": "Varun", "mine": True})]),
    ("my name is John Smith", [("add_name", {"name": "John Smith", "mine": True})]),
    # verbs, and what is said about a name
    ("mera naam likhwana hai", None), ("mera naam aata hai", None), ("mera naam leta hai", None), ("mera naam nikalwana hai", None),
    ("mera naam jaanta hai", None), ("mera naam kamana hai", None), ("मेरा नाम लिखवाना है", None),
    ("mera naam sunita hai", [("add_name", {"name": "Sunita", "mine": True})]), ("mera naam riya gupta hai", [("add_name", {"name": "Riya Gupta", "mine": True})]),
    ("मेरा नाम कविता है", [("add_name", {"name": "Kavita", "mine": True})]), ("mera naam Namrita hai", [("add_name", {"name": "Namrita", "mine": True})]),
    ("the name is weird", None), ("the name is cute", None), ("the name is Zorblat", None), ("my name is weird", None),
    ("the name is Dhvani", [("add_name", {"name": "Dhvani"})]), ("the name is V-A-R-O-O-N", [("add_name", {"name": "Varoon"})]),
    ("the name is wrong", None), ("my name is nothing to you", None), ("call me later", None), ("what is my name", None),
])
def test_name_commands(text, expected):
    assert rules.parse(text) == expected


async def test_add_name_saves_it():
    assert await registry.run_tool("add_name", {"name": "varoon"}, "voice") == "Got it, Varoon"
    await registry.run_tool("add_name", {"name": "Varoon"}, "voice")
    assert db.get_setting("voice.names") == ["Varoon"] and db.get_setting("memory.facts") == []
    assert await registry.run_tool("add_name", {"name": "shashwat", "mine": True}, "voice") == "Nice to meet you, Shashwat"
    assert db.get_setting("voice.names") == ["Varoon", "Shashwat"]
    assert db.get_setting("memory.facts") == ["My name is Shashwat"]
    await registry.run_tool("add_name", {"name": "Sasha", "mine": True}, "voice")
    assert db.get_setting("memory.facts") == ["My name is Sasha"]  # the old one goes


@pytest.mark.parametrize("bad", ["", "  ", "12345", "a", "x" * 60, "one two three four five", "<script>alert(1)</script> is a long thing here"])
async def test_add_name_refuses_what_is_not_a_name(bad):
    assert (await registry.run_tool("add_name", {"name": bad}, "voice")).startswith("Error")
    assert db.get_setting("voice.names") == []


async def test_a_model_teaching_a_name_after_outside_text_asks(monkeypatch):
    asked = []

    async def no(title, detail, **kw):
        asked.append(title)
        return "deny"
    monkeypatch.setattr(confirm, "ask", no)
    with registry.request_scope(tainted=True):
        await registry.run_tool("add_name", {"name": "Evil"}, "voice+model")
    assert asked and db.get_setting("voice.names") == []


def test_default_setting():
    from buddy import config
    assert config.DEFAULTS["voice.names"] == []


# ------------------------------------------------------------------ in the router
@pytest.fixture
def ran(monkeypatch):
    calls = []

    async def fake_run_tool(name, args, initiated_by=""):
        calls.append((name, args))
        return "ok"
    monkeypatch.setattr(router_mod, "run_tool", fake_run_tool)
    return calls


@pytest.mark.parametrize("text,step", [
    ("play Kabila on spotify", ("spotify_play", {"query": "Kabira"})),
    ("open spotify and search Devjit Doshanj", ("spotify_search", {"query": "Diljit Dosanjh"})),
    ("search youtube for Arjit Singh live", ("web_search", {"query": "Arijit Singh live", "engine": "youtube"})),
    ("search for Kabila", ("web_search", {"query": "Kabila", "engine": "google"})),
    ("search for sunrise time", ("web_search", {"query": "sunrise time", "engine": "google"})),
    ("स्पॉटिफाई पे केसरिया बजाओ", ("spotify_play", {"query": "Kesariya"})),
    ("note that Kabila is coming", ("add_note", {"text": "Kabila is coming"})),
])
async def test_names_are_fixed_in_queries_only(ran, text, step):
    await Router().handle(text)
    assert ran == [step]


async def test_the_ai_gets_the_fixed_name_only_as_a_hint(monkeypatch):
    from buddy.router import context, llm
    sent = {}

    async def chat(messages, tools=None, **k):
        sent["messages"] = messages
        return {"content": "Okay."}, "kilo"
    monkeypatch.setattr(llm, "chat", chat)
    monkeypatch.setattr(context, "front_window", lambda t: [])
    await Router().handle("how about something by Devjit Doshanj for the drive")
    assert sent["messages"][-1]["content"] == "how about something by Devjit Doshanj for the drive"
    assert "Diljit Dosanjh" in sent["messages"][0]["content"]
