"""Download the local voice models: wake word + voice activity detection (small), and the natural voice (large).

Run once:  uv run python -m buddy.models          (wake word and voice detection, a few MB)
           uv run python -m buddy.models tts      (the natural voice, Kokoro, about 330 MB)
Faster-whisper downloads its own model from Hugging Face on first offline use.
"""

from __future__ import annotations

import logging
import shutil
import tarfile
import threading
import urllib.request
from pathlib import Path

from . import config

log = logging.getLogger("buddy.models")

KWS_NAME = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
KWS_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{KWS_NAME}.tar.bz2"
VAD_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"


def kws_dir() -> Path:
    return config.MODELS_DIR / KWS_NAME


def vad_path() -> Path:
    return config.MODELS_DIR / "silero_vad.onnx"


def _fetch(url: str, dest: Path, progress=None) -> None:
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"downloading {url}")
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        if progress is None:
            shutil.copyfileobj(r, f)
        else:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while chunk := r.read(1 << 20):
                f.write(chunk)
                done += len(chunk)
                progress(done, total)
    tmp.replace(dest)


def _safe_extract(archive: Path, target: Path, keep=None) -> None:
    """keep: only the members whose name it accepts are written (a big archive with parts Atlas doesn't use)."""
    with tarfile.open(archive, "r:bz2") as tar:
        root = target.resolve()
        members = []
        for m in tar.getmembers():
            p = (target / m.name).resolve()
            if not str(p).startswith(str(root)) or m.issym() or m.islnk():
                raise RuntimeError(f"unsafe path in archive: {m.name}")
            if keep is None or keep(m.name):
                members.append(m)
        tar.extractall(target, members=members, filter="data")


def ensure() -> dict[str, bool]:
    config.ensure_dirs()
    if not vad_path().exists():
        _fetch(VAD_URL, vad_path())
    if not (kws_dir() / "tokens.txt").exists():
        archive = config.MODELS_DIR / f"{KWS_NAME}.tar.bz2"
        _fetch(KWS_URL, archive)
        _safe_extract(archive, config.MODELS_DIR)
        archive.unlink(missing_ok=True)
    return status()


def status() -> dict[str, bool]:
    return {"vad": vad_path().exists(), "wake_word": (kws_dir() / "tokens.txt").exists(),
            "tts": tts_ready(), "tts_downloading": bool(_tts_job["running"])}


def voice_ready() -> bool:
    """What listening needs. The natural voice is optional: Windows speaks without it."""
    return vad_path().exists() and (kws_dir() / "tokens.txt").exists()


# ------------------------------------------------------------------ the natural voice (Kokoro)

# Kokoro v1.0 (82M parameters, 54 voices: English, Hindi and others) from sherpa-onnx's model releases.
# About 330 MB to download. Only the files Atlas reads are kept: no espeak data, which sherpa-onnx 2.x ignores.
TTS_NAME = "kokoro-multi-lang-v1_0"
TTS_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{TTS_NAME}.tar.bz2"
TTS_FILES = ("model.onnx", "voices.bin", "tokens.txt", "lexicon-us-en.txt", "LICENSE", "README.md")
TTS_NEEDED = ("model.onnx", "voices.bin", "tokens.txt", "lexicon-us-en.txt")
TTS_SIZE_MB = 330
_tts_job: dict = {"running": False, "done_mb": 0.0, "total_mb": float(TTS_SIZE_MB), "error": None}


def tts_dir() -> Path:
    return config.MODELS_DIR / TTS_NAME


def tts_ready() -> bool:
    return all((tts_dir() / f).exists() for f in TTS_NEEDED)


def tts_job() -> dict:
    return dict(_tts_job)


def _tts_member(name: str) -> bool:
    top, _, rest = name.strip("/").partition("/")
    return top == TTS_NAME and (rest == "" or rest in TTS_FILES)


def ensure_tts(progress=None) -> bool:
    """Download and unpack the natural voice unless it is there. progress(done_bytes, total_bytes)."""
    if tts_ready():
        return True
    if _tts_job["running"]:
        return False
    config.ensure_dirs()
    _tts_job.update(running=True, done_mb=0.0, error=None)

    def track(done: int, total: int) -> None:
        _tts_job["done_mb"] = done / 1e6
        if total:
            _tts_job["total_mb"] = total / 1e6
        if progress:
            progress(done, total)

    archive = config.MODELS_DIR / f"{TTS_NAME}.tar.bz2"
    try:
        _fetch(TTS_URL, archive, track)
        _safe_extract(archive, config.MODELS_DIR, keep=_tts_member)
        if not tts_ready():
            raise RuntimeError("the download didn't have the voice files")
        return True
    except Exception as e:
        _tts_job["error"] = str(e)
        log.exception("natural voice download failed")
        return False
    finally:
        archive.unlink(missing_ok=True)
        archive.with_suffix(archive.suffix + ".part").unlink(missing_ok=True)
        _tts_job["running"] = False


# ---------- "Only my voice": the speaker model (about 28 MB, downloaded when the user sets up a voiceprint)
# 3D-Speaker's CAM++, trained on VoxCeleb. Kept out of status(): voice works without it.
SPEAKER_NAME = "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
SPEAKER_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/{SPEAKER_NAME}"
SPEAKER_MIN_BYTES = 20_000_000  # a cut-off download is smaller than this


def speaker_path() -> Path:
    return config.MODELS_DIR / SPEAKER_NAME


def speaker_ready() -> bool:
    p = speaker_path()
    return p.exists() and p.stat().st_size >= SPEAKER_MIN_BYTES


SPEAKER_SIZE_MB = 28
_speaker_job: dict = {"running": False, "done_mb": 0.0, "total_mb": float(SPEAKER_SIZE_MB), "error": None}
_speaker_lock = threading.Lock()


def speaker_job() -> dict:
    """How the speaker model's download goes: {running, done_mb, total_mb, error}."""
    return dict(_speaker_job)


def ensure_speaker(progress=None) -> bool:
    """Download the speaker model if it isn't here yet. True when it is ready. One download at a time: a
    second call while one runs waits for it. Raises when the download fails (also kept in speaker_job)."""
    with _speaker_lock:
        if speaker_ready():
            return True
        config.ensure_dirs()
        _speaker_job.update(running=True, done_mb=0.0, total_mb=float(SPEAKER_SIZE_MB), error=None)

        def track(done: int, total: int) -> None:
            _speaker_job["done_mb"] = done / 1e6
            if total:
                _speaker_job["total_mb"] = total / 1e6
            if progress:
                progress(done, total)

        try:
            _fetch(SPEAKER_URL, speaker_path(), track)
        except Exception as e:
            _speaker_job["error"] = str(e) or type(e).__name__
            raise
        finally:
            _speaker_job["running"] = False
        return speaker_ready()


if __name__ == "__main__":
    import sys

    if sys.argv[1:] == ["tts"]:
        ok = ensure_tts(lambda d, t: print(f"\r{d / 1e6:.0f} of {t / 1e6:.0f} MB", end="", flush=True))
        print("\nnatural voice ready" if ok else f"\nnatural voice not ready: {_tts_job['error']}")
    else:
        print(ensure())
