"""Small talk Atlas answers itself, at once: "how are you", "who are you", "kya haal hai".

Every pattern matches the whole sentence, so "how are you going to fix this" still goes to the AI.
A Hinglish greeting gets a Hinglish answer.
"""

from __future__ import annotations

import random
import re
import time

from .. import db, memory, names
from . import hinglish

_WHO = r"(?: (?:atlas|buddy|bro|man|there|yaar|bhai|everyone))?"
_TABLE: list[tuple[str, list[str]]] = [
    (rf"(?:how are you|how're you|how are you doing|how's it going|how is it going|how do you do|are you okay|are you ok)(?: today| doing)?{_WHO}",
     ["I'm doing well, thanks. What can I do for you?", "All good here. What do you need?", "Great, and ready to help."]),
    (rf"(?:kya haal(?: chaal)?(?: hai| hain)?|kaise ho|kaise hain(?: aap)?|aap kaise (?:ho|hain)|tum kaise ho|kaisa hai|kya chal raha hai|sab theek(?: hai)?|"
     rf"kya haal hai tera|haal chaal kaisa hai){_WHO}",
     ["Main badhiya hoon. Bolo, kya karna hai?", "Sab badhiya. Aap batao, kya karoon?", "Ekdum mast. Kya madad karoon?"]),
    (rf"good morning{_WHO}", ["Good morning. What can I do for you?", "Good morning. Ready when you are."]),
    (rf"good afternoon{_WHO}", ["Good afternoon. What do you need?"]),
    (rf"good evening{_WHO}", ["Good evening. What can I do for you?"]),
    (rf"good ?night{_WHO}", ["Good night. Sleep well.", "Good night."]),
    (rf"(?:namaste|namaskar|pranam|jai shri krishna|jai shree krishna|sat sri akal|ram ram|salaam){_WHO}",
     ["Namaste. Bolo, kya karoon?", "Namaste. Kya madad karoon?"]),
    (rf"shubh ?ratri{_WHO}", ["Shubh ratri."]),
    (rf"(?:hello|hi there|hey there|hello there|hiya){_WHO}", ["Hi. What can I do for you?", "Hello. I'm listening.", "Hey. What do you need?"]),
    (rf"(?:thank you(?: so much| very much)?|thanks(?: a lot| so much)?)(?:,? (?:that was|you(?:'re| are)) (?:great|perfect|awesome|helpful|the best|amazing|nice)){_WHO}",
     ["You're welcome.", "Happy to help.", "Anytime."]),
    (rf"(?:well done|good job|great job|nice work|good work|you(?:'re| are) (?:great|awesome|amazing|the best|good|smart|so good)|i love you){_WHO}",
     ["Thank you.", "Thanks, happy to help.", "That's kind of you."]),
    (r"(?:bahut badhiya kaam|shabash buddy|shabash atlas|tum bahut acche ho|tu mast hai)", ["Shukriya!", "Thank you, yaar."]),
    (r"(?:who are you|what are you|what(?:'s| is) your name|tell me about yourself|introduce yourself)",
     ["I'm Atlas, the assistant on your laptop. I open apps, play music, search, set timers and answer questions.",
      "I'm Atlas. I look after your apps, music, searches, timers and notes."]),
    (r"(?:tum kaun ho|aap kaun ho|aap kaun hain|tu kaun hai|tumhara naam kya hai|aapka naam kya hai|tera naam kya hai)",
     ["Main Atlas hoon, aapke laptop ka assistant.", "Main Atlas hoon. Apps, gaane, search, timer, sab kar sakta hoon."]),
    (r"(?:what can you do|what (?:all )?can you do for me|what do you do|how can you help(?: me)?|help)",
     ["I can open and close apps, play songs on Spotify, search the web or YouTube, set volume, brightness and timers, "
      "take notes, keep your calendar, and answer questions."]),
    (r"(?:tum kya kar sakte ho|aap kya kar sakte (?:ho|hain)|kya kya kar sakte ho|tu kya kar sakta hai)",
     ["Main apps khol sakta hoon, Spotify pe gaane baja sakta hoon, search, volume, timer, notes aur calendar sambhal sakta hoon."]),
    (r"(?:can you hear me|are you there|are you listening|you there|do you hear me|mic check|testing testing)",
     ["Yes, I can hear you.", "I'm here.", "Loud and clear."]),
    (r"(?:sun rahe ho|meri awaaz aa rahi hai|kya tum sun rahe ho|sunai de raha hai)", ["Haan, sun raha hoon.", "Haan, boliye."]),
]
_REPLIES = [(re.compile(p, re.I), r) for p, r in _TABLE]
_ABOUT_ME = re.compile(r"(?:what|tell me what|do you know what|so what) (?:all |everything )?(?:do )?you (?:know|remember|have saved) about me|"
                       r"what have you (?:saved|remembered|learned) about me|(?:mere baare? mein|mere bare me) (?:kya|kya kya) (?:jaante|jante|pata) (?:ho|hai)", re.I)
_MY_NAME = re.compile(r"(?:what(?:'s| is) my name|do you (?:know|remember) my name|who am i|mera naam kya hai)", re.I)
# "Repeat that" after an answer: the answer, once more. After an action the follow-up rules take it first.
_SAY_AGAIN = re.compile(r"(?:sorry |please )*(?:repeat (?:that|it|this|the answer|your answer|what you (?:just )?said|yourself)|"
                        r"(?:say|tell me) (?:that|it|this) (?:again|once more|one more time)|come again|pardon(?: me)?|"
                        r"what did you (?:just )?say|i (?:didn't|did not) (?:hear|catch) (?:that|you|it)|"
                        r"(?:phir|fir) se (?:bolo|batao|bolna)|dobara (?:bolo|batao)|kya (?:bola|kaha)(?: tumne| aapne)?)"
                        r"(?: again| once more| please| atlas| buddy){0,2}", re.I)
SAY_AGAIN_SECONDS = 600  # as long as a conversation lasts
_last = ""


def _pick(options: list[str]) -> str:
    """One of the replies, not the one said last time."""
    global _last
    pool = [o for o in options if o != _last] or options
    _last = random.choice(pool)
    return _last


def _spoken(fact: str) -> str:
    """A saved fact said back: "my editor is Cursor" -> "your editor is Cursor"."""
    f = re.sub(r"\bmy\b", "your", fact, flags=re.I)
    f = re.sub(r"\bI am\b|\bI['’]m\b", "you're", f, flags=re.I)
    f = re.sub(r"\bI\b", "you", f)
    return f[:120].rstrip(".")


def about_me() -> str:
    """What the user told Atlas about themselves. Only what is really saved."""
    facts = memory.facts()
    if not facts:
        return "You haven't told me anything to remember yet. Say \"remember that\" and a fact, and I'll keep it."
    said = [_spoken(f) for f in facts[-4:]]
    listed = said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]
    more = f" I have {len(facts)} things saved; the rest are in Settings, Memory." if len(facts) > len(said) else ""
    return f"You told me that {listed}.{more}"


def last_answer() -> str | None:
    """Atlas's newest answer, while the conversation it belongs to is still going."""
    try:
        rows = db.q("SELECT content, tier, created_at FROM messages WHERE role='assistant' ORDER BY id DESC LIMIT 1")
    except Exception:
        return None
    if not rows or time.time() - rows[0]["created_at"] > SAY_AGAIN_SECONDS or rows[0]["tier"] == "error":
        return None
    said = (rows[0]["content"] or "").strip()
    return said if said and said != "Stopped." else None


def my_name() -> str | None:
    for f in reversed(memory.facts()):
        m = re.match(r"(?:my|the user'?s) name is (.+)", f, re.I)
        if m:
            return f"Your name is {names.clean_name(m.group(1)) or m.group(1).strip()}."
    return None


def reply(text: str) -> str | None:
    """A short answer to small talk, or None when it isn't small talk."""
    if len(text) > 200:
        return None
    t = " ".join(re.sub(r"[.!?,]+", " ", hinglish.transliterate(text).replace("’", "'")).split())
    if not t or len(t) > 90:
        return None
    for pat, options in _REPLIES:
        if pat.fullmatch(t):
            return _pick(options)
    if _SAY_AGAIN.fullmatch(t):
        return last_answer()  # nothing said yet: the AI says so
    if _ABOUT_ME.fullmatch(t):
        return about_me()
    if _MY_NAME.fullmatch(t):
        return my_name()  # unknown: the AI says so
    return None
