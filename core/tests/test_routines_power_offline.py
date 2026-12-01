"""Scheduled routines, shutdown/restart/sleep (never for real), and the offline brain (a fake Ollama)."""
import asyncio
import json
import time
from datetime import datetime, timedelta

import httpx
import pytest

from buddy import confirm, db, memory, routines
from buddy.router import llm, router as router_mod, rules
from buddy.tools import power, registry

REAL_DO, REAL_ABORT = power.do, power.abort_windows_shutdown


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    db.connect()
    db.set_setting("routines", {"work mode": ["open vs code", "set volume to 25"]})
    db.set_setting(routines.SCHEDULE_KEY, {})
    db.set_setting(routines.RUNS_KEY, {})
    # The laptop must never be touched: every power action goes here instead.
    done: list[str] = []
    monkeypatch.setattr(power, "do", lambda action: done.append(action))
    monkeypatch.setattr(power, "abort_windows_shutdown", lambda: False)
    monkeypatch.setattr(power, "sleep_states", lambda fresh=False: {"s3": False, "s0": True, "hibernate": True})
    yield done
    if power._pending:
        power._pending["task"].cancel()
        power._pending = None
    llm._local.update(running=False, models=[], pull=None, error="")
    llm._set_online(True)
    llm._cooldown.clear()
    db.set_setting("llm.local_enabled", True)
    db.set_setting(llm.LOCAL.model_setting, None)


@pytest.fixture
def events(monkeypatch):
    got: list[tuple[str, dict]] = []

    async def emit(type_, payload=None):
        got.append((type_, payload or {}))
    monkeypatch.setattr(routines.bus, "emit", emit)
    return got


MON_9 = datetime(2026, 11, 30, 9, 0)  # a Monday


# ------------------------------------------------------------------ what was said: schedules

@pytest.mark.parametrize("text,expected", [
    ("every weekday at 9 run work mode", {"name": "work mode", "time": "09:00", "weekdays": [0, 1, 2, 3, 4]}),
    ("roz subah 9 baje work mode chalao", {"name": "work mode", "time": "09:00", "weekdays": [0, 1, 2, 3, 4, 5, 6]}),
    ("har roz shaam 6 baje work mode on karo", {"name": "work mode", "time": "18:00", "weekdays": [0, 1, 2, 3, 4, 5, 6]}),
    ("run work mode every day at 6:30 pm", {"name": "work mode", "time": "18:30", "weekdays": [0, 1, 2, 3, 4, 5, 6]}),
    ("every monday and wednesday at 7 pm start work mode", {"name": "work mode", "time": "19:00", "weekdays": [0, 2]}),
    ("har weekday saade 9 baje work mode chalao", {"name": "work mode", "time": "09:30", "weekdays": [0, 1, 2, 3, 4]}),
    ("every morning run work mode", {"name": "work mode", "time": "09:00", "weekdays": [0, 1, 2, 3, 4, 5, 6]}),
    ("every sunday at noon run work mode", {"name": "work mode", "time": "12:00", "weekdays": [6]}),
    ("tomorrow at 9 run work mode", {"name": "work mode", "once_at": "2026-12-02T09:00"}),
    ("kal subah paune 8 baje work mode chalao", {"name": "work mode", "once_at": "2026-12-02T07:45"}),
    ("run work mode at 9", {"name": "work mode", "once_at": "2026-12-02T09:00"}),  # 9 has passed today
    ("run work mode at 5 pm", {"name": "work mode", "once_at": "2026-12-01T17:00"}),
])
def test_schedule_said(text, expected):
    now = datetime(2026, 12, 1, 10, 0)  # Tuesday 10 am
    assert routines.parse_request(text, now) == ("schedule_routine", expected)


@pytest.mark.parametrize("text", ["cancel the work mode schedule", "remove the schedule for work mode",
                                  "work mode ka schedule hatao", "stop running work mode automatically"])
def test_unschedule_said(text):
    assert routines.parse_request(text) == ("unschedule_routine", {"name": "work mode"})


@pytest.mark.parametrize("text", ["every day at 9 I hate work mode", "stop work mode", "work mode", "run work mode",
                                  "every weekday at 9 run gym mode", "remind me about work mode at 9",
                                  "every day at 9 open chrome", "what is work mode"])
def test_not_a_schedule(text):
    assert routines.parse_request(text) is None


def test_rules_send_schedules_and_power_to_their_tools():
    assert rules.parse("roz subah 9 baje work mode chalao") == [
        ("schedule_routine", {"name": "work mode", "time": "09:00", "weekdays": [0, 1, 2, 3, 4, 5, 6]})]
    assert rules.parse("10 minute baad laptop band kar do") == [("power", {"action": "shutdown", "minutes": 10})]
    assert memory.find_routine("work mode chalao")[0] == "work mode"


@pytest.mark.parametrize("text", ["log out", "sign out", "windows band karo", "turn off windows", "system band karo",
                                  "restart karo"])
def test_everyday_phrases_reach_the_normal_router_not_a_power_card(text):
    """Power ran first in rules.parse, so these lost the user's real request to a Windows power card."""
    assert not any(name == "power" for name, _ in (rules.parse(text) or []))


# ------------------------------------------------------------------ the schedule itself

def test_describe_and_validate():
    assert routines.describe({"time": "09:00", "weekdays": [0, 1, 2, 3, 4]}) == "every weekday at 9:00 AM"
    assert routines.describe({"time": "18:30", "weekdays": [0, 3]}) == "every Mon and Thu at 6:30 PM"
    assert routines.describe({"time": "00:05", "weekdays": list(range(7))}) == "every day at 12:05 AM"
    now = datetime(2026, 12, 1, 10, 0)
    assert routines.describe({"once_at": "2026-12-02T09:00"}, now) == "once tomorrow at 9:00 AM"
    with pytest.raises(registry.ToolError):
        routines.clean_schedule({"time": "25:00"})
    with pytest.raises(registry.ToolError):
        routines.clean_schedule({"once_at": "2026-12-01T09:00"}, now)  # already passed
    assert routines.clean_schedule({"time": "9:05", "weekdays": [4, 0, 0]}, now)["weekdays"] == [0, 4]


def test_due_once_per_slot_and_across_restarts():
    routines.set_schedule("work mode", {"time": "09:00", "weekdays": [0, 1, 2, 3, 4]}, now=MON_9 - timedelta(days=1))
    assert routines.due(MON_9 - timedelta(minutes=1)) == []  # Sunday's 9:00 isn't a weekday, Monday's not yet
    assert routines.due(MON_9 + timedelta(seconds=5)) == [("work mode", MON_9)]
    routines.mark("work mode", MON_9, "running")
    assert routines.due(MON_9 + timedelta(minutes=3)) == []  # never twice for one slot
    # A restart reads the same database: still handled.
    assert db.get_setting(routines.RUNS_KEY)["work mode"]["slot"] == "2026-11-30T09:00"
    assert routines.due(MON_9 + timedelta(hours=5)) == []
    assert routines.due(MON_9 + timedelta(days=1, minutes=1)) == [("work mode", MON_9 + timedelta(days=1))]


def test_a_new_schedule_does_not_count_the_past_as_missed():
    routines.set_schedule("work mode", {"time": "09:00"}, now=MON_9 + timedelta(hours=1))
    assert routines.due(MON_9 + timedelta(hours=2)) == []
    # Set at 9:00:30 for 9:00: that one still runs.
    routines.set_schedule("work mode", {"time": "09:00"}, now=MON_9 + timedelta(seconds=30))
    assert routines.due(MON_9 + timedelta(seconds=40)) == [("work mode", MON_9)]


async def test_run_due_runs_once_through_the_router(events):
    routines.set_schedule("work mode", {"time": "09:00"}, now=MON_9 - timedelta(days=2))
    asked: list[tuple[str, str]] = []

    async def handle(text, source="voice"):
        asked.append((text, source))
        return "Work mode is ready"
    tasks = await routines.run_due(handle, MON_9 + timedelta(minutes=2))
    await asyncio.gather(*tasks)
    assert asked == [("run work mode", "routine")]
    assert routines.runs()["work mode"]["status"] == "ran"
    assert await routines.run_due(handle, MON_9 + timedelta(minutes=3)) == []
    assert asked == [("run work mode", "routine")]
    assert any(t == "notify" and "Ran" in p["title"] for t, p in events)


async def test_more_than_12_hours_late_is_skipped_with_a_notice(events):
    routines.set_schedule("work mode", {"time": "09:00"}, now=MON_9 - timedelta(days=2))
    called = []

    async def handle(text, source="voice"):
        called.append(text)
        return ""
    late = MON_9 + timedelta(hours=12, minutes=5)
    assert await routines.run_due(handle, late) == []
    assert called == [] and routines.runs()["work mode"]["status"] == "skipped"
    notice = [p for t, p in events if t == "notify"]
    assert notice and "Skipped" in notice[0]["title"] and "12 hours" in notice[0]["body"]
    assert await routines.run_due(handle, late + timedelta(minutes=1)) == []
    assert len([1 for t, _ in events if t == "notify"]) == 1  # told once


async def test_a_one_time_schedule_is_removed_after_it_ran(events):
    routines.set_schedule("work mode", {"once_at": "2026-11-30T09:00"}, now=MON_9 - timedelta(hours=1))

    async def handle(text, source="voice"):
        return "Work mode is ready"
    await asyncio.gather(*await routines.run_due(handle, MON_9 + timedelta(seconds=10)))
    assert "work mode" not in routines.schedules()
    assert routines.runs()["work mode"]["status"] == "ran"


async def test_stop_marks_the_run_stopped(events):
    routines.set_schedule("work mode", {"time": "09:00"}, now=MON_9 - timedelta(days=1))

    async def handle(text, source="voice"):
        await asyncio.sleep(10)
        return ""
    tasks = await routines.run_due(handle, MON_9 + timedelta(seconds=1))
    await asyncio.sleep(0)
    tasks[0].cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    assert routines.runs()["work mode"]["status"] == "stopped"


async def test_a_risky_step_still_asks_and_is_skipped_when_unanswered(monkeypatch):
    """A scheduled routine runs while you're away: the card times out, that step is skipped and named."""
    db.set_setting("routines", {"night mode": ["dangerous step", "safe step"]})
    ran: list[str] = []

    async def risky() -> str:
        ran.append("risky")
        return "did the risky thing"

    async def safe() -> str:
        ran.append("safe")
        return "did the safe thing"
    registry.TOOLS["risky_step"] = registry.Tool("risky_step", "x", risky, risk="confirm")
    registry.TOOLS["safe_step"] = registry.Tool("safe_step", "x", safe)
    cards: list[str] = []

    async def ask(title, detail, kind="action", timeout=None, options=None):
        cards.append(title)
        return "timeout"
    monkeypatch.setattr(confirm, "ask", ask)
    monkeypatch.setattr(registry.confirm, "ask", ask)
    monkeypatch.setattr(rules, "parse", lambda t: [("risky_step", {})] if t == "dangerous step"
                        else [("safe_step", {})] if t == "safe step" else None)
    try:
        reply = await router_mod.Router().handle("run night mode", source="routine")
    finally:
        registry.TOOLS.pop("risky_step", None)
        registry.TOOLS.pop("safe_step", None)
    assert cards == ["Allow Atlas to risky step?"]
    assert ran == ["safe"]
    assert "skipped dangerous step" in reply


async def test_voice_sets_a_schedule_and_a_model_needs_a_card(monkeypatch, events):
    reply = await registry.run_tool("schedule_routine", {"name": "Work Mode", "time": "09:00", "weekdays": [0, 1, 2, 3, 4]},
                                    initiated_by="voice")
    assert reply == "Okay, work mode will run every weekday at 9:00 AM."
    assert routines.schedules()["work mode"]["time"] == "09:00"
    cards = []

    async def ask(title, detail, kind="action", timeout=None, options=None):
        cards.append(detail)
        return "deny"
    monkeypatch.setattr(registry.confirm, "ask", ask)
    reply = await registry.run_tool("schedule_routine", {"name": "work mode", "time": "05:00"}, initiated_by="voice+model")
    assert reply == "The user declined this action." and "every day at 5:00 AM" in cards[0]
    assert routines.schedules()["work mode"]["time"] == "09:00"
    assert "no routine" in await registry.run_tool("schedule_routine", {"name": "gym", "time": "07:00"})
    assert await registry.run_tool("unschedule_routine", {"name": "work mode"}) == \
        "Okay, work mode won't run on its own any more. You can still say “work mode”."
    assert routines.schedules() == {}


# ------------------------------------------------------------------ power

@pytest.mark.parametrize("text,expected", [
    ("shut down the laptop in 10 minutes", {"action": "shutdown", "minutes": 10}),
    ("10 minute baad laptop band kar do", {"action": "shutdown", "minutes": 10}),
    ("laptop band karo", {"action": "shutdown"}),
    ("shutdown karo", {"action": "shutdown"}),
    ("turn off the computer", {"action": "shutdown"}),
    ("in half an hour shut down", {"action": "shutdown", "minutes": 30}),
    ("aadhe ghante baad laptop band kar do", {"action": "shutdown", "minutes": 30}),
    ("restart the computer", {"action": "restart"}),
    ("reboot", {"action": "restart"}),
    ("put the laptop to sleep", {"action": "sleep"}),
    ("laptop ko sula do", {"action": "sleep"}),
    ("put the laptop to sleep in 1 hour", {"action": "sleep", "minutes": 60}),
    ("hibernate", {"action": "hibernate"}),
    ("log off of windows", {"action": "log_off"}),
    ("sign out of windows", {"action": "log_off"}),
    ("log off the laptop", {"action": "log_off"}),
    ("laptop se sign out karo", {"action": "log_off"}),
    ("laptop restart karo", {"action": "restart"}),
    ("shut down windows", {"action": "shutdown"}),
    ("computer band kar do", {"action": "shutdown"}),
    ("switch off the pc", {"action": "shutdown"}),
    ("cancel the shutdown", {"action": "cancel"}),
    ("shutdown cancel karo", {"action": "cancel"}),
    ("laptop band mat karo", {"action": "cancel"}),
    ("don't shut down", {"action": "cancel"}),
])
def test_power_said(text, expected):
    assert power.parse_request(text) == ("power", expected)


@pytest.mark.parametrize("text", ["restart spotify", "restart the song", "turn off the sound", "close the laptop",
                                  "sleep", "go to sleep", "phone band kar do", "tv band kar do", "cancel", "cancel it",
                                  "mera laptop band ho gaya", "how do I shut down a laptop", "sign out of gmail",
                                  "laptop", "shut the door",
                                  # Review: these became Windows power cards before any other rule saw them.
                                  "log out", "sign out", "log off", "sign out karo", "restart karo", "restart kar do",
                                  "turn off windows", "windows band karo", "system band karo", "switch off windows"])
def test_not_power(text):
    assert power.parse_request(text) is None


def test_powercfg_reading():
    this_laptop = """The following sleep states are available on this system:
    Standby (S0 Low Power Idle) Network Connected
    Hibernate
    Fast Startup

The following sleep states are not available on this system:
    Standby (S1)
\tThe system firmware does not support this standby state.
    Standby (S3)
\tThis standby state is disabled when S0 low power idle is supported.
    Hybrid Sleep
"""
    assert power.parse_powercfg(this_laptop) == {"s3": False, "s0": True, "hibernate": True}
    old = """The following sleep states are available on this system:
    Standby (S3)

The following sleep states are not available on this system:
    Hibernate
\tHibernation has not been enabled.
"""
    assert power.parse_powercfg(old) == {"s3": True, "s0": False, "hibernate": False}


async def test_power_always_asks_and_a_no_does_nothing(clean_state, monkeypatch):
    cards = []

    async def ask(title, detail, kind="action", timeout=None, options=None):
        cards.append((title, detail))
        return "deny"
    monkeypatch.setattr(registry.confirm, "ask", ask)
    for by in ("voice", "voice+model"):  # Buddy's own rule asks too
        assert await registry.run_tool("power", {"action": "shutdown"}, initiated_by=by) == "The user declined this action."
    assert clean_state == [] and len(cards) == 2
    assert cards[0][0] == "Shut down the laptop?"
    assert "Shut down the laptop now" in cards[0][1] and "Save your work" in cards[0][1]


async def test_power_now_and_sleep_on_modern_standby(clean_state, monkeypatch):
    cards = []

    async def ask(title, detail, kind="action", timeout=None, options=None):
        cards.append(detail)
        return "allow"
    monkeypatch.setattr(registry.confirm, "ask", ask)
    assert await registry.run_tool("power", {"action": "sleep"}) == "Going to sleep."
    assert clean_state == ["sleep"] and "Modern Standby" in cards[0]


async def test_cant_sleep_fails_without_a_card(clean_state, monkeypatch):
    monkeypatch.setattr(power, "sleep_states", lambda fresh=False: {"s3": False, "s0": False, "hibernate": False})

    async def ask(*a, **k):
        raise AssertionError("no card for something this laptop can't do")
    monkeypatch.setattr(registry.confirm, "ask", ask)
    assert "can't sleep" in await registry.run_tool("power", {"action": "sleep"})
    assert "hibernate is turned off" in await registry.run_tool("power", {"action": "hibernate"})
    assert clean_state == []


async def test_delay_then_cancel_without_a_card(clean_state, monkeypatch):
    async def allow(*a, **k):
        return "allow"
    monkeypatch.setattr(registry.confirm, "ask", allow)
    reply = await registry.run_tool("power", {"action": "shutdown", "minutes": 10})
    assert reply.startswith("Okay, the laptop will shut down at ") and power.pending()["action"] == "shutdown"
    assert power.pending()["at"] == pytest.approx(time.time() + 600, abs=5)

    async def no_card(*a, **k):
        raise AssertionError("cancel never asks")
    monkeypatch.setattr(registry.confirm, "ask", no_card)
    assert await registry.run_tool("power", {"action": "cancel"}) == "Cancelled. The laptop won't shut down."
    assert power.pending() is None and clean_state == []
    assert await registry.run_tool("power", {"action": "cancel"}) == "Nothing was planned, so there's nothing to cancel."


async def test_a_planned_action_runs_at_its_time(clean_state, monkeypatch):
    monkeypatch.setattr(power.bus, "emit", lambda *a, **k: asyncio.sleep(0))
    at = time.time() + 0.05
    task = asyncio.create_task(power._later("restart", at))
    power._pending = {"action": "restart", "at": at, "task": task}
    await task
    assert clean_state == ["restart"] and power.pending() is None


def test_dry_run_never_runs_anything(monkeypatch):
    import subprocess

    monkeypatch.setenv("BUDDY_POWER_DRYRUN", "1")  # conftest sets it for every test
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran a command")))
    monkeypatch.setattr(power.ctypes, "windll", None)
    for action in ("shutdown", "restart", "log_off", "hibernate", "sleep"):
        REAL_DO(action)  # the real one, not the fixture's fake
    assert REAL_ABORT() is False


# ------------------------------------------------------------------ the offline brain

def fake_ollama(monkeypatch, cloud_down=True, tool_call=None, models=("qwen3:4b-instruct-2507-q4_K_M", "buddy-local:latest")):
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.url.host, request.url.path))
        if request.url.host != "127.0.0.1":
            if cloud_down:
                raise httpx.ConnectError("no internet", request=request)
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "from the cloud"}}]})
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": m} for m in models]})
        if request.url.path == "/v1/chat/completions":
            assert "authorization" not in request.headers  # no key is ever sent to Ollama
            body = json.loads(request.content)
            msg = {"role": "assistant", "content": f"local answer from {body['model']}"}
            if tool_call:
                msg = {"role": "assistant", "content": "", "tool_calls": [
                    {"id": "t1", "type": "function", "function": {"name": tool_call[0], "arguments": json.dumps(tool_call[1])}}]}
            return httpx.Response(200, json={"choices": [{"message": msg}]})
        if request.url.path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": "buddy-local", "size_vram": 3_500 * 1024 * 1024}]})
        return httpx.Response(404, json={"error": "not found"})
    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(llm.security, "get_secret", lambda name: "k" if name == "groq_api_key" else None)
    return calls


def test_local_comes_last_or_first_when_offline():
    assert llm._order()[-1] == "ollama_local"
    llm._set_online(False)
    assert llm._order()[0] == "ollama_local"


async def test_local_is_used_only_when_ready(monkeypatch):
    fake_ollama(monkeypatch, models=())
    await llm.refresh_local()
    assert llm.local_status()["running"] and not llm.local_ready()  # running, but no model
    assert [p.name for p in llm.available()] == ["groq"]
    fake_ollama(monkeypatch)
    st = await llm.refresh_local()
    assert st["ready"] and st["model"] == "buddy-local"  # the copy with room for Buddy's tools
    assert [p.name for p in llm.available()] == ["groq", "ollama_local"]
    db.set_setting("llm.local_enabled", False)
    assert [p.name for p in llm.available()] == ["groq"]


async def test_no_internet_answers_on_the_laptop_and_goes_first_next_time(monkeypatch):
    calls = fake_ollama(monkeypatch)
    await llm.refresh_local()
    msg, provider = await llm.chat([{"role": "user", "content": "hi"}])
    assert provider == "ollama_local" and msg["content"] == "local answer from buddy-local"
    assert llm.offline()
    calls.clear()
    llm._cooldown.clear()
    await llm.chat([{"role": "user", "content": "hi again"}])
    assert calls[0] == ("127.0.0.1", "/v1/chat/completions")  # no wait on the cloud first


async def test_with_internet_the_cloud_answers_first(monkeypatch):
    fake_ollama(monkeypatch, cloud_down=False)
    await llm.refresh_local()
    _, provider = await llm.chat([{"role": "user", "content": "hi"}])
    assert provider == "groq" and not llm.offline()


async def test_no_cloud_key_at_all_uses_the_laptop(monkeypatch):
    fake_ollama(monkeypatch)
    monkeypatch.setattr(llm.security, "get_secret", lambda name: None)
    await llm.refresh_local()
    _, provider = await llm.chat([{"role": "user", "content": "hi"}])
    assert provider == "ollama_local"


async def test_download_reports_progress_and_makes_the_copy(monkeypatch):
    sent: list[dict] = []
    created: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "buddy-local:latest"}] if created else []})
        if request.url.path == "/api/pull":
            body = json.loads(request.content)
            if body["model"] != llm.LOCAL_PULL[0]:
                raise AssertionError("pulled a second model")
            lines = [{"status": "pulling manifest"}, {"status": "downloading", "total": 100, "completed": 40},
                     {"status": "downloading", "total": 100, "completed": 100}, {"status": "success"}]
            return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines).encode())
        if request.url.path == "/api/create":
            created.append(json.loads(request.content))
            return httpx.Response(200, json={"status": "success"})
        return httpx.Response(404)
    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async def emit(type_, payload=None):
        sent.append(payload)
    monkeypatch.setattr(llm.bus, "emit", emit)
    assert await llm.pull_local() == "ok"
    assert created == [{"model": "buddy-local", "from": llm.LOCAL_PULL[0], "stream": False,
                        "parameters": {"num_ctx": llm.LOCAL_CONTEXT}}]
    assert db.get_setting(llm.LOCAL.model_setting) == "buddy-local"
    assert llm.local_status()["ready"] and llm.local_status()["pull"] is None


async def test_selftest_uses_buddys_tools(monkeypatch):
    fake_ollama(monkeypatch, tool_call=("open_app", {"name": "notepad"}))
    monkeypatch.setattr(llm, "_gpu_memory", lambda: (6100, 8188))
    got = await llm.local_selftest()
    assert got["ok"] and got["called"][0].startswith("open_app") and got["tools"] > 40
    assert got["model_vram_mb"] == 3500 and got["gpu_total_mb"] == 8188


async def test_after_a_network_blip_the_cloud_is_back_with_the_internet(monkeypatch):
    """With the laptop's model ready, a blip used to rest every online provider for 1-10 minutes, so
    requests kept going to the slow local model long after the internet was back."""
    calls = fake_ollama(monkeypatch)
    keys = {"groq_api_key", "openrouter_api_key"}
    monkeypatch.setattr(llm.security, "get_secret", lambda name: "k" if name in keys else None)
    await llm.refresh_local()
    assert [p.name for p in llm.available()][-1] == "ollama_local" and len(llm.available()) == 3
    _, provider = await llm.chat([{"role": "user", "content": "hi"}])
    assert provider == "ollama_local" and llm.offline()
    # The internet comes back (watch_local's check): the online providers are usable again at once.
    fake_ollama(monkeypatch, cloud_down=False)
    monkeypatch.setattr(llm.security, "get_secret", lambda name: "k" if name in keys else None)
    llm._set_online(True)
    assert [p.name for p in llm.available()][:2] == ["groq", "openrouter"]
    assert not any(n in llm._cooldown for n in ("groq", "openrouter"))
    _, provider = await llm.chat([{"role": "user", "content": "hi again"}])
    assert provider == "groq"


async def test_a_blip_with_one_online_provider_rests_it_briefly(monkeypatch):
    """The laptop's own model is no second online provider: the sole one rests only a few seconds."""
    fake_ollama(monkeypatch)
    await llm.refresh_local()
    assert llm._is_only(llm.PROVIDERS["groq"]) and llm._is_only(llm.LOCAL) is False
    _, provider = await llm.chat([{"role": "user", "content": "hi"}])
    assert provider == "ollama_local"
    assert 0 < llm._seconds_left("groq") <= llm.ONLY_PROVIDER_REST
    assert "groq" not in llm._failures


async def test_rate_limits_still_rest_when_the_internet_comes_back(monkeypatch):
    llm._set_online(False)
    llm._rest("groq", 300, "is rate limited")
    llm._set_online(True)
    assert llm._seconds_left("groq") > 200
