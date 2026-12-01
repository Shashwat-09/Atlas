"""The ways speech to text writes the wake word, kept in one place.

The voice pipeline uses these to check that a transcript bears out the wake word (pipeline.confirms_wake), and
the rules use the same lists to take the name off the command (rules.FILLER). Both must read the same lists: a
spelling the transcript check accepts but clean() leaves in would turn "Hey Adlas." into a request, keep
"Hey Attlas, stop" from stopping, and send "Hey Adlas, open notepad" past the local rules.
"""

from __future__ import annotations

import re

# Ways speech-to-text writes "Atlas" in a short wake phrase: anywhere in the first three words ...
ATLAS_SPELLINGS = {"atlas", "atlus", "atlass", "atles", "atlis", "etlas", "etlis", "atlaas", "attlas", "adlas", "aatlas",
                   "atlases", "adless", "atless"}
# ... also as two words, "At las, open YouTube".
ATLAS_SPLIT_PATTERN = r"(?:at|et|aat) ?l(?:a|u|aa)ss?"
# The old name, Buddy, still counts while people get used to the new one (the wake word itself is Atlas now).
BUDDY_SPELLINGS = {"buddy", "buddie", "budi", "buddi", "body", "bodhi", "birdie", "buddha", "budd", "bud",
                   "baddy", "boddy", "bodie", "birdy", "buddies"}
# ... and words that also mean something else, so they must open the sentence ("badi" is Hindi for big).
BUDDY_OPENING = {"badi", "bady", "baddi", "bari", "bhadi", "muddy", "puddy", "bharti"}
# Said before the name: "Hey Atlas", "Hello Atlas", "Arre Atlas".
GREETINGS = {"hey", "he", "hi", "hay", "hello", "a", "hei", "ay", "aye", "ok", "okay", "oh", "arre", "are", "haan"}

# Spellings that are also ordinary words ("body shop near me", "atlases of Europe", "bud light"): clean() takes
# these off only when a comma, a full stop or the end follows, as after a wake word ("Body, stop", "Hey bud.").
AMBIGUOUS = {"atlases", "body", "bodhi", "birdie", "buddha", "budd", "bud", "birdy"} | BUDDY_OPENING


def _alt(words) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


def all_spellings() -> set[str]:
    """Every one-word spelling of the name that the transcript check accepts at the start."""
    return ATLAS_SPELLINGS | BUDDY_SPELLINGS | BUDDY_OPENING


def name_pattern() -> str:
    """A regex for an optional greeting and then the name, as it opens a sentence (for rules.FILLER)."""
    greeting = r"(?:(?:" + _alt(GREETINGS) + r"|o\.k\.?)[,\s]+)?"
    plain = all_spellings() - AMBIGUOUS
    return (greeting + r"(?:" + _alt(plain) + "|" + ATLAS_SPLIT_PATTERN + r")(?![’']s\b)\b"
            + r"|" + greeting + r"(?:" + _alt(AMBIGUOUS) + r")\b(?![’']s\b)(?=\s*(?:[,.!?]|$))")
