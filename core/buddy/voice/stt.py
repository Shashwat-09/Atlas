"""Speech to text: Groq Whisper (online, free tier) with local faster-whisper fallback."""

from __future__ import annotations

import asyncio
import contextlib
import difflib
import io
import logging
import re
import threading
import wave
from typing import Any

import numpy as np

from .. import db
from ..router import llm
from . import gate

log = logging.getLogger("buddy.stt")

_local_lock = threading.Lock()
# Early and final reads waiting for the local model. A live read never takes it while one waits: a Lock isn't fair,
# and the live thread could take it again the moment its own read ends, ahead of the read that ends the command.
_final_waiting = 0
_final_count = threading.Lock()


def _final_wants(delta: int) -> None:
    global _final_waiting
    with _final_count:
        _final_waiting += delta


def to_wav(samples: np.ndarray, rate: int = 16000) -> bytes:
    pcm = (np.clip(samples, -1, 1) * 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def _add_cuda_dll_dirs() -> None:
    """The optional `gpu` extra installs NVIDIA's DLLs under site-packages/nvidia/*/bin; Windows won't find them alone."""
    import os
    from pathlib import Path

    try:
        import nvidia  # namespace package from nvidia-cublas-cu12 / nvidia-cudnn-cu12
    except ImportError:
        return
    for base in getattr(nvidia, "__path__", []):
        for sub in Path(base).iterdir():
            d = sub / "bin"
            if d.is_dir():
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


FALLBACK_MODEL = "small"
ENGLISH_RETRY_BELOW = 0.8  # language confidence under which non-English speech is re-read as English
_models: dict[str, Any] = {}  # requested name -> loaded model (which may be the fallback)


def _cuda_devices() -> int:
    """How many CUDA devices CTranslate2 sees (-1 when it can't tell: then the GPU is tried as before)."""
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:
        return -1


def _load(name: str):
    """Load a Whisper model on the GPU; if that fails, fall back to the small model.

    The big model is only worth it on the GPU (on the CPU it takes seconds per command),
    so a big model that can't run there falls back to small, which can run on the CPU.
    """
    from faster_whisper import WhisperModel

    _add_cuda_dll_dirs()
    if name != FALLBACK_MODEL and _cuda_devices() == 0:
        # No NVIDIA GPU: don't download a big model that can only run there (1.6 GB for large-v3-turbo).
        log.info("no NVIDIA GPU; using the %s speech model", FALLBACK_MODEL)
        return _models.get(FALLBACK_MODEL) or _models.setdefault(FALLBACK_MODEL, _load(FALLBACK_MODEL))
    try:
        # The GPU needs NVIDIA's cuBLAS/cuDNN DLLs; loading can succeed and the
        # first transcription still fail, so prove it works on a short clip.
        gpu = WhisperModel(name, device="cuda", compute_type="float16")
        list(gpu.transcribe(np.zeros(8000, dtype=np.float32), beam_size=1)[0])
        log.info("local STT on GPU (%s)", name)
        return gpu
    except Exception as e:
        reason = str(e).splitlines()[0][:120] if str(e) else type(e).__name__
        if name != FALLBACK_MODEL:
            log.warning("couldn't run the %s speech model (%s); using %s", name, reason, FALLBACK_MODEL)
            return _models.get(FALLBACK_MODEL) or _models.setdefault(FALLBACK_MODEL, _load(FALLBACK_MODEL))
        log.info("GPU speech-to-text unavailable (%s); using CPU", reason)
        cpu = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=8)
        log.info("local STT on CPU (%s)", name)
        return cpu


def _model_name(translate: bool) -> str:
    name = db.get_setting("voice.local_stt_model") or FALLBACK_MODEL
    # large-v3-turbo was trained without translation and translates badly: use small for that.
    if translate and "turbo" in name:
        return FALLBACK_MODEL
    return name


# What a command sounds like here, shown to Whisper as the text that came before. With it (and the
# language fixed to English) Hindi words come out in Roman letters and Indian names spelled right;
# without it "awaaz kam karo" came back in Devanagari, Urdu script or as made-up English, and
# guessing the language first took twice as long.
HINGLISH_PROMPT = ("Hey Atlas, open Chrome. Atlas, Spotify kholo aur gaana bajao. Awaaz kam karo. Chrome band kar do. "
                   "YouTube pe yeh gaana chalao. Aaj ka weather kaisa hai? Kitne baje hain?")
# Whisper reads the last 223 tokens of the prompt, so the names come first and are cut to what leaves room for the examples.
MAX_PROMPT_NAMES, MAX_NAME_CHARS = 40, 330
GIBBERISH_LOGPROB = -1.0  # real speech, accent and all, scores -0.2 to -0.7; noise scores under -1
# Noise that sounds a little like a voice comes back as the examples above, and Whisper is sure of it. A transcript
# that could be that is read a second time after other sentences: real words come out the same (with no prompt at
# all, Hinglish came out garbled), while noise comes out as the end of these or as "Thank you".
CHECK_PROMPT = ("Atlas, gaana band karo aur awaaz badha do. Chrome kholo. Weather kal kaisa tha? Spotify pe next karo. "
                "Haan bhai, main ghar pahunch gaya. Accha, theek hai, phir milte hain.")
CHECK_LOGPROB = -0.95   # how sure the second reading must be
CHECK_FLOOR = -1.2      # ... or this, after a first reading that wasn't a guess
UNSURE_LOGPROB = -0.8   # a first reading less sure than this is read again too, unless it names Atlas or is a command
SURE_LOGPROB = -0.65    # ... and other words must then come out surer ("Wow, what?" for a hum: -0.99 and -0.76)
GUESS_AGREE = 0.85      # ... and nearly the same ("I don't know what" for the same hum)
CHECK_AGREE = 0.6       # how alike the two must sound, 0 to 1
# One of the prompt's sentences, said once: real ones score -0.4 to -0.8, noise under -0.87 (when it is surer, it
# writes them over and over). One surer than this stands unless the second reading is the second prompt come back.
TRUST_LOGPROB = -0.65
TRUST_NAMED = -0.8      # when both readings name Atlas
LOOP_RATIO = 2.6        # Whisper's compression ratio over this: it wrote the same words over and over
LOW_LOGPROB = -1.4      # a first reading this unsure is still read again (a quiet voice), not thrown away at once


def prompt() -> str:
    try:
        from .. import names

        words = names.hint_words(MAX_PROMPT_NAMES)
    except Exception:
        log.debug("no name hints", exc_info=True)
        words = []
    kept, size = [], 0
    for w in words:
        size += len(w) + 2
        if size > MAX_NAME_CHARS:
            break
        kept.append(w)
    return (f"Names: {', '.join(kept)}. " if kept else "") + HINGLISH_PROMPT


def hinglish() -> bool:
    return (db.get_setting("voice.language") or "hinglish") == "hinglish"


def _speech(segs, floor: float = GIBBERISH_LOGPROB, quiet: bool = False, low: float | None = None) -> tuple[str, float]:
    """The words of the segments that are really speech, and how sure Whisper is of the least sure one.
    Whisper writes something for noise too ("So, let's go."), but is plainly unsure of it.
    low: parts between this and floor are kept too, with their score: the caller reads them again before
    believing them ("Heer song." at -1.17 is a quiet voice, not noise, when a second reading says the same).
    A part written over and over ("Play Kabira. Play Kabira. Play Kabira. Play") is kept whole when it is words
    repeated (collapse undoes it), for the caller to check; a loop of nothing ("ba ba ba ba") is dropped."""
    out, score = [], 0.0
    dropped: list[tuple[float, str]] = []
    for s in segs:
        sure = getattr(s, "avg_logprob", 0.0)
        text = s.text.strip()
        looped = getattr(s, "compression_ratio", 1.0) > LOOP_RATIO
        if sure < (floor if low is None else min(low, floor)) or (looped and collapse(text) == text) \
                or (getattr(s, "no_speech_prob", 0.0) > 0.8 and sure < -0.5):
            dropped.append((sure, text))
            continue
        out.append(text)
        score = min(score, sure)
    if dropped and not quiet:
        # One line per reading: the parts of one looping reading share its score, and were once a line each.
        texts = [t for _, t in dropped]
        log.info("not speech (score %.2f%s): %r", min(s for s, _ in dropped),
                 f", {len(dropped)} parts" if len(dropped) > 1 else "", " ".join(texts)[:80])
    return " ".join(out).strip(), score


def _speech_text(segs) -> str:
    return _speech(segs)[0]


# ---------- is it speech, or the prompt come back?

_WORD = re.compile(r"[\w']+")  # any script, and digits: "Uh, 25" says something
_NAME = re.compile(r"^(?:(?:hey|hi|ok|okay|hello) )?(?:at ?l[aeiu]ss?|etl[aei]s|budd?(?:y|ie)) ?")
# The sounds Whisper writes for a hum or a knock ...
_INTERJECTIONS = {"uh", "um", "oh", "ah", "eh", "m", "hm", "mh", "huh", "ugh", "u", "mhm", "hmf", "mf"}  # as _sound writes them
_LONG_SOUND = re.compile(r"w+o{2,}h?|(.)\1{2,}")  # "Wooo!", "Mmmm", "Rrrr"
# ... and for a siren or a horn, over and over. A word said three times ("more, more, more") is none of these.
_NOISES = {"wow", "woo", "whoa", "woah", "beep", "boop", "bip", "ding", "buzz", "roar", "pop", "woof", "oof", "ooh", "hoo",
           "unh", "ha", "haha", "tch", "pff", "shh"}
# What people answer with one word, often too short for Whisper to be sure of.
_SHORT_WORDS = {"stop", "no", "yes", "next", "back", "pause", "play", "bas", "ruk", "ruko", "haan", "nahi", "nahin", "wait",
                "ok", "okay", "mute", "skip", "louder", "chup", "cancel", "more", "why", "previous", "resume", "accha", "acha"}


def _sound(word: str) -> str:
    """A word as it sounds, loosely: "awaz" and "awaaz", "gana" and "gaana", "kholo" and "kolo"."""
    w = word.replace("'", "").replace("ph", "f").replace("ck", "k").replace("sh", "s")
    w = w.replace("oo", "u").replace("ee", "i").replace("w", "v").replace("c", "k").replace("q", "k").replace("z", "s")
    w = re.sub(r"(?<=[bdgjkt])h", "", w)
    return re.sub(r"(.)\1+", r"\1", w)


def _sentences(text: str) -> list[list[str]]:
    """The words of each sentence, as they sound, without the "Hey Atlas" they open with."""
    out = []
    for s in re.split(r"[.?!]+", text.lower()):
        words = " ".join(_WORD.findall(s))
        if out == [] or words.startswith(("hey", "atl", "at l", "etl", "bud")):
            words = _NAME.sub("", words)
        if words:
            out.append([_sound(w) for w in words.split()])
    return out


def _from_prompt(words: list[str], shown: str) -> bool:
    """Nearly all of it is stretches of the prompt: two words or more in a row, or a whole sentence or name."""
    spoken = [_sound(w) for w in _WORD.findall(shown.lower())]
    whole = {tuple(_sound(w) for w in _WORD.findall(p)) for p in re.split(r"[.,?!:]", shown.lower())}
    pairs = set(zip(spoken, spoken[1:]))
    covered = [False] * len(words)
    for i in range(len(words)):
        if i + 1 < len(words) and (words[i], words[i + 1]) in pairs:
            covered[i] = covered[i + 1] = True
        for n in (1, 2, 3):
            if i + n <= len(words) and tuple(words[i:i + n]) in whole:
                covered[i:i + n] = [True] * n
    return sum(covered) >= 0.8 * len(words)


def collapse(text: str) -> str:
    """Words written over and over to the end, once: what Whisper does when it loops, and also when someone says the
    same thing three times. "Heer in the. Heer song. Heer song. Heer song. Hee" -> "Heer song."; "Play Kabira. Play
    Kabira. Play" -> "Play Kabira."; "Kabira. Kabira. Kabira." -> "Kabira.". A word said three times in one breath
    ("more, more, more", "chalo chalo chalo") and a sound ("ba ba ba ba") are left alone. Text before the repeats
    stays, unless it starts as they do: the first try at the same words."""
    toks = list(_WORD.finditer(text))
    keys = [_sound(t.group(0).lower()) for t in toks]
    n_t = len(keys)
    for i in range(n_t):
        for n in range(1, min(12, (n_t - i) // 2) + 1):
            unit = keys[i:i + n]
            if keys[i + n:i + 2 * n] != unit or len(set(unit)) == 1 and n > 1:
                continue
            j = i + n
            while keys[j:j + n] == unit:
                j += n
            # The repeats must run to the end (a loop does), the last one maybe cut off, even inside a word ("Hee").
            left = n_t - j
            if left >= n or keys[j:n_t - 1] != unit[:max(0, left - 1)] or left and not \
                    toks[i + left - 1].group(0).lower().startswith(toks[-1].group(0).lower()):
                continue
            between = text[toks[i + n - 1].end():toks[i + n].start()]
            said = [t.group(0).lower() for t in toks[i:i + n]]
            if n == 1 and not re.search(r"[.?!]", between) \
                    or any(_a_noise(w) or _sound(w) in _INTERJECTIONS for w in said):
                continue  # "chalo chalo chalo" is said so; "Wow. Wow. Wow." is a siren, and must still look like one
            start = toks[i].start() if i > 0 and keys[0] == keys[i] else 0
            end = toks[i + n - 1].end()
            tail = re.match(r"[.?!]", text[end:])
            return text[start:end].strip() + (tail.group(0) if tail else "")
    return text


def _once(words: list[str]) -> list[str]:
    """Words with a run of the same one to six words over and over at the end taken once, commas or not."""
    for i in range(len(words)):
        for n in range(1, min(6, (len(words) - i) // 2) + 1):
            unit = words[i:i + n]
            j = i + n
            while words[j:j + n] == unit:
                j += n
            if j > i + n and words[j:] == unit[:len(words) - j]:
                return words[:i + n]
    return words


def _repeats(sents: list[list[str]], words: list[str]) -> bool:
    if any(a == b for a, b in zip(sents, sents[1:])):
        return True
    # The same one to six words three times in a row.
    return any(words[i:i + n] == words[i + n:i + 2 * n] == words[i + 2 * n:i + 3 * n]
               for n in range(1, 7) for i in range(len(words) - 3 * n + 1))


def _only_sounds(text: str) -> bool:
    """ "Uh, uh." "Hmph.": what it writes for a thump. (It costs "mm-hmm" as a yes; "yes" and "haan" work.)"""
    words = _WORD.findall(text.lower())
    return bool(words) and all(_sound(w) in _INTERJECTIONS or _LONG_SOUND.fullmatch(w) for w in words)


_NAMED = re.compile(r"atl[aeiu]|\bat ?l[aeiu]ss?\b|\betl[aei]s|[एऐअ]टलस|ٹلس|bud", re.I)


def _names_buddy(text: str) -> bool:
    """It names the assistant: Atlas, or Buddy, the old name."""
    return bool(_NAMED.search(text))


def _a_command(text: str) -> bool:
    """ "Stop", "open it", "awaaz kam karo": words Atlas knows, however unsure Whisper is of so short a sound."""
    try:
        from ..router import context, rules
        from . import pipeline

        said = rules.clean(text)
        return said.lower().strip(" .,!?") in _SHORT_WORDS or pipeline.is_stop(said) or context.is_followup(said) \
            or rules.parse(text) is not None
    except Exception:
        log.debug("couldn't look the words up", exc_info=True)
        return False


def needs_second_look(text: str, shown: str, score: float = 0.0) -> bool:
    """Whether the transcript could be Whisper's own: the prompt it was shown, a loop, or a guess."""
    sents = _sentences(text)
    words = [w for s in sents for w in s]
    if words and (_from_prompt(words, shown) or _repeats(sents, words) or collapse(text) != text):
        return True  # ("Hey Atlas." alone asks for nothing)
    if text and score < GIBBERISH_LOGPROB:
        return True  # a quiet voice or noise, words Atlas knows or not: only a second reading tells them apart
    return bool(text) and score < UNSURE_LOGPROB and not _names_buddy(text) and not _a_command(text)


def _a_noise(word: str) -> bool:
    return word in _NOISES or bool(_LONG_SOUND.fullmatch(word))


def _one_sound(text: str) -> bool:
    """ "Wow, wow, wow": one syllable over and over, which every reading of a hum agrees on. Not a word said three
    times: "more, more, more"."""
    words = _WORD.findall(text.lower().replace("-", " "))
    if len(words) < 3 or len(set(words)) > 1:
        return False
    w = words[0]
    return _a_noise(w) or _sound(w) in _INTERJECTIONS or bool(re.fullmatch(r"[b-df-hj-np-tv-xz]+|([aeiou])\1*", w))


def _sounds_alike(words: list[str], words2: list[str]) -> float:
    """How alike two readings sound, 0 to 1, by the names' looser sound keys too: "Heer song" and "Hear song"."""
    try:
        from .. import names

        a, b = ("".join(names.sound(w) for w in x) for x in (words, words2))
        return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0
    except Exception:
        return 0.0


def bears_out(text: str, again: str, score: float, first: float = 0.0, looped: bool = False) -> bool:
    """Whether the second reading agrees with the first: the same words, however unsure, or nearly the same and
    sure of it. looped: the first reading was words written over and over, now once ("collapse")."""
    if _one_sound(text):
        return False
    sents = _sentences(text)
    words, words2 = ([w for s in x for w in s] for x in (sents, _sentences(again)))
    if looped:
        words2 = _once(words2)  # "Kabirai, kabirai, kabirai." the second time agrees with "Kabirai." said thrice
    a, b = "".join(words), "".join(words2)
    noise = _only_sounds(text) or any(_a_noise(w) for w in _WORD.findall(text.lower()))
    alike = difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0
    if first < GIBBERISH_LOGPROB:
        # Barely sure of it: a quiet voice says the same words twice, surely the second time; noise doesn't.
        return not noise and score >= SURE_LOGPROB and (a == b or max(alike, _sounds_alike(words, words2)) >= GUESS_AGREE)
    if a and a == b and not noise:
        return True
    if first < UNSURE_LOGPROB and not _names_buddy(text):  # a guess
        if b and re.search(r"\d", text):
            return True  # "Uh, 25." and "Uh, twenty-five.": a number is no noise
        return score >= SURE_LOGPROB and max(alike, _sounds_alike(words, words2)) >= GUESS_AGREE
    if alike >= CHECK_AGREE and score >= (CHECK_FLOOR if first > UNSURE_LOGPROB else CHECK_LOGPROB):
        return True
    # One of the examples, said once and surely, stands; written over and over, it is the examples come back.
    trust = TRUST_NAMED if _names_buddy(text) and _names_buddy(again) else TRUST_LOGPROB
    return first > trust and not looped and len(sents) == 1 and not _repeats(sents, words) \
        and _from_prompt(words, HINGLISH_PROMPT) and again.strip().lower() not in HALLUCINATIONS \
        and not (words2 and _from_prompt(words2, CHECK_PROMPT))


def _max_tokens(samples: np.ndarray) -> int:
    """Nobody says more than this in that time, but a loop on noise writes on for seconds."""
    return min(220, 30 + len(samples) * 10 // 16000)


@contextlib.contextmanager
def _final_turn():
    """The local model, for an early or final read: waits for it, and says so while waiting."""
    _final_wants(+1)
    try:
        _local_lock.acquire()
    finally:
        _final_wants(-1)
    try:
        yield
    finally:
        _local_lock.release()


def _local(samples: np.ndarray) -> str:
    with _final_turn():
        translate = bool(db.get_setting("voice.translate_to_english"))
        name = _model_name(translate)
        model = _models.get(name)
        if model is None:
            model = _models[name] = _load(name)
        audio = samples.astype(np.float32)

        def read(shown: str | None, floor: float = GIBBERISH_LOGPROB, low: float | None = None) -> tuple[str, float]:
            # One temperature: the retries Whisper makes on noise cost 2-3 s and never helped.
            segs, _ = model.transcribe(audio, beam_size=3, vad_filter=False, task="transcribe", language="en",
                                       initial_prompt=shown, temperature=0.0, condition_on_previous_text=False,
                                       max_new_tokens=_max_tokens(audio))
            return _speech(segs, floor, low=low)

        if hinglish() and not translate:
            shown = prompt()
            text, sure = read(shown, low=LOW_LOGPROB)
            if not needs_second_look(text, shown, sure):
                return text
            kept = _second_look(text, sure, *read(CHECK_PROMPT, CHECK_FLOOR))
            if kept or not _echoed(text, shown):
                return kept
            # The examples came back ("Kitne baje hain? Kitne baje hain?") and the second reading was no help: unclear
            # words make Whisper go on with the text it was shown. Read with none: what was said may be under them.
            return _plain_look(text, *read(None))
        task = "translate" if translate else "transcribe"
        segs, info = model.transcribe(audio, beam_size=1, vad_filter=False, task=task,
                                      condition_on_previous_text=False)
        segs = list(segs)
        text = " ".join(s.text.strip() for s in segs).strip()
        # Short commands make Whisper guess the language poorly: "Buddy" alone came back as
        # Hindi in Devanagari. When it isn't sure the speech is another language, try English.
        lang = getattr(info, "language", "en")
        prob = getattr(info, "language_probability", 1.0)
        if not translate and lang != "en" and prob < ENGLISH_RETRY_BELOW:
            segs, _ = model.transcribe(audio, beam_size=1, vad_filter=False, task="transcribe", language="en",
                                       condition_on_previous_text=False)
            english = " ".join(s.text.strip() for s in segs).strip()
            log.info("speech looked like %s (%.0f%% sure): %r; as English: %r", lang, 100 * prob, text, english)
            text = english or text
        elif not translate and lang == "en":
            sure = min((getattr(s, "avg_logprob", 0.0) for s in segs), default=0.0)
            if needs_second_look(text, "", sure):
                return _second_look(text, sure, *read(CHECK_PROMPT, CHECK_FLOOR))
        return text


def _second_look(text: str, first: float, again: str, score: float) -> str:
    """The first reading (words written over and over taken once), if the second bears it out, else ""."""
    once, again_once = collapse(text), collapse(again)
    looped = once != text
    # A first reading that is no loop is held against the second as it came too: "Heesong, Heesong, Heesong." and
    # "Heer song, heer song, heer song." agree, but not once the second is taken once ("Heer song").
    if bears_out(once, again_once, score, first, looped=looped) \
            or (not looped and again_once != again and bears_out(once, again, score, first)):
        if once != text:
            log.info("read once: %r (was %r)", once[:80], text[:80])
        return once
    log.info("not speech: %r, read again as %r (score %.2f)", text[:80], again[:80], score)
    return ""


def _echoed(text: str, shown: str) -> bool:
    """The reading was the examples Whisper is shown, come back over and over (as in the owner's log, 1 Dec 2026).
    Not one example once: there the reading with none was only ever made up ("Kabira." in pink noise came back as
    "Kitne baje hain?", then "That'd be nice." with no examples, and went on to the AI as if said)."""
    once = collapse(text)
    words = [w for s in _sentences(once) for w in s]
    return once != text and bool(words) and _from_prompt(words, shown)


def _plain_look(first: str, text: str, score: float) -> str:
    """A reading with no examples shown, after the first reading was the examples come back. Taken only when Whisper
    is sure of it and it is something said: not the examples again, not a loop, not what it writes for noise."""
    once = collapse(text)
    words = [w for s in _sentences(once) for w in s]
    if not words or score < SURE_LOGPROB or once != text or _strip_hallucination(once) == "" \
            or _from_prompt(words, HINGLISH_PROMPT) or _from_prompt(words, CHECK_PROMPT):
        if text:
            log.info("not speech either with no examples: %r (score %.2f)", text[:80], score)
        return ""
    log.info("the examples came back (%r); read with none: %r", first[:60], once[:80])
    return once


# ---------- live words: what has been said so far, for the screen only (voice.partial)
# One greedy read (beam 1) of the audio so far with the local model on the GPU, about 0.27 s on the RTX 4060 for
# 1 to 6 s of audio (the encoder always reads a 30 s window, so it costs nearly what the final read does). It never
# waits for the GPU: while the final read has it, there is no live read. Nothing is read without speech (gate.py),
# on the CPU (seconds each), through Groq (its free limits) or while translating.

_warming = threading.Lock()
_warm_tried = False


def _on_gpu(model) -> bool:
    return getattr(getattr(model, "model", None), "device", "cpu") == "cuda"


def live_words_on() -> bool:
    return db.get_setting("voice.live_words") is not False and not db.get_setting("voice.translate_to_english")


def _live_model(warm: bool):
    """The local model, if it is loaded on the GPU. If it isn't loaded yet (and warm), it starts loading (once),
    in the background, and this read is skipped."""
    global _warm_tried
    model = _models.get(_model_name(False))
    if model is None:
        if warm and not _warm_tried and _warming.acquire(blocking=False):
            _warm_tried = True
            threading.Thread(target=_warm_for_live, daemon=True, name="stt-warm").start()
        return None
    return model if _on_gpu(model) else None


def _warm_for_live() -> None:
    try:
        warm_local()
    finally:
        _warming.release()


def read_partial(samples: np.ndarray, warm: bool = False) -> str:
    """The words so far, or "" (no speech, unsure, the prompt come back, or no fast way to read them now).
    warm: load the local model if it isn't loaded yet (the live voice loop does; tests don't)."""
    if not len(samples) or not live_words_on() or not gate.has_speech(samples):
        return ""
    if _final_waiting or not _local_lock.acquire(blocking=False):
        return ""  # the final read has the GPU, or waits for it: it comes first
    if _final_waiting:  # it began waiting just now
        _local_lock.release()
        return ""
    try:
        model = _live_model(warm)
        if model is None:
            return ""
        audio = samples.astype(np.float32)
        shown = prompt() if hinglish() else ""
        segs, _ = model.transcribe(audio, beam_size=1, vad_filter=False, task="transcribe",
                                   language="en" if hinglish() else None, initial_prompt=shown or None,
                                   temperature=0.0, condition_on_previous_text=False, without_timestamps=True,
                                   max_new_tokens=_max_tokens(audio))
        text, sure = _speech(segs, quiet=True)
    finally:
        _local_lock.release()
    if not text or (shown and needs_second_look(text, shown, sure)):
        return ""
    return _strip_hallucination(text)


def warm_local() -> None:
    """Load the local model ahead of time (in the background) so the first command isn't slow."""
    try:
        _local(np.zeros(16000, dtype=np.float32))
    except Exception:
        log.exception("local STT warm-up failed")


async def _groq(samples: np.ndarray) -> str:
    wav, translate = to_wav(samples), bool(db.get_setting("voice.translate_to_english"))
    if not hinglish():
        return _speech_text(await llm.transcribe_groq(wav, translate))
    shown = prompt()
    text, sure = _speech(await llm.transcribe_groq(wav, translate, prompt=shown, language="en"), low=LOW_LOGPROB)
    if not needs_second_look(text, shown, sure):
        return text
    again = _speech(await llm.transcribe_groq(wav, translate, prompt=CHECK_PROMPT, language="en"), CHECK_FLOOR)
    kept = _second_look(text, sure, *again)
    if kept or not _echoed(text, shown):
        return kept
    return _plain_look(text, *_speech(await llm.transcribe_groq(wav, translate, language="en")))


_groq_said = ""  # why Groq couldn't read the last recording, once logged


async def transcribe(samples: np.ndarray) -> tuple[str, str]:
    """Returns (text, engine)."""
    if not await asyncio.to_thread(gate.has_speech, samples):
        log.info("no speech in the recording (%.1f s)", len(samples) / 16000)
        return "", "gate"
    global _groq_said
    mode = db.get_setting("voice.stt_provider") or "auto"
    unready = llm.groq_stt_unready() if mode == "auto" else ""
    if unready:
        # No key (or resting after a rate limit): not tried at all, and said once, not for every reading.
        if unready != _groq_said:
            _groq_said = unready
            log.info("Groq STT unavailable (%s); using local", unready)
    elif mode in ("auto", "groq"):
        try:
            text = _strip_hallucination(await _groq(samples))
            _groq_said = ""
            return text, "groq"
        except Exception as e:
            if mode == "groq":
                raise
            # Said once, not for every reading (an early and a final one per command): with no key saved it is
            # always the same.
            reason = str(e) or type(e).__name__
            if reason != _groq_said:
                _groq_said = reason
                log.info("Groq STT unavailable (%s); using local", reason)
    text = await asyncio.to_thread(_local, samples)
    return _strip_hallucination(text), "local"


HALLUCINATIONS = {"thank you.", "thanks for watching!", "thank you for watching.", "you", ".", "bye.",
                  "you're welcome.", "thank you", "so, let's go."}


def _strip_hallucination(text: str) -> str:
    # Whisper invents these on near-silence.
    noise = text.strip().lower() in HALLUCINATIONS or _one_sound(text) or _only_sounds(text)
    return "" if noise else text.strip()
