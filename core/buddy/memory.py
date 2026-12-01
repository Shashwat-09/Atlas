"""Things Atlas remembers about you ("remember that my editor is Cursor"), and routines.

Facts are short sentences given to every model as context. Routines are named
lists of commands ("work mode" -> open VS Code, open Chrome, volume 20).
"""

from __future__ import annotations

import re

from . import db
from .bus import bus
from .tools.registry import ToolError, tool

MAX_FACTS = 50


def facts() -> list[str]:
    return list(db.get_setting("memory.facts") or [])


def context_block(limit: int | None = None) -> str:
    """What the user asked Atlas to remember; with a limit, the newest facts that fit that many characters."""
    f = facts()
    if limit is not None:
        kept: list[str] = []
        for x in reversed(f):
            limit -= len(x) + 3
            if limit < 0:
                break
            kept.insert(0, x)
        f = kept
    if not f:
        return ""
    return "Things the user has asked you to remember:\n" + "\n".join(f"- {x}" for x in f)


@tool("remember", "Remember a fact or preference about the user for future requests.",
      {"fact": {"type": "string"}}, ["fact"], model_risk="confirm", basic=True,
      summary_fn=lambda a: f"Remember permanently:\n{a.get('fact', '')}")
async def remember(fact: str) -> str:
    fact = fact.strip().rstrip(".")
    if not fact:
        raise ToolError("there was nothing to remember")
    f = [x for x in facts() if x.lower() != fact.lower()]
    f.append(fact[:300])
    db.set_setting("memory.facts", f[-MAX_FACTS:])
    await bus.emit("settings.changed", {"settings": db.all_settings()})
    return "Got it, I'll remember that"


@tool("forget", "Forget a remembered fact (matched by words in it).", {"about": {"type": "string"}}, ["about"])
async def forget(about: str) -> str:
    # Whole words only ("car" must not match "card" or "Oscar"), and filler words don't count.
    stop = {"the", "and", "that", "this", "about", "what", "said", "all", "everything", "any", "you", "your", "my"}
    words = [w for w in re.findall(r"\w+", about.lower()) if len(w) > 2 and w not in stop]
    keep, gone = [], []
    for x in facts():
        fact_words = set(re.findall(r"\w+", x.lower()))
        (gone if words and all(w in fact_words for w in words) else keep).append(x)
    if not gone:
        raise ToolError(f"I don't remember anything about {about}")
    if len(gone) > 1:
        # Several memories at once is easy to get wrong: show them and ask.
        from . import confirm

        listed = "\n".join(f"- {x}" for x in gone)
        if await confirm.ask(f"Forget {len(gone)} things Atlas remembers?", listed) != "allow":
            return "Kept them; nothing was forgotten."
    db.set_setting("memory.facts", keep)
    await bus.emit("settings.changed", {"settings": db.all_settings()})
    return "Forgotten" if len(gone) == 1 else f"Forgot {len(gone)} things"


def routines() -> dict[str, list[str]]:
    return dict(db.get_setting("routines") or {})


def find_routine(text: str, table: dict[str, list[str]] | None = None) -> tuple[str, list[str]] | None:
    """The routine this request starts (from the saved routines, or from `table`), or None."""
    t = re.sub(r"^(start|run|begin|switch to|activate|go into)\s+", "", text.lower().strip())
    t = re.sub(r"\s+(routine|please)$", "", t)
    # "work mode chalao", "work mode on karo", "work mode shuru kar do"
    t = re.sub(r"\s+(?:ko\s+)?(?:chalao|chala do|chala dena|lagao|laga do|(?:start|shuru|on|chalu)\s+(?:karo|kar do|kardo|kar dena))$",
               "", t)
    t = re.sub(r"\s+(routine|please)$", "", t)
    for name, steps in (routines() if table is None else table).items():
        n = name.lower().strip()
        if t in (n, f"{n} mode") or (n.endswith(" mode") and t == n[:-5]):
            return name, steps
    return None


def routine_loop(table: dict) -> str | None:
    """The name of a routine that runs itself, directly ("x": ["open chrome", "x"]) or through other
    routines (two that name each other), or None. Such a routine would repeat its steps until Python gave up."""
    from .router.rules import clean

    if not isinstance(table, dict):
        return None
    table = {str(k): v for k, v in table.items()}
    calls: dict[str, set[str]] = {}
    for name, steps in table.items():
        found = set()
        for step in steps if isinstance(steps, list) else []:
            hit = find_routine(clean(str(step)), table) if isinstance(step, str) else None
            if hit:
                found.add(hit[0])
        calls[name] = found
    for start in calls:
        seen: set[str] = set()
        todo = list(calls[start])
        while todo:
            n = todo.pop()
            if n == start:
                return start
            if n not in seen:
                seen.add(n)
                todo.extend(calls.get(n, ()))
    return None


# Registers schedule_routine and unschedule_routine. Imported under another name: "routines" here is the function.
from . import routines as _scheduled  # noqa: E402,F401
