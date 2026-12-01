"""Choosing and loading the on-laptop speech model, with a fake Whisper (no GPU or download)."""

import sys
import types

import numpy as np
import pytest

from buddy import db
from buddy.voice import stt


class FakeSegment:
    def __init__(self, text):
        self.text = text


@pytest.fixture
def fake_whisper(monkeypatch):
    loaded = []
    monkeypatch.setattr(stt, "hinglish", lambda: False)  # these test the "auto" language; see below for Hinglish

    class WhisperModel:
        broken = set()

        def __init__(self, name, device, **kw):
            if (name, device) in WhisperModel.broken:
                raise RuntimeError(f"can't load {name} on {device}")
            self.name, self.device = name, device
            loaded.append((name, device))

        guess = ("en", 0.99)  # what language detection says

        def transcribe(self, samples, **kw):
            lang = kw.get("language")
            text = f"{self.name}:{kw.get('task', 'transcribe')}" + (f":{lang}" if lang else "")
            info = types.SimpleNamespace(language=WhisperModel.guess[0], language_probability=WhisperModel.guess[1])
            return [FakeSegment(text)], info

    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=WhisperModel))
    monkeypatch.setattr(stt, "_add_cuda_dll_dirs", lambda: None)
    monkeypatch.setattr(stt, "_cuda_devices", lambda: 1)
    monkeypatch.setattr(stt, "_models", {})
    return WhisperModel, loaded


def test_no_gpu_skips_the_big_model(fake_whisper, monkeypatch):
    # A PC without an NVIDIA GPU must not download large-v3-turbo just to find it can't run it.
    model, loaded = fake_whisper
    model.broken = {("small", "cuda")}
    monkeypatch.setattr(stt, "_cuda_devices", lambda: 0)
    db.set_setting("voice.local_stt_model", "large-v3-turbo")
    db.set_setting("voice.translate_to_english", False)
    assert stt._local(np.zeros(100, dtype=np.float32)) == "small:transcribe"
    assert loaded == [("small", "cpu")]


def test_uses_the_chosen_model_on_the_gpu(fake_whisper):
    db.set_setting("voice.local_stt_model", "large-v3-turbo")
    db.set_setting("voice.translate_to_english", False)
    assert stt._local(np.zeros(100, dtype=np.float32)) == "large-v3-turbo:transcribe"
    assert fake_whisper[1] == [("large-v3-turbo", "cuda")]


def test_big_model_that_fails_falls_back_to_small(fake_whisper):
    model, loaded = fake_whisper
    model.broken = {("large-v3-turbo", "cuda")}
    db.set_setting("voice.local_stt_model", "large-v3-turbo")
    db.set_setting("voice.translate_to_english", False)
    assert stt._local(np.zeros(100, dtype=np.float32)) == "small:transcribe"
    stt._local(np.zeros(100, dtype=np.float32))
    assert loaded == [("small", "cuda")]  # tried once, then remembered


def test_small_falls_back_to_the_cpu(fake_whisper):
    model, loaded = fake_whisper
    model.broken = {("small", "cuda")}
    db.set_setting("voice.local_stt_model", "small")
    db.set_setting("voice.translate_to_english", False)
    assert stt._local(np.zeros(100, dtype=np.float32)) == "small:transcribe"
    assert loaded == [("small", "cpu")]


def test_translation_uses_small_not_turbo(fake_whisper):
    db.set_setting("voice.local_stt_model", "large-v3-turbo")
    db.set_setting("voice.translate_to_english", True)
    try:
        assert stt._local(np.zeros(100, dtype=np.float32)) == "small:translate"
    finally:
        db.set_setting("voice.translate_to_english", False)


def test_unsure_non_english_guess_is_read_again_as_english(fake_whisper):
    model, _ = fake_whisper
    db.set_setting("voice.local_stt_model", "large-v3-turbo")
    db.set_setting("voice.translate_to_english", False)
    model.guess = ("hi", 0.55)  # short "Buddy" came back as Hindi
    assert stt._local(np.zeros(100, dtype=np.float32)) == "large-v3-turbo:transcribe:en"


def test_confident_other_language_is_kept(fake_whisper):
    model, _ = fake_whisper
    db.set_setting("voice.local_stt_model", "large-v3-turbo")
    db.set_setting("voice.translate_to_english", False)
    model.guess = ("hi", 0.95)
    assert stt._local(np.zeros(100, dtype=np.float32)) == "large-v3-turbo:transcribe"


def test_hinglish_reads_everything_as_english_with_examples_and_names(fake_whisper, monkeypatch):
    model, _ = fake_whisper
    monkeypatch.setattr(stt, "hinglish", lambda: True)
    db.set_setting("voice.local_stt_model", "large-v3-turbo")
    db.set_setting("voice.translate_to_english", False)
    db.set_setting("voice.names", ["Shashwat"])
    seen = {}
    real = model.transcribe
    monkeypatch.setattr(model, "transcribe", lambda self, a, **kw: seen.update(kw) or real(self, a, **kw))
    model.guess = ("hi", 0.95)
    try:
        assert stt._local(np.zeros(100, dtype=np.float32)) == "large-v3-turbo:transcribe:en"
    finally:
        db.set_setting("voice.names", [])
    assert seen["temperature"] == 0.0 and "kholo" in seen["initial_prompt"] and "Shashwat" in seen["initial_prompt"]


def test_noise_written_as_words_is_dropped():
    seg = lambda text, p, c=1.0: types.SimpleNamespace(text=text, avg_logprob=p, compression_ratio=c)
    assert stt._speech_text([seg("So, let's go.", -1.6)]) == ""
    assert stt._speech_text([seg(" Open Chrome.", -0.4), seg("Puh, Puh, Puh", -0.1, 20)]) == "Open Chrome."


def test_the_prompt_survives_missing_names(monkeypatch):
    from buddy import names

    monkeypatch.setattr(names, "hint_words", lambda n: 1 / 0)
    assert stt.prompt() == stt.HINGLISH_PROMPT
