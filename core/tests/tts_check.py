"""Natural voice check, by hand, after the model is downloaded (uv run python -m buddy.models tts):

    uv run python tests/tts_check.py <folder for the wav files>

Nothing is played. For each sentence and way of saying it, it writes a wav, the real-time factor (time to make
the sound / length of the sound), the time to the first piece, and a round trip through Whisper (the same model
Buddy listens with): the word error rate of what Whisper hears against what was meant. Roman Hinglish is said
three ways, to pick the most natural one:

  A  Hindi voice, Buddy's Hinglish phonemes (the default)
  B  English voice, Buddy's Hinglish phonemes
  C  Hindi voice, sherpa-onnx's own reading of the text (its English lexicon only: Hindi words are skipped)
"""
import os
import sys
import tempfile
import time
import wave
from pathlib import Path

os.environ.setdefault("BUDDY_DATA_DIR", tempfile.mkdtemp(prefix="buddy-ttscheck-"))
os.environ["BUDDY_NO_SOUND"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

import numpy as np  # noqa: E402

from buddy import models  # noqa: E402
from buddy.voice import stt, tts  # noqa: E402
from buddy.voice.bargein import _words  # noqa: E402
from buddy.voice.phonemes import pick_language  # noqa: E402

ENGLISH = [
    "Opening YouTube.",
    "Playing Kesariya by Arijit Singh on Spotify now.",
    "It is sunny in Mumbai today, with a high of thirty two degrees and a light breeze in the evening.",
    "Your meeting with Rohan from Andheri starts at 4:30, and I have set a reminder for it.",
]
HINGLISH = [
    "Haan ji, abhi kar deta hoon.",
    "Main theek hoon, aap kaise ho?",
    "Spotify pe Kesariya chal raha hai, aur kuch chahiye?",
    "Aaj mausam accha hai, shaam ko thodi baarish ho sakti hai.",
]
DEVANAGARI = ["आज मौसम अच्छा है।", "मैं ठीक हूँ, आप कैसे हैं?"]


def wer(meant: str, heard: str) -> float:
    a, b = _words(meant), _words(heard)
    d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, y in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (x != y))
    return d[len(b)] / max(len(a), 1)


def save(path: Path, audio: np.ndarray, rate: int) -> None:
    pcm = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def to16k(audio: np.ndarray, rate: int) -> np.ndarray:
    n = int(len(audio) * 16000 / rate)
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


def main(out: Path) -> None:
    if not models.tts_ready():
        sys.exit("the natural voice isn't downloaded: uv run python -m buddy.models tts")
    out.mkdir(parents=True, exist_ok=True)
    eng = tts.KokoroEngine()
    t0 = time.monotonic()
    eng.load()
    print(f"loaded in {time.monotonic() - t0:.1f} s")
    whisper = stt._load("large-v3-turbo")

    def hear(audio, rate, lang):
        segs, _ = whisper.transcribe(to16k(audio, rate), language="hi" if lang == "dev" else "en", beam_size=1,
                                     initial_prompt=None if lang == "dev" else stt.HINGLISH_PROMPT)
        return " ".join(s.text.strip() for s in segs)

    def raw_text(text, voice):
        import sherpa_onnx

        cfg = sherpa_onnx.GenerationConfig()
        cfg.sid = tts.VOICES[voice]
        a = eng.load().generate(text, cfg)
        return np.asarray(a.samples, np.float32), a.sample_rate

    rows = []
    jobs = [(t, "en", "natural", lambda t: eng.synth(t, "en", "af_heart")) for t in ENGLISH]
    for t in HINGLISH:
        jobs += [(t, "hi", "A", lambda t: eng.synth(t, "hi", "hf_alpha")),
                 (t, "hi", "B", lambda t: eng.synth(t, "hi", "af_heart")),
                 (t, "hi", "C", lambda t: raw_text(t, "hf_alpha"))]
    jobs += [(t, "dev", "natural", lambda t: eng.synth(t, "hi", "hf_alpha")) for t in DEVANAGARI]
    for i, (text, lang, way, make) in enumerate(jobs):
        first = tts.split_for_speech(text)[0]
        s = time.monotonic()
        if way in ("natural", "A", "B"):
            eng.synth(first, "hi" if lang != "en" else "en", "hf_alpha" if way != "B" and lang != "en" else "af_heart")
        first_s = time.monotonic() - s
        s = time.monotonic()
        audio, rate = make(text)
        took = time.monotonic() - s
        rtf = took / (len(audio) / rate)
        save(out / f"{i:02d}-{lang}-{way}.wav", audio, rate)
        heard = hear(audio, rate, lang)
        rows.append((lang, way, rtf, first_s, wer(text, heard), text, heard))
        print(f"{i:02d} {lang:3} {way:7} rtf {rtf:.2f} first {first_s:.2f}s wer {rows[-1][4]:.2f} | "
              f"picked {pick_language(text)} | {text} -> {heard}")
    for way in ("A", "B", "C"):
        w = [r[4] for r in rows if r[1] == way]
        print(f"Hinglish {way}: mean word error {np.mean(w):.2f}")
    print(f"real-time factor: median {np.median([r[2] for r in rows]):.2f}, worst {max(r[2] for r in rows):.2f}")
    print(f"wav files in {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="buddy-tts-")))
