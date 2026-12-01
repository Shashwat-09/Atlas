"""Song requests by voice, as they failed on 1 Dec 2026 (the owner's log): what Whisper wrote, what was thrown away,
and what Atlas did with it. No GPU and no network: Whisper is a fake that answers each reading as the real one did."""

import asyncio
import logging
import types

import numpy as np
import pytest

from buddy import db
from buddy.router import context, llm, rules
from buddy.router.router import Router
from buddy.tools import browser
from buddy.voice import gate, stt

RATE = 16000
HEER_LOOP = "Heer in the. Heer song. Heer song. Heer song. Heer song. Hee"
TIME_LOOP = "Kitne baje hain? Kitne baje hain? Kitne baje hain? Kitne baj"


# ---------- words written over and over, once

@pytest.mark.parametrize("text,once", [
    (HEER_LOOP, "Heer song."),  # the first try at the same words goes too
    (TIME_LOOP, "Kitne baje hain?"),
    ("Play kabira. Play kabira. Play kabira. Play kabira.", "Play kabira."),
    ("Hey Atlas, play here on Spotify. Hey Atlas, play here on Spotify. Hey ", "Hey Atlas, play here on Spotify."),
    ("Search Diljit Dosanjh on YouTube Search Diljit Dosanjh on YouTube Sear", "Search Diljit Dosanjh on YouTube"),
    ("Kabira. Kabira. Kabira.", "Kabira."),
    ("Hey Atlas, open Spotify. Play Kabira. Play Kabira.", "Hey Atlas, open Spotify. Play Kabira."),
    # said so, or a sound: left as it is
    ("More, more, more.", "More, more, more."), ("Chalo chalo chalo.", "Chalo chalo chalo."), ("Stop stop stop", "Stop stop stop"),
    ("Play Hass Hass by Diljit", "Play Hass Hass by Diljit"), ("Wow. Wow. Wow.", "Wow. Wow. Wow."),
    ("Beep. Beep. Beep.", "Beep. Beep. Beep."), ("Tere bina. Dil me ra ba ba ba ba ba ba", "Tere bina. Dil me ra ba ba ba ba ba ba"),
    ("Play Kabira", "Play Kabira"), ("", ""),
])
def test_collapse(text, once):
    assert stt.collapse(text) == once


# ---------- the local reading, with a fake Whisper

class Whisper:
    """Answers the reading with the examples (main), the second one (check) and one with none (plain)."""

    def __init__(self, main, check=("", 0.0), plain=("", 0.0)):
        self.answers = {"main": main, "check": check, "plain": plain}
        self.asked: list[str] = []

    def transcribe(self, samples, **kw):
        p = kw["initial_prompt"]
        which = "main" if p == stt.prompt() else "check" if p == stt.CHECK_PROMPT else "plain"
        self.asked.append(which)
        text, sure, *ratio = self.answers[which]
        return [types.SimpleNamespace(text=text, avg_logprob=sure, compression_ratio=ratio[0] if ratio else 1.0,
                                      no_speech_prob=0.0)], None


def local(monkeypatch, *a):
    model = Whisper(*a)
    monkeypatch.setattr(stt, "hinglish", lambda: True)
    db.set_setting("voice.translate_to_english", False)
    monkeypatch.setattr(stt, "_models", {stt._model_name(False): model})
    return stt._strip_hallucination(stt._local(np.zeros(RATE, np.float32))), model.asked


def test_a_song_said_over_and_over_is_kept_once(monkeypatch):
    """11:29, push to talk: the whole reading was thrown away for looping (compression ratio over 2.6)."""
    got, asked = local(monkeypatch, (HEER_LOOP, -0.56, 3.0), ("Heer song. Heer song. Heer song.", -0.45, 1.9))
    assert got == "Heer song." and asked == ["main", "check"]


def test_a_loop_the_second_reading_does_not_bear_out_is_dropped(monkeypatch):
    got, _ = local(monkeypatch, (HEER_LOOP, -0.56, 3.0), ("Thank you.", -0.4))
    assert got == ""


def test_a_loop_of_nothing_is_still_dropped(monkeypatch):
    got, asked = local(monkeypatch, ("Tere bina. Dil me ra ba ba ba ba ba ba ba ba ba ba", -0.41, 3.0))
    assert got == "" and asked == ["main"]


def test_the_examples_come_back_are_read_once_more_with_none(monkeypatch):
    """11:28, right after "open Spotify": the examples' last sentence came back, so a reading with no examples."""
    got, asked = local(monkeypatch, (TIME_LOOP, -0.34, 3.0), ("Acas?", -0.77), ("Heer song.", -0.4))
    assert got == "Heer song." and asked == ["main", "check", "plain"]


@pytest.mark.parametrize("plain", [("", 0.0), ("Thank you.", -0.3), ("Heer song.", -0.9), ("Kitne baje hain?", -0.3),
                                   ("Haan bhai, main ghar pahunch gaya.", -0.3), ("Heer song. Heer song. Heer song.", -0.3)])
def test_the_reading_with_none_must_be_sure_and_something_said(monkeypatch, plain):
    got, _ = local(monkeypatch, (TIME_LOOP, -0.34, 3.0), ("Acas?", -0.77), plain)
    assert got == ""


def test_other_readings_are_not_read_a_third_time(monkeypatch):
    got, asked = local(monkeypatch, ("Tunggu. Tunggu. Tunggu.", -0.72), ("Um, um, um, um.", -0.83), ("Play Kabira", -0.2))
    assert got == "" and asked == ["main", "check"]


@pytest.mark.parametrize("first,check,kept", [
    # a quiet voice, under the old line of -1: read again, and kept when the second reading says the same surely
    (("Heer song.", -1.17), ("Heer song.", -0.6), "Heer song."),
    (("Heer song.", -1.17), ("Hear song.", -0.55), "Heer song."),
    (("Khabira.", -1.04), ("Kabira.", -0.5), "Khabira."),
    # ... and not when it doesn't, or is unsure itself
    (("Yeah, I saw one. Babira.", -1.27), ("Yeah, I saw one. Kabira.", -0.9), ""),
    (("Hiya Song.", -1.08), ("Theek hai.", -0.4), ""),
    (("Play a video.", -1.03), ("Leik a vida.", -0.79), ""),  # a command, but nobody said it
    (("Names.", -1.05), ("Names.", -0.98), ""),
    (("Wow, what?", -1.1), ("Wow, what?", -0.5), ""),
])
def test_a_barely_sure_reading_needs_a_sure_second_one(monkeypatch, first, check, kept):
    assert local(monkeypatch, first, check)[0] == kept


def test_a_word_said_over_and_over_agrees_with_its_second_reading_as_it_came(monkeypatch):
    """Synthetic clip (1 Dec): master kept it, the WIP dropped it by holding it against the second reading taken once."""
    got, asked = local(monkeypatch, ("Heesong, Heesong, Heesong.", -0.53, 1.24), ("Heer song, heer song, heer song.", -0.37, 1.39))
    assert got == "Heesong, Heesong, Heesong." and asked == ["main", "check"]


def test_far_too_unsure_is_dropped_without_reading_again(monkeypatch):
    got, asked = local(monkeypatch, ("Tune tone.", -1.6), ("Tune tone.", -0.3))
    assert got == "" and asked == ["main"]


def test_a_looping_reading_is_one_line_in_the_log(monkeypatch, caplog):
    """11:22: the same "not speech ... Who's the name?" line 14 times for one reading."""
    segs = [types.SimpleNamespace(text=t, avg_logprob=-0.34, compression_ratio=2.9, no_speech_prob=0.0)
            for t in ["What's your name?"] + ["Who's the name?"] * 13]
    with caplog.at_level(logging.INFO, logger="buddy.stt"):
        stt._speech(segs)
    lines = [r for r in caplog.records if "not speech" in r.getMessage()]
    assert len(lines) == 1 and "14 parts" in lines[0].getMessage()


def test_groq_without_a_key_is_said_once(monkeypatch, caplog):
    """Every command logged "Groq STT unavailable ... using local" twice (the early and the final reading)."""
    async def failing(*a, **kw):
        raise llm.NoProvider("Groq speech-to-text unavailable")

    monkeypatch.setattr(llm, "transcribe_groq", failing)
    monkeypatch.setattr(llm, "groq_stt_unready", lambda: "")  # a key, but Groq fails: still said once
    monkeypatch.setattr(gate, "has_speech", lambda a: True)
    monkeypatch.setattr(stt, "_local", lambda a: "Play Kabira")
    monkeypatch.setattr(stt, "_groq_said", "")
    db.set_setting("voice.stt_provider", "auto")
    with caplog.at_level(logging.INFO, logger="buddy.stt"):
        for _ in range(4):
            assert asyncio.run(stt.transcribe(np.zeros(RATE, np.float32))) == ("Play Kabira", "local")
    assert sum("Groq STT unavailable" in r.getMessage() for r in caplog.records) == 1


def test_groq_with_no_key_is_not_tried_at_all(monkeypatch, caplog):
    """The live log (1 Dec): "Groq STT unavailable" twice for one utterance. With no key Groq is skipped, quietly."""
    tried = []

    async def groq(*a, **kw):
        tried.append(1)
        return []

    monkeypatch.setattr(llm, "transcribe_groq", groq)
    monkeypatch.setattr(llm.security, "get_secret", lambda k: None)
    monkeypatch.setattr(gate, "has_speech", lambda a: True)
    monkeypatch.setattr(stt, "_local", lambda a: "Play Kabira")
    monkeypatch.setattr(stt, "_groq_said", "")
    db.set_setting("voice.stt_provider", "auto")
    with caplog.at_level(logging.INFO, logger="buddy.stt"):
        for _ in range(4):
            assert asyncio.run(stt.transcribe(np.zeros(RATE, np.float32))) == ("Play Kabira", "local")
    assert tried == []
    said = [r.getMessage() for r in caplog.records if "Groq STT unavailable" in r.getMessage()]
    assert said == ["Groq STT unavailable (no Groq key saved); using local"]


def test_groq_resting_after_a_rate_limit_is_skipped(monkeypatch):
    monkeypatch.setattr(llm.security, "get_secret", lambda k: "test")
    monkeypatch.setattr(llm, "_cooldown", {"groq-stt": 9e18})
    assert llm.groq_stt_unready() == "Groq is rate limited for now"
    monkeypatch.setattr(llm, "_cooldown", {})
    assert llm.groq_stt_unready() == ""


def test_groq_named_in_settings_is_still_tried(monkeypatch):
    """ "groq" (not "auto") means Groq: its own error says why, as before."""
    async def failing(*a, **kw):
        raise llm.NoProvider("Groq speech-to-text unavailable")

    monkeypatch.setattr(llm, "transcribe_groq", failing)
    monkeypatch.setattr(llm.security, "get_secret", lambda k: None)
    monkeypatch.setattr(gate, "has_speech", lambda a: True)
    db.set_setting("voice.stt_provider", "groq")
    try:
        with pytest.raises(llm.NoProvider):
            asyncio.run(stt.transcribe(np.zeros(RATE, np.float32)))
    finally:
        db.set_setting("voice.stt_provider", "auto")


# ---------- what Atlas does with the words

@pytest.fixture
def desk(monkeypatch):
    db.connect()
    db.set_setting("voice.names", [])
    apps = {"spotify": "Spotify", "chrome": "Google Chrome", "notepad": "Notepad"}
    monkeypatch.setattr(rules, "resolve_app", lambda n: {"Name": apps[n.lower()], "AppID": "x"} if n.lower() in apps else None)
    monkeypatch.setattr(rules, "_proc_names", lambda: {"chrome", "spotify"})
    monkeypatch.setattr(rules, "_running", lambda n: n.lower() in ("chrome", "spotify"))
    monkeypatch.setattr(browser.bridge, "ws", object())


def after(opened, said):
    """The local steps for `said`, right after Atlas did `opened`."""
    r = Router()
    r.mem.next_turn()
    r.mem.note(opened, ["Opened Spotify"], "open Spotify")
    return r._local_steps(said, rules.clean(said))


SPOTIFY = [("open_app", {"name": "spotify"})]
YOUTUBE = [("open_website", {"site": "youtube"})]


@pytest.mark.parametrize("said,query", [
    ("Heer song.", "Heer"), ("Heer song", "Heer"), ("Hear song.", "Heer"), ("Heer wala gaana", "Heer"),
    ("Kabira.", "Kabira"), ("Kabira chalao", "Kabira"), ("Kabila", "Kabira"), ("play Heer", "Heer"),
    ("Hey Atlas, Heer song.", "Heer"), ("Diljit Dosanjh", "Diljit Dosanjh"), ("Kesariya sunao", "Kesariya"),
])
def test_a_song_named_right_after_spotify_opened_plays_there(desk, said, query):
    assert after(SPOTIFY, said) == [("spotify_play", {"query": query})]


def test_and_on_youtube_after_youtube(desk):
    assert after(YOUTUBE, "Kesariya song") == [("youtube_play", {"query": "Kesariya"})]


@pytest.mark.parametrize("said,query", [
    # a song asked for with no app named, right after YouTube was opened: there, as "Heer song" already was. On
    # master "play Kabira", "Kabira chalao" and "Kesariya bajao" went to Spotify, "Heer song" to YouTube.
    ("play Kabira", "Kabira"), ("Play Heer.", "Heer"), ("Play here.", "Heer"), ("Kabira chalao", "Kabira"),
    ("Kesariya bajao", "Kesariya"), ("Kaisaria Bajeo.", "Kesariya"), ("Heer song", "Heer"), ("Kabira.", "Kabira"),
    ("play Diljit Dosanjh", "Diljit Dosanjh"), ("play the song Kabira", "Kabira"), ("play lofi music", "lofi music"),
])
def test_a_song_asked_for_right_after_youtube_opened_plays_there(desk, said, query):
    assert after(YOUTUBE, said) == [("youtube_play", {"query": query})]


@pytest.mark.parametrize("said", ["play Kesariya on Spotify", "Spotify pe Kesariya chalao", "play Kesariya on Sportify"])
def test_spotify_named_after_youtube_is_spotify(desk, said):
    assert after(YOUTUBE, said) == [("spotify_play", {"query": "Kesariya"})]


@pytest.mark.parametrize("said", [
    "this song", "next song", "koi song", "thank you", "Kitne baje hain?", "what a beautiful song that was", "okay",
    "pankha chala do", "kahani sunao na",
])
def test_talk_after_youtube_opened_plays_nothing(desk, said):
    steps = after(YOUTUBE, said) or []
    assert not any(n in ("spotify_play", "youtube_play") for n, _ in steps), steps


def test_a_youtube_play_two_requests_ago_still_counts_but_a_closed_one_does_not(desk):
    r = Router()
    r.mem.next_turn()
    r.mem.note([("youtube_play", {"query": "Kesariya"})], ["Playing"], "play Kesariya on YouTube")
    assert r._local_steps("play Kabira", "play Kabira") == [("youtube_play", {"query": "Kabira"})]
    r.mem.note([("close_app", {"name": "chrome"})], ["Closed"], "close Chrome")
    assert r._local_steps("play Kabira", "play Kabira") == [("spotify_play", {"query": "Kabira"})]


@pytest.mark.parametrize("said,query", [
    # Whisper writes Heer as "here" for some voices (Kokoro and SAPI clips, 1 Dec 2026), and bajao as "bajeo"
    ("Play here.", "Heer"), ("Here song.", "Heer"), ("Kaisaria Bajeo.", "Kesariya"), ("Kisariya bajeao.", "Kesariya"),
    ("Play hero.", "hero"),  # Hero is a word and a song of its own
])
def test_misheard_song_follow_ups(desk, said, query):
    assert after(SPOTIFY, said) == [("spotify_play", {"query": query})]


@pytest.mark.parametrize("said,query", [
    # synthetic clips (1 Dec): Whisper keeps a name said three times when commas part them
    ("Kabira, kabira, kabira.", "Kabira"), ("Kabira kabira kabira.", "Kabira"), ("Hear song, hear song, hear song.", "Heer"),
])
def test_a_name_said_over_and_over_right_after_spotify_opened(desk, said, query):
    assert after(SPOTIFY, said) == [("spotify_play", {"query": query})]


@pytest.mark.parametrize("said", ["chalo chalo chalo", "more, more, more", "jaldi jaldi jaldi", "haan haan", "aao aao aao"])
def test_other_words_said_over_and_over_play_nothing(desk, said):
    steps = after(SPOTIFY, said) or []
    assert not any(n == "spotify_play" for n, _ in steps), steps


def test_play_here_on_spotify_is_heer(desk):
    said = "play here on Spotify"
    assert Router()._local_steps(said, rules.clean(said)) == [("spotify_play", {"query": "Heer"})]


@pytest.mark.parametrize("said", [
    "this song", "next song", "koi song", "a song", "what song", "the song", "kahani sunao na", "pankha chala do",
    "taali bajao", "thank you", "Kitne baje hain?", "what a beautiful song that was", "Varun is coming", "okay",
])
def test_talk_after_spotify_opened_plays_nothing(desk, said):
    steps = after(SPOTIFY, said) or []
    assert not any(n == "spotify_play" for n, _ in steps), steps


def test_a_bare_name_only_right_after(desk):
    """ "Kabira" two requests later is no follow-up: the AI answers."""
    r = Router()
    r.mem.next_turn()
    r.mem.note(SPOTIFY, ["Opened Spotify"], "open Spotify")
    r._local_steps("set the volume to 20", "set the volume to 20")
    assert r._local_steps("Heer song", "Heer song") is None


@pytest.mark.parametrize("said,steps", [
    # the owner's own words, 23-25 Nov 2026
    ("Hey buddy, open Spotify and search Varu V-A-R-O-O-N.", [("spotify_search", {"query": "Varoon"})]),
    ("Hey buddy, open Spotify and search for Digit Dosanj.", [("spotify_search", {"query": "Diljit Dosanjh"})]),
    ("Hi buddy, open youtube, search digit dosan, leave one song.", [("youtube_play", {"query": "Diljit Dosanjh"})]),
    ("I want you to play a song, Kabira, Yeh Jawani Hai Diwani.",
     [("spotify_play", {"query": "Kabira Yeh Jawaani Hai Deewani"})]),
    ("Hey Buddy, play a song, Alfaaz.", [("spotify_play", {"query": "Alfaaz"})]),
    # and the ways a song is asked for
    ("Hey Atlas, play Heer on Spotify", [("spotify_play", {"query": "Heer"})]),
    ("Spotify pe Kesariya chalao", [("spotify_play", {"query": "Kesariya"})]),
    ("Spotify pe ke sariya chalao", [("spotify_play", {"query": "Kesariya"})]),
    ("Spotify pe yeh gaesariya chalao", [("spotify_play", {"query": "Kesariya"})]),
    ("YouTube pe pe kaisariya chalao", [("youtube_play", {"query": "Kesariya"})]),
    ("Heer sang chalao", [("spotify_play", {"query": "Heer"})]),
    ("Kabira kana bajao", [("spotify_play", {"query": "Kabira"})]),
    ("search Diljit Dosanjh on YouTube", [("web_search", {"query": "Diljit Dosanjh", "engine": "youtube"})]),
    ("play Diljit Dosanjh on YouTube", [("youtube_play", {"query": "Diljit Dosanjh"})]),
    ("Lay Diljit Dosanjh on YouTube.", [("youtube_play", {"query": "Diljit Dosanjh"})]),
    ("Le alfaz on Spotify.", [("spotify_play", {"query": "alfaz"})]),
    ("search kesariya on youtube and play it", [("youtube_play", {"query": "kesariya"})]),
    ("open youtube, search Diljit Dosanjh and play the first video", [("youtube_play", {"query": "Diljit Dosanjh"})]),
    ("open youtube and search how to play the first song",
     [("web_search", {"query": "how to play the first song", "engine": "youtube"})]),
])
def test_song_requests(desk, said, steps):
    r = Router()
    assert r._local_steps(said, rules.clean(said)) == steps


def test_spotify_pe_yeh_jawaani_keeps_its_yeh(desk):
    assert rules.parse("Spotify pe Yeh Jawaani Hai Deewani chalao") == [("spotify_play", {"query": "Yeh Jawaani Hai Deewani"})]


# ---------- review of branch C (1 Dec 2026): what reproduced

@pytest.mark.parametrize("said", ["Paani Paani", "Saki Saki.", "Tauba Tauba", "Naatu Naatu", "Chaiyya Chaiyya"])
def test_a_song_whose_name_is_a_word_twice_plays_after_spotify_opened(desk, said):
    """Taking a name said over and over once must not cut a song whose name is one word twice: every other listed song
    said alone right after Spotify opened plays, these played nothing."""
    assert after(SPOTIFY, said) == [("spotify_play", {"query": said.rstrip(".")})]


@pytest.mark.parametrize("said", [
    # "another song", "rubbish song", "great song": what is on, or what they think of it, not a song's name
    "Dusra song", "doosra gaana", "Bakwas song", "bakwaas song", "faltu song", "mast song", "badhiya song",
    "naya song", "purana gaana", "boring song", "bad song", "mera song",
])
def test_hindi_words_for_which_song_or_how_good_play_nothing(desk, said):
    for opened in (SPOTIFY, YOUTUBE):
        steps = after(opened, said) or []
        assert not any(n in ("spotify_play", "youtube_play") for n, _ in steps), (said, steps)


@pytest.mark.parametrize("said", ["Haan Maa.", "Haan, Maa.", "Yes, Maa.", "Ji, Maa."])
def test_an_answer_to_someone_in_the_room_is_not_a_song(desk, said):
    """ "Haan Maa" (yes, Mum) right after Spotify opened played the song Maa."""
    for opened in (SPOTIFY, YOUTUBE):
        steps = after(opened, said) or []
        assert not any(n in ("spotify_play", "youtube_play") for n, _ in steps), (said, steps)


@pytest.mark.parametrize("said,query", [("Haan, Kabira song.", "Kabira"), ("Haan, Kabira chalao.", "Kabira"),
                                        ("Hey Atlas, Kabira.", "Kabira"), ("Atlas, Maa.", "Maa")])
def test_a_song_asked_for_after_an_answer_word_still_plays(desk, said, query):
    assert after(SPOTIFY, said) == [("spotify_play", {"query": query})]


def test_an_example_come_back_once_is_not_read_a_third_time(monkeypatch):
    """Synthetic clip (1 Dec review): "Kabira." in pink noise at 5 dB. The first reading was the last example once, the
    second something else, and the reading with no examples, sure of itself, was made up: "That'd be nice." went on to
    the AI as if said. Master dropped it. Only a loop of the examples (as in the owner's log) is read with none."""
    got, asked = local(monkeypatch, ("Kitne baje hain?", -0.75), ("That'd be that.", -0.71), ("That'd be nice.", -0.3))
    assert got == "" and asked == ["main", "check"]
