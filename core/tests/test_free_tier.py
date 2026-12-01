"""The free-model tool loop against a fake OpenAI-compatible server (no real keys or network)."""
import json

import httpx
import pytest

from buddy import db
from buddy.router import llm, router as router_mod
from buddy.tools import registry


@pytest.fixture
def fake_provider(monkeypatch):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        calls.append(body)
        msgs = body["messages"]
        if request.url.host == "rate.limited":
            return httpx.Response(429, headers={"retry-after": "30"})
        if msgs[-1]["role"] == "user":
            # First turn: ask for a tool.
            return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "fake_tool", "arguments": json.dumps({"x": 7})}}]}}]})
        # After the tool result: answer in words.
        assert msgs[-1]["role"] == "tool" and "fourteen" in msgs[-1]["content"]
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "It's fourteen."}}]})

    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(llm, "PROVIDERS", {
        "slow": llm.Provider("slow", "https://rate.limited/v1", "k1", "llm.groq_model"),
        "fake": llm.Provider("fake", "https://fake.local/v1", "k2", "llm.groq_model"),
    })
    monkeypatch.setattr(llm.security, "get_secret", lambda name: "test-key")
    db.connect()
    db.set_setting("llm.providers", ["slow", "fake"])

    async def fake_tool(x: int) -> str:
        return "fourteen" if x == 7 else "?"

    registry.TOOLS["fake_tool"] = registry.Tool("fake_tool", "doubles", fake_tool, {"x": {"type": "integer"}}, ["x"])
    monkeypatch.setattr(router_mod, "FREE_TOOLS", ["fake_tool"])
    yield calls
    registry.TOOLS.pop("fake_tool", None)
    db.set_setting("llm.providers", ["groq", "gemini", "openrouter"])
    llm._cooldown.clear()


async def test_tool_loop_with_failover(fake_provider):
    reply, provider = await router_mod.Router()._free("double seven", "conv-test", "test")
    assert reply == "It's fourteen."
    assert provider == "fake"
    assert llm._cooldown.get("slow", 0) > 0  # rate-limited provider sits out
    sent_tools = [t["function"]["name"] for t in fake_provider[-1]["tools"]]
    assert "fake_tool" in sent_tools and "escalate_to_claude" in sent_tools


async def test_no_keys_raises_noprovider(monkeypatch):
    monkeypatch.setattr(llm.security, "get_secret", lambda name: None)
    with pytest.raises(llm.NoProvider):
        await llm.chat([{"role": "user", "content": "hi"}])
