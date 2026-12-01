"""Atlas's own data: notes, to-dos, timers, clipboard."""

from __future__ import annotations

import re
import time

from .. import clipboard, db
from ..bus import bus
from .registry import ToolError, tool


def parse_duration(text: str) -> float | None:
    """'20 minutes', '1h30m', '90 seconds', '2 hours' -> seconds."""
    total, found = 0.0, False
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![a-z])", text.lower()):
        found = True
        n = float(num)
        total += n * (3600 if unit.startswith("h") else 60 if unit.startswith("m") else 1)
    return total if found else None


@tool("add_note", "Save a quick note.", {"text": {"type": "string"}}, ["text"])
async def add_note(text: str) -> str:
    note = db.note_upsert(text)
    await bus.emit("notes.state", db.notes_state())
    return "Saved the note"


@tool("add_todo", "Add a to-do. due_in is optional, like '2 hours' or '30 minutes'.",
      {"text": {"type": "string"}, "due_in": {"type": "string"}}, ["text"])
async def add_todo(text: str, due_in: str | None = None) -> str:
    secs = parse_duration(due_in) if due_in else None
    todo = db.todo_add(text, time.time() + secs if secs else None)
    await bus.emit("notes.state", db.notes_state())
    return f"Added to-do: {text}"


@tool("list_todos", "List open to-dos.")
def list_todos() -> list[dict]:
    return [{"text": t["text"], "due_at": t["due_at"]} for t in db.todo_list(include_done=False)]


@tool("set_timer", "Set a timer or reminder. duration like '20 minutes'; label is what to remind about.",
      {"duration": {"type": "string"}, "label": {"type": "string"}}, ["duration"])
async def set_timer(duration: str, label: str = "Timer") -> str:
    secs = parse_duration(duration)
    if not secs:
        raise ToolError(f"I couldn't understand the duration '{duration}'")
    t = db.timer_add(label or "Timer", time.time() + secs)
    await bus.emit("notes.state", db.notes_state())
    mins = secs / 60
    if mins >= 1:
        m = round(mins)
        return f"Timer set for {m} minute{'s' if m != 1 else ''}" + (f" to {label}" if label and label != "Timer" else "")
    return f"Timer set for {int(secs)} seconds"


@tool("read_clipboard", "Read the current clipboard text (only when the user asks about it).")
def read_clipboard() -> str:
    text = clipboard.get_text()
    return text[:8000] if text else "The clipboard has no text."


@tool("write_clipboard", "Put text on the clipboard.", {"text": {"type": "string"}}, ["text"])
def write_clipboard(text: str) -> str:
    clipboard.set_text(text)
    return "Copied to the clipboard"
