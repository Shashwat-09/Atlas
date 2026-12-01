"""Which brain answers a request: normal requests (chat, questions, search, research) and code requests
(writing, fixing or explaining code, apps, repos, building) each have their own, chosen in Settings > Brain.

Local rules always go first (router/rules.py): "code kholo" opens VS Code and never gets here. Claude is
used only when the user names it (router/router.py). The rest is classified here, on this laptop, with
no extra AI call. When in doubt a request is normal.

Order (each brain that can't answer hands on to the next, and nothing extra is said):
  normal: the chosen one (ChatGPT by default), then ChatGPT, Antigravity, the free AI
  code:   the chosen one (Antigravity by default), then Antigravity, ChatGPT, the free AI
"""

from __future__ import annotations

import re

from .. import db

BRAINS = ("chatgpt", "antigravity", "free")
DEFAULTS = {"normal": "chatgpt", "code": "antigravity"}
CHOICES = {"normal": ("chatgpt", "antigravity", "free"), "code": ("antigravity", "chatgpt")}
FALLBACK = {"normal": ("chatgpt", "antigravity", "free"), "code": ("antigravity", "chatgpt", "free")}


def choice(kind: str) -> str:
    """The brain chosen in Settings for this kind of request ("brain.normal" / "brain.code")."""
    v = db.get_setting(f"brain.{kind}")
    return v if v in CHOICES.get(kind, ()) else DEFAULTS[kind]


def order(kind: str) -> list[str]:
    first = choice(kind)
    return [first, *[b for b in FALLBACK[kind] if b != first]]


# ------------------------------------------------------------------ code or normal

# "code" that isn't programming: opening VS Code, and codes you type or scan.
_NOT_CODE = re.compile(
    r"\b(?:qr|bar|pin|zip|postal|area|country|promo|coupon|discount|voucher|referral|otp|verification|security|"
    r"access|activation|dress|morse|da vinci|cheat|error|ifsc|swift|hs|sac|tracking)[ -]?codes?\b"
    r"|\b(?:open|launch|start|close|band|kholo|khol|chalu|chalao|band karo)\b.{0,8}\b(?:vs ?code|visual studio(?: code)?|code)\b"
    r"|\b(?:vs ?code|visual studio(?: code)?|code)\b.{0,12}\b(?:kholo|khol do|open karo|chalao|chalu karo|band karo|"
    r"open|close|launch|start)\b", re.I)

# On their own, these mean programming.
_STRONG = re.compile(
    r"\b(?:debug(?:ging)?|refactor(?:ing)?|stack ?trace|traceback|segfault|syntax error|compil(?:e|er|ation) error|"
    r"compile (?:it|this|the|my)|merge conflicts?|pull requests?|unit tests?|test cases? for|regex(?:es)?|regexp|"
    r"repo|repository|codebase|code ?base|source code|git (?:commit|push|pull|merge|rebase|branch|clone|status)|"
    r"dockerfile|docker compose|pip install|npm (?:install|run)|localhost:\d+|api endpoints?|"
    r"(?:fix|find|solve)(?: the| this| that| my| a)? bugs?|bugs? in (?:my|the|this|our)|"
    r"(?:add|build|implement|put|teach)\b.{0,60}\b(?:to|in|into) yourself|"
    r"apne (?:aap|app) (?:mein|me)\b.{0,40}\b(?:add|daalo|banao)|"
    r"(?:add|build|implement) (?:a |an |the )?(?:new )?feature|new feature|"
    r"(?:create|start|make|build|set up) (?:a |an )?new (?:coding |software |python |web )?project|naya project|"
    r"(?:code|program|script|app|website)(?: me| mein| me ek)? (?:likho|likh do|banao|bana do|bana de|theek karo|"
    r"fix karo|samjhao|chala ke dekho)|(?:mere|mera|meri) (?:code|program|app|script|website)|"
    r"bug (?:fix|theek) karo)\b", re.I)

# Languages and tech words: programming when they come with a code word, or "in/using <language>".
_LANG = (r"python|javascript|typescript|java|kotlin|golang|rust|c\+\+|c#|c sharp|php|ruby|swift ?ui|dart|flutter|"
         r"react(?: native)?|next\.?js|node(?:\.?js)?|django|flask|fastapi|html|css|sql|bash|powershell|tauri|"
         r"tailwind|json|yaml|android studio")
_CODE_NOUN = (r"code|coding|script|program|programme|function|class|method|variable|loop|algorithm|bug|bugs|"
              r"app|apps|application|website|web ?app|webpage|landing page|api|backend|frontend|database|"
              r"query|queries|library|package|module|component|extension|plugin|bot|cli|game|project|feature|"
              r"compiler|exception|crash(?:es|ing)?|build|deploy(?:ment)?|server|endpoint|schema")
_CODE_VERB = (r"write|writing|fix|fixing|debug|build|building|create|creating|make|making|develop|implement|code|"
              r"refactor|optimi[sz]e|explain|review|deploy|test|port|convert|translate|rewrite|add|update|"
              r"generate|scaffold|set ?up|install|banao|bana|likho|likh|sudharo|theek")
_LANG_USE = re.compile(rf"\b(?:in|using|with|into|to) (?:{_LANG})\b|\b(?:{_LANG}) (?:{_CODE_NOUN})\b", re.I)
_VERB_NOUN = re.compile(rf"\b(?:{_CODE_VERB})\b(?:\W+\w+){{0,5}}?\W+(?:{_CODE_NOUN})\b"
                        rf"|\b(?:{_CODE_NOUN})\b(?:\W+\w+){{0,3}}?\W+(?:{_CODE_VERB})\b", re.I)
# Code nouns that are just as often everyday things: they count only with a programming verb nearby,
# and these verbs alone are everyday words ("make a playlist", "write an email").
_EVERYDAY_NOUNS = {"app", "apps", "application", "website", "webpage", "game", "project", "server", "build",
                   "query", "queries", "bot", "extension", "plugin", "class", "feature", "package", "library",
                   "module", "component", "crash", "crashes", "crashing"}
_TECH_VERBS = re.compile(r"\b(?:write|writing|fix|fixing|debug|build|building|create|creating|make|making|develop|"
                         r"implement|code|refactor|deploy|scaffold|banao|bana|likho|likh)\b", re.I)


def is_code(text: str) -> bool:
    """True for a request about programming: writing, fixing, explaining or building code, apps, repos.
    Opening VS Code ("code kholo", "open vs code") and codes like a QR or PIN code are not."""
    t = " ".join((text or "").lower().split())
    if not t:
        return False
    cleared = _NOT_CODE.sub(" ", t)
    if _STRONG.search(cleared):
        return True
    if _LANG_USE.search(cleared):
        return True
    for m in _VERB_NOUN.finditer(cleared):
        words = re.findall(r"[\w+#.]+", m.group(0))
        nouns = [w for w in words if re.fullmatch(_CODE_NOUN, w, re.I)]
        if not nouns:
            continue
        # "write me a function", "explain this code": a word that only ever means programming.
        if any(n not in _EVERYDAY_NOUNS for n in nouns):
            return True
        # "make an app for notes", "build a website": an everyday noun with a building verb.
        if _TECH_VERBS.search(m.group(0)) and any(n in ("app", "apps", "application", "website", "webpage",
                                                        "game", "bot", "extension", "plugin", "feature")
                                                   for n in nouns):
            return True
    return False


def classify(text: str) -> str:
    """"code" or "normal" (ambiguous requests are normal)."""
    return "code" if is_code(text) else "normal"
