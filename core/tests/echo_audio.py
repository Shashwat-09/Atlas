"""Synthesized speech for the barge-in tests: Buddy's answer as the speakers play it, its echo in the laptop's
microphone, and the user talking over it. Windows voices write to a file (nothing is played aloud)."""

from __future__ import annotations

import functools
import os
import tempfile
import wave

import numpy as np

RATE = 16000
BUDDY_LINES = [
    "Here is the weather for today. It is sunny in Mumbai with a high of thirty two degrees, "
    "and the evening should stay clear. Tomorrow looks much the same, with a little more wind near the sea.",
    "I found three songs by Arijit Singh. Playing Kesariya on Spotify now. Say next to skip it, "
    "or ask me to play something else whenever you like.",
]
USER_LINES = ["No wait, stop that and open YouTube instead please", "Buddy, play the next song please"]


def sapi_available() -> bool:
    try:
        import pythoncom  # noqa: F401
        import win32com.client  # noqa: F401
        return os.name == "nt"
    except Exception:
        return False


@functools.lru_cache(maxsize=16)
def _synth(text: str, voice_index: int) -> np.ndarray:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    path = os.path.join(tempfile.gettempdir(), f"buddy-echo-{os.getpid()}-{voice_index}-{abs(hash(text))}.wav")
    stream = win32com.client.Dispatch("SAPI.SpFileStream")
    fmt = win32com.client.Dispatch("SAPI.SpAudioFormat")
    fmt.Type = 18  # 16 kHz, 16 bit, mono
    stream.Format = fmt
    stream.Open(path, 3)
    v = win32com.client.Dispatch("SAPI.SpVoice")
    voices = v.GetVoices()
    v.Voice = voices.Item(voice_index % voices.Count)
    v.AudioOutputStream = stream
    v.Speak(text)
    stream.Close()
    with wave.open(path) as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    os.remove(path)
    x = pcm.astype(np.float32) / 32768
    return x / max(float(np.abs(x).max()), 1e-6)


def buddy_says(i: int = 0) -> np.ndarray:
    """Buddy's answer as it leaves the speakers: peak at -3 dBFS."""
    return (_synth(BUDDY_LINES[i % len(BUDDY_LINES)], 0) * 0.7).astype(np.float32)


def user_says(i: int = 0) -> np.ndarray:
    """The user's words in another voice, peak 1.0 (scaled by mix_at)."""
    return _synth(USER_LINES[i % len(USER_LINES)], 1).copy()


def room_echo(played: np.ndarray, peak_dbfs: float, delay_s: float = 0.04, seed: int = 0) -> np.ndarray:
    """What the laptop's microphone hears of its own speakers: delayed, with a short room reverb, at a peak level."""
    rng = np.random.default_rng(seed)
    n = int(0.3 * RATE)
    tail = rng.normal(0, 1, n) * np.exp(-np.arange(n) / (0.06 * RATE)) * 0.12
    ir = np.concatenate([np.zeros(int(delay_s * RATE)), [1.0], tail])
    y = np.convolve(played, ir)[: len(played) + int(0.4 * RATE)]
    return (y / max(float(np.abs(y).max()), 1e-6) * 10 ** (peak_dbfs / 20)).astype(np.float32)


def mix_at(mic: np.ndarray, voice: np.ndarray, at_s: float, peak_dbfs: float) -> np.ndarray:
    """The user starts talking at at_s, at a peak level."""
    start = int(at_s * RATE)
    out = np.concatenate([mic, np.zeros(max(0, start + len(voice) - len(mic)), np.float32)])
    out[start:start + len(voice)] += voice * 10 ** (peak_dbfs / 20)
    return out.astype(np.float32)


def with_noise(x: np.ndarray, dbfs: float = -60, seed: int = 3) -> np.ndarray:
    return (x + np.random.default_rng(seed).normal(0, 10 ** (dbfs / 20), len(x))).astype(np.float32)
