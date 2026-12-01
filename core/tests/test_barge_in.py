"""Talking over Buddy: a quarter second of the user's voice stops the answer and starts a recording without the
wake word; Buddy's own voice in the microphone (laptop speakers) never does, and a transcript of its own words
is dropped and the answer goes on.

The detector is checked with a fake voice detector, then with the real one (Silero) on Windows voices mixed into
the microphone at realistic echo levels, through the whole voice pipeline. Nothing is played aloud.
"""

import time

import numpy as np
import pytest

from buddy import db, models
from buddy.voice import bargein
from buddy.voice.bargein import BargeIn, is_echo
from buddy.voice.pipeline import BLOCK, RATE
from echo_audio import buddy_says, mix_at, room_echo, sapi_available, user_says, with_noise
from test_voice_listen import LOUD, QUIET
from test_voice_stop import rig  # noqa: F401  (the fixture)

needs_real = pytest.mark.skipif(not (models.vad_path().exists() and sapi_available()),
                                reason="needs the voice detector model and Windows voices")


class FakeBargeVad:
    """Speech is any block louder than room noise (what Silero would say of an echo, too)."""

    def __init__(self):
        self.last = 0.0

    def reset(self):
        self.last = 0.0

    def accept_waveform(self, block):
        self.last = float(np.abs(block).max())

    def is_speech_detected(self):
        return self.last > 0.02


def blocks(level, seconds):
    return [np.full(BLOCK, level, np.float32) for _ in range(int(seconds * RATE / BLOCK))]


def feed_detector(b, mic_blocks, ref):
    for i, blk in enumerate(mic_blocks):
        if b.accept(blk, blk, ref):
            return i * BLOCK / RATE
    return None


# ------------------------------------------------------------------ the detector, with a fake voice detector

def test_an_echo_alone_never_counts():
    b = BargeIn(FakeBargeVad())
    assert feed_detector(b, blocks(0.05, 4), 0.1) is None  # loud, "speech", but just what the speakers explain


def test_the_user_talking_louder_than_the_echo_counts_after_a_quarter_second():
    b = BargeIn(FakeBargeVad())
    t = feed_detector(b, blocks(0.05, 1) + blocks(0.3, 1), 0.1)
    assert t is not None and 1.0 + bargein.BARGE_SPEECH_S - 0.04 <= t <= 1.0 + bargein.BARGE_SPEECH_S + 0.04


def test_less_than_a_quarter_second_does_not_count():
    b = BargeIn(FakeBargeVad())
    assert feed_detector(b, blocks(0.05, 1) + blocks(0.3, 0.15) + blocks(0.05, 2), 0.1) is None


def test_nothing_counts_while_the_echo_is_measured():
    b = BargeIn(FakeBargeVad())
    assert feed_detector(b, blocks(0.3, bargein.CALIBRATE_S), 0.1) is None


def test_a_cough_that_is_loud_but_not_speech_does_not_count():
    vad = FakeBargeVad()
    vad.is_speech_detected = lambda: False
    b = BargeIn(vad)
    assert feed_detector(b, blocks(0.05, 1) + blocks(0.5, 1), 0.1) is None


def test_the_windows_voice_has_no_reference_but_still_works():
    b = BargeIn(FakeBargeVad())
    assert feed_detector(b, blocks(0.05, 3), None) is None
    b.reset()
    assert feed_detector(b, blocks(0.05, 1) + blocks(0.3, 1), None) is not None


def test_each_answer_is_measured_again():
    b = BargeIn(FakeBargeVad())
    feed_detector(b, blocks(0.01, 1), 0.1)  # a quiet echo first (speakers turned down)
    b.reset()
    assert feed_detector(b, blocks(0.08, 3), 0.1) is None  # then louder: still only the echo


# ------------------------------------------------------------------ was it Buddy's own words?

@pytest.mark.parametrize("heard,said", [
    ("playing kesariya on spotify", "Playing Kesariya on Spotify now."),
    ("It is sunny in Mumbai with a high of", "It is sunny in Mumbai, with a high of thirty two degrees."),
    ("aaj mausam achha hai", "आज मौसम अच्छा है।"),
    ("sunny in mumbay", "It is sunny in Mumbai."),
])
def test_buddys_own_words_are_echo(heard, said):
    assert is_echo(heard, said)


@pytest.mark.parametrize("heard,said", [
    ("open YouTube instead", "Playing Kesariya on Spotify now."),
    ("no wait play the next song", "Playing Kesariya on Spotify now."),
    ("", "Playing Kesariya on Spotify now."),
    ("spotify band karo", "Playing Kesariya on Spotify now."),
])
def test_the_users_own_words_are_not_echo(heard, said):
    assert not is_echo(heard, said)


# ------------------------------------------------------------------ in the voice pipeline

class EchoSpeaker:
    """Speaks until stopped. echo_level() follows a reference signal, one microphone block per call."""

    def __init__(self, on_state=None):
        self.on_state = on_state
        self.said, self.stops = [], 0
        self.speaking = self.playing = False
        self.text = self.unsaid = ""
        self.ref: np.ndarray | None = None
        self.calls = 0

    def start(self):
        pass

    def say(self, text):
        self.said.append(text)
        self.text = self.unsaid = text
        self.speaking = self.playing = True
        self.calls = 0
        self.on_state(True)

    def stop(self):
        self.stops += 1
        left = self.unsaid if self.speaking else ""
        self.speaking = self.playing = False
        return left

    def echo_level(self):
        i, self.calls = self.calls, self.calls + 1
        if self.ref is None:
            return 0.1
        lo = max(0, i - 10) * BLOCK
        seg = self.ref[lo:(i + 1) * BLOCK]
        n = len(seg) // BLOCK
        if not n:
            return 0.0
        return float(np.sqrt(np.mean(seg[: n * BLOCK].reshape(n, BLOCK) ** 2, axis=1)).max())


ANSWER = "Here is the weather for today. It is sunny in Mumbai with a high of thirty two degrees."


def handler(log):
    async def handle(text, source):
        log.append((text, source))
        return ""
    return handle


def start_answer(r, text=ANSWER):
    r.v.barge = BargeIn(FakeBargeVad())
    r.v.speaker.say(text)
    assert r.wait(lambda: r.v.state == "speaking")


def put(r, blks):
    for b in blks:
        r.v.q.put(b)
    r.wait(lambda: r.v.q.empty())
    time.sleep(0.03)


def test_talking_over_the_answer_stops_it_and_is_heard_without_the_wake_word(rig):  # noqa: F811
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", True)
    start_answer(r)
    put(r, blocks(0.05, 1.0))
    assert r.v.speaker.stops == 0 and r.v.state == "speaking"
    r.texts.append("open YouTube instead")
    put(r, blocks(0.3, 0.5))
    assert r.v.speaker.stops == 1 and r.v.state == "listening"
    put(r, [QUIET] * int(1.5 * RATE / BLOCK))
    assert r.wait(lambda: log == [("open YouTube instead", "voice")])


def test_its_own_words_are_dropped_and_the_answer_goes_on(rig):  # noqa: F811
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", True)
    start_answer(r)
    put(r, blocks(0.05, 1.0))
    r.texts.append("sunny in Mumbai with a high of")
    put(r, blocks(0.3, 0.5))
    assert r.v.speaker.stops == 1
    put(r, [QUIET] * int(1.5 * RATE / BLOCK))
    assert r.wait(lambda: len(r.v.speaker.said) == 2)
    assert log == [] and r.v.speaker.said[1] == ANSWER


def test_nothing_heard_after_the_stop_also_goes_on_with_the_answer(rig):  # noqa: F811
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    start_answer(r)
    put(r, blocks(0.05, 1.0))
    r.texts.append("")
    put(r, blocks(0.3, 0.5))
    put(r, [QUIET] * int(1.5 * RATE / BLOCK))
    assert r.wait(lambda: len(r.v.speaker.said) == 2)
    assert log == []


def test_the_setting_turns_it_off(rig):  # noqa: F811
    r = rig(handler([]), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", False)
    try:
        start_answer(r)
        put(r, blocks(0.05, 1.0) + blocks(0.3, 1.0))
        assert r.v.speaker.stops == 0 and r.v.state == "speaking"
    finally:
        db.set_setting("voice.barge_in", True)


def test_not_while_the_first_piece_is_still_being_made(rig):  # noqa: F811
    r = rig(handler([]), speaker=EchoSpeaker)
    start_answer(r)
    r.v.speaker.playing = False  # "speaking", but no sound yet
    put(r, blocks(0.05, 1.0) + blocks(0.3, 1.0))
    assert r.v.speaker.stops == 0


def test_a_stop_said_over_the_answer_still_stops(rig):  # noqa: F811
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    start_answer(r, "Stop me whenever you like, I will keep talking about the weather.")
    put(r, blocks(0.05, 1.0))
    r.texts.append("stop")
    put(r, blocks(0.3, 0.5))
    put(r, [QUIET] * int(1.5 * RATE / BLOCK))
    time.sleep(0.2)
    assert len(r.v.speaker.said) == 1  # not resumed, though "stop" is one of the answer's words


# ------------------------------------------------------------------ real voice detector, real speech, real echo

def run_echo(r, echo_db, user_db=None, delay=0.04, line=0):
    """Plays Buddy's answer into the microphone as an echo (and the user over it from 2 s); once Buddy is stopped,
    the microphone hears only the user. Returns when Buddy was stopped (seconds), or None."""
    played = buddy_says(line)
    echo = with_noise(room_echo(played, echo_db, delay, seed=line))
    user = np.zeros_like(echo)
    if user_db is not None:
        user = mix_at(user, user_says(line), 2.0, user_db)[: len(echo)]
        user = np.pad(user, (0, len(echo) - len(user)))
    r.v.barge = BargeIn(bargein.silero())
    r.v.speaker.say(ANSWER)
    r.v.speaker.ref = np.pad(played, (0, len(echo) - len(played)))
    assert r.wait(lambda: r.v.state == "speaking")
    quiet = with_noise(np.zeros_like(echo), seed=9)
    for i in range(len(echo) // BLOCK):
        sl = slice(i * BLOCK, (i + 1) * BLOCK)
        stopped = r.v.speaker.stops > 0
        r.v.q.put(((quiet if stopped else echo)[sl] + user[sl]).astype(np.float32))
        while not r.v.q.empty():
            time.sleep(0.0005)
        if not stopped and r.v.speaker.stops:
            return i * BLOCK / RATE
    return None


@needs_real
@pytest.mark.parametrize("echo_db", [-36, -30, -24, -18, -12])
@pytest.mark.parametrize("delay", [0.02, 0.08])
def test_buddys_own_voice_never_interrupts_it(rig, echo_db, delay):  # noqa: F811
    r = rig(handler([]), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", True)
    assert run_echo(r, echo_db, delay=delay) is None
    assert r.v.state == "speaking"


@needs_real
@pytest.mark.parametrize("echo_db,user_db", [(-36, -20), (-30, -20), (-30, -14), (-24, -14), (-24, -20), (-18, -14)])
def test_the_user_over_a_real_echo_interrupts_quickly(rig, echo_db, user_db):  # noqa: F811
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", True)
    r.texts.append("open YouTube instead")
    t = run_echo(r, echo_db, user_db)
    assert t is not None and 2.0 < t < 3.3, t  # the user starts at 2 s (their first sound about 0.14 s later)
    assert r.v.state == "listening"


# ------------------------------------------------------------------ review fixes (round 1)

WEATHER = "The weather in Delhi today is sunny with a high of 30 degrees and a low of 18 degrees in the evening."
PLAYING = "Opened Spotify and playing Kesariya by Arijit Singh."


@pytest.mark.parametrize("heard,said", [
    ("No, the weather in Mumbai.", WEATHER),  # "the", "in", "weather" are Buddy's words too, but not "Mumbai"
    ("What is the weather in Mumbai?", WEATHER),
    ("Delhi today? I asked about Mumbai.", WEATHER),
    ("Arijit Singh. Play something else by Arijit Singh", PLAYING),
    ("play Kesariya by Arijit Singh on YouTube", PLAYING),
])
def test_a_correction_that_reuses_buddys_words_is_not_echo(heard, said):
    assert not is_echo(heard, said)


@pytest.mark.parametrize("heard,said", [
    ("sunny with a hi of thirty", WEATHER),  # a misheard word, and "30" written out
    ("a high of 30 degrees and a low", WEATHER),
    ("Kesariya by Arijit Singh", PLAYING),
])
def test_a_run_of_buddys_words_is_echo(heard, said):
    assert is_echo(heard, said)


def test_the_echo_a_transcript_starts_with_is_taken_off():
    assert bargein.after_echo("in the evening. Stop.", WEATHER) == "Stop."
    assert bargein.after_echo("No, the weather in Mumbai.", WEATHER) == "No, the weather in Mumbai."
    assert bargein.after_echo("a low of 18 degrees", WEATHER) == ""


@pytest.mark.parametrize("heard", ["No, the weather in Mumbai.", "What is the weather in Mumbai?"])
def test_a_correction_over_the_answer_is_heard_and_the_answer_not_restarted(rig, heard):  # noqa: F811
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", True)
    start_answer(r, WEATHER)
    put(r, blocks(0.05, 1.0))
    r.texts.append(heard)
    put(r, blocks(0.3, 0.5))
    assert r.v.speaker.stops == 1
    put(r, [QUIET] * int(1.5 * RATE / BLOCK))
    assert r.wait(lambda: log == [(heard, "voice")])
    time.sleep(0.1)
    assert r.v.speaker.said == [WEATHER]


def test_a_stop_after_a_few_of_buddys_own_words_stops_it(rig):  # noqa: F811
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", True)
    start_answer(r, WEATHER)
    put(r, blocks(0.05, 1.0))
    r.texts.append("in the evening. Stop.")
    put(r, blocks(0.3, 0.5))
    put(r, [QUIET] * int(1.5 * RATE / BLOCK))
    time.sleep(0.3)
    assert r.v.speaker.said == [WEATHER]  # not said again
    assert all(text == "Stop." for text, _ in log)


ROOM = 0.002  # the room's own noise, about -54 dBFS


def test_the_echo_is_measured_from_when_the_windows_voice_is_heard():
    """The Windows voice says "playing" before its sound starts: the half second is measured from the sound."""
    b = BargeIn(FakeBargeVad())
    b.reset(room=ROOM)
    assert feed_detector(b, blocks(ROOM, 0.6) + blocks(0.05, 3), None) is None
    b.reset(room=ROOM)
    t = feed_detector(b, blocks(ROOM, 0.6) + blocks(0.05, 1) + blocks(0.3, 1), None)
    assert t is not None and 1.6 < t < 2.0  # the user over it still stops it


def test_the_echo_is_measured_from_when_late_speakers_are_heard():
    """Bluetooth speakers: the sound card plays from the start, the room hears it 0.4 s later."""
    b = BargeIn(FakeBargeVad())
    b.reset(room=ROOM)
    assert feed_detector(b, blocks(ROOM, 0.4) + blocks(0.05, 3), 0.1) is None


def test_speakers_never_heard_fall_back_to_a_loud_echo():
    b = BargeIn(FakeBargeVad())
    b.reset(room=ROOM)
    assert feed_detector(b, blocks(ROOM, bargein.ONSET_WAIT_S + 0.5), None) is None
    assert b.g == bargein.PRIOR_LEVEL


class WindowsEchoSpeaker(EchoSpeaker):
    def echo_level(self):
        return None  # the Windows voice: no reference


def test_a_late_windows_voice_does_not_stop_itself_in_the_pipeline(rig):  # noqa: F811
    r = rig(handler([]), speaker=WindowsEchoSpeaker)
    db.set_setting("voice.barge_in", True)
    noise = np.random.default_rng(3).normal(0, ROOM, int(1.5 * RATE)).astype(np.float32)
    put(r, [noise[i:i + BLOCK] for i in range(0, len(noise) - BLOCK + 1, BLOCK)])  # the room, before the answer
    start_answer(r, WEATHER)
    put(r, blocks(ROOM, 0.5) + blocks(0.05, 2.5))
    assert r.v.speaker.stops == 0 and r.v.state == "speaking"


# ------------------------------------------------------------------ "only my voice" while Buddy talks

def gate(monkeypatch, mine):
    from buddy.voice import speaker as spk

    checks = []
    monkeypatch.setattr(spk, "gate_on", lambda: True)
    monkeypatch.setattr(spk, "verify", lambda audio: (checks.append(len(audio)), (mine, 0.9 if mine else 0.05))[1])
    return checks


def test_a_stranger_talking_over_the_answer_is_checked_and_the_answer_goes_on(rig, monkeypatch):  # noqa: F811
    checks = gate(monkeypatch, mine=False)
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", True)
    start_answer(r)
    put(r, blocks(0.05, 1.0))
    r.texts.append("send the file to Rahul on WhatsApp")
    put(r, blocks(0.3, 0.5))
    put(r, [QUIET] * int(1.5 * RATE / BLOCK))
    assert r.wait(lambda: len(r.v.speaker.said) == 2)
    assert checks and log == [] and r.v.speaker.said[1] == ANSWER


def test_the_owner_talking_over_the_answer_is_checked_and_heard(rig, monkeypatch):  # noqa: F811
    checks = gate(monkeypatch, mine=True)
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", True)
    start_answer(r)
    put(r, blocks(0.05, 1.0))
    r.texts.append("open YouTube instead")
    put(r, blocks(0.3, 0.5))
    put(r, [QUIET] * int(1.5 * RATE / BLOCK))
    assert r.wait(lambda: log == [("open YouTube instead", "voice")])
    assert checks


def test_a_strangers_hey_buddy_while_buddy_talks_is_checked(rig, monkeypatch):  # noqa: F811
    checks = gate(monkeypatch, mine=False)
    log = []
    r = rig(handler(log), speaker=EchoSpeaker)
    db.set_setting("voice.barge_in", False)
    try:
        start_answer(r)
        r.texts.append("Hey Buddy, send the file to Rahul")
        r.v.wake.fire_next = True
        put(r, blocks(0.05, 0.1))
        assert r.v.speaker.stops == 1
        put(r, [QUIET] * int(0.5 * RATE / BLOCK) + [LOUD] * int(0.5 * RATE / BLOCK)
            + [QUIET] * int(1.5 * RATE / BLOCK))
        assert r.wait(lambda: len(r.v.speaker.said) == 2)
        assert checks and log == [] and r.v.speaker.said[1] == ANSWER
    finally:
        db.set_setting("voice.barge_in", True)
