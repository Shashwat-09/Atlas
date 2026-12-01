"""Atlas's own windows. The core can't open a window itself: it asks the notch app with a "ui.open" event
{window, conv?}, and the notch opens it (the chat window, showing that conversation if one is given)."""

from __future__ import annotations

from ..bus import bus
from .registry import ToolError, tool

WINDOWS = {"chat"}


@tool("open_window", "Open one of Atlas's own windows on the laptop: 'chat' is Atlas's chat window with past "
      "conversations (not the ChatGPT app).",
      {"window": {"type": "string", "enum": sorted(WINDOWS)},
       "conv": {"type": "string", "description": "Optional: the conversation to show"}},
      ["window"])
async def open_window(window: str = "chat", conv: str = "") -> str:
    window = str(window or "").strip().lower()
    if window not in WINDOWS:
        raise ToolError(f"Atlas has no {window or 'such'} window")
    conv = str(conv or "").strip()[:40]
    await bus.emit("ui.open", {"window": window, **({"conv": conv} if conv else {})})
    return "Opening the chat window."
