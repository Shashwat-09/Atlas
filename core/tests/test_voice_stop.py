"""Stop, interruptions and answers that cross each other, and that nothing can leave Buddy deaf.

The voice thread is driven with fake audio, a fake spotter and a fake transcriber on a real event loop.
"""

import asyncio
import json
import random
import threading
import time

import numpy as np
import pytest

from buddy import confirm, db
from buddy.router import llm
from buddy.router import router as rmod
from buddy.tools import registry, shell
from buddy.voice import pipeline
from buddy.voice.pipeline import BLOCK, RATE, VoicePipeline
from test_voice_listen import LOUD, QUIET, FakeSpeaker, FakeVad, FakeWake, feed


class TalkingSpeaker(FakeSpeaker):
    """Speaks for a moment, and says so, as the real one does (on its own thread)."""

    def __init__(self, on_state=None):
        super().__init__()
        self.on_state, self.said, self.speaking, self.text = on_state, [], False, ""
        self.lasts = 0.03
        self.threads: list[threading.Thread] = []

    def say(self, text):
        self.said.append(text)
        t = threading.Thread(target=self._speak, args=(text,), daemon=True)
        self.threads.append(t)
        t.start()

    def _speak(self, text):
        self.speaking, self.text = True, text
        self.on_state(True)
        time.sleep(self.lasts)
        self.speaking = False
        self.on_state(False)

    def stop(self):
        super().stop()
        self.speaking = False


class Rig:
    """A voice pipeline with its threads, and the words the next recordings will turn out to be."""

    def __init__(self, monkeypatch, handle, speaker=TalkingSpeaker):
        monkeypatch.setattr(pipeline.bus, "loop", None)
        monkeypatch.setattr(pipeline, "Speaker", speaker)
        monkeypatch.setattr(pipeline.earcon, "play", lambda kind="listen": None)
        monkeypatch.setattr(pipeline, "_EarlyText", NoEarly)
        monkeypatch.setattr(pipeline, "transcribe", self.transcribe)
        self.texts: list[str] = []
        self.stt_takes = 0.01
        self.loop = asyncio.new_event_loop()
        self.loop_thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.loop_thread.start()
        self.v = VoicePipeline(self.loop, handle)
        self.v.wake, self.v.vad = FakeWake(), FakeVad()
        self.v.running = True
        self.v._set_state("idle")
        self.thread = threading.Thread(target=self.v._worker, daemon=True)
        self.thread.start()

    async def transcribe(self, audio):
        await asyncio.sleep(self.stt_takes)
        return (self.texts.pop(0) if self.texts else ""), "fake"

    def wake(self):
        self.v.wake.fire_next = True
        feed(self.v, QUIET, 0.1)

    def say(self, *texts):
        """Wake word, a command, and the pause that ends it."""
        self.texts += texts
        self.wake()
        feed(self.v, QUIET, 0.6)
        feed(self.v, LOUD, 0.5)
        feed(self.v, QUIET, 1.2)

    def on_loop(self, fn, *a):
        done = threading.Event()
        out = []

        def run():
            out.append(fn(*a))
            done.set()

        self.loop.call_soon_threadsafe(run)
        assert done.wait(3)
        return out[0]

    def press_stop(self):
        """What the Stop button does (api.py)."""
        def run():
            self.v.stop_everything()
            rmod.router.stop_all(self.v.requests)
        self.on_loop(run)

    def wait(self, what, seconds=3.0):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if what():
                return True
            time.sleep(0.005)
        return False

    def close(self):
        self.v.running = False
        self.v.q.put(None)
        self.thread.join(2)
        self.loop.call_soon_threadsafe(lambda: [t.cancel() for t in asyncio.all_tasks()])
        self.loop.call_soon_threadsafe(self.loop.call_later, 0.02, self.loop.stop)
        self.loop_thread.join(2)
        self.loop.close()
        for t in getattr(self.v.speaker, "threads", []):
            t.join(1)


class NoEarly:
    """The transcript of the whole recording only, so each recording takes one text."""

    future = None
    complete = False

    async def read(self, audio):
        raise asyncio.CancelledError

    def __init__(self):
        pass


@pytest.fixture
def rig(monkeypatch):
    made = []
    monkeypatch.setattr(VoicePipeline, "_start_early", lambda self, rec: NoEarly())

    def make(handle, speaker=TalkingSpeaker):
        made.append(Rig(monkeypatch, handle, speaker))
        return made[-1]

    db.set_setting("voice.speak_replies", True)
    db.set_setting("voice.follow_up_seconds", 8)
    yield make
    for r in made:
        r.close()


def slowly(seconds, log=None, answer="THE ANSWER"):
    async def handle(text, source):
        try:
            await asyncio.sleep(seconds)
            if log is not None:
                log.append(("done", text))
            return answer
        except asyncio.CancelledError:
            if log is not None:
                log.append(("cancelled", text))
            raise
    return handle


# ---------- 6: an answer that came while a false wake was heard

def test_an_answer_held_by_a_false_wake_is_spoken(rig):
    r = rig(slowly(0.3))
    r.say("Buddy, what is x")
    r.wake()
    assert r.v.state == "listening"
    time.sleep(0.5)  # the answer comes while the false wake is being recorded
    assert r.v.speaker.said == []
    feed(r.v, QUIET, 7)  # nobody says anything
    assert r.wait(lambda: r.v.speaker.said == ["THE ANSWER"])


def test_an_answer_held_by_background_talk_is_spoken(rig):
    r = rig(slowly(0.2))
    r.say("Buddy, what is x")
    r.stt_takes = 0.6
    r.say("random tv chatter here")
    assert r.wait(lambda: r.v.speaker.said == ["THE ANSWER"])


def test_a_held_answer_is_dropped_for_a_real_request(rig):
    r = rig(slowly(0.2))
    r.say("Buddy, what is x")
    r.stt_takes = 0.5
    r.say("Buddy, open Chrome")
    assert r.wait(lambda: len(r.v.speaker.said) == 1)
    time.sleep(0.2)
    assert r.v.speaker.said == ["THE ANSWER"]  # the second one only


def test_stop_drops_a_held_answer(rig):
    r = rig(slowly(0.2))
    r.say("Buddy, what is x")
    r.wake()
    time.sleep(0.4)
    r.press_stop()
    feed(r.v, QUIET, 7)
    assert r.v.speaker.said == [] and r.v.state == "idle"


# ---------- 8: the follow-up window

def test_the_next_followup_window_is_not_cut_short(rig):
    r = rig(slowly(0))
    r.v._set_state("followup")
    feed(r.v, QUIET, 1.0)
    r.press_stop()
    feed(r.v, QUIET, 30)
    r.say("Hey Buddy.")
    assert r.wait(lambda: r.v.state == "followup")
    feed(r.v, QUIET, 3)
    assert r.v.state == "followup"
    feed(r.v, QUIET, 4)
    assert r.v.state == "idle"


def test_hey_buddy_over_a_request_waits_for_the_command(rig):
    """The replaced request ends after the window opened, and must not close it."""
    ran = []

    async def handle(text, source):
        ran.append(text)
        if "what is" in text:
            await asyncio.sleep(1)
        return ""

    r = rig(handle)
    for _ in range(3):
        ran.clear()
        r.say("Buddy, what is x")
        assert r.wait(lambda: ran == ["Buddy, what is x"])
        r.say("Hey Buddy.")
        assert r.wait(lambda: not r.v.requests and not r.v._busy)
        assert r.v.state == "followup"
        feed(r.v, QUIET, 0.8)
        r.texts.append("open chrome")
        feed(r.v, LOUD, 0.5)
        feed(r.v, QUIET, 1.2)
        assert r.wait(lambda: ran[-1] == "open chrome")
        assert r.wait(lambda: r.v.state == "followup" and not r.v._busy)
        feed(r.v, QUIET, 7)
        assert r.v.state == "followup"  # the 6 s of the command window don't stay for the next one
        feed(r.v, QUIET, 2)
        assert r.v.state == "idle"


def test_a_replaced_request_that_ends_late_leaves_the_window_open(rig):
    async def handle(text, source):
        if "slow" in text:
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                await asyncio.sleep(0.4)  # a command being killed
                raise
        return ""  # nothing to say

    r = rig(handle)
    r.say("Buddy, slow thing")
    r.say("Buddy, thanks")
    assert r.wait(lambda: r.v.state == "followup")
    assert r.wait(lambda: not r.v.requests)
    assert r.v.state == "followup"


def test_a_stopped_request_that_answers_anyway_is_not_spoken(rig):
    async def handle(text, source):
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            return "TOO LATE"

    r = rig(handle)
    r.say("Buddy, what is x")
    r.press_stop()
    assert r.wait(lambda: not r.v.requests)
    assert r.v.speaker.said == [] and r.v.state == "idle"


@pytest.mark.parametrize("leave", ["stop", "mute"])
def test_an_abandoned_command_window_is_forgotten(rig, leave):
    r = rig(slowly(0, answer=""))
    r.texts.append("Hey Buddy.")
    r.wake()
    feed(r.v, QUIET, 0.6)
    feed(r.v, LOUD, 0.5)
    feed(r.v, QUIET, 1.2)
    assert r.wait(lambda: r.v.state == "followup")
    r.press_stop() if leave == "stop" else r.v.set_muted(True)
    assert r.v._command_window == 0
    r.v.set_muted(False)
    r.say("Buddy, thanks")
    assert r.wait(lambda: r.v.state == "followup" and not r.v._busy)
    feed(r.v, QUIET, 7)
    assert r.v.state == "followup"


# ---------- 13: which requests Stop ends, and the state shown

def test_spoken_stop_ends_every_request(rig):
    log = []
    r = rig(slowly(3, log))
    r.say("Buddy, what is one")
    r.stt_takes = 0.8
    r.texts += ["random tv chatter here", "Buddy stop"]
    r.say()
    r.say()
    assert r.wait(lambda: log == [("cancelled", "Buddy, what is one")])
    assert r.wait(lambda: r.v.state == "idle" and not r.v._busy and not r.v.requests)


def test_spoken_stop_ends_a_typed_request(rig, monkeypatch):
    ended = []

    async def typed():
        rmod.router.tasks.add(asyncio.current_task())
        try:
            await asyncio.sleep(5)
        except asyncio.CancelledError:
            ended.append("typed")
            raise
        finally:
            rmod.router.tasks.discard(asyncio.current_task())

    said = []

    async def handle(text, source):
        said.append(text)
        return ""

    r = rig(handle)
    asyncio.run_coroutine_threadsafe(typed(), r.loop)
    time.sleep(0.05)
    r.say("Hey Buddy, stop")
    assert r.wait(lambda: ended == ["typed"]) and said == []


def test_a_stop_before_the_request_begins_is_honoured(rig):
    ran = []

    async def handle(text, source):
        ran.append(text)

    r = rig(handle)
    hold, first = threading.Event(), []
    r.loop.call_soon_threadsafe(hold.wait)  # the event loop is busy; Stop is queued before the recording ends
    r.loop.call_soon_threadsafe(lambda: first.append(r.v.stop_everything()))
    r.say("Buddy, delete my notes")
    assert r.v._busy
    hold.set()
    assert r.wait(lambda: first == [True] and not r.v._busy)
    time.sleep(0.1)
    assert ran == [] and r.v.state == "idle"
    r.texts.clear()
    r.say("Buddy, open Chrome")  # and the next one works
    assert r.wait(lambda: ran == ["Buddy, open Chrome"])


def test_a_false_wake_gives_the_state_back(rig):
    r = rig(slowly(2))
    r.say("Buddy, what is x")
    r.wake()
    feed(r.v, QUIET, 7)
    assert r.v.state == "thinking" and r.v._busy
    r.v.listen_toggle()  # refused while a request runs
    feed(r.v, QUIET, 0.1)
    assert r.v.state == "thinking"


def test_stop_and_the_end_of_a_request_leave_muted_alone(rig):
    r = rig(slowly(0.2))
    r.say("Buddy, what is x")
    r.v.set_muted(True)
    r.press_stop()
    assert r.wait(lambda: not r.v.requests)
    assert r.v.state == "muted"
    r.v.set_muted(False)
    assert r.v.state == "idle"
    r.say("Buddy, what is y")
    r.v.set_muted(True)
    assert r.wait(lambda: not r.v.requests)
    time.sleep(0.1)
    assert r.v.state == "muted"  # nor does speaking the answer


def test_muting_drops_the_recording(rig):
    got = []

    async def handle(text, source):
        got.append(text)

    r = rig(handle)
    r.wake()
    feed(r.v, LOUD, 1)
    r.v.set_muted(True)
    r.v.set_muted(False)
    feed(r.v, QUIET, 2)
    assert r.v.state == "idle" and got == []


def test_a_lost_key_up_ends_by_itself(rig, monkeypatch):
    monkeypatch.setattr(pipeline, "PTT_MAX_S", 1.0)
    got = []

    async def handle(text, source):
        got.append((text, source))

    r = rig(handle)
    r.texts.append("what time is it")
    r.v.push_to_talk(True)
    feed(r.v, LOUD, 1.5)
    assert r.wait(lambda: got == [("what time is it", "ptt")]) and not r.v.ptt


def test_an_answer_with_nothing_to_speak_does_not_stay_thinking(rig):
    class Mute(FakeSpeaker):  # as when the reply is only code: say() speaks nothing
        speaking = False

    r = rig(slowly(0), Mute)
    r.say("Buddy, what is x")
    assert r.wait(lambda: not r.v._busy)
    feed(r.v, QUIET, 2)
    assert r.v.state in ("followup", "idle")


def test_a_stop_for_the_phone_ends_its_transcription(monkeypatch):
    from buddy import api

    started = asyncio.Event()

    async def slow(samples):
        started.set()
        await asyncio.sleep(5)
        return "delete my notes", "fake"

    handled = []

    async def handle(text, source="voice"):
        handled.append(text)

    class Upload:
        async def read(self):
            return b""

    monkeypatch.setattr(api, "_auth", lambda token: None)
    monkeypatch.setattr(api, "decode_audio", lambda raw: np.zeros(10, np.float32))
    monkeypatch.setattr("buddy.voice.stt.transcribe", slow)
    monkeypatch.setitem(api.STATE, "voice", None)
    monkeypatch.setattr(api.router, "handle", handle)

    async def run():
        t = asyncio.create_task(api.api_voice(Upload(), "x"))
        await asyncio.wait_for(started.wait(), 2)
        out = await api._handle_client_msg(None, {"type": "assistant.stop"}, "phone")
        assert out == {"ok": True}
        assert await asyncio.wait_for(t, 2) == {"reply": "Stopped."}

    asyncio.run(run())
    assert handled == [] and not api.router.tasks


# ---------- 5: the command a stopped request was running

def test_stopping_one_request_kills_only_its_command(monkeypatch):
    async def allow(*a, **k):
        return "allow"

    events = []

    async def emit(name, payload=None):
        events.append((name, payload))

    killed = []
    monkeypatch.setattr(confirm, "ask", allow)
    monkeypatch.setattr(registry.bus, "emit", emit)
    real = shell._kill
    monkeypatch.setattr(shell, "_kill", lambda p: (killed.append(p.pid), real(p)))

    async def one():
        return await registry.run_tool("run_command", {"command": "Start-Sleep 20"}, "voice+model")

    async def run():
        r = rmod.Router()
        a = asyncio.create_task(one())
        for _ in range(100):
            await asyncio.sleep(0.05)
            if len(shell._running) == 1:
                break
        first = next(iter(shell._running))
        b = asyncio.create_task(one())
        for _ in range(100):
            await asyncio.sleep(0.05)
            if len(shell._running) == 2:
                break
        assert r.stop(a) is True
        assert r.stop(a) is False  # already ending
        with pytest.raises(asyncio.CancelledError):
            await a
        for _ in range(100):
            await asyncio.sleep(0.05)
            if first not in shell._running:
                break
        assert killed == [first.pid] and len(shell._running) == 1 and not b.done()
        assert ("action.done", {"tool": "run_command", "ok": False, "result": "stopped"}) in events
        last = db.action_recent(1)[0]
        assert (last["tool"], last["result"], last["ok"]) == ("run_command", "stopped", 0)
        r.stop(b)
        await asyncio.gather(b, return_exceptions=True)
        for _ in range(100):
            await asyncio.sleep(0.05)
            if not shell._running:
                break
        assert not shell._running

    asyncio.run(run())


def test_a_stop_before_the_command_starts_still_ends_it():
    call = registry.ToolCall()
    call.stop()
    ended = []
    call.on_stop(lambda: ended.append(1))
    assert ended == [1]


def test_replacing_a_request_stops_its_tool(rig, monkeypatch):
    """Through the pipeline and the router: the tool of the replaced request is logged as stopped."""
    ran = []

    async def wait_tool():
        ran.append("started")
        await asyncio.sleep(5)

    monkeypatch.setitem(registry.TOOLS, "wait_tool", registry.Tool("wait_tool", "", wait_tool))

    async def handle(text, source):
        if "one" in text:
            return await registry.run_tool("wait_tool", {}, "voice")
        ran.append("second")

    r = rig(handle)
    r.say("Buddy, do one")
    assert r.wait(lambda: ran == ["started"])
    r.say("Buddy, open Chrome")
    assert r.wait(lambda: ran == ["started", "second"])
    assert any(a["tool"] == "wait_tool" and a["result"] == "stopped" for a in db.action_recent(5))


def test_stop_in_the_first_moments_of_a_request(monkeypatch):
    r = rmod.Router()
    reached = []

    async def note(text):
        await asyncio.sleep(1)

    async def route(*a):
        reached.append(a)
        return "x", "local"

    r._note_correction, r._route = note, route

    async def run():
        t = asyncio.create_task(r.handle("what is the capital of france", source="notch"))
        await asyncio.sleep(0.02)
        assert r.stop_all() == 1
        with pytest.raises(asyncio.CancelledError):
            await t
        assert not r.tasks and r.busy == 0

    asyncio.run(run())
    assert reached == []


# ---------- nothing may leave Buddy deaf

@pytest.mark.parametrize("seed", range(6))
def test_whatever_happens_the_next_command_is_heard(rig, monkeypatch, seed):
    rng = random.Random(seed)
    handled = []

    async def handle(text, source):
        handled.append(text)
        what = rng.random()
        await asyncio.sleep(rng.choice([0, 0.002, 0.02]))
        if what < 0.15:
            raise RuntimeError("the answer failed")
        return rng.choice(["", "an answer", "I'm Buddy."])

    class Speaker(TalkingSpeaker):
        def __init__(self, on_state=None):
            super().__init__(on_state)
            self.lasts = 0.01

        def say(self, text):
            if rng.random() < 0.15:
                return  # nothing speakable, or the speaker failed
            super().say(text)

    r = rig(handle, Speaker)
    v = r.v
    wrong = []
    real_set = v._set_state

    def watched(s, force=False):
        if v.muted and s not in ("muted", "off"):
            wrong.append(s)
        real_set(s, force)

    v._set_state = watched
    crash = [False]
    accept = v.wake.accept

    def sometimes(block):
        if crash[0]:
            crash[0] = False
            raise RuntimeError("the spotter failed")
        return accept(block)

    v.wake.accept = sometimes
    words = ["Buddy, open Chrome", "Hey Buddy", "Buddy, stop", "tv chatter", "", "ruk ja", "what time is it", "x"]

    async def transcribe(audio):
        await asyncio.sleep(rng.choice([0, 0.002, 0.015]))
        if rng.random() < 0.1:
            raise RuntimeError("speech to text failed")
        return rng.choice(words), "fake"

    monkeypatch.setattr(pipeline, "transcribe", transcribe)

    def push(block, seconds):
        for _ in range(int(seconds * RATE / BLOCK)):
            try:
                v.q.put(block, timeout=1)
            except Exception:
                wrong.append("the voice thread is stuck")
                return

    def wake():
        v.wake.fire_next = True

    ops = [wake, wake, wake, lambda: push(LOUD, rng.uniform(0.1, 2)), lambda: push(LOUD, 0.6),
           lambda: push(QUIET, rng.uniform(0.1, 7)), lambda: push(QUIET, 1.2), lambda: push(QUIET, 1.2),
           lambda: v.push_to_talk(True, rng.choice(["command", "command"])), lambda: v.push_to_talk(False),
           v.listen_toggle, v.listen_toggle, r.press_stop, lambda: v.set_muted(True), lambda: v.set_muted(False),
           lambda: time.sleep(0.01), lambda: v.speaker.say("Time's up"), lambda: v.speaker.stop(),
           lambda: crash.__setitem__(0, True)]
    end = time.monotonic() + 0.25
    while time.monotonic() < end:
        rng.choice(ops)()

    # Everything settles: keys up, not muted, nothing being said.
    v.push_to_talk(False)
    v.set_muted(False)
    crash[0] = False
    v.wake.fire_next = False
    time.sleep(0.05)
    push(QUIET, 8)
    assert r.wait(lambda: not v._busy and v.q.empty()), (v.state, v._waiting, v.requests)
    for _ in range(5):  # the microphone goes on sending the quiet room
        push(QUIET, 10)
        if r.wait(lambda: v.q.empty() and v.state == "idle", 0.3):
            break
    assert v.state == "idle", (v._busy, v._recording)
    monkeypatch.setattr(pipeline, "transcribe", r.transcribe)
    handled.clear()
    r.stt_takes = 0
    r.say("Buddy, are you there")
    assert r.wait(lambda: handled == ["Buddy, are you there"]), (v.state, handled)
    assert wrong == []
    assert r.thread.is_alive()
