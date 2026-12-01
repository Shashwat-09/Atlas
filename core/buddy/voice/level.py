"""Brings quiet speech up to a normal level for the wake-word spotter and the voice detector.

The spotter was trained on speech at a normal level. Measured with Indian-English voices at
-36 dBFS (someone talking from across the room): 51 of 113 wake words caught as they are, and
92 of 113 raised by 20 dB. A lower detection threshold made no difference at all.

The voice detector gains even more: with the same quiet speech over a fan it noticed 7 of 40 commands,
and 39 of 40 raised. Noise alone was never called speech.

Only their copy of the sound is changed; what is recorded and transcribed is not.
"""

from __future__ import annotations

import numpy as np

TARGET_PEAK = 0.25   # -12 dBFS: where speech close to the laptop already is
MAX_GAIN = 20.0      # +26 dB
NOISE_CEILING = 0.02  # room noise (rms) is never raised above -34 dBFS
PEAK_FALL = 0.985    # per 32 ms block: the remembered loudness halves in about 1.5 s
NOISE_RISE = 1.01    # per block: the noise floor creeps up slowly and drops at once


class Leveller:
    def __init__(self) -> None:
        self.peak = TARGET_PEAK
        self.noise = 1e-3
        self.gain = 1.0

    def __call__(self, block: np.ndarray) -> np.ndarray:
        if not len(block):
            return block
        peak = float(np.abs(block).max())
        rms = float(np.sqrt(np.mean(block * block)))
        # The whole block is known before it is played on, so a loud start is never clipped.
        self.peak = max(peak, self.peak * PEAK_FALL, 1e-4)
        self.noise = min(max(rms, 1e-5), self.noise * NOISE_RISE)
        want = min(TARGET_PEAK / self.peak, MAX_GAIN, NOISE_CEILING / self.noise)
        want = max(want, 1.0)
        if peak * want > 1.0:
            want = max(1.0, 1.0 / peak)
        # Down at once, up gradually, and no step inside the block.
        start = min(self.gain, want) if want < self.gain else self.gain
        end = want if want < self.gain else min(want, self.gain * 1.15)
        self.gain = end
        if end == 1.0 and start == 1.0:
            return block
        ramp = np.linspace(start, end, len(block), dtype=np.float32)
        return np.clip(block * ramp, -1.0, 1.0).astype(np.float32)
