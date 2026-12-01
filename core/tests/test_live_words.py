"""Live words: what has been said so far is read while a command is recorded and sent as voice.partial.

No GPU, model or microphone: the Whisper model and the speech gate are fakes, and the voice thread is fed fake
audio blocks (the rig from test_voice_listen.py)."""

import threading
import time
import types

import numpy as np
import pytest

from buddy import db
from buddy.voice import gate, pipeline, stt
from buddy.voice.pipeline import BLOCK, RATE, _LiveWords

from test_voice_listen import LOUD, QUIET, feed, vp  # noqa: F401  (vp is a fixture)


# ---------- stt.read_partial

class FakeModel:
    """A Whisper model 'on the GPU' that writes the given words."""

    def __init__(self, text="Hey Buddy, open YouTube", logprob=-0.3, device="cuda"):
        self.model = types.SimpleNamespace(device=device)
        self.text, self.logprob, self.calls = text, logprob, []

    def transcribe(self, audio, **kw):
        self.calls.append(kw)
        seg = types.SimpleNamespace(text=self.text, avg_logprob=self.logprob, compression_ratio=1.2, no_speech_prob=0.01)
        return [seg], types.SimpleNamespace(language="en", language_probability=1.0)


@pytest.fixture
def model(monkeypatch):
    m = FakeModel()
    monkeypatch.setattr(stt, "_models", {stt._model_name(False): m})
    monkeypatch.setattr(gate, "has_speech", lambda samples: True)
    db.set_setting("voice.live_words", True)
    db.set_setting("voice.translate_to_english", False)
    db.set_setting("voice.language", "hinglish")
    return m


SPEECH = np.full(RATE, 0.2, np.float32)


def test_partial_reads_the_words_so_far_quickly(model):
    assert stt.read_partial(SPEECH) == "Hey Buddy, open YouTube"
    kw = model.calls[0]
    assert kw["beam_size"] == 1 and kw["without_timestamps"] and kw["language"] == "en"
    assert "Spotify kholo" in kw["initial_prompt"]  # the same Hinglish prompt as the final read


def test_no_partial_without_speech(model, monkeypatch):
    monkeypatch.setattr(gate, "has_speech", lambda samples: False)
    assert stt.read_partial(SPEECH) == ""
    assert model.calls == []  # the model isn't even asked
    assert stt.read_partial(np.zeros(0, np.float32)) == ""


def test_no_partial_while_the_final_read_has_the_gpu(model):
    with stt._local_lock:
        assert stt.read_partial(SPEECH) == ""
    assert model.calls == []


def test_no_partial_on_the_cpu_or_without_a_loaded_model(model, monkeypatch):
    monkeypatch.setattr(stt, "_models", {stt._model_name(False): FakeModel(device="cpu")})
    assert stt.read_partial(SPEECH) == ""
    monkeypatch.setattr(stt, "_models", {})
    started = []
    monkeypatch.setattr(stt, "warm_local", lambda: started.append(1))
    monkeypatch.setattr(stt, "_warm_tried", False)
    assert stt.read_partial(SPEECH) == ""  # not loaded, and not asked to load it
    time.sleep(0.05)
    assert started == []
    assert stt.read_partial(SPEECH, warm=True) == ""
    assert stt.read_partial(SPEECH, warm=True) == ""
    time.sleep(0.1)
    assert started == [1]  # the live loop loads it once, in the background


def test_no_partial_when_switched_off_or_translating(model):
    db.set_setting("voice.live_words", False)
    assert stt.read_partial(SPEECH) == ""
    db.set_setting("voice.live_words", True)
    db.set_setting("voice.translate_to_english", True)
    assert stt.read_partial(SPEECH) == ""
    assert model.calls == []


def test_unsure_words_and_the_prompt_come_back_are_not_shown(model):
    model.text, model.logprob = "So, let's go.", -1.4
    assert stt.read_partial(SPEECH) == ""
    model.text, model.logprob = "Awaaz kam karo. Chrome band kar do. YouTube pe yeh gaana chalao.", -0.3
    assert stt.read_partial(SPEECH) == ""  # the prompt's own sentences
    model.text, model.logprob = "Thank you.", -0.2
    assert stt.read_partial(SPEECH) == ""


# ---------- _LiveWords: one read at a time, never after the final words

@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(pipeline.bus, "emit_threadsafe", lambda kind, payload=None: out.append((kind, payload)))
    return out


def wait_for(cond, seconds=2.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.005)
    return False


def blocks(n=4):
    return [np.full(BLOCK, 0.2, np.float32)] * n


def test_words_are_sent_once_each(monkeypatch, sent):
    texts = iter(["Hey Buddy", "Hey Buddy", "Hey Buddy, open"])
    monkeypatch.setattr(pipeline, "read_partial", lambda audio, warm=False: next(texts))
    w = _LiveWords()
    w.start()
    for t in (0.0, 0.7, 1.4):
        w.offer(blocks(), t)
        assert wait_for(lambda: w.reads >= round(t / 0.7) + 1)
    assert [p["text"] for k, p in sent] == ["Hey Buddy", "Hey Buddy, open"]
    assert all(k == "voice.partial" for k, _ in sent)


def test_reads_are_spaced_out(monkeypatch, sent):
    calls = []
    monkeypatch.setattr(pipeline, "read_partial", lambda audio, warm=False: calls.append(len(audio)) or "x")
    w = _LiveWords()
    w.start()
    w.offer(blocks(), 1.0)
    assert wait_for(lambda: w.reads == 1)
    w.offer(blocks(), 1.3)  # too soon
    time.sleep(0.05)
    assert w.reads == 1
    w.offer(blocks(), 1.0 + pipeline.LIVE_EVERY_S)
    assert wait_for(lambda: w.reads == 2)


def test_a_read_that_ends_after_the_recording_is_not_shown(monkeypatch, sent):
    go = threading.Event()

    def slow(audio, warm=False):
        go.wait(2)
        return "Hey Buddy, open YouTube"

    monkeypatch.setattr(pipeline, "read_partial", slow)
    w = _LiveWords()
    w.start()
    w.offer(blocks(), 1.0)
    time.sleep(0.05)
    w.stop()  # the recording was sent: the final words take over
    go.set()
    assert wait_for(lambda: w.reads == 1)
    time.sleep(0.05)
    assert sent == []


def test_a_failed_read_is_skipped(monkeypatch, sent):
    def broken(audio, warm=False):
        raise RuntimeError("cuda died")

    monkeypatch.setattr(pipeline, "read_partial", broken)
    w = _LiveWords()
    w.start()
    w.offer(blocks(), 1.0)
    time.sleep(0.1)
    assert sent == []
    monkeypatch.setattr(pipeline, "read_partial", lambda audio, warm=False: "still works")
    w.offer(blocks(), 2.0)
    assert wait_for(lambda: sent == [("voice.partial", {"text": "still works"})])


# ---------- in the voice loop

@pytest.fixture
def reads(monkeypatch):
    out = []

    def fake(audio, warm=False):
        out.append(len(audio) / RATE)
        return f"words {len(out)}"

    monkeypatch.setattr(pipeline, "read_partial", fake)
    return out


def test_live_reads_while_talking_after_the_wake_word(vp, reads):  # noqa: F811
    feed(vp, QUIET, 0.3)
    vp.wake.fire_next = True
    feed(vp, QUIET, 0.1)
    assert vp.state == "listening"
    for i in range(3):
        feed(vp, LOUD, 0.7)
        assert wait_for(lambda: len(reads) >= i + 1)
    assert reads == sorted(reads) and len(set(reads)) == len(reads)  # each read has more of the command
    n = len(reads)
    feed(vp, QUIET, 1.5)  # the pause ends it
    assert len(vp.submitted) == 1
    time.sleep(0.05)
    assert len(reads) == n  # nothing is read in the pause, or after


def test_no_live_reads_before_speech_or_without_a_recording(vp, reads):  # noqa: F811
    feed(vp, LOUD, 1.5)  # talk, but no wake word: nothing is recorded
    feed(vp, QUIET, 0.3)
    vp.wake.fire_next = True
    feed(vp, QUIET, 1.5)  # woken, but nothing said yet
    time.sleep(0.05)
    assert reads == []


def test_live_reads_while_push_to_talk(vp, reads):  # noqa: F811
    vp.push_to_talk(True)
    for i in range(2):
        feed(vp, LOUD, 0.7)
        assert wait_for(lambda: len(reads) >= i + 1)
    vp.push_to_talk(False)
    feed(vp, QUIET, 0.1)
    assert vp.submitted and vp.submitted[0][1] == "ptt"


# ---------- review fixes (round 1): live words never hold up the read that ends the command

def test_no_live_reads_while_push_to_talk_is_held_in_silence(vp, reads):  # noqa: F811
    vp.push_to_talk(True)
    feed(vp, QUIET, 1.5)  # the key is held, nothing said (yet): no live read to be running when it comes up
    time.sleep(0.05)
    assert reads == []
    feed(vp, LOUD, 0.7)
    assert wait_for(lambda: len(reads) >= 1)  # and once something is said, they are read
    vp.push_to_talk(False)
    feed(vp, QUIET, 0.1)


def test_a_live_read_never_goes_ahead_of_a_final_read_waiting_for_the_gpu(model):
    import sys

    stt._local_lock.acquire()  # a live read has the model
    t = threading.Thread(target=stt._local, args=(SPEECH,), daemon=True)  # the final read waits for it
    t.start()
    assert wait_for(lambda: stt._final_waiting == 1)
    old = sys.getswitchinterval()
    sys.setswitchinterval(1.0)  # nothing else runs until this thread waits: the next live read comes first
    try:
        stt._local_lock.release()
        assert stt.read_partial(SPEECH) == ""
    finally:
        sys.setswitchinterval(old)
    t.join(2)
    assert len(model.calls) == 1 and model.calls[0]["beam_size"] == 3  # only the final read was made


def test_a_queued_live_read_is_dropped_when_the_early_read_starts(monkeypatch, sent):
    go = threading.Event()
    calls = []

    def slow(audio, warm=False):
        calls.append(len(audio))
        go.wait(2)
        return "x"

    monkeypatch.setattr(pipeline, "read_partial", slow)
    w = _LiveWords()
    w.start()
    w.offer(blocks(), 1.0)
    assert wait_for(lambda: calls)
    w.offer(blocks(8), 1.0 + pipeline.LIVE_EVERY_S)  # waits behind the running one
    w.drop_pending()  # the pause began: the early read reads it all
    go.set()
    time.sleep(0.1)
    assert len(calls) == 1
