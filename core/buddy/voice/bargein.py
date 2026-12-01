"""Talking over Atlas: while it speaks, a quarter second of real speech from the user stops it and starts a
recording, with no wake word.

The hard part is Atlas's own voice: laptop speakers are loud in the laptop's microphone, and to a voice detector
an echo is speech. So two checks must agree, block by block (32 ms), for BARGE_SPEECH_S in a row:

- Silero says it is speech (on the levelled audio, as voice/gate.py does), and
- the microphone is clearly louder than Atlas's own voice alone would make it. How much of Atlas's voice reaches
  the microphone is measured in the first half second of every answer (the user is listening then, not talking):
  the ratio of what the microphone hears to what the speakers play. With the Windows voice the speakers' level
  isn't known, so the microphone's own level in that half second is the yardstick.

That half second starts when Atlas's voice is really in the room: the microphone clearly above the room's own
noise (and, with the natural voice, the speakers playing). The Windows voice says "playing" before its sound starts,
and Bluetooth speakers lag: a window measured on the room alone made every answer stop itself. Until then, and
until enough of the window held Atlas's voice, nothing counts as the user talking.

A transcript that is Atlas's own words (is_echo: runs of its words, not single common ones) is dropped afterwards,
and the rest of the answer is said. A "stop" after a word or two of the echo (after_echo) still stops it.
"""

from __future__ import annotations

import collections
import difflib
import logging
import math
import re
import threading
from typing import Any

import numpy as np

log = logging.getLogger("buddy.bargein")

RATE, BLOCK = 16000, 512
BARGE_SPEECH_S = 0.25   # continuous speech that counts as the user talking
CALIBRATE_S = 0.5       # at the start of each answer: how loud Atlas's own voice is in the microphone
MARGIN = 2.0            # the user's voice: this much louder (+6 dB) than Atlas's echo alone
LOUD_SHARE = 0.625      # of the blocks in the quarter second: a quiet syllable or a loud echo doesn't break a run
MIN_RMS = 0.003         # about -50 dBFS: quieter than this is never the user talking to Atlas
REF_FLOOR = 0.005       # the speakers play something
PRIOR_RATIO = 0.6       # before anything is measured: assume a loud echo
PRIOR_LEVEL = 0.05      # the same, without a reference (Windows voice): the microphone at -26 dBFS
ONSET = 3.0             # Atlas's voice is in the room once the microphone is this much (+10 dB) above the room
ECHO_BLOCKS = 5         # blocks of the measuring window that must hold Atlas's voice before anything counts
CALIBRATE_MAX_S = 1.5   # ... measured for at most this long (a quiet answer with long pauses)
ONSET_WAIT_S = 2.5      # no sound above the room by then: the speakers are too quiet to be heard; go by earlier answers
ECHO_SHARE = 0.75       # a transcript with this share of its words in runs of Atlas's own is Atlas's own voice
ECHO_RUN = 2            # words in a row, as Atlas said them, that are its voice rather than a word the user reused

_N = math.ceil(BARGE_SPEECH_S * RATE / BLOCK)


class BargeIn:
    """Fed every microphone block while Atlas's voice is playing; accept() says when the user talks over it."""

    def __init__(self, vad: Any) -> None:
        self.vad = vad
        self.known_ratio: float | None = None  # what earlier answers measured (with a reference)
        self.known_level: float | None = None  # the same, without one
        self.reset()

    def reset(self, room: float | None = None) -> None:
        """A new answer starts playing. room: how loud the microphone was just before it (its noise floor)."""
        self.t = 0.0
        self.room = room
        self.onset: float | None = None  # audio time at which Atlas's voice was first heard
        self.samples: list[float] = []
        self.heard = 0  # blocks of the measuring window that held Atlas's voice
        self.ref_mode: bool | None = None
        self.g: float | None = None
        self.run: collections.deque = collections.deque(maxlen=_N)
        try:
            self.vad.reset()
        except Exception:
            log.debug("vad reset failed", exc_info=True)

    def _audible(self) -> float:
        """A block louder than this holds Atlas's voice, not just the room."""
        return max(ONSET * self.room, MIN_RMS) if self.room else MIN_RMS

    def accept(self, raw: np.ndarray, levelled: np.ndarray, ref: float | None) -> bool:
        self.t += len(raw) / RATE
        rms = float(np.sqrt(np.mean(raw * raw))) if len(raw) else 0.0
        self.vad.accept_waveform(np.asarray(levelled, dtype=np.float32))
        speech = bool(self.vad.is_speech_detected())
        if hasattr(self.vad, "empty"):
            while not self.vad.empty():  # the detector keeps whole segments: not needed here
                self.vad.pop()
        if self.ref_mode is None:
            self.ref_mode = ref is not None
        if self.g is None:
            audible = rms > self._audible() and (ref is None or ref > REF_FLOOR)
            if self.onset is None:
                if audible:
                    self.onset = self.t - len(raw) / RATE
                elif self.t > ONSET_WAIT_S:
                    self.g = self._settle()  # never heard: the speakers are too quiet to matter
                if self.onset is None:
                    return False
            since = self.t - self.onset
            if ref is None:
                self.samples.append(rms)
            elif ref > REF_FLOOR:
                self.samples.append(rms / ref)
            self.heard += audible
            if since < CALIBRATE_S or (self.heard < ECHO_BLOCKS and since < CALIBRATE_MAX_S):
                return False
            self.g = self._settle()
            return False
        echo = self.g * (ref if self.ref_mode and ref is not None else 1.0)
        loud = rms > max(MARGIN * echo, MIN_RMS)
        self.run.append((speech, loud))
        # The quarter second starts where the user's voice does: its first block stands out from the echo.
        return (len(self.run) == _N and self.run[0][1] and all(s for s, _ in self.run)
                and sum(1 for _, x in self.run if x) >= math.ceil(LOUD_SHARE * _N))

    def _settle(self) -> float:
        """How much of Atlas's voice the microphone hears, from the half second just measured. A window that held
        too little of it says nothing: earlier answers, or a loud echo, are assumed instead."""
        enough = len(self.samples) >= 5 and self.heard >= ECHO_BLOCKS
        if self.ref_mode:
            if enough:
                g = float(np.percentile(self.samples, 95))
                self.known_ratio = g if self.known_ratio is None else 0.5 * (g + self.known_ratio)
                return max(g, 0.5 * self.known_ratio)
            return self.known_ratio or PRIOR_RATIO
        if enough:
            g = float(np.percentile(self.samples, 95))
            self.known_level = g if self.known_level is None else 0.5 * (g + self.known_level)
            return max(g, 0.5 * self.known_level)
        return self.known_level or PRIOR_LEVEL


_vad_lock = threading.Lock()


def silero() -> Any:
    """A voice detector of its own, tuned to react within a tenth of a second."""
    import sherpa_onnx

    from .. import models

    with _vad_lock:
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(models.vad_path())
        cfg.silero_vad.threshold = 0.5
        cfg.silero_vad.min_silence_duration = 0.1
        cfg.silero_vad.min_speech_duration = 0.1
        cfg.sample_rate = RATE
        cfg.num_threads = 1
        return sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=120)  # an answer is one long "segment"


# ------------------------------------------------------------------ was it Atlas's own voice?

def _words(text: str) -> list[str]:
    try:
        from ..router.hinglish import transliterate

        text = transliterate(text)
    except Exception:
        log.debug("transliteration failed", exc_info=True)
    try:  # "30" in the answer is "thirty" in the transcript, or the other way round
        from .phonemes import number_words

        text = re.sub(r"\d+", lambda m: f" {number_words(int(m[0]))} " if len(m[0]) < 10 else m[0], text)
    except Exception:
        log.debug("numbers not spelled", exc_info=True)
    return re.findall(r"[a-z0-9]+", text.lower())


def _close(a: str, b: str) -> bool:
    return a == b or (len(a) >= 4 and len(b) >= 4 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)


# Words anybody uses: in the user's own sentence they say nothing about whose voice it was.
_COMMON = frozenset("""
a an the is am are was were be been being it its it's this that these those there here of in on at to for from by
with about into over as and or but so if then than i me my you your he she his her we our they them their us do does
did done has have had will would can could shall should may might must not no yes ok okay oh uh um hmm just also too
very now please hai hain ka ki ke ko se mein me main par pe aur to bhi ye yeh wo woh ek kya na ho tha thi the
""".split())


def _counts(w: str) -> bool:
    """A word that tells the user's sentence from Atlas's: not a common one, and not one or two letters."""
    return w not in _COMMON and (len(w) >= 3 or w.isdigit())


def _covered(h: list[str], s: list[str]) -> list[bool]:
    """For each heard word: whether it is part of a run of words Atlas said, in the order it said them
    (ECHO_RUN in a row, or the whole transcript when it is shorter)."""
    same = [[w == x or _close(w, x) for x in s] for w in h]
    need = min(ECHO_RUN, len(h))
    cov = [False] * len(h)
    for i in range(len(h)):
        for j in range(len(s)):
            k = 0
            while i + k < len(h) and j + k < len(s) and same[i + k][j + k]:
                k += 1
            if k >= need:
                for x in range(i, i + k):
                    cov[x] = True
    return cov


def is_echo(heard: str, said: str, share: float = ECHO_SHARE) -> bool:
    """Whether a transcript is Atlas's own voice, picked up by the microphone: its telling words come in runs of
    what Atlas was saying. Words the user reuses ("the weather in ... Mumbai") don't make it so."""
    h, s = _words(heard), _words(said)
    if not h or not s:
        return False
    cov = _covered(h, s)
    telling = [c for w, c in zip(h, cov) if _counts(w)]
    if not telling:
        return all(cov)  # only little words: Atlas's if it said them so
    return sum(telling) / len(telling) >= share


def after_echo(heard: str, said: str) -> str:
    """The transcript without the words of Atlas's own voice it starts with (the recording begins half a second
    before the user spoke): "in the evening. Stop." is "Stop."."""
    tokens = heard.split()
    per = [_words(t) for t in tokens]
    h, s = [w for p in per for w in p], _words(said)
    if not h or not s:
        return heard.strip()
    cov = _covered(h, s)
    lead = 0
    while lead < len(h) and cov[lead]:
        lead += 1
    n = used = 0
    for p in per:
        if used + len(p) > lead:
            break
        used += len(p)
        n += 1
    return " ".join(tokens[n:])
