"""Is there speech in a recording at all? Asked before every transcription.

Whisper writes words for a fan, a keyboard or silence, and with a prompt it writes the prompt. The same
voice detector that ends recordings (Silero, about 15 ms for a command) says whether anybody spoke.

It errs towards yes: a missed command is worse than a wasted transcription, and noise that does sound like a
voice (a tune, a hum) is left to the checks on the words (stt.py).
"""

from __future__ import annotations

import logging
import threading
from typing import Any

import numpy as np

from .. import models

log = logging.getLogger("buddy.gate")

RATE, BLOCK = 16000, 512
# Measured on 250 synthetic Indian and US clips at -36 dBFS over noise at -56: 0.3 and 0.06 miss none of them
# ("Buddy" alone too), the 0.5 and 0.15 of the voice loop miss 4. White, fan and rumble noise pass neither.
THRESHOLD, MIN_SPEECH_S = 0.3, 0.06
TARGET_PEAK, MAX_GAIN = 0.5, 100.0
SILENCE_PEAK = 1e-4

_lock = threading.Lock()
_vad: Any = None


def _detector() -> Any:
    global _vad
    if _vad is None:
        import sherpa_onnx

        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(models.vad_path())
        cfg.silero_vad.threshold = THRESHOLD
        cfg.silero_vad.min_silence_duration = 0.25
        cfg.silero_vad.min_speech_duration = MIN_SPEECH_S
        cfg.sample_rate = RATE
        cfg.num_threads = 1
        _vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=30)
    return _vad


def _heard(blocks: np.ndarray, peak: float) -> bool:
    gain = float(np.clip(TARGET_PEAK / peak, 1.0, MAX_GAIN))
    vad = _detector()
    vad.reset()
    try:
        for b in blocks:
            vad.accept_waveform(np.clip(b * gain, -1.0, 1.0).astype(np.float32))
            if vad.is_speech_detected() or not vad.empty():
                return True
        vad.flush()
        return not vad.empty()
    finally:
        vad.reset()


def has_speech(samples: np.ndarray) -> bool:
    """True when somebody speaks in the recording, and when that can't be told (no model)."""
    if not len(samples):
        return False
    try:
        if not models.vad_path().exists():
            return True
        x = np.asarray(samples, dtype=np.float32)
        x = np.concatenate([x, np.zeros(-len(x) % BLOCK, np.float32)]).reshape(-1, BLOCK)
        peaks = np.abs(x).max(axis=1)
        if peaks.max() < SILENCE_PEAK:
            return False
        with _lock:
            # Raised to the level of most of the sound, so a key click doesn't keep quiet speech down;
            # else to its loudest part, so one short word in a long recording isn't raised out of shape.
            return _heard(x, max(float(np.percentile(peaks, 95)), SILENCE_PEAK)) or _heard(x, float(peaks.max()))
    except Exception:
        log.exception("speech check failed; transcribing anyway")
        return True
