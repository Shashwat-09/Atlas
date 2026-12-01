"""Atlas's sounds: clear but not loud (about -23 LUFS), never clipped, the same recipe in the core and the notch.
Nothing is played."""

import math
import re
import wave
import io
from pathlib import Path

import pytest

from buddy.voice import earcon

SOUND_TS = Path(__file__).resolve().parents[2] / "apps" / "island" / "src" / "lib" / "sound.ts"


@pytest.mark.parametrize("kind", earcon.SOUNDS)
def test_each_sound_is_about_minus_23_lufs_and_not_clipped(kind):
    s = earcon.render(kind)
    assert abs(earcon.loudness(s) - earcon.TARGET_LUFS) < 0.5
    assert -26 <= earcon.TARGET_LUFS <= -20  # a cue on every wake, not music-master loud
    assert earcon.peak(s) < earcon.PEAK_MAX
    assert 0.15 < s.shape[1] / earcon.RATE < 1.6  # short


def test_the_listen_chime_is_short_and_dry():
    # It plays into the open microphone: a long or ringing chime was taken for the start of the command.
    s = earcon.render("listen")
    assert s.shape[1] / earcon.RATE <= 0.3 and "listen" in earcon.DRY
    assert abs(earcon.LISTEN_S - s.shape[1] / earcon.RATE) < 0.02


def test_the_wake_grace_covers_the_chime():
    from buddy.voice import pipeline

    assert pipeline.WAKE_GRACE_S >= earcon.LISTEN_S + 0.4


def test_the_sounds_are_warm_with_a_soft_start():
    for kind in earcon.SOUNDS:
        d = earcon.dry(kind)
        # Soft attack: the first 5 ms stay well under the note's top.
        first = abs(d[:, : int(earcon.RATE * 0.005)]).max()
        assert first < 0.35 * abs(d).max()
        # Body: every note has a partial an octave below.
        assert (0.5, 0.5) in earcon.PARTIALS
    # Deeper than the old E6/A6 bip: nothing above 900 Hz is a fundamental.
    assert max(f for notes in earcon.NOTES.values() for _, f, *_ in notes) < 900


def test_the_room_is_short_and_has_unit_energy():
    ir = earcon.room()
    assert ir.shape == (2, int(earcon.RATE * earcon.ROOM_S))
    for ch in ir:
        assert math.isclose(float((ch * ch).sum()), 1.0, rel_tol=1e-6)
    assert not (ir[0] == ir[1]).all()  # a little different in each ear: width


def test_gain_matches_the_measured_loudness():
    for kind in earcon.SOUNDS:
        assert math.isclose(earcon.gain_for(kind), earcon.GAIN[kind], rel_tol=0.02)


def test_the_wav_is_stereo_16_bit():
    data = earcon.sound("done")
    with wave.open(io.BytesIO(data)) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (2, 2, earcon.RATE)


def test_sounds_off_plays_nothing(monkeypatch):
    played = []
    monkeypatch.setattr(earcon.db, "get_setting", lambda k: False if k == "sounds.enabled" else None)
    monkeypatch.setattr(earcon.threading, "Thread", lambda *a, **k: played.append(1))
    earcon.play("listen")
    assert not played


@pytest.mark.skipif(not SOUND_TS.exists(), reason="the notch's source isn't next to the core")
def test_the_notch_uses_the_same_recipe():
    ts = SOUND_TS.read_text(encoding="utf-8")

    def numbers(text):
        return [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", text)]

    gains = dict(re.findall(r"(\w+): (0\.\d+)", re.search(r"GAIN: Record<Kind, number> = \{(.*?)\}", ts).group(1)))
    assert {k: float(v) for k, v in gains.items()} == earcon.GAIN
    for kind, notes in earcon.NOTES.items():
        block = re.search(rf"\n  {kind}: \[(.*?)\],\n", ts).group(1)
        assert numbers(block) == [v for note in notes for v in note]
    assert numbers(re.search(r"const PARTIALS[^=]*= \[(.*?)\];", ts).group(1)) == [v for p in earcon.PARTIALS for v in p]
    for name in ("DETUNE_CENTS", "DETUNE_LEVEL", "ATTACK_S", "RELEASE_S", "ROOM_S", "ROOM_RT60", "WET"):
        assert float(re.search(rf"\b{name} = ([\d.]+)", ts).group(1)) == getattr(earcon, name)
    early = numbers(re.search(r"const EARLY[^=]*= \[(.*?)\];", ts, re.S).group(1))
    assert early == [v for ear in earcon.EARLY for tap in ear for v in tap]
    assert re.findall(r'"(\w+)"', re.search(r"const DRY: Kind\[\] = \[(.*?)\];", ts).group(1)) == list(earcon.DRY)
