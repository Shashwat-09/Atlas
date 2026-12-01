import os
import sys
import tempfile
from pathlib import Path

# Isolate every test run from the real Buddy data folder.
_tmp = tempfile.mkdtemp(prefix="buddy-test-")
os.environ["BUDDY_DATA_DIR"] = _tmp
# Research reports (research_job.py) go here, never into the owner's Documents.
os.environ["BUDDY_RESEARCH_DIR"] = os.path.join(_tmp, "Atlas Research")
# Never shut down, restart, sleep or sign out the laptop the tests run on (tools/power.py only logs).
os.environ["BUDDY_POWER_DRYRUN"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """No test may reach the internet, above all a free AI with the owner's real key. Fakes use
    httpx.MockTransport, which this leaves alone."""
    async def refuse(self, request):
        raise AssertionError(f"a test tried to reach {request.url.host}")
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)


@pytest.fixture(autouse=True)
def no_antigravity(monkeypatch):
    """No test may start the owner's real Antigravity (it would use their plan). Tests of the
    Antigravity brain put a fake agy in its place."""
    from buddy.router import antigravity

    monkeypatch.setattr(antigravity, "exe_path", lambda: None)


@pytest.fixture(autouse=True)
def no_chatgpt(monkeypatch):
    """No test may start the owner's real Codex (it would use their ChatGPT plan). Tests of the ChatGPT
    brain put a fake app-server in its place (tests/fake_codex.py)."""
    from buddy.router import chatgpt

    monkeypatch.setattr(chatgpt, "exe_path", lambda: None)
