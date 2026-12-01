"""The free tier's speed and robustness: timings in the log, why nobody can answer, a network blip with
one provider, kept connections, and cancellation (fake servers, no real keys)."""

import asyncio
import logging
import time

import httpx
import pytest

from buddy import db
from buddy.router import llm


@pytest.fixture
def server(monkeypatch):
    """A fake provider set: keys per name, and a handler each test may replace."""
    db.connect()
    db.set_setting("llm.providers", [])
    state = {"keys": {"a_key": "k"}, "calls": [], "handler": lambda req: reply()}

    def handle(request: httpx.Request) -> httpx.Response:
        state["calls"].append((request.method, request.url.host))
        return state["handler"](request)

    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    monkeypatch.setattr(llm, "PROVIDERS", {
        "a": llm.Provider("a", "https://a.local/v1", "a_key", "llm.test_model", label="Alpha", models=["m-a"]),
        "b": llm.Provider("b", "https://b.local/v1", "b_key", "llm.test_model", label="Beta", models=["m-b"])})
    monkeypatch.setattr(llm.security, "get_secret", lambda name: state["keys"].get(name))
    for d in (llm._cooldown, llm._failures, llm._rest_why):
        d.clear()
    monkeypatch.setattr(llm, "_last_used", 0.0)
    yield state
    for d in (llm._cooldown, llm._failures, llm._rest_why):
        d.clear()


def reply(text="ok"):
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text}}]})


HI = [{"role": "user", "content": "hi"}]


def boom(exc):
    def handler(req):
        raise exc("no network", request=req)
    return handler


async def test_every_call_is_timed_in_the_log_without_the_key(server, caplog):
    server["keys"]["a_key"] = "sk-very-secret"
    with caplog.at_level(logging.INFO, logger="buddy.llm"):
        await llm.chat(HI)
    line = next(r.getMessage() for r in caplog.records if "free AI call" in r.getMessage())
    assert "a (m-a) HTTP 200 in 0.0 s" in line and "secret" not in caplog.text


async def test_no_key_is_said_as_no_key(server):
    server["keys"].clear()
    with pytest.raises(llm.NoProvider) as e:
        await llm.chat(HI)
    assert e.value.kind == "no_key" and "no free AI provider has an API key yet" in str(e.value)
    assert server["calls"] == []


async def test_rate_limit_is_said_with_the_time_left(server):
    server["handler"] = lambda req: httpx.Response(429, headers={"retry-after": "40"})
    with pytest.raises(llm.NoProvider) as e:
        await llm.chat(HI)
    assert e.value.kind == "failed" and e.value.spoken == "Alpha is rate limited, about 40 seconds left"
    with pytest.raises(llm.NoProvider) as e:
        await llm.chat(HI)
    assert e.value.kind == "resting" and e.value.spoken == "Alpha is rate limited, about 40 seconds left"
    assert "a: rate limited" not in str(e.value) and "a: is rate limited, 40 s left" in str(e.value)
    assert len(server["calls"]) == 1  # nobody was asked while resting


async def test_the_one_back_first_is_said_first(server):
    server["keys"]["b_key"] = "k"
    llm._rest("a", 300, "refused the key")
    llm._rest("b", 20, "is rate limited")
    with pytest.raises(llm.NoProvider) as e:
        await llm.chat(HI)
    assert e.value.spoken == "Beta is rate limited, about 20 seconds left; Alpha refused the key, about 5 minutes left"


async def test_a_blip_with_one_provider_is_tried_again_at_once(server):
    tries = []

    def handler(req):
        tries.append(1)
        if len(tries) == 1:
            raise httpx.ConnectTimeout("slow", request=req)
        return reply()
    server["handler"] = handler
    msg, who = await llm.chat(HI)
    assert (msg["content"], who, len(tries)) == ("ok", "a", 2) and llm._cooldown == {}


@pytest.mark.parametrize("exc", [httpx.ConnectTimeout, httpx.ConnectError])
async def test_one_provider_out_of_reach_rests_ten_seconds_not_a_minute(server, exc):
    server["handler"] = boom(exc)
    with pytest.raises(llm.NoProvider) as e:
        await llm.chat(HI)
    assert len(server["calls"]) == 2
    assert 5 < llm._cooldown["a"] - time.time() <= 10 and llm._failures == {}
    assert e.value.spoken.startswith("Alpha couldn't be reached")


async def test_with_two_providers_a_dead_one_fails_over_at_once(server):
    server["keys"]["b_key"] = "k"

    def handler(req):
        if req.url.host == "a.local":
            raise httpx.ConnectTimeout("slow", request=req)
        return reply()
    server["handler"] = handler
    _, who = await llm.chat(HI)
    assert who == "b" and [h for _, h in server["calls"]] == ["a.local", "b.local"]
    assert llm._cooldown["a"] - time.time() > 50


async def test_a_slow_answer_still_backs_off(server):
    server["handler"] = boom(httpx.ReadTimeout)
    with pytest.raises(llm.NoProvider) as e:
        await llm.chat(HI)
    assert len(server["calls"]) == 1 and llm._cooldown["a"] - time.time() > 50
    assert "Alpha timed out" in e.value.spoken


async def test_a_dropped_kept_connection_is_tried_again(server):
    tries = []

    def handler(req):
        tries.append(1)
        if len(tries) == 1:
            raise httpx.RemoteProtocolError("Server disconnected", request=req)
        return reply()
    server["handler"] = handler
    msg, _ = await llm.chat(HI)
    assert msg["content"] == "ok" and len(tries) == 2


async def test_background_work_leaves_no_rest_behind(server):
    server["handler"] = boom(httpx.ConnectTimeout)
    with pytest.raises(llm.NoProvider):
        await llm.chat(HI, background=True)
    assert llm._cooldown == {} and llm._failures == {}


async def test_warm_opens_the_connection_without_the_key(server):
    seen = []

    def handler(req):
        seen.append((req.method, dict(req.headers)))
        return httpx.Response(404)
    server["handler"] = handler
    await llm.warm()
    await llm.warm()  # just used: nothing to do
    assert len(seen) == 1 and seen[0][0] == "HEAD" and "authorization" not in seen[0][1]
    assert llm._cooldown == {}


async def test_warm_never_fails(server, monkeypatch):
    server["handler"] = boom(httpx.ConnectError)
    await llm.warm()
    assert llm._cooldown == {}
    server["keys"].clear()
    monkeypatch.setattr(llm, "_last_used", 0.0)
    await llm.warm()
    assert len(server["calls"]) == 1


def test_connections_are_kept(monkeypatch):
    monkeypatch.setattr(llm, "_client", None)
    c = llm.client()
    pool = c._transport._pool
    assert pool._keepalive_expiry >= 120 and llm.client() is c
    monkeypatch.setattr(llm, "_client", None)


async def test_cancelling_a_request_cancels_the_call(server):
    started = asyncio.Event()

    async def hang(request):
        started.set()
        await asyncio.sleep(60)
    llm._client = httpx.AsyncClient(transport=httpx.MockTransport(hang))
    from buddy.router.router import Router

    for job in (llm.chat(HI), llm.warm(), Router()._free("who wrote hamlet", "conv-cancel", "test", allow_escalate=False)):
        started.clear()
        llm._last_used = 0.0
        task = asyncio.create_task(job)
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert llm._cooldown == {} and llm._failures == {}
