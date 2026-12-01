"""Chrome Remote Desktop status and setup (no real services, browsers or power settings touched)."""
import pytest

from buddy import remote

SC_RUNNING = """SERVICE_NAME: chromoting
        TYPE               : 10  WIN32_OWN_PROCESS
        STATE              : 4  RUNNING
"""
SC_STOPPED = SC_RUNNING.replace("4  RUNNING", "1  STOPPED")
SC_MISSING = "[SC] EnumQueryServicesStatus:OpenService FAILED 1060:\n\nThe specified service does not exist as an installed service.\n"
POWER = """    Current AC Power Setting Index: 0x00000000
    Current DC Power Setting Index: 0x00000384
"""


@pytest.mark.parametrize("out, state", [(SC_RUNNING, "running"), (SC_STOPPED, "stopped"), (SC_MISSING, "missing"), ("", "missing")])
def test_host_state(monkeypatch, out, state):
    monkeypatch.setattr(remote, "_run", lambda args, timeout=8: out)
    assert remote.host_state() == state


def test_sleep_minutes(monkeypatch):
    monkeypatch.setattr(remote, "_run", lambda args, timeout=8: POWER)
    assert remote.sleep_minutes() == {"plugged_in": 0, "battery": 15}


def fake(monkeypatch, sc, power=POWER):
    monkeypatch.setattr(remote, "_run", lambda args, timeout=8: sc if args[0] == "sc" else power)


def test_status_and_tips(monkeypatch):
    fake(monkeypatch, SC_MISSING)
    st = remote.status()
    assert st["ready"] is False and st["access_url"].startswith("https://remotedesktop.google.com")
    assert "Set up" in remote.phone_tip(st)
    fake(monkeypatch, SC_RUNNING)
    assert "Ready" in remote.phone_tip()
    fake(monkeypatch, SC_RUNNING, POWER.replace("0x00000000", "0x00000708"))  # plugged in: 30 min
    assert "sleeps after 30 minutes" in remote.phone_tip()


def test_open_setup_uses_chrome_and_only_googles_page(monkeypatch):
    fake(monkeypatch, SC_MISSING)
    opened = []
    monkeypatch.setattr("buddy.agents.launch._find_chrome", lambda: r"C:\Chrome\chrome.exe")
    monkeypatch.setattr(remote.subprocess, "Popen", lambda args, **k: opened.append(args))
    res = remote.open_setup()
    assert opened == [[r"C:\Chrome\chrome.exe", "https://remotedesktop.google.com/access"]]
    assert res["ok"] and "PIN" in res["message"]


def test_open_setup_without_chrome_uses_default_browser(monkeypatch):
    fake(monkeypatch, SC_RUNNING)
    started = []
    monkeypatch.setattr("buddy.agents.launch._find_chrome", lambda: None)
    monkeypatch.setattr(remote.os, "startfile", lambda u: started.append(u), raising=False)
    res = remote.open_setup()
    assert started == [remote.ACCESS_URL] and "already set up" in res["message"]


def test_tool_reports_ready_without_opening(monkeypatch):
    from buddy.tools import system
    fake(monkeypatch, SC_RUNNING)
    monkeypatch.setattr(remote, "open_setup", lambda: pytest.fail("shouldn't open when ready"))
    assert "Ready" in system.set_up_remote_control()


def test_cached_status_never_runs_anything(monkeypatch):
    monkeypatch.setattr(remote, "_last", None)
    monkeypatch.setattr(remote, "_run", lambda *a, **k: pytest.fail("cached_status must not spawn processes"))
    assert remote.cached_status()["chrome_remote_desktop"] == "unknown"
    monkeypatch.setattr(remote, "_run", lambda args, timeout=8: SC_RUNNING if args[0] == "sc" else POWER)
    remote.status()
    monkeypatch.setattr(remote, "_run", lambda *a, **k: pytest.fail("cached_status must not spawn processes"))
    assert remote.cached_status()["ready"] is True
