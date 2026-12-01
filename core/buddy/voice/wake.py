"""Wake word with sherpa-onnx open-vocabulary keyword spotting.

No training needed: the phrase is typed, turned into the model's BPE tokens and
written to a keywords file. A custom-trained model (livekit-wakeword) can
replace this later behind the same interface.

The wake word is "Atlas" (it was "Buddy" before the rename). The spotter's model often hears "Atlas" as other
words, depending on the voice ("at less", "at last"). A phrase with ATLAS in it also listens for "at less"
(SOUNDS_LIKE), under the phrase's own label; the transcript check (pipeline.confirms_wake) then drops what wasn't
the name ("at least", "at last" in talk). Measurements: HANDOFF.md, "Rename to Atlas".
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

from .. import config, db, models

log = logging.getLogger("buddy.wake")

NAME = "ATLAS"
DEFAULT_PHRASES = ["HEY ATLAS"]
# How the spotter's model hears "Atlas" in synthetic speech (5 Windows and 6 Kokoro voices, Indian and US English),
# fed through the voice loop's leveller: with "at less", 389 of 405 wake clips near the laptop (321 without it; "Hey
# Buddy" was 383). Its price: "at least" and "look at this list" wake it too (36 of 432 other sentences; the
# transcript check drops them). "At last" added nothing (316) and woke on more "at last" talk, so it isn't listed.
SOUNDS_LIKE = {"ATLAS": ["AT LESS"]}
# Per form, a detection threshold of its own (sherpa's "#threshold" on the keyword's line) instead of the one in
# settings: the long "hey" forms can be less sure (5 more of 135 "Hey Atlas" clips caught, no more false wakes).
# A higher one for "at less" cut its false wakes only as much as its catches (0.25: 26 false, 349 caught).
FORM_THRESHOLD: dict[str, float] = {"HEY ATLAS": 0.05, "HEY AT LESS": 0.05}
# Saved phrases from before the rename, and what they become (custom phrases are kept as they are).
RENAMED = {"HEY BUDDY": "HEY ATLAS", "BUDDY": "ATLAS"}


def _find(d: Path, prefix: str) -> str:
    # Prefer the int8 / fp32 epoch file shipped in the model folder.
    cands = sorted(d.glob(f"{prefix}*.onnx"))
    plain = [c for c in cands if "int8" not in c.name]
    return str((plain or cands)[0])


def spoken_forms(phrase: str) -> list[str]:
    """The phrase, and the same with the name heard as the words the model often writes for it."""
    p = " ".join(phrase.upper().split())
    out = [p]
    words = p.split()
    for name, heard in SOUNDS_LIKE.items():
        if name in words:
            i = words.index(name)
            out += [" ".join(words[:i] + [h] + words[i + 1:]) for h in heard]
    return out


def write_keywords(phrases: list[str], out: Path) -> Path:
    import sentencepiece as spm

    d = models.kws_dir()
    sp = spm.SentencePieceProcessor(model_file=str(d / "bpe.model"))
    lines, seen = [], set()
    for phrase in phrases:
        label = " ".join(phrase.upper().split()).replace(" ", "_")
        for form in spoken_forms(phrase):
            toks = " ".join(sp.encode(form, out_type=str))
            if toks and toks not in seen:
                seen.add(toks)
                thr = next((t for words, t in FORM_THRESHOLD.items() if f" {words} " in f" {form} "), None)
                lines.append(toks + (f" #{thr}" if thr is not None else "") + f" @{label}")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def phrases() -> list[str]:
    """The wake phrases in use: the saved ones (HEY ATLAS by default), and ATLAS alone unless turned off."""
    out = [" ".join(str(p).upper().split()) for p in (db.get_setting("voice.wake_phrases") or DEFAULT_PHRASES)]
    out = [p for p in out if p] or list(DEFAULT_PHRASES)
    # The setting keeps its old key (voice.single_word_buddy): it now means the single word "Atlas".
    if db.get_setting("voice.single_word_buddy") and NAME not in out:
        out.append(NAME)
    return out


def migrate_settings() -> bool:
    """Once, after the rename: saved wake phrases that say Buddy say Atlas (a custom phrase stays as it is), and
    the single word is on, as it is by default now. Before, it meant "Buddy" alone, which was off because it woke on
    "body" and the like; "Atlas" alone is how most people say it, and the spotter hears "Hey Atlas" mostly through
    it. True when something saved was changed."""
    if db.get_setting("voice.renamed_atlas"):
        return False
    changed = False
    saved = db.q("SELECT value_json FROM settings WHERE key=?", ("voice.wake_phrases",))
    if saved:
        old = db.get_setting("voice.wake_phrases") or []
        new = []
        for p in old:
            q = RENAMED.get(" ".join(str(p).upper().split()), p)
            if q not in new:
                new.append(q)
        if new != old:
            db.set_setting("voice.wake_phrases", new)
            changed = True
    if db.q("SELECT value_json FROM settings WHERE key=?", ("voice.single_word_buddy",)) \
            and not db.get_setting("voice.single_word_buddy"):
        db.set_setting("voice.single_word_buddy", True)
        changed = True
    db.set_setting("voice.renamed_atlas", True)
    if changed:
        log.info("wake word settings moved to Atlas: %s", phrases())
    return changed


class WakeWord:
    def __init__(self) -> None:
        import sherpa_onnx

        d = models.kws_dir()
        wanted = phrases()
        kw_file = write_keywords(wanted, config.DATA_DIR / "keywords.txt")
        self.kws = sherpa_onnx.KeywordSpotter(
            tokens=str(d / "tokens.txt"),
            encoder=_find(d, "encoder"),
            decoder=_find(d, "decoder"),
            joiner=_find(d, "joiner"),
            num_threads=1,  # a thread pool spins whole cores between audio blocks
            max_active_paths=8,  # 4 dropped the wake word in noise (81 caught of 113; 8 catches 87)
            keywords_file=str(kw_file),
            keywords_score=1.5,
            keywords_threshold=float(db.get_setting("voice.wake_threshold")),
            num_trailing_blanks=1,
            provider="cpu",
        )
        self.reset()  # warm stream from the start
        log.info("wake word ready: %s", wanted)

    def accept(self, samples: np.ndarray) -> str | None:
        """Feed 16 kHz float32 audio; returns the detected phrase label or None."""
        self.stream.accept_waveform(16000, samples)
        hit = None
        while self.kws.is_ready(self.stream):
            self.kws.decode_stream(self.stream)
            r = self.kws.get_result(self.stream)
            if r:
                hit = r
                self.kws.reset_stream(self.stream)
        return hit

    def reset(self) -> None:
        """Start a fresh stream, warmed up with a second of silence.

        A cold stream misses a wake word said within about half a second of the reset
        (measured: 30/60 caught cold vs 60/60 warmed), and the voice loop resets
        right after every command, which is exactly when people speak again.
        """
        self.stream = self.kws.create_stream()
        self.stream.accept_waveform(16000, np.zeros(16000, dtype=np.float32))
        while self.kws.is_ready(self.stream):
            self.kws.decode_stream(self.stream)
