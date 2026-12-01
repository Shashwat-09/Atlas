"""Atlas's short sounds: listen, done, needs you, timer and error.

The core plays "listen" (the notch's web view blocks audio until it is clicked, and the core knows the exact
moment recording starts); the notch plays the others with the same recipe (apps/island/src/lib/sound.ts), so
both sound alike. Keep NOTES, the partials, the room and GAIN the same in both files: a test compares them.

Each note is warm and round rather than a thin beep: a sine with a little 2nd and 3rd harmonic (a soft,
triangle-like edge), a sine an octave below for low-mid body, and a copy detuned by a few cents, left and right,
for width. A soft attack, an exponential decay and a short room (early reflections and a damped tail) finish it.
GAIN brings every sound to about -23 LUFS (loudest 400 ms) with the peak under -1 dBFS: clear over a laptop's
speakers, not music-master loud for a sound that plays on every wake.

"listen" is short (0.22 s) and dry (no room): it plays while the microphone is already recording, and a ringing
tail would be heard as speech after the wake grace (pipeline.WAKE_GRACE_S, set from LISTEN_S).
"""

from __future__ import annotations

import io
import logging
import math
import threading
import wave

import numpy as np

from .. import db

log = logging.getLogger("buddy.earcon")

RATE = 44100
TARGET_LUFS = -23.0
PEAK_MAX = 10 ** (-1 / 20)  # -1 dBFS

# (start s, frequency Hz, length s, level, decay time constant s)
NOTES: dict[str, list[tuple[float, float, float, float, float]]] = {
    # Rising fifth, C5 to G5: "go ahead, I'm listening". Lower and rounder than the old E6/A6 bip, and as short.
    "listen": [(0.0, 523.25, 0.12, 0.8, 0.05), (0.06, 783.99, 0.16, 1.0, 0.07)],
    # Falling E5 to C5, with G4 under the second note: settled, "finished".
    "done": [(0.0, 659.25, 0.30, 0.9, 0.12), (0.12, 523.25, 0.55, 1.0, 0.22), (0.12, 392.0, 0.55, 0.35, 0.22)],
    # Rising D5 to A5, with F#5 under it: a bright question, "needs you".
    "attention": [(0.0, 587.33, 0.28, 0.85, 0.12), (0.13, 880.0, 0.50, 1.0, 0.20), (0.13, 739.99, 0.50, 0.3, 0.20)],
    # Two soft E5 pulses, then A5 rings: "time's up".
    "timer": [(0.0, 659.25, 0.22, 0.9, 0.09), (0.24, 659.25, 0.22, 0.9, 0.09), (0.48, 880.0, 0.60, 1.0, 0.22)],
    # A4 down to F4, low and short: "that didn't work", without a harsh buzz.
    "error": [(0.0, 440.0, 0.26, 0.9, 0.12), (0.14, 349.23, 0.50, 1.0, 0.20)],
}
# Partials of every note: (frequency ratio, level). The octave below is the body.
PARTIALS = [(1.0, 1.0), (2.0, 0.18), (3.0, 0.06), (0.5, 0.5)]
DETUNE_CENTS, DETUNE_LEVEL = 4.0, 0.35  # the copy: up in the right ear, down in the left
ATTACK_S, RELEASE_S = 0.012, 0.03
ROOM_S, ROOM_RT60, WET = 0.45, 0.4, 0.25
# Early reflections (ms, level), a little different in each ear.
EARLY = ([(7, 0.5), (11, 0.4), (17, 0.32), (23, 0.25), (31, 0.2)],
         [(9, 0.5), (13, 0.4), (19, 0.32), (29, 0.25), (37, 0.2)])
# Sounds with no room: "listen" plays into the open microphone.
DRY = ("listen",)
# How long "listen" lasts (s): the voice pipeline ignores speech for a while after it starts.
LISTEN_S = max(s + d for s, _, d, _, _ in NOTES["listen"]) + 0.01
# Loudness: what brings each sound to TARGET_LUFS (measured with loudness(); see test_earcon.py).
GAIN = {"listen": 0.1406, "done": 0.0848, "attention": 0.0799, "timer": 0.0942, "error": 0.0871}


def _noise(seed: int, n: int) -> np.ndarray:
    """xorshift32 noise in [-1, 1): the same numbers as sound.ts, so the room sounds the same in the notch."""
    out = np.empty(n)
    x = seed & 0xFFFFFFFF
    for i in range(n):
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        out[i] = x / 2147483648.0 - 1.0
    return out


def room(rate: int = RATE) -> np.ndarray:
    """The room's impulse response, (2, n), unit energy per ear."""
    n = int(rate * ROOM_S)
    t = np.arange(n) / rate
    tau = ROOM_RT60 / 6.91
    ears = []
    for ch, seed in ((0, 0x1234567), (1, 0x7654321)):
        late = _noise(seed, n) * np.exp(-t / tau)
        late *= np.clip((t - 0.012) / 0.02, 0.0, 1.0)  # the tail builds up after the first reflections
        smooth = np.empty(n)  # damped: highs die first, which is what makes a room warm
        acc = 0.0
        for i in range(n):
            acc = 0.45 * late[i] + 0.55 * acc
            smooth[i] = acc
        ir = smooth * 0.35
        for ms, level in EARLY[ch]:
            ir[int(rate * ms / 1000)] += level
        ears.append(ir / math.sqrt(float(np.sum(ir * ir))))
    return np.array(ears)


def dry(kind: str, rate: int = RATE) -> np.ndarray:
    """The notes without the room, (2, n)."""
    notes = NOTES[kind]
    n = int(rate * (max(s + d for s, _, d, _, _ in notes) + 0.01))
    out = np.zeros((2, n))
    for start, freq, dur, level, decay in notes:
        m = int(rate * dur)
        t = np.arange(m) / rate
        env = np.exp(-np.maximum(t - ATTACK_S, 0.0) / decay)
        env *= np.where(t < ATTACK_S, 0.5 - 0.5 * np.cos(np.pi * t / ATTACK_S), 1.0)
        env *= np.where(t > dur - RELEASE_S, 0.5 + 0.5 * np.cos(np.pi * (t - (dur - RELEASE_S)) / RELEASE_S), 1.0)
        tone = sum(a * np.sin(2 * np.pi * freq * r * t) for r, a in PARTIALS)
        i = int(rate * start)
        for ch, sign in ((0, -1), (1, 1)):
            f2 = freq * 2 ** (sign * DETUNE_CENTS / 1200)
            out[ch, i:i + m] += level * env * (tone + DETUNE_LEVEL * np.sin(2 * np.pi * f2 * t))
    return out


def _convolve(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    n = len(a) + len(b) - 1
    size = 1 << (n - 1).bit_length()
    return np.fft.irfft(np.fft.rfft(a, size) * np.fft.rfft(b, size), size)[:n]


def render(kind: str, rate: int = RATE, gain: float | None = None) -> np.ndarray:
    """The finished sound, (2, n) floats. gain=None uses GAIN (the shipped loudness)."""
    d = dry(kind, rate)
    if kind in DRY:
        return d * (GAIN[kind] if gain is None else gain)
    ir = room(rate)
    wet = np.array([_convolve(d[ch], ir[ch]) for ch in (0, 1)])
    mix = wet * WET
    mix[:, :d.shape[1]] += d
    # Trim the inaudible end of the tail (below -70 dB of the peak).
    loud = np.nonzero(np.max(np.abs(mix), axis=0) > np.max(np.abs(mix)) * 10 ** (-70 / 20))[0]
    mix = mix[:, :loud[-1] + 1]
    return mix * (GAIN[kind] if gain is None else gain)


# ------------------------------------------------------------------ loudness (ITU-R BS.1770 K-weighting)

def _biquad(x: np.ndarray, b: tuple, a: tuple) -> np.ndarray:
    y = np.empty_like(x)
    x1 = x2 = y1 = y2 = 0.0
    b0, b1, b2 = (v / a[0] for v in b)
    a1, a2 = a[1] / a[0], a[2] / a[0]
    for i, v in enumerate(x):
        out = b0 * v + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, v, y1, out
        y[i] = out
    return y


def _k_weight(x: np.ndarray, rate: int) -> np.ndarray:
    # High shelf (+4 dB above about 1.7 kHz), then a high pass at about 38 Hz.
    big_a, w0 = 10 ** (4.0 / 40), 2 * math.pi * 1681.974450955533 / rate
    alpha = math.sin(w0) / (2 * (1 / math.sqrt(2)))
    c, s = math.cos(w0), 2 * math.sqrt(big_a) * alpha
    x = _biquad(x, (big_a * ((big_a + 1) + (big_a - 1) * c + s), -2 * big_a * ((big_a - 1) + (big_a + 1) * c),
                    big_a * ((big_a + 1) + (big_a - 1) * c - s)),
                ((big_a + 1) - (big_a - 1) * c + s, 2 * ((big_a - 1) - (big_a + 1) * c), (big_a + 1) - (big_a - 1) * c - s))
    w0 = 2 * math.pi * 38.13547087602444 / rate
    alpha, c = math.sin(w0) / (2 * 0.5003270373238773), math.cos(w0)
    return _biquad(x, ((1 + c) / 2, -(1 + c), (1 + c) / 2), (1 + alpha, -2 * c, 1 - alpha))


def loudness(sound: np.ndarray, rate: int = RATE) -> float:
    """The loudest 400 ms (momentary loudness, LUFS) of a (channels, n) sound. A sound shorter than 400 ms is
    measured over a 400 ms window."""
    z = np.array([_k_weight(ch, rate) ** 2 for ch in sound])
    win, hop = int(0.4 * rate), int(0.1 * rate)
    if z.shape[1] < win:
        z = np.pad(z, ((0, 0), (0, win - z.shape[1])))
    best = max(float(np.sum(np.mean(z[:, i:i + win], axis=1))) for i in range(0, z.shape[1] - win + 1, hop))
    return -0.691 + 10 * math.log10(max(best, 1e-12))


def peak(sound: np.ndarray) -> float:
    """Sample peak, 4x oversampled (so peaks between samples count too)."""
    n = sound.shape[1]
    up = np.array([np.fft.irfft(np.fft.rfft(ch), n * 4) * 4 for ch in sound])
    return float(max(np.max(np.abs(sound)), np.max(np.abs(up))))


def gain_for(kind: str, rate: int = RATE) -> float:
    """The gain that brings a sound to TARGET_LUFS (used to set GAIN)."""
    raw = render(kind, rate, gain=1.0)
    return 10 ** ((TARGET_LUFS - loudness(raw, rate)) / 20)


def wav_bytes(sound: np.ndarray, rate: int = RATE) -> bytes:
    pcm = (np.clip(sound, -1.0, 1.0) * 32767).round().astype("<i2").T.tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(sound.shape[0])
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


# ------------------------------------------------------------------ playing

SOUNDS = tuple(NOTES)
_cache: dict[str, bytes] = {}
_lock = threading.Lock()


def sound(kind: str) -> bytes:
    """The WAV for a kind, made once (about 30 ms)."""
    with _lock:
        if kind not in _cache:
            _cache[kind] = wav_bytes(render(kind))
        return _cache[kind]


def play(kind: str = "listen") -> None:
    """Play without blocking the caller. Silent if sounds are turned off in Settings."""
    if db.get_setting("sounds.enabled") is False or kind not in NOTES:
        return

    def run() -> None:
        try:
            import winsound

            winsound.PlaySound(sound(kind), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        except Exception:
            log.debug("earcon failed", exc_info=True)

    threading.Thread(target=run, daemon=True, name="earcon").start()
