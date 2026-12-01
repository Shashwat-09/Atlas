"""The kept-open quick Claude session, driven with a fake SDK client (no Claude needed)."""

import asyncio
import types

import pytest

from buddy.router import claude


class AssistantMessage:
    def __init__(self, content):
        self.content = content


class TextBlock:
    def __init__(self, text):
        self.text = text


class ToolUseBlock:
    def __init__(self, name):
        self.name = name


class ResultMessage:
    def __init__(self, result, is_error=False):
        self.result, self.is_error, self.session_id = result, is_error, "s1"


def fake_sdk(script):
    """script: list of behaviours, one per query: 'ok', 'fail_early', 'fail_after_tool', 'hang'."""
    calls = {"connects": 0, "queries": []}

    class Client:
        def __init__(self, options):
            pass

        async def connect(self):
            calls["connects"] += 1

        async def disconnect(self):
            pass

        async def query(self, prompt):
            calls["queries"].append(prompt)
            if script[len(calls["queries"]) - 1] == "fail_early":
                raise RuntimeError("CLI went away")

        async def receive_response(self):
            what = script[len(calls["queries"]) - 1]
            if what == "hang":
                await asyncio.sleep(3600)
            if what == "fail_after_tool":
                yield AssistantMessage([ToolUseBlock("mcp__buddy__add_todo")])
                yield ResultMessage("overloaded", is_error=True)
                return
            yield AssistantMessage([TextBlock("hi")])
            yield ResultMessage("hi")

    sdk = types.SimpleNamespace(ClaudeSDKClient=Client, AssistantMessage=AssistantMessage, TextBlock=TextBlock,
                                ToolUseBlock=ToolUseBlock, ResultMessage=ResultMessage)
    return sdk, calls


@pytest.fixture
def quick(monkeypatch):
    def setup(script):
        sdk, calls = fake_sdk(script)
        monkeypatch.setattr(claude, "_sdk", lambda: sdk)
        monkeypatch.setattr(claude, "_quick_options", lambda sdk, resume=None: None)
        return claude._QuickClaude(), calls
    return setup


def run(coro):
    return asyncio.run(coro)


def test_answers_and_keeps_the_session_open(quick):
    q, calls = quick(["ok", "ok"])

    async def go():
        a = await q.ask("one", "c1", None)
        b = await q.ask("two", "c1", None)
        q.task.cancel()
        return a, b

    assert run(go()) == ("hi", "hi")
    assert calls["connects"] == 1  # the second request reused the open session


def test_retries_once_when_nothing_happened_yet(quick):
    q, calls = quick(["fail_early", "ok"])

    async def go():
        r = await q.ask("hello", "c1", None)
        q.task.cancel()
        return r

    assert run(go()) == "hi"
    assert len(calls["queries"]) == 2


def test_does_not_repeat_a_request_after_tools_ran(quick):
    q, calls = quick(["fail_after_tool", "ok"])

    async def go():
        with pytest.raises(RuntimeError, match="overloaded"):
            await q.ask("add a todo", "c1", None)
        q.task.cancel()

    run(go())
    assert len(calls["queries"]) == 1  # not sent again: the to-do would be added twice


def test_a_stuck_request_times_out_and_the_next_one_still_runs(quick, monkeypatch):
    monkeypatch.setattr(claude, "QUICK_TIMEOUT", 0.2)
    q, calls = quick(["hang", "ok"])

    async def go():
        with pytest.raises(TimeoutError):
            await q.ask("slow", "c1", None)
        r = await q.ask("next", "c1", None)
        q.task.cancel()
        return r

    assert run(go()) == "hi"
