"""The natural voice: pieces to speak, which voice says it, phonemes, the speaker (with a fake voice and a fake sound
card: nothing is played), the instant stop, the Windows fallback and the model download (no network)."""

import asyncio
import io
import tarfile
import threading
import time

import numpy as np
import pytest

from buddy import config, db, models
from buddy.voice import phonemes, tts
from buddy.voice.phonemes import Phonemizer, devanagari_to_ipa, pick_language, roman_to_ipa
from buddy.voice.tts import Speaker, SoundOut, split_for_speech

# ------------------------------------------------------------------ pieces


def test_the_first_piece_is_short_and_nothing_is_lost():
    text = ("I looked at your calendar for tomorrow and found three meetings, the first one at nine with the design "
            "team. After that you are free until lunch. Then a call with Rohan at three.")
    pieces = split_for_speech(text)
    assert len(pieces[0]) <= tts.FIRST_MAX
    assert " ".join(pieces).split() == text.split()  # every word, in order, none cut in half
    assert all(len(p) <= tts.PIECE_MAX for p in pieces)


def test_short_answers_are_one_piece():
    assert split_for_speech("Done.") == ["Done."]
    assert split_for_speech("Opening YouTube.") == ["Opening YouTube."]
    assert split_for_speech("   ") == []


def test_a_tiny_sentence_rides_with_the_next():
    pieces = split_for_speech("Sure. Okay. Playing Kesariya by Arijit Singh on Spotify now, enjoy it.")
    assert pieces[0] == "Sure."  # the first piece may be tiny: it starts the sound
    assert all(len(p) >= tts.PIECE_MIN for p in pieces[1:])


def test_a_long_first_sentence_without_commas_is_cut_at_a_space():
    text = "The quickest way from Andheri to the airport at this hour is the western express highway route today"
    pieces = split_for_speech(text)
    assert len(pieces[0]) <= tts.FIRST_MAX and not pieces[0].endswith(" ")
    assert " ".join(pieces) == text


def test_devanagari_sentences_split_at_the_danda():
    pieces = split_for_speech("आज मौसम अच्छा है। शाम को बारिश हो सकती है, छाता ले जाना।")
    assert pieces[0] == "आज मौसम अच्छा है।"


# ------------------------------------------------------------------ which voice


@pytest.mark.parametrize("text", [
    "Main theek hoon, aap kaise ho?", "Haan ji, abhi kar deta hoon.", "Kya haal hai yaar", "आज मौसम अच्छा है",
    "Spotify pe Kesariya chal raha hai, aur kuch chahiye?", "Theek hai",
])
def test_hindi_and_clear_hinglish_get_the_hindi_voice(text):
    assert pick_language(text) == "hi"


@pytest.mark.parametrize("text", [
    "The main thing is to open the band app.", "Hi, I'm Buddy.", "Opening YouTube.", "Playing Kesariya on Spotify.",
    "Your timer is done.", "", "12:30", "Do you want me to set a reminder for Rohan at 5 pm?",
    "I opened Chrome, but the bus timings page is down.",
])
def test_english_stays_english(text):
    assert pick_language(text) == "en"


# ------------------------------------------------------------------ phonemes

def plain(ipa: str) -> str:
    return ipa.replace("ˈ", "")


@pytest.mark.parametrize("word,ipa", [
    ("कमरा", "kəmɹaː"), ("समझना", "səməʤʰnaː"), ("बोलता", "boːltaː"), ("घर", "ɡʰəɹ"), ("नमस्ते", "nəməsteː"),
    ("हिंदी", "ɦɪndiː"), ("न", "nə"), ("ज़रूर", "zəɹuːɹ"),
])
def test_devanagari_drops_the_unsaid_schwas(word, ipa):
    assert plain(devanagari_to_ipa(word)) == ipa


@pytest.mark.parametrize("word,ipa", [
    ("bajao", "bəʤaːoː"), ("raha", "ɹəɦaː"), ("kabhi", "kəbʰiː"), ("pakka", "pəkaː"), ("hai", "ɦɛː"),
    ("andheri", "əndʰeːɹiː"),
])
def test_roman_hindi(word, ipa):
    assert plain(roman_to_ipa(word)) == ipa


def test_stress_goes_before_the_first_vowel_of_longer_words():
    assert roman_to_ipa("bajao").startswith("bˈə")
    assert "ˈ" not in roman_to_ipa("ghar")


LEX = {"open": "ˈOpən", "the": "ðə", "playing": "plˈAɪŋ", "on": "ˈɑn", "spotify": "spˈɑTɪfI", "main": "mˈAn",
       "to": "tu", "u": "jˈu", "p": "pˈi", "i": "ˈI"}


def test_english_words_come_from_the_lexicon_and_names_from_the_rules():
    ph = Phonemizer(lexicon=LEX).sentence("Playing Kesariya on Spotify.", "en")
    assert ph.startswith("plˈAɪŋ ") and ph.endswith("spˈɑTɪfI.")
    assert plain(roman_to_ipa("kesariya")) in plain(ph)  # not skipped, as sherpa-onnx would


def test_hinglish_words_sound_hindi_but_english_ones_stay_english():
    p = Phonemizer(lexicon=LEX)
    assert p.sentence("main theek hoon", "hi") == "mɛ̃ː ʈʰiːk ɦũː"
    assert p.sentence("open the main app", "en").startswith("ˈOpən ðə mˈAn")
    # "to" next to Hindi words is Hindi; on its own in an English phrase it is English.
    assert p.sentence("kar to do", "hi").split()[1] == "toː"
    assert p.sentence("open to", "hi").split()[1] == "tu"


def test_numbers_and_acronyms_are_said():
    p = Phonemizer(lexicon={**LEX, "twelve": "twˈɛlv", "thirty": "θˈɜɹTi", "percent": "pəɹsˈɛnt"})
    assert p.sentence("12:30", "en") == "twˈɛlv θˈɜɹTi"
    assert p.sentence("30%", "en") == "θˈɜɹTi pəɹsˈɛnt"
    assert p.sentence("UPI", "en") == "jˈu pˈi ˈI"
    assert phonemes.number_words(250000) == "two lakh fifty thousand"


def test_only_symbols_the_model_knows_are_kept():
    p = Phonemizer(vocab=set("abdhkmnstz ː,.ə") | {"h"}, lexicon={})
    assert p.clean("ɦəmæ") == "həm"  # ɦ has a stand-in, æ has none here
    assert p.clean("a  b") == "a b"


def test_vocab_and_lexicon_files_are_read(tmp_path):
    (tmp_path / "tokens.txt").write_text("$ 0\n; 1\n  16\nə 83\nʰ 162\n", encoding="utf-8")
    (tmp_path / "lexicon-us-en.txt").write_text("hello h ə l ˈ O\nHello x\nworld w ˈɜ ɹ l d\n", encoding="utf-8")
    p = Phonemizer(tmp_path)
    assert {" ", "ə", "ʰ", ";"} <= p.vocab
    assert p.lexicon["hello"] == "həlˈO" and p.lexicon["world"] == "wˈɜɹld"


# ------------------------------------------------------------------ the speaker (fake voice, fake sound card)

class FakeEngine:
    def __init__(self, take=0.02, fail_at=None):
        self.calls, self.take, self.fail_at = [], take, fail_at
        self.load_error = None

    def ready(self):
        return True

    def load(self):
        pass

    def synth(self, text, lang, voice, speed):
        self.calls.append((text, lang, voice, speed, time.monotonic()))
        time.sleep(self.take)
        if self.fail_at is not None and len(self.calls) - 1 >= self.fail_at:
            raise RuntimeError("voice broke")
        return np.full(int(24000 * 0.01 * len(text)), 0.1, np.float32), 24000


class FakeOut:
    """Plays fed audio ten times faster than real time, on its own thread, and notes when each piece starts and ends."""

    def __init__(self, speedup=10.0):
        self.speedup = speedup
        self.fed, self.events = [], []
        self.opens = []
        self.now_tag = -1
        self._abort = False
        self._thread = None

    def open(self, rate):
        self.opens.append(rate)
        self._abort, self._ending, self._q = False, False, []
        self._thread = threading.Thread(target=self._play, daemon=True)
        self._thread.start()

    def feed(self, samples, tag=0):
        self.fed.append(tag)
        self._q.append((tag, len(samples) / 24000))

    def _play(self):
        while not self._abort:
            if not self._q:
                if self._ending:
                    return
                time.sleep(0.002)
                continue
            tag, secs = self._q.pop(0)
            self.now_tag = tag
            self.events.append(("start", tag, time.monotonic()))
            end = time.monotonic() + secs / self.speedup
            while time.monotonic() < end and not self._abort:
                time.sleep(0.002)
            self.events.append(("end" if not self._abort else "cut", tag, time.monotonic()))

    def finish(self, alive):
        self._ending = True
        while self._thread.is_alive():
            if not alive():
                self._abort = True
            time.sleep(0.002)

    def abort(self):
        self._abort = True

    def echo_level(self, window=0.35):
        return 0.1


@pytest.fixture
def speaker(monkeypatch):
    made = []
    db.set_setting("voice.tts_engine", "natural")
    db.set_setting("voice.tts_voice", "af_heart")
    db.set_setting("voice.tts_hindi_voice", "hf_alpha")
    db.set_setting("voice.tts_speed", 1.0)

    def make(engine=None, out=None):
        states = []
        s = Speaker(on_state=states.append, engine_=engine or FakeEngine(), out=out or FakeOut())
        s.states = states
        s.windows = []
        s._speak_windows = lambda text, gen: s.windows.append(text)
        s.start()
        made.append(s)
        return s

    yield make
    for s in made:
        s.stop()
        s.q.put(None)


def wait(cond, secs=3.0):
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.003)
    return False


LONG = ("Here is what I found about the weather. It will be sunny in Mumbai, with a high of thirty two. "
        "The evening stays clear and the wind is light. Tomorrow looks the same, a little warmer by the afternoon.")


def test_pieces_are_said_in_order_and_the_next_is_made_while_one_plays(speaker):
    s = speaker()
    s.say(LONG)
    assert wait(lambda: s.states == [True, False], 5)
    pieces = split_for_speech(LONG)
    assert [c[0] for c in s._engine.calls] == pieces
    assert s._out.fed == list(range(len(pieces)))
    ends = {tag: t for kind, tag, t in s._out.events if kind == "end"}
    made_second = s._engine.calls[1][4]
    assert made_second < ends[0]  # piece 2 was being made while piece 1 played
    assert s._out.opens == [24000] and s.windows == [] and s.used == "natural"


def test_sound_starts_as_soon_as_the_first_piece_is_made(speaker):
    out = FakeOut()
    s = speaker(engine=FakeEngine(take=0.1), out=out)
    opened = []
    real_open = out.open
    out.open = lambda rate: (opened.append(time.monotonic()), real_open(rate))
    s.say(LONG)
    assert wait(lambda: s.states == [True, False], 5)
    assert len(opened) == 1 and opened[0] - s._engine.calls[0][4] < 0.17  # not waiting for the second piece


def test_stop_is_instant_and_drops_the_rest(speaker):
    s = speaker(engine=FakeEngine(take=0.05), out=FakeOut(speedup=2.0))
    s.say(LONG)
    assert wait(lambda: s._out.events)  # a piece is playing
    t0 = time.monotonic()
    left = s.stop()
    assert not s.speaking and not s.playing
    assert wait(lambda: s.states == [True, False], 1)
    assert time.monotonic() - t0 < 0.3
    fed, made = len(s._out.fed), len(s._engine.calls)
    time.sleep(0.4)
    assert len(s._out.fed) == fed and len(s._engine.calls) <= made + 1  # nothing more is played; making stops
    assert any(kind == "cut" for kind, _, _ in s._out.events)
    assert left and LONG.endswith(left)  # what was left to say, from the piece that was playing


def test_what_was_queued_before_a_stop_is_never_said(speaker):
    s = speaker(engine=FakeEngine(take=0.05), out=FakeOut(speedup=2.0))
    s.say(LONG)
    s.say("This was queued behind it.")
    assert wait(lambda: s.playing)
    s.stop()
    s.say("Okay, stopped.")
    assert wait(lambda: s.states == [True, False, True, False], 3)
    said = [c[0] for c in s._engine.calls]
    assert "This was queued behind it." not in said and said[-1] == "Okay, stopped."


def test_the_windows_voice_speaks_when_the_natural_one_fails_at_once(speaker):
    s = speaker(engine=FakeEngine(fail_at=0))
    s.say("Opening YouTube.")
    assert wait(lambda: s.states == [True, False])
    assert s.windows == ["Opening YouTube."]


def test_a_failure_mid_answer_does_not_start_again_in_windows(speaker):
    s = speaker(engine=FakeEngine(fail_at=1))
    s.say(LONG)
    assert wait(lambda: s.states == [True, False], 5)
    assert s.windows == [] and s._out.fed == [0]


def test_windows_voice_when_chosen_or_when_the_model_is_missing(speaker):
    db.set_setting("voice.tts_engine", "windows")
    s = speaker()
    s.say("Hello there.")
    assert wait(lambda: s.states == [True, False])
    assert s.windows == ["Hello there."] and s._engine.calls == []

    db.set_setting("voice.tts_engine", "natural")
    missing = FakeEngine()
    missing.ready = lambda: False
    s2 = speaker(engine=missing)
    s2.say("Hello again.")
    assert wait(lambda: s2.states == [True, False])
    assert s2.windows == ["Hello again."] and missing.calls == []


def test_hindi_and_english_voices_and_speed_come_from_settings(speaker):
    db.set_setting("voice.tts_voice", "am_michael")
    db.set_setting("voice.tts_hindi_voice", "hm_omega")
    db.set_setting("voice.tts_speed", 5)
    s = speaker()
    s.say("Main theek hoon, aap kaise ho?")
    assert wait(lambda: s.states == [True, False])
    s.say("Opening YouTube.")
    assert wait(lambda: s.states == [True, False, True, False])
    (t1, l1, v1, sp1, _), (t2, l2, v2, sp2, _) = s._engine.calls[0], s._engine.calls[-1]
    assert (l1, v1) == ("hi", "hm_omega") and (l2, v2) == ("en", "am_michael")
    assert sp1 == sp2 == tts.SPEED_MAX


def test_echo_level_only_while_the_natural_voice_plays(speaker):
    s = speaker(engine=FakeEngine(take=0.05), out=FakeOut(speedup=2.0))
    assert s.echo_level() is None
    s.say(LONG)
    assert wait(lambda: s.playing)
    assert s.echo_level() == 0.1
    s.stop()
    assert s.echo_level() is None


def test_tests_never_make_a_sound():
    with pytest.raises(RuntimeError):
        SoundOut().open(24000)
    s = Speaker(engine_=FakeEngine())
    with pytest.raises(RuntimeError):
        s._speak_windows("hello", 0)


def test_the_sound_card_callback_plays_pieces_back_to_back_and_cuts_at_once():
    class sd:
        class CallbackAbort(Exception):
            pass

        class CallbackStop(Exception):
            pass

    out = SoundOut()
    out._sd = sd
    out.feed(np.full(300, 0.1, np.float32), 0)
    out.feed(np.full(300, 0.2, np.float32), 1)
    buf = np.ones((512, 1), np.float32)
    out._callback(buf, 512, None, None)
    assert np.allclose(buf[:300, 0], 0.1) and np.allclose(buf[300:, 0], 0.2) and out.now_tag == 1
    out._ending = True
    buf = np.ones((512, 1), np.float32)
    with pytest.raises(sd.CallbackStop):
        out._callback(buf, 512, None, None)
    assert np.allclose(buf[:88, 0], 0.2) and np.allclose(buf[88:, 0], 0.0)
    assert out.echo_level() > 0.1
    out.feed(np.full(300, 0.5, np.float32), 2)
    out.abort()
    buf = np.ones((512, 1), np.float32)
    with pytest.raises(sd.CallbackAbort):
        out._callback(buf, 512, None, None)
    assert not buf.any()  # cut: silence, not the rest of the piece


def test_a_device_at_its_own_rate_gets_resampled_audio():
    out = SoundOut()
    out.ratio = 2.0
    out.feed(np.linspace(0, 1, 100, dtype=np.float32))
    assert len(out._buf[0][1]) == 200


def test_voice_ids_match_sherpa_onnx():
    assert tts.VOICES["af_alloy"] == 0 and tts.VOICES["af_heart"] == 3 and tts.VOICES["hf_alpha"] == 31
    assert tts.VOICES["hm_psi"] == 34 and tts.VOICES["em_santa"] == 53 and len(tts.VOICES) == 54
    assert set(tts.ENGLISH_VOICES + tts.HINDI_VOICES) <= set(tts.VOICES)


@pytest.mark.skipif(not models.tts_ready(), reason="natural voice not downloaded")
def test_the_real_model_speaks_faster_than_real_time():
    eng = tts.KokoroEngine()
    eng.load()
    t0 = time.monotonic()
    audio, rate = eng.synth("Playing Kesariya on Spotify now.", "en", "af_heart")
    assert rate == 24000 and len(audio) > rate * 0.5
    assert (time.monotonic() - t0) / (len(audio) / rate) < 1.0


# ------------------------------------------------------------------ the download (no network)

def _archive(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def model_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path)
    return tmp_path


def fake_fetch(monkeypatch, data: bytes, fetched: list):
    def fetch(url, dest, progress=None):
        fetched.append(url)
        dest.write_bytes(data)
        if progress:
            progress(len(data), len(data))
    monkeypatch.setattr(models, "_fetch", fetch)


def test_the_natural_voice_downloads_only_what_buddy_needs(monkeypatch, model_dir):
    n = models.TTS_NAME
    fetched = []
    fake_fetch(monkeypatch, _archive({f"{n}/{f}": b"x" for f in models.TTS_FILES} | {
        f"{n}/espeak-ng-data/hi_dict": b"x", f"{n}/lexicon-zh.txt": b"x", "other/file": b"x"}), fetched)
    assert not models.tts_ready() and models.status()["tts"] is False
    seen = []
    assert models.ensure_tts(lambda d, t: seen.append(d)) is True
    assert fetched == [models.TTS_URL] and seen
    assert models.tts_ready() and models.status()["tts"] is True
    assert not (model_dir / n / "espeak-ng-data").exists() and not (model_dir / n / "lexicon-zh.txt").exists()
    assert not (model_dir / "other").exists()
    assert not (model_dir / f"{n}.tar.bz2").exists()
    assert models.ensure_tts() is True and len(fetched) == 1  # there already: not fetched again


def test_a_bad_download_is_reported_and_cleaned_up(monkeypatch, model_dir):
    fetched = []
    fake_fetch(monkeypatch, _archive({f"{models.TTS_NAME}/../../evil.txt": b"x"}), fetched)
    assert models.ensure_tts() is False
    assert models.tts_job()["error"] and not models.tts_job()["running"]
    assert not (model_dir.parent / "evil.txt").exists() and not (model_dir / f"{models.TTS_NAME}.tar.bz2").exists()
    fake_fetch(monkeypatch, _archive({f"{models.TTS_NAME}/README.md": b"x"}), fetched)
    assert models.ensure_tts() is False and "voice files" in models.tts_job()["error"]


def test_listening_does_not_need_the_natural_voice(model_dir):
    (model_dir / "silero_vad.onnx").write_bytes(b"x")
    (model_dir / models.KWS_NAME).mkdir()
    (model_dir / models.KWS_NAME / "tokens.txt").write_text("x")
    assert models.voice_ready() and not models.status()["tts"]


# ------------------------------------------------------------------ Settings > Voice commands

def test_preview_says_a_sample_in_the_chosen_language(monkeypatch):
    from buddy import api

    class FakeSpeaker:
        said: list = []
        stops = 0

        def say(self, text):
            self.said.append(text)

        def stop(self):
            FakeSpeaker.stops += 1

    class Voice:
        speaker = FakeSpeaker()

    monkeypatch.setitem(api.STATE, "voice", Voice)
    asyncio.run(api._handle_client_msg(None, {"type": "voice.preview", "payload": {"lang": "hi"}}, "settings"))
    asyncio.run(api._handle_client_msg(None, {"type": "voice.preview", "payload": {}}, "settings"))
    assert FakeSpeaker.said == [api.VOICE_SAMPLES["hi"], api.VOICE_SAMPLES["en"]] and FakeSpeaker.stops == 2
    assert pick_language(api.VOICE_SAMPLES["hi"]) == "hi" and pick_language(api.VOICE_SAMPLES["en"]) == "en"


def test_download_runs_in_the_background_and_says_how_it_went(monkeypatch, model_dir):
    from buddy import api

    events = []

    async def emit(type_, payload=None):
        events.append((type_, payload))
        return {}

    def fails(progress=None):
        progress(5, 10)
        models._tts_job["error"] = "no internet"
        return False

    monkeypatch.setattr(api.bus, "emit", emit)
    monkeypatch.setattr(models, "ensure_tts", fails)

    async def run():
        out = await api._handle_client_msg(None, {"type": "models.download_tts"}, "settings")
        assert out["models"]["tts"] is False
        for _ in range(100):
            await asyncio.sleep(0.01)
            if any(t == "notify" for t, _ in events):
                break

    asyncio.run(run())
    kinds = [t for t, _ in events]
    assert kinds[0] == "models.changed" and kinds[-1] == "notify"
    assert "didn't download" in events[-1][1]["title"] and events[-1][1]["body"] == "no internet"


def test_no_download_while_one_runs_or_once_it_is_there(monkeypatch, model_dir):
    from buddy import api

    started = []
    monkeypatch.setattr(api, "_download_tts", lambda: started.append(1) or asyncio.sleep(0))
    monkeypatch.setitem(models._tts_job, "running", True)
    asyncio.run(api._handle_client_msg(None, {"type": "models.download_tts"}, "settings"))
    monkeypatch.setitem(models._tts_job, "running", False)
    monkeypatch.setattr(models, "tts_ready", lambda: True)
    asyncio.run(api._handle_client_msg(None, {"type": "models.download_tts"}, "settings"))
    assert started == []


# ------------------------------------------------------------------ review fixes (round 1)

def test_long_numbers_are_said_digit_by_digit_and_a_minus_is_said():
    words = {w: w.upper() for w in "call minus degrees zero one two three four five six seven eight nine".split()}
    p = Phonemizer(lexicon=words)
    assert p.sentence("Call 9876543210.", "en") == "CALL NINE EIGHT SEVEN SIX FIVE FOUR THREE TWO ONE ZERO."
    assert p.sentence("-5 degrees", "en") == "MINUS FIVE DEGREES"
    assert "minus" not in phonemes._spell_numbers("5-10 and COVID-19")


def test_stop_says_what_is_left_from_the_piece_playing_now(speaker):
    """Pieces are made faster than they play: once all are made, stop() still knows which one is playing."""
    s = speaker(engine=FakeEngine(take=0.0), out=FakeOut(speedup=4.0))
    s.say(LONG)
    pieces = split_for_speech(LONG)
    last = len(pieces) - 1
    assert wait(lambda: s._out.now_tag == last, 10)
    assert s.stop() == pieces[last]


def test_stop_before_any_sound_leaves_the_whole_answer(speaker):
    s = speaker(engine=FakeEngine(take=0.3), out=FakeOut(speedup=4.0))
    s.say(LONG)
    assert wait(lambda: s.speaking)
    assert s.stop() == LONG


class FakeSapi:
    """The Windows voice: speaks for a while, one sentence after another (Status.InputSentencePosition)."""

    def __init__(self, text_starts):
        self.starts, self.t0 = text_starts, None
        self.Rate = 0
        self.Status = self

    @property
    def InputSentencePosition(self):
        k = int((time.monotonic() - self.t0) / 0.15)
        return self.starts[min(k, len(self.starts) - 1)]

    def Speak(self, text, flags):
        if text:
            self.t0 = time.monotonic()

    def WaitUntilDone(self, ms):
        time.sleep(ms / 1000)
        return time.monotonic() - self.t0 > 5


def test_the_windows_voice_says_which_sentence_it_is_in(monkeypatch):
    db.set_setting("voice.tts_engine", "windows")
    monkeypatch.setattr(tts, "_no_sound_here", lambda: False)
    text = "First sentence here. Second one follows. Third one ends it."
    s = Speaker(on_state=lambda b: None, engine_=FakeEngine())
    s._voice = FakeSapi([0, text.index("Second"), text.index("Third")])
    s.start()
    try:
        s.say(text)
        assert wait(lambda: s.speaking)
        time.sleep(0.4)  # in the third sentence
        assert s.stop() == "Third one ends it."
    finally:
        s.q.put(None)
        db.set_setting("voice.tts_engine", "natural")
