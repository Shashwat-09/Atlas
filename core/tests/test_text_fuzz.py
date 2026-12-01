"""No sentence may hang Buddy. Every function that reads what was said is given long runs of the very words its
patterns are made of ("bas bas bas ... kya" once took 15 seconds), and each must answer within 50 ms."""

import inspect
import random
import re
import time

import pytest

from buddy import db, names
from buddy.router import chitchat, context, hinglish, rules
from buddy.tools import browser, windows

LIMIT = 0.05
WEB = [("web_search", {"query": "x", "engine": "google"})]


def _mem() -> context.Memory:
    m = context.Memory()
    m.next_turn()
    m.note([("spotify_search", {"query": "Kabira"})], ["ok"])
    m.next_turn()
    return m


FUNCTIONS = {
    "rules.clean": rules.clean, "rules.parse": rules.parse, "rules.english": rules.english, "rules.is_small_talk": rules.is_small_talk,
    "rules.names_claude": rules.names_claude, "rules.play_query": rules.play_query, "rules.is_target": rules.is_target,
    "hinglish.transliterate": hinglish.transliterate, "hinglish.spelled": hinglish.spelled, "hinglish.fix_spelling": hinglish.fix_spelling,
    "hinglish.fix_app_words": hinglish.fix_app_words, "hinglish.heard": hinglish.heard,
    "hinglish.commands": lambda t: hinglish.commands(t, rules.is_target), "hinglish.sounds_hindi": hinglish.sounds_hindi,
    "hinglish.is_stop": hinglish.is_stop, "hinglish.is_ack": hinglish.is_ack, "hinglish.STOP_IT": hinglish.STOP_IT.fullmatch,
    "names.sound": names.sound, "names.alike": lambda t: names.alike(t, t[:-1] + "x"), "names.correct": names.correct,
    "names.correct music": lambda t: names.correct(t, "music"), "names.correct search": lambda t: names.correct(t, "search"),
    "names.correct person": lambda t: names.correct(t, "person"), "names.is_artist": names.is_artist, "names.is_music": names.is_music,
    "names.clean_name": names.clean_name, "names.name_like": names.name_like, "chitchat.reply": chitchat.reply,
    "context.followup": lambda t: context.followup(t, _mem()), "context.redirect": lambda t: context.redirect(WEB, t, _mem()),
    "context.play_here": lambda t: context.play_here(t, _mem()), "context.correct_steps": lambda t: context.correct_steps([("web_search", {"query": t})]),
    "context.complaint": context.complaint, "context.is_plain_question": context.is_plain_question,
    "context.pick_tools": lambda t: context.pick_tools(t, ["open_app"]), "context.front_window": context.front_window, "context.block": context.block,
}


@pytest.fixture(autouse=True)
def desk(monkeypatch):
    db.connect()
    db.set_setting("voice.names", ["Varoon"])
    apps = {"chrome": "Google Chrome", "spotify": "Spotify", "notepad": "Notepad"}
    monkeypatch.setattr(rules, "resolve_app", lambda n: {"Name": apps[n.lower()], "AppID": "x"} if n.lower() in apps else None)
    monkeypatch.setattr(rules, "_proc_names", lambda: set())
    monkeypatch.setattr(rules, "_running", lambda n: False)
    monkeypatch.setattr(browser.bridge, "ws", None)
    monkeypatch.setattr(windows, "foreground_window", lambda: None)
    yield
    db.set_setting("voice.names", [])


def _took(f, text: str) -> float:
    names._correct.cache_clear()
    names._dist.cache_clear()
    start = time.perf_counter()
    f(text)
    return time.perf_counter() - start


def slow(f, text: str) -> float:
    """Seconds over the limit, the best of three tries (the laptop may be busy), or 0."""
    took = _took(f, text)
    if 1 > took > LIMIT:
        took = min(took, _took(f, text), _took(f, text))
    return took if took > LIMIT else 0


def check(texts: list[str]) -> None:
    rules.parse("warm up, and compile")  # the patterns, the first time
    bad = []
    for t in texts:
        for name, f in FUNCTIONS.items():
            s = slow(f, t)
            if s:
                bad.append((name, round(s, 2), t[:60]))
                if s > 1:
                    pytest.fail(f"{name} took {s:.1f} s on {t[:80]!r}")
    assert not bad


def _patterns() -> list[list[str]]:
    """The words of every regex in these modules' source."""
    out = []
    for m in (rules, hinglish, chitchat, context, names):
        for p in re.findall(r'\b[rf]{1,2}"((?:[^"\\]|\\.)*)"', inspect.getsource(m)):
            words = re.findall(r"[a-z]+", re.sub(r"\\.|\(\?P<\w+>", " ", p))
            if words:
                out.append(words)
    return out


# Short runs first: they show a pattern that doubles its work with each word before it hangs the tests.
REPEATED = ["bas", "bus", "chup", "ruk", "ruk ja", "chhodo", "no", "nahi", "na", "no no", "nahi nahi", "sorry", "but", "and then", "and", "then",
            ", and then", "band", "kar do", "thoda", "thoda sa", "acha", "theek hai", "hai", "yaar", "bhai", "ok", "okay", "please", "hey buddy",
            "a", "a b c", "double o", "is", "that is", "spelled", "ek koi", "aur", "phir", "wala", "the one by", "play", "search", "it", "the song",
            "not", "do not", "wrong", "open chrome and", "search for a and", "mute,", "play kabira and", "tomorrow at 5", "karo", "ko", "zara", "x",
            "don't ask", "by", "karo na", "chup karo yaar", "bas bas yaar", "a.", "a-", "-", ",", ".", "kya", "can you", "i said", "to"]
TAILS = ["", " kya", " zebra"]
HEADS = ["", "open spotify ", "open youtube ", "spotify ", "awaaz ", "i said "]


@pytest.mark.parametrize("count", [12, 18, 24, 36, 60])
def test_the_same_words_over_and_over(count):
    rules.parse("warm up, and compile")
    for w in REPEATED:
        for tail in TAILS:
            t = " ".join([w] * count) + tail
            for f in (hinglish.is_stop, rules.is_small_talk, hinglish.is_ack, lambda x: context.followup(x, _mem()), context.complaint):
                s = _took(f, t)
                assert s < 0.3, f"{s:.2f} s on {t[:60]!r}"
    check([" ".join([w] * count) + " kya" for w in REPEATED])


@pytest.mark.parametrize("head", HEADS)
def test_after_the_start_of_a_command(head):
    check([head + " ".join([w] * n) + " zebra" for w in REPEATED for n in (14, 60)][::2])


def test_every_patterns_own_words_60_times():
    texts = sorted({" ".join((words * 60)[:60]) for words in _patterns()})
    assert len(texts) > 200
    check(texts)


def test_every_patterns_own_words_mixed():
    rnd = random.Random(1)
    # Short enough to pass the length guards, so the patterns themselves do the work.
    texts = [" ".join(rnd.choice(words) for _ in range(24))[:150] + " zebra" for words in _patterns() if len(words) > 3]
    check(texts[::3])


@pytest.mark.parametrize("text", [
    "Bas " * 24 + "kya", "bas bas " * 12 + "karo na yaar kuch", "Bas, " * 25 + "theek hai", "no " * 40 + "kya", "nahi nahi " * 14 + "kya",
    "open spotify" + " and then" * 18 + " zebra", "search " + "for x and open chrome and " * 12 + "zebra", "x" + " " * 400 + "y", "open" + " " * 900 + "x",
    "a" * 5000, "open " + "a." * 2000 + "!", "note that " + "the quick brown fox and the dog, " * 200, "A B " * 400, "क" * 2000, "बस " * 60 + "क्या",
    ", " * 400, "." * 2000, "karo " * 500, "\n" * 500 + "x", "play " + "a b " * 300,
])
def test_strange_text(text):
    check([text])


def test_long_and_short_are_still_understood():
    assert hinglish.is_stop("bas bas bas") and hinglish.is_stop("ruk ja yaar") and not hinglish.is_stop("bas " * 24 + "kya")
    note = "note that " + "we talked about the plan for the house " * 12
    assert rules.parse(note) == [("add_note", {"text": note[len("note that "):].strip()})]
    assert rules.parse("open chrome and then open notepad") == [("open_app", {"name": "chrome"}), ("open_app", {"name": "notepad"})]
    assert rules.parse("open spotify, and then play Kabira") == [("spotify_play", {"query": "Kabira"})]
    assert rules.parse("open youtube and also search for lofi") == [("web_search", {"query": "lofi", "engine": "youtube"})]
