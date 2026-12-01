"""Tier 0: local rules for everyday commands. Instant, free, offline.

parse() returns a list of (tool, args) steps, or None when the request needs a
model. Compound commands ("open chrome and search for cats") are split on
"and"/"then"/"," and only handled here if every part matches a rule.

These rules are what keeps Atlas useful when no AI is reachable (no free key,
Claude's usage limit used up, no internet), so they accept the many ways people
actually say a command. Each rule still matches the whole sentence, and anything
that looks like a question is left to the AI tiers.
"""

from __future__ import annotations

import re
from datetime import timedelta

from .. import dateparse, db, names, wakenames
from ..tools import appsearch, browser, spotify
from ..tools.data import parse_duration
from ..tools.apps import PROC_ALIASES, resolve_app
from . import hinglish, lookup

# The user naming Claude: "ask Claude ...", "use Claude Code to ...", "Claude, write ...", "... using Claude".
# With "llm.claude_only_when_asked" on (the default) this is the only way a request reaches Claude.
# A sentence that merely mentions Claude ("open Claude", "is this written by Claude", "Claude kholo") is not one.
# The local rules skip such a request too, so "Claude, search for flights" reaches Claude, not Google.
EXPLICIT_CLAUDE = re.compile(
    # "ask claude to ...", "ask claude code to ...". Not "use claude app", and not a bare "ask claude (code)".
    r"\b(?:ask|use|tell|get|have|let) claude\b(?! (?:app|desktop|window)\b)(?: (?:code|ai|chat)\b)?"
    r"(?! (?:code|ai|chat|app|desktop|window)\b)(?!$)|"
    r"\b(?:via|using|through|with) claude$|"
    r"\b(?:send|pass|give|hand) (?:it|this|that) (?:over )?to claude\b|"
    r"^claude\s*[,:]|"
    r"^claude (?:please |can you |could you |would you )?(?:write|explain|tell|make|create|help|what|why|how|who|"
    r"when|where|which|summari[sz]e|draft|plan|think|analy[sz]e|research|fix|debug|translate|compare|answer|"
    r"find|give|list|suggest|review|rewrite|check|remember|note|do)\b", re.I)
# "Don't ask Claude", "no need to use Claude": the user wants Claude left out.
NEG_CLAUDE = re.compile(r"\b(?:don[’']?t|do not|dont|never|no need to|without|not)\s+(?:\w+\s+){0,2}claude\b", re.I)


def names_claude(text: str) -> bool:
    """True when the user asks for Claude by name (and doesn't say not to use it)."""
    if not re.search(r"claude", text, re.I):
        return False
    return bool(EXPLICIT_CLAUDE.search(text)) and not NEG_CLAUDE.search(text)

# Removed by clean(), so they never reach a rule or a model: the wake phrase, a
# leading "okay"/"so", and polite words at the very start or end.
# A whole utterance of "Okay." or "Thanks." is kept: an empty clean() means "just the wake
# phrase" to the voice pipeline, which would then hold the mic open for a command that never comes.
FILLER = re.compile(
    # The name: Atlas, as speech to text writes it, and the old name, Buddy, still taken off for a while.
    # The same spellings and greetings the voice pipeline's wake check accepts (one list, in wakenames).
    r"^(?:" + wakenames.name_pattern() + r")"
    r"[,.!?\s]*"
    # Not "OK button dabao" / "OK pe click karo": there OK is the button's name.
    r"|^(?:hey|hi|okay|ok|so|alright|all right)\b(?!\s+(?:button|batan|pe|par|per)\b)[,.!?\s]+"
    r"|^(?:please|can you|could you|would you|will you)\s+"
    # "okay" at the end only after a comma: "is this ok" is a question and must keep its "ok".
    r"|(?<=[\w'])\s*,\s*(?:okay|ok)$"
    # Trailing politeness only after other words, so "thanks" on its own stays "thanks".
    r"|(?<=[\w'])[,\s]+(?:please|for me|now|thanks|thank you)$",
    re.I)

# Removed only before the rules run (the models still see the user's own words).
# These only ever ask Atlas for something, so they are always safe to drop:
# "I want you to open YouTube" is a command for Atlas.
POLITE = re.compile(
    r"^(?:(?:can|could|would|will) you(?: please)?|please|kindly|just|quickly|"
    r"(?:i want|i'd like|i would like|i need) you to)\s+"
    # Not after "click"/"tap": "click OK" names the OK button.
    r"|(?<!\bclick)(?<!\bclick on)(?<!\btap)(?<!\btap on)[,\s]+(?:for me|for you|right now|now|quickly|real quick|please|thanks|"
    r"thank you|okay|ok)$",
    re.I)

# These say what the user wants or plans, which is often about their own life, not a job for Atlas:
# "I want to kill myself" must never become "close the app called myself", and "I want to forget
# her" must never wipe a memory. So they are dropped only when a harmless command follows.
WISH = re.compile(r"^(?:i want to|i wanna|i need to|i'd like to|i would like to|let's|lets|let us|go ahead and)\s+",
                  re.I)
WISH_SAFE = re.compile(
    r"(?:open|launch|play|search|look up|google|set|turn|mute|unmute|pause|resume|volume|brightness|"
    r"take a note|add a to-?do)\b", re.I)

# Whisper keeps the hesitations and restarts people say before a command ("Um, open Chrome",
# "Wait, actually, mute"). Fillers go always; "wait"/"actually" only when a comma or a command follows,
# so "wait for me" keeps its meaning.
HESITATION = re.compile(r"^(?:u+h+|u+m+|e+r+m?|h+m+|a+h+)\b[,.!\s]*", re.I)
RESTART = re.compile(r"^(?:wait|hold on|actually|okay now|ok now|now)\b(?:[,.!]\s*|\s+(?=\S))", re.I)

# Saying it again after Atlas got it wrong: "But I said open Spotify", "No, I said play Kabira".
I_SAID = re.compile(r"^(?:(?:no|nope|nahi|nahin|but|and)\b[,\s]*)*i (?:said|told you|meant|asked you)(?: to| that)?[,\s]+", re.I)
# "But play Kabira", "Yes, open Chrome", "No, play Ilahi": the word before a command says nothing.
# "No" and "yes" need their comma ("no time" is not a command).
LEAD_IN = re.compile(r"^(?:(?:but|and|so|then|arre)\b[,\s]+|(?:yes|yeah|no|nope|nahi|right|oh|acha|accha)\s*[,.!]\s*)", re.I)

# A request that starts like a question goes to the AI, even if a rule could stretch to fit it.
QUESTION = re.compile(
    r"^(?:what|what's|whats|why|how|how's|who|who's|whom|whose|when|where|which|explain|describe|define|"
    r"is|are|am|was|were|do|does|did|should|shall|could|would|can|will|tell me|teach me)\b", re.I)

NUMBER_WORDS = {"zero": 0, "ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
                "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100, "full": 100, "max": 100, "half": 50}

Step = tuple[str, dict]
PRONOUNS = {"it", "this", "that", "them", "these", "those", "everything", "all"}
# "kill me", "forget him": about people, never an app to close or a memory to wipe. The AI answers these.
PEOPLE = re.compile(r"(?:my ?self|me|your ?self|you(?! ?tube)|him(?:self)?|her(?:self)?|them(?:selves)?|us|ourselves|"
                    r"every ?(?:one|body)|some ?(?:one|body)|people|my (?:\w+ )?(?:life|wife|husband|family|"
                    r"girlfriend|boyfriend|friend|friends|mom|mother|dad|father|ex|kids?|son|daughter))\b.*", re.I)
# The same words anywhere in a phrase, as whole words: "forget it, I hate myself".
PEOPLE_ANY = re.compile(r"\b(?:" + PEOPLE.pattern + ")", re.I)
# Things to forget that are about the user's life, not a saved fact: "forget life", "forget the world".
NOT_A_MEMORY = re.compile(r"(?:life|the world|the past|my past|today|tonight|yesterday|the day|the whole thing)$", re.I)
# A "remember ..." that reminisces or asks rather than gives a fact: "remember when we went to Goa",
# "remember me", "remember that I want to ...". The AI answers these; nothing is saved.
NOT_A_FACT = re.compile(
    r"(?:when|where|how|what|why|who|whom|whose|which|if|whether|the (?:time|day|night)|that (?:time|day|night)|"
    r"time|me|you|us|i want to|i wanna|i need to|i wish|i'd like to)\b", re.I)
# "close the window": no app is named, so the AI decides what is meant.
WINDOW_WORDS = {"window", "windows", "this window", "the window", "that window", "current window"}

def _alts(words) -> str:
    return "|".join(sorted((re.escape(w) for w in words), key=len, reverse=True))


# Search engines web_search knows, as people say them (tools/browser.py). Spotify is the app (_spotify), never this.
_ENGINE_WORDS = ({*browser.SEARCH_ENGINES, *browser.ENGINE_NAMES} - {"spotify"})
_ENGINE_ALT = _alts(_ENGINE_WORDS)
ENGINE = rf"(?P<e>{_ENGINE_ALT})"
# The same at the start of a sentence, without the names that are also plain words there ("search x factor").
ENGINE_LEAD = rf"(?P<e>{_alts(_ENGINE_WORDS - {'x', 'prime', 'drive', 'wiki', 'my drive'})})"
_YT = r"(?:the )?(?:youtube|you tube)(?: app| website| site)?"
# The end of "search X, play one song" / "search X and play the first video". Whisper wrote "play one song" as
# "leave one song" for an Indian voice.
_PLAY_ONE = re.compile(r"(?P<q>.+?)(?:[,.]\s*(?:(?:and|then|aur)\s+)*|\s+(?:and|then|aur)\s+(?:then\s+)?)"
                       r"(?:play|leave|lay|put on|chalao|start)\s+"
                       r"(?:it|that|this|(?:the\s+)?first(?:\s+(?:one|video|song|result))?|(?:one|a|any|1)\s+(?:song|video)|"
                       r"(?:the|that|this)\s+(?:song|video))[.!]?", re.I)
# Hindi command verbs at the end of a sentence: the words before them are an instruction, not a search.
_HINDI_VERB = (r"(?:kholo|khol do|chalao|chala do|lagao|laga do|band karo|band kar do|band kardo|hatao|hata do|"
               r"karo|kar do|bajao|baja do)")
_AND = r"(?:,| and(?: also)?| then)+"  # one way to read each joining word, so a long run of them stays cheap
MAX_TEXT = 1000  # a longer request is never a local command (a long note still fits)
MAX_JOINS = 12  # more "and"s and commas than this is a story, not a list of commands
# Splits a compound command. Commas count too: "open notepad, set volume to 20".
_JOIN = re.compile(r"\s*,?\s+(?:and then|and also|and after that|after that|and|then|also)\s+|\s*,\s*(?:then\s+)?",
                   re.I)
# Open-ended targets stop at a conjunction, so "close chrome and notepad" is two steps, not one app.
_HAS_JOIN = re.compile(r"\b(?:and|then)\b|,")
_DOMAIN = re.compile(r"[\w-]+(?:\.[\w-]+)*\.(?:com|in|org|net|io|ai|dev|co|app|me|tv)\b(?:/\S*)?")


def clean(text: str) -> str:
    t = text.strip().strip(".!?").strip()
    if len(t) > 4 * MAX_TEXT:
        return t
    prev = None
    while prev != t:
        prev = t
        t = FILLER.sub("", t).strip(" ,.!?")
    return t


def _polite(t: str) -> str:
    if len(t) > MAX_TEXT:
        return t
    prev = None
    while prev != t:
        prev = t
        t = HESITATION.sub("", t).strip(" ,.!?")
        m = RESTART.match(t)
        # "wait, mute" or "actually open chrome", but not "wait for me".
        if m and (m.group(0).rstrip()[-1:] in ",.!" or _COMMAND_START.match(t[m.end():])):
            t = t[m.end():].strip(" ,.!?")
        t = POLITE.sub("", t).strip(" ,.!?")
        m = LEAD_IN.match(t)
        if m and _COMMAND_START.match(t[m.end():]):
            t = t[m.end():].strip(" ,.!?")
        m = I_SAID.match(t)
        if m and _COMMAND_START.match(t[m.end():]):
            t = t[m.end():].strip(" ,.!?")
        m = WISH.match(t)
        if m and WISH_SAFE.match(t[m.end():]):
            t = t[m.end():].strip(" ,.!?")
    return t


# --- small talk -------------------------------------------------------------------------------
# Short acknowledgements and closers said after an answer ("okay, done", "yeah, thanks", "wait,
# I'll update you"). They need no reply, so the router answers them locally instead of sending
# them to Claude, which costs seconds and usage for nothing.
_ACK_WORDS = {
    "ok", "okay", "okey", "okk", "k", "kk", "done", "thanks", "thank", "thankyou", "thx", "ty", "cool", "nice",
    "great", "good", "awesome", "perfect", "fine", "alright", "all", "right", "got", "it", "gotcha", "understood",
    "noted", "nothing", "never", "mind", "nevermind", "that's", "thats", "that", "is", "it's", "its", "stop",
    "wait", "hold", "on", "one", "a", "sec", "second", "minute", "moment", "i'll", "ill", "i", "will", "update",
    "you", "later", "bye", "goodbye", "see", "ya", "so", "much", "very", "oh", "ah", "hmm", "hm", "um", "uh",
    "sorry", "no", "nope", "yes", "yeah", "yep", "yup", "sure", "wow", "haha", "lol", "enough", "for", "now",
    "leave", "forget", "just", "really", "too", "well", "then", "and", "hey", "hi", "atlas", "buddy", "buddies",
}
# Alone, these may answer a question the AI just asked ("Shall I open it?" "Yes."), so they go on to it.
_ANSWER_WORDS = {"yes", "yeah", "yep", "yup", "sure", "no", "nope", "hey", "hi", "atlas", "buddy", "buddies"}


def is_small_talk(text: str) -> bool:
    if hinglish.is_stop(text) or hinglish.is_ack(text):
        return True  # "chup", "theek hai", "shukriya"
    if len(text) > 120:
        return False
    words = re.findall(r"[a-z']+", text.lower().replace("’", "'"))
    if not words or len(words) > 12 or len(set(words)) > 6:
        return False
    if not set(words) <= _ACK_WORDS:
        return False
    return not set(words) <= _ANSWER_WORDS


# --- helpers ----------------------------------------------------------------------------------
def _num(s: str) -> int | None:
    s = s.strip().lower().rstrip("%").replace(" percent", "")
    if s.isdigit():
        return int(s)
    return NUMBER_WORDS.get(s)


_UNITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
          "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60}
_UNIT_NAMES = r"(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)\b"


def _duration(text: str) -> str | None:
    """A spoken duration in digits ("five minutes" -> "5 minutes"), or None if it isn't one.

    Whisper writes small numbers as words, and parse_duration only reads digits."""
    s = text.lower().strip()
    s = re.sub(r"\bhalf an? hour\b", "30 minutes", s)
    s = re.sub(r"\ban? (?=" + _UNIT_NAMES + ")", "1 ", s)
    s = re.sub(r"\b(" + "|".join(_TENS) + r")[\s-](one|two|three|four|five|six|seven|eight|nine)\b",
               lambda m: str(_TENS[m.group(1)] + _UNITS.index(m.group(2))), s)
    s = re.sub(r"\b(" + "|".join(_TENS) + r")\b", lambda m: str(_TENS[m.group(1)]), s)
    s = re.sub(r"\b(" + "|".join(_UNITS[1:]) + r")\b", lambda m: str(_UNITS.index(m.group(1))), s)
    return s if parse_duration(s) else None


def _running(name: str) -> bool:
    """True if an open window's program is called this ("discord" for Discord.exe)."""
    q = name.lower().strip().replace(" ", "")
    if len(q) < 3:
        return False
    try:
        from ..tools.windows import list_windows
        return any(w.proc.lower().removesuffix(".exe").startswith(q) for w in list_windows())
    except Exception:
        return False


def _strong_app(name: str) -> dict | None:
    """The installed app named, when the Start menu has it by its name (or a name we know for it), not only a
    look-alike: "files" is File Explorer, never "Filee"; "wifi settings" is never "WSL Settings"."""
    app = resolve_app(name)
    return app if app is not None and app.get("Match", "exact") != "guess" else None


def _is_app(name: str) -> bool:
    """An installed or running app: "close my eyes" or "go to the gym" names neither, so a model handles it."""
    return _strong_app(name) is not None or _running(name)


def _proc_names() -> set[str]:
    """Program names of the open windows, without ".exe" ("discord", "winword")."""
    try:
        from ..tools.windows import list_windows
        return {w.proc.lower().removesuffix(".exe") for w in list_windows()}
    except Exception:
        return set()


# "<x> settings": a Settings page. "settings for <x>", "windows update".
_SETTINGS_SAID = re.compile(
    r"(?:open|launch|show(?: me)?|go to|take me to|pull up|bring up|start)(?: up)? (?:the |my )?(?:windows )?"
    r"(?P<p>.+?) settings?(?: page| app| menu| screen)?"
    r"|(?:open|show(?: me)?|go to|take me to)(?: up)? (?:the )?(?:windows )?settings? (?:for|of) (?:the |my )?(?P<p2>.+?)"
    r"|(?:open|show(?: me)?|go to)(?: up)? (?:the )?(?P<p3>windows update)", re.I)
# The user's own folders (tools/files.py opens them). Pictures, music and videos need "folder" or "my": "open music"
# may mean an app.
_FOLDER_SAID = re.compile(
    r"(?:open|show(?: me)?|go to|take me to|pull up|launch)(?: up)? (?:the |my )?(?P<f>downloads?|documents?|desktop)"
    r"(?: folder| directory)?"
    r"|(?:open|show(?: me)?|go to|take me to|pull up)(?: up)? (?:(?:the |my )?(?P<f2>pictures|photos|music|videos)"
    r" (?:folder|directory)|my (?P<f3>pictures|music|videos))", re.I)
_FOLDERS = {"download": "Downloads", "downloads": "Downloads", "document": "Documents", "documents": "Documents",
            "desktop": "Desktop", "pictures": "Pictures", "photos": "Pictures", "music": "Music", "videos": "Videos"}
# Words that are app names too, but said alone mean something else ("Word.", "Music.", "Settings?").
_ORDINARY_WORDS = {"word", "paint", "photos", "camera", "clock", "mail", "music", "news", "weather", "tips", "maps",
                   "calendar", "files", "code", "terminal", "phone", "people", "store", "settings", "cursor", "teams",
                   "explorer", "office", "start", "run", "help", "get help", "media player", "movies", "to do", "notes",
                   "sticky notes", "recall", "search", "feedback", "voice", "copilot", "remote", "edge",
                   "dev home", "home", "family", "health", "security", "this pc", "computer", "claude"}


def _folder(name: str) -> str | None:
    """ "my downloads folder" -> "Downloads"; None when it names no folder of the user's."""
    n = re.sub(r"^(?:the|my) ", "", name.lower().strip())
    n = re.sub(r" (?:folder|directory)$", "", n)
    return _FOLDERS.get(n) if n in ("download", "downloads", "document", "documents", "desktop") or \
        re.search(r"(?:folder|directory)$|^my ", name.lower().strip()) else None


def _is_exact_app(name: str) -> bool:
    """An app named exactly, never a near match: "kill the pain" must not close Paint, "go to work" must not
    open Word. True for a known app name ("word", "vs code"), the exact program name of an open window, or a
    Start-menu app with this name as whole words ("chrome" for "Google Chrome")."""
    try:
        aliases = db.get_setting("aliases") or {}
    except Exception:
        aliases = {}
    q = str(aliases.get(name.lower().strip(), name)).lower().strip()
    if len(q) < 2 or q in WINDOW_WORDS:
        return False
    if q in PROC_ALIASES:
        return True
    if q in _proc_names() or q.replace(" ", "") in _proc_names():
        return True
    app = resolve_app(q)
    return bool(app) and (app.get("Match") == "exact"
                          or bool(re.search(rf"(?:^|\s){re.escape(q)}(?:\s|$)", app["Name"].lower())))


def is_target(name: str) -> bool:
    """Something "open ..." can really open: an app named exactly, a site we know, a Settings page or a folder."""
    n = name.lower().strip()
    return n in browser.SITES or bool(_DOMAIN.fullmatch(n)) or _is_exact_app(n) or _folder(n) is not None \
        or bool(re.search(r" settings?$", n) and appsearch.settings_page(n))


def _looks_like_site(name: str) -> bool:
    n = name.lower().strip()
    return n in browser.SITES or bool(re.search(r"\.(com|in|org|net|io|ai|dev|co)\b", n))


def _span(m: re.Match, t: str, group: str | int) -> str:
    """The matched words in the user's own casing (rules match on the lowercased text)."""
    return t[m.start(group):m.end(group)].strip()


def _engine(name: str) -> str:
    return browser.engine_key(name) or "google"


_SP = r"(?:the )?spotify(?: app| application)?"
# "... and play it", after a search: the search itself plays.
# Speech to text often drops the last "it": "search kesariya on spotify and play" plays too.
_PLAY_IT = re.compile(r"(?:play|start|put on)(?: (?:it|that|this|that song|this song|the song|that one|the first one|"
                      r"the first(?: song| result| track| video)?|the top (?:one|result|song)|one song|a song))?", re.I)
_SP_SEARCH = r"(?:search|look|find|type)(?: it)?(?: up)?(?: for)?"
_SP_PLAY = r"(?:play|put on|listen to|start playing)(?: me)?"
# "Play" as Whisper writes it for some voices ("Lay Diljit Dosanjh on YouTube", "Le alfaz on Spotify"): only before
# "on Spotify" or "on YouTube", where nothing else is meant.
_PLAY_HEARD = r"(?:lay|le|lai|plai|pleh|ple)"
_SPOTIFY = [
    # "open spotify and search for the song named kabira", "open spotify, play kabira"
    re.compile(rf"(?:open|launch|start|go to|switch to|use)(?: up)? {_SP}(?:{_AND} | )(?:(?P<play>{_SP_PLAY})|{_SP_SEARCH})(?: (?P<q>.+))?"),
    # "play kabira on spotify", "search kabira in spotify"
    re.compile(rf"(?:(?P<play>{_SP_PLAY}|{_PLAY_HEARD})|{_SP_SEARCH}) (?P<q>.+?) (?:on|in|using|with|from|inside) {_SP}"),
    # "search spotify for kabira", "search on spotify kabira", "look on spotify for kabira"
    re.compile(rf"(?P<play>(?!))?(?:search|look|find)(?: on| in)? {_SP}(?: for)? (?P<q>.+)"),
    # "search with spotify", "searching something in spotify": which song is asked next
    re.compile(rf"(?P<play>(?!))?(?:search|searching|look)(?: for)?(?: (?:a |the |some )?(?:songs?|something|music))? "
               rf"(?:with|in|on|using|inside|through) {_SP}(?P<q>(?!))?"),
    # "spotify play kabira", "on spotify search for kabira"
    re.compile(rf"(?:on |in )?{_SP},? (?:(?P<play>{_SP_PLAY})|{_SP_SEARCH})(?: (?P<q>.+))?"),
    # "play the song kabira": music with no app named means Spotify
    re.compile(r"(?P<play>play|put on) (?P<q>(?:the |a )?song,? (?:called |named |name )?.+)"),
    # "search kabira on spotify and play the first song": the search itself plays
    re.compile(rf"{_SP_SEARCH} (?P<q>.+?) (?:on|in|using|with|from|inside) {_SP}{_AND} (?:then )?"
               r"(?P<play>(?:play|start|put on)(?: (?:it|that|this|that song|this song|the song|that one|the first(?: one| song| "
               r"result| track)?|the top (?:one|result|song)|one song|a song))?)"),
    # "search the song kabira", "search for kabira song": a song with no app named is looked for on Spotify
    re.compile(r"(?P<play>(?!))?(?:search|look up|find)(?: for)? (?:the |a )?song,? (?:called |named |name )?"
               r"(?P<q>(?!(?:about|for|of|that|which|on|in)\b)(?!.*\b(?:on|in) (?:youtube|you tube|google|amazon)\b).+)"),
    re.compile(r"(?P<play>(?!))?(?:search|look up|find)(?: for)? (?P<q>(?!(?:a|the|some|any|my|this|that|new|next)\b)"
               r"[\w' ]{2,60}?) song"),
]
# "play it from the beginning": the song that is on, started over. Not a song, and no tool does it, so the AI answers.
_START_OVER = re.compile(r"(?:(?:play|start|put|restart|begin|replay) )?(?:(?:it|this|that|the (?:song|track|music|video)|this (?:song|one)|"
                         r"that (?:song|one)|the (?:same|whole) (?:song|thing)|one|song)(?: again)? )?(?:all over again|over(?: again)?|"
                         r"(?:again )?from (?:the )?(?:very )?(?:beginning|start|top|starting|first))(?: again)?", re.I)
_ON_SPOTIFY = re.compile(rf"\s+(?:on|in|inside|from) {_SP}$", re.I)


def _spotify(s: str, t: str) -> list[Step] | None:
    """Searching and playing inside the Spotify app, never on Google."""
    if _START_OVER.fullmatch(_ON_SPOTIFY.sub("", s)):
        return None
    for pat in _SPOTIFY:
        m = pat.fullmatch(s)
        if not m:
            continue
        q = _span(m, t, "q") if m.group("q") else ""
        play = bool(m.group("play"))
        parts = re.split(rf"{_AND}\s+", q, flags=re.I)
        if len(parts) > 1 and _PLAY_IT.fullmatch(_ON_SPOTIFY.sub("", parts[-1])):
            q, play = q[:q.lower().rfind(parts[-1].lower())], True
            q = re.sub(rf"{_AND}\s*$", "", q, flags=re.I).strip(" ,")
        q = _ON_SPOTIFY.sub("", q).strip(" ,")
        if play and re.match(r"(?:next|previous|last)\b", q, re.I):
            return None  # "play the next song": the media rules
        if pat is _SPOTIFY[5] and re.search(r"\b(?:on|in|from) (?:youtube|you tube|apple|amazon|gaana|jio)", s):
            return None
        return [("spotify_play" if play else "spotify_search", {"query": re.sub(r"^by (?=\w)", "", spotify.clean_query(q))})]
    return None


# "play ..." that is not a song: a video, a game, or a place named.
_NOT_A_SONG = re.compile(r"\b(?:videos?|movies?|films?|trailers?|episodes?|series|games?|match|highlights|news|podcasts?|"
                         r"tutorials?|cricket|chess|cards|quiz|with me|netflix|youtube|you tube|hotstar|prime|chrome|"
                         r"next|previous|last|again|from (?:the|my)|playlist|recordings?)\b", re.I)
# "it", "that one by ...": something said before, not a title.
_THAT_THING = re.compile(r"(?:(?:it|this|that|these|those|them|one)\b|(?:the|this|that) (?:one|song|same)\b)", re.I)


def _is_singer(said: str, by: bool) -> bool:
    """A singer we know, or, after "by", two or three words that can be someone's name ("Hussan by Anuv Jen")."""
    if names.is_artist(said):
        return True
    words = said.split()
    return by and 2 <= len(words) <= 3 and all(len(w) > 1 and names.name_like(w) for w in words)


def play_query(text: str) -> str | None:
    """What to play for "play Kesariya" or "play Hass Hass by Diljit Dosanjh" with no app named, when the
    song or the singer is one we know (or the sentence says "by"); None when it may not be music."""
    q = " ".join(text.split()).strip(" ,.!?")
    if not q or len(q) > 120 or len(q.split()) > 9 or _NOT_A_SONG.search(q) or q.lower() in PRONOUNS or _HAS_JOIN.search(q) \
            or _THAT_THING.match(q) or _START_OVER.fullmatch(q):
        return None
    q = names.correct(q, slot="music")
    if names.is_music(q):
        return q
    m = re.fullmatch(r"(?:(?:some|the|a few) )?(?P<a>.+?)(?:['’]s)? (?:songs?|music|gaane|gane)", q, re.I) \
        or re.fullmatch(r"(?:(?:some|the|any|a) )?(?:songs?|music|something|anything) (?P<p>by|of|from) (?P<a>.+)", q, re.I)
    if m and _is_singer(m.group("a"), (m.groupdict().get("p") or "").lower() == "by"):
        return m.group("a")
    m = re.fullmatch(r"(?:the )?(?P<s>.+?)(?: song)? (?P<p>by) (?P<a>.+)", q, re.I)         or re.fullmatch(r"(?:the )?(?P<s>.+?)(?: song)? (?P<p>from|of) (?P<a>.+)", q, re.I)
    if m and _is_singer(m.group("a"), m.group("p").lower() == "by"):
        return f"{m.group('s')} by {m.group('a')}"
    return None


# Browsers as people name them (tools/browser.py browser_name gives the name each goes by: "google chrome" -> "chrome").
BROWSER_WORDS = r"(?:google chrome|chrome|microsoft edge|ms edge|edge|brave|firefox|mozilla firefox|mozilla|opera)"
# "the web", "online": where to search, never words to search for.
_WEB = r"(?:the web|web|the internet|internet|the browser|browser|my browser|web browser)"
# "search X in chrome", "search X on the web", "search X online", "search X on google chrome"
_WEB_TAIL = re.compile(rf"\s+(?:(?:on|in|using|with|from|through|over|inside) (?:the )?(?:(?P<b>{BROWSER_WORDS})(?: browser)?|{_WEB})"
                       r"|online)$", re.I)
# "search the web for X", "search online for X", "search in chrome for X", "search on the internet for X"
_WEB_LEAD = re.compile(rf"(?:search|google|look up|lookup|find|look)(?: for)?(?: (?:on|in|using|with|through|inside))? "
                       rf"(?:the )?(?:(?P<b>{BROWSER_WORDS})(?: browser)?|{_WEB}|online) for (?P<q>.+)", re.I)
# "do a google search for X", "do a quick search on X", "run a web search for X"
_DO_SEARCH = re.compile(rf"(?:do|run|make|perform) (?:a |an )?(?:quick )?(?:(?P<k>{ENGINE_LEAD}|web|internet|online) )?"
                        r"search(?: for| on| about)? (?P<q>.+)", re.I)
# A query that asks something keeps its last words: "how to clear the cache in chrome" is about Chrome.
_ASKS_ABOUT = re.compile(r"(?:how|what|why|where|which|when|who|whose|is|are|can|does|do|best way)\b", re.I)


def _web_words(s: str, t: str) -> tuple[str, str, str]:
    """A search without the words that only say where to search: "search the web for X" -> "search for X",
    "search X in brave" -> "search X". Returns the sentence (lowercase and as said) and the browser named, if any."""
    m = _WEB_LEAD.fullmatch(s)
    if m:
        q = t[m.start("q"):m.end("q")]
        return f"search for {q}".lower(), f"search for {q}", browser.browser_name(m.group("b") or "")
    m = _WEB_TAIL.search(s)
    if m and m.start() > 0:
        head = re.sub(r"^(?:search|google|look up|lookup|find|look for)(?: for| up)? ", "", s[:m.start()])
        if not _ASKS_ABOUT.match(head):
            return s[:m.start()], t[:m.start()], browser.browser_name(m.group("b") or "")
    return s, t, ""


# "... in incognito", "in a private window", "inprivate": a private window of the browser.
_PRIVATE_TAIL = re.compile(r",?\s+(?:(?:in|on|using|with) )?(?:an? |the )?(?:new )?(?:incognito|inprivate|private)"
                           r"(?: mode| window| tab| browsing| browser)?$", re.I)
# The tools that open a page, which take a browser.
WEB_TOOLS = ("web_search", "open_website", "youtube_play")


def in_browser(steps: list[Step] | None, key: str, private: bool = False) -> list[Step] | None:
    """The steps opened in the browser named (and privately): only when every step opens a page."""
    if not steps or not (key or private):
        return steps
    if not all(n in WEB_TOOLS for n, _ in steps) or (private and any(n == "youtube_play" for n, _ in steps)):
        return None  # "open notepad in chrome": not a page
    extra = {**({"browser": key} if key else {}), **({"private": True} if private else {})}
    return [(n, {**a, **extra}) for n, a in steps]


def _search(s: str, t: str) -> list[Step] | None:
    """Web and YouTube searches, in the many ways people ask for them; in the browser named, if one is."""
    # "search Claude for my old chats" is about Claude, not a Google search.
    if re.match(r"(?:search|look up|look through|find)(?: in| on| through)? claude\b", s):
        return None
    named, private = "", False
    if re.match(r"(?:search|google|look|lookup|find|do|run|make|perform|web|internet|online)\b", s):
        m = _PRIVATE_TAIL.search(s)
        if m and m.start() > 0:
            s, t, private = s[:m.start()], t[:m.start()], True
        s, t, named = _web_words(s, t)
    return in_browser(_search_steps(s, t), named, private)


def _search_steps(s: str, t: str) -> list[Step] | None:
    def step(m: re.Match, engine: str | None = None) -> list[Step] | None:
        q = re.sub(r"^any (?=\w+)", "", _span(m, t, "q"), flags=re.I)  # "any podcast": a podcast
        if not q or q.lower() in PRONOUNS:
            return None
        engine = engine or _engine(m.group("e"))
        played = _PLAY_ONE.fullmatch(q) if engine == "youtube" else None
        if played:
            # "open youtube, search Diljit Dosanjh, play one song": the first video plays.
            return [("youtube_play", {"query": played.group("q").strip(" ,.")})]
        return [("web_search", {"query": q, "engine": engine})]

    def play_on_youtube(m: re.Match) -> list[Step] | None:
        q = _span(m, t, "q")
        if not q or q.lower() in PRONOUNS:
            return None
        # "play search results for X on youtube": still a search.
        if re.match(r"(?:the )?(?:search(?: results)?|results)(?: for| of)? ", q, re.I):
            return [("web_search", {"query": re.sub(r"^(?:the )?(?:search(?: results)?|results)(?: for| of)? ", "", q, flags=re.I),
                                    "engine": "youtube"})]
        return [("youtube_play", {"query": q})]

    # "open youtube and search for X", "go to amazon, then search X",
    # "search youtube and in this youtube search X" (1 Dec 2026, a real request)
    m = re.fullmatch(rf"(?:open |go to |launch |search |search on |search in )?(?:the )?{ENGINE_LEAD}(?: app| website| site)?{_AND} "
                     rf"(?:(?:then )?(?:in|on) (?:this|that|the) (?:{_ENGINE_ALT})(?: app| website| site)?,? )?"
                     r"(?:search|look up|look for|find|type)(?: for| up)? (?P<q>.+?)(?: (?:there|in there|on there|in it|on it))?", s)
    if m:
        return step(m)
    # "open youtube and play X", "youtube, put on X": the first real video plays (tools/browser.py youtube_play)
    m = re.fullmatch(rf"(?:open |go to |launch )?{_YT}{_AND} (?:play|put on|watch|show me)(?: me)? (?P<q>.+)", s)
    if m:
        return play_on_youtube(m)
    # "search X on youtube", "look up X on wikipedia"
    m = re.fullmatch(rf"(?:search|look up|look for|lookup|find)(?: for| up)? (?P<q>.+?) "
                     rf"(?:on|in|using|with|inside) (?:the )?{ENGINE}(?: app| website| site)?", s)
    if m:
        return step(m)
    # "play kabira on youtube music": the first video, on YouTube Music
    m = re.fullmatch(r"(?:play|put on|listen to)(?: me)? (?P<q>.+?) (?:on|in|from) (?:the )?(?:youtube music|you tube music|"
                     r"yt music)(?: app| website| site)?", s)
    if m and _span(m, t, "q").lower() not in PRONOUNS:
        return [("youtube_play", {"query": _span(m, t, "q"), "music": True})]
    # "play X on youtube", "put on X on youtube": plays (searching only when the user says search)
    m = re.fullmatch(rf"(?:play|put on|watch|show me|{_PLAY_HEARD})(?: me)? (?P<q>.+?) (?:on|in|from) {_YT}", s)
    if m:
        return play_on_youtube(m)
    # "search youtube for X", "youtube for X", "google for X", "search on github for X"
    m = re.fullmatch(rf"(?:(?:search|look up|find)(?: on| in)? )?(?:the )?{ENGINE_LEAD}(?: search)? for (?P<q>.+)", s)
    if m:
        return step(m)
    # "youtube search X", "on youtube search for X"
    m = re.fullmatch(rf"(?:search )?(?:on )?{ENGINE_LEAD} search(?: for)? (?P<q>.+)", s)
    if m:
        return step(m)
    # "web search X", "internet search for X", "do a google search for X"
    m = re.fullmatch(r"(?:web|internet|online) search(?: for| on| about)? (?P<q>.+)", s)
    if m:
        return step(m, "google")
    m = _DO_SEARCH.fullmatch(s)
    if m:
        k = m.group("k") or "google"
        return step(m, "google" if k in ("web", "internet", "online") else _engine(k))
    # "search youtube X"
    m = re.fullmatch(rf"search (?:on |in )?{ENGINE_LEAD} (?P<q>(?!(?:and|then|for)\b).+)", s)
    if m:
        return step(m)
    # "search youtube", "search on flipkart": nothing to search for yet, so the site opens.
    m = re.fullmatch(rf"(?:search|look) (?:on |in )?(?:the )?{ENGINE_LEAD}(?: app| website| site)?", s)
    if m:
        site = _engine(m.group("e"))
        return [("open_website", {"site": "google" if site == "google" else site})]
    # "youtube diljit dosanjh". Not YouTube's own products ("youtube music" is a place, not a search),
    # and not Hindi commands: "youtube kholo" (open YouTube) or "youtube pe gaana lagao" (play a song).
    m = re.fullmatch(r"(?:youtube|you tube) (?P<q>(?!(?:and|then|for|search|app|website|site|music|studio|shorts|"
                     r"kids|tv)\b).+)", s)
    if m:
        q = m.group("q")
        if re.fullmatch(r"(?:ko |zara |jaldi )?(?:kholo|khol do|chalao|chala do|lagao|laga do|start karo|open karo)", q):
            return [("open_website", {"site": "youtube"})]
        if re.search(rf"(?:^|\s){_HINDI_VERB}$", q):
            return None
        return step(m, "youtube")
    # "google maps cafes near me"
    m = re.fullmatch(r"google maps (?P<q>(?!(?:and|then|for|app|website|site)\b).+)", s)
    if m:
        return step(m, "maps")
    # "search rahul on whatsapp", "search bluetooth in settings": inside that app, never Google.
    m = re.fullmatch(r"(?:search|look up|look for|lookup|find)(?: for| up)? (?P<q>.+)", s)
    if m:
        where = _search_target(m.group("q"), _span(m, t, "q"))
        if where is not None:
            return where[1] if where[1] else None
    # "search in whatsapp for rahul", "look in the file explorer app for resume": inside that app, never Google.
    # Browsers and sites are read above (_WEB_LEAD, the ENGINE_LEAD rules); a place that is no app falls through.
    m = re.fullmatch(r"(?:search|look|find)(?: for)? (?:in|on|inside) (?:the |my )?(?P<x>.+?) for (?P<q>.+)", s)
    if m and not re.fullmatch(rf"{BROWSER_WORDS}(?: browser)?", m.group("x")):
        where = _search_target(f"{m.group('q')} in {m.group('x')}", f"{_span(m, t, 'q')} in {_span(m, t, 'x')}")
        if where is not None:
            return where[1] if where[1] else None
    # "search in whatsapp": the app opens, and the next "search X" searches there (context.redirect)
    m = re.fullmatch(r"(?:search|look) (?:in|on|inside) (?:the |my )?(?P<x>.+?)(?: app)?", s)
    if m and _is_exact_app(m.group("x")) and not re.fullmatch(rf"{BROWSER_WORDS}(?: browser)?", m.group("x")):
        return [("open_app", {"name": _span(m, t, "x")})]
    # "google X", "look up X", "search for X"
    m = re.fullmatch(r"(?:google|look up|lookup|search for|search up|search) (?P<q>.+)", s)
    if m:
        # "google chrome" or "google drive" names a thing to open, not a search.
        if s.startswith("google ") and (m.group("q") in browser.SITES or m.group("q") in ("chrome", "it")):
            return None
        return step(m, "google")
    return None


_OPEN_VERB = r"(?:open|launch|start|load|go to|visit|show me|pull up|bring up|navigate to)(?: up)?"
# ", in brave", "on google chrome", "using the edge browser"
_BROWSER_NAMED = (rf",?\s+(?:in|on|using|with|inside|through) (?:the |my |a |an )?(?:new )?(?P<b>{BROWSER_WORDS})"
                  r"(?: browser)?(?: window| tab)?")
_IN_A_BROWSER = re.compile(_BROWSER_NAMED + "$", re.I)
_INCOGNITO = r"(?:an? |the )?(?:new )?(?:incognito|inprivate|private)(?: mode| window| tab| browsing)?"


def site_name(name: str) -> bool:
    """A site we can open by name or address: "youtube", "whatsapp", "flipkart.com"."""
    n = name.lower().strip()
    return n in browser.SITES or bool(_DOMAIN.fullmatch(n)) or browser.engine_key(n) is not None


def _browser_open(s: str, t: str) -> list[Step] | None:
    """A page opened (or a video played) in the browser named, or in a private window: "open youtube in brave",
    "open whatsapp in chrome" (the site, not the app), "open chrome in incognito", "open an incognito window".
    Searches name their browser in _search, where a question about a browser keeps its words."""
    if not re.match(rf"(?:{_OPEN_VERB}|play|watch|put on)\b", s):
        return None
    m = re.fullmatch(rf"{_OPEN_VERB} {_INCOGNITO}(?: (?:in|on|using|of) (?:the )?(?P<b>{BROWSER_WORDS})(?: browser)?)?", s)
    if m:
        return [("open_website", {"site": "", **({"browser": browser.browser_name(m.group("b"))} if m.group("b") else {}),
                                  "private": True})]
    # "open youtube on chrome and play kesariya": the browser said in the middle
    m = re.fullmatch(rf"(?P<head>{_OPEN_VERB} (?:the )?\S.*?)(?P<named>{_BROWSER_NAMED})(?P<tail>{_AND} .+)", s)
    if m:
        return in_browser(_seq(t[:m.start("named")] + t[m.end("named"):]), browser.browser_name(m.group("b")), False)
    rest, key, private = s, "", False
    for _ in range(3):
        m = _PRIVATE_TAIL.search(rest)
        if m and m.start() > 0:
            rest, private = rest[:m.start()], True
            continue
        m = _IN_A_BROWSER.search(rest)
        if m and m.start() > 0 and not key:
            rest, key = rest[:m.start()], browser.browser_name(m.group("b"))
            continue
        break
    if private:
        m = re.fullmatch(rf"{_OPEN_VERB} (?:the |my )?(?P<b>{BROWSER_WORDS})(?: browser)?", rest)
        if m:  # "open chrome in incognito", "open edge inprivate"
            return [("open_website", {"site": "", "browser": key or browser.browser_name(m.group("b")), "private": True})]
    if not (key or private) or rest == s:
        return None
    m = re.fullmatch(rf"{_OPEN_VERB} (?:the |my )?(?P<x>.+?)(?: website| site| web ?site| page)?", rest)
    if m:
        if not site_name(m.group("x")):
            return None  # "open notepad in chrome": not a page
        return in_browser([("open_website", {"site": _span(m, t, "x")})], key, private)
    return in_browser(_one(t[:len(rest)]), key, private)  # "play kesariya on youtube in brave"


_ON_TARGET = re.compile(r"(?<= )(?:on|in|inside|using|with|within|from) (?:the |my )?")


def _search_target(q: str, said: str = "") -> tuple[str, list[Step] | None] | None:
    """For "search X on Y": the app or site Y named at the end, with the steps that search there; None when the last
    words name no app or site ("best pizza in pune"). The steps are None when the place is known but searching it is
    for an AI (a site with no search link). said: q as the user said it (its casing goes into the steps)."""
    said = said or q
    for m in reversed(list(_ON_TARGET.finditer(q))):
        what = said[:m.start()].strip(" ,")
        where = re.sub(r" (?:app|application|website|site|web ?site)$", "", q[m.end():].strip(" ,."))
        if not what or not where or len(where.split()) > 4:
            continue
        if re.fullmatch(rf"{BROWSER_WORDS}(?: browser)?", where):
            continue  # "how to clear the cache in chrome": about the browser, a web search
        if _is_exact_app(where) or appsearch.kind(where) not in ("app", "site"):
            if what.lower() in PRONOUNS:
                return where, None
            return where, [("app_search", {"app": where, "query": what})]  # tools/appsearch.py
        if where in browser.SITES or _DOMAIN.fullmatch(where):
            return where, None  # a site we know, with no search of its own: not Google
    return None


# --- calendar ---------------------------------------------------------------------------------
# "to my calendar" anywhere in the sentence says where, not what: it is dropped before the title is read.
_CAL_PHRASE = re.compile(r"\s+(?:to|on|in|into) (?:my |the )?(?:calendar|schedule|agenda)\b", re.I)
# How an event is introduced, and whether a date must be said too. "I have ..." is about the user's
# life, so it only becomes an event with a clear day and time.
_EVENT_INTRO = [
    (re.compile(r"(?:add|put|schedule|create|set up)(?: (?:an?|the|my))?(?: (?:event|entry))?"
                r"(?: (?:for|called|named|about))? ", re.I), False),
    (re.compile(r"remind me (?:about|of) ", re.I), False),
    (re.compile(r"(?:i (?:have|have got|got)|i[’']ve got|ive got|i[’']m having|there[’']s|there is) ", re.I), True),
]
# A sentence with no introduction ("dentist on Friday at 4") must not start like a command, be about
# someone, or be ordinary conversation ("see you tomorrow at 4", "let's meet tomorrow at 4").
_NOT_A_TITLE = re.compile(r"(?:i|i[’']m|im|i[’']ll|we|you|he|she|it|they|this|that|there|what|how|"
                          r"see you|let[’']?s|meet me|talk to you|catch you)\b", re.I)
# Words that remove, move or negate an event: "cancel my meeting tomorrow at 4" must never add one.
# Kept apart from _COMMAND_START, which other rules share. The AI handles these (delete_event asks first).
_EVENT_CHANGE = re.compile(r"(?:cancel|delete|remove|clear|drop|move|reschedule|postpone|push|shift|bring forward|"
                           r"change|update|don[’']?t|do not|not|no|never)\b", re.I)
_OTHER_THING = re.compile(r"\b(?:to-?dos?|to-?do list|notes?|timers?|alarms?|reminders?)\b", re.I)
# An alarm is not an event: "wake me up tomorrow at 6" goes to the AI, never a 6 pm calendar entry.
_WAKE_UP = re.compile(r"(?:(?:wake|get) me up|wake up|wake-up|alarm)\b", re.I)
_MORNING_WORDS = re.compile(r"\b(?:wake|waking|alarm|breakfast|sunrise)\b", re.I)
# A bare 7 to 11 on a named day reads as the morning, unless the event is an evening one...
_EVENING_WORDS = re.compile(r"\b(?:dinner|supper|date|party|movie|movies|film|cinema|drinks|show|concert|gig|club|"
                            r"pub|bar|night out|play|theatre|theater)\b", re.I)
# ...and is only kept as the morning when the event is clearly a daytime one; otherwise the AI asks.
_DAYTIME_WORDS = re.compile(r"\b(?:meeting|meet|standup|stand-up|stand up|call|sync|doctor|doctor[’']s|dentist|"
                            r"appointment|class|lecture|interview|breakfast|brunch|gym|yoga|run|jog|work|office|school|"
                            r"college|exam|test|flight|train|bus|review|demo|presentation|check-?up|session|workshop|"
                            r"conference|webinar|lunch|coffee|haircut|standup)\b", re.I)
# An event noun: "add/put/schedule X at N" with no day only becomes an event when X is one.
_EVENT_NOUN = re.compile(r"\b(?:meeting|call|appointment|event|lunch|dinner|breakfast|brunch|class|lecture|interview|"
                         r"session|sync|standup|stand-up|party|review|demo|presentation|dentist|doctor|doctor[’']s|"
                         r"check-?up|webinar|workshop|conference|catch-?up|date|movie|match|exam|flight|haircut|gym|"
                         r"yoga|training|seminar|ceremony|wedding|birthday|reservation)\b", re.I)
# "put the laptop to sleep at 11", "create a folder at 5", "put on some music": a command, not an event.
_COMMAND_TARGET = re.compile(r"^on\b|\b(?:laptop|computer|pc|desktop|shutdown|shut down|restart|reboot|sleep|"
                             r"hibernate|folder|file|files|music|song|songs|playlist|volume|brightness|kettle|lights?|"
                             r"fan|ac|screen|wifi|wi-fi|bluetooth)\b", re.I)
# "Rahul to the meeting": someone or something added to an existing event, not a new one.
_ADD_TO_EXISTING = re.compile(r"\b(?:to|into|onto) (?:the|my|our|this|that) \w+", re.I)
# A title that still carries a day or a time, or ends on a joining word, holds two things: the AI sorts it out.
_TITLE_HAS_WHEN = re.compile(
    r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|january|february|march|april|june|july|"
    r"august|september|october|november|december|today|tonight|tomorrow)\b|"
    r"\d+(?::\d\d)?\s*(?:a\.?m|p\.?m)\b|\bat \d", re.I)
_TITLE_DANGLING = re.compile(r"\b(?:and|or|then|on|at|about|is|are|in|the|to|with|of|for|a|an|by|from)$", re.I)


def _event(t: str) -> list[Step] | None:
    """ "dentist on Friday at 4", "add a meeting with Rahul tomorrow at 10:30 am" -> add_event.
    None unless the day and time are clear."""
    on_calendar = bool(_CAL_PHRASE.search(t))
    body = _CAL_PHRASE.sub("", t).strip()
    needs_date = True  # no introduction: only "<what> <day> <time>"
    verb_intro = False
    for i, (intro, date_needed) in enumerate(_EVENT_INTRO):
        m = intro.match(body)
        if m:
            body, needs_date, verb_intro = body[m.end():], date_needed, i == 0
            break
    else:
        if _COMMAND_START.match(body) or _NOT_A_TITLE.match(body) or QUESTION.match(body) \
                or _EVENT_CHANGE.match(body):
            return None
    found = dateparse.parse_tail_ex(body)
    if found is None:
        return None
    start = found.start
    if needs_date and not found.has_date:
        return None
    title = re.sub(r"^(?:an?|the|my|our) ", "", found.rest.strip(" ,"), flags=re.I)
    title = re.sub(r"\s+(?:is|are)$", "", title, flags=re.I)  # "my meeting is tomorrow at 4"
    # "I have to go tomorrow at 9" is a plan, not something with a name.
    if not title or len(title.split()) > 10 or _OTHER_THING.search(title) or PEOPLE.fullmatch(title) \
            or re.match(r"(?:to|been|got|no|nothing)\b", title, re.I) or title.lower() in PRONOUNS \
            or _TITLE_HAS_WHEN.search(title) or _TITLE_DANGLING.search(title) or _WAKE_UP.match(title):
        return None
    if verb_intro:
        # "put the laptop to sleep at 11", "add Rahul to the meeting at 5": commands, not new events.
        if _COMMAND_TARGET.search(title) or _ADD_TO_EXISTING.search(title):
            return None
        # With no day said, "schedule X at 5" needs a calendar cue: "to my calendar", or X is an event.
        if not found.has_date and not on_calendar and not _EVENT_NOUN.search(title):
            return None
    if found.bare and start.hour >= 12 and _MORNING_WORDS.search(title):
        return None  # "breakfast tomorrow at 6" read as 6 pm: morning words say otherwise; the AI asks
    if found.am_guess:
        if _EVENING_WORDS.search(title):
            start = start + timedelta(hours=12)  # "dinner tomorrow at 8" is 8 pm
            # "Dinner Tuesday at 8" said on Tuesday afternoon: the morning reading had passed, so the
            # parser moved it to next week, but 8 pm tonight is still ahead. Tonight it is.
            current = dateparse.now()
            tonight = start - timedelta(days=7)
            if start.weekday() == current.weekday() and (start.date() - current.date()).days == 7 and tonight > current:
                start = tonight
        elif not _DAYTIME_WORDS.search(title):
            return None  # "plans tomorrow at 7": morning or evening? The AI asks
    return [("add_event", {"title": title[:1].upper() + title[1:], "start": start.strftime("%Y-%m-%d %H:%M")})]


_RANGE = r"(?P<r>today|tonight|tomorrow|this week|the week|for the week|next 7 days|the next 7 days)"
_CAL_NOUN = r"(?:calendar|schedule|agenda|events|appointments|meetings|plans)"
_AGENDA = [
    # "what's on my calendar today", "show me my schedule for tomorrow", "check my calendar"
    re.compile(rf"(?:what[’']?s (?:on |in )?|what is (?:on |in )?|show(?: me)? |read(?: me)? |check |tell me |list )?"
               rf"(?:my |the )?{_CAL_NOUN}(?: (?:for|on))?(?: {_RANGE})?"),
    # "what's on today", "what's coming up"
    re.compile(rf"what(?:[’']?s| is) (?:on|happening|planned)(?: (?:for|on))? {_RANGE}|what(?:[’']?s| is) coming up"
               rf"(?: (?:on|in) my calendar)?"),
    # "what do I have tomorrow", "do I have any meetings today", "anything on my calendar this week"
    re.compile(rf"(?:what (?:do i have|have i got|events do i have|meetings do i have)|(?:do i have|are there|is there|"
               rf"have i got|any)(?: any)? (?:events?|meetings?|appointments?|plans|anything))"
               rf"(?: (?:on|planned|scheduled))?(?: (?:on|in) my calendar)?(?: for)? {_RANGE}"),
]
_RANGE_NAMES = {"today": "today", "tonight": "today", "tomorrow": "tomorrow"}


def _agenda(s: str) -> list[Step] | None:
    for pat in _AGENDA:
        m = pat.fullmatch(s)
        if m:
            r = m.groupdict().get("r")
            return [("list_events", {"range": _RANGE_NAMES.get(r, "week") if r else "upcoming"})]
    return None


# --- the screen (tools/screen.py) ---------------------------------------------------------------
# "click Save", "click on the Next button in Chrome", "press the OK button", "scroll down a bit",
# "scroll to the top", "type hello in the search box", "read the screen", "what's written on the screen".
_CLICK = re.compile(r"(?:click|tap)(?: on| at)? (?P<x>.+)|(?:press|hit|push) (?:on )?(?P<b>.+? (?:button|link))"
                    r"(?P<in> (?:in|on) .+)?")
# "click a photo" is Indian English for taking one; "click here" names nothing.
_NOT_A_BUTTON = re.compile(r"(?:(?:a|an|some|my|the|our|this|that|his|her|their|your|few|a few|more|two|three|four|five|"
                           r"\d+|ek|do|teen|kuch|meri|mera|mere|uski|uska|apni|apna) )*"
                           r"(?:photos?|pictures?|pics?|selfies?|snaps?|fotos?|tasveer|tasveeren)"
                           r"(?: (?:of|with|for|ki|ka|ke) .*)?"
                           r"|(?:it|this|that|here|there|them|this one|that one|the button|a button|button|somewhere|"
                           r"anything|something|everything)"
                           # "tap the screen", "press the button on the left": where is for the AI to work out
                           r"|(?:the |this |my |whole |entire )*screen"
                           r"|.*\b(?:on|at|in|to) the (?:left|right|top|bottom|middle|centre|center|side|corner)(?: .*)?"
                           r"|(?:the )?(?:top|bottom|left|right|middle|upper|lower|top left|top right|bottom left|bottom right)"
                           r"(?: (?:one|button|corner|side|icon|link))?"
                           # "click karo ...": Hinglish the Hinglish rules didn't take
                           r"|(?:karo|kar do|kar de|kr do|kro|kariye|kijiye)(?: .*)?"
                           # "the first result": which one is on the screen is for the AI to read first
                           r"|(?:the )?(?:first|second|third|fourth|fifth|last|top|1st|2nd|3rd) (?:one|results?|links?|videos?|"
                           r"items?|options?|songs?|buttons?|tabs?)", re.I)
_SCROLL = re.compile(r"scroll(?: (?P<d>up|down|upwards|downwards))?(?P<amt> a (?:bit|little)| a lot| more| (?P<n>\w+) "
                     r"(?:pages?|times))?(?: (?:in|on) (?:the )?(?P<app>.+?))?|scroll (?:all the way )?(?:to|up to|down to) "
                     r"(?:the )?(?P<end>top|bottom|end|start)(?: of (?:the |this )?(?:page|list|window))?(?: (?:in|on) "
                     r"(?:the )?(?P<app2>.+?))?")
_FIELD_WORD = re.compile(r"\b(?:box|field|bar|input|textbox|search bar|text area)$", re.I)
_TYPE = re.compile(r"(?P<v>type|write|enter|fill in) (?P<x>.+?) (?:in|into|inside|on) (?:the |this |that )?(?P<f>.+)")
# "write a poem in notepad", "type a summary of this in notepad": a description of what to write, for the AI
# to write, never typed as it is. Quoted text is always typed as it is.
_DESCRIBED = re.compile(
    r"(?:(?:a|an|some|my|the|one|this|that|another|short|long|nice|good|quick|small|new|few|little|funny|sweet|"
    r"formal|polite|proper|simple|detailed|cute|happy|sad|\d+) )+(?:[\w'-]+ ){0,2}?"
    r"(?:poems?|letters?|e-?mails?|mails?|messages?|msgs?|notes?|summary|summaries|stor(?:y|ies)|repl(?:y|ies)|essays?|"
    r"paragraphs?|songs?|jokes?|descriptions?|captions?|tweets?|posts?|reports?|applications?|speech(?:es)?|bios?|lines?|"
    r"sentences?|points?|lists?|drafts?|wish(?:es)?|quotes?|shayari|responses?|answers?|reviews?|apolog(?:y|ies)|code|"
    r"scripts?|programs?|functions?|text|para|article|blog|thank you(?: note)?|greeting|invitation|cover letter|"
    r"resignation|complaint|request|proposal|plan)\b.*"
    r"|(?:something|anything|about) .*|something|anything|.* about .*|summary of .*|(?:kuch|koi) .*"
    # "write poem in notepad", "write birthday email": the kind of text with no "a" before it
    r"|(?:[\w'-]+ )?(?:poems?|letters?|e-?mails?|mails?|messages?|summary|stor(?:y|ies)|essays?|paragraphs?|songs?|"
    r"jokes?|captions?|tweets?|reports?|applications?|speech|bio|shayari|apology|invitation|cover letter|"
    r"replies|reply|response)(?: (?:about|for|to|on|of|saying|telling|that|which|explaining) .*)?", re.I)
# "write me a poem", "write him a message", "type ravi a reply": who it is for, then what to write.
_FOR_WHOM = re.compile(r"(?:me|him|her|them|us|you|everyone|everybody|[\w'-]+) (?P<rest>(?:a|an|some|the|my|one|"
                       r"another|short|long|nice|quick|small|few|little|funny|sweet|formal|polite|proper|\d+) .*)", re.I)
# Passwords, PINs and codes are never typed: not as words ("enter a password in the box"), and not
# into a box named for one. The person types them.
_SECRET = re.compile(r"\b(?:pass ?words?|pass ?codes?|pass ?phrases?|pins?|otps?|one[- ]time (?:password|code)s?|cvv|cvc|"
                     r"card (?:number|details)s?|(?:credit|debit) cards?|bank details|account numbers?|security codes?|"
                     r"verification codes?|2fa(?: code)?|aadhaa?r(?: number)?|pan (?:card|number)|ssn|social security)\b", re.I)
SECRET_TYPING = "I don't type passwords, PINs or codes. Please type that yourself."


_TYPE_ANY = re.compile(r"(?:(?:please|can you|could you|will you|would you|just|now) )*(?:type|enter|write|fill in|fill|"
                       r"paste|input|key in) (?P<x>.+?)(?: (?:in|into|inside|on) (?:the |this |that )?(?P<f>.+))?", re.I)


_HI_TYPE = re.compile(r"\b(?:likho|likh do|likh de|daalo|dalo|daal do|dal do|bharo|bhar do|type (?:karo|kar do|kr do))$",
                      re.I)
_HI_ABOUT = re.compile(r"\b(?:baare|bare|baarey|about|ke liye|ki wajah|email|e-mail|mail|message|msg|letter|note|poem)\b",
                       re.I)


def secret_typing(text: str) -> bool:
    """True for a request to type a password, PIN or code ("enter a password in the box", "type my OTP"):
    Atlas never does, the person types it. Writing *about* one ("write an email about my password") is fine."""
    t = " ".join(text.strip(" .!?").split())
    m = _TYPE_ANY.fullmatch(t)
    if not m:
        # Hinglish: "search box mein password likho", "OTP daal do" (not "password ke baare mein email likho")
        return bool(_HI_TYPE.search(t) and _SECRET.search(t) and not _HI_ABOUT.search(t))
    raw, field = m.group("x").strip(), m.group("f") or ""
    if field and _SECRET.search(field):
        return True
    if len(raw) >= 2 and raw[0] in "\"'“‘" and raw[-1] in "\"'”’":
        return False  # quoted words are typed as said ("type 'forgot password' in the search box")
    return not described(raw) and bool(_SECRET.search(raw))


def described(text: str) -> bool:
    """True when this says what kind of text to write ("a poem", "me an email"), not the text itself."""
    if _DESCRIBED.fullmatch(text):
        return True
    m = _FOR_WHOM.fullmatch(text)
    return bool(m and _DESCRIBED.fullmatch(m.group("rest")))
_READ_SCREEN = re.compile(
    r"read(?: out| me| aloud)?(?: (?:what(?:['’]s| is) (?:on|written on|in)))? (?:the |my |this )?"
    r"(?P<w>screen|window|whole screen|full screen|entire screen)(?: (?:out|aloud|to me|for me))?"
    r"|what(?:['’]s| is) written (?:on|in) (?:the |my |this )?(?P<w2>screen|window)"
    r"|what does (?:the |my |this )?(?P<w3>screen|window) say")


def _app_tail(text: str) -> tuple[str, str]:
    """ "save in notepad" -> ("save", "notepad"), only when the words after the last "in"/"on" are an app.
    "sign in" stays whole."""
    for m in reversed(list(re.finditer(r"(?<= )(?:in|on|inside) (?:the )?", text))):
        tail = re.sub(r" (?:app|window)$", "", text[m.end():]).strip()
        if tail and (_is_exact_app(tail) or _running(tail)):
            return text[:m.start()].strip(), tail
    return text, ""


def _screen(s: str, t: str) -> list[Step] | None:
    """Clicking, typing into a box, scrolling and reading in the window in front (or a named app)."""
    from ..tools import screen

    m = _CLICK.fullmatch(s)
    if m:
        raw = _span(m, t, "x") if m.group("x") else _span(m, t, "b") + (m.group("in") or "")
        target, app = _app_tail(raw)
        label = screen.clean_label(target)
        if not label or _NOT_A_BUTTON.fullmatch(label) or _HAS_JOIN.search(label) or len(label.split()) > 6:
            return None  # "click save and close notepad" is two commands; the splitter finds them
        return [("click", {"target": label, **({"app": app} if app else {})})]
    m = _SCROLL.fullmatch(s)
    if m:
        app = m.group("app") or m.group("app2") or ""
        if app and not (_is_exact_app(app) or _running(app)):
            return None  # "scroll down the list of songs": the AI works out what is meant
        end = m.group("end")
        if end:
            direction = "top" if end in ("top", "start") else "bottom"
        else:
            direction = "up" if (m.group("d") or "down").startswith("up") else "down"
        n = (m.group("n") or "").lower()
        if (m.group("amt") or "").strip() == "a lot":
            pages = 3
        elif n:
            pages = _num(n) or (_UNITS.index(n) if n in _UNITS else 0)
            if not pages:
                return None  # "scroll down some pages"
        else:
            pages = 1
        return [("scroll", {"direction": direction, **({"pages": min(pages, 10)} if pages > 1 else {}),
                            **({"app": app} if app else {})})]
    m = _TYPE.fullmatch(s)
    if m:
        raw = _span(m, t, "x").strip()
        quoted = len(raw) >= 2 and raw[0] in "\"'“‘" and raw[-1] in "\"'”’"
        text = raw.strip(" \"'“”")
        where, app = _app_tail(_span(m, t, "f"))
        if not text or text.lower() in PRONOUNS:
            return None
        if _SECRET.search(where) or (not quoted and _SECRET.search(text)):
            return None  # chitchat.reply says to type it yourself (secret_typing)
        if not quoted and described(text):
            return None  # what to write is described, not said: the AI writes it, then types it
        if _FIELD_WORD.search(where):
            return [("type_into", {"text": text, "field": where, **({"app": app} if app else {})})]
        if not app and (_is_exact_app(where) or _running(where)):
            return [("type_into", {"text": text, "app": where})]  # "type hello in notepad"
        return None
    m = _READ_SCREEN.fullmatch(s)
    if m:
        w = m.group("w") or m.group("w2") or m.group("w3")
        return [("read_screen", {"where": "window" if w == "window" else "screen", "limit": screen.SPOKEN_LIMIT})]
    return None


_MEDIA_OBJ = r"(?: (?:the |my |this |that )?(?:music|song|songs|video|track|playback|audio|it|spotify))?"


_SELF = r"(?:your ?self|atlas|buddy|apne aap|khud)"
_AGENT_NAMED = re.compile(r",? (?:with|using|in|via|through|from) (?:the )?(?:claude(?: code)?|antigravity|anti gravity|agy|codex)\b"
                          r"|,? (?:claude(?: code)?|antigravity|codex) (?:se|ke saath|ke sath)\b", re.I)


def _building(s: str, t: str) -> list[Step] | None:
    """Atlas building itself or a new project (agents/builder.py): "add a feature to yourself: X",
    "create a new project called X that does Y", "apne aap mein X add karo", "naya project banao X naam ka"."""
    from ..agents.builder import named_agent

    def with_agent(args: dict, text: str) -> dict:
        agent = named_agent(text) if _AGENT_NAMED.search(text) else None
        return {**args, "agent": agent} if agent else args

    m = (re.fullmatch(rf"(?:please |can you |could you )?(?:add|build|make|create|give|put) (?:a |an |the |one |this )?"
                      rf"(?:new )?(?:feature|ability|option|setting|button|command|skill|capability)s?"
                      rf"(?: to| in| into| for| inside)? {_SELF}[:,]?\s*(?:that |which |to |where |so that )?(?P<x>.+)", s)
         or re.fullmatch(rf"(?:please )?(?:add|build) (?:to|into|in) {_SELF}[:,]?\s*(?P<x>.+)", s)
         or re.fullmatch(rf"(?:please )?(?:upgrade|update|improve) {_SELF} (?:so that|so|to|with)[:,]?\s*(?P<x>.+)", s)
         or re.fullmatch(rf"{_SELF} (?:mein|me|main) (?P<x>.+?) (?:wala |ka )?(?:feature |option |button )?"
                         rf"(?:add|daal|dal|bana|jod)(?:o|do|dena|na|iye)?(?: karo| kar do| kardo| kariye| kar dena| kar)?"
                         rf"(?: na| please| yaar)?", s))
    if m:
        x = _AGENT_NAMED.sub("", _span(m, t, "x")).strip(" .,:")
        if x:
            return [("build_feature", with_agent({"request": x}, s))]
    m = (re.fullmatch(r"(?:please |can you |could you )?(?:create|make|start|build|set ?up|begin) (?:me )?(?:a )?(?:new )?"
                      r"project (?:called|named|name) (?P<name>.+?)(?:,? (?:that|which|to|for|jo|where) (?P<what>.+))?", s)
         or re.fullmatch(r"(?:ek )?naya project (?:banao|bana do|shuru karo) (?P<name>.+?) (?:naam ka|naam se|name ka)"
                         r"(?:,? jo (?P<what>.+))?", s))
    if m:
        name = _AGENT_NAMED.sub("", _span(m, t, "name")).strip(" .,:\"'")
        what = _AGENT_NAMED.sub("", _span(m, t, "what")).strip(" .,:") if m.group("what") else ""
        if name:
            return [("new_project", with_agent({"name": name, "what": what}, s))]
    return None


# Kinds of music, said with no song: Spotify plays them. Languages and moods need the word "songs" or "music"
# ("play hindi" is not a kind of music); genres don't ("play lofi").
_GENRE = (r"lo-?fi|lo fi|jazz|classical|rock|pop|hip hop|hip-hop|rap|edm|ghazals?|bhajans?|qawwali|sufi|instrumental|"
          r"k-?pop|blues|metal|reggae|techno|carnatic|chill(?:hop)?|lofi beats")
_MOOD = (r"hindi|english|punjabi|tamil|telugu|marathi|gujarati|bhojpuri|haryanvi|bengali|old|new|old hindi|happy|sad|"
         r"romantic|party|dance|trending|relaxing|sleep|study|workout|gym|focus|piano|acoustic|indie|retro|90s|80s|"
         r"bollywood|devotional|latest|love|motivational|country|house|christmas|calm|peaceful|soft|slow|upbeat|"
         r"wedding|road trip|morning|night")
_MUSIC_KIND = re.compile(
    r"(?:play|put on|start playing|listen to)(?: me)? (?P<q>(?:some|a|any|a few|a little) (?:music|songs?|tracks?|gaane)"
    r"|songs|(?:my |the )?(?:liked|saved|favou?rite) (?:songs?|music|tracks)"
    rf"|(?:some |a little |a bit of )?(?:{_GENRE})(?: (?:music|songs?|beats|mix|playlist|tracks?))?"
    rf"|(?:some |a few )?(?:{_MOOD})(?: (?:{_GENRE}))? (?:music|songs?|tracks?|gaane|playlist|mix))", re.I)


def _saved_names() -> dict:
    """The names the user saved in Settings > Apps and sites (spoken name -> app, site or folder)."""
    try:
        aliases = db.get_setting("aliases") or {}
    except Exception:
        return {}
    return aliases if isinstance(aliases, dict) else {}


_OPEN_SAID = re.compile(r"(?:open|launch|start|run|load|fire up|boot up|pull up|bring up)(?: up)? (?P<x>.+)")
_OPEN_SUFFIX = re.compile(r" (?:app|application|program|website|site|browser)$")


def open_alias(said: str, aliases: dict | None = None) -> list[Step] | None:
    """ "open <a name saved in Settings>": what the saved target opens, or None when the name isn't saved.

    The whole name is looked up first, leading "my"/"the" included ("my code" can be GitHub while "code" is VS Code),
    then without them. The target is then opened the way "open <target>" is: a site, a folder, a Settings page or an
    app. aliases: the names to use instead of the saved ones (Settings tests a row before it is saved)."""
    names_ = _saved_names() if aliases is None else aliases
    if not names_:
        return None
    x = " ".join(said.lower().split()).strip(" ,.!?")
    tries = [x, _OPEN_SUFFIX.sub("", x)]
    tries += [re.sub(r"^(?:the|my) ", "", n) for n in tries]
    for n in dict.fromkeys(tries):
        goal = names_.get(n)
        if not isinstance(goal, str) or not goal.strip():
            continue
        goal = " ".join(goal.lower().split())
        if goal == n:
            return None  # saved as itself: the usual rules open it
        return _one(f"open {goal}", _alias_depth=1)
    return None


def _one(t: str, _alias_depth: int = 0) -> list[Step] | None:
    s = t.lower().strip()

    # --- a name saved in Settings > Apps and sites: "open my editor". Before every other rule, so a saved
    # "my music" or "my code" means what the user saved, not the Music folder or VS Code. ---
    m = _OPEN_SAID.fullmatch(s) if not _alias_depth else None
    if m:
        found = open_alias(m.group("x"))
        if found:
            return found

    found = _building(s, t)
    if found:
        return found

    # --- names Atlas mishears: "my name is Shashwat", "remember the name Dhvani", "it's spelled V-A-R-O-O-N" ---
    m = re.fullmatch(r"(?:my|the) name(?:['’]s| is) (?P<n>.+)", s) or re.fullmatch(r"remember (?:the|this) name[,:]? (?P<n>.+)", s)
    if m:
        name = _a_name(_span(m, t, "n"))
        # "The name is weird" is about a name; it teaches one only when it is plainly a name, or spelled out.
        if name and s.startswith("the ") and not names.known_name(name) and not _LETTERS.fullmatch(m.group("n").strip(" ,.!?\"'")):
            name = None
        if name:
            return [("add_name", {"name": name, "mine": True} if s.startswith("my ") else {"name": name})]
        if s.startswith(("my ", "the ")):
            return None
    m = re.fullmatch(r"(?:it['’]?s|it is|that['’]?s|that is|the name is|the spelling is|spelling is)?\s*(?:spelled|spelt|"
                     r"spelling is|spelling)(?: as| like)?[,:]? (?P<n>[a-z](?:[-.\s]+(?:double )?[a-z])+)", s)
    if m:
        return [("add_name", {"name": hinglish.spelled(m.group("n"))})]

    # --- memory ---
    m = re.fullmatch(r"remember(?: that)? (.+)", s)
    if m:
        fact = m.group(1)
        # "remember when we went to Goa", "remember me", "remember that I want to ...": not a fact to keep.
        if NOT_A_FACT.match(fact) or fact in PRONOUNS or PEOPLE.fullmatch(fact):
            return None
        return [("remember", {"fact": t[m.start(1):m.end(1)]})]
    m = re.fullmatch(r"forget(?: that| about| what i said about)? (.+)", s)
    if m:
        about = m.group(1)
        # Only a clean name of something saved: "forget my editor". Not "forget all of it" (that would wipe
        # every fact with "all" in it), "forget it, I hate myself", "forget her" or "forget life".
        if about.split()[0] in PRONOUNS or re.search(r"[,;]|\b(?:i|and|but)\b", about) \
                or PEOPLE_ANY.search(about) or NOT_A_MEMORY.match(about):
            return None
        return [("forget", {"about": about})]

    # --- notes, to-dos, timers ---
    m = re.fullmatch(r"(?:take a |make a |add a |save a )?note(?: that| down)?[:,]? (.+)", s)
    if m:
        return [("add_note", {"text": t[m.start(1):m.end(1)]})]
    m = re.fullmatch(r"add (?:a )?to-?do(?: item)?[:,]? (.+)|add (.+) to (?:my |the )?to-?do(?: list)?", s)
    if m:
        g = 1 if m.group(1) else 2
        return [("add_todo", {"text": t[m.start(g):m.end(g)]})]
    m = re.fullmatch(r"(?:set a |start a |set |start )?timer (?:for )?(.+)|(?:set|start) a (.+) timer", s)
    if m:
        d = _duration(m.group(1) or m.group(2))
        if d:
            return [("set_timer", {"duration": d, "label": "Timer"})]
    m = re.fullmatch(r"remind me in (.+?) to (.+)", s)
    if m:
        d = _duration(m.group(1))
        if d:
            return [("set_timer", {"duration": d, "label": t[m.start(2):m.end(2)]})]
    m = re.fullmatch(r"remind me to (.+?) in (.+)", s)
    if m:
        d = _duration(m.group(2))
        if d:
            return [("set_timer", {"duration": d, "label": t[m.start(1):m.end(1)]})]

    # --- looking things up: web answers ("aaj ka mausam", "who won the match") and "summarize this PDF".
    # Before the calendar, so "weather tomorrow at 5" is never an event called Weather. (router/lookup.py)
    found = lookup.steps(s, t)
    if found:
        return found

    # --- calendar: "what's on my calendar today", "dentist on Friday at 4" ---
    found = _agenda(s) or _event(t)
    if found:
        return found

    # --- browser tabs ---
    if re.fullmatch(r"(open |start )?(a )?new (chrome )?tab", s):
        return [("new_tab", {})]
    if re.fullmatch(r"close (this|the current|current|the) tab", s):
        return [("close_tabs", {"match": "current"})]

    # --- a page in the browser named: "open youtube in brave", "open chrome in incognito" ---
    found = _browser_open(s, t)
    if found:
        return found

    # --- Spotify, before web searches so it is never Googled ---
    found = _spotify(s, t)
    if found:
        return found

    # --- searches ---
    found = _search(s, t)
    if found:
        return found

    # --- the screen: "click Save", "scroll down", "type hello in the search box", "read the screen" ---
    found = _screen(s, t)
    if found:
        return found

    # --- music with no song named: "play some music", "play lofi", "play my liked songs" (Spotify) ---
    m = _MUSIC_KIND.fullmatch(s)
    if m:
        return [("spotify_play", {"query": _span(m, t, "q")})]
    # --- "play the kesariya video": YouTube ---
    m = re.fullmatch(r"(?:play|put on|watch|show me)(?: me)? (?:the |a )?(?P<q>.+?)(?: song)? videos?", s)
    if m and not re.fullmatch(r"(?:the |a |this |that |next |previous |last |another |some |any |random |new |first |second |"
                              r"third |top |1st |2nd |3rd |one )*", m.group("q") + " ") \
            and m.group("q") not in PRONOUNS and not _HAS_JOIN.search(m.group("q")):
        return [("youtube_play", {"query": _span(m, t, "q")})]

    # --- a song or singer we know, with no app named: "play Kesariya", "play Hass Hass by Diljit Dosanjh" ---
    m = re.fullmatch(r"(?:play|put on|listen to|start playing)(?: me)? (?P<q>.+)", s)
    if m:
        q = play_query(_span(m, t, "q"))
        if q:
            return [("spotify_play", {"query": q})]

    # --- Atlas's own code: "open Claude, look at your code and find what we can do better" ---
    # After notes, to-dos, timers and search, so "note that your code ..." stays a note.
    if re.search(r"\b(?:your|ur) (?:own )?(?:code|source code|codebase|repo)\b|\b(?:improve|upgrade|update|change|modify|fix) "
                 r"(?:your ?self|yourself)\b|\b(?:atlas|buddy)'?s (?:own )?(?:code|source)\b", s):
        return [("work_on_my_code", {"request": t})]

    # --- a website said on its own: "YouTube" ---
    if s in browser.SITES and resolve_app(s) is None:
        return [("open_website", {"site": s})]
    # --- an installed app said on its own: "Spotify", "WhatsApp" (its own name, never an ordinary word) ---
    if s not in _ORDINARY_WORDS and len(s.split()) <= 3 and re.fullmatch(r"[\w .+&'-]+", s) and not QUESTION.match(s):
        app = resolve_app(s)
        if app is not None and app.get("Match", "exact") == "exact":
            return [("open_app", {"name": s})]

    # --- websites by address: "go to github.com", "visit wikipedia" ---
    m = re.fullmatch(r"(?:go|navigate|head) (?:over )?to (?:the )?(.+?)(?: website| site| page)?|visit (?:the )?(.+?)"
                     r"(?: website| site| page)?", s)
    if m:
        target = m.group(1) or m.group(2)
        # "go to youtube" means the site, unless an installed app has that name ("go to spotify"
        # brings the app forward). "go to youtube tab" is left to the switch rule below.
        if _DOMAIN.fullmatch(target) or (m.group(2) and _looks_like_site(target)) \
                or (m.group(1) and _looks_like_site(target) and resolve_app(target) is None) \
                or (s.endswith((" website", " site")) and not _HAS_JOIN.search(target)):
            return [("open_website", {"site": target})]

    # --- a Settings page: "open bluetooth settings", "settings for wifi" (tools/appsearch.py) ---
    m = _SETTINGS_SAID.fullmatch(s)
    if m:
        page = m.group("p") or m.group("p2") or m.group("p3")
        if appsearch.settings_page(page):
            return [("open_settings", {"page": _span(m, t, "p" if m.group("p") else "p2" if m.group("p2") else "p3")})]
    # --- a folder of the user's own: "open downloads", "open my documents folder" ---
    m = _FOLDER_SAID.fullmatch(s)
    if m:
        return [("open_path", {"path": _FOLDERS[(m.group("f") or m.group("f2") or m.group("f3")).lower()]})]

    # --- open / close / switch ---
    m = re.fullmatch(r"(?:open|launch|start|run|load|fire up|boot up|pull up|bring up)(?: up)? (?:the |my )?(.+?)"
                     r"(?: app| application| program| website| site| browser)?", s)
    if m and (m.group(1) in PRONOUNS or _HAS_JOIN.search(m.group(1))):
        return None
    if m:
        target = m.group(1)
        if target in ("a new tab", "new tab"):
            return [("new_tab", {})]
        if s.endswith(" website") or s.endswith(" site"):
            return [("open_website", {"site": target})]
        if _looks_like_site(target) and resolve_app(target) is None:
            return [("open_website", {"site": target})]
        # Only an app the Start menu has by name: a look-alike ("files" -> "Filee") is for a model to decide.
        if _strong_app(target) is not None:
            return [("open_app", {"name": target})]
        if _looks_like_site(target):
            return [("open_website", {"site": target})]
        return None  # unknown thing: let a model decide
    m = re.fullmatch(r"(?:close|quit|exit|kill)(?: the| my)? (.+?)(?: app| application| tab| tabs| window| website)?", s)
    if m and (m.group(1) in PRONOUNS or _HAS_JOIN.search(m.group(1)) or PEOPLE.fullmatch(m.group(1))
              or PEOPLE.fullmatch(s.split(" ", 1)[1])):
        return None
    if m:
        target = m.group(1)
        if s.endswith(" tab") or s.endswith(" tabs") or (_looks_like_site(target) and browser.bridge.connected
                                                         and resolve_app(target) is None):
            return [("close_tabs", {"match": target})]
        # Closing needs the app named exactly: "kill the pain" must not close Paint, and
        # "close the window" names no app at all.
        if target in WINDOW_WORDS or not _is_exact_app(target):
            return None
        return [("close_app", {"name": target})]
    m = re.fullmatch(r"(switch|go|change) (?:back )?to (?:the )?(.+?)(?: tab| window| app)?", s)
    if m and (m.group(2) in PRONOUNS or PEOPLE.fullmatch(m.group(2))):
        return None  # "go to my family", "switch to my wife": about people, not apps
    if m and not _HAS_JOIN.search(m.group(2)):
        target = m.group(2)
        if s.endswith(" tab") or (_looks_like_site(target) and browser.bridge.connected):
            return [("switch_tab", {"match": target})]
        # "go to work" is a sentence, not Word: plain "go to" needs the app named exactly.
        if _is_exact_app(target) if m.group(1) == "go" else _is_app(target):
            return [("focus_app", {"name": target})]
        # Not an app: only the media rules below ("go to the next song") can still match.

    # --- windows ---
    m = re.fullmatch(r"(minimi[sz]e|maximi[sz]e)(?: the)?(?: (.+?))?(?: window)?", s)
    if m and not re.match("(?:your|his|her|their|our) ", (m.group(2) or "") + " "):  # "minimise your expenses"
        verb = "minimize_window" if m.group(1).startswith("mini") else "maximize_window"
        return [(verb, {"app": m.group(2)} if m.group(2) and m.group(2) not in ("this", "it", "window") else {})]
    m = re.fullmatch(r"snap(?: the)?(?: (.+?))? (?:to the )?(left|right)", s)
    if m:
        return [("snap_window", {"side": m.group(2), **({"app": m.group(1)} if m.group(1) and m.group(1) not in ("this", "it", "window") else {})})]

    # --- sound ---
    m = re.fullmatch(r"(?:set |change |turn |put |make )?(?:the )?(?:volume|sound)(?: level)? "
                     r"(?:to |at |up to |down to )?(\w+)(?: percent| %|%)?", s) \
        or re.fullmatch(r"(?:set |put |make it )?(\w+)(?: percent| %|%) volume", s)
    if m and _num(m.group(1)) is not None:
        return [("set_volume", {"percent": _num(m.group(1))})]
    bit = r"(?: a (?:bit|little|little bit))?(?: more)?"
    if re.fullmatch(rf"(?:(?:turn|crank|bump|pump) (?:it|the volume|volume|the sound|sound|the music|music) up"
                    rf"|(?:turn|crank|bump) up (?:the )?(?:volume|sound|music)|(?:volume|sound) up"
                    rf"|(?:make it |a (?:bit|little) )?louder|(?:increase|raise) (?:the )?(?:volume|sound)"
                    rf"|up the volume){bit}", s):
        return [("change_volume", {"delta": 10})]
    if re.fullmatch(rf"(?:(?:turn) (?:it|the volume|volume|the sound|sound|the music|music) down"
                    rf"|turn down (?:the )?(?:volume|sound|music)|(?:volume|sound) down"
                    rf"|(?:make it |a (?:bit|little) )?(?:quieter|softer)"
                    rf"|(?:lower|decrease|reduce) (?:the )?(?:volume|sound)){bit}", s):
        return [("change_volume", {"delta": -10})]
    if re.fullmatch(r"mute(?: (?:the )?(?:sound|volume|audio|laptop|computer|it))?|turn off (?:the )?sound", s):
        return [("mute", {"on": True})]
    if re.fullmatch(r"unmute(?: (?:the )?(?:sound|volume|audio|laptop|computer|it))?|turn on (?:the )?sound", s):
        return [("mute", {"on": False})]

    # --- brightness ---
    m = re.fullmatch(r"(?:set |change |turn |put |make )?(?:the )?(?:screen |display )?brightness "
                     r"(?:to |at |up to |down to )?(\w+)(?: percent| %|%)?", s)
    if m and _num(m.group(1)) is not None:
        return [("set_brightness", {"percent": _num(m.group(1))})]

    dim = r"(?:the )?(?:screen |display )?brightness"
    if re.fullmatch(rf"{dim} up|(?:turn|crank) up {dim}|turn {dim} up|(?:increase|raise) {dim}|make (?:the |my )?screen brighter"
                    rf"|brighter{bit}|(?:increase|raise) {dim}{bit}", s):
        return [("change_brightness", {"delta": 15})]
    if re.fullmatch(rf"{dim} down|turn down {dim}|turn {dim} down|(?:lower|decrease|reduce|dim) {dim}|dim (?:the |my )?screen"
                    rf"|make (?:the |my )?screen dimmer|dimmer{bit}|(?:lower|decrease|reduce) {dim}{bit}", s):
        return [("change_brightness", {"delta": -15})]

    # --- media ---
    if re.fullmatch(rf"pause{_MEDIA_OBJ}", s):
        return [("media_control", {"action": "pause"})]
    if re.fullmatch(rf"(?:resume|unpause|play){_MEDIA_OBJ}|continue (?:the |my )?(?:music|song|video)", s):
        return [("media_control", {"action": "play"})]
    if re.fullmatch(r"stop (?:the |my |this )?(?:music|song|video|playback|audio)", s):
        return [("media_control", {"action": "stop"})]
    if re.fullmatch(r"(?:next|skip)(?: (?:the |this )?(?:song|track|video|one))?|skip (?:to )?(?:the )?next(?: song| track| one)?"
                    r"|(?:play |go to )?(?:the )?next (?:song|track|video|one)|skip ahead|change (?:the )?song", s):
        return [("media_control", {"action": "next"})]
    if re.fullmatch(r"(?:previous|last|go back)(?: (?:song|track))?|(?:play |go to )?(?:the )?(?:previous|last) (?:song|track|video|one)"
                    r"|(?:go )?back (?:a|one) (?:song|track)", s):
        return [("media_control", {"action": "previous"})]

    # --- system ---
    if re.fullmatch(r"lock(?: the| my)? (?:screen|computer|laptop|pc)|lock", s):
        return [("lock_screen", {})]
    if re.fullmatch(r"(take|grab) a screenshot|screenshot", s):
        return [("take_screenshot", {})]
    if re.fullmatch(r"what(?:['’]?s| is) the (?:current )?time|what time(?: is it| it is|['’]s it)|what the time is|"
                    r"tell me the time|time|what(?:['’]?s| is) (?:the date|today['’]?s date)(?: today)?|"
                    r"what date is (?:it|today)(?: today)?|what day is (?:it|today)(?: today)?|today['’]s date", s):
        return [("current_time", {})]

    return None


def _seq(t: str, depth: int = 0, seen: dict | None = None) -> list[Step] | None:
    """Steps for a whole command, splitting it at "and"/"then"/"," only where every piece is a rule.

    The whole text is tried first, so "search for salt and pepper" stays one search, and
    each split keeps the rest whole for the same reason.
    """
    seen = {} if seen is None else seen  # the same piece turns up in many splits: each is worked out once
    key = (t, depth)
    if key not in seen:
        seen[key] = _seq_of(t, depth, seen)
    return seen[key]


def _seq_of(t: str, depth: int, seen: dict) -> list[Step] | None:
    def one(piece: str) -> list[Step] | None:
        if piece not in seen:
            seen[piece] = _one(piece)
        return seen[piece]

    whole = one(t)
    joins = list(_JOIN.finditer(t))
    if len(joins) > MAX_JOINS:
        return whole
    if whole is not None and depth < 6 and len(whole) == 1 \
            and whole[0][0] in ("web_search", "spotify_search", "spotify_play", "youtube_play") and whole[0][1]["query"]:
        # A search takes everything after it as the query, so "search for cats and then close
        # chrome" would look up "cats and then close chrome". Peel a command off the end, but
        # only a clear one: "search for salt and pepper" stays one search.
        # Only joins inside the query count: in "open youtube and search for X" the "and" belongs
        # to the search command itself.
        q = whole[0][1]["query"]
        qstart = t.lower().rfind(q.lower())
        for m in reversed(joins):
            if qstart < 0 or m.start() < qstart:
                break
            left, right = t[:m.start()].strip(" ,"), t[m.end():].strip(" ,")
            played = _PLAY_IT.match(right)
            if played and played.group(0).lower() in ("play", "start", "put on") and right[played.end():].strip():
                played = None  # "start chrome" is a command of its own, not the search played
            if not left or not _AFTER_SEARCH.match(right) or (whole[0][0].startswith("spotify") and played):
                continue
            first, rest = _seq(left, depth + 1, seen), _seq(right, depth + 1, seen)
            if first is not None and rest is not None:
                return first + rest
    if whole is not None:
        return whole
    if depth >= 6:
        return None
    for m in joins:
        left, right = t[:m.start()].strip(" ,"), t[m.end():].strip(" ,")
        if not left or not right:
            continue
        first = one(left)
        if first is None:
            continue
        rest = None
        # "close chrome and notepad": a bare name after the join takes the same verb.
        verb = re.match(r"(open|launch|start|close|quit|exit|kill)\s", left, re.I)
        if verb and not _COMMAND_START.match(right):
            rest = _seq(f"{verb.group(1)} {right}", depth + 1, seen)
        if rest is None:
            rest = _seq(right, depth + 1, seen)
        opened = first[-1][1].get("name") if first[-1][0] == "open_app" else None
        if rest is None and opened and not _BROWSER_APP.search(opened):
            # "open notepad and type hello": typed there (not a description of what to write: the AI writes that)
            m = _TYPE_HERE.fullmatch(right)
            if m:
                text = m.group("x").strip()
                quoted = len(text) >= 2 and text[0] in "\"'“‘" and text[-1] in "\"'”’"
                if quoted or (not described(text) and not _SECRET.search(text)):
                    return first + [("type_into", {"text": text.strip(" \"'“”‘’"), "app": opened})]
                return None
        if rest is not None:
            # "open whatsapp and search rahul" means inside that app. Google is right only when a
            # browser was opened, or the search names the web itself.
            plain = rest[0][0] == "web_search" and rest[0][1]["engine"] == "google" and not rest[0][1].get("browser") \
                and not re.search(r"\b(?:google|web|internet|online)\b", right, re.I)
            if plain and opened and not _BROWSER_APP.search(opened):
                if opened.lower() in NO_SEARCH_BOX:
                    return None  # "open notepad and search cats": no search in Notepad, so the AI works out what is meant
                if THEN_TYPE.search(rest[0][1]["query"]):
                    return None  # "open whatsapp and search mom and type hi": a chat to open, then a message; the AI's
                return [("app_search", {"app": opened, "query": rest[0][1]["query"]})] + rest[1:]
            if plain and first[-1][0] == "open_website" and not browser.engine_key(str(first[-1][1].get("site") or "")) \
                    and not _BROWSER_APP.search(str(first[-1][1].get("site") or "")):
                return None  # "open zomato and search biryani": that site's search, not Google's; the AI does it
            return first + rest
    return None


# "search mom and type hi" in an app: a search, then words to type somewhere the search leads to (a chat), which
# typing into the search box would get wrong. "salt and type of pepper" is a query.
THEN_TYPE = re.compile(r",?(?: and| then)+ (?:type|write|enter|send)(?! of\b)(?: in| out)? \S", re.I)
# "type hello", "write hello world" said after opening an app: the words to type there.
_TYPE_HERE = re.compile(r"(?:type|write|enter)(?: in| out)? (?P<x>.+?)(?: (?:in it|there|in there|over there))?", re.I)


_BROWSER_APP = re.compile(r"\b(?:chrome|browser|edge|firefox|brave|opera|google|internet)\b", re.I)
# Apps with no search of their own: "search X" after opening one is not a search inside it.
NO_SEARCH_BOX = {"notepad", "paint", "calculator", "calc", "camera", "clock", "terminal", "cmd", "command prompt",
                 "powershell", "windows powershell", "snipping tool", "sticky notes", "task manager", "control panel"}

# First words of a command of its own, so the splitter doesn't lend them a verb.
_COMMAND_START = re.compile(
    r"(?:open|launch|start|run|load|fire|boot|pull|bring|close|quit|exit|kill|search|google|look|lookup|find|play|"
    r"put|watch|show|pause|resume|unpause|continue|stop|set|change|turn|crank|bump|make|mute|unmute|volume|sound|"
    r"brightness|louder|quieter|softer|increase|decrease|raise|lower|reduce|next|skip|previous|last|go|back|lock|"
    r"take|grab|screenshot|note|add|remind|remember|forget|minimi[sz]e|maximi[sz]e|snap|switch|visit|navigate|head|"
    r"new|write|save|youtube|you tube|what|tell|time|"
    r"click|tap|scroll)\b", re.I)  # the screen (tools/screen.py)

# Commands clear enough to split off the end of a search. Words that are also ordinary nouns in a
# query ("time", "play", "next", "go") are left out, as is a lone verb with nothing after it,
# so "search for space and time" or "search for work and play" stays one search.
_AFTER_SEARCH = re.compile(
    r"(?:(?:open|launch|close|quit|exit|kill|switch to|visit|set|turn|take|add|remind|minimi[sz]e|maximi[sz]e|"
    r"search|google|look up|play|pause|resume|stop|start|lock) \S|(?:mute|unmute|lock the screen)$)", re.I)


# "open chrome and youtube" means open YouTube (in Chrome), not two windows; "open brave and search for X" searches in
# Brave, not in Chrome after an empty Brave.
_SITE_NAMES = "|".join(sorted((re.escape(k) for k in [*browser.SITES, *browser.ENGINE_NAMES, "you tube", "git hub"]),
                              key=len, reverse=True))
_BROWSER_THEN = re.compile(
    rf"^(?:open|launch|start)(?: up)? (?:the |my )?(?P<b>{BROWSER_WORDS}|browser|web browser)(?: browser)?"
    rf"(?P<p>,? (?:in )?{_INCOGNITO})?{_AND}\s*", re.I)
_SITE_FIRST = re.compile(rf"(?:open |go to |visit )?(?:the )?(?:(?:{_SITE_NAMES})\b|{_DOMAIN.pattern})", re.I)


def _browser_then(t: str) -> list[Step] | None:
    """ "open chrome and youtube" -> YouTube; "open brave and search for X" -> the search, in Brave;
    "open chrome and whatsapp" -> WhatsApp's site, not its app, since a browser was named. None to parse it as usual
    ("open chrome and search for cats" opens Chrome, then searches; "open brave and set volume to 20")."""
    m = _BROWSER_THEN.match(t)
    if not m:
        return None
    key, private = browser.browser_name(m.group("b")), bool(m.group("p"))
    rest = t[m.end():].strip(" ,")
    site_first = bool(_SITE_FIRST.match(rest))
    if not rest or (key in ("", "chrome") and not private and not site_first):
        return None
    if not re.match(r"(?:open|launch|go to|visit|search|look up|look for|find|play|watch|put on|google)\b", rest, re.I):
        rest = "open " + rest
    steps = _seq(rest)
    if not steps:
        return None
    # A site said after a browser is the site, even when an app has its name.
    steps = [("open_website", {"site": a["name"]}) if n == "open_app" and site_name(a["name"]) else (n, a) for n, a in steps]
    if key in ("", "chrome") and not private:
        return steps
    return in_browser(steps, key, private)


_LETTERS = re.compile(r"[A-Za-z](?:[-.\s]+(?:double )?[A-Za-z])+")  # a name said letter by letter


def _a_name(said: str) -> str | None:
    """A person's name out of "my name is ...", or None when the words are ordinary ones."""
    said = said.strip(" ,.!?\"'")
    if _LETTERS.fullmatch(said):
        said = hinglish.spelled(said)
    name = names.clean_name(said)
    words = name.lower().split()
    # "mera naam kharab hai" says something about the name, it doesn't give one.
    if not words or len(words) > 3 or any(w in hinglish.NOT_NAMES or not names.name_like(w) for w in words):
        return None
    return name


def english(text: str) -> list[str] | None:
    """A Hinglish or Devanagari request as English commands, or None when it isn't clearly one."""
    if len(text) > hinglish.MAX_TEXT:
        return None
    t = _polite(clean(text))
    if not t or names_claude(t):
        return None
    return hinglish.commands(hinglish.fix_spelling(t), is_target)


# The name said after something else: "Thank you. Atlas, open Brave". Only the plain spellings of the name, after a
# full stop, a question mark or a comma, so "the atlas of the world" or "body shop" never split a sentence.
_WAKE_MID = re.compile(r"(?<=[.!?,])\s+(?:(?:hey|hi|ok|okay|hello)[,\s]+)?(?P<name>"
                       + "|".join(sorted(map(re.escape, (wakenames.ATLAS_SPELLINGS | wakenames.BUDDY_SPELLINGS)
                                         - wakenames.AMBIGUOUS), key=len, reverse=True))
                       + r")\b[,.!]?\s+(?=\S)", re.I)
# "OpenSpotify": speech to text glued the verb to the name.
_GLUED = re.compile(r"^(Open|Close|Launch|Search|Play|Start)(?=[A-Z][a-z])")


def from_wake(text: str) -> str:
    """The request from the last time the name was said, when it was said after other words: "Thank you today.
    Atlas, open Brave Browser" -> "Atlas, open Brave Browser". Unchanged otherwise."""
    found = list(_WAKE_MID.finditer(text[:MAX_TEXT]))
    if not found:
        return text
    return text[found[-1].start("name"):]


def parse(text: str) -> list[Step] | None:
    if len(text) > MAX_TEXT:
        return None
    text = _GLUED.sub(r"\1 ", from_wake(re.sub(r"[ \t]{2,}", " ", text)).strip())
    if hinglish.DEVANAGARI.search(text):
        text = hinglish.transliterate(text)
    text = hinglish.fix_spelling(text)
    # Power ("10 minute baad laptop band kar do") and routine schedules ("roz subah 9 baje work mode
    # chalao") first: their Hindi would otherwise read as closing an app or running the routine now.
    if not names_claude(text):
        from .. import routines
        from ..tools import power

        found = power.parse_request(_polite(clean(text))) or routines.parse_request(_polite(clean(text)))
        if found:
            return [found]
    said = english(text)
    if said is not None:
        out: list[Step] = []
        for command in said:
            one = _parse(command)
            if one is None:
                return None  # never half of a request
            out += one
        return _carry_browser(out)
    steps = _carry_browser(_parse(text))
    # An English rule may half-match a Hindi sentence ("google pe kuch mat dhundo"): the AI gets those.
    if steps and hinglish.sounds_hindi(_polite(clean(text))) \
            and any(name in ("web_search", "add_note", "spotify_search", "spotify_play", "add_event", "remember", "forget",
                             "youtube_play")
                    for name, _ in steps):
        return None
    return steps


def _parse(text: str) -> list[Step] | None:
    steps = _parse_one(text)
    if steps is not None:
        return steps
    # Whisper often writes one spoken request as sentences: "Open Chrome. Set volume to 20."
    # Only tried after the whole text failed, and only when every sentence is a command.
    parts = [p for p in re.split(r"(?<=[.?!])\s+", text.strip()) if clean(p)]
    if len(parts) < 2:
        return None
    out: list[Step] = []
    for p in parts:
        one = _parse_one(p)
        if one is None:
            return None
        out += one
    return out


def _parse_one(text: str) -> list[Step] | None:
    t = hinglish.fix_app_words(_polite(clean(text)), _is_exact_app)
    if not t:
        return None
    # A request addressed to Claude goes to Claude whole, even when a rule could do part of it:
    # "Claude, search for flights and compare prices" must not become a Google search.
    if names_claude(t):
        return None
    # "Remember the time we met?" asks, it doesn't give a fact to save.
    if text.rstrip().endswith("?") and re.match(r"remember\b", t, re.I):
        return None
    if QUESTION.match(t) and not _DO_SEARCH.fullmatch(t.lower()):  # "do a google search for X" asks for a search
        # Questions are for the AI; the time, the calendar and obvious look-ups are the questions answered here.
        one = _one(t)
        return one if one == [("current_time", {})] or (one and one[0][0] in ("list_events", "read_screen", "web_answer",
                                                                              "summarize_file")) else None
    folded = _browser_then(t)
    if folded is not None:
        return _video_played(folded)
    return _video_played(_seq(t))


def _carry_browser(steps: list[Step] | None) -> list[Step] | None:
    """ "Open Brave. Search for cats." (two sentences, or two Hinglish clauses): the search in Brave, not an empty
    Brave and the search in the default browser. Pages right after a browser other than Chrome go into it; Chrome
    is left as "open chrome and ..." leaves it (_browser_then)."""
    if not steps or len(steps) < 2:
        return steps
    out: list[Step] = []
    i = 0
    while i < len(steps):
        name, args = steps[i]
        key = browser.browser_name(str(args.get("name") or "")) if name == "open_app" else ""
        if key and key != "chrome":
            j = i + 1
            while j < len(steps) and steps[j][0] in WEB_TOOLS and not steps[j][1].get("browser") \
                    and not steps[j][1].get("private"):
                j += 1
            pages = in_browser(steps[i + 1:j], key) if j > i + 1 else None
            if pages:
                out += pages
                i = j
                continue
        out.append(steps[i])
        i += 1
    return out


def _video_played(steps: list[Step] | None) -> list[Step] | None:
    """ "search X on YouTube and play it": the first video plays, instead of a Play key pressed on a page of results."""
    if not steps:
        return steps
    out: list[Step] = []
    for step in steps:
        if step == ("media_control", {"action": "play"}) and out and out[-1][0] == "spotify_search" \
                and out[-1][1].get("query"):
            out[-1] = ("spotify_play", {"query": out[-1][1]["query"]})  # "search kabira on spotify and play it"
            continue
        if step == ("media_control", {"action": "play"}) and out and out[-1][0] == "web_search" \
                and out[-1][1].get("engine") == "youtube":
            out[-1] = ("youtube_play", {"query": out[-1][1]["query"],
                                        **({"browser": out[-1][1]["browser"]} if out[-1][1].get("browser") else {})})
            continue
        out.append(step)
    return out
