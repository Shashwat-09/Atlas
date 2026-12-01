"""Spotting when the user says Atlas got the last request wrong.

"No, that's wrong", "that's not what I asked", "you misheard me", "not that", "undo that". These are
logged with the request and answer they correct (Settings > History > Corrections), so the owner can
see which commands to fix. Routing is unchanged: the correction still goes through the router.

The patterns are anchored and narrow on purpose: "no thanks", "no problem", "what's wrong with my
wifi" or "call the wrong number on the contact" are not corrections.
"""

from __future__ import annotations

import re

# Leading "no", "nope", "no no", "atlas," before the correction itself.
_LEAD = r"^(?:(?:hey\s+)?(?:atlas|buddy)[,.!]*\s+)?(?:(?:no|nope|nah|oh no|ugh)[,.!]*\s+)*"
_END = r"[\s.!?]*$"
_ASKED = r"(?:asked(?: for| you(?: to do)?)?|said|meant|wanted|want|told you)"
_THAT = r"(?:that'?s|that is|that was|it'?s|it is|it was|this is|this was)"

_PATTERNS = [
    # "no, that's wrong", "that was wrong", "that's not right", "it's incorrect", "no, wrong answer"
    _LEAD + _THAT + r"\s+(?:(?:all|completely|totally|so)\s+)?(?:wrong|incorrect|not right|not correct)"
    r"(?:\s+(?:answer|app|one|thing|again|atlas|buddy))?" + _END,
    # "that's not what I asked", "that's not what I said, I said X", "not what I meant"
    _LEAD + r"(?:" + _THAT + r"\s+)?not what i\s+" + _ASKED + r"\b",
    # "wrong", "no, wrong", "wrong one", "wrong app"
    _LEAD + r"wrong(?:\s+(?:one|app|answer|thing|again|atlas|buddy))?" + _END,
    # "no, I said X", "no I asked for X" (needs the "no": "I said I'd call him" is not a correction)
    r"^(?:(?:hey\s+)?(?:atlas|buddy)[,.!]*\s+)?(?:no|nope|nah)[,.!]*\s+(?:(?:no|nope)[,.!]*\s+)*i\s+(?:said|asked(?: for| you)?|meant)\b",
    # "you misheard me", "you heard me wrong", "you got it wrong", "you didn't hear me"
    _LEAD + r"you\s+(?:misheard|misunderstood|heard (?:me |that |it )?wrong|got (?:it|that|me) wrong|"
    r"didn'?t (?:hear|understand) me(?: right| properly| correctly)?)\b",
    # "I didn't ask for that", "I didn't say that", "I never asked for that"
    _LEAD + r"i\s+(?:didn'?t|did not|never)\s+(?:ask(?: you)?(?: for| to do)?|say|mean)\s+(?:that|this)" + _END,
    # "not that", "no, not that one"
    _LEAD + r"not (?:that|this)(?:\s+one)?" + _END,
    # "undo that", "undo what you just did"
    _LEAD + r"undo (?:that|it|this|what you (?:just )?did)" + _END,
]
_CORRECTION = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.I)


def is_correction(text: str) -> bool:
    t = " ".join((text or "").replace("’", "'").split())
    if not t or len(t) > 200:
        return False
    return bool(_CORRECTION.search(t))
