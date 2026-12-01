"""Only my voice: the voiceprint (enrolment, storage, delete), the check, and where the voice loop uses it.

Embeddings are fakes (fixed unit vectors), except for the test marked needs_model, which runs the real speaker
model when it has been downloaded. No microphone, speakers or network."""

import asyncio
import threading
import time

import numpy as np
import pytest

from buddy import db, models
from buddy.voice import pipeline, speaker
from buddy.voice.pipeline import RATE, VoicePipeline

from test_voice_listen import LOUD, QUIET, FakeSpeaker, feed, vp  # noqa: F401  (vp is a fixture)

DIM = 192


def unit(seed, near=None, how_near=0.0):
    v = np.random.default_rng(seed).normal(size=DIM)
    if near is not None:
        v = how_near * near / np.linalg.norm(near) + (1 - how_near) * v / np.linalg.norm(v)
    return (v / np.linalg.norm(v)).astype(np.float32)


OWNER = unit(1)
STRANGER = unit(2)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    speaker.delete()
    monkeypatch.setattr(models, "speaker_ready", lambda: True)
    yield
    speaker.delete()


def fake_embed(monkeypatch, *results):
    """Each _embed call returns the next (embedding, seconds of speech, snr)."""
    it = iter(results)
    monkeypatch.setattr(speaker, "_embed", lambda samples, min_s: next(it))


def enrol(monkeypatch, n=5, snr=30.0):
    fake_embed(monkeypatch, *[(unit(10 + i, OWNER, 0.9), 2.5, snr) for i in range(n)])
    for _ in range(n):
        assert speaker.add_phrase(np.zeros(RATE, np.float32))["ok"]
    assert speaker.finish()["ok"]


# ---------- the voiceprint

def test_enrol_save_and_read_back(monkeypatch):
    assert speaker.status()["enrolled"] is False
    enrol(monkeypatch)
    st = speaker.status()
    assert st["enrolled"] and st["phrases"] == 5 and st["recorded"] == 0
    vp_ = speaker.stored()
    assert speaker.similarity(vp_["embedding"], OWNER) > 0.9 and vp_["snr"] == 30.0
    # Kept apart from the settings every client (the phone too) gets.
    assert not any("voiceprint" in k or "embedding" in str(v) for k, v in db.all_settings().items())


def test_enrol_needs_enough_phrases(monkeypatch):
    fake_embed(monkeypatch, *[(unit(10 + i, OWNER, 0.9), 2.5, 30.0) for i in range(4)])
    for _ in range(4):
        speaker.add_phrase(np.zeros(RATE, np.float32))
    assert "at least 5" in speaker.finish()["error"]
    assert not speaker.enrolled()


def test_a_phrase_with_too_little_speech_is_refused(monkeypatch):
    fake_embed(monkeypatch, (None, 0.4, 30.0))
    res = speaker.add_phrase(np.zeros(RATE, np.float32))
    assert "didn't hear enough" in res["error"] and speaker.status()["recorded"] == 0


def test_someone_else_in_the_middle_of_enrolment_is_refused(monkeypatch):
    fake_embed(monkeypatch, (unit(10, OWNER, 0.9), 2.5, 30.0), (STRANGER, 2.5, 30.0))
    assert speaker.add_phrase(np.zeros(RATE, np.float32))["ok"]
    assert "different voice" in speaker.add_phrase(np.zeros(RATE, np.float32))["error"]
    assert speaker.status()["recorded"] == 1


def test_no_more_than_the_most_phrases(monkeypatch):
    fake_embed(monkeypatch, *[(unit(10 + i, OWNER, 0.9), 2.5, 30.0) for i in range(speaker.ENROL_MAX + 1)])
    for _ in range(speaker.ENROL_MAX):
        assert speaker.add_phrase(np.zeros(RATE, np.float32))["ok"]
    assert "error" in speaker.add_phrase(np.zeros(RATE, np.float32))


def test_delete_forgets_it_and_turns_the_check_off(monkeypatch):
    enrol(monkeypatch)
    db.set_setting(speaker.SETTING, True)
    assert speaker.gate_on()
    speaker.delete()
    assert not speaker.enrolled() and not speaker.gate_on() and db.get_setting(speaker.SETTING) is False
    assert db.q("SELECT COUNT(*) AS n FROM voiceprint")[0]["n"] == 0


def test_a_voiceprint_from_another_model_is_not_used(monkeypatch):
    enrol(monkeypatch)
    monkeypatch.setattr(models, "SPEAKER_NAME", "some-other-model.onnx")
    speaker._cache.clear()
    assert not speaker.enrolled()


def test_the_switch_does_nothing_without_a_voiceprint():
    db.set_setting(speaker.SETTING, True)
    assert not speaker.gate_on()
    assert speaker.verify(np.zeros(RATE, np.float32)) == (True, None)


# ---------- the check

def test_owner_passes_and_others_are_turned_away(monkeypatch):
    enrol(monkeypatch)
    db.set_setting(speaker.SETTING, True)
    fake_embed(monkeypatch, (unit(50, OWNER, 0.8), 3.0, 25.0), (STRANGER, 3.0, 25.0))
    ok, score = speaker.verify(np.zeros(RATE, np.float32))
    assert ok and score > speaker.THRESHOLD
    ok, score = speaker.verify(np.zeros(RATE, np.float32))
    assert not ok and score < speaker.THRESHOLD


@pytest.mark.parametrize("secs, snr, why", [(0.6, 30.0, "too little speech"), (3.0, 4.0, "too noisy")])
def test_what_cant_be_judged_passes(monkeypatch, secs, snr, why):
    enrol(monkeypatch)
    vp_ = speaker.stored()
    ok, score, reason = speaker.judge(STRANGER if secs > 1 else None, secs, snr, vp_)
    assert ok and score is None and why in reason


def test_a_noisy_voiceprint_judges_noisy_rooms():
    vp_ = {"embedding": OWNER, "snr": 6.0}
    ok, score, _ = speaker.judge(STRANGER, 3.0, 5.0, vp_)  # as noisy as when it was made: judged
    assert not ok and score is not None
    ok, score, _ = speaker.judge(STRANGER, 3.0, 2.0, vp_)  # much noisier: not
    assert ok and score is None


def test_the_check_is_off_unless_switched_on(monkeypatch):
    enrol(monkeypatch)
    called = []
    monkeypatch.setattr(speaker, "_embed", lambda *a: called.append(1))
    assert speaker.verify(np.zeros(RATE, np.float32)) == (True, None)
    assert called == []


def test_a_broken_check_lets_it_through(monkeypatch):
    enrol(monkeypatch)
    db.set_setting(speaker.SETTING, True)

    def broken(*a):
        raise RuntimeError("onnx failed")

    monkeypatch.setattr(speaker, "_embed", broken)
    assert speaker.verify(np.zeros(RATE, np.float32)) == (True, None)


# ---------- the Settings messages

class FakeVoice:
    def __init__(self, state="idle", muted=False, audio=None, error=None):
        self.state, self.muted, self.audio, self.error, self.asked = state, muted, audio, error, []

    def capture(self, seconds):
        self.asked.append(seconds)
        if self.error:
            raise RuntimeError(self.error)
        return self.audio if self.audio is not None else np.zeros(int(seconds * RATE), np.float32)


@pytest.mark.parametrize("voice, says", [(None, "off"), (FakeVoice(state="off"), "off"), (FakeVoice(muted=True), "muted")])
def test_recording_needs_buddys_mic(voice, says):
    res = asyncio.run(speaker.command("voiceprint.record", {}, voice))
    assert says in res["error"]


def test_recording_a_phrase_through_buddys_own_stream(monkeypatch):
    fake_embed(monkeypatch, (unit(10, OWNER, 0.9), 2.5, 30.0))
    v = FakeVoice()
    res = asyncio.run(speaker.command("voiceprint.record", {"seconds": 99}, v))
    assert res["ok"] and res["status"]["recorded"] == 1
    assert v.asked == [speaker.RECORD_MAX_S]  # capped


def _model_events():
    """Runs a coroutine-making function and returns (its result, the voiceprint.model events sent)."""
    from buddy.bus import bus

    async def run(make, wait_done=True):
        got: list[dict] = []

        async def h(e):
            got.append(e["payload"])
        sid = bus.subscribe(h, {"voiceprint.model"})
        try:
            res = await make()
            for _ in range(500):
                if not wait_done or any(g.get("done") for g in got):
                    break
                await asyncio.sleep(0.01)
            return res, got
        finally:
            bus.unsubscribe(sid)
    return run


def test_the_model_is_downloaded_when_first_needed(monkeypatch):
    monkeypatch.setattr(models, "speaker_ready", lambda: False)
    monkeypatch.setattr(models, "ensure_speaker", lambda progress=None: (_ for _ in ()).throw(OSError("offline")))
    v = FakeVoice()
    res, got = asyncio.run(_model_events()(lambda: speaker.command("voiceprint.record", {}, v)))
    assert "still downloading" in res["error"] and res["downloading"] and v.asked == []
    assert got[-1]["done"] and "Couldn't download" in got[-1]["error"]


def test_ensure_speaker_reports_progress_and_errors(monkeypatch, tmp_path):
    from buddy import config

    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    monkeypatch.setattr(models, "speaker_ready",  # the real check (the autouse fixture fakes it)
                        lambda: models.speaker_path().exists()
                        and models.speaker_path().stat().st_size >= models.SPEAKER_MIN_BYTES)
    seen = []

    def fetch(url, dest, progress=None):
        progress(10_000_000, 28_000_000)
        assert models.speaker_job()["running"] and models.speaker_job()["done_mb"] == 10.0
        dest.write_bytes(b"\0" * models.SPEAKER_MIN_BYTES)
    monkeypatch.setattr(models, "_fetch", fetch)
    assert models.ensure_speaker(lambda d, t: seen.append(d)) is True
    assert seen == [10_000_000] and not models.speaker_job()["running"] and models.speaker_job()["error"] is None
    models.speaker_path().unlink()
    monkeypatch.setattr(models, "_fetch", lambda url, dest, progress=None: (_ for _ in ()).throw(OSError("offline")))
    with pytest.raises(OSError):
        models.ensure_speaker()
    assert models.speaker_job()["error"] == "offline" and not models.speaker_job()["running"]


def test_a_slow_model_download_is_answered_at_once_with_progress(monkeypatch):
    """Settings waits at most 120 s for an answer: Set up is answered at once, the download goes on in the
    background and says how far it got, then that it is done."""
    import threading

    ready, go = [], threading.Event()
    monkeypatch.setattr(models, "speaker_ready", lambda: bool(ready))
    monkeypatch.setattr(speaker, "PROGRESS_EVERY_S", 0.0)

    def slow(progress=None):
        for i in range(1, 4):
            progress(i * 7_000_000, 28_000_000)
        go.wait(5)  # still downloading when the answer goes out
        ready.append(1)
        return True
    monkeypatch.setattr(models, "ensure_speaker", slow)

    async def scenario():
        t0 = time.monotonic()
        res = await speaker.command("voiceprint.prepare", {}, None)
        answered = time.monotonic() - t0
        again = await speaker.command("voiceprint.prepare", {}, None)  # a second press starts nothing new
        assert len(speaker._download_tasks) == 1 and again["downloading"]
        assert (await speaker.command("voiceprint.status", {}, None))["downloading"]
        go.set()
        return res, answered
    (res, answered), got = asyncio.run(_model_events()(scenario))
    assert answered < 1.0 and res["ok"] and res["downloading"] and not res["status"]["model"]
    assert any(not g["done"] for g in got)
    assert got[-1]["done"] and got[-1]["status"]["model"] and "error" not in got[-1]
    assert not speaker._download_tasks


def test_a_busy_mic_says_so():
    res = asyncio.run(speaker.command("voiceprint.record", {}, FakeVoice(error="Buddy is busy. Try again in a moment.")))
    assert res["error"].startswith("Buddy is busy")


def test_status_save_reset_delete_messages(monkeypatch):
    assert asyncio.run(speaker.command("voiceprint.status", {}, None))["enrolled"] is False
    assert "error" in asyncio.run(speaker.command("voiceprint.save", {}, None))
    enrol(monkeypatch)
    assert asyncio.run(speaker.command("voiceprint.delete", {}, None))["enrolled"] is False
    assert "unknown" in asyncio.run(speaker.command("voiceprint.nonsense", {}, None))["error"]


def test_the_websocket_hands_voiceprint_messages_over(monkeypatch):
    from buddy import api

    async def fake_command(t, p, voice):
        return {"handled": t}

    monkeypatch.setattr(speaker, "command", fake_command)
    res = asyncio.run(api._handle_client_msg(None, {"type": "voiceprint.status", "payload": {}}, "settings"))
    assert res == {"handled": "voiceprint.status"}


# ---------- capturing from the voice thread

def test_capture_takes_the_next_seconds_and_does_not_wake(vp):  # noqa: F811
    feed(vp, QUIET, 0.2)
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("audio", vp.capture(0.5)))
    t.start()
    time.sleep(0.05)
    vp.wake.fire_next = True  # "Hey Buddy" in the phrase
    feed(vp, LOUD, 16 * pipeline.BLOCK / RATE + 1e-6)  # just what 0.5 s takes
    t.join(2)
    assert len(out["audio"]) == int(0.5 * RATE) and float(out["audio"].max()) > 0.2
    assert vp.state == "idle" and vp.submitted == []
    assert vp.wake.fire_next  # the spotter never heard it
    assert vp._capture is None


def test_capture_refused_while_busy_or_off(vp):  # noqa: F811
    vp._set_state("thinking")
    with pytest.raises(RuntimeError, match="busy"):
        vp.capture(1)
    vp._set_state("idle")
    vp.muted = True
    with pytest.raises(RuntimeError, match="off"):
        vp.capture(1)
    vp.muted = False


def test_capture_without_audio_gives_up(vp, monkeypatch):  # noqa: F811
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="No sound"):
        vp.capture(0.0)  # waits its few seconds of grace for audio that never comes
    assert time.monotonic() - t0 < 5 and vp._capture is None


# ---------- which recordings are checked

def test_a_wake_is_checked_but_not_the_listen_shortcut(vp):  # noqa: F811
    checked = []
    vp._submit = lambda audio, source: (checked.append((source, vp._last_wake, vp._rec_check)), vp._set_state("idle"))
    feed(vp, QUIET, 0.3)
    vp.wake.fire_next = True
    feed(vp, QUIET, 0.1)
    feed(vp, LOUD, 1.0)
    feed(vp, QUIET, 1.5)
    vp.listen_toggle()
    feed(vp, QUIET, 0.1)
    feed(vp, LOUD, 1.0)
    feed(vp, QUIET, 1.5)
    assert checked == [("voice", "HEY BUDDY", True), ("voice", None, False)]


class Pipe:
    """_process with a fake transcriber and a fake speaker check, on a real event loop."""

    def __init__(self, monkeypatch, text="Hey Buddy, open YouTube", mine=True):
        monkeypatch.setattr(pipeline, "Speaker", FakeSpeaker)
        monkeypatch.setattr(pipeline.bus, "loop", None)

        async def transcribe(audio):
            return text, "fake"

        monkeypatch.setattr(pipeline, "transcribe", transcribe)
        self.checked = []
        monkeypatch.setattr(speaker, "gate_on", lambda: True)
        monkeypatch.setattr(speaker, "verify", lambda audio: (self.checked.append(1), (mine, 0.9 if mine else 0.1))[1])
        self.handled = []

        async def handle(t, source):
            self.handled.append(t)
            return ""

        self.v = VoicePipeline(asyncio.get_running_loop(), handle)


@pytest.mark.parametrize("mine", [True, False])
def test_someone_elses_hey_buddy_is_ignored(monkeypatch, mine):
    async def run():
        p = Pipe(monkeypatch, mine=mine)
        await p.v._process(LOUD, "voice", "HEY BUDDY", check_voice=True)
        assert p.checked == [1]
        assert p.handled == (["Hey Buddy, open YouTube"] if mine else [])

    asyncio.run(run())


@pytest.mark.parametrize("source, wake", [("voice", None), ("ptt", None), ("voice", "HEY BUDDY")])
def test_a_recording_not_marked_for_the_check_is_not_checked(monkeypatch, source, wake):
    async def run():
        p = Pipe(monkeypatch, mine=False)
        await p.v._process(LOUD, source, wake, check_voice=False)
        assert p.checked == [] and p.handled == ["Hey Buddy, open YouTube"]

    asyncio.run(run())


# ---------- the real model, when downloaded

needs_model = pytest.mark.skipif(not (models.speaker_path().exists() and models.vad_path().exists()),
                                 reason="speaker model not downloaded")


def buzz(seconds, f0, peak=0.3, pad=0.4):
    t = np.arange(int(RATE * seconds)) / RATE
    p = 2 * np.pi * np.cumsum(f0 + 0.3 * f0 * np.sin(2 * np.pi * 1.3 * t)) / RATE
    x = (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t)) * sum(np.sin(p * k) / k for k in range(1, 9))
    x = x / np.abs(x).max() * peak
    z = np.zeros(int(RATE * pad))
    return (np.concatenate([z, x, z]) + np.random.default_rng(0).normal(0, 1e-3, len(x) + 2 * len(z))).astype(np.float32)


@needs_model
def test_real_model_embeds_speech_and_skips_short_clips():
    emb, secs = speaker.embed(buzz(2.0, 150))
    assert emb is not None and abs(float(np.linalg.norm(emb)) - 1) < 1e-3 and secs > 1.0
    assert speaker.embed(buzz(0.4, 150))[0] is None  # too short to judge
    assert speaker.embed(np.zeros(RATE, np.float32))[0] is None  # silence
    same = speaker.similarity(emb, speaker.embed(buzz(2.5, 150))[0])
    assert same > 0.5


# ---------- review fixes (round 1)

def test_follow_ups_are_checked_too(vp):  # noqa: F811
    checked = []
    vp._submit = lambda audio, source: (checked.append((source, vp._last_wake, vp._rec_check)), vp._set_state("idle"))
    vp._settle("followup", 6)
    feed(vp, QUIET, 0.2)
    feed(vp, LOUD, 1.2)
    feed(vp, QUIET, 1.5)
    assert checked == [("voice", None, True)]


def test_push_to_talk_is_not_checked(vp):  # noqa: F811
    checked = []
    vp._submit = lambda audio, source: (checked.append((source, vp._rec_check)), vp._set_state("idle"))
    vp.push_to_talk(True)
    feed(vp, LOUD, 0.5)
    vp.push_to_talk(False)
    feed(vp, QUIET, 0.1)
    assert checked == [("ptt", False)]


def test_a_bare_hey_buddy_too_short_to_judge_is_judged_with_the_command_after_it(monkeypatch):
    """A stranger says just "Hey Buddy" (too little speech to tell), then a short command: the two are judged
    together, and when that is still too little, the command is not acted on."""
    enrol(monkeypatch)
    db.set_setting(speaker.SETTING, True)
    sizes = []

    def short(samples, min_s):
        sizes.append(len(samples))
        return None, 0.4 * len(sizes), 30.0  # too little speech, each time

    monkeypatch.setattr(speaker, "_embed", short)
    texts = iter(["Hey Buddy.", "Lock the screen."])

    async def transcribe(audio):
        return next(texts), "fake"

    monkeypatch.setattr(pipeline, "transcribe", transcribe)
    monkeypatch.setattr(pipeline, "Speaker", FakeSpeaker)
    monkeypatch.setattr(pipeline.bus, "loop", None)
    handled = []

    async def run():
        async def handle(t, source):
            handled.append(t)
            return ""

        v = VoicePipeline(asyncio.get_running_loop(), handle)
        wake = np.full(RATE // 2, 0.2, np.float32)
        await v._process(wake, "voice", "HEY BUDDY", check_voice=True)
        assert v.state == "followup" and v._voice_carry is not None
        sent = []

        async def process(audio, source, wake=None, early=None, gen=None, barge=None, check_voice=False, prior=None,
                          cut=""):
            sent.append((check_voice, prior))

        v._process = process
        v._rec_check, v._last_wake = True, None
        v._submit(np.full(RATE // 2, 0.2, np.float32), "voice")  # the follow-up recording
        await asyncio.sleep(0.05)
        assert sent and sent[0][0] and sent[0][1] is not None and len(sent[0][1]) == len(wake)
        del v._process
        await VoicePipeline._process(v, np.full(RATE // 2, 0.2, np.float32), "voice", None, check_voice=True,
                                     prior=sent[0][1])

    asyncio.run(run())
    assert handled == []  # the stranger's command was not acted on
    assert sizes == [RATE // 2, RATE]  # the second check heard the wake word and the command together


def test_a_long_enough_command_after_a_bare_hey_buddy_is_judged_as_usual(monkeypatch):
    enrol(monkeypatch)
    db.set_setting(speaker.SETTING, True)
    fake_embed(monkeypatch, (unit(50, OWNER, 0.8), 2.0, 25.0))
    assert speaker.verify(np.zeros(RATE, np.float32), strict=True)[0]
    fake_embed(monkeypatch, (STRANGER, 2.0, 25.0))
    assert not speaker.verify(np.zeros(RATE, np.float32), strict=True)[0]


def test_the_model_is_fetched_when_set_up_is_pressed(monkeypatch):
    ready = []
    monkeypatch.setattr(models, "speaker_ready", lambda: bool(ready))
    monkeypatch.setattr(models, "ensure_speaker", lambda progress=None: ready.append(1) or True)
    res, got = asyncio.run(_model_events()(lambda: speaker.command("voiceprint.prepare", {}, None)))
    assert res["ok"] and res["downloading"] and ready == [1]
    assert got[-1]["done"] and got[-1]["status"]["model"]
    assert asyncio.run(speaker.command("voiceprint.prepare", {}, None)) == {"ok": True, "status": speaker.status()}


def test_record_never_listens_straight_after_a_download(monkeypatch):
    """The phrase was said while the model downloaded: that take would be silence."""
    ready = []
    monkeypatch.setattr(models, "speaker_ready", lambda: bool(ready))
    monkeypatch.setattr(models, "ensure_speaker", lambda progress=None: ready.append(1) or True)
    v = FakeVoice()
    res, got = asyncio.run(_model_events()(lambda: speaker.command("voiceprint.record", {}, v)))
    assert v.asked == [] and "Press Record" in res["error"] and got[-1]["status"]["model"]
    res = asyncio.run(speaker.command("voiceprint.record", {}, v))
    assert v.asked == [4.0]  # the next press records
