"""Ask-before-acting: a pending question shown in the notch and on the phone.

A request waits for an answer; no answer before the timeout counts as "no".
The same mechanism carries Claude's own permission prompts (router/claude.py).
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from . import db
from .bus import bus

_pending: dict[str, asyncio.Future] = {}
_info: dict[str, dict[str, Any]] = {}


async def ask(title: str, detail: str, kind: str = "action", timeout: float | None = None,
              options: list[str] | None = None, laptop_only: bool = False) -> str:
    """Returns the chosen option (default options: allow / deny), or "timeout".

    Every caller treats anything other than "allow" as no, so a timeout is a refusal.
    laptop_only: the phone never sees the card and can't answer it (letting a new phone in,
    pairing the Chrome extension).
    """
    cid = uuid.uuid4().hex[:12]
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    _pending[cid] = fut
    payload = {"id": cid, "kind": kind, "title": title, "detail": detail,
               "options": options or ["allow", "deny"],
               "timeout": timeout or float(db.get_setting("confirm.timeout_seconds"))}
    if laptop_only:
        payload["laptop_only"] = True
    _info[cid] = payload
    await bus.emit("confirm.request", payload)
    try:
        return await asyncio.wait_for(fut, payload["timeout"])
    except asyncio.TimeoutError:
        return "timeout"
    finally:
        _pending.pop(cid, None)
        _info.pop(cid, None)
        await bus.emit("confirm.closed", {"id": cid})


def answer(cid: str, choice: str) -> bool:
    fut = _pending.get(cid)
    if fut is None or fut.done():
        return False
    fut.set_result(choice)
    return True


def pending() -> list[dict[str, Any]]:
    return list(_info.values())


def laptop_only(cid: str) -> bool:
    """True for a card only the laptop may answer, and for one that doesn't exist."""
    info = _info.get(cid)
    return info is None or bool(info.get("laptop_only"))
