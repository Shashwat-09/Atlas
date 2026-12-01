"""Source links for answers read on a screen (chat window, phone) and for research reports.

A brain asked to cite web pages ends its answer with a "Sources" list ("[1] Title - URL"). That list becomes the
answer's source cards ({n, title, url, site}, the same cards web answers have), numbered as the text cites them,
and is taken off the text, so the chat shows the links once. With no list, the pages its own web search
opened or found stand in (tools/research.py collects them).
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

MAX_CARDS = 12

# The heading of a sources list: "Sources:", "## Sources", "**Sources**", "References".
_HEAD = re.compile(r"^\s{0,3}(?:#{1,6}\s*)?(?:\*\*|__)?\s*(?:sources|references|citations|links)\s*(?:\*\*|__)?\s*:?\s*"
                   r"(?:\*\*|__)?\s*$", re.I)
# One source: "[1] Title - URL", "1. [Title](URL)", "- [1] Title: <URL>", "[2]: URL".
_ITEM = re.compile(r"^\s{0,6}(?:[-*+]\s*)?(?:\[(?P<n1>\d{1,2})\]|(?P<n2>\d{1,2})[.)])?\s*:?\s*(?P<rest>.+?)\s*$")
_URL = re.compile(r"https?://[^\s<>()\[\]\"'`]+(?:\([^\s<>()]*\)[^\s<>()\[\]\"'`]*)*")
_MD_LINK = re.compile(r"\[(?P<title>[^\]]{1,300})\]\((?P<url>https?://[^\s)]+)\)")


def site(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")


def _clean_url(url: str) -> str:
    """A URL without the punctuation after it ("...page)." in a sentence)."""
    url = url.rstrip(".,;:!?*_>'\"")
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1].rstrip(".,;:!?*_>'\"")
    return url


def _card(n: int, title: str, url: str) -> dict[str, Any]:
    title = re.sub(r"[*_`]+", "", title).strip(" -–—:|<>")
    return {"n": n, "title": (title or site(url))[:160], "url": url, "site": site(url)}


def _parse_item(line: str, next_n: int) -> dict[str, Any] | None:
    m = _ITEM.match(line)
    if not m:
        return None
    rest = m.group("rest")
    n = int(m.group("n1") or m.group("n2") or next_n)
    link = _MD_LINK.search(rest)
    if link:
        return _card(n, link.group("title"), _clean_url(link.group("url")))
    u = _URL.search(rest)
    if not u:
        return None
    url = _clean_url(u.group(0))
    title = (rest[:u.start()] + " " + rest[u.end():]).strip()
    title = re.sub(r"\s*[-–—:|]\s*$|^\s*[-–—:|]\s*", "", re.sub(r"[<>]", "", title)).strip()
    return _card(n, title, url)


def split_sources(text: str) -> tuple[str, list[dict[str, Any]]]:
    """(the text without its trailing sources list, the cards of that list). No list: (text, [])."""
    if not text:
        return text, []
    lines = text.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if not _HEAD.match(lines[i]):
            continue
        cards: list[dict[str, Any]] = []
        ok = True
        for line in lines[i + 1:]:
            if not line.strip():
                continue
            card = _parse_item(line, len(cards) + 1)
            if card is None:
                ok = False
                break
            cards.append(card)
        if ok and cards:
            body = "\n".join(lines[:i]).rstrip()
            body = re.sub(r"\n\s*(?:-{3,}|\*{3,}|_{3,})\s*$", "", body).rstrip()  # a rule left above the list
            return body, dedupe(cards)
        return text, []
    return text, []


def dedupe(cards: list[dict[str, Any]], limit: int = MAX_CARDS) -> list[dict[str, Any]]:
    """Cards without repeated links; the numbers the text cites are kept."""
    out, seen = [], set()
    for c in cards:
        url = str(c.get("url") or "")
        if not url.startswith(("https://", "http://")) or url in seen:
            continue
        seen.add(url)
        out.append(c)
        if len(out) >= limit:
            break
    return out


def finish(reply: str, found: list[dict[str, Any]], chat: bool) -> tuple[str, list[dict[str, Any]]]:
    """The reply to store and show, and its source cards. For a chat answer, the brain's own sources list
    (taken off the text) wins; otherwise the pages found while answering, numbered from 1."""
    from .tools import research

    if chat:
        body, listed = split_sources(reply)
        if listed:
            give(listed)
            return body or reply, listed
    return reply, research.merged(found, limit=MAX_CARDS if chat else 8)


def give(cards: list[dict[str, Any]]) -> None:
    """These links were shown as sources: a click on one may open it (api source.open)."""
    from .tools import research

    research._given.update(c["url"] for c in cards if c.get("url"))


def as_markdown(cards: list[dict[str, Any]]) -> str:
    """A numbered sources list for a saved report."""
    return "\n".join(f"{c['n']}. [{c.get('title') or c.get('site') or c['url']}]({c['url']})" for c in cards)
