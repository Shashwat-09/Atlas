"""Local intents checked before the local rules (router.Router._route_request): research and Atlas's chat window.

- "research X", "do research on X", "deep dive into X", "X ke baare mein research karo", "research karo X": a
  research job (research_job.py) that runs on its own and saves a report.
- Weaker words ("find out about X", "look into X", "dig into X", "learn about X", "X ke baare mein pata karo",
  "X pe details karo") start one only for a real topic: everyday quick things ("find out about the weather",
  "battery ke baare mein pata karo", "look into the downloads folder", "learn about python on youtube") are
  answered as usual instead (WEAK_NOT_TOPIC), and the router tries its local rules first.
- "stop the research", "research band karo": stops the research jobs running.
- "open chat", "open atlas chat", "show my chats", "chat kholo", "open history": Atlas's chat window. "open
  ChatGPT" is not this: it still opens the ChatGPT app (rules.py).

No AI is asked: a regular expression decides, so these work offline and at once.
"""

from __future__ import annotations

import re

Intent = tuple[str, dict]

_ASK = r"(?:(?:can|could|would|will) you |please |kindly |go (?:and )?|i want you to |i need you to |let'?s |now )*"
_LEAD = r"(?:(?:do|run|start|make|carry out|kar(?:o|do)?)\s+)?(?:a\s+|an\s+|some\s+|the\s+)?" \
        r"(?:deep\s+|quick\s+|proper\s+|detailed\s+|full\s+|thorough\s+|in-?depth\s+|good\s+|little\s+|bit of\s+)?"
_PREP = r"(?:on|about|into|for|regarding|of|around|over)\s+"

# "research X", "do some research on X", "deep dive into X", "do a deep dive on X".
_RESEARCH = re.compile(rf"^{_ASK}{_LEAD}(?:research(?:ing)?|deep[\s-]?dive)\s+(?:{_PREP})?(?P<t>.+)$", re.I)
# Weaker words that also mean other things ("look into the camera"): checked against _LOCAL below.
_FIND = re.compile(rf"^{_ASK}(?:find out (?:more |everything |all )?about|look (?:in)?to|dig (?:deeper |deep )?into|"
                   rf"read up (?:on|about)|learn (?:more )?about)\s+(?P<t>.+)$", re.I)
_HI_ABOUT = r"(?:ke|ki|ka|k)\s+(?:baare|bare|baarey|barey|baray|bary)\s+(?:mein|me|main|mai|mei|mien)"
_HI_DO = r"(?:karo|kar do|kardo|kariye|karna|karke batao|kar ke batao|kar|kijiye|karein|karen)"
# "X ke baare mein research karo", "X par deep dive karo" (strong); "X ke baare mein pata karo", "X pe details
# karo" (weak: "weather ke baare mein pata karo" is a quick question).
_HI_TOPIC_FIRST = re.compile(rf"^(?P<t>.+?)\s+(?:{_HI_ABOUT}|par|pe|pr|ke upar|ke uper)\s+(?:(?P<strong>(?:thodi |"
                             rf"achhi |poori |deep )?research|deep dive)|pata|jaankari|jankari|details?)\s+{_HI_DO}\b.*$",
                             re.I)
# "research karo X", "research karo X ke baare mein".
_HI_RESEARCH_FIRST = re.compile(rf"^(?:thodi |achhi |poori )?research\s+{_HI_DO}\s+(?P<t>.+?)(?:\s+{_HI_ABOUT})?$", re.I)

# Words after the topic that ask for the result, not part of the topic.
_TAIL = re.compile(r"(?:\s*[,.]?\s+(?:and |then )?(?:tell me|let me know|give me|write|make|send|show)\b.*|"
                   r"\s+for me|\s+please|\s+(?:ke baare mein|ke bare me|ke baare me))$", re.I)
# Not something to research: "research shows ...", "look into the camera", "find out about my battery".
_NOT_TOPIC = re.compile(r"^(?:shows?|says?|suggests?|finds?|found|proves?|is|was|are|were|has|have|had|papers?)\b|"
                        r"^(?:karo|kar do|kardo|kariye|karna|kar|kijiye|please|it|this|that|something|anything)$", re.I)
_LOCAL = re.compile(r"^(?:my|mera|meri|mere|your|this|that|it|these|those|here|there|the (?:camera|screen|window|"
                    r"mirror|file|folder|app|tab|page|clipboard|webcam|monitor|display)|camera|screen|webcam|mirror|"
                    r"the matter|matter|him|her|them|me|you|us|kya|why|how|what|who|when|where|whether|if)\b", re.I)

# Everyday things a weak word ("find out about", "pata karo") asks about: a quick answer or a command, not a
# report. Checked in short topics (a long one, "the effect of weather on crop yields in Punjab", is a topic).
_QUICK = re.compile(
    r"\b(?:weather|mausam|forecast|temperature|rain|time|date|battery|charge|charging|wi-?fi|internet|network|"
    r"bluetooth|volume|brightness|news|headlines?|calendar|meetings?|schedule|agenda|appointments?|reminders?|"
    r"alarms?|timers?|to-?dos?|tasks?|notes?|e-?mails?|mails?|inbox|messages?|notifications?|downloads?|desktop|"
    r"documents|pictures|photos|folders?|files?|logs?|errors?|screen|laptop|computer|pc|storage|disk|ram|cpu|"
    r"spotify|youtube|whatsapp|chrome|gmail|instagram|telegram|apps?|song|music|playlist|traffic|score|"
    r"today'?s?|tomorrow'?s?|tonight'?s?|yesterday'?s?|kal|aaj|abhi|right now)\b", re.I)
_QUICK_WORDS = 6
# "... on youtube", "... in chrome", "... pe spotify": a search in an app, not research.
_IN_APP = re.compile(r"\s(?:on|in|at|from|pe|par|mein|me)\s+(?:youtube|spotify|google|chrome|whatsapp|gmail|"
                     r"instagram|amazon|flipkart|wikipedia|edge|firefox|the browser|my phone|phone)$", re.I)


def weak_not_topic(topic: str) -> bool:
    """A weak word's topic that is an everyday thing, not something to research."""
    t = topic.strip()
    return bool(_LOCAL.match(t) or _IN_APP.search(t) or (len(t.split()) <= _QUICK_WORDS and _QUICK.search(t)))

# "stop the research", "cancel my research", "research band karo".
_STOP = re.compile(r"^(?:please )?(?:stop|cancel|end|abort|kill)(?: the| my| this| that| all| your)?(?: deep)? "
                   r"(?:research(?:es)?|deep[\s-]?dive)(?: jobs?)?(?: please)?$|"
                   r"^research (?:band karo|band kar do|roko|rok do|cancel karo|cancel kar do|mat karo)$", re.I)

# "open chat", "open atlas chat", "show my chats", "open the chat window", "chat kholo", "open history".
_OPEN_CHAT = re.compile(
    r"^(?:please )?(?:open|show|launch|start|bring up|pull up|go to)(?: me)?(?: the| my| our)?(?: atlas(?:'s)?| your)?"
    r"(?: old| past| previous| recent)? (?:chats?|chat window|chat history|conversations?|conversation history|"
    r"history)(?: window| list)?(?: please)?$|"
    r"^(?:atlas |my |mera |meri |mere )?(?:chats?|chat window|chat history|history)(?: window)? (?:kholo|khol do|kholiye|kholna|dikhao|"
    r"dikhaao|dikha do|open karo|open kar do)$", re.I)


def _topic(raw: str) -> str:
    t = " ".join(raw.split()).strip(" ,.!?;:")
    prev = None
    while prev != t:
        prev = t
        t = _TAIL.sub("", t).strip(" ,.!?;:")
    return t


def research_ask(cleaned: str) -> tuple[str, bool] | None:
    """(topic, weak) when this asks for research, else None. weak: said with a word that also means other things
    ("find out about", "look into", "pata karo"); the router tries its local rules first for those."""
    text = " ".join(cleaned.split()).strip(" .!?")
    for pat in (_HI_TOPIC_FIRST, _HI_RESEARCH_FIRST, _RESEARCH, _FIND):
        m = pat.match(text)
        if not m:
            continue
        weak = pat is _FIND or (pat is _HI_TOPIC_FIRST and not m.group("strong"))
        topic = _topic(m.group("t"))
        if len(topic) < 2 or not re.search(r"[A-Za-z0-9]", topic) or _NOT_TOPIC.match(topic) or _IN_APP.search(topic):
            return None
        if weak and weak_not_topic(topic):
            return None
        return topic, weak
    return None


def research_topic(cleaned: str) -> str | None:
    """The topic when this asks for research, else None."""
    found = research_ask(cleaned)
    return found[0] if found else None


def match(cleaned: str) -> Intent | None:
    """("research", {topic, weak}), ("stop_research", {}) or ("open_chat", {}); None for anything else."""
    text = " ".join(cleaned.split()).strip(" .!?")
    if not text:
        return None
    if _STOP.match(text):
        return "stop_research", {}
    if _OPEN_CHAT.match(text):
        return "open_chat", {}
    found = research_ask(text)
    if found:
        return "research", {"topic": found[0], "weak": found[1]}
    return None
