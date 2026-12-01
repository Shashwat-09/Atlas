"""First-run model setup for an installed Atlas (the app's setup window runs this).

    python -m buddy.setup_models --bundled <install>\\models --whisper small

1. Copies the small models the installer carries (voice detection, wake word) into BUDDY_MODELS_DIR.
2. Downloads the natural voice (Kokoro, about 330 MB): resumes a broken download, retries.
3. Downloads the speech model (faster-whisper; large-v3-turbo with an NVIDIA GPU, small without)
   into the Hugging Face cache (HF_HOME), where voice/stt.py loads it from. Skipped when it is cached.

Prints one JSON line per update: {"fraction": 0..1, "detail": "..."}; the last line is {"ok": true}
or {"error": "..."} (exit code 1). The app reads them (apps/island/src-tauri/src/install.rs).
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import config, models

Emit = Callable[[float, str], None]

ATTEMPTS = 5
CHUNK = 1 << 20

# Share of the step's bar each part takes, by its size. Whisper small is about 480 MB, large-v3-turbo 1.6 GB.
WHISPER_MB = {"small": 484, "large-v3-turbo": 1620, "turbo": 1620}


def _say(obj: dict) -> None:
    print(json.dumps(obj), flush=True)


def _mb(n: float) -> str:
    return f"{n / 1e6:,.0f}"


# ------------------------------------------------------------------ resumable download

def fetch_resumable(url: str, dest: Path, progress: Callable[[int, int], None] | None = None, *,
                    attempts: int = ATTEMPTS, opener=urllib.request.urlopen, sleep=time.sleep,
                    timeout: float = 60) -> None:
    """Download url to dest through dest.part, continuing from what is already there.

    A server that ignores the Range header sends the whole file again: the part is started over.
    Network errors are retried (attempts in all) with a growing pause; the last error is raised.
    """
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    last: Exception | None = None
    for attempt in range(attempts):
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(url, headers={"User-Agent": "Atlas-setup"})
        if have:
            req.add_header("Range", f"bytes={have}-")
        try:
            with opener(req, timeout=timeout) as r:
                status = getattr(r, "status", None) or r.getcode()
                length = int(r.headers.get("Content-Length") or 0)
                if have and status == 206:
                    total = have + length if length else 0
                    mode = "ab"
                else:
                    have, total, mode = 0, length, "wb"
                done = have
                with open(part, mode) as f:
                    while chunk := r.read(CHUNK):
                        f.write(chunk)
                        done += len(chunk)
                        if progress:
                            progress(done, total)
                if total and done < total:
                    raise urllib.error.URLError(f"the download stopped at {done} of {total} bytes")
            part.replace(dest)
            return
        except urllib.error.HTTPError as e:
            if e.code == 416 and have:  # the part is already whole (or the file changed): start over
                part.unlink(missing_ok=True)
            elif 400 <= e.code < 500 and e.code not in (408, 429):
                raise
            last = e
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            last = e
        if attempt + 1 < attempts:
            sleep(min(30, 2 * 2 ** attempt))
    raise last or RuntimeError("download failed")


# ------------------------------------------------------------------ the parts

def copy_bundled(bundled: Path | None) -> list[str]:
    """Copy the installer's small models into the models folder when they aren't there yet."""
    copied = []
    if not bundled or not bundled.is_dir():
        return copied
    config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    for src in bundled.iterdir():
        dst = config.MODELS_DIR / src.name
        if dst.exists():
            continue
        tmp = dst.with_name(dst.name + ".copying")
        if tmp.exists():
            shutil.rmtree(tmp) if tmp.is_dir() else tmp.unlink()
        if src.is_dir():
            shutil.copytree(src, tmp)
        else:
            shutil.copy2(src, tmp)
        tmp.replace(dst)
        copied.append(src.name)
    return copied


def ensure_tts(emit: Emit, fetch=fetch_resumable) -> None:
    """The natural voice. Kept as models.ensure_tts unpacks it, so the rest of the core finds it."""
    if models.tts_ready():
        emit(1.0, "Natural voice is ready")
        return
    archive = config.MODELS_DIR / f"{models.TTS_NAME}.tar.bz2"

    def progress(done: int, total: int) -> None:
        total = total or models.TTS_SIZE_MB * 1_000_000
        emit(min(done / total, 1.0) * 0.95, f"Natural voice: {_mb(done)} of {_mb(total)} MB")

    fetch(models.TTS_URL, archive, progress)
    emit(0.96, "Unpacking the natural voice")
    try:
        models._safe_extract(archive, config.MODELS_DIR, keep=models._tts_member)
    finally:
        archive.unlink(missing_ok=True)
    if not models.tts_ready():
        raise RuntimeError("the natural voice download didn't have the voice files")
    emit(1.0, "Natural voice is ready")


def _whisper_repo(name: str) -> str:
    from faster_whisper.utils import _MODELS

    return name if "/" in name else _MODELS.get(name, name)


def _repo_cache(repo: str) -> Path:
    from huggingface_hub import constants

    return Path(constants.HF_HUB_CACHE) / ("models--" + repo.replace("/", "--"))


def _dir_bytes(d: Path) -> int:
    try:
        return sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
    except OSError:
        return 0


WHISPER_PATTERNS = ["config.json", "preprocessor_config.json", "model.bin", "tokenizer.json", "vocabulary.*"]


def _whisper_total(repo: str, fallback: int) -> int:
    try:
        from huggingface_hub import HfApi

        info = HfApi().model_info(repo, files_metadata=True)
        total = sum(s.size or 0 for s in info.siblings or []
                    if any(fnmatch.fnmatch(s.rfilename, p) for p in WHISPER_PATTERNS))
        return total or fallback
    except Exception:
        return fallback


def ensure_whisper(name: str, emit: Emit, *, download=None, attempts: int = ATTEMPTS, sleep=time.sleep,
                   poll: float = 0.5, total_bytes: int | None = None) -> None:
    """The speech model, through faster-whisper's own download (the same cache stt.py loads from).
    Hugging Face resumes its half-done files itself; this retries and reports the cache's growth."""
    if not name or name == "none":
        emit(1.0, "")
        return
    if download is None:
        from faster_whisper import download_model as download
    try:
        download(name, local_files_only=True)
        emit(1.0, "Speech model is ready")
        return
    except Exception:
        pass
    repo = _whisper_repo(name)
    total = total_bytes or _whisper_total(repo, WHISPER_MB.get(name, 500) * 1_000_000)
    cache = _repo_cache(repo)  # half-done files from an earlier try count: they are resumed
    last: Exception | None = None
    for attempt in range(attempts):
        result: dict = {}

        def run() -> None:
            try:
                download(name)
                result["ok"] = True
            except Exception as e:  # reported below
                result["error"] = e

        t = threading.Thread(target=run, daemon=True)
        t.start()
        while t.is_alive():
            t.join(poll)
            done = _dir_bytes(cache)
            emit(min(done / total, 0.99), f"Speech model: {_mb(min(done, total))} of {_mb(total)} MB")
        if result.get("ok"):
            emit(1.0, "Speech model is ready")
            return
        last = result.get("error")
        if attempt + 1 < attempts:
            emit(0.0, "The download stopped. Trying again")
            sleep(min(30, 2 * 2 ** attempt))
    raise RuntimeError(f"the speech model didn't download: {last}")


# ------------------------------------------------------------------ all of it

def run(bundled: Path | None, whisper: str, *, tts=ensure_tts, stt=ensure_whisper, say=_say) -> None:
    """Copy, then voice, then speech; the step's bar is split by download size."""
    whisper_mb = 0 if whisper in ("", "none") else WHISPER_MB.get(whisper, 500)
    tts_mb = 0 if models.tts_ready() else models.TTS_SIZE_MB
    total = max(1, tts_mb + whisper_mb)
    tts_share = 0.02 + 0.96 * tts_mb / total

    say({"fraction": 0.0, "detail": "Copying the wake word model"})
    copy_bundled(bundled)
    say({"fraction": 0.02, "detail": ""})
    tts(lambda f, d: say({"fraction": round(0.02 + (tts_share - 0.02) * f, 4), "detail": d}))
    stt(whisper, lambda f, d: say({"fraction": round(tts_share + (0.98 - tts_share) * f, 4), "detail": d}))
    if not models.voice_ready():
        raise RuntimeError("the wake word or voice detection model is missing")
    say({"fraction": 1.0, "detail": "Models are ready"})


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bundled", type=Path, default=None, help="the installer's models folder")
    ap.add_argument("--whisper", default="small", help="faster-whisper model name, or none")
    args = ap.parse_args(argv)
    try:
        run(args.bundled, args.whisper)
    except Exception as e:
        _say({"error": str(e) or type(e).__name__})
        return 1
    _say({"ok": True})
    return 0


if __name__ == "__main__":
    sys.exit(main())
