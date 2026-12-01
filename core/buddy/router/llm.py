"""Free LLM providers behind one OpenAI-compatible client, with failover.

Providers are tried in the order set in settings ("llm.providers"), then every
other provider in the catalog. A provider without a key is skipped; one that
returns 429 sits out until its cool-down ends; one that fails another way is
skipped for this request and the next one is tried.

The catalog follows github.com/open-free-llm-api/awesome-freellm-apis: free
tiers with an OpenAI-compatible endpoint. Model names change often, so each
provider has a list of preferred models; when a key is saved, Atlas asks the
provider which models it has and keeps the first preferred one that exists.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx

from .. import db, security
from ..bus import bus

log = logging.getLogger("buddy.llm")


@dataclass
class Provider:
    name: str
    base_url: str  # may contain {account_id} (Cloudflare)
    secret: str
    model_setting: str
    vision_ok: bool = False
    label: str = ""
    key_url: str = ""
    note: str = ""  # one plain line shown under the key field
    models: list[str] = field(default_factory=list)  # preferred models, best first
    account_secret: str = ""  # a second value some providers need in the URL
    headers: dict[str, str] = field(default_factory=dict)
    extra_body: dict[str, Any] = field(default_factory=dict)  # provider-specific request fields
    tool_choice: bool = True  # Ollama Cloud rejects tool_choice; it still uses the tools
    model_filter: str = ""  # regex a model must match (OpenRouter and Kilo list paid models too)
    fallback_models: bool = False  # OpenRouter: send a "models" list so it fails over to other free models itself
    local: bool = False  # runs on this laptop (Ollama): no key, no internet; tried last, or first when offline

    def url(self) -> str | None:
        if "{account_id}" not in self.base_url:
            return self.base_url
        account = security.get_secret(self.account_secret) if self.account_secret else None
        return self.base_url.replace("{account_id}", account.strip()) if account else None


def _p(name, label, base_url, key_url, models, note="", vision_ok=False, account_secret="", headers=None,
       extra_body=None, tool_choice=True, model_filter="", fallback_models=False):
    return Provider(name, base_url, f"{name}_api_key", f"llm.{name}_model", vision_ok, label, key_url, note,
                    list(models), account_secret, dict(headers or {}), dict(extra_body or {}), tool_choice,
                    model_filter, fallback_models)


# Order here is the default failover order: fast, generous and good at tool calls first.
# Checked against each provider's own docs on 2026-11-23. Left out from the list: Chutes,
# Cerebras and xAI (need payment), OpenCode Zen (free models only inside OpenCode),
# Glhf (shut down), ModelScope and SiliconFlow (need Chinese real-name verification),
# Aion Labs (not OpenAI-compatible), Cline (CLI only).
CATALOG: list[Provider] = [
    _p("groq", "Groq", "https://api.groq.com/openai/v1", "https://console.groq.com/keys",
       ["llama-3.3-70b-versatile", "openai/gpt-oss-20b", "llama-3.1-8b-instant", "openai/gpt-oss-120b"],
       "Fastest. No card. Also gives Atlas online speech to text."),
    # One key, and the gateway picks a free model that can use tools ("kilo-auto/free",
    # "openrouter/free"), so these keep working as individual free models come and go.
    _p("kilo", "Kilo Code", "https://ai-gateway.kilo.ai/api/v1", "https://app.kilo.ai",
       ["kilo-auto/free", "nvidia/nemotron-3.5-super-vl:free", "nvidia/nemotron-3.5-lightning:free",
        "recursive/flint-v1.0:free"],
       "One key that picks a free model for you, about 200 an hour. No card. Free models may log prompts.",
       model_filter=r"(?:^kilo-auto/free|:free)$"),
    _p("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "https://openrouter.ai/settings/keys",
       ["openrouter/free", "google/gemma-4-31b-it:free", "nvidia/nemotron-3.5-super-vl:free",
        "nvidia/nemotron-3.5-lightning:free"],
       "One key that picks a free model for you, 50 a day (1,000 after a one-time $10). No card.",
       headers={"X-Title": "Atlas"}, model_filter=r"(?:^openrouter/free|:free)$", fallback_models=True),
    _p("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
       "https://aistudio.google.com/apikey",
       ["gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.1-flash-lite", "gemini-2.5-flash-lite"],
       "No card. Also used for vision (what's in my hand?).", vision_ok=True),
    _p("mistral", "Mistral", "https://api.mistral.ai/v1", "https://console.mistral.ai/api-keys",
       ["mistral-small-latest", "ministral-8b-latest", "ministral-14b-latest"],
       "Free Experiment plan. Needs a phone number, no card."),
    _p("nvidia", "NVIDIA NIM", "https://integrate.api.nvidia.com/v1", "https://build.nvidia.com/settings/api-keys",
       ["nvidia/nemotron-3.5-lightning-30b-a3b", "z-ai/glm-5.3-flash", "minimaxai/minimax-m3.1-flash",
        "google/gemma-4-31b-it"],
       "Many open models, about 40 a minute. No card."),
    _p("zai", "Z.ai (GLM)", "https://api.z.ai/api/paas/v4", "https://z.ai/manage-apikey/apikey-list",
       ["glm-4.7-flash", "glm-4.5-flash"],
       "Free GLM Flash models, one request at a time. No card.",
       extra_body={"thinking": {"type": "disabled"}}),  # thinking is on by default and slows replies
    _p("cohere", "Cohere", "https://api.cohere.ai/compatibility/v1", "https://dashboard.cohere.com/api-keys",
       ["command-a-03-2025", "command-r7b-12-2024"],
       "Free trial key, about 1,000 calls a month."),
    _p("cloudflare", "Cloudflare Workers AI", "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1",
       "https://dash.cloudflare.com/profile/api-tokens",
       ["@cf/meta/llama-4-scout-17b-16e-instruct", "@cf/mistralai/mistral-small-3.1-24b-instruct",
        "@cf/meta/llama-3.3-70b-instruct-fp8-fast"],
       "Free daily allowance. Needs your account ID and a Workers AI token.",
       account_secret="cloudflare_account_id"),
    _p("ollama", "Ollama Cloud", "https://ollama.com/v1", "https://ollama.com/settings/keys",
       ["gpt-oss:20b", "gemma4:31b", "glm-5.3-flash", "deepseek-v4.1-flash"],
       "Free cloud models with session limits.", tool_choice=False),
    _p("agnes", "Agnes AI", "https://apihub.agnes-ai.com/v1", "https://platform.agnes-ai.com/settings/apiKeys",
       ["agnes-3.0-flash", "agnes-2.5-flash"], "Free flash models."),
    _p("gonka", "Gonka Broker", "https://proxy.gonkabroker.com/v1", "https://app.gonkabroker.com/signup",
       ["deepseek-ai/DeepSeek-V4-Flash-0731", "zai-org/GLM-5.3-Flash", "MiniMaxAI/MiniMax-M2.7"],
       "Free monthly grant after a phone check."),
    _p("llm7", "LLM7.io", "https://api.llm7.io/v1", "https://dash.llm7.io/",
       ["DeepSeek-V4-Flash-0731", "gemma-3-27b", "gpt-oss:20b"],
       "Free token from its dashboard; limits change."),
]

# The offline brain: Ollama on this laptop. Not in CATALOG (it has no key to list in Settings); it joins the
# failover order at the end, or at the front when there is no internet. See the "offline brain" section below.
OLLAMA_URL = "http://127.0.0.1:11434"
LOCAL_ALIAS = "buddy-local"  # the pulled model with a bigger context window (Atlas's tools need about 4K tokens)
LOCAL_CONTEXT = 8192
# What "Download" pulls: the first that exists. About 2.5 GB, fits next to Whisper on an 8 GB GPU, and the
# instruct (non-thinking) build answers without a long private reasoning first.
LOCAL_PULL = ["qwen3:4b-instruct-2507-q4_K_M", "qwen3:4b"]
LOCAL = Provider("ollama_local", f"{OLLAMA_URL}/v1", "", "llm.ollama_local_model", label="On this laptop (offline)",
                 note="Runs on your laptop with Ollama. Works without internet; slower and simpler than online AI.",
                 models=[LOCAL_ALIAS, *LOCAL_PULL, "qwen3:8b", "qwen2.5:7b", "qwen2.5:3b", "llama3.2:3b"],
                 local=True)

PROVIDERS: dict[str, Provider] = {p.name: p for p in CATALOG}
PROVIDERS[LOCAL.name] = LOCAL

_cooldown: dict[str, float] = {}
_failures: dict[str, int] = {}  # outages in a row, for a growing back-off
_rest_why: dict[str, str] = {}  # what put a provider on its cooldown, in plain words
_last_used = 0.0  # when the connection was last used (see warm)
_client: httpx.AsyncClient | None = None


ONLY_PROVIDER_REST = 10  # seconds a sole provider rests after it couldn't be reached
UNREACHED_WHY = "couldn't be reached"


class NoProvider(Exception):
    """No free provider could answer. kind says why: "no_key" (none is set up), "resting" (all are in a
    cooldown), "failed" (they were tried and didn't answer) or "" (not known). spoken is a short plain
    phrase about which and why, such as "Kilo Code is rate limited, about 40 seconds left"."""

    def __init__(self, message: str = "", kind: str = "", spoken: str = "") -> None:
        super().__init__(message)
        self.kind, self.spoken = kind, spoken


def _rest(name: str, seconds: float, why: str) -> None:
    _cooldown[name] = time.time() + seconds
    _rest_why[name] = why


def _label(name: str) -> str:
    p = PROVIDERS.get(name)
    return (p.label if p else "") or name


def _seconds_left(name: str) -> int:
    return max(0, round(_cooldown.get(name, 0) - time.time()))


def _left_phrase(seconds: int) -> str:
    if seconds < 90:
        return f"about {seconds} seconds left"
    return f"about {round(seconds / 60)} minutes left"


def _spoken(reasons: list[tuple[str, str]]) -> str:
    """ "Kilo Code is rate limited, about 40 seconds left" for up to two providers."""
    out = []
    for name, why in reasons[:2]:
        left = _seconds_left(name)
        out.append(f"{_label(name)} {why}" + (f", {_left_phrase(left)}" if left >= 3 else ""))
    return "; ".join(out)


# Private reasoning some free models put in their replies. It is never shown, spoken or stored.
_THINK_TAGS = r"think|thinking|thought|thoughts|reasoning"
_THINK_BLOCK = re.compile(rf"<\s*({_THINK_TAGS})\b[^>]*>.*?<\s*/\s*\1\s*>", re.I | re.S)
_THINK_OPEN = re.compile(rf"<\s*(?:{_THINK_TAGS})\b[^>]*>", re.I)
_THINK_CLOSE = re.compile(rf"<\s*/\s*(?:{_THINK_TAGS})\s*>", re.I)
# Fields some providers use for the reasoning itself, next to "content".
REASONING_FIELDS = ("reasoning_content", "reasoning", "reasoning_details", "thinking", "thoughts")


# Code in a reply (```fences``` and `inline`): a tag inside it is something being explained, never reasoning.
_CODE = re.compile(r"```.*?(?:```|\Z)|`[^`\n]*`", re.S)
_MASK = "\x01"


def _mask_code(text: str) -> str:
    """The text with every code span replaced by filler of the same length, so positions still match."""
    return _CODE.sub(lambda m: _MASK * len(m.group(0)), text)


def _at_boundary(masked: str, pos: int) -> bool:
    """A tag counts as reasoning only at the start of the reply or after a sentence or line ends:
    "Paris.<think>..." is reasoning, "wraps it in a <think> tag" is prose about the tag."""
    before = masked[:pos].rstrip(" \t")
    return not before or before[-1] in ".!?:\n>"


def strip_reasoning(text: Any) -> str:
    """The reply without any <think>, <thought> or <reasoning> part.

    A tag counts only outside code and at the start of the reply or a sentence (see _at_boundary).
    Closed blocks go. A closing tag with no opening one (the reasoning started before the reply did)
    drops everything up to it. An opening tag that is never closed drops everything after it, unless
    that leaves nothing; then the text after the last closing tag is kept, or "" (callers say something
    plain instead). Text with no tag at all comes back as it was (only trimmed): spacing and code
    indentation are never touched."""
    if not isinstance(text, str) or not text:
        return ""
    if not _THINK_OPEN.search(text) and not _THINK_CLOSE.search(text):
        return text.strip()
    original = text
    t, m = text, _mask_code(text)
    removed = False

    def cut(start: int, end: int) -> None:
        nonlocal t, m, removed
        if t[start - 1:start] in (" ", "\t") and t[end:end + 1] in (" ", "\t"):
            end += 1  # "Paris. <think>x</think> More." keeps one space at the join
        t, m, removed = t[:start] + t[end:], m[:start] + m[end:], True

    while True:  # closed blocks
        block = next((b for b in _THINK_BLOCK.finditer(m) if _at_boundary(m, b.start())), None)
        if block is None:
            break
        cut(block.start(), block.end())
    # A closing tag with no opening tag before it: reasoning that began before the reply did.
    # Leaked reasoning runs straight into its closing tag ("so</think>Paris.") or ends a line; a reply
    # that merely mentions the tag has spaces around it ("close it with </thinking> and ...").
    orphans = [c for c in _THINK_CLOSE.finditer(m)
               if not _THINK_OPEN.search(m, 0, c.start())
               and (removed or _at_boundary(m, c.start()) or (c.start() > 0 and not m[c.start() - 1].isspace()))]
    if orphans:
        t, m, removed = t[orphans[-1].end():], m[orphans[-1].end():], True
    opened = next((o for o in _THINK_OPEN.finditer(m) if _at_boundary(m, o.start())), None)
    if opened:
        before = t[:opened.start()]
        if before.strip():
            t = before
        else:
            # Nothing before the unclosed reasoning: the best answer left is what follows the last
            # closing tag in the raw text, if it isn't itself reasoning.
            raw_masked = _mask_code(original)
            raw_closes = list(_THINK_CLOSE.finditer(raw_masked))
            after = original[raw_closes[-1].end():] if raw_closes else ""
            t = "" if _THINK_OPEN.search(_mask_code(after)) else after
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def clean_message(msg: dict[str, Any]) -> dict[str, Any]:
    """An assistant message with its reasoning removed: the reasoning fields are dropped and the
    content is stripped of reasoning tags."""
    out = {k: v for k, v in msg.items() if k not in REASONING_FIELDS}
    if isinstance(out.get("content"), str):
        out["content"] = strip_reasoning(out["content"])
    return out


def client() -> httpx.AsyncClient:
    global _client
    if _client is None:
        # Short: a hung provider should cost one wait, then failover (and a back-off) takes over.
        # Connections are kept for a few minutes, so a request doesn't pay for a new TLS handshake.
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=5.0), http2=importlib.util.find_spec("h2") is not None,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=240.0))
    return _client


async def warm() -> None:
    """Open the connection to the first free AI ahead of a request (at start, or as the user begins to
    speak). Sends no key and no words, does nothing when the connection was just used, and never fails."""
    global _last_used
    try:
        if time.time() - _last_used < 60:
            return
        first = available()[:1]
        if first:
            _last_used = time.time()
            await client().head(first[0].url() or first[0].base_url, timeout=5.0)
    except Exception as e:
        log.debug("couldn't warm up the free AI connection: %s", e.__class__.__name__)


def _order() -> list[str]:
    """Saved order first, then every other provider, so newly added ones are never skipped. The laptop's
    own model comes last, or first when there is no internet."""
    saved = [n for n in (db.get_setting("llm.providers") or []) if n in PROVIDERS and not PROVIDERS[n].local]
    cloud = saved + [n for n in PROVIDERS if n not in saved and not PROVIDERS[n].local]
    local = [n for n in PROVIDERS if PROVIDERS[n].local]
    return [*local, *cloud] if offline() else [*cloud, *local]


def has_key(p: Provider) -> bool:
    if p.local:
        return local_ready()
    return bool(security.get_secret(p.secret)) and p.url() is not None


def available(vision: bool = False) -> list[Provider]:
    out = []
    for name in _order():
        p = PROVIDERS[name]
        if vision and not p.vision_ok:
            continue
        if _cooldown.get(name, 0) > time.time():
            continue
        if has_key(p):
            out.append(p)
    return out


def model_for(p: Provider) -> str:
    if p.local:
        return local_model() or (p.models[0] if p.models else "")
    return db.get_setting(p.model_setting) or (p.models[0] if p.models else "")


def _headers(p: Provider) -> dict[str, str]:
    if p.local:
        return dict(p.headers)  # Ollama needs no key, and none is sent
    return {"Authorization": f"Bearer {security.get_secret(p.secret)}", **p.headers}


async def chat(messages: list[dict[str, Any]], tools: list[dict] | None = None, vision: bool = False,
               model_override: dict[str, str] | None = None, max_tokens: int = 700,
               background: bool = False) -> tuple[dict[str, Any], str]:
    """One chat completion. Returns (assistant message dict, provider name).

    background=True is for work nobody is waiting on (memory suggestions): only the first available
    provider is tried, and a failure (a 429 above all) leaves no cooldown, outage count or model
    change behind, so it can never cost the user's next request its provider."""
    errors: list[str] = []
    reasons: list[tuple[str, str]] = []  # (provider, what went wrong in plain words)
    cloud_tried = cloud_unreached = 0  # online providers tried in this call, and those that couldn't be reached
    providers = available(vision)
    if not providers:
        raise _none_available(vision)
    for p in providers[:1] if background else providers:
        started = time.monotonic()
        if background:
            try:
                r = await _post(p, _body(p, messages, tools, model_override, max_tokens))
            except httpx.HTTPError as e:
                raise NoProvider(f"{p.name}: {e.__class__.__name__}") from e
            if r.status_code >= 400:
                raise NoProvider(f"{p.name}: HTTP {r.status_code}")
            try:
                msg = r.json()["choices"][0]["message"]
                if not isinstance(msg, dict):
                    raise TypeError
            except (ValueError, KeyError, IndexError, TypeError) as e:
                raise NoProvider(f"{p.name}: unexpected reply") from e
            return clean_message(msg), p.name
        model = (model_override or {}).get(p.name) or model_for(p)
        body = _body(p, messages, tools, model_override, max_tokens)
        try:
            r = await _post(p, body)
        except httpx.HTTPError as e:
            why = UNREACHED_WHY if isinstance(e, _UNREACHED) else "timed out" if isinstance(e, httpx.TimeoutException) \
                else "dropped the connection"
            if isinstance(e, _UNREACHED) and (_is_only(p, vision) or (not p.local and offline())):
                # Nothing else online to fail over to, or the internet itself is down: a blip in the
                # network must not keep an online provider out for minutes after it is back.
                _rest(p.name, ONLY_PROVIDER_REST, why)
            else:
                _outage(p.name, why)
            errors.append(f"{p.name}: {e.__class__.__name__}")
            reasons.append((p.name, why))
            log.info("free AI call: %s (%s) failed with %s after %.1f s", p.name, model, e.__class__.__name__,
                     time.monotonic() - started)
            if not p.local:
                cloud_tried += 1
                cloud_unreached += isinstance(e, _UNREACHED)
                if cloud_tried == cloud_unreached and _local_next(p, providers):
                    _set_online(False)  # nothing online answers: the laptop's own model goes first from now
            continue
        if not p.local:
            cloud_tried += 1
        code = r.status_code
        log.info("free AI call: %s (%s) HTTP %s in %.1f s, %d tools", p.name, model, code, time.monotonic() - started,
                 len(tools or []))
        if code == 429:
            wait = _float(r.headers.get("retry-after"), 60)
            _rest(p.name, min(max(wait, 5), 3600), "is rate limited")
            errors.append(f"{p.name}: rate limited")
            reasons.append((p.name, "is rate limited"))
            continue
        if code >= 500:
            _outage(p.name, "had a server error")
            errors.append(f"{p.name}: HTTP {code}")
            reasons.append((p.name, "had a server error"))
            continue
        if _key_refused(code, r.text):
            # A bad or revoked key won't fix itself within a request; rest it for a while.
            _rest(p.name, 600, "refused the key")
            errors.append(f"{p.name}: key refused (HTTP {code})")
            reasons.append((p.name, "refused the key"))
            log.warning("provider %s refused the key (HTTP %s)", p.name, code)
            continue
        if code == 402:
            # Payment needed: the saved model isn't free (any more). Rest it; use another model next time.
            _rest(p.name, 600, "needs credits for its model")
            reasons.append((p.name, "needs credits for its model"))
            if not model_override:
                _next_model(p, model)
            errors.append(f"{p.name}: needs credits for {model}")
            continue
        if code >= 400:
            errors.append(f"{p.name}: HTTP {code} {_error_message(r.text)[:200]}")
            reasons.append((p.name, f"refused the request (error {code})"))
            log.warning("provider %s failed: %s %s", p.name, code, _error_message(r.text)[:300])
            if code in (400, 404) and not model_override and _looks_like_bad_model(r.text):
                _next_model(p, model)  # retired or renamed: use the next preferred model from now on
            continue
        try:
            msg = r.json()["choices"][0]["message"]
            if not isinstance(msg, dict):
                raise TypeError
        except (ValueError, KeyError, IndexError, TypeError):
            errors.append(f"{p.name}: unexpected reply")
            reasons.append((p.name, "sent an answer I couldn't read"))
            continue
        msg = clean_message(msg)
        _failures.pop(p.name, None)
        if not p.local:
            _set_online(True)
        return msg, p.name
    raise NoProvider("; ".join(errors), kind="failed", spoken=_spoken(reasons))


def _local_next(p: Provider, providers: list[Provider]) -> bool:
    """The laptop's own model is in this call's list after p (so it will answer next)."""
    names = [x.name for x in providers]
    return LOCAL.name in names and names.index(LOCAL.name) > names.index(p.name)


# The connection itself failed: the request never reached the provider.
_UNREACHED = (httpx.ConnectTimeout, httpx.ConnectError, httpx.PoolTimeout)


async def _post(p: Provider, body: dict[str, Any]) -> httpx.Response:
    """One call. A kept connection the server had already dropped is tried again at once, and so is a
    failed connect to the only provider there is."""
    global _last_used
    url = f"{p.url()}/chat/completions"
    started = time.monotonic()
    # The laptop's model may first have to load into the GPU, and it reads Atlas's tools more slowly.
    wait: dict[str, Any] = {"timeout": httpx.Timeout(LOCAL_TIMEOUT, connect=2.0)} if p.local else {}
    try:
        r = await client().post(url, json=body, headers=_headers(p), **wait)
    except _UNREACHED:
        if not _is_only(p) or (not p.local and offline()):
            raise
        log.info("free AI call: couldn't reach %s; trying once more", p.name)
        r = await client().post(url, json=body, headers=_headers(p), **wait)
    except (httpx.RemoteProtocolError, httpx.ReadError, httpx.WriteError):
        if time.monotonic() - started > 1.0:
            raise
        r = await client().post(url, json=body, headers=_headers(p), **wait)
    _last_used = time.time()
    return r


def _keyed(vision: bool = False) -> list[str]:
    return [n for n in _order() if (not vision or PROVIDERS[n].vision_ok) and has_key(PROVIDERS[n])]


def _is_only(p: Provider, vision: bool = False) -> bool:
    """p is the only provider of its kind with a key. For an online provider the laptop's own model
    doesn't count: it is a stand-in while the internet is down, not another online provider, so
    having it must not turn a network blip into a long outage for the online one."""
    try:
        names = _keyed(vision)
        if not p.local:
            names = [n for n in names if not PROVIDERS[n].local]
        return names == [p.name]
    except Exception:
        return False


def _none_available(vision: bool = False) -> NoProvider:
    """Why there is nobody to ask: no key saved, or everyone is resting."""
    names = _keyed(vision)
    if not names:
        return NoProvider("no free AI provider has an API key yet", kind="no_key")
    names.sort(key=_seconds_left)  # the one that is back first comes first
    reasons = [(n, _rest_why.get(n, "is resting")) for n in names]
    detail = ", ".join(f"{n}: {why}, {_seconds_left(n)} s left" for n, why in reasons)
    return NoProvider(f"all free AI providers are resting ({detail})", kind="resting", spoken=_spoken(reasons))


def _body(p: Provider, messages: list[dict[str, Any]], tools: list[dict] | None,
          model_override: dict[str, str] | None, max_tokens: int) -> dict[str, Any]:
    model = (model_override or {}).get(p.name) or model_for(p)
    body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.3,
                            **p.extra_body}
    if tools:
        body["tools"] = tools
        if p.tool_choice:
            body["tool_choice"] = "auto"
    if p.fallback_models and not model_override:
        # Only free models in the list, so a fallback is never billed.
        backups = [m for m in p.models if m != model and re.search(p.model_filter, m)][:2]
        body["models"] = [model, *backups]
        if tools:
            body["provider"] = {"require_parameters": True}  # never a model that would drop the tools
    return body


def _float(v: str | None, default: float) -> float:
    try:
        return float(v) if v else default
    except ValueError:
        return default


def _outage(name: str, why: str = "isn't answering") -> None:
    """Timeouts and server errors: sit out for 1, 2, 4 ... up to 10 minutes."""
    n = _failures.get(name, 0) + 1
    _failures[name] = n
    _rest(name, min(60 * 2 ** (n - 1), 600), why)


def _error_obj(text: str) -> dict[str, Any]:
    import json

    try:
        data = json.loads(text)
    except ValueError:
        return {"message": text}
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict):
        err = data.get("error", data)
        if isinstance(err, dict):
            return err
        return {"message": str(err)}
    return {"message": text}


def _error_message(text: str) -> str:
    return str(_error_obj(text).get("message") or text)


def _key_refused(code: int, text: str) -> bool:
    """401 always; 403 and 400 only when the body says it's about the key. A 403 is often moderation or
    no access to one model, and Gemini answers a bad key with 400 "API key not valid"."""
    if code == 401:
        return True
    if code in (400, 403):
        err = _error_obj(text)
        about = f"{err.get('message', '')} {err.get('status', '')} {err.get('code', '')}"
        return bool(re.search(r"api[_ -]?key|unauthori[sz]ed|authenticat|invalid[_ ]\S*token|API_KEY_INVALID",
                              about, re.I))
    return False


def _looks_like_bad_model(text: str) -> bool:
    """The model itself is unknown or retired; not a long-context, max_tokens or tool-format error."""
    err = _error_obj(text)
    code = str(err.get("code") or "")
    message = str(err.get("message") or "")
    both = f"{code} {message}"
    if re.search(r"context|max_tokens|too (?:large|long)|reduce the length|tool_use_failed|failed_generation",
                 both, re.I):
        return False
    if code in ("model_not_found", "model_decommissioned") or err.get("param") == "model":
        return True
    return bool(re.search(r"\bmodel", message, re.I)) and bool(
        re.search(r"not (?:be )?found|does not exist|unknown model|not supported|decommission|deprecat|no longer|"
                  r"is not (?:a )?valid model|invalid model", message, re.I))


def _next_model(p: Provider, failed: str) -> None:
    """Move on to the preferred model after the one that failed; none left means "pick again"."""
    if failed in p.models and p.models.index(failed) + 1 < len(p.models):
        db.set_setting(p.model_setting, p.models[p.models.index(failed) + 1])
    else:
        db.set_setting(p.model_setting, None)
    log.info("provider %s: model %s unavailable; now using %s", p.name, failed, model_for(p))


def groq_stt_unready() -> str:
    """Why Groq can't read a recording right now ("" when it can): no key saved, or resting after a rate limit.
    Checked before a reading, so a laptop with no key never tries Groq at all."""
    try:
        if not security.get_secret("groq_api_key"):
            return "no Groq key saved"
    except Exception as e:  # the Credential Manager could not be read: let the reading try, and say why it failed
        log.debug("couldn't read the Groq key (%s)", type(e).__name__)
        return ""
    if _cooldown.get("groq-stt", 0) > time.time():
        return "Groq is rate limited for now"
    return ""


async def transcribe_groq(wav_bytes: bytes, translate: bool = False, prompt: str | None = None,
                          language: str | None = None) -> list[SimpleNamespace]:
    """The segments of the transcript, each with Whisper's own scores (as faster-whisper has them)."""
    key = security.get_secret("groq_api_key")
    if not key or _cooldown.get("groq-stt", 0) > time.time():
        raise NoProvider("Groq speech-to-text unavailable")
    endpoint = "translations" if translate else "transcriptions"
    model = "whisper-large-v3" if translate else "whisper-large-v3-turbo"
    r = await client().post(f"https://api.groq.com/openai/v1/audio/{endpoint}",
                            headers={"Authorization": f"Bearer {key}"},
                            data={"model": model, "response_format": "verbose_json", "temperature": "0",
                                  **({"prompt": prompt} if prompt else {}),
                                  **({"language": language} if language and not translate else {})},
                            files={"file": ("speech.wav", wav_bytes, "audio/wav")})
    if r.status_code == 429:
        _cooldown["groq-stt"] = time.time() + _float(r.headers.get("retry-after"), 60)
        raise NoProvider("Groq speech-to-text rate limited")
    r.raise_for_status()
    body = r.json()
    segs = body.get("segments") or [{"text": body.get("text") or ""}]
    return [SimpleNamespace(text=s.get("text") or "", avg_logprob=_float(s.get("avg_logprob"), 0.0),
                            no_speech_prob=_float(s.get("no_speech_prob"), 0.0),
                            compression_ratio=_float(s.get("compression_ratio"), 1.0)) for s in segs]


# Models that are never the right pick for chatting with tools.
_NOT_CHAT = re.compile(r"embed|guard|whisper|tts|speech|audio|transcri|rerank|moderation|image|vision-only|ocr|"
                       r"diffusion|flux|sdxl|clip|bge|e5-|nomic|safety", re.I)


def pick_model(p: Provider, available_ids: list[str]) -> str | None:
    """The first preferred model the provider really has; otherwise a sensible chat model."""
    have = set(available_ids)
    lower = {m.lower(): m for m in available_ids}
    for m in p.models:
        if p.model_filter and not re.search(p.model_filter, m):
            continue
        if m in have:
            return m
        if m.lower() in lower:
            return lower[m.lower()]
    allowed = [m for m in available_ids if not p.model_filter or re.search(p.model_filter, m)]
    chat_ids = [m for m in allowed if not _NOT_CHAT.search(m)]
    for hint in ("instruct", "chat", "flash", "turbo", "mini", "small"):
        for m in chat_ids:
            if hint in m.lower():
                return m
    return chat_ids[0] if chat_ids else None


async def test_key(provider: str) -> str:
    """Check the saved key, then choose a model this provider really offers. Returns "ok" or a problem."""
    p = PROVIDERS.get(provider)
    if p is None:
        return "unknown provider"
    if p.local:
        st = await refresh_local()
        return "ok" if local_ready() else ("Ollama isn't running" if not st["running"] else "no model downloaded")
    if not security.get_secret(p.secret):
        return "no key saved"
    base = p.url()
    if base is None:
        return "the account ID is missing"
    chosen = None
    try:
        r = await client().get(f"{base}/models", headers=_headers(p))
    except httpx.HTTPError as e:
        return f"couldn't reach it ({e.__class__.__name__})"
    if _key_refused(r.status_code, r.text):
        return "the key was refused"
    if r.status_code < 400:
        try:
            data = r.json()
            items = data.get("data", data.get("models")) if isinstance(data, dict) else data
            ids = [str(m.get("id") or m.get("name") or "") for m in (items or []) if isinstance(m, dict)]
            ids = [i.removeprefix("models/") for i in ids if i]
        except ValueError:
            ids = []
        if ids:
            chosen = pick_model(p, ids)
            if chosen is None:
                return "no free model found" if p.model_filter else "no chat model found"
    # Always prove the key with one tiny chat: some model lists are public and accept any key.
    model = chosen or model_for(p)
    try:
        r = await client().post(f"{base}/chat/completions", headers=_headers(p),
                                json={"model": model, "max_tokens": 5, **p.extra_body,
                                      "messages": [{"role": "user", "content": "hi"}]})
    except httpx.HTTPError as e:
        return f"couldn't reach it ({e.__class__.__name__})"
    if _key_refused(r.status_code, r.text):
        return "the key was refused"
    if r.status_code == 402:
        return f"{model} needs credits"
    if r.status_code < 400 or r.status_code == 429:
        if chosen:
            db.set_setting(p.model_setting, chosen)
        _cooldown.pop(p.name, None)
        _failures.pop(p.name, None)
        return "ok"
    return f"HTTP {r.status_code}: {_error_message(r.text)[:120]}"


def catalog() -> list[dict[str, Any]]:
    """What the Settings screen needs to list the providers (no keys, of course)."""
    order = _order()
    return [{"id": p.name, "label": p.label or p.name, "key_url": p.key_url, "note": p.note, "secret": p.secret,
             "account_secret": p.account_secret, "model": model_for(p), "vision": p.vision_ok,
             "rank": order.index(p.name)} for p in sorted(CATALOG, key=lambda x: order.index(x.name))]


# ------------------------------------------------------------------ offline brain: Ollama on this laptop
#
# Ollama serves an OpenAI-compatible API on 127.0.0.1:11434 with no key. Atlas checks it every 30 seconds
# (watch_local, started by __main__): is it running, which models does it have. With a model there and
# "llm.local_enabled" on, it is the last free AI tried, or the first when the internet is down (a TCP check
# every 30 seconds, and a request where no online provider could be reached).
# Settings > Free AI can start Ollama, download one model (LOCAL_PULL, about 2.5 GB) and test it.

LOCAL_TIMEOUT = 90.0  # seconds: the first answer may wait for the model to load into the GPU
# A TCP connect only; nothing is sent. Tried together: the internet is up when any of them answers.
INTERNET_PROBES = (("1.1.1.1", 443), ("8.8.8.8", 443), ("208.67.222.222", 443), ("9.9.9.9", 443),
                   ("8.8.8.8", 53))
INTERNET_TIMEOUT = 3.0  # seconds for one check
# The internet counts as down only after this many failed checks in a row, RECHECK seconds apart: one slow
# moment (Wi-Fi roaming, the laptop waking up, a busy moment in Atlas) is not an outage. One check that
# works brings it back at once.
DOWN_AFTER = 3
RECHECK = 5.0
_online = True
_local: dict[str, Any] = {"installed": False, "running": False, "models": [], "checked": 0.0, "pull": None,
                          "error": ""}


def offline() -> bool:
    return not _online


def _set_online(v: bool) -> None:
    global _online
    if v != _online:
        log.info("internet %s", "is back" if v else "looks down; the laptop's own model goes first"
                 if local_ready() else "looks down")
        if v:
            # Online providers that rested only because the internet was down are back with it, so
            # requests stop going to the slower laptop model. Rate limits and bad keys still rest.
            for name in [n for n, why in _rest_why.items() if why == UNREACHED_WHY]:
                if not PROVIDERS.get(name, LOCAL).local:
                    _cooldown.pop(name, None)
                    _failures.pop(name, None)
                    _rest_why.pop(name, None)
    _online = v


def local_enabled() -> bool:
    return db.get_setting("llm.local_enabled") is not False


def ollama_exe() -> Path | None:
    """The Ollama app (it starts the server and sits in the tray), else its command line."""
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Programs" / "Ollama"
    for name in ("ollama app.exe", "ollama.exe"):
        if (base / name).exists():
            return base / name
    found = shutil.which("ollama")
    return Path(found) if found else None


def _short(name: str) -> str:
    return name[:-7] if name.endswith(":latest") else name


def local_model() -> str | None:
    """The model used on this laptop: the one saved if Ollama still has it, else the best one it has."""
    have = [_short(m) for m in _local["models"] if m]
    if not have:
        return None
    chosen = db.get_setting(LOCAL.model_setting)
    if chosen and _short(chosen) in have:
        return _short(chosen)
    return pick_model(LOCAL, have)


def local_ready() -> bool:
    return local_enabled() and bool(_local["running"]) and local_model() is not None


def local_status() -> dict[str, Any]:
    """For Settings: installed, running, models, the model used, downloading, and whether it's used."""
    return {"installed": bool(_local["installed"] or _local["running"]), "running": bool(_local["running"]),
            "models": [_short(m) for m in _local["models"]], "model": local_model(), "enabled": local_enabled(),
            "ready": local_ready(), "offline": offline(), "pull": _local["pull"], "error": _local["error"],
            "size_gb": 2.5}


async def refresh_local() -> dict[str, Any]:
    """Ask Ollama what it has (localhost only)."""
    try:
        r = await client().get(f"{OLLAMA_URL}/api/tags", timeout=httpx.Timeout(3.0, connect=1.5))
        running = r.status_code < 400
        data = r.json() if running else {}
        models = [str(m.get("name") or m.get("model") or "") for m in (data.get("models") or [])
                  if isinstance(m, dict)] if isinstance(data, dict) else []
    except (httpx.HTTPError, ValueError):
        running, models = False, []
    was = _local["running"]
    _local.update(running=running, models=models if running else [], checked=time.time(),
                  installed=running or await asyncio.to_thread(lambda: ollama_exe() is not None))
    if running and not was:
        # It was resting because it couldn't be reached; it can be now.
        _cooldown.pop(LOCAL.name, None)
        _failures.pop(LOCAL.name, None)
    return local_status()


async def check_internet(timeout: float = INTERNET_TIMEOUT) -> bool:
    """One check: any of several well-known addresses accepts a connection (all tried at once)."""
    async def one(host: str, port: int) -> bool:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
        writer.close()
        return True

    tasks = [asyncio.create_task(one(h, p)) for h, p in INTERNET_PROBES]
    try:
        for fut in asyncio.as_completed(tasks):
            try:
                if await fut:
                    return True
            except (OSError, asyncio.TimeoutError):
                continue
        return False
    finally:
        for t in tasks:
            t.cancel()


async def internet_up(timeout: float | None = None, tries: int | None = None, gap: float | None = None) -> bool | None:
    """True when a check works; False only when `tries` checks in a row, `gap` seconds apart, all fail; None
    when a check was held up far past its timeout (Atlas itself was busy, so it says nothing about the network)."""
    timeout = INTERNET_TIMEOUT if timeout is None else timeout
    tries = DOWN_AFTER if tries is None else tries
    gap = RECHECK if gap is None else gap
    for i in range(tries):
        started = time.monotonic()
        if await check_internet(timeout):
            return True
        if time.monotonic() - started > timeout * 2 + 1:
            log.debug("internet check held up for %.1f s; not counted", time.monotonic() - started)
            return None
        if i < tries - 1:
            await asyncio.sleep(gap)
    return False


async def _emit_local() -> None:
    await bus.emit("llm.local", {"local": local_status()})


async def watch_local(every: float = 30.0) -> None:
    """Keeps the laptop model's status and the internet check fresh, and tells Settings when they change."""
    last = None
    while True:
        try:
            await refresh_local()
            up = await internet_up()
            if up is not None:
                _set_online(up)
            now = local_status()
            if now != last:
                await _emit_local()
                last = now
        except Exception:
            log.exception("checking the laptop's own model failed")
        await asyncio.sleep(every)


def start_local() -> dict[str, str]:
    """Start Ollama (the user pressed Start in Settings)."""
    exe = ollama_exe()
    if exe is None:
        return {"error": "Ollama isn't installed. Get it from ollama.com, then press Start."}
    if exe.name.lower() == "ollama app.exe":
        os.startfile(str(exe))  # noqa: S606  the tray app starts the server
    else:
        subprocess.Popen([str(exe), "serve"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                         | getattr(subprocess, "DETACHED_PROCESS", 0), close_fds=True)
    return {"message": "Starting Ollama. It takes a few seconds."}


async def _pull_one(name: str) -> tuple[bool, str]:
    """Download one model through Ollama, sending progress to Settings about twice a second."""
    sent = 0.0
    try:
        async with client().stream("POST", f"{OLLAMA_URL}/api/pull", json={"model": name, "stream": True},
                                   timeout=httpx.Timeout(None, connect=3.0)) as r:
            if r.status_code >= 400:
                return False, _error_message((await r.aread()).decode("utf-8", "replace"))[:200]
            async for line in r.aiter_lines():
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if obj.get("error"):
                    return False, str(obj["error"])[:200]
                if obj.get("status") == "success":
                    return True, ""
                if obj.get("total"):
                    _local["pull"] = {"model": name, "status": str(obj.get("status") or ""),
                                      "done": int(obj.get("completed") or 0), "total": int(obj["total"])}
                if time.monotonic() - sent > 0.5:
                    sent = time.monotonic()
                    await _emit_local()
    except httpx.HTTPError as e:
        return False, f"couldn't reach Ollama ({e.__class__.__name__})"
    return False, "the download stopped before it finished"


async def _make_alias(base: str) -> bool:
    """A copy of the model with room for Atlas's tools (Ollama's default context is too small for them)."""
    try:
        r = await client().post(f"{OLLAMA_URL}/api/create", timeout=httpx.Timeout(120.0, connect=3.0),
                                json={"model": LOCAL_ALIAS, "from": base, "stream": False,
                                      "parameters": {"num_ctx": LOCAL_CONTEXT}})
    except httpx.HTTPError as e:
        log.warning("couldn't make %s from %s: %s", LOCAL_ALIAS, base, e.__class__.__name__)
        return False
    if r.status_code >= 400:
        log.warning("couldn't make %s from %s: HTTP %s %s", LOCAL_ALIAS, base, r.status_code, r.text[:200])
        return False
    return True


async def pull_local() -> str:
    """Download the offline model (the user pressed Download). Returns "ok" or what went wrong."""
    if _local["pull"]:
        return "already downloading"
    await refresh_local()
    if not _local["running"]:
        return "Ollama isn't running. Press Start first."
    _local["pull"] = {"model": LOCAL_PULL[0], "status": "starting", "done": 0, "total": 0}
    _local["error"] = ""
    await _emit_local()
    try:
        got, why = None, ""
        for name in LOCAL_PULL:
            ok, why = await _pull_one(name)
            if ok:
                got = name
                break
            log.info("pulling %s failed: %s", name, why)
        if got is None:
            _local["error"] = f"Download failed: {why}"
            return _local["error"]
        alias = await _make_alias(got)
        db.set_setting(LOCAL.model_setting, LOCAL_ALIAS if alias else got)
        return "ok"
    finally:
        _local["pull"] = None
        await refresh_local()
        await _emit_local()


def _gpu_memory() -> tuple[int, int] | None:
    """(used MB, total MB) of the first NVIDIA GPU, read with nvidia-smi."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=8,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        used, total = (int(x.strip()) for x in out.splitlines()[0].split(","))
        return used, total
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


async def local_selftest(request: str = "open notepad") -> dict[str, Any]:
    """Ask the laptop's model to do something with Atlas's real tools, twice (the first may load the model).
    Says how long each took, which tool it called, and how much GPU memory it uses next to Whisper."""
    from ..tools import openai_tools
    from .router import FREE_TOOLS

    await refresh_local()
    if not local_ready():
        return {"ok": False, "error": "Ollama isn't running" if not _local["running"] else "no model downloaded"}
    tools = openai_tools(FREE_TOOLS)
    messages = [{"role": "system", "content": "You are Atlas, a voice assistant on the user's Windows laptop. "
                                              "Use the tools to act, then confirm in one short sentence."},
                {"role": "user", "content": request}]
    times, called = [], []
    for _ in range(2):
        started = time.monotonic()
        try:
            r = await _post(LOCAL, _body(LOCAL, messages, tools, None, 300))
        except httpx.HTTPError as e:
            return {"ok": False, "error": f"no answer ({e.__class__.__name__})"}
        times.append(round(time.monotonic() - started, 2))
        if r.status_code >= 400:
            return {"ok": False, "error": f"HTTP {r.status_code}: {_error_message(r.text)[:160]}"}
        try:
            msg = r.json()["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError):
            return {"ok": False, "error": "an answer I couldn't read"}
        called = [(c.get("function") or {}).get("name", "") + " " + str((c.get("function") or {}).get("arguments", ""))
                  for c in msg.get("tool_calls") or []]
    vram = None
    try:
        ps = (await client().get(f"{OLLAMA_URL}/api/ps", timeout=5.0)).json()
        vram = sum(int(m.get("size_vram") or 0) for m in ps.get("models") or []) // (1024 * 1024)
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        pass
    gpu = await asyncio.to_thread(_gpu_memory)
    tool_ok = any(c.startswith("open_app") and "notepad" in c.lower() for c in called) if "notepad" in request else bool(called)
    return {"ok": tool_ok, "model": local_model(), "first_seconds": times[0], "seconds": times[-1],
            "tools": len(tools), "called": called[:3], "model_vram_mb": vram,
            "gpu_used_mb": gpu[0] if gpu else None, "gpu_total_mb": gpu[1] if gpu else None}
