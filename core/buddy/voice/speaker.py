"""Only my voice: speaker verification for "Hey Atlas".

The owner records a few short phrases in Settings > Voice, through Atlas's own microphone stream. Each phrase
becomes a voice embedding (3D-Speaker's CAM++ through sherpa-onnx, on the CPU, about 80 ms for 4 s of speech, while Whisper reads the words), and their average,
the voiceprint, is kept in the database. With "Only my voice can wake Atlas" on, every recording begun by a voice
(the wake word, at rest or while Atlas thinks or talks; talking over Atlas; a follow-up) is acted on only when its
speech sounds like the voiceprint. Push to talk and the listen shortcut are keys at the laptop: not checked. Too
little speech to judge passes: a missed command is worse than a stray one, and the transcript check on the wake
word still applies. But a bare "Hey Atlas" let through that way doesn't open the door: the command after it is
judged together with it, and if that is still too little speech, it is not acted on.

The voiceprint never leaves the laptop; it isn't in the settings the phone sees.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any

import numpy as np

from .. import db, models

log = logging.getLogger("buddy.speaker")

RATE, BLOCK = 16000, 512
SETTING = "voice.only_my_voice"
# Measured on synthetic voices (Heera, Ravi, David, Mark, Zira at three speeds, in four rooms; see HANDOFF.md):
# in a room like the one the print was made in, the same voice scored 0.49 to 0.97, another voice at most 0.52.
THRESHOLD = 0.5
MIN_JUDGE_S = 1.0       # less speech than this is too little to judge: it passes
MIN_ENROL_S = 1.0       # a phrase for the voiceprint needs at least this much speech
# How far the voice must stand above the room to be judged: 7.5 dB, or 3 dB less than when the voiceprint was made.
MIN_SNR_DB, SNR_MARGIN_DB = 7.5, 3.0
ENROL_MIN, ENROL_MAX = 5, 8
ENROL_AGREE = 0.4       # every phrase of a voiceprint must sound at least this much like the rest
RECORD_MAX_S = 8.0

_lock = threading.Lock()
_ext: Any = None
_vad: Any = None
_pending: list[tuple[np.ndarray, float]] = []  # the phrases recorded so far for a new voiceprint (embedding, snr)
_cache: dict[str, Any] = {}      # the stored voiceprint, read once


# ---------- the models

def _extractor() -> Any:
    global _ext
    if _ext is None:
        import sherpa_onnx

        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(models.speaker_path()), num_threads=1,
                                                          provider="cpu")
        if not cfg.validate():
            raise RuntimeError("the speaker model is missing or damaged")
        _ext = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
    return _ext


def _detector() -> Any:
    global _vad
    if _vad is None:
        import sherpa_onnx

        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = str(models.vad_path())
        cfg.silero_vad.threshold = 0.4
        cfg.silero_vad.min_silence_duration = 0.2
        cfg.silero_vad.min_speech_duration = 0.1
        cfg.sample_rate = RATE
        cfg.num_threads = 1
        _vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=30)
    return _vad


def _spans(x: np.ndarray) -> list[tuple[int, int]]:
    """(start, length) of each stretch of speech. The detector hears a level-matched copy."""
    peak = float(np.abs(x).max()) if len(x) else 0.0
    if peak < 1e-4:
        return []
    gain = float(np.clip(0.5 / peak, 1.0, 100.0))
    pad = np.concatenate([x, np.zeros(-len(x) % BLOCK, np.float32)])
    vad = _detector()
    vad.reset()
    spans: list[tuple[int, int]] = []
    try:
        for i in range(0, len(pad), BLOCK):
            vad.accept_waveform(np.clip(pad[i:i + BLOCK] * gain, -1, 1).astype(np.float32))
            while not vad.empty():
                spans.append((vad.front.start, len(vad.front.samples)))
                vad.pop()
        vad.flush()
        while not vad.empty():
            spans.append((vad.front.start, len(vad.front.samples)))
            vad.pop()
    finally:
        vad.reset()
    return [(s, min(n, len(x) - s)) for s, n in spans if s < len(x)]


def _split(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the speech, joined; the room between and around it)."""
    spans = _spans(x)
    mask = np.zeros(len(x), bool)
    for s, n in spans:
        mask[s:s + n] = True
    return x[mask], x[~mask]


def speech_only(samples: np.ndarray) -> np.ndarray:
    """The parts of a recording where somebody speaks, joined (silence and the room between words say little
    about whose voice it is)."""
    return _split(np.asarray(samples, dtype=np.float32))[0]


def _snr(speech: np.ndarray, room: np.ndarray) -> float:
    if len(speech) < BLOCK:
        return 0.0
    if len(room) < 0.15 * RATE:
        return 99.0  # no quiet part to measure the room by: as if clean
    level = lambda a: float(np.sqrt(np.mean(a.astype(np.float64) ** 2))) + 1e-7  # noqa: E731
    return 20 * float(np.log10(level(speech) / level(room)))


def snr_db(samples: np.ndarray) -> float:
    """How far the voice stands above the room, in dB: the speech against the parts between and around it."""
    with _lock:
        return _snr(*_split(np.asarray(samples, dtype=np.float32)))


def embed(samples: np.ndarray, min_speech_s: float = MIN_JUDGE_S) -> tuple[np.ndarray | None, float]:
    """(unit-length voice embedding, seconds of speech); no embedding when there's too little speech."""
    v, secs, _snr_ = _embed(samples, min_speech_s)
    return v, secs


def _embed(samples: np.ndarray, min_speech_s: float) -> tuple[np.ndarray | None, float, float]:
    with _lock:
        speech, room = _split(np.asarray(samples, dtype=np.float32))
        secs, snr = len(speech) / RATE, _snr(speech, room)
        if secs < min_speech_s:
            return None, secs, snr
        ext = _extractor()
        stream = ext.create_stream()
        stream.accept_waveform(RATE, speech)
        stream.input_finished()
        v = np.asarray(ext.compute(stream), dtype=np.float32)
    n = float(np.linalg.norm(v))
    return (v / n if n > 0 else None), secs, snr


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


def average(embeddings: list[np.ndarray]) -> np.ndarray:
    m = np.mean([e / (np.linalg.norm(e) + 1e-9) for e in embeddings], axis=0)
    return (m / (np.linalg.norm(m) + 1e-9)).astype(np.float32)


# ---------- the stored voiceprint (its own table: kept apart from the settings the clients get)

def _table() -> None:
    db.x("CREATE TABLE IF NOT EXISTS voiceprint (id INTEGER PRIMARY KEY CHECK (id = 1), embedding TEXT NOT NULL, "
         "model TEXT NOT NULL, phrases INTEGER NOT NULL, snr REAL NOT NULL, created_at REAL NOT NULL)")


def stored() -> dict[str, Any] | None:
    if "print" not in _cache:
        _table()
        rows = db.q("SELECT embedding, model, phrases, snr, created_at FROM voiceprint WHERE id=1")
        row = rows[0] if rows else None
        if row and row["model"] == models.SPEAKER_NAME:
            row = {**row, "embedding": np.asarray(json.loads(row["embedding"]), dtype=np.float32)}
        else:
            row = None  # none, or made with another model: it can't be compared
        _cache["print"] = row
    return _cache["print"]


def save(embedding: np.ndarray, phrases: int, snr: float, now: float | None = None) -> None:
    _table()
    db.x("INSERT INTO voiceprint(id, embedding, model, phrases, snr, created_at) VALUES(1, ?, ?, ?, ?, ?) "
         "ON CONFLICT(id) DO UPDATE SET embedding=excluded.embedding, model=excluded.model, "
         "phrases=excluded.phrases, snr=excluded.snr, created_at=excluded.created_at",
         (json.dumps([round(float(v), 6) for v in embedding]), models.SPEAKER_NAME, phrases, round(snr, 1),
          now or time.time()))
    _cache.pop("print", None)


def delete() -> None:
    _table()
    db.x("DELETE FROM voiceprint")
    _cache.pop("print", None)
    _pending.clear()
    db.set_setting(SETTING, False)


def enrolled() -> bool:
    return stored() is not None


def gate_on() -> bool:
    return bool(db.get_setting(SETTING)) and enrolled()


# ---------- the check

def judge(emb: np.ndarray | None, secs: float, snr: float, vp: dict[str, Any]) -> tuple[bool, float | None, str]:
    """(act on it, score, why). Too little speech, or a room much noisier than the one the voiceprint was made in,
    can't be judged: noise pulls every voice towards the same place (the owner then scored 0.2 to 0.5)."""
    if emb is None:
        return True, None, f"too little speech to tell ({secs:.1f} s)"
    if snr < min(MIN_SNR_DB, float(vp.get("snr") or 99) - SNR_MARGIN_DB):
        return True, None, f"too noisy to tell ({snr:.0f} dB)"
    score = similarity(emb, vp["embedding"])
    return score >= THRESHOLD, score, f"score {score:.2f}"


def verify(samples: np.ndarray, strict: bool = False) -> tuple[bool, float | None]:
    """(act on it, score). Passes when the check is off, there is no voiceprint or model, or it can't be judged.
    strict: too little speech does not pass (a bare "Hey Atlas" and the command after it, judged together)."""
    try:
        vp = stored() if bool(db.get_setting(SETTING)) else None
        if vp is None or not models.speaker_ready():
            return True, None
        emb, secs, snr = _embed(samples, MIN_JUDGE_S)
        ok, score, why = judge(emb, secs, snr, vp)
        if strict and emb is None:
            log.info("whose voice: %s, with the wake word before it; not acted on", why)
            return False, None
        if score is None:
            log.info("whose voice: %s; letting it through", why)
        return ok, score
    except Exception:
        log.exception("voice check failed; letting it through")
        return True, None


# ---------- setting up a voiceprint (Settings > Voice)

def status() -> dict[str, Any]:
    p = stored()
    return {"enrolled": p is not None, "phrases": p["phrases"] if p else 0, "created_at": p["created_at"] if p else None,
            "recorded": len(_pending), "needed": ENROL_MIN, "most": ENROL_MAX, "model": models.speaker_ready(),
            "downloading": bool(_download_tasks) or models.speaker_job()["running"], "on": gate_on()}


def add_phrase(samples: np.ndarray) -> dict[str, Any]:
    """One recorded phrase for a new voiceprint."""
    if len(_pending) >= ENROL_MAX:
        return {"error": f"That's {ENROL_MAX} phrases already. Save the voiceprint, or start again."}
    emb, secs, snr = _embed(samples, MIN_ENROL_S)
    if emb is None:
        return {"error": "I didn't hear enough. Say the whole phrase, a little louder.", "speech": round(secs, 2)}
    if _pending and similarity(emb, average([e for e, _ in _pending])) < ENROL_AGREE:
        return {"error": "That sounded like a different voice. Say it again yourself, in a quiet moment.",
                "speech": round(secs, 2)}
    _pending.append((emb, snr))
    return {"ok": True, "speech": round(secs, 2), "recorded": len(_pending)}


def finish() -> dict[str, Any]:
    if len(_pending) < ENROL_MIN:
        return {"error": f"Record at least {ENROL_MIN} phrases first."}
    embs = [e for e, _ in _pending]
    mean = average(embs)
    if any(similarity(e, mean) < ENROL_AGREE for e in embs):
        _pending.clear()
        return {"error": "Some phrases didn't sound alike. Please record them again."}
    n, snr = len(embs), float(np.median([s for _, s in _pending]))
    save(mean, n, snr)
    _pending.clear()
    log.info("voiceprint saved from %d phrases (room %.0f dB below the voice)", n, snr)
    return {"ok": True, "phrases": n}


def reset() -> None:
    _pending.clear()


_download_tasks: set = set()
PROGRESS_EVERY_S = 1.0


def start_model_download() -> bool:
    """Starts fetching the speaker model in the background unless it is here or already coming. True when
    this call started it. Progress and the end go out as "voiceprint.model" {job, status, done, error?}."""
    import asyncio

    if models.speaker_ready() or models.speaker_job()["running"] or _download_tasks:
        return False
    task = asyncio.get_running_loop().create_task(_download_model())
    _download_tasks.add(task)
    task.add_done_callback(_download_tasks.discard)
    return True


async def _download_model() -> None:
    import asyncio
    import time

    from ..bus import bus

    loop = asyncio.get_running_loop()
    last = [0.0]

    def progress(done: int, total: int) -> None:
        now = time.monotonic()
        if now - last[0] >= PROGRESS_EVERY_S:
            last[0] = now
            asyncio.run_coroutine_threadsafe(
                bus.emit("voiceprint.model", {"job": models.speaker_job(), "done": False}), loop)

    await bus.emit("voiceprint.model", {"job": models.speaker_job(), "done": False})
    error = None
    try:
        if not await asyncio.to_thread(models.ensure_speaker, progress):
            error = "The voice model didn't download completely. Try again."
    except Exception as e:
        log.warning("couldn't download the speaker model: %s", e)
        error = "Couldn't download the voice model. Check the internet and try again."
    await bus.emit("voiceprint.model", {"job": models.speaker_job(), "status": status(), "done": True,
                                        **({"error": error} if error else {})})


async def command(t: str, p: dict[str, Any], voice: Any) -> dict[str, Any]:
    """The Settings window's voiceprint.* messages."""
    import asyncio

    if t == "voiceprint.status":
        return status()
    if t == "voiceprint.reset":
        reset()
        return status()
    if t == "voiceprint.delete":
        delete()
        log.info("voiceprint deleted")
        return status()
    if t == "voiceprint.save":
        res = await asyncio.to_thread(finish)
        return {**res, "status": status()}
    if t == "voiceprint.prepare":
        # Set up was pressed: the voice model (about 28 MB) is fetched now, while Settings says so, and not after
        # Record, when the user would say the phrase to a microphone that isn't recording yet. It is answered at
        # once (a slow line would pass Settings' 120 s wait for an answer); "voiceprint.model" events say how
        # the download goes and when it is done.
        if not models.speaker_ready():
            start_model_download()
            return {"ok": True, "downloading": True, "job": models.speaker_job(), "status": status()}
        return {"ok": True, "status": status()}
    if t == "voiceprint.record":
        if voice is None or voice.state == "off":
            return {"error": "Atlas's microphone is off. Turn voice on first."}
        if voice.muted:
            return {"error": "The microphone is muted in Atlas. Unmute it first."}
        if not models.speaker_ready():
            # Never record while or straight after a download: the phrase would be said to nothing.
            start_model_download()
            return {"error": "The voice model is still downloading. Press Record once it's ready.",
                    "downloading": True, "job": models.speaker_job(), "status": status()}
        try:
            seconds = float(p.get("seconds") or 4)
        except (TypeError, ValueError):
            seconds = 4.0
        seconds = min(max(seconds, 1.5), RECORD_MAX_S)
        try:
            audio = await asyncio.to_thread(voice.capture, seconds)
        except RuntimeError as e:
            return {"error": str(e)}
        res = await asyncio.to_thread(add_phrase, audio)
        return {**res, "status": status()}
    return {"error": f"unknown message type {t}"}
