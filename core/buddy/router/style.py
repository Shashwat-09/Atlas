"""How an answer should read, by where the request came from.

Voice (and the notch) answers are spoken: one or two short sentences, as every brain's own instructions say.
Requests typed in the chat window (source "chat") or sent from the phone are read on a screen, so each turn
carries a note that asks for a full answer in Markdown, with [n] citations for web pages. The note goes with
the turn (like chatgpt.SEARCH_NOTE), so a brain's thread instructions stay as they are.
"""

from __future__ import annotations

# Sources whose answers are read, not heard.
CHAT_SOURCES = frozenset({"chat", "phone"})

CHAT_NOTE = (
    "This was typed in Atlas's chat window: your answer is shown on screen, not spoken. For this answer, ignore "
    "the rule about one or two short spoken sentences and no markdown: answer fully and clearly in Markdown "
    "(short paragraphs; lists, a table or code blocks where they help). Still reply in the language the user "
    "used. When you use web pages, cite them inline as [1], [2] in the order you first use them, and end with a "
    "'Sources' list, one line each: [n] Title - URL")

# A web question (weather, news, prices) typed in the chat: search, then answer in full.
CHAT_SEARCH_NOTE = "Search the web with your web search tool first, then answer from what you found"
# Atlas's own search found nothing: the brain searches itself.
CHAT_SEARCH_YOURSELF = ("Atlas's own web search found nothing just now, so search the web with your own search tool "
                        "and answer from what you found")


def is_chat(source: str | None) -> bool:
    """The answer is read on a screen (chat window or phone), not spoken."""
    return (source or "") in CHAT_SOURCES


def note(source: str | None, extra: str = "") -> str:
    """The per-turn note for a brain: the request's own note (a search, say) plus the chat style when typed."""
    parts = [p for p in (extra, CHAT_NOTE if is_chat(source) else "") if p]
    return ". ".join(p.rstrip(". ") for p in parts)
