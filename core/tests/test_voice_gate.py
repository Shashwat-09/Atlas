"""Noise must not become a request: the speech check before transcribing, and the check that a transcript
isn't Whisper's own prompt come back. No GPU and no network; the voice detector is the real one."""

import asyncio
import types

import numpy as np
import pytest

from buddy import db, models
from buddy.router import llm
from buddy.voice import gate, stt

RATE = 16000
needs_vad = pytest.mark.skipif(not models.vad_path().exists(), reason="voice models not downloaded")
ECHO = "Aaj ka weather kaisa hai? Kitne baje hain? Kitne baje hain? Kitne baje hain?"


def noise(kind, seconds, rms, seed=0):
    rng = np.random.default_rng(seed)
    lo, hi = {"white": (20, 8000), "fan": (50, 500), "rumble": (30, 200), "voice band": (300, 3400)}[kind]
    n = int(RATE * seconds)
    f = np.fft.rfft(rng.normal(0, 1, n))
    hz = np.fft.rfftfreq(n, 1 / RATE)
    f[(hz < lo) | (hz > hi)] = 0
    x = np.fft.irfft(f, n)
    return (x / np.sqrt(np.mean(x * x)) * rms).astype(np.float32)


def voice(seconds, dbfs, noise_dbfs=-56, pad=0.5):
    """A gliding, pulsing buzz: near enough to a voice for the detector, at a given peak over a given noise."""
    t = np.arange(int(RATE * seconds)) / RATE
    p = 2 * np.pi * np.cumsum(180 + 60 * np.sin(2 * np.pi * 1.3 * t)) / RATE
    x = (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t)) * sum(np.sin(p * k) / k for k in range(1, 9))
    x = x / np.abs(x).max() * 10 ** (dbfs / 20)
    x = np.concatenate([np.zeros(int(RATE * pad)), x, np.zeros(int(RATE * pad))])
    return (x + np.random.default_rng(1).normal(0, 10 ** (noise_dbfs / 20), len(x))).astype(np.float32)


@needs_vad
@pytest.mark.parametrize("kind", ["white", "fan", "rumble", "voice band"])
def test_noise_is_not_speech(kind):
    for seconds in (0.8, 1.6, 4):
        for rms in (0.0005, 0.002, 0.01, 0.03):
            assert not gate.has_speech(noise(kind, seconds, rms)), (kind, seconds, rms)


@needs_vad
def test_silence_is_not_speech():
    assert not gate.has_speech(np.zeros(RATE, np.float32))
    assert not gate.has_speech(np.zeros(0, np.float32))


@needs_vad
def test_quiet_and_short_speech_passes():
    assert gate.has_speech(voice(1.5, -12))
    assert gate.has_speech(voice(1.5, -36))
    assert gate.has_speech(voice(0.35, -30))  # one word
    assert gate.has_speech(voice(0.35, -30, pad=5))  # one word in a long recording
    clicked = voice(1.5, -36)
    clicked[2000:2040] = 0.9  # a key click must not keep the quiet speech down
    assert gate.has_speech(clicked)


def test_without_the_model_everything_passes(monkeypatch, tmp_path):
    monkeypatch.setattr(models, "vad_path", lambda: tmp_path / "missing.onnx")
    assert gate.has_speech(noise("white", 1, 0.01))


def test_a_broken_check_never_loses_speech(monkeypatch):
    monkeypatch.setattr(gate, "_detector", lambda: 1 / 0)
    assert gate.has_speech(voice(1, -12))


def test_whisper_is_not_called_without_speech(monkeypatch):
    monkeypatch.setattr(gate, "has_speech", lambda a: False)
    monkeypatch.setattr(stt, "_local", lambda a: pytest.fail("Whisper was asked"))
    assert asyncio.run(stt.transcribe(np.zeros(RATE, np.float32))) == ("", "gate")


# ---------- the prompt come back

@pytest.mark.parametrize("text", [
    ECHO, "Kitne baje hain?", "Hey Buddy, open Chrome.", "Chrome band kar do", "Awaz kam karo", "Arijit Singh, Diljit Dosanjh",
    "Hey Buddy, open Chrome. Buddy, Spotify kholo aur gaana bajao.",
    "I'll see you there. I'll see you there."])
def test_could_be_whispers_own(text):
    assert stt.needs_second_look(text, stt.prompt())


@pytest.mark.parametrize("text", [
    "", "Hey Buddy", "Hey Buddy, open YouTube.", "Buddy, what time is it?", "Play Kabira", "Open Chrome and search for laptops",
    "Play Arijit Singh", "Remind me in ten minutes to call mom", "OK.", "Yes"])
def test_plainly_said(text):
    assert not stt.needs_second_look(text, stt.prompt())


@pytest.mark.parametrize("first,second", [
    ("Chrome band kar do.", "chrome band karo d."), ("Kitne baje hain?", "Kitne baje hai?"),
    ("Hey Buddy, Spotify kholo aur gaana bajao.", "Hey, buddy. Spotify, cholo, oil, gana, bagao."),
    ("Buddy, awaaz kam karo.", "Buddy, avaz kam karo"), ("Stop stop stop", "Stop, stop, stop.")])
def test_a_second_reading_bears_out_real_words(first, second):
    assert stt.bears_out(first, second, -0.6)


@pytest.mark.parametrize("first,second,score", [
    (ECHO, "Thank you.", -0.4), (ECHO, "Haan bhai, main ghar pahunch gaya.", -0.6), (ECHO, "", 0.0),
    ("Wow, wow, wow.", "Wow, wow, wow.", -0.4), ("Beep. Beep. Beep.", "Beep. Beep.", -0.4)])
def test_a_second_reading_shows_up_noise(first, second, score):
    assert not stt.bears_out(first, second, score)


# As the real model read synthetic Indian voices, and noise: (first reading, its score), (second, its score).
@pytest.mark.parametrize("first,score,second,score2,kept", [
    # one word, unsure both times
    ("Stop.", -0.87, "Stop.", -0.66, True), ("Next.", -0.87, "Next.", -0.75, True), ("Okay.", -0.86, "Okay.", -0.88, True),
    ("Ruko.", -0.87, "Ruko.", -0.83, True), ("Basta.", -0.87, "Basta.", -0.97, True), ("Open Chrome.", -0.88, "Open chrome.", -0.92, True),
    ("Nahi.", -0.95, "Nahe.", -0.89, True), ("Open it.", -0.9, "Open gate.", -0.76, True), ("Kitne baje hai?", -0.84, "Kitni wajay hai?", -0.73, True),
    ("Uh, 25.", -0.94, "Uh, twenty-five.", -0.49, True), ("Um, 10.30.", -0.82, "Um, 10.30.", -0.77, True),
    # a prompt sentence, read for certain, whose second reading is nothing much
    ("Awaaz kam karo.", -0.58, "", 0.0, True), ("Awaaz kam karo.", -0.56, "I'm not comfortable.", -1.12, True),
    ("Kitne baje hain?", -0.38, "Keep me watching hain.", -0.71, True), ("Chrome band kar do.", -0.66, "Chrome van kedi.", -1.1, True),
    ("Aaj ka weather kaisa hai.", -0.51, "Aaj ka weather kaisa hai.", -1.02, True),
    ("Buddy, Chrome band kar do.", -0.68, "Buddy, pro van terju.", -0.64, True),
    # a word said three times
    ("More, more, more.", -0.68, "More, more, more.", -0.5, True), ("Chalo chalo chalo.", -0.39, "Chalo, chalo, chalo.", -0.37, True),
    ("Lauder, lauder, lauder.", -0.58, "Lauder, lauder, lauder.", -0.3, True), ("Undo undo undo", -0.5, "Undo, undo, undo.", -0.5, True),
    # noise
    ("Kitne baje hain?", -0.91, "Hmm?", -0.53, False), ("Aaj ka weather kaisa hai?", -0.97, "Haan bhai, main ghar pahunch gaya.", -0.46, False),
    ("Aaj ka weather kaisa hai? Kitne baje hain?", -0.5, "", 0.0, False), ("Kitne baje hain?", -0.5, "Haan bhai, main ghar pahunch gaya.", -0.5, False),
    ("Kitne baje hain?", -0.5, "Thank you.", -0.4, False), ("Tunggu. Tunggu. Tunggu.", -0.72, "Um, um, um, um.", -0.83, False),
    ("Wooo!", -0.88, "Wooo!", -0.93, False), ("Wooo! Wooo!", -0.65, "Wooo! Wooo!", -0.66, False), ("Woo, woo, woo.", -0.66, "Woo, woo, woo.", -0.5, False),
    ("Beep. Beep. Beep.", -0.63, "Beep. Beep.", -0.54, False), ("Hmm. Hmm.", -0.76, "Hmm, hmm.", -0.73, False),
    ("Hmm?", -0.88, "Hmm?", -0.5, False), ("O, O, O, O.", -0.93, "O, O, O, O.", -0.67, False), ("Unh, unh, unh.", -0.4, "Unh, unh, unh.", -0.4, False),
    ("Arijit Singh, Diljit Dosanjh", -0.5, "", 0.0, False),
])
def test_words_are_kept_and_noise_is_not(monkeypatch, first, score, second, score2, kept):
    got, _ = local(monkeypatch, first, second, scores=(score, score2))
    assert got == (first if kept else "")


class Whisper:
    """Answers the first reading with one text and the second (after other sentences) with another."""

    def __init__(self, first, second, scores=(-0.5, -0.5)):
        self.answers = {True: (first, scores[0]), False: (second, scores[1])}
        self.reads = 0

    def transcribe(self, samples, **kw):
        self.reads += 1
        text, score = self.answers[kw["initial_prompt"] == stt.prompt()]
        return [types.SimpleNamespace(text=text, avg_logprob=score, compression_ratio=1.0)], None


def local(monkeypatch, *a, **kw):
    model = Whisper(*a, **kw)
    monkeypatch.setattr(stt, "hinglish", lambda: True)
    db.set_setting("voice.translate_to_english", False)
    monkeypatch.setattr(stt, "_models", {stt._model_name(False): model})
    return stt._strip_hallucination(stt._local(np.zeros(RATE, np.float32))), model.reads


def test_the_prompt_come_back_is_dropped(monkeypatch):
    # Read a third time with no examples (what was said may be under them), which hears nothing here either.
    assert local(monkeypatch, ECHO, "Haan bhai, main ghar pahunch gaya.") == ("", 3)


def test_the_same_words_really_said_are_kept(monkeypatch):
    assert local(monkeypatch, "Hey Buddy, Chrome band kar do.", "Hey Buddy, chrome band karo.") \
        == ("Hey Buddy, Chrome band kar do.", 2)
    assert local(monkeypatch, "Kitne baje hain?", "Kitne baje hain")[0] == "Kitne baje hain?"


def test_other_commands_are_read_once(monkeypatch):
    assert local(monkeypatch, "Hey Buddy, play Kabira.", "x") == ("Hey Buddy, play Kabira.", 1)


def test_a_guess_is_read_again(monkeypatch):
    assert local(monkeypatch, "Wow, what?", "Wow, what?", scores=(-0.95, -0.75)) == ("", 2)
    assert local(monkeypatch, "I don't know what.", "Wow, what?", scores=(-1.0, -0.5)) == ("", 2)
    assert local(monkeypatch, "Tell Priya hello", "Tell Priya hello", scores=(-0.85, -0.5)) == ("Tell Priya hello", 2)
    assert local(monkeypatch, "Play Kabira", "x", scores=(-0.85, -0.5)) == ("Play Kabira", 1)  # Buddy knows the words
    assert local(monkeypatch, "Buddy, play Kabira", "x", scores=(-0.9, -0.5)) == ("Buddy, play Kabira", 1)


@pytest.mark.parametrize("text,kept", [("OK.", "OK."), ("ok", "ok"), ("Thank you.", ""), ("You", ""), ("So, let's go.", ""),
                                       ("Wow, wow, wow, wow.", ""), ("Hmph.", ""), ("Uh-huh. Uh-huh.", ""), ("Oh", ""),
                                       ("Hum", "Hum"), ("Haan", "Haan"), ("Stop, stop, stop!", "Stop, stop, stop!"),
                                       *[(t, t) for t in ("Uh, 10:30.", "Um, 25", "Oh, \u0915\u094d\u0930\u094b\u092e \u0916\u094b\u0932\u094b",
                                                          "M, \u0915\u094d\u0930\u094b\u092e \u0916\u094b\u0932\u094b", "Up up up",
                                                          "Help help help", "Jaldi jaldi jaldi", "Lauder, lauder, lauder.", "10, 10, 10", "Oh no",
                                                          "aao aao aao")],
                                       ("Wooo! Wooo!", ""), ("Beep. Beep. Beep.", ""), ("Ha ha ha", ""), ("Mmm, mmm.", "")])
def test_invented_phrases(text, kept):
    assert stt._strip_hallucination(text) == kept


# ---------- Groq

def seg(text, sure=-0.3, no_speech=0.0, ratio=1.0):
    return types.SimpleNamespace(text=text, avg_logprob=sure, no_speech_prob=no_speech, compression_ratio=ratio)


def groq(monkeypatch, first, second):
    prompts = []

    async def fake(wav, translate=False, prompt=None, language=None):
        prompts.append(prompt)
        return first if prompt == stt.prompt() else second

    monkeypatch.setattr(llm, "transcribe_groq", fake)
    monkeypatch.setattr(stt, "hinglish", lambda: True)
    monkeypatch.setattr(gate, "has_speech", lambda a: True)
    db.set_setting("voice.stt_provider", "groq")
    try:
        return asyncio.run(stt.transcribe(np.zeros(RATE, np.float32))), len(prompts)
    finally:
        db.set_setting("voice.stt_provider", "auto")


def test_groq_is_checked_the_same_way(monkeypatch):
    assert groq(monkeypatch, [seg(ECHO)], [seg("Thank you.")]) == (("", "groq"), 3)
    assert groq(monkeypatch, [seg("Chrome band kar do.")], [seg("Chrome band kar do")]) == (("Chrome band kar do.", "groq"), 2)
    assert groq(monkeypatch, [seg(" Hey Buddy, play Kabira.")], []) == (("Hey Buddy, play Kabira.", "groq"), 1)
    assert groq(monkeypatch, [seg("And then we left.", -1.4)], []) == (("", "groq"), 2)  # read again: nothing there
    assert groq(monkeypatch, [seg("And then we left.", -1.5)], []) == (("", "groq"), 1)
    assert groq(monkeypatch, [seg("Thanks for watching.", -0.7, no_speech=0.95)], []) == (("", "groq"), 1)


def test_groq_scores_are_read(monkeypatch):
    class Client:
        async def post(self, url, **kw):
            assert kw["data"]["response_format"] == "verbose_json"
            return types.SimpleNamespace(status_code=200, raise_for_status=lambda: None, json=lambda: {
                "text": "Open Chrome.", "segments": [{"text": " Open Chrome.", "avg_logprob": -0.4, "no_speech_prob": 0.1,
                                                      "compression_ratio": 0.8}]})

    monkeypatch.setattr(llm, "client", lambda: Client())
    monkeypatch.setattr(llm.security, "get_secret", lambda k: "test")
    monkeypatch.setattr(llm, "_cooldown", {})
    s = asyncio.run(llm.transcribe_groq(b""))
    assert stt._speech(s) == ("Open Chrome.", -0.4)
