"""Text to speech: a natural voice (Kokoro through sherpa-onnx, on the CPU), with the Windows voices (SAPI) as
the fallback and as an option in Settings > Voice.

The natural voice speaks sentence by sentence: the first piece is kept short so speech starts soon, and the next
piece is made while the current one plays. Stop is instant: every stop() raises a generation counter, and
anything made or queued for an older generation is dropped (the sound card's buffer is cut, not drained).

English replies use the English voice; Hindi (Devanagari) and clearly Hinglish replies use the Hindi voice
(phonemes.pick_language). Speech runs on its own thread; the pipeline sees say(), stop(), speaking, text and
on_state, as before, plus playing (sound is coming out now) and echo_level() (how loud it is, for barge-in).
"""

from __future__ import annotations

import collections
import logging
import os
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger("buddy.tts")

SVSF_ASYNC, SVSF_PURGE = 1, 2

# Kokoro v1.0's speakers, as sherpa-onnx numbers them (k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/kokoro).
VOICES = {name: i for i, name in enumerate((
    "af_alloy af_aoede af_bella af_heart af_jessica af_kore af_nicole af_nova af_river af_sarah af_sky "
    "am_adam am_echo am_eric am_fenrir am_liam am_michael am_onyx am_puck am_santa "
    "bf_alice bf_emma bf_isabella bf_lily bm_daniel bm_fable bm_george bm_lewis "
    "ef_dora em_alex ff_siwis hf_alpha hf_beta hm_omega hm_psi if_sara im_nicola "
    "jf_alpha jf_gongitsune jf_nezumi jf_tebukuro jm_kumo pf_dora pm_alex pm_santa "
    "zf_xiaobei zf_xiaoni zf_xiaoxiao zf_xiaoyi zm_yunjian zm_yunxi zm_yunxia zm_yunyang em_santa").split())}
# Atlas speaks with a woman's voice. hf_alpha (Indian) is the default for English and for Hindi/Hinglish: of all
# the women's voices, it was the one Whisper understood best in both (.buddy-requests/voice-samples, 1 Dec 2026).
FEMALE_VOICES = ("hf_alpha", "hf_beta", "af_heart", "af_bella", "af_nicole", "af_sarah", "af_aoede", "af_kore",
                 "af_jessica", "af_nova", "af_river", "af_sky", "af_alloy", "bf_emma", "bf_isabella", "bf_alice",
                 "bf_lily")
MALE_VOICES = ("am_michael", "am_fenrir", "am_puck", "bm_george", "hm_omega", "hm_psi")
ENGLISH_VOICES = FEMALE_VOICES + MALE_VOICES[:4]
HINDI_VOICES = ("hf_alpha", "hf_beta", "hm_omega", "hm_psi")
DEFAULT_VOICE, DEFAULT_HINDI_VOICE = "hf_alpha", "hf_alpha"
OLD_DEFAULT_VOICE = "af_heart"  # the English default before 1 Dec 2026
# The Windows voices to fall back on, best first: Indian English, Hindi, then US women.
WINDOWS_FEMALE = ("Heera", "Kalpana", "Zira", "Aria", "Jenny")
SPEED_MIN, SPEED_MAX = 0.7, 1.4

FIRST_MAX = 60     # characters in the first piece: about 0.4 s to make, so Atlas starts talking quickly
PIECE_MAX = 180    # longer sentences are split at a comma
PIECE_MIN = 14     # a tiny sentence ("Done.") rides with the next one, except as the first piece
ECHO_WINDOW_S = 0.35  # sound card buffer + the trip through the room: how far back the echo can come from


def speakable(text: str, max_chars: int = 260) -> str:
    """First sentence or two, without markdown, short enough to say aloud."""
    t = re.sub(r"```.*?```", " ", text, flags=re.S)
    t = re.sub(r"[*_#`>|\[\]]", "", t)
    t = re.sub(r"\(https?://\S+\)|https?://\S+", "", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= max_chars:
        return t
    cut = t[:max_chars]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "), cut.rfind("। "))
    return cut[: end + 1] if end > 60 else cut.rsplit(" ", 1)[0] + "."


_SENTENCE = re.compile(r"(?<=[.!?।])\s+")
_CLAUSE = re.compile(r"(?<=[,;:])\s+|\s+(?=—)|(?<=—)\s+")


def _split_long(sentence: str, limit: int) -> list[str]:
    """A sentence longer than limit, cut at commas (else at a space), into pieces no longer than limit."""
    if len(sentence) <= limit:
        return [sentence]
    out, cur = [], ""
    for part in _CLAUSE.split(sentence):
        if cur and len(cur) + 1 + len(part) > limit:
            out.append(cur)
            cur = part
        else:
            cur = f"{cur} {part}".strip()
    if cur:
        out.append(cur)
    final = []
    for p in out:
        while len(p) > limit:
            cut = p.rfind(" ", 0, limit)
            cut = cut if cut > limit // 3 else limit
            final.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            final.append(p)
    return final


def split_for_speech(text: str) -> list[str]:
    """Pieces to make and play one after another. The first is short; none is cut mid-word."""
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return []
    sentences = [s for s in _SENTENCE.split(text) if s.strip()]
    first = sentences[0]
    rest = sentences[1:]
    head = [first]
    if len(first) > FIRST_MAX:
        # A clause break early in the sentence, else a word break near FIRST_MAX.
        m = next((m for m in _CLAUSE.finditer(first) if 12 <= m.start() <= FIRST_MAX), None)
        if m:
            head = [first[: m.start()].strip(), first[m.end():].strip()]
        else:
            cut = first.rfind(" ", 20, FIRST_MAX)
            if cut > 0:
                head = [first[:cut].strip(), first[cut:].strip()]
    pieces = head[:1]
    for s in head[1:] + rest:
        for p in _split_long(s, PIECE_MAX):
            if len(pieces) > 1 and len(pieces[-1]) < PIECE_MIN and len(pieces[-1]) + len(p) < PIECE_MAX:
                pieces[-1] = f"{pieces[-1]} {p}"
            else:
                pieces.append(p)
    if len(pieces) > 1 and len(pieces[-1]) < PIECE_MIN and len(pieces[-2]) + len(pieces[-1]) < PIECE_MAX \
            and len(pieces) > 2:
        pieces[-2] = f"{pieces[-2]} {pieces.pop()}"
    return [p for p in pieces if p]


def adopt_female_default() -> bool:
    """Once, after the default became hf_alpha. Nobody's voice is changed: a voice never picked follows the new
    default by itself (the setting isn't stored), and a stored af_heart was picked on purpose in Settings. True
    when the owner kept af_heart, so a one-time notice can offer the new voice."""
    from .. import db

    if db.get_setting("voice.female_default_done"):
        return False
    stored = db.q("SELECT value_json FROM settings WHERE key=?", ("voice.tts_voice",))
    offer = bool(stored) and db.get_setting("voice.tts_voice") == OLD_DEFAULT_VOICE
    db.set_setting("voice.female_default_done", True)
    return offer


# Every voice is brought to the same speaking level, so changing voice doesn't change how loud Atlas is:
# the active level (20 ms frames above -50 dBFS) of af_heart, the old default, with peaks under -1 dBFS.
# Kokoro's voices differ by up to about 6 dB (hf_alpha is hot, hf_beta peaks near 0 dBFS).
LEVEL_DB = -22.0
PEAK_MAX = 10 ** (-1 / 20)
GAIN_RANGE = (0.25, 2.0)


def active_level_db(samples: np.ndarray, rate: int) -> float | None:
    """RMS (dBFS) of the frames that hold speech; None for silence."""
    frame = max(1, int(rate * 0.02))
    n = len(samples) // frame
    if n == 0:
        return None
    rms = np.sqrt(np.mean(np.square(samples[: n * frame].reshape(n, frame).astype(np.float64)), axis=1))
    active = rms[rms > 10 ** (-50 / 20)]
    if not len(active):
        return None
    return float(20 * np.log10(np.sqrt(np.mean(np.square(active)))))


def level(samples: np.ndarray, rate: int) -> np.ndarray:
    """One piece of speech at LEVEL_DB, its peak under -1 dBFS."""
    have = active_level_db(samples, rate)
    if have is None:
        return samples
    gain = float(np.clip(10 ** ((LEVEL_DB - have) / 20), *GAIN_RANGE))
    peak = float(np.max(np.abs(samples))) * gain
    if peak > PEAK_MAX:
        gain *= PEAK_MAX / peak
    return (samples * gain).astype(np.float32)


def pick_windows_voice(sapi) -> str:
    """Point a SAPI voice at a woman's voice (Heera, Indian English, when installed). Returns its name, or ""
    when only other voices are installed (the default then speaks)."""
    try:
        tokens = sapi.GetVoices()
        found = [tokens.Item(i) for i in range(tokens.Count)]
    except Exception:
        return ""
    for want in WINDOWS_FEMALE:
        for tok in found:
            try:
                name = tok.GetDescription()
            except Exception:
                continue
            if want.lower() in name.lower():
                sapi.Voice = tok
                return name
    for tok in found:
        try:
            if tok.GetAttribute("Gender") == "Female":
                sapi.Voice = tok
                return tok.GetDescription()
        except Exception:
            continue
    return ""


def _no_sound_here() -> bool:
    """Tests never make a sound."""
    return "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("BUDDY_NO_SOUND") == "1"


# ------------------------------------------------------------------ Kokoro

class KokoroEngine:
    """Kokoro through sherpa-onnx. Loads on first use (about 2 s); one sentence at a time."""

    def __init__(self, model_dir: Path | None = None, threads: int = 4) -> None:
        self._dir = model_dir
        self.threads = threads
        self._tts = None
        self._phon = None
        self._lock = threading.Lock()
        self.load_error: str | None = None

    @property
    def model_dir(self) -> Path:
        if self._dir is not None:
            return self._dir
        from .. import models

        return models.tts_dir()

    def ready(self) -> bool:
        from .. import models

        return all((self.model_dir / f).exists() for f in models.TTS_NEEDED)

    def load(self):
        with self._lock:
            if self._tts is None:
                import sherpa_onnx

                from .phonemes import Phonemizer

                d = self.model_dir
                t0 = time.monotonic()
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                            model=str(d / "model.onnx"), voices=str(d / "voices.bin"), tokens=str(d / "tokens.txt"),
                            lexicon=str(d / "lexicon-us-en.txt")),
                        num_threads=self.threads, provider="cpu"),
                    max_num_sentences=1)
                self._tts = sherpa_onnx.OfflineTts(cfg)
                self._phon = Phonemizer(d)
                _ = self._phon.vocab, self._phon.lexicon
                log.info("natural voice loaded in %.1f s", time.monotonic() - t0)
            return self._tts

    def phonemes(self, text: str, lang: str) -> str:
        self.load()
        return self._phon.sentence(text, lang)

    def synth(self, text: str, lang: str, voice: str, speed: float = 1.0) -> tuple[np.ndarray, int]:
        import sherpa_onnx

        tts = self.load()
        cfg = sherpa_onnx.GenerationConfig()
        cfg.sid = VOICES.get(voice, VOICES[DEFAULT_HINDI_VOICE if lang == "hi" else DEFAULT_VOICE])
        cfg.speed = float(speed)
        ph = self._phon.sentence(text, lang)
        if ph:
            cfg.phoneme_codepoints = [[ord(c) for c in ph]]
        with self._lock:
            audio = tts.generate(text, cfg)
        samples = np.asarray(audio.samples, dtype=np.float32)
        if not len(samples):
            raise RuntimeError("the natural voice made no sound")
        return level(samples, int(audio.sample_rate)), int(audio.sample_rate)


_engine: KokoroEngine | None = None


def engine() -> KokoroEngine:
    global _engine
    if _engine is None:
        _engine = KokoroEngine()
    return _engine


# ------------------------------------------------------------------ the sound card

class SoundOut:
    """Plays pieces back to back on one output stream, with nothing between them but what the voice put there.
    abort() cuts the sound within one callback (about 20 ms). Remembers how loud each block was, for barge-in."""

    def __init__(self) -> None:
        self._buf: collections.deque = collections.deque()  # [tag, samples, position]
        self._lock = threading.Lock()
        self._stream = None
        self._abort = False
        self._ending = False
        self._finished = threading.Event()
        self.now_tag = -1
        self.ratio = 1.0
        self.levels: collections.deque = collections.deque(maxlen=400)  # (monotonic time, rms)

    def open(self, rate: int) -> None:
        if _no_sound_here():
            raise RuntimeError("no sound out here")
        import sounddevice as sd

        self._sd = sd
        self._abort = self._ending = False
        self._finished.clear()
        self._buf.clear()
        self.now_tag = -1
        self.ratio = 1.0
        try:
            self._stream = sd.OutputStream(samplerate=rate, channels=1, dtype="float32", callback=self._callback,
                                           finished_callback=self._finished.set, latency="low")
        except Exception:
            # A device that only takes its own rate (some WASAPI setups): play at that rate instead.
            own = int(sd.query_devices(kind="output")["default_samplerate"])
            log.info("the speakers don't take %d Hz; playing at %d Hz", rate, own)
            self.ratio = own / rate
            self._stream = sd.OutputStream(samplerate=own, channels=1, dtype="float32", callback=self._callback,
                                           finished_callback=self._finished.set, latency="low")
        self._stream.start()

    def feed(self, samples: np.ndarray, tag: int = 0) -> None:
        s = np.asarray(samples, dtype=np.float32)
        if self.ratio != 1.0 and len(s):
            n = int(len(s) * self.ratio)
            s = np.interp(np.linspace(0, len(s) - 1, n), np.arange(len(s)), s).astype(np.float32)
        with self._lock:
            self._buf.append([tag, s, 0])

    def _callback(self, outdata, frames, time_info, status) -> None:
        if self._abort:
            outdata.fill(0)
            raise self._sd.CallbackAbort
        out = outdata[:, 0]
        n = 0
        with self._lock:
            while n < frames and self._buf:
                item = self._buf[0]
                tag, s, pos = item
                take = min(frames - n, len(s) - pos)
                out[n:n + take] = s[pos:pos + take]
                n += take
                item[2] = pos + take
                self.now_tag = tag
                if item[2] >= len(s):
                    self._buf.popleft()
            empty = not self._buf
        out[n:] = 0
        self.levels.append((time.monotonic(), float(np.sqrt(np.mean(out * out))) if frames else 0.0))
        if empty and self._ending:
            raise self._sd.CallbackStop

    def finish(self, alive) -> None:
        """Waits until everything fed has been heard, or alive() turns false (then cuts it)."""
        self._ending = True
        try:
            while not self._finished.wait(0.02):
                if not alive():
                    self._abort = True
                    self._finished.wait(0.5)
                    break
        finally:
            stream, self._stream = self._stream, None
            if stream is not None:
                try:
                    stream.abort() if self._abort else stream.stop()
                    stream.close()
                except Exception:
                    log.debug("closing the sound stream failed", exc_info=True)

    def abort(self) -> None:
        self._abort = True

    def echo_level(self, window: float = ECHO_WINDOW_S) -> float:
        since = time.monotonic() - window
        return max((rms for t, rms in list(self.levels) if t >= since), default=0.0)


# ------------------------------------------------------------------ the speaker

def _setting(key: str, default):
    try:
        from .. import db

        v = db.get_setting(key)
        return default if v is None else v
    except Exception:
        return default


class Speaker(threading.Thread):
    def __init__(self, on_state=None, engine_=None, out: SoundOut | None = None) -> None:
        super().__init__(daemon=True, name="tts")
        self.q: queue.Queue[tuple[int, str, str | None] | None] = queue.Queue()
        self.on_state = on_state
        self._engine = engine_
        self._out = out or SoundOut()
        self._voice = None  # SAPI, made on first use on this thread
        self._gen = 0
        self._lock = threading.Lock()
        self.speaking = False
        self.playing = False   # sound is coming out now (not while the first piece is made)
        self.text = ""         # what is being said now
        self.unsaid = ""       # the part of it not heard yet
        self.used = ""         # "natural" or "windows": who said the last thing
        self._pieces: list[str] | None = None  # the natural voice's pieces while they play (the sound card's tags)

    @property
    def kokoro(self) -> KokoroEngine:
        return self._engine or engine()

    # ---- the pipeline's interface

    def say(self, text: str, voice: str | None = None, max_chars: int = 260) -> None:
        """voice: a natural voice for this text only (Settings' Play sample); None uses the chosen one.
        max_chars: how much is said (a spoken answer is its first sentence or two; Read aloud says it all)."""
        t = speakable(text, max_chars)
        if t:
            self.q.put((self._gen, t, voice if voice in VOICES else None))

    def stop(self) -> str:
        """Cut speech now and forget what was queued. Returns what was left unsaid: from the piece the sound card
        is playing at this moment (natural voice), or the sentence the Windows voice is in."""
        with self._lock:
            self._gen += 1
            left = ""
            if self.speaking:
                left = self.unsaid
                if self._pieces is not None:
                    left = " ".join(self._pieces[max(self._out.now_tag, 0):]) or left
            self.speaking = False
            self.playing = False
            while not self.q.empty():
                try:
                    self.q.get_nowait()
                except queue.Empty:
                    break
        self._out.abort()
        return left

    def echo_level(self) -> float | None:
        """How loud Atlas's own voice is in the speakers now (None: unknown, the Windows voice)."""
        if not self.playing or self.used != "natural":
            return None
        return self._out.echo_level()

    # ---- the thread

    def run(self) -> None:
        try:
            import pythoncom

            pythoncom.CoInitialize()
        except Exception:
            log.debug("COM not available", exc_info=True)
        if self._natural_wanted():
            try:
                self.kokoro.load()
            except Exception as e:
                self.kokoro.load_error = str(e)
                log.exception("the natural voice didn't load; the Windows voice will speak")
        while True:
            item = self.q.get()
            if item is None:
                break
            gen, text, voice = item
            with self._lock:
                if gen != self._gen:
                    continue
                self.speaking = True
                self.text = self.unsaid = text
            if self.on_state:
                self.on_state(True)
            try:
                self._speak(text, gen, voice)
            except Exception:
                log.exception("speech failed")
            with self._lock:
                self.speaking = False
                self.playing = False
                self._pieces = None
                if gen == self._gen:
                    self.unsaid = ""
            if self.on_state:
                self.on_state(False)

    def _natural_wanted(self) -> bool:
        return _setting("voice.tts_engine", "natural") != "windows" and self.kokoro.ready() \
            and self.kokoro.load_error is None

    def _alive(self, gen: int) -> bool:
        return gen == self._gen

    def _speak(self, text: str, gen: int, voice: str | None = None) -> None:
        if self._natural_wanted():
            try:
                if self._speak_natural(text, gen, voice):
                    return
            except Exception:
                log.exception("the natural voice failed; the Windows voice speaks instead")
            if not self._alive(gen) or self.unsaid != text:
                return  # stopped, or part of it was already heard: don't start again from the top
        self._speak_windows(text, gen)

    def _speak_natural(self, text: str, gen: int, voice: str | None = None) -> bool:
        """True when it was said (or stopped); False when no sound could be made (the caller falls back)."""
        from .phonemes import pick_language

        pieces = split_for_speech(text)
        if not pieces:
            return True
        lang = pick_language(text)
        voice = voice or str(_setting("voice.tts_hindi_voice" if lang == "hi" else "voice.tts_voice",
                                      DEFAULT_HINDI_VOICE if lang == "hi" else DEFAULT_VOICE))
        speed = float(np.clip(float(_setting("voice.tts_speed", 1.0) or 1.0), SPEED_MIN, SPEED_MAX))
        made: queue.Queue = queue.Queue(maxsize=2)
        eng = self.kokoro
        t0 = time.monotonic()

        def put(item) -> bool:
            while self._alive(gen):
                try:
                    made.put(item, timeout=0.05)
                    return True
                except queue.Full:
                    continue
            return False

        def produce() -> None:
            for i, piece in enumerate(pieces):
                if not self._alive(gen):
                    return
                try:
                    s = time.monotonic()
                    audio, rate = eng.synth(piece, lang, voice, speed)
                    log.debug("made %.1f s of speech in %.2f s", len(audio) / rate, time.monotonic() - s)
                except Exception as e:
                    put(e)
                    return
                if not put((i, audio, rate)):
                    return
            put(None)

        threading.Thread(target=produce, daemon=True, name="tts-make").start()
        self.used = "natural"
        opened = False
        try:
            while self._alive(gen):
                try:
                    item = made.get(timeout=0.05)
                except queue.Empty:
                    if opened:
                        self._note_unsaid(pieces)
                    continue
                if item is None:
                    break
                if isinstance(item, Exception):
                    if not opened:
                        raise item
                    log.warning("the natural voice failed mid-answer: %s", item)
                    break
                i, audio, rate = item
                if not self._alive(gen):
                    break
                if not opened:
                    self._out.open(rate)
                    opened = True
                    with self._lock:
                        self.playing = self._alive(gen)
                        if self.playing:
                            self._pieces = pieces
                    log.info("speaking (%s, %s): first sound after %.2f s", lang, voice, time.monotonic() - t0)
                self._out.feed(audio, i)
        finally:
            if opened:
                self._out.finish(lambda: self._alive(gen))
                self._note_unsaid(pieces)
        return True

    def _note_unsaid(self, pieces: list[str]) -> None:
        with self._lock:
            if self.speaking:
                self.unsaid = " ".join(pieces[max(self._out.now_tag, 0):])

    def _speak_windows(self, text: str, gen: int) -> None:
        if _no_sound_here():
            raise RuntimeError("no sound out here")
        if self._voice is None:
            import win32com.client

            self._voice = win32com.client.Dispatch("SAPI.SpVoice")
            name = pick_windows_voice(self._voice)
            log.info("Windows voice: %s", name or "the default")
        speed = float(_setting("voice.tts_speed", 1.0) or 1.0)
        self._voice.Rate = int(np.clip(round(1 + (speed - 1.0) * 10), -10, 10))
        self.used = "windows"
        self.playing = True
        self._voice.Speak(text, SVSF_ASYNC)
        while not self._voice.WaitUntilDone(40):
            if not self._alive(gen):
                self._voice.Speak("", SVSF_ASYNC | SVSF_PURGE)
                break
            self._note_sentence(text, gen)

    def _note_sentence(self, text: str, gen: int) -> None:
        """The Windows voice: what is left is the sentence it is in now and the rest (stop() can't ask SAPI: its
        object lives on this thread)."""
        try:
            pos = int(self._voice.Status.InputSentencePosition)
        except Exception:
            return
        with self._lock:
            if self.speaking and gen == self._gen and 0 < pos < len(text):
                self.unsaid = text[pos:].strip()
