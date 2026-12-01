"""In-process event bus.

Every client (notch, phone, Chrome extension) is a subscriber. Events have the
shape {"type", "id", "ts", "payload"} described in SYSTEM_DESIGN.md section 6.2.

Events about a request (assistant.*, action.*, research.*) also carry who they are for:
{rid, conv, source}, where rid is the id of the user's message. Router.handle (and a research
job) sets this for as long as it runs (event_scope), so every brain and tool gets it without
passing it on by hand. A chat window matches streamed text, steps and replies to its own message.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import time
import uuid
from collections import Counter
from typing import Any, Awaitable, Callable

log = logging.getLogger("buddy.bus")

Handler = Callable[[dict[str, Any]], Awaitable[None]]
SEND_TIMEOUT = 5.0

# Event types that carry {rid, conv, source} of the request they belong to.
STAMPED = ("assistant.", "action.", "research.")
_ctx: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("buddy_event_ctx", default=None)
# Requests (and research jobs) still running, by rid. A long-lived task started inside a request keeps
# that request's context after it ended; its events then carry no stamp rather than a wrong one.
_live: Counter = Counter()


def make_event(type_: str, payload: dict[str, Any] | None = None, id_: str | None = None) -> dict[str, Any]:
    return {"type": type_, "id": id_ or uuid.uuid4().hex[:12], "ts": time.time(), "payload": payload or {}}


@contextlib.contextmanager
def event_scope(ctx: dict[str, Any] | None, live: bool = False):
    """Events emitted in here (and in tasks started in here) carry ctx = {rid, conv, source}.
    live=True for the owner of the request (Router.handle, a research job): while it runs, the stamp counts."""
    token = _ctx.set(ctx)
    key = (ctx or {}).get("rid") if live else None
    if key is not None:
        _live[key] += 1
    try:
        yield ctx
    finally:
        _ctx.reset(token)
        if key is not None:
            _live[key] -= 1
            if _live[key] <= 0:
                del _live[key]


def event_context() -> dict[str, Any] | None:
    """{rid, conv, source} of the request this task works for, while that request is still running."""
    ctx = _ctx.get()
    return ctx if ctx and ctx.get("rid") in _live else None


def stamp(type_: str, payload: dict[str, Any] | None, ctx: dict[str, Any] | None = None) -> dict[str, Any]:
    """The payload with the request's {rid, conv, source} added (what the payload says itself wins)."""
    payload = payload or {}
    if not type_.startswith(STAMPED):
        return payload
    ctx = ctx if ctx is not None else event_context()
    return {**ctx, **payload} if ctx else payload


class Bus:
    def __init__(self) -> None:
        self._subs: dict[str, tuple[Handler, set[str] | None]] = {}
        self.loop: asyncio.AbstractEventLoop | None = None

    def subscribe(self, handler: Handler, kinds: set[str] | None = None) -> str:
        """Register a subscriber; kinds limits it to event-type prefixes."""
        sid = uuid.uuid4().hex
        self._subs[sid] = (handler, kinds)
        return sid

    def unsubscribe(self, sid: str) -> None:
        self._subs.pop(sid, None)

    async def emit(self, type_: str, payload: dict[str, Any] | None = None,
                   ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        """Deliver to every subscriber at once; one slow client (say, a phone on a weak
        connection) can't hold up an approval card on the others. ctx: the request this event is
        for, when the caller runs outside it (a brain's reader task); else the current one."""
        event = make_event(type_, stamp(type_, payload, ctx))

        async def deliver(sid: str, handler: Handler) -> None:
            try:
                await asyncio.wait_for(handler(event), SEND_TIMEOUT)
            except Exception:  # a broken or stuck client must not break the bus
                log.warning("dropping subscriber %s after a failed send of %s", sid, type_)
                self._subs.pop(sid, None)

        targets = [(sid, h) for sid, (h, kinds) in list(self._subs.items())
                   if not kinds or any(type_.startswith(k) for k in kinds)]
        if targets:
            await asyncio.gather(*(deliver(sid, h) for sid, h in targets))
        return event

    def emit_threadsafe(self, type_: str, payload: dict[str, Any] | None = None) -> None:
        """Emit from a worker thread (clipboard listener, audio thread)."""
        if self.loop is None:
            return
        # The request a tool's thread works for, read here: the coroutine runs on the loop's own context.
        ctx = event_context()
        asyncio.run_coroutine_threadsafe(self.emit(type_, payload, ctx=ctx), self.loop)


bus = Bus()
