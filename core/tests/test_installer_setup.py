"""First-run setup of an installed Atlas: the model step (buddy.setup_models). Fakes only: no network."""

from __future__ import annotations

import io
import json
import tarfile
import urllib.error
from pathlib import Path

import pytest

from buddy import config, models, setup_models


@pytest.fixture
def models_dir(tmp_path, monkeypatch):
    d = tmp_path / "models"
    monkeypatch.setattr(config, "MODELS_DIR", d)
    return d


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200, length: int | None = None, fail_after: int | None = None):
        self.body, self.status, self.pos, self.fail_after = body, status, 0, fail_after
        self.headers = {"Content-Length": str(len(body) if length is None else length)}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def getcode(self):
        return self.status

    def read(self, n):
        if self.fail_after is not None and self.pos >= self.fail_after:
            raise ConnectionResetError("network dropped")
        end = len(self.body) if self.fail_after is None else min(len(self.body), self.fail_after)
        chunk = self.body[self.pos:min(self.pos + min(n, 7), end)]
        self.pos += len(chunk)
        return chunk


class FakeServer:
    """Serves one file; honours Range unless told not to; drops the first connection part way."""

    def __init__(self, data: bytes, ranges: bool = True, drop_first_at: int | None = None):
        self.data, self.ranges, self.drop = data, ranges, drop_first_at
        self.calls: list[dict] = []

    def __call__(self, req, timeout=None):
        rng = req.get_header("Range")
        self.calls.append({"range": rng, "agent": req.get_header("User-agent")})
        drop, self.drop = self.drop, None
        if rng and self.ranges:
            start = int(rng.split("=")[1].rstrip("-"))
            if start >= len(self.data):
                raise urllib.error.HTTPError(req.full_url, 416, "Range Not Satisfiable", {}, None)
            return FakeResponse(self.data[start:], status=206, fail_after=drop)
        return FakeResponse(self.data, status=200, fail_after=drop)


DATA = bytes(range(256)) * 40  # 10 KB


def test_download_resumes_after_a_drop(tmp_path):
    server = FakeServer(DATA, drop_first_at=3000)
    sleeps, seen = [], []
    dest = tmp_path / "voice.tar.bz2"
    setup_models.fetch_resumable("https://example.invalid/v", dest, lambda d, t: seen.append((d, t)),
                                 opener=server, sleep=sleeps.append)
    assert dest.read_bytes() == DATA
    assert not (tmp_path / "voice.tar.bz2.part").exists()
    assert server.calls[0]["range"] is None
    assert server.calls[1]["range"] == "bytes=3000-"   # carried on, not started over
    assert len(sleeps) == 1
    assert seen[-1] == (len(DATA), len(DATA))


def test_download_starts_over_when_the_server_ignores_range(tmp_path):
    dest = tmp_path / "f.bin"
    (tmp_path / "f.bin.part").write_bytes(b"old junk")
    server = FakeServer(DATA, ranges=False)
    setup_models.fetch_resumable("https://example.invalid/f", dest, opener=server, sleep=lambda s: None)
    assert dest.read_bytes() == DATA
    assert server.calls[0]["range"] == "bytes=8-"


def test_download_with_a_finished_part_starts_over(tmp_path):
    dest = tmp_path / "f.bin"
    (tmp_path / "f.bin.part").write_bytes(DATA)
    server = FakeServer(DATA)
    setup_models.fetch_resumable("https://example.invalid/f", dest, opener=server, sleep=lambda s: None)
    assert dest.read_bytes() == DATA
    assert [c["range"] for c in server.calls] == [f"bytes={len(DATA)}-", None]


def test_download_gives_up_on_not_found_at_once(tmp_path):
    def gone(req, timeout=None):
        raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, None)
    sleeps = []
    with pytest.raises(urllib.error.HTTPError):
        setup_models.fetch_resumable("https://example.invalid/x", tmp_path / "x", opener=gone, sleep=sleeps.append)
    assert sleeps == []


def test_download_retries_then_reports_the_last_error(tmp_path):
    def offline(req, timeout=None):
        raise urllib.error.URLError("no internet")
    sleeps = []
    with pytest.raises(urllib.error.URLError):
        setup_models.fetch_resumable("https://example.invalid/x", tmp_path / "x", opener=offline,
                                     sleep=sleeps.append, attempts=3)
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0]


def test_bundled_models_are_copied_once(tmp_path, models_dir):
    bundled = tmp_path / "bundled"
    (bundled / models.KWS_NAME).mkdir(parents=True)
    (bundled / models.KWS_NAME / "tokens.txt").write_text("a")
    (bundled / "silero_vad.onnx").write_bytes(b"vad")
    assert sorted(setup_models.copy_bundled(bundled)) == sorted([models.KWS_NAME, "silero_vad.onnx"])
    assert models.voice_ready()
    (models_dir / "silero_vad.onnx").write_bytes(b"newer")
    assert setup_models.copy_bundled(bundled) == []
    assert (models_dir / "silero_vad.onnx").read_bytes() == b"newer"
    assert setup_models.copy_bundled(None) == []


def _tts_archive() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for name in (*models.TTS_NEEDED, "espeak-ng-data/big.bin"):
            data = b"x" * 10
            info = tarfile.TarInfo(f"{models.TTS_NAME}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_natural_voice_is_downloaded_and_unpacked(models_dir):
    archive = _tts_archive()
    updates = []

    def fetch(url, dest, progress):
        assert url == models.TTS_URL
        dest.parent.mkdir(parents=True, exist_ok=True)
        progress(len(archive) // 2, len(archive))
        dest.write_bytes(archive)
        progress(len(archive), len(archive))

    setup_models.ensure_tts(lambda f, d: updates.append((f, d)), fetch=fetch)
    assert models.tts_ready()
    assert not (models.tts_dir() / "espeak-ng-data").exists()  # only what Buddy reads
    assert not list(models_dir.glob("*.tar.bz2"))
    fractions = [f for f, _ in updates]
    assert fractions == sorted(fractions) and fractions[-1] == 1.0
    assert "Natural voice" in updates[0][1]
    # Already there: nothing to fetch.
    setup_models.ensure_tts(lambda f, d: None, fetch=lambda *a: pytest.fail("fetched again"))


def test_speech_model_cached_is_not_downloaded():
    calls = []

    def download(name, local_files_only=False):
        calls.append(local_files_only)
        return "/cache/model"

    updates = []
    setup_models.ensure_whisper("small", lambda f, d: updates.append(f), download=download, total_bytes=1)
    assert calls == [True] and updates == [1.0]


def test_speech_model_download_is_retried(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_models, "_repo_cache", lambda repo: tmp_path / "hub")
    tries = []

    def download(name, local_files_only=False):
        if local_files_only:
            raise FileNotFoundError("not cached")
        tries.append(name)
        if len(tries) == 1:
            raise OSError("connection reset")
        return "/cache/model"

    updates, sleeps = [], []
    setup_models.ensure_whisper("large-v3-turbo", lambda f, d: updates.append((f, d)), download=download,
                                sleep=sleeps.append, poll=0.01, total_bytes=100)
    assert tries == ["large-v3-turbo", "large-v3-turbo"]
    assert len(sleeps) == 1
    assert updates[-1] == (1.0, "Speech model is ready")
    assert any("Trying again" in d for _, d in updates)


def test_speech_model_gives_up_after_the_last_try(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_models, "_repo_cache", lambda repo: tmp_path / "hub")

    def download(name, local_files_only=False):
        raise OSError("offline")

    with pytest.raises(RuntimeError, match="speech model"):
        setup_models.ensure_whisper("small", lambda f, d: None, download=download, sleep=lambda s: None,
                                    poll=0.01, attempts=2, total_bytes=100)


def test_run_reports_one_rising_bar_and_main_ends_with_ok(tmp_path, models_dir, monkeypatch, capsys):
    bundled = tmp_path / "bundled"
    (bundled / models.KWS_NAME).mkdir(parents=True)
    (bundled / models.KWS_NAME / "tokens.txt").write_text("a")
    (bundled / "silero_vad.onnx").write_bytes(b"vad")

    def tts(emit):
        for f in (0.0, 0.5, 1.0):
            emit(f, "Natural voice")

    def stt(name, emit):
        assert name == "small"
        for f in (0.0, 0.5, 1.0):
            emit(f, "Speech model")

    lines = []
    setup_models.run(bundled, "small", tts=tts, stt=stt, say=lines.append)
    fractions = [ln["fraction"] for ln in lines]
    assert fractions == sorted(fractions)
    assert fractions[-1] == 1.0
    # The voice (330 MB) takes less of the bar than the speech model (484 MB).
    voice = [ln["fraction"] for ln in lines if ln["detail"] == "Natural voice"]
    speech = [ln["fraction"] for ln in lines if ln["detail"] == "Speech model"]
    assert voice[-1] - voice[0] < speech[-1] - speech[0]

    monkeypatch.setattr(setup_models, "run", lambda bundled, whisper: None)
    assert setup_models.main(["--whisper", "small"]) == 0
    assert json.loads(capsys.readouterr().out.strip().splitlines()[-1]) == {"ok": True}

    def broken(bundled, whisper):
        raise RuntimeError("the speech model didn't download: offline")
    monkeypatch.setattr(setup_models, "run", broken)
    assert setup_models.main([]) == 1
    last = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert "offline" in last["error"]


def test_run_fails_without_the_wake_word_model(models_dir):
    with pytest.raises(RuntimeError, match="wake word"):
        setup_models.run(None, "none", tts=lambda emit: None, stt=lambda name, emit: None, say=lambda o: None)


def test_installed_layout_needs_no_repo_paths():
    """An installed core lives at <install>\\core, with the web app at <install>\\apps\\island\\dist:
    the same shape as the repo, so config's paths work unchanged."""
    assert config.PHONE_DIST == config.REPO_DIR / "apps" / "island" / "dist"
    assert config.CORE_DIR.name == "core"
    assert Path(setup_models.__file__).parent == config.CORE_DIR / "buddy"
