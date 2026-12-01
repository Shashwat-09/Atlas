"""The listen shortcut (press to listen, press again to send) and the silent-mic message.

The voice thread is driven with fake audio blocks, a fake wake-word spotter and a fake
VAD, so no microphone, model or speaker is needed.
"""

import asyncio
import threading
import time

import numpy as np
import pytest

from buddy.voice import pipeline
from buddy.voice.pipeline import BLOCK, RATE, VoicePipeline

LOUD = np.full(BLOCK, 0.3, dtype=np.float32)
QUIET = np.zeros(BLOCK, dtype=np.float32)


class FakeSpeaker:
    def __init__(self, on_state=None):
        self.stops = 0

    def start(self):
        pass

    def stop(self):
        self.stops += 1

    def say(self, text):
        pass


class FakeWake:
    """Never hears the wake word, unless a test says so."""

    def __init__(self):
        self.fire_next = False

    def accept(self, block):
        if self.fire_next:
            self.fire_next = False
            return "HEY BUDDY"
        return None

    def reset(self):
        pass


class FakeVad:
    """Speech is any block louder than room noise."""

    def __init__(self):
        self.last = 0.0

    def reset(self):
        self.last = 0.0

    def accept_waveform(self, block):
        self.last = float(np.abs(block).max())

    def is_speech_detected(self):
        return self.last > 0.05


@pytest.fixture
def vp(monkeypatch):
    # Earlier tests may leave the bus pointing at a closed loop; state events go nowhere here.
    monkeypatch.setattr(pipeline.bus, "loop", None)
    monkeypatch.setattr(pipeline, "Speaker", FakeSpeaker)
    sounds = []
    monkeypatch.setattr(pipeline.earcon, "play", lambda kind="listen": sounds.append(kind))
    loop = asyncio.new_event_loop()
    v = VoicePipeline(loop, handle_text=None)
    v.wake, v.vad = FakeWake(), FakeVad()
    v.sounds = sounds
    v.submitted = []

    def fake_submit(audio, source):
        v.submitted.append((audio, source, v._last_wake))
        v._set_state("idle")

    v._submit = fake_submit
    v.running = True
    v._set_state("idle")
    t = threading.Thread(target=v._listen_loop, daemon=True)
    t.start()
    yield v
    v.running = False
    v.q.put(None)
    t.join(2)
    loop.close()


def feed(v, block, seconds):
    for _ in range(int(seconds * RATE / BLOCK)):
        v.q.put(block)
    settle(v)


def settle(v):
    deadline = time.monotonic() + 5
    while not v.q.empty() and time.monotonic() < deadline:
        time.sleep(0.005)
    time.sleep(0.03)  # the last block taken off the queue is still being handled


def test_press_starts_listening_and_pause_submits(vp):
    feed(vp, QUIET, 0.2)
    vp.listen_toggle()
    feed(vp, QUIET, 0.1)
    assert vp.state == "listening"
    assert vp.sounds == ["listen"]
    assert vp.speaker.stops == 1
    feed(vp, LOUD, 1.0)
    feed(vp, QUIET, 1.5)  # the natural pause ends it, as after a wake word
    assert len(vp.submitted) == 1
    audio, source, last_wake = vp.submitted[0]
    assert source == "voice"
    assert last_wake is None  # so no second-stage "Buddy" check on the transcript
    assert len(audio) < 3.0 * RATE  # no pre-roll from before the press


def test_second_press_sends_now(vp):
    vp.listen_toggle()
    feed(vp, QUIET, 0.1)
    feed(vp, LOUD, 1.5)  # still talking: no pause yet
    assert vp.submitted == [] and vp.state == "listening"
    vp.listen_toggle()
    feed(vp, LOUD, 0.1)
    assert len(vp.submitted) == 1
    assert vp.submitted[0][1] == "voice"


def test_second_press_before_speech_just_stops(vp):
    vp.listen_toggle()
    feed(vp, QUIET, 0.5)
    vp.listen_toggle()
    feed(vp, QUIET, 0.1)
    assert vp.submitted == []
    assert vp.state == "idle"


def test_no_speech_times_out(vp):
    vp.listen_toggle()
    feed(vp, QUIET, pipeline.NO_SPEECH_TIMEOUT_S + 0.5)
    assert vp.submitted == []
    assert vp.state == "idle"


def test_press_while_speaking_or_in_followup_starts_listening(vp):
    vp._set_state("speaking")
    vp.listen_toggle()
    feed(vp, QUIET, 0.1)
    assert vp.state == "listening"
    assert vp.speaker.stops == 1
    vp.listen_toggle()  # stop again
    feed(vp, QUIET, 0.1)
    vp._set_state("followup")
    vp.listen_toggle()
    feed(vp, QUIET, 0.1)
    assert vp.state == "listening"


def test_press_while_thinking_or_muted_is_ignored(vp):
    vp._busy = True
    vp.listen_toggle()
    feed(vp, QUIET, 0.2)
    assert vp.state == "idle"
    vp._busy = False
    vp.muted = True
    vp.listen_toggle()
    assert vp._listen_req == 0.0


def test_stale_press_is_dropped(vp):
    vp._listen_req = time.monotonic() - pipeline.LISTEN_REQUEST_TTL_S - 1
    feed(vp, QUIET, 0.1)
    assert vp.state == "idle"


def test_press_during_wake_recording_sends_with_the_buddy_check(vp):
    vp.wake.fire_next = True
    feed(vp, QUIET, 0.1)
    assert vp.state == "listening"
    feed(vp, LOUD, 1.0)
    vp.listen_toggle()
    feed(vp, LOUD, 0.1)
    assert len(vp.submitted) == 1
    assert vp.submitted[0][2] == "HEY BUDDY"  # the transcript check still applies


# ---------- the silent microphone ----------

def test_silent_mic_message_choice():
    assert pipeline.silent_mic_message((True, 0.8)) == pipeline.MIC_MUTED_MSG
    assert pipeline.silent_mic_message((True, 0.0)) == pipeline.MIC_MUTED_MSG
    assert pipeline.silent_mic_message((False, 0.0)) == pipeline.MIC_ZERO_MSG
    assert "0%" in pipeline.MIC_ZERO_MSG
    assert pipeline.silent_mic_message((False, 0.7)) == pipeline.MIC_SILENT_MSG
    assert pipeline.silent_mic_message(None) == pipeline.MIC_SILENT_MSG
    assert "Win+Alt+K" in pipeline.MIC_MUTED_MSG


def test_silent_mic_error_survives_a_broken_check(vp):
    def boom():
        raise OSError("no COM today")

    vp.mic_state = boom
    assert vp.silent_mic_error() == pipeline.MIC_SILENT_MSG
    vp.mic_state = lambda: (True, 0.5)
    assert vp.silent_mic_error() == pipeline.MIC_MUTED_MSG


def test_reading_the_real_mic_state_never_raises():
    state = pipeline.windows_mic_state()
    assert state is None or (isinstance(state[0], bool) and 0.0 <= state[1] <= 1.0)


# ---------- Stop, interrupting, and the wake check ----------

def test_stop_drops_the_recording(vp):
    vp.listen_toggle()
    feed(vp, LOUD, 1.0)
    assert vp.stop_everything() is True
    feed(vp, QUIET, 2.0)
    assert vp.submitted == [] and vp.state == "idle"
    vp.listen_toggle()  # and the next one works
    feed(vp, LOUD, 1.0)
    feed(vp, QUIET, 1.5)
    assert len(vp.submitted) == 1


def test_stop_with_nothing_to_stop(vp):
    assert vp.stop_everything() is False
    feed(vp, QUIET, 0.1)
    assert vp.state == "idle"


def test_the_wake_word_is_heard_while_thinking_and_speaking(vp):
    vp._busy = True
    vp._set_state("thinking")
    vp.wake.fire_next = True
    feed(vp, QUIET, 0.1)
    assert vp.state == "listening"
    vp.stop_everything()
    feed(vp, QUIET, 0.1)
    vp._busy = False
    vp._set_state("speaking")
    vp.wake.fire_next = True
    feed(vp, QUIET, 0.1)
    assert vp.state == "listening" and vp.speaker.stops >= 2


def test_buddy_saying_its_own_name_does_not_interrupt_itself(vp):
    vp._set_state("speaking")
    vp.speaker.text = "I'm Buddy."
    vp.wake.fire_next = True
    feed(vp, QUIET, 0.1)
    assert vp.state == "speaking"


@pytest.mark.parametrize("text", [
    "Hey buddy, open YouTube", "Buddy", "he body open chrome", "Baddy, what time is it?", "Badi, awaaz kam karo",
    "हे बड़ी प्ले वारू", "बडी गाना बजाओ", "But I said open Spotify and play Varu song in Spotify.",
    "But play Huss Huss from Devjit Doshanj.", "Open YouTube", "Hey open Spotify",
    "Bad play something by Diljit", "But stop.", "Baby, open YouTube", "Bhai, awaaz kam karo", "But search for Diljit on Spotify"])
def test_wake_confirmed(text):
    assert pipeline.confirms_wake(text)


@pytest.mark.parametrize("text", [
    "", "No, no, no, I don't have to do it. No, I don't have to do it.", "I'm sorry I'm sorry I'm sorry",
    "and the flat majority is good", "20 to 22 hours And this is because of my relatives", "UD-Majeeh",
    "I'm trading on your feed right now. Profits blowing every second.", "Nobody told me about the party",
    "I think the report body is ready", "but I don't think so", "bhai kya kar raha hai", "बहुत बड़ा घर है",
    "what a lovely day it was when we all went to the beach and played cricket",
    "But what are you doing here", "But how did you know that", "Baby, tell me why you left", "Bye, call me tomorrow",
    "Bhai, what happened yesterday", "but when he was young", "Bad start to the season", "Daddy, can you read me a story",
    "better take an umbrella", "But show me the money", "Barry is at the store", "A bird can you see it",
    "party start at nine", "But delete the old one", "But close the window please", "he close the tab and left",
    "call the police", "But open up a little", "party, play Kabira", "but stop the car"])
def test_wake_not_confirmed(text):
    assert not pipeline.confirms_wake(text)


@pytest.mark.parametrize("text,done", [
    # People go on from "open ..." ("and play ..."), so that one waits out the pause.
    ("Hey buddy, open Spotify", False), ("Hey buddy, open Spotify and", False), ("Hey buddy", False),
    ("Switch to Chrome", False), ("Buddy, close Chrome", True), ("volume up", True), ("set volume to 30", True),
    ("pause the music", True), ("take a screenshot", True), ("lock the screen", True), ("next song", True),
    ("Buddy, awaaz kam karo", True), ("close Chrome and open Spotify", False),
    # Words of their own: nobody but the speaker knows when they end.
    ("Buddy, note that call mom", False), ("Buddy remind me in 10 minutes to call", False), ("set a timer for 5 minutes", False),
    ("Buddy search for best laptops", False), ("Buddy remember that my car is", False), ("my name is Shashwat", False),
    ("Buddy add milk to my to-do list", False), ("note buy milk and bread", False), ("play Kabira on Spotify", False),
    ("search cats on youtube", False), ("add an event dentist tomorrow at 5 pm", False),
    ("Buddy, what time is it?", True), ("Buddy, write a poem about rain", False), ("Buddy, play", False)])
def test_whole_command(text, done):
    assert pipeline.is_whole_command(text) is done


@pytest.mark.parametrize("text", ["stop", "Stop it.", "cancel", "never mind", "ruk ja", "bas", "chup ho ja"])
def test_stop_words(text):
    assert pipeline.is_stop(text)


def test_stop_words_are_not_other_commands():
    for text in ("stop the music", "cancel my 4 pm meeting", "bass boost", "open stop watch"):
        assert not pipeline.is_stop(text)


class SlowPipe:
    """_process with a fake transcriber, on a real event loop."""

    def __init__(self, monkeypatch, texts):
        monkeypatch.setattr(pipeline, "Speaker", FakeSpeaker)
        monkeypatch.setattr(pipeline.bus, "loop", None)
        it = iter(texts)

        async def transcribe(audio):
            return next(it), "fake"

        monkeypatch.setattr(pipeline, "transcribe", transcribe)
        self.ended = []

        async def handle(text, source):
            try:
                await asyncio.sleep(0.2)
                self.ended.append(("done", text))
                return "ok"
            except asyncio.CancelledError:
                self.ended.append(("cancelled", text))
                raise

        self.v = VoicePipeline(asyncio.get_running_loop(), handle)
        self.v._busy = True

    def go(self, wake=None):
        return asyncio.create_task(self.v._process(LOUD, "voice", wake))


def test_a_clear_new_request_replaces_the_one_in_progress(monkeypatch):
    async def run():
        p = SlowPipe(monkeypatch, ["Buddy, write a poem", "Hey Buddy, open Chrome"])
        a = p.go("BUDDY")
        await asyncio.sleep(0.05)
        b = p.go("HEY_BUDDY")
        await asyncio.gather(a, b)
        assert [e[0] for e in p.ended] == ["cancelled", "done"]
        assert p.v._busy is False and p.v._task is None

    asyncio.run(run())


def test_background_talk_does_not_end_the_request_in_progress(monkeypatch):
    async def run():
        p = SlowPipe(monkeypatch, ["Buddy, write a poem", "I'm sorry I'm sorry"])
        a = p.go("BUDDY")
        await asyncio.sleep(0.05)
        await p.go("BUDDY")
        assert p.v._busy and p.v.state == "thinking"
        await a
        assert [e[0] for e in p.ended] == ["done"] and p.v._busy is False

    asyncio.run(run())


def test_saying_stop_only_stops(monkeypatch):
    async def run():
        p = SlowPipe(monkeypatch, ["Buddy, write a poem", "Hey Buddy, stop."])
        a = p.go("BUDDY")
        await asyncio.sleep(0.05)
        await p.go("BUDDY")
        await a
        assert [e[0] for e in p.ended] == ["cancelled"] and p.v.state == "idle" and not p.v._busy

    asyncio.run(run())


def test_router_stop_ends_requests_and_says_so(monkeypatch):
    from buddy import db
    from buddy.router import router as rmod

    async def run():
        r = rmod.Router()

        async def slow(text, conv, source):
            await asyncio.sleep(5)

        r._route = slow
        events = []

        async def emit(name, payload=None):
            events.append(name)

        monkeypatch.setattr(rmod.bus, "emit", emit)
        t = asyncio.create_task(r.handle("buddy write a long poem", source="notch"))
        await asyncio.sleep(0.05)
        assert r.stop_all() == 1
        assert r.stop_all() == 0  # a second press leaves the ending one alone
        with pytest.raises(asyncio.CancelledError):
            await t
        assert "assistant.stopped" in events and r.busy == 0 and not r.tasks
        assert db.msg_recent(r.conversation_id, 2)[-1]["content"] == rmod.STOPPED_REPLY

    asyncio.run(run())


def test_level_brings_quiet_speech_up_and_leaves_normal_speech_alone():
    from buddy.voice.level import Leveller

    rng = np.random.default_rng(0)
    room = lambda n: (rng.normal(0, 1e-3, (n, BLOCK))).astype(np.float32)
    lv = Leveller()
    for b in room(200):
        out = lv(b)
    assert float(np.sqrt(np.mean(out * out))) < 0.03  # noise is never raised to speech level
    quiet = np.sin(np.arange(BLOCK) / 5).astype(np.float32) * 0.015
    for _ in range(40):
        out = lv(quiet)
    assert 0.1 < float(np.abs(out).max()) <= 0.3
    loud = np.sin(np.arange(BLOCK) / 5).astype(np.float32) * 0.9
    assert np.abs(lv(loud)).max() <= 1.0
    lv2 = Leveller()
    for _ in range(50):
        out = lv2(loud)
    assert np.allclose(out, loud)


class EchoVad(FakeVad):
    """Like a real VAD: after loud audio it goes on saying "speech" for a while (its hangover, plus a
    speaker's echo), until it is reset."""

    HANG = int(0.45 * RATE / BLOCK)

    def __init__(self):
        super().__init__()
        self.since = 10 ** 6

    def reset(self):
        super().reset()
        self.since = 10 ** 6

    def accept_waveform(self, block):
        super().accept_waveform(block)
        self.since = 0 if self.last > 0.05 else self.since + 1

    def is_speech_detected(self):
        return self.since <= self.HANG


def test_the_chime_in_the_microphone_is_not_the_command(vp):
    # The listen chime plays into the open microphone, then the user pauses before speaking. The chime
    # (and the VAD's hangover after it) must not count as speech, or the pause ends the recording early.
    vp.vad = EchoVad()
    feed(vp, QUIET, 0.2)
    vp.listen_toggle()
    feed(vp, LOUD, 0.22)  # the chime, heard by the microphone
    feed(vp, QUIET, 1.4)  # a normal pause before the command
    assert vp.state == "listening" and vp.submitted == []
    feed(vp, LOUD, 1.0)  # the command
    feed(vp, QUIET, 1.5)
    assert len(vp.submitted) == 1
    audio = vp.submitted[0][0]
    assert len(audio) > 2.5 * RATE  # the command is in it


def _early_done(result=None, error=None):
    import concurrent.futures

    early = pipeline._EarlyText()
    early.future = concurrent.futures.Future()
    if error is not None:
        early.future.set_exception(error)
    else:
        early.future.set_result(result)
    return early


@pytest.mark.parametrize("early,reads", [
    # The early read heard nothing (noise, or words thrown away): the final read used to read it all again, Groq
    # and all, which logged everything twice for one utterance (live log, 1 Dec 2026).
    (lambda: _early_done(("", "local")), 0),
    (lambda: _early_done(("", "gate")), 0),
    (lambda: _early_done(("Open Chrome", "local")), 0),
    (lambda: _early_done(error=RuntimeError("cuda")), 1),  # a failed early read is read again
    (lambda: None, 1),
])
def test_the_early_read_is_not_read_again(monkeypatch, early, reads):
    async def run():
        p = SlowPipe(monkeypatch, ["Open Chrome"])
        p.v._busy = False
        done = []

        async def transcribe(audio):
            done.append(1)
            return "Open Chrome", "fake"

        monkeypatch.setattr(pipeline, "transcribe", transcribe)
        await p.v._process(LOUD, "voice", None, early())
        return len(done)

    assert asyncio.run(run()) == reads
