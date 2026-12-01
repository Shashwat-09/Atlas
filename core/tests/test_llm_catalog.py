"""The free AI provider catalog: order, keys, model choice, provider quirks (fake server, no real keys)."""
import json
import re

import httpx
import pytest

from buddy import db, security
from buddy.router import llm


@pytest.fixture
def keys(monkeypatch):
    """Pretend these secrets are saved."""
    saved: dict[str, str] = {}
    monkeypatch.setattr(llm.security, "get_secret", lambda name: saved.get(name))
    db.connect()
    db.set_setting("llm.providers", [])
    yield saved
    llm._cooldown.clear()
    db.set_setting("llm.providers", [])


def fake_server(monkeypatch, handler):
    calls = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        calls.append((request.method, str(request.url), body, dict(request.headers)))
        return handler(request, body)

    monkeypatch.setattr(llm, "_client", httpx.AsyncClient(transport=httpx.MockTransport(wrapped)))
    return calls


def reply(text="ok"):
    return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": text}}]})


def test_catalog_is_well_formed():
    names = [p.name for p in llm.CATALOG]
    assert len(names) == len(set(names)) >= 10
    for p in llm.CATALOG:
        assert p.base_url.startswith("https://") and p.key_url.startswith("https://"), p.name
        assert p.secret == f"{p.name}_api_key" and p.model_setting == f"llm.{p.name}_model"
        assert p.models and p.label and p.note, p.name
    # Every key the catalog needs can be stored.
    known = security.known_secrets()
    for p in llm.CATALOG:
        assert p.secret in known
        if p.account_secret:
            assert p.account_secret in known


def test_saved_order_first_then_the_rest(keys):
    db.set_setting("llm.providers", ["mistral", "groq", "nonsense"])
    order = llm._order()
    assert order[:2] == ["mistral", "groq"]
    assert set(order) == set(llm.PROVIDERS) and "nonsense" not in order


def test_only_providers_with_keys_are_used(keys):
    keys["mistral_api_key"] = "k"
    keys["cloudflare_api_key"] = "k"  # no account ID yet: can't build its URL
    assert [p.name for p in llm.available()] == ["mistral"]
    keys["cloudflare_account_id"] = "abc123"
    names = [p.name for p in llm.available()]
    assert "cloudflare" in names
    assert llm.PROVIDERS["cloudflare"].url() == "https://api.cloudflare.com/client/v4/accounts/abc123/ai/v1"
    assert [p.name for p in llm.available(vision=True)] == []  # only Gemini does vision


async def test_provider_quirks_in_the_request(keys, monkeypatch):
    calls = fake_server(monkeypatch, lambda req, body: reply())
    tools = [{"type": "function", "function": {"name": "t", "parameters": {"type": "object", "properties": {}}}}]
    keys["zai_api_key"] = "k"
    await llm.chat([{"role": "user", "content": "hi"}], tools=tools)
    body = calls[-1][2]
    assert body["thinking"] == {"type": "disabled"} and body["tool_choice"] == "auto"
    keys.clear()
    keys["ollama_api_key"] = "k"
    await llm.chat([{"role": "user", "content": "hi"}], tools=tools)
    body = calls[-1][2]
    assert "tools" in body and "tool_choice" not in body  # Ollama Cloud rejects tool_choice
    assert calls[-1][3]["authorization"] == "Bearer k"


async def test_refused_key_rests_and_next_provider_answers(keys, monkeypatch):
    def handler(req, body):
        return httpx.Response(401, text="bad key") if "groq" in str(req.url) else reply("from mistral")
    fake_server(monkeypatch, handler)
    keys["groq_api_key"] = "bad"
    keys["mistral_api_key"] = "good"
    msg, name = await llm.chat([{"role": "user", "content": "hi"}])
    assert (msg["content"], name) == ("from mistral", "mistral")
    assert llm._cooldown.get("groq", 0) > 0


async def test_retired_model_is_forgotten(keys, monkeypatch):
    fake_server(monkeypatch, lambda req, body: httpx.Response(404, text='{"error": "The model `old-x` does not exist"}'))
    keys["groq_api_key"] = "k"
    db.set_setting("llm.groq_model", "old-x")
    with pytest.raises(llm.NoProvider):
        await llm.chat([{"role": "user", "content": "hi"}])
    assert db.get_setting("llm.groq_model") is None
    assert llm.model_for(llm.PROVIDERS["groq"]) == llm.PROVIDERS["groq"].models[0]


def test_pick_model():
    p = llm.PROVIDERS["nvidia"]
    assert llm.pick_model(p, ["x/embed-1", "z-ai/glm-5.3-flash", "nvidia/nemotron-3.5-lightning-30b-a3b"]) \
        == "nvidia/nemotron-3.5-lightning-30b-a3b"
    # None of the preferred ones: a chat model, never an embedding or guard model.
    assert llm.pick_model(p, ["nv-embedqa", "llama-guard-4", "acme/big-instruct"]) == "acme/big-instruct"
    assert llm.pick_model(p, ["nv-embedqa", "whisper-large"]) is None


async def test_saving_a_key_picks_a_model_it_really_has(keys, monkeypatch):
    def handler(req, body):
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "models/gemini-3.6-flash"}, {"id": "text-embedding-005"}]})
        return reply()
    fake_server(monkeypatch, handler)
    keys["gemini_api_key"] = "k"
    db.set_setting("llm.gemini_model", None)
    assert await llm.test_key("gemini") == "ok"
    assert db.get_setting("llm.gemini_model") == "gemini-3.6-flash"


async def test_key_check_results(keys, monkeypatch):
    def handler(req, body):
        if "cohere" in str(req.url):
            # No model list here: Buddy falls back to a one-token chat.
            return httpx.Response(404) if req.url.path.endswith("/models") else reply()
        return httpx.Response(401)
    fake_server(monkeypatch, handler)
    assert await llm.test_key("groq") == "no key saved"
    keys["groq_api_key"] = "k"
    assert await llm.test_key("groq") == "the key was refused"
    keys["cohere_api_key"] = "k"
    assert await llm.test_key("cohere") == "ok"
    keys["cloudflare_api_key"] = "k"
    assert await llm.test_key("cloudflare") == "the account ID is missing"
    assert await llm.test_key("nope") == "unknown provider"


def test_catalog_for_settings_has_no_keys(keys):
    keys["groq_api_key"] = "secret-value"
    rows = llm.catalog()
    # The laptop's own model has no key, so it has its own place in Settings.
    assert {r["id"] for r in rows} == set(llm.PROVIDERS) - {"ollama_local"}
    assert "secret-value" not in json.dumps(rows)


async def test_ordinary_400s_keep_the_model(keys, monkeypatch):
    bodies = [
        '{"error": {"message": "This model\'s maximum context length is 8192 tokens", "type": "invalid_request_error"}}',
        '{"error": {"message": "max_tokens must be <= 8192, the maximum value for this model"}}',
        '{"error": {"code": "tool_use_failed", "message": "Failed to call a function", "failed_generation": "model x"}}',
    ]
    for b in bodies:
        fake_server(monkeypatch, lambda req, body, b=b: httpx.Response(400, text=b))
        keys["groq_api_key"] = "k"
        db.set_setting("llm.groq_model", "llama-3.3-70b-versatile")
        with pytest.raises(llm.NoProvider):
            await llm.chat([{"role": "user", "content": "hi"}])
        assert db.get_setting("llm.groq_model") == "llama-3.3-70b-versatile", b


async def test_retired_preferred_model_moves_to_the_next(keys, monkeypatch):
    fake_server(monkeypatch, lambda req, body: httpx.Response(
        404, json={"error": {"code": "model_not_found", "message": "The model does not exist"}}))
    keys["groq_api_key"] = "k"
    first, second = llm.PROVIDERS["groq"].models[:2]
    db.set_setting("llm.groq_model", first)
    with pytest.raises(llm.NoProvider):
        await llm.chat([{"role": "user", "content": "hi"}])
    assert db.get_setting("llm.groq_model") == second


def test_free_only_providers_never_pick_a_paid_model():
    p = llm.PROVIDERS["openrouter"]
    assert llm.pick_model(p, ["meta-llama/llama-3.3-70b-instruct", "acme/chat-9b:free"]) == "acme/chat-9b:free"
    assert llm.pick_model(p, ["meta-llama/llama-3.3-70b-instruct"]) is None


async def test_public_model_list_does_not_hide_a_bad_key(keys, monkeypatch):
    def handler(req, body):
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "google/gemma-4-31b-it:free"}]})
        return httpx.Response(401, json={"error": {"message": "No auth credentials found"}})
    fake_server(monkeypatch, handler)
    keys["openrouter_api_key"] = "wrong"
    db.set_setting("llm.openrouter_model", None)
    assert await llm.test_key("openrouter") == "the key was refused"
    assert db.get_setting("llm.openrouter_model") is None  # nothing saved from a failed check


async def test_gemini_bad_key_400_and_moderation_403(keys, monkeypatch):
    def handler(req, body):
        if "googleapis" in str(req.url):
            return httpx.Response(400, json=[{"error": {"message": "API key not valid. Please pass a valid API key.",
                                                         "status": "INVALID_ARGUMENT"}}])
        return httpx.Response(403, json={"error": {"message": "Input was flagged by moderation"}})
    fake_server(monkeypatch, handler)
    keys["gemini_api_key"] = "bad"
    keys["openrouter_api_key"] = "good"
    with pytest.raises(llm.NoProvider):
        await llm.chat([{"role": "user", "content": "hi"}])
    assert llm._cooldown.get("gemini", 0) > 0       # bad key: rests
    assert llm._cooldown.get("openrouter", 0) == 0  # one flagged message: no rest


async def test_hung_provider_backs_off(keys, monkeypatch):
    def handler(req, body):
        raise httpx.ReadTimeout("slow")
    fake_server(monkeypatch, handler)
    keys["groq_api_key"] = "k"
    with pytest.raises(llm.NoProvider):
        await llm.chat([{"role": "user", "content": "hi"}])
    first = llm._cooldown["groq"]
    llm._cooldown["groq"] = 0
    with pytest.raises(llm.NoProvider):
        await llm.chat([{"role": "user", "content": "hi"}])
    assert llm._cooldown["groq"] - first > 30  # the second outage rests longer
    llm._failures.clear()


def test_one_key_routers_prefer_auto_free():
    for name, router in [("kilo", "kilo-auto/free"), ("openrouter", "openrouter/free")]:
        p = llm.PROVIDERS[name]
        assert p.models[0] == router
        assert llm.pick_model(p, ["paid/model", "x/y:free", router]) == router
        assert llm.pick_model(p, ["paid/model", "x/y:free"]) == "x/y:free"
        assert all(re.search(p.model_filter, m) for m in p.models)


async def test_openrouter_sends_free_only_fallbacks(monkeypatch):
    sent = {}

    class R:
        status_code = 200
        headers = {}
        text = ""

        def json(self):
            return {"choices": [{"message": {"content": "hi"}}]}

    async def post(url, json=None, headers=None):
        sent.update(json)
        return R()
    monkeypatch.setattr(llm.client(), "post", post)
    monkeypatch.setattr(llm, "available", lambda vision=False: [llm.PROVIDERS["openrouter"]])
    monkeypatch.setattr(llm, "model_for", lambda p: "openrouter/free")
    monkeypatch.setattr(llm, "_headers", lambda p: {})
    await llm.chat([{"role": "user", "content": "hi"}], tools=[{"type": "function", "function": {"name": "t"}}])
    assert sent["models"][0] == "openrouter/free" and len(sent["models"]) == 3
    assert all(m == "openrouter/free" or m.endswith(":free") for m in sent["models"])
    assert sent["provider"] == {"require_parameters": True}
