"""Stopping one quick Claude request must not hang or fail another (fake SDK client, no Claude needed)."""

import asyncio
import types

import pytest

from buddy.router import claude


@pytest.fixture
def quick(monkeypatch):
    log = []

    class Client:
        def __init__(self, options=None):
            pass

        async def connect(self):
            log.append("connect")

        async def disconnect(self):
            log.append("disconnect")

        async def query(self, prompt):
            self.prompt = prompt.rsplit(") ", 1)[-1]
            log.append(self.prompt)

        def receive_response(self):
            return self.prompt

    async def consume(sdk, prompt, on_text, progress=None):
        await asyncio.sleep(0.2)
        return f"answer to {prompt}", None

    monkeypatch.setattr(claude, "_consume", consume)
    monkeypatch.setattr(claude, "_sdk", lambda: types.SimpleNamespace(ClaudeSDKClient=Client))
    monkeypatch.setattr(claude, "_quick_options", lambda sdk, resume=None: None)
    q = claude._QuickClaude()
    q.log = log
    return q


def go(coro):
    return asyncio.run(asyncio.wait_for(coro, 5))


def ask(q, text):
    return asyncio.create_task(q.ask(text, "c", None))


def test_stopping_one_in_line_leaves_the_one_being_answered(quick):
    async def run():
        a = ask(quick, "A")
        await asyncio.sleep(0.05)
        b = ask(quick, "B")
        await asyncio.sleep(0.05)
        b.cancel()
        assert await a == "answer to A"
        assert await quick.ask("C", "c", None) == "answer to C"
        assert quick.log == ["connect", "A", "C"]  # the same session, and B was never sent
        quick.task.cancel()

    go(run())


def test_stopping_the_one_being_answered_moves_on_to_the_next(quick):
    async def run():
        a = ask(quick, "A")
        await asyncio.sleep(0.05)
        b, c = ask(quick, "B"), ask(quick, "C")
        await asyncio.sleep(0.05)
        a.cancel()
        with pytest.raises(asyncio.CancelledError):
            await a
        assert await b == "answer to B" and await c == "answer to C"
        assert quick.log.count("disconnect") == 1  # A's session went, with what it was doing
        assert quick.current is None
        quick.task.cancel()

    go(run())


def test_the_next_request_works_after_a_stop(quick):
    async def run():
        a = ask(quick, "A")
        await asyncio.sleep(0.05)
        a.cancel()
        await asyncio.sleep(0)
        assert await quick.ask("B", "c", None) == "answer to B"
        quick.task.cancel()

    go(run())


def test_a_worker_that_goes_away_answers_everyone(quick):
    async def run():
        a = ask(quick, "A")
        await asyncio.sleep(0.05)
        b = ask(quick, "B")
        await asyncio.sleep(0.05)
        quick.task.cancel()  # shutdown, or the SDK ending it
        for t in (a, b):
            with pytest.raises(RuntimeError, match="stopped"):
                await t
        assert await quick.ask("C", "c", None) == "answer to C"
        quick.task.cancel()

    go(run())


def test_a_stop_just_as_the_answer_comes_keeps_the_session(quick):
    async def run():
        a = ask(quick, "A")
        await asyncio.sleep(0.05)
        worker = quick.task
        while quick.current is not None:
            await asyncio.sleep(0)
        a.cancel()
        await asyncio.gather(a, return_exceptions=True)
        assert await quick.ask("B", "c", None) == "answer to B"
        assert quick.task is worker and not worker.cancelling()
        worker.cancel()

    go(run())
