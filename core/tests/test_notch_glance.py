"""The notch's glance (weather and a quick timer) and Atlas's voice (a woman's voice by default, a sample per voice
only on a press). Every HTTP call goes to an httpx.MockTransport; nothing is played."""

import asyncio
import json
import time

import httpx
import pytest

from buddy import api, config, db, weather
from buddy.tools import research
from buddy.voice import tts

J1 = {
    "current_condition": [{"temp_C": "29", "FeelsLikeC": "32", "weatherDesc": [{"value": "Haze "}], "weatherCode": "143",
                           "humidity": "60", "windspeedKmph": "9"}],
    "nearest_area": [{"areaName": [{"value": "Pune"}], "region": [{"value": "Maharashtra"}]}],
    "weather": [{"date": "2026-12-01", "maxtempC": "31", "mintempC": "17",
                 "hourly": [{"chanceofrain": "0"}, {"chanceofrain": "20"}]}],
}


@pytest.fixture
def wttr(monkeypatch):
    asked = []
    state = {"status": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        if state["status"] != 200:
            return httpx.Response(state["status"], headers={"content-type": "text/plain"}, content=b"busy")
        return httpx.Response(200, headers={"content-type": "application/json"}, content=json.dumps(J1).encode())

    monkeypatch.setattr(research, "_resolve", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(research, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(research, "home_place", lambda: "")
    monkeypatch.setattr(weather, "_cache", {"data": None, "at": 0.0, "failed_at": 0.0, "place": None})
    monkeypatch.setattr(weather, "_lock", asyncio.Lock())
    return asked, state


def test_weather_is_read_from_wttr_and_kept_for_half_an_hour(wttr, monkeypatch):
    asked, state = wttr
    w = asyncio.run(api._handle_client_msg(None, {"type": "weather.now"}, "notch"))["weather"]
    assert (w["temp_c"], w["desc"], w["place"], w["high_c"], w["low_c"], w["rain_pct"]) == (29, "Haze", "Pune", 31, 17, 20)
    assert asked == ["https://wttr.in/?format=j1"]
    asyncio.run(weather.now())
    assert len(asked) == 1  # cached
    # Later, wttr.in is down: the last answer is still shown, and it isn't asked again for a while.
    real = time.time
    monkeypatch.setattr(weather.time, "time", lambda: real() + weather.FRESH_S + 5)
    state["status"] = 503
    assert asyncio.run(weather.now())["temp_c"] == 29 and len(asked) == 2
    asyncio.run(weather.now())
    assert len(asked) == 2


def test_weather_for_the_remembered_city(wttr, monkeypatch):
    asked, _ = wttr
    monkeypatch.setattr(research, "home_place", lambda: "New Delhi")
    asyncio.run(weather.now())
    assert asked == ["https://wttr.in/New%20Delhi?format=j1"]


def test_no_weather_when_it_was_never_reached(wttr):
    _, state = wttr
    state["status"] = 500
    assert asyncio.run(weather.now()) is None
    assert weather.parse("not json") is None and weather.parse("{}") is None


def test_a_quick_timer_from_the_notch(monkeypatch):
    events = []

    async def emit(t, p=None):
        events.append(t)

    monkeypatch.setattr(api.bus, "emit", emit)
    before = {t["id"] for t in db.timer_list()}
    out = asyncio.run(api._handle_client_msg(None, {"type": "timer.add", "payload": {"seconds": 300, "label": "Tea"}}, "notch"))
    new = [t for t in db.timer_list() if t["id"] not in before]
    assert out == {"ok": True} and len(new) == 1 and new[0]["label"] == "Tea"
    assert 295 < new[0]["fires_at"] - time.time() <= 300 and events == ["notes.state"]
    bad = asyncio.run(api._handle_client_msg(None, {"type": "timer.add", "payload": {"seconds": 0}}, "notch"))
    assert "error" in bad
    db.timer_cancel(new[0]["id"])


# ------------------------------------------------------------------ Atlas's voice

def test_atlas_is_a_woman_with_an_indian_voice_by_default():
    assert config.DEFAULTS["voice.tts_voice"] == "hf_alpha" == config.DEFAULTS["voice.tts_hindi_voice"]
    assert tts.DEFAULT_VOICE == tts.DEFAULT_HINDI_VOICE == "hf_alpha"
    assert tts.FEMALE_VOICES[0] == "hf_alpha" and tts.ENGLISH_VOICES[: len(tts.FEMALE_VOICES)] == tts.FEMALE_VOICES
    assert set(tts.FEMALE_VOICES + tts.MALE_VOICES) <= set(tts.VOICES)
    assert all(v[1] == "f" for v in tts.FEMALE_VOICES) and all(v[1] == "m" for v in tts.MALE_VOICES)
    assert "Atlas" in api.VOICE_SAMPLES["en"] and "Buddy" not in api.VOICE_SAMPLES["hi"]


def test_a_chosen_voice_is_never_changed_and_af_heart_gets_an_offer_once():
    db.set_setting("voice.female_default_done", False)
    db.x("DELETE FROM settings WHERE key='voice.tts_voice'")
    # Never picked: the new default applies by itself, nothing stored, no notice.
    assert tts.adopt_female_default() is False and db.get_setting("voice.tts_voice") == "hf_alpha"
    db.set_setting("voice.female_default_done", False)
    db.set_setting("voice.tts_voice", "af_heart")  # picked on purpose: kept, and the new voice offered once
    assert tts.adopt_female_default() is True and db.get_setting("voice.tts_voice") == "af_heart"
    assert tts.adopt_female_default() is False and db.get_setting("voice.tts_voice") == "af_heart"
    db.set_setting("voice.female_default_done", False)
    db.set_setting("voice.tts_voice", "bf_emma")  # the owner's own pick is never changed
    assert tts.adopt_female_default() is False and db.get_setting("voice.tts_voice") == "bf_emma"
    db.set_setting("voice.tts_voice", "hf_alpha")


def test_every_voice_speaks_at_the_same_level():
    import numpy as np

    rate = 24000
    t = np.arange(rate) / rate
    hot = (0.4 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    hot[100] = 0.99  # a peak near 0 dBFS, like hf_beta
    quiet = (0.08 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    for s in (hot, quiet):
        out = tts.level(s, rate)
        assert abs(tts.active_level_db(out, rate) - tts.LEVEL_DB) < 0.5
        assert float(np.max(np.abs(out))) <= tts.PEAK_MAX + 1e-6
    silent = np.zeros(rate, dtype=np.float32)
    assert (tts.level(silent, rate) == silent).all()


def test_play_sample_says_it_in_that_voice_only_when_pressed(monkeypatch):
    said = []

    class FakeSpeaker:
        def say(self, text, voice=None):
            said.append((text, voice))

        def stop(self):
            pass

    class Voice:
        speaker = FakeSpeaker()

    monkeypatch.setitem(api.STATE, "voice", Voice)
    asyncio.run(api._handle_client_msg(None, {"type": "voice.preview", "payload": {"voice": "bf_emma"}}, "settings"))
    asyncio.run(api._handle_client_msg(None, {"type": "voice.preview", "payload": {"voice": "nobody", "lang": "hi"}}, "settings"))
    assert said == [(api.VOICE_SAMPLES["en"], "bf_emma"), (api.VOICE_SAMPLES["hi"], None)]
    out = asyncio.run(api._handle_client_msg(None, {"type": "voice.voices"}, "settings"))
    assert out["female"][0] == "hf_alpha"


def test_a_voice_for_one_sample_does_not_change_the_setting():
    class Engine:
        calls = []

        def ready(self):
            return True

        load_error = None

        def load(self):
            pass

        def synth(self, text, lang, voice, speed=1.0):
            Engine.calls.append(voice)
            raise RuntimeError("no sound in tests")

    s = tts.Speaker(engine_=Engine())
    s._speak_windows = lambda text, gen: None
    s._speak("Hello there.", s._gen, "af_bella")
    s._speak("Hello there.", s._gen)
    assert Engine.calls == ["af_bella", db.get_setting("voice.tts_voice")]


def test_the_windows_fallback_picks_a_woman():
    class Tok:
        def __init__(self, name, gender):
            self.name, self.gender = name, gender

        def GetDescription(self):
            return self.name

        def GetAttribute(self, key):
            return self.gender

    class Tokens:
        def __init__(self, toks):
            self.toks, self.Count = toks, len(toks)

        def Item(self, i):
            return self.toks[i]

    class Sapi:
        Voice = None

        def __init__(self, toks):
            self.toks = toks

        def GetVoices(self):
            return Tokens(self.toks)

    s = Sapi([Tok("Microsoft David Desktop", "Male"), Tok("Microsoft Zira Desktop", "Female"),
              Tok("Microsoft Heera Desktop", "Female")])
    assert tts.pick_windows_voice(s) == "Microsoft Heera Desktop" and s.Voice.name.endswith("Heera Desktop")
    s = Sapi([Tok("Microsoft David Desktop", "Male"), Tok("Contoso Asha", "Female")])
    assert tts.pick_windows_voice(s) == "Contoso Asha"
    assert tts.pick_windows_voice(Sapi([Tok("Microsoft David Desktop", "Male")])) == ""
