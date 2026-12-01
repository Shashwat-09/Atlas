"""Hinglish and Hindi commands, for the local rules.

Speech to text gives Roman Hinglish ("spotify kholo"), Devanagari ("स्पॉटिफाई खोलो") or English with
a word misheard ("open the groom"). This module turns such a command into the English form rules.py
already understands:

    commands("chrome kholo aur youtube pe lofi search karo", is_target)
        -> ["open chrome", "search youtube for lofi"]

It is conservative: every pattern matches the whole sentence and needs a Hindi command verb, and
opening or closing needs the name of a real app or site. Anything else returns None, and the request
goes to the AI in the user's own words.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Callable

from .. import names
from ..tools import browser as _browser

# ------------------------------------------------------------------ Devanagari -> Roman

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
MAX_TEXT = 300  # longer than any command: no pattern below is tried on it
_DEV_WORD = re.compile(r"[ऀ-ॣॱ-ॿ‌‍]+")

_CONS = {
    "क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
    "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
    "ऩ": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ऱ": "r", "ल": "l",
    "ळ": "l", "व": "v", "श": "sh", "ष": "sh", "स": "s", "ह": "h",
}
_NUKTA = {"क": "q", "ख": "kh", "ग": "g", "ज": "z", "ड": "d", "ढ": "dh", "फ": "f", "य": "y"}
_VOWEL = {"अ": "a", "आ": "aa", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ऋ": "ri", "ए": "e", "ऐ": "ai", "ओ": "o",
          "औ": "au", "ऑ": "o", "ऍ": "e", "ऎ": "e", "ऒ": "o"}
_SIGN = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o", "ौ": "au",
         "ॉ": "o", "ॅ": "e", "ॆ": "e", "ॊ": "o"}
_DIGITS = {ord("०") + i: str(i) for i in range(10)}

# English words Whisper writes in Devanagari, and Hindi words whose plain transliteration is not how
# people write them in Roman.
_DEV_WORDS = {
    "स्पॉटिफाई": "spotify", "स्पॉटीफाई": "spotify", "स्पोटिफाई": "spotify", "स्पॉटिफ़ाई": "spotify",
    "स्पोटीफाई": "spotify", "स्पॉटिफाय": "spotify", "स्पोटिफाय": "spotify", "स्पॉटिफ़ाय": "spotify",
    "यूट्यूब": "youtube", "यूटयूब": "youtube", "युट्यूब": "youtube", "गूगल": "google", "गुगल": "google",
    "क्रोम": "chrome", "क्रॉम": "chrome", "व्हाट्सऐप": "whatsapp", "व्हाट्सएप": "whatsapp", "वॉट्सऐप": "whatsapp",
    "व्हाट्सप्प": "whatsapp", "वाट्सएप": "whatsapp", "व्हाट्सअप": "whatsapp", "वॉट्सएप": "whatsapp",
    "इंस्टाग्राम": "instagram", "फेसबुक": "facebook", "नोटपैड": "notepad", "जीमेल": "gmail", "अमेज़न": "amazon",
    "अमेजन": "amazon", "नेटफ्लिक्स": "netflix", "टेलीग्राम": "telegram", "डिस्कॉर्ड": "discord", "क्लॉड": "claude",
    "क्लाउड": "claude", "एक्सेल": "excel", "वर्ड": "word", "पेंट": "paint", "कैलकुलेटर": "calculator",
    "सेटिंग्स": "settings", "सेटिंग": "settings", "ब्राउज़र": "browser", "ब्राउजर": "browser",
    "विकिपीडिया": "wikipedia", "मैप्स": "maps", "मैप": "maps",
    "ओपन": "open", "क्लोज": "close", "क्लोज़": "close", "प्ले": "play", "सर्च": "search", "पॉज": "pause",
    "पॉज़": "pause", "स्टॉप": "stop", "नेक्स्ट": "next", "प्रीवियस": "previous", "स्टार्ट": "start", "म्यूट": "mute",
    "अनम्यूट": "unmute", "लॉक": "lock", "वॉल्यूम": "volume", "वॉल्युम": "volume", "वोल्यूम": "volume",
    "साउंड": "sound", "ब्राइटनेस": "brightness", "लाइट": "light", "स्क्रीन": "screen", "स्क्रीनशॉट": "screenshot",
    "टाइमर": "timer", "टाइम": "time", "अलार्म": "alarm", "मिनट": "minute", "मिनिट": "minute", "सेकंड": "second",
    "नोट": "note", "सॉन्ग": "song", "सॉंग": "song", "सोंग": "song", "म्यूजिक": "music", "म्यूज़िक": "music",
    "वीडियो": "video", "टैब": "tab", "ऐप": "app", "एप": "app", "प्लीज": "please", "प्लीज़": "please",
    "बडी": "buddy", "एटलस": "atlas", "ऐटलस": "atlas", "अटलस": "atlas", "हे": "hey", "ऑन": "on", "इन": "in", "एंड": "and", "द": "the", "लैपटॉप": "laptop",
    "फुल": "full", "डेट": "date", "विंडो": "window", "मिनिमाइज": "minimize", "मैक्सिमाइज": "maximize",
    "में": "mein", "सिंह": "singh", "यह": "ye", "वह": "wo", "प्रतिशत": "percent", "परसेंट": "percent",
    "कैंसल": "cancel", "लिस्ट": "list", "एड": "add", "ऐड": "add", "थैंक": "thank", "यू": "you", "ओके": "ok",
    "हेलो": "hello", "हैलो": "hello", "हाय": "hi",
}
_DEV_WORDS = {unicodedata.normalize("NFC", k): v for k, v in _DEV_WORDS.items()}
_HALANT, _NUKTA_SIGN, _ANUSVARA, _CANDRA = "्", "़", "ं", "ँ"


def _dev_word(word: str) -> str:
    if word in _DEV_WORDS:
        return _DEV_WORDS[word]
    # [consonant, vowel]: vowel "" means none (a halant), "A" is the inherent vowel, which Hindi often drops.
    syl: list[list[str]] = []
    i = 0
    while i < len(word):
        ch = word[i]
        if ch in _CONS:
            sound = _CONS[ch]
            if i + 1 < len(word) and word[i + 1] == _NUKTA_SIGN:
                sound = _NUKTA.get(ch, sound)
                i += 1
            syl.append([sound, "A"])
        elif ch in _VOWEL:
            syl.append(["", "a" if ch == "आ" and syl else _VOWEL[ch]])
        elif ch in _SIGN and syl:
            syl[-1][1] = _SIGN[ch]
        elif ch == _HALANT and syl:
            syl[-1][1] = ""
        elif ch in (_ANUSVARA, _CANDRA, "ः"):
            if ch != "ः":
                following = next((c for c in word[i + 1:] if c in _CONS), "")
                syl.append(["m" if following in "पफबभम" and following else "n", ""])
                if len(syl) > 1 and syl[-2][1] == "A":
                    syl[-2][1] = "a"  # the nasal is said on this vowel, so it stays
        i += 1
    if len(syl) > 1 and syl[-1][1] == "A":
        syl[-1][1] = ""  # the last inherent vowel is silent: राम is "ram"
    for n in range(len(syl) - 2, 0, -1):  # करना is "karna": dropped between a vowel and a consonant + vowel
        if syl[n][1] == "A" and syl[n - 1][1] and syl[n + 1][0] and syl[n + 1][1]:
            syl[n][1] = ""
    out = "".join(c + ("a" if v == "A" else v) for c, v in syl)
    return out or word


def transliterate(text: str) -> str:
    """The text with every Devanagari word in Roman letters. Roman text comes back unchanged."""
    if not DEVANAGARI.search(text):
        return text
    # NFC writes ज़ as ज and a dot, whichever way it came.
    text = unicodedata.normalize("NFC", text).translate(_DIGITS).replace("।", ".")
    return _DEV_WORD.sub(lambda m: _dev_word(m.group(0).replace("‌", "").replace("‍", "")), text)


# ------------------------------------------------------------------ spelled-out names
# "Varu V-A-R-O-O-N", "V A R double O N"
_LETTERS = re.compile(r"(?<![\w'’])((?:(?:double )?[A-Za-z](?:\s*[-.]\s*|\s+)){2,}(?:double )?[A-Za-z])(?![\w'’])", re.I)
_SPELLED_LEAD = re.compile(r"(?:[,.\s]*\b(?:(?:that|it)(?:['’]s| is)|is|spell(?:ed|t|ing)?(?: as| like)?|as in)\b)+[,.:\s]*$", re.I)


# Short letters said one by one: initials ("I B M"), unless they read like a name ("R-I-A").
_ACRONYMS = frozenset("usa uk uae upi api emi isro nasa neet jee sos rti esi pan ipo ceo cto cfo iit bjp aap gst sim lic".split())
_NAME_SHAPE = re.compile(r"(?:[bcdfgjkpst]h|[bdgkpt]r|[bgkps]l|sw|[bcdfghjklmnprstvwyz])[aeiou]{1,2}(?:[bcdfghjklmnprstvwxyz]{0,2}[aeiouy]?)"
                         r"|[aeiou](?:[bcdfgjkpst]h|[bcdfghjklmnprstvy])[aeiouy]{1,2}[bcdfghjklmnprstvy]?")


def spelled(letters: str) -> str:
    """ "V-A-R-O-O-N" -> "Varoon", "V A R double O N" -> "Varoon", but "I B M" -> "IBM"."""
    s = re.sub(r"double\s+([a-z])", r"\1\1", letters[:MAX_TEXT], flags=re.I)
    word = re.sub(r"[^A-Za-z]", "", s)
    low = word.lower()
    if 2 <= len(word) <= 4 and not names.is_first_name(low) and (low in _ACRONYMS or not _NAME_SHAPE.fullmatch(low)):
        return word.upper()
    return word.capitalize()


def fix_spelling(text: str) -> str:
    """When a word is followed by its own spelling, use the spelling: "search Varu V-A-R-O-O-N" ->
    "search Varoon". Letters that spell none of the words before them are left alone."""
    if len(text) > MAX_TEXT:
        return text
    for m in _LETTERS.finditer(text):
        # A lone "I" or "a" before real letters belongs to the sentence.
        word = spelled(m.group(1))
        if len(word) < 3:
            continue
        before = text[:m.start()]
        best, best_score = None, 0.0
        for w in re.finditer(r"[A-Za-z][A-Za-z'’]+", before):
            s = names.alike(w.group(0), word)
            if s >= best_score:
                best, best_score = w, s
        if best is None or best_score < 0.55:
            continue
        after = text[m.end():].lstrip()
        head = before[best.end():]
        head = _SPELLED_LEAD.sub("", head).rstrip(" ,.")
        if after.startswith((".", ",", "!", "?")):
            after = after[1:].lstrip()
        parts = [before[:best.start()] + word + head, after]
        return " ".join(p for p in parts if p).strip()
    return text


# ------------------------------------------------------------------ misheard app names
APP_SLIPS = {
    "chrome": ["groom", "crome", "krome", "krom", "crom", "chrom", "grome", "kroam", "cromb", "google crome",
               "google groom", "google krom"],
    "whatsapp": ["what's up", "whats up", "what’s up", "whats app", "what's app", "watsapp", "wattsapp", "what sap",
                 "whatsup", "vhatsapp", "vatsapp", "watts app"],
    "spotify": ["spot if i", "sportify", "spotifi", "spotty fi", "spotyfy", "spot a fi", "spot if y", "spotfy",
                "sportyfi", "spotifie", "spot ify", "spoty fy", "spot of i", "potify"],
    "youtube": ["you tube", "u tube", "utube", "you tub", "yutube", "youtub", "your tube"],
    "notepad": ["note pad", "not pad", "noted pad", "notpad"],
    "vs code": ["vs court", "vs cold", "v s code", "vs coat", "we s code", "vs good", "bs code"],
    "instagram": ["insta gram", "insta", "instagrams"], "telegram": ["tele gram"], "netflix": ["net flix", "net flicks"],
    "chatgpt": ["chat gpt", "chad gpt", "chat g p t", "chat jpt"], "gmail": ["g mail", "jimail", "jee mail"],
    "linkedin": ["linked in", "link din", "link dean"], "github": ["git hub"], "discord": ["this cord", "discard"],
    "excel": ["x l", "axel", "xcel"], "powerpoint": ["power point"], "claude": ["claud", "clawed", "clod"],
    "calculator": ["calci", "calculater"],
}
_SLIP_TO = {slip: app for app, slips in APP_SLIPS.items() for slip in slips}
_SLIPS = "|".join(sorted((re.escape(s) for s in _SLIP_TO), key=len, reverse=True))
# Only as the whole thing being opened, closed or switched to...
_SLIP_OBJECT = re.compile(
    r"^(?P<pre>(?:open|launch|start|close|quit|exit|switch to|go to|minimi[sz]e|maximi[sz]e)(?: up)?(?: the| my)? )"
    rf"(?P<slip>{_SLIPS})(?P<post>(?: app| application| window)?(?:$|(?:,| and| then)\s.*))", re.I)
_SLIP_HINDI = re.compile(r"^(?P<pre>)(?P<slip>" + _SLIPS + r")(?P<post> (?:ko |app )?(?:kholo|khol do|open karo|open kar do|"
                         r"band karo|band kar do|close karo|chalu karo|start karo)$)", re.I)
# ...or as the app something is played or searched on.
_SLIP_ON = re.compile(
    r"^(?P<pre>(?:play|search|put on|find|look up)\b.+ (?:on|in|from) )"
    r"(?P<slip>spot if i|sportify|spotifi|spotty fi|spotyfy|spotfy|spotifie|spot ify|you tube|u tube|utube|yutube|"
    r"youtub)(?P<post>(?: app)?$)", re.I)


def fix_app_words(text: str, is_app: Callable[[str], bool] | None = None) -> str:
    """ "open the groom" -> "open the chrome". Never when an installed app really has the misheard name."""
    if len(text) > MAX_TEXT:
        return text
    for pat in (_SLIP_OBJECT, _SLIP_HINDI, _SLIP_ON):
        m = pat.match(text)
        if not m:
            continue
        slip = m.group("slip").lower()
        if is_app is not None and is_app(slip):
            return text
        return m.group("pre") + _SLIP_TO[slip] + m.group("post")
    return text


# ------------------------------------------------------------------ Hindi verbs as speech to text writes them
# English speech to text splits, joins or respells the verb: "Band Ka Do", "kar-doo", "cha lao". It is put
# right only where the verb ends what was said.
_END = (r"(?=$|[,.!?]|\s+(?:na|naa|please|plz|yaar|yar|bhai|bhaiya|bro|ji|aur|phir|fir|abhi|jaldi|zara|jara|atlas|buddy|"
        r"spotify|youtube|you tube)\b)")
_BAND = r"(?:band|bandh|bandd|bund|bundh|bond|banned|ban)"
_DO = r"(?:doo|do|du|dho|dow)"
_HEARD = [(re.compile(p, re.I), r) for p, r in [
    # "YouTube P.E.", "Spotify pay": pe. Never "Google Pay".
    (r"\b(youtube|you tube|spotify|google|amazon|chrome|whatsapp)\s+p(?:\.\s?e\b\.?|\se\b)", r"\1 pe"),
    (r"\b(youtube|you tube|spotify)\s+(?:pay|pey|pair)(?=\s|$)", r"\1 pe"),
    # "Kesariya Kagana chalao": ka gaana
    (r"\b(k[aei])-?(gaa?n[ae])\b", r"\1 \2"),
    (r"^k[aei] (?=gaa?n[ae]\b)", ""),
    (r"\b(?:ghana|gahna|garna|kana|ganna)(?=\s+(?:baja|chala|cha la|laga|suna|roko|rok|band|bund))", "gaana"),
    # "Heer sang chalao": song
    (r"\b(?:sang|sung)(?=\s+(?:chalao|chala do|bajao|baja do|lagao|laga do|sunao|suna do|play))", "song"),
    # "Band Ka Do", "band ker do", "bund karo", "kar-doo", "bandkaro"
    (rf"\b{_BAND}[\s-]*(?:kar|ka|ker|car|kur|kr)[\s-]*{_DO}\b{_END}", "band kar do"),
    (rf"\b{_BAND}[\s-]*(?:kar|ka|ker|car|kur|kr)[\s-]*d(?:e|ay)\b{_END}", "band kar de"),
    (rf"\b{_BAND}[\s-]*(?:karo|kero|karoo|karro|caro|kuro)\b{_END}", "band karo"),
    (rf"\b(open|close|start|stop|pause|play|search|mute|unmute|lock|chalu|on|off|kam|zyada|tez|resume|skip|minimi[sz]e|"
     rf"maximi[sz]e)[\s-]+(?:kar|ka|ker|car|kur|kr)[\s-]*{_DO}\b{_END}", r"\1 kar do"),
    (rf"\b(open|close|start|pause|play|search|mute|unmute|chalu|kam|zyada|tez)\s+(?:kero|karoo|karro|caro|kuro)\b{_END}", r"\1 karo"),
    # "kholo", "chalao", "bajao", "lagao", "sunao" in pieces
    (rf"\b(cha|ba|la|su)[\s-](la|ja|ga|na)(?=[\s-]+d(?:oo?|u|e)\b{_END})", r"\1\2"),
    (rf"\b(khol|chala|baja|laga|suna|badha|ghata)[\s-]+(?:doo|du|dho|dow)\b{_END}", r"\1 do"),
    (rf"\b(?:kolo|khollo|kholow|kho lo|khol o)\b{_END}", "kholo"),
    (rf"\bcha[\s-]?la[\s-]?o\b{_END}", "chalao"),
    (rf"\bba[\s-]?ja[\s-]?o\b{_END}", "bajao"),
    # "Kaisaria Bajeo", "Kesariya bajeao": Whisper's spelling of an Indian voice's bajao (synthetic clips, 1 Dec 2026)
    (rf"\bba(?:je|jea|jeh)o\b{_END}", "bajao"),
    (rf"\bla[\s-]?ga[\s-]?o\b{_END}", "lagao"),
    (rf"\bsu[\s-]?na[\s-]?o\b{_END}", "sunao"),
]]


def heard(text: str) -> str:
    """ "chrome Band Ka Do" -> "chrome band kar do"."""
    if len(text) > MAX_TEXT:
        return text
    for pat, r in _HEARD:
        text = pat.sub(r, text)
    return text


# ------------------------------------------------------------------ the command grammar
def _verb(imperative: str, stem: str) -> str:
    """The ways a Hindi command verb is said: kholo, khol do, khol de, kholna, khol sakte ho."""
    tails = r"do|de|dena|dijiye|dijiyega|dijie|lo|le|lena|lijiye|dio"
    return (rf"(?:{imperative}|(?:{stem}) ?(?:{tails})(?: sak(?:te|ta|ti) (?:ho|hai|hain))?"
            rf"|(?:{stem})(?:na|iye|iyega|ie|yie)|(?:{stem}) sak(?:te|ta|ti) (?:ho|hai|hain)|(?:{stem}))")


KARO = _verb(r"karo|kro|kariye|kijiye|kijie|kardo|krdo|maaro|maro", "kar|kr")
_KHOLO = _verb(r"kholo|khole", "khol")
_OPENV = rf"(?:{_KHOLO}|(?:open|start|launch|chalu|chaalu|on|shuru) {KARO})"
_CLOSEV = rf"(?:(?:band|bandh|bund|close|quit|exit) {KARO})"
_BAJAO = _verb(r"bajao|bajaao|bajaa do", "baja")
_CHALAO = _verb(r"chalao|chalaao", "chala")
_LAGAO = _verb(r"lagao|lagaao", "laga")
_SUNAO = _verb(r"sunao|sunaao", "suna")
_DIKHAO = _verb(r"dikhao|dikhaao", "dikha")
_PLAYK = rf"(?:play {KARO}|{_BAJAO})"
_PLAYV = rf"(?:{_PLAYK}|{_CHALAO}|{_LAGAO}|{_SUNAO})"
_DHUNDO = (rf"(?:{_verb('dhundo|dhoondo|dhundho|dhoondho|dhoondh|dhundh', 'dhund|dhoond')}"
           rf"|{_verb('khojo', 'khoj')}|find {KARO})")
_SEARCHV = rf"(?:(?:search|find) {KARO}|search|{_DHUNDO})"
_STOPV = rf"(?:{_verb('roko|rooko', 'rok')}|(?:pause|stop|band|bandh) {KARO})"
_PP = r"(?:pe|par|per|mein|main|me|mai|men|pr)"
_GN = r"(?:gaana|gana|gaane|gane|gaanaa|song|songs|music|track|geet)"
_SPOT = r"(?:spotify|sportify|spot if i|spotifi)"
_YT = r"(?:youtube|you tube|utube)"
# The sites "X pe Y search karo" searches (tools/browser.py), and Spotify (the app). Not "x" or "prime": in Hindi
# sentences those are other words.
_ENG = r"(?:" + "|".join(sorted((re.escape(w) for w in {*_browser.SEARCH_ENGINES, *_browser.ENGINE_NAMES}
                                 - {"x", "prime", "wiki", "my drive"}), key=len, reverse=True)) + r")"
_BROWSER = r"(?:google chrome|chrome|brave|microsoft edge|edge|firefox|opera)"
_AWAZ = r"(?:aa?wa+[zj]|aa?va+[zj]|volume|sound)"
_BRIGHT = r"(?:(?:screen|laptop) (?:ki |ka )?)?(?:brightness|roshni|light)"
_BIT = r"(?:(?:thoda|thodi|thoda sa|thodi si|aur|or|bahut|zara|jara|ki|ko) )*"
_UP = r"(?:zyada|jyada|jada|zada|tez|tej|upar|badi|up|high|unchi|unchaa?)"
_DOWN = r"(?:kam|dheema|dheemi|dhima|dhimi|dheere|neeche|niche|slow|halka|halki|down|low)"
_BADHAO = _verb(r"badhao|badhaao|barhao", "badha|barha")
_GHATAO = _verb(r"ghatao|ghataao", "ghata")

_NUM_WORDS = {
    "ek": 1, "do": 2, "teen": 3, "tin": 3, "char": 4, "chaar": 4, "panch": 5, "paanch": 5, "chhe": 6, "che": 6, "chhah": 6,
    "saat": 7, "sat": 7, "aath": 8, "ath": 8, "nau": 9, "das": 10, "dus": 10, "pandrah": 15, "pandra": 15, "bees": 20,
    "bis": 20, "pachees": 25, "pachis": 25, "tees": 30, "tis": 30, "chalis": 40, "chaalis": 40, "chalees": 40,
    "paintalis": 45, "pachas": 50, "pachaas": 50, "saath": 60, "sath": 60, "sattar": 70, "assi": 80, "nabbe": 90,
    "sau": 100, "aadha": 50, "aadhi": 50, "half": 50, "full": 100, "poora": 100, "poori": 100, "pura": 100, "puri": 100,
    "max": 100,
}
_NUM = r"(?P<n>\d{1,3}|" + "|".join(sorted(_NUM_WORDS, key=len, reverse=True)) + r")"
_UNIT = r"(?P<u>minutes?|min|mins|minat|ghanta|ghante|ghanton|hours?|hour|seconds?|second|sec|sekand)"

_NEG_END = re.compile(r"\b(?:mat|nahi|nahin|nahee|naa?|kabhi|kaise|kyu|kyun|kyon|kab|kaun|kahan|kisne|kon)$", re.I)
# Things that are sounded but are not songs, and words of someone telling a story.
_NOT_SONG = re.compile(
    r"\b(?:taa?li|ghanti|ghanta|horn|guitar|tabla|dhol|dholak|bansuri|piano|see?ti|alarm|shankh|drums?|flute|violin|"
    r"doorbell|bell|baje|usne|maine|mene|unhone|tumne|aapne|humne|kal|jab|agar|lekin|kyunki|wo|woh|vo|main|hum|tum|tu|"
    r"aap|mera|meri|mere|uska|uski|apna|apni|gaadi|gadi|car|bike|cycle|fan|pankha|ac|cooler|tv|game|video|film|movie|"
    r"kahani|joke|chutkula|news|khabar|light|batti|aag|paisa|dimag|dimaag|kaam|jaldi|abhi|mat|nahi|nahin)\b", re.I)
_FILLERS = {"zara", "jara", "please", "plz", "yaar", "yar", "bhai", "bhaiya", "bro", "na", "ek", "koi", "kuch", "toh",
            "abhi", "jaldi", "accha", "acha", "achha", "wo", "woh", "vo", "ye", "yeh", "is", "us", "sa", "si", "mujhe",
            "ab", "arre", "aur", "phir", "se", "ko", "ka", "ke", "ki", "wala", "waala", "mere", "liye", "bhi", "isko",
            "usko", "ise", "use", "apna", "apne", "kya", "tum", "aap", "gaana", "gana", "gaane", "gane", "song", "music",
            "thoda", "naya", "mast", "badhiya"}

_LEAD = re.compile(r"^(?:arre|arey|are|oye|oi|suno|sun|acha|accha|achha|please|plz|zara(?! zara| sa\b)|jara(?! jara| sa\b)|"
                   r"jaldi se|jaldi|ab|abhi|toh|kya (?:tum|aap|tu)|haan|mere liye|mujhe|atlas|hey atlas|buddy|hey buddy|hello|suniye)"
                   r"[,\s]+", re.I)
_LEAD_SOFT = re.compile(r"^(?:bhai|bhaiya|yaar|yar|bro|boss|dost)(?:,\s*|\s+)", re.I)
_TRAIL = re.compile(r"[,\s]+(?:na|naa|please|plz|yaar|yar|bhai|bhaiya|bro|zara|jara|jaldi|jaldi se|abhi|ji|atlas|buddy|toh|"
                    r"mere liye|ek baar)$", re.I)
_MID = re.compile(r"\s+(?:zara|jara|please|plz|jaldi se|jaldi|ek baar|abhi)(?=\s)", re.I)
_SAID = re.compile(r"^(?:(?:nahi|nahin|na|arre|are|lekin|par|but|no|abey)[,\s]+)*(?:maine|mene|main ne|mai ne) "
                   r"(?:kaha|bola|bol[ae]?|kahaa)(?: tha| thi)?(?: ki| na)?[,\s]+", re.I)
# Words after "my name is" or "mera naam" that make it an ordinary sentence.
NOT_NAMES = frozenset("""not in on at the a an is was are and or but my your his her what who why how nothing unknown there
here called of for to from with by it that this already wrong spelled pronounced written hai hain nahi kya kaun tha""".split())
IMPLICIT = "\x00"  # ends a "play X" that named no app: Spotify, unless another app was just opened
AFTER_OPEN = "\x01"  # ends a command that is one only right after an app was opened ("... kholo aur rahul dhundo")

Target = Callable[[str], bool]


def _number(s: str) -> int:
    return int(s) if s.isdigit() else _NUM_WORDS[s.lower()]


def _minutes(n: str, unit: str) -> str:
    u = unit.lower()
    if u.startswith(("gh", "hour")):
        if n.lower() in ("aadha", "aadhi", "half"):
            return "30 minutes"
        return f"{_number(n)} hours"
    return f"{_number(n)} {'seconds' if u.startswith('se') else 'minutes'}"


_DURATION = rf"(?:{_NUM} {_UNIT}|(?P<dedh>dedh|dhai) (?:ghante|ghanta))"


def _dur(m: re.Match) -> str:
    if m.group("dedh"):
        return "90 minutes" if m.group("dedh").lower() == "dedh" else "150 minutes"
    return _minutes(m.group("n"), m.group("u"))


def _query(q: str) -> str | None:
    """A song or search text taken from a sentence, or None when it isn't one."""
    q = " ".join(q.split()).strip(" ,.!?\"'“”")
    q = re.sub(r"^(?:wo|woh|vo|koi|ki|ke|zara(?! zara)|jara(?! jara)|please|mujhe)\s+(?=\S)", "", q, flags=re.I)
    q = re.sub(r"\s+(?:wala|waala|vala|waali|wali|ko|please|plz|na)$", "", q, flags=re.I).strip(" ,")
    if not q or len(q.split()) > 10 or _NEG_END.search(q):
        return None
    words = [w.lower() for w in re.findall(r"\w+", q)]
    if not words or set(words) <= _FILLERS and len(set(words)) == len(words):
        return None
    return q


def _music_query(q: str) -> str | None:
    whole = " ".join(q.split()).strip(" ,.!?\"'“”")
    # "ke sariya" is Kesariya, misheard in two: a song on the list, before "ke" is taken for a word of its own.
    fixed = names.correct(whole, slot="music") if 1 < len(whole.split()) <= 4 else ""
    if fixed and names.is_listed(fixed):
        return fixed
    q2 = _query(q)
    if q2 is None:
        return None
    # "yeh gaesariya", "pe kaisariya": a word from the examples Whisper is shown, or "pe" said twice, before the song.
    m = re.fullmatch(r"(?:ye|yeh|pe|par|per)\s+(?P<s>.+)", q2, re.I)
    if m and not names.is_music(q2):
        rest = names.correct(m.group("s"), slot="music")
        if names.is_listed(rest):
            return rest
    m = re.fullmatch(r"(?P<a>.+?) k[aei] (?P<s>.+)", q2, re.I)
    if m and names.is_artist(m.group("a")):
        return f"{m.group('s')} by {m.group('a')}"
    return q2


_GENERIC = re.compile(
    rf"(?:(?:ek|koi|kuch|thoda|thode|accha|acha|achha|acche|achhe|badhiya|mast|sa|si|se|na|bhi|aur|mere|meri|apne|"
    rf"pasand ka|pasand ke|zara|jara) )*(?P<g>(?:naya|naye|hindi|punjabi|english|romantic|sad|party|purane|purana|"
    rf"old|new|bhakti|tamil|telugu|gujarati|marathi|bollywood) )*{_GN}", re.I)


def _generic(q: str) -> str | None:
    """ "koi accha sa gaana" -> "some music"; "punjabi gaane" -> "punjabi songs"."""
    m = _GENERIC.fullmatch(" ".join(q.split()).strip(" ,"))
    if not m:
        return None
    kind = (m.group("g") or "").strip().lower()
    kind = {"naya": "new", "naye": "new", "purane": "old", "purana": "old"}.get(kind, kind)
    return f"{kind} songs" if kind else "some music"


def _f(pattern: str, s: str) -> re.Match | None:
    return re.fullmatch(pattern, s, re.I)


def _targets(raw: str, is_target: Target) -> str | None:
    """ "chrome aur notepad" -> "chrome and notepad" when each one is a real app or site."""
    raw = re.sub(r"^(?:ye|yeh|wo|woh|mera|meri|the|my|zara|jara)\s+", "", raw.strip(" ,"), flags=re.I)
    parts = [p.strip() for p in re.split(r"\s*,\s*|\s+(?:aur|and)\s+", raw) if p.strip()]
    out = []
    for p in parts:
        p = re.sub(r"\s+(?:ko|app|application|wala app)$", "", p, flags=re.I).strip()
        p = re.sub(r"\s+(?:ko|app)$", "", p, flags=re.I).strip()
        low = p.lower()
        if not is_target(low) and low in _SLIP_TO:
            p = low = _SLIP_TO[low]
        if len(p.split()) > 4 or not is_target(low):
            return None
        out.append(p)
    return " and ".join(out) if out else None


def _engine(e: str) -> str:
    e = e.lower()
    return _browser.engine_key(e) or e  # "flip kart" -> "flipkart"; Spotify stays itself


def _search_cmd(engine: str, q: str) -> str | None:
    engine = _engine(engine)
    q = re.sub(r"\s+(?:ko|ke baare? mein|ke bare me|ke liye)$", "", q, flags=re.I)
    got = _music_query(q) if engine == "spotify" else _query(q)
    if got is None:
        return None
    return f"search {engine} for {got}"


# ------------------------------------------------------------------ the screen (tools/screen.py)
# "Save pe click karo", "notepad mein Save pe click karo", "OK button dabao", "neeche scroll karo",
# "search box mein hello likho", "screen pe kya likha hai", "screen padho".
_SCR_PP = r"(?:pe|par|per|pr)"
_SCR_IN = r"(?:mein|me|main|mai|men)"
_DABAO = _verb(r"dabao|dabaao|daba do", "daba")
_LIKHO = r"(?:likho|likh do|likh de|type " + KARO + r"|daalo|dalo|daal do|dal do|bharo|bhar do)"
_SCR_READ = re.compile(
    r"(?:(?:ye|yeh|is|meri|mere) )?screen (?:pe|par|per|mein|me|main) (?:kya )?(?:likha|lika|likhaa) (?:hai|he|hua hai|hai kya)"
    r"(?: (?:padho|padh do|batao|bata do|padh ke sunao))?"
    r"|(?:(?:ye|yeh|is|meri) )?screen (?:ko |ka text |ki likhai )?(?:padho|padh do|padh ke (?:sunao|batao)|read "
    + KARO + r")", re.I)
_WIN_READ = re.compile(r"(?:(?:ye|yeh|is) )?window (?:pe|par|mein|me|main) (?:kya )?likha (?:hai|he)"
                       r"|(?:(?:ye|yeh|is) )?window (?:ko |ka text )?(?:padho|padh do|read " + KARO + r")", re.I)


# Hindi command verbs inside what would be a search's words: the words are a sentence, not a query.
_HINDI_VERBS = (r"kholo|khol do|khol de|chalao|chala do|bajao|baja do|lagao|laga do|sunao|suna do|band karo|band kar do|"
                r"likho|likh do|dikhao|dikha do|karo|kar do|kardo|bhejo|bhej do|open karo|close karo")


def _starts_with_app(text: str, is_target: Target) -> bool:
    """ "whatsapp rahul", "file explorer resume": an app named first, then other words (the "mein" left out). A query
    that is only a word that is also an app ("weather") is not."""
    words = re.findall(r"[\w.+-]+", text.lower())
    return (len(words) > 2 and is_target(" ".join(words[:2]))) or (len(words) > 1 and is_target(words[0]))


def _screen_command(s: str) -> str | None:
    """A Hinglish screen command in English, or None."""
    if _SCR_READ.fullmatch(s):
        return "read the screen"
    if _WIN_READ.fullmatch(s):
        return "read this window"
    m = _f(rf"(?:(?P<app>.+?) {_SCR_IN} )?(?P<x>.+?) {_SCR_PP} click {KARO}", s) \
        or _f(rf"(?:(?P<app>.+?) {_SCR_IN} )?(?P<x>.+?) (?:button|batan|wala button|link)(?: {_SCR_PP})? "
              rf"(?:{_DABAO}|press {KARO}|click {KARO})", s) \
        or _f(rf"click {KARO} (?P<x>.+?)(?: {_SCR_PP})?", s)
    if m:
        x = m.group("x").strip()
        if not x or _NEG_END.search(x) or re.fullmatch(r"(?:ise|isko|is|ye|yeh|wo|woh|yahan|wahan|idhar|udhar)", x, re.I):
            return None
        app = (m.groupdict().get("app") or "").strip()
        return f"click {x}" + (f" in {app}" if app else "")
    m = _f(rf"(?:(?:thoda|thodi|zara|jara|aur|or|bahut) )*(?P<d>neeche|niche|nichay|neche|upar|uper|oopar|down|up)"
           rf"(?: ki taraf| taraf)? scroll {KARO}|scroll (?P<d2>down|up|neeche|niche|upar) {KARO}|scroll {KARO}", s)
    if m:
        d = (m.group("d") or m.group("d2") or "down").lower()
        return "scroll up" if d in ("upar", "uper", "oopar", "up") else "scroll down"
    # "is bar" / "ek bar" / "agli bar" is "this time" / "once" / "next time", not a bar to type in: said first,
    # it is dropped ("is bar search box mein hello likho"); a field is a box only after a word that names one.
    s = _TIME_BAR.sub("", s)
    m = _f(rf"(?P<f>.+? (?:box|field|bar))(?: {_SCR_IN}| {_SCR_PP})? (?P<x>.+?) {_LIKHO}", s)
    if m and not _NEG_END.search(m.group("x")) and _names_a_field(m.group("f")):
        return f"type {m.group('x')} in the {re.sub(r'^(?:the|ye|yeh|is) ', '', m.group('f'), flags=re.I)}"
    return None


_TIME_BAR = re.compile(r"^(?:(?:is|iss|ek|agli|aglee|pichli|pichhli|pehli|pahli|dusri|doosri|aakhri|akhri|last|next|har|"
                       r"kai|do|teen|char|chaar|paanch|kitni|us|uss) (?:bar|baar)(?: (?:phir se|fir se|phirse|firse|bhi))? )+",
                       re.I)
# Words that say which box: "search bar", "address bar", "message box", "naam wala field".
_FIELD_NOUN = re.compile(r"\b(?:search|address|url|link|location|message|msg|chat|comment|reply|text|naam|name|username|"
                         r"user|email|e-?mail|mail|subject|title|to|cc|phone|mobile|number|city|pin|pincode|password|"
                         r"query|find|filter|caption|note|notes|description|bio|status|input|tab|command|amount|code|"
                         r"otp|age|date|answer|question|prompt)\b", re.I)
# Words before "bar"/"box" that make it a count or a time: "is bar", "ek bar", "agli bar", "har bar".
_COUNT_WORD = re.compile(r"(?:is|iss|ek|agli|aglee|pichli|pichhli|pehli|pahli|dusri|doosri|aakhri|akhri|last|next|har|kai|"
                         r"do|teen|char|chaar|paanch|kitni|us|uss|phir|fir|bhi|ab|abki|is baar)", re.I)


def _names_a_field(f: str) -> bool:
    """ "search bar", "message box", "naam wala field": a box named by what it is for. "is bar", "ek bar": no."""
    words = f.split()
    if len(words) < 2 or _COUNT_WORD.fullmatch(words[-2]):
        return False
    if words[-1].lower() == "bar":  # "bar" is also "time": only a known kind of bar is one
        return bool(_FIELD_NOUN.search(" ".join(words[:-1])))
    return True


def _command(s: str, is_target: Target) -> str | None:
    """One Hinglish command in English, or None."""
    got = _screen_command(s)  # the screen: its own block below
    if got:
        return got

    # --- time and date ---
    if _f(r"(?:abhi |ab )?(?:kitne baje? (?:hai|hain|hue|hue hain|hua hai|ho gaye|ho gaye hain|gaye)|kitne baje|"
          r"kitna baja hai|(?:time|samay|waqt|vaqt) (?:kya|kitna) (?:hua|hua hai|hai|ho gaya|ho gaya hai|ho raha hai)|"
          r"(?:kya|kitna) (?:time|samay|waqt) (?:hua|hua hai|hai|ho gaya|ho gaya hai|ho raha hai)|"
          rf"(?:time|samay|waqt) (?:batao|bata do|batana|bata de|bataiye|bolo))", s):
        return "what time is it"
    if _f(r"(?:aaj|aj) (?:ki |kya |kaun ?si |kaun ?sa |konsi |konsa |kon ?si |kon ?sa )?(?:taa?r(?:ee|i)kh|date|din)"
          r"(?: (?:kya|kaun ?si|kaun ?sa|konsi|konsa))?(?: (?:hai|hain|batao|bata do))?|"
          r"(?:taa?r(?:ee|i)kh|date) (?:kya hai|batao|bata do)(?: aaj)?", s):
        return "what is the date"

    # --- volume ---
    m = _f(rf"{_AWAZ} (?:ko |level )?{_NUM}(?: ?%| percent| pratishat| par| pe| tak)*(?: (?:set {KARO}|{KARO}|rakho|rakh do|"
           rf"{_LAGAO}|set))", s) or _f(rf"{_AWAZ} (?:ko )?{_NUM} ?(?:%|percent)", s)
    if m:
        return f"set volume to {_number(m.group('n'))}"
    if _f(rf"{_AWAZ} {_BIT}(?:{_UP} {KARO}|{_BADHAO}|upar {KARO})|{_BIT}(?:louder|tez) (?:{KARO}|bajao)|"
          rf"(?:volume|sound) up {KARO}|{_BADHAO} {_AWAZ}", s):
        return "volume up"
    if _f(rf"{_AWAZ} {_BIT}(?:{_DOWN} {KARO}|{_GHATAO})|(?:volume|sound) down {KARO}|{_GHATAO} {_AWAZ}", s):
        return "volume down"
    if _f(rf"{_AWAZ} (?:band|bandh|mute|off) {KARO}|mute {KARO}|(?:laptop|computer) (?:ko )?mute {KARO}", s):
        return "mute"
    if _f(rf"{_AWAZ} (?:chalu|on|wapas chalu|unmute|shuru) {KARO}|unmute {KARO}", s):
        return "unmute"

    # --- brightness ---
    m = _f(rf"{_BRIGHT} (?:ko )?{_NUM}(?: ?%| percent| pratishat| par| pe| tak)*(?: (?:set {KARO}|{KARO}|rakho|rakh do))", s)
    if m:
        return f"set brightness to {_number(m.group('n'))}"
    if _f(rf"{_BRIGHT} {_BIT}(?:{_UP} {KARO}|{_BADHAO})", s):
        return "brightness up"
    if _f(rf"{_BRIGHT} {_BIT}(?:{_DOWN} {KARO}|{_GHATAO})", s):
        return "brightness down"

    # --- media ---
    if _f(rf"(?:agla|aglaa|agli|next)(?: (?:wala|wali))?(?: {_GN}| video)(?: {_PLAYV}| {KARO}| {_LAGAO})?|"
          rf"next {KARO}|(?:{_GN}|ise|isko|ye) (?:badlo|badal do|change {KARO}|skip {KARO}|next {KARO})|skip {KARO}", s):
        return "next song"
    if _f(rf"(?:pichla|pichhla|pichhli|pichli|previous|pehle wala|pahle wala)(?: (?:wala))?(?: {_GN}| video)"
          rf"(?: {_PLAYV}| {KARO})?|previous {KARO}", s):
        return "previous song"
    if _f(rf"(?:{_GN}|video|gaane|ise|isko|ye {_GN}) (?:ko )?{_STOPV}|pause {KARO}|(?:{_GN}|video) (?:bandh|band)|"
          rf"{_verb('roko', 'rok')} (?:{_GN}|video)", s) and not _f(rf"(?:ise|isko) (?:band|bandh) {KARO}", s):
        return "pause the music"
    if _f(rf"(?:{_GN}|video) (?:ko )?(?:wapas|vapas|phir se|fir se|dobara) (?:{_PLAYV}|chalu {KARO}|shuru {KARO})|"
          rf"(?:{_GN}|video) (?:chalu|shuru|resume|continue) {KARO}|resume {KARO}", s):
        return "resume the music"

    # --- it: the thing from the last command ---
    if _f(rf"(?:ise|isko|usko|use|wo|woh) {_CLOSEV}", s):
        return "close it"
    if _f(rf"(?:ise|isko|usko|ye|yeh|wo|woh|wahi|vahi|ye wala|wo wala) (?:{_GN} )?(?:{_PLAYK}|{_CHALAO}|{_LAGAO})", s):
        return "play it"
    if _f(rf"(?:ise|isko|usko|wo|woh) (?:(?:phir se|fir se|dobara|wapas) )?{_OPENV}", s):
        return "open it"
    if _f(rf"(?:phir se|fir se|dobara|ek baar aur|ek baar phir)(?: (?:{KARO}|{_PLAYV}))?|wapas {KARO}", s):
        return "again"

    # --- screenshot, lock, tabs ---
    if _f(rf"(?:ek )?screen ?shot (?:{_verb('lo|nikalo|kheecho|khicho', 'le|nikal|kheech|khich')}|{KARO})", s):
        return "take a screenshot"
    if _f(rf"(?:screen|laptop|computer|pc|system) (?:ko )?lock {KARO}|lock {KARO}", s):
        return "lock the screen"
    if _f(rf"(?:ek )?(?:naya|nayi|new) tab {_OPENV}", s):
        return "open a new tab"
    if _f(rf"(?:(?:ye|yeh|is) (?:wala )?)?tab (?:ko )?{_CLOSEV}", s):
        return "close this tab"

    # --- notes, memory, to-dos, timers ---
    m = _f(r"(?:ek )?note (?:likho|likh do|likh lo|likhna|bana lo|banao|bana do|karo|kar lo|kar do|le lo|lo)"
           r"(?:[,:]| ki| ke)? (?P<q>.+)", s)
    if m:
        return f"note {m.group('q')}"
    m = _f(r"(?P<q>.+?) (?:ko )?(?:note (?:kar lo|kar do|karo|kar lena)|likh lo)", s)
    if m and not _NEG_END.search(m.group("q")) and len(m.group("q").split()) >= 2:
        return f"note {m.group('q')}"
    m = _f(r"(?:ye )?yaa?d (?:rakhna|rakho|rakhiye)(?:[,:]| ki| ke) (?P<q>.+)", s)
    if m:
        return f"remember that {m.group('q')}"
    m = _f(rf"{_DURATION} (?:ka|ke|ki|ke liye)(?: ek)? timer(?: (?:{_LAGAO}|set {KARO}|start {KARO}|shuru {KARO}|chalu {KARO}|"
           rf"{KARO}|{_CHALAO}))?", s) \
        or _f(rf"timer (?:{_LAGAO}|set {KARO}|start {KARO}) {_DURATION}(?: ka| ke liye)?", s)
    if m:
        return f"set a timer for {_dur(m)}"
    yaad = r"yaa?d (?:dilana|dila do|dilao|dila dena|dila de|dilaana|karana|karao|kara dena|dilaiyega)"
    m = _f(rf"(?:mujhe )?{_DURATION} (?:baad|mein|me|main|ke baad) (?:mujhe )?(?P<q>.+?)(?: ki| ka| ke liye| ko)? {yaad}", s) \
        or _f(rf"(?:mujhe )?{_DURATION} (?:baad|mein|me|main|ke baad) (?:mujhe )?{yaad}(?: ki| ke liye|,)? (?P<q>.+)", s)
    if m:
        return f"remind me in {_dur(m)} to {m.group('q')}"
    m = _f(r"(?P<q>.+?) (?:ko )?(?:meri |mere )?(?:to-?do|to do)(?: list)? (?:mein|me|main|pe|par) "
           rf"(?:add {KARO}|daalo|dalo|daal do|dal do|jodo|likho|likh do)", s)
    if m:
        return f"add {m.group('q')} to my to-do list"

    # --- searching somewhere ---
    for pat in (rf"(?P<e>{_ENG}) {_PP} (?P<q>.+?) {_SEARCHV}",
                rf"(?P<e>{_ENG}) {_PP} (?:search {KARO}|{_SEARCHV}) (?P<q>.+)",
                rf"(?P<q>.+?) (?:ko )?(?P<e>{_ENG}) {_PP} {_SEARCHV}",
                rf"(?:search {KARO}|dhundo|dhoondo|khojo) (?P<q>.+?) (?P<e>{_ENG}) {_PP}"):
        m = _f(pat, s)
        if m:
            return _search_cmd(m.group("e"), m.group("q"))
    m = _f(rf"(?P<q>.+?) (?:ko )?google {KARO}|google {KARO} (?P<q2>.+)", s)
    if m:
        q = _query(m.group("q") or m.group("q2"))
        return f"google {q}" if q else None
    # "whatsapp pe rahul search karo", "settings mein bluetooth dhundo": inside that app (tools/appsearch.py)
    m = _f(rf"(?P<a>.+?) {_PP} (?P<q>.+?) (?:ko )?{_SEARCHV}", s)
    if m:
        where = _targets(m.group("a"), is_target)
        q = _query(m.group("q"))
        if where and " and " not in where and q and not re.search(r"\b(?:pe|par|per|mein|me|mai|men)\b", q, re.I):
            return f"search {q} in {where}"

    # --- playing somewhere ---
    for app, name, verbs in ((_SPOT, "spotify", _PLAYV), (_YT, "youtube", rf"(?:{_PLAYV}|{_DIKHAO})")):
        for pat in (rf"{app} {_PP} (?P<q>.+?) {verbs}",
                    rf"(?P<q>.+?) {app} {_PP} {verbs}",
                    rf"(?P<q>.+?) {verbs} {app} {_PP}",
                    rf"{app} {_PP} {verbs} (?P<q>.+)"):
            m = _f(pat, s)
            if not m:
                continue
            raw = m.group("q")
            general = _generic(raw)
            if general:
                # "youtube pe gaana lagao" names no video: the AI asks or picks.
                return f"play {general} on spotify" if name == "spotify" else None
            raw = re.sub(rf"\s+(?:(?:ka|ke|ki|wala|waala|wali|naam ka|nam ka) )?(?:{_GN}|video)(?: ko)?$", "", raw, flags=re.I)
            raw = re.sub(rf"^{_GN} (?=\S)", "", raw, flags=re.I)
            q = _music_query(raw)
            return f"play {q} on {name}" if q else None

    # --- playing, with no app named ---
    m = _f(rf"(?P<q>.+?) {_PLAYV}", s)
    if m:
        general = _generic(m.group("q"))
        if general:
            return f"play {general}{IMPLICIT}"
    m = _f(rf"(?P<q>.+?) (?:(?:ka|ke|ki|wala|waala|wali|naam ka|nam ka) )?{_GN}(?: ko)? {_PLAYV}", s) \
        or _f(rf"{_GN} (?P<q>.+?) {_PLAYV}", s)
    if m and not re.search(r"\b(?:mat|nahi|nahin|kaise|kyu|kyun)\b", m.group("q"), re.I):
        q = _music_query(m.group("q"))
        if q:
            return f"play {q}{IMPLICIT}"

    # --- in a browser: "chrome mein youtube kholo", "brave pe lofi search karo", "chrome incognito mein kholo" ---
    m = _f(rf"(?P<b>{_BROWSER})(?: browser)? (?:ko )?(?:incognito|private|inprivate)(?: mode| window| tab)?"
           rf"(?: (?:mein|me|main|mai))? {_OPENV}", s) \
        or _f(rf"(?:ek )?(?:incognito|private|inprivate)(?: mode| window| tab)?(?: (?:mein|me|main|mai))? "
              rf"(?:(?P<b>{_BROWSER})(?: browser)? )?{_OPENV}", s)
    if m:
        return f"open {m.group('b') or 'an incognito window'}" + (" in incognito" if m.group("b") else "")
    m = _f(rf"(?P<b>{_BROWSER})(?: browser)? (?:mein|me|main|mai|pe|par|per) (?P<a>.+?) {_OPENV}", s)
    if m and is_target(m.group("a").lower()):
        return f"open {m.group('a')} in {m.group('b')}"
    m = _f(rf"(?P<b>{_BROWSER})(?: browser)? (?:mein|me|main|mai|pe|par|per) (?P<q>.+?) (?:ko )?{_SEARCHV}", s)
    if m and _query(m.group("q")) and not re.search(rf"\b(?:{_PP[3:-1]})\b", m.group("q"), re.I):
        return f"search for {_query(m.group('q'))} in {m.group('b')}"

    # --- minimise, maximise, switch, open, close ---
    m = _f(rf"(?:(?P<a>.+?) (?:ko )?)?(?P<v>minimi[sz]e|maximi[sz]e) {KARO}", s)
    if m:
        a = (m.group("a") or "").strip()
        if not a or a.lower() in ("window", "ise", "isko", "ye window"):
            return f"{m.group('v')} window"
        got = _targets(a, is_target)
        return f"{m.group('v')} {got}" if got else None
    m = _f(rf"(?P<a>.+?) {_PP} (?:jao|chalo|aao|switch {KARO}|le chalo|jaao)", s)
    if m:
        got = _targets(m.group("a"), is_target)
        return f"switch to {got}" if got else None
    m = _f(rf"(?P<a>.+?) {_CLOSEV}", s) or _f(rf"{_CLOSEV} (?P<a>.+)", s)
    if m:
        got = _targets(m.group("a"), is_target)
        return f"close {got}" if got else None
    m = _f(rf"(?P<a>.+?) {_OPENV}", s) or _f(rf"(?:{_OPENV}) (?P<a>.+)", s) or _f(rf"(?P<a>.+?) (?:{_CHALAO}|{_LAGAO})", s)
    if m:
        got = _targets(m.group("a"), is_target)
        if got:
            return f"open {got}"

    # --- "Kesariya bajao": bajao is for music; chalao, lagao and sunao need a song or singer we know ---
    m = _f(rf"(?P<q>.+?) {_PLAYK}", s)
    if m:
        q = _music_query(m.group("q"))
        if q and (names.is_music(m.group("q")) or (len(q.split()) <= 6 and not _NOT_SONG.search(q))):
            return f"play {q}{IMPLICIT}"
        return None
    m = _f(rf"(?P<q>.+?) (?:{_CHALAO}|{_LAGAO}|{_SUNAO})", s)
    if m and names.is_music(m.group("q")):
        q = _music_query(m.group("q"))
        return f"play {q}{IMPLICIT}" if q else None
    # "Kesariya search karo": a web search, unless it is for something of the user's own.
    m = _f(rf"(?P<q>.+?) search {KARO}|search {KARO} (?P<q2>.+)", s)
    if m:
        raw = m.group("q") or m.group("q2")
        # A postposition left in the query names a place we don't know ("whatsapp mein Rahul search karo").
        if re.search(rf"\b(?:file|files|folder|meri|mera|mere|apna|apni|mat|nahi|{_PP[3:-1]})\b", raw, re.I):
            return None
        # A whole sentence is not a query: "flipkart kholo aur iphone search karo" has a command in it, and
        # "whatsapp rahul search karo" an app to search in. The AI works those out.
        if re.search(rf"\b(?:aur|phir|fir|and|then|{_HINDI_VERBS})\b", raw, re.I) or _starts_with_app(raw, is_target):
            return None
        q = _query(raw)
        return f"search for {q}" if q else None
    # "rahul dhundo": a search only right after an app was opened ("whatsapp kholo aur rahul dhundo", commands()).
    # Alone it may be about something lost ("chabi dhundo"), which is the AI's.
    m = _f(rf"(?P<q>.+?) (?:ko )?{_DHUNDO}", s)
    if m:
        raw = m.group("q")
        if re.search(rf"\b(?:file|files|folder|meri|mera|mere|apna|apni|mat|nahi|{_PP[3:-1]})\b", raw, re.I) \
                or re.search(rf"\b(?:aur|phir|fir|and|then|{_HINDI_VERBS})\b", raw, re.I) or _starts_with_app(raw, is_target):
            return None
        q = _query(raw)
        return f"search for {q}{AFTER_OPEN}" if q else None
    # "hello likho": typing, kept only right after an app was opened ("notepad kholo aur hello likho", commands()).
    m = _f(rf"(?P<x>.+?) (?:likho|likh do|likh de|type {KARO})", s)
    if m and not _NEG_END.search(m.group("x")) and len(m.group("x").split()) <= 12:
        return f"type {m.group('x')}"

    # --- names ---
    m = _f(r"(?:mera|apna) (?:naam|nam) (?P<q>[\w .'-]{2,40}?) hai", s)
    if m and not re.search(r"\b(?:kya|kaun|nahi|nahin|mat|kyu)\b", m.group("q"), re.I) \
            and not any(names.verb_like(w) for w in m.group("q").split()):  # "mera naam likhwana hai"
        return f"my name is {m.group('q')}"
    return None


def _variants(s: str):
    """The sentence with filler words removed, most careful first."""
    prev = None
    while prev != s:
        prev = s
        for pat in (_LEAD, _TRAIL):
            t = pat.sub("", s, count=1).strip(" ,")
            if len(t.split()) >= 2:
                s = t
    yield s
    soft = _LEAD_SOFT.sub("", s, count=1)
    if soft != s and len(soft.split()) >= 2:
        yield soft
        soft = _LEAD.sub("", soft, count=1)
        yield soft
    mid = _MID.sub("", soft)
    if mid != soft:
        yield mid


def _one(s: str, is_target: Target) -> str | None:
    if len(s) > 200:
        return None  # longer than any command, and some patterns look at every way to split it
    first = s.split(",", 1)[0].strip().lower()
    if first in ("bhai", "bhaiya", "yaar", "yar", "bro", "boss", "dost") and "," in s:
        s = s.split(",", 1)[1].strip()
    s = " ".join(s.replace(",", " , ").split()).replace(" , ", ", ")
    for v in _variants(s):
        got = _command(v, is_target)
        if got:
            return got
    return None


_SPLIT = re.compile(r"\s*,?\s+(?:aur (?:phir|fir|uske baad)|aur|phir|fir|uske baad|and then|and|then)\s+|\s*,\s*", re.I)


def commands(text: str, is_target: Target) -> list[str] | None:
    """The English commands a Hinglish or Devanagari request asks for, or None when it isn't clearly one.

    is_target(name) says whether a name is an installed app or a known site; opening, closing and
    switching need it."""
    if len(text) > MAX_TEXT:
        return None
    t = heard(" ".join(transliterate(text).split()).strip(" ,.!?"))
    if not t:
        return None
    t = _SAID.sub("", t, count=1)
    out: list[str] = []
    for sentence in [p.strip(" ,.!?") for p in re.split(r"(?<=[.?!])\s+", t)]:
        if not sentence:
            continue
        parts = [p for p in _SPLIT.split(sentence) if p and p.strip()]
        got: list[str] | None = None
        if 2 <= len(parts) <= 4:
            each = [_one(p, is_target) for p in parts]
            if all(each):
                got = [c for c in each if c]
        if got is None:
            whole = _one(sentence, is_target)
            got = [whole] if whole else None
        if got is None:
            return None
        out += got
    # "youtube kholo aur lofi bajao": what follows an open happens inside the app just opened.
    merged: list[str] = []
    for c in out:
        prev = merged[-1] if merged else ""
        if prev.startswith("open ") and " and " not in prev and (c.startswith(("search for ", "type ")) or c.endswith(IMPLICIT)):
            merged[-1] = f"{prev} and {c.removesuffix(IMPLICIT).removesuffix(AFTER_OPEN)}"
        elif c.endswith(AFTER_OPEN):
            return None  # "rahul dhundo" with no app opened before it
        else:
            merged.append(c)
    return [c.removesuffix(IMPLICIT) + " on spotify" if c.endswith(IMPLICIT) else c for c in merged] or None


_HINDI_END = re.compile(
    r"\b(?:karo|kardo|kar do|kar de|karna|kijiye|kholo|khol do|bajao|baja do|chalao|chala do|lagao|laga do|sunao|"
    r"dhundo|dhoondo|dikhao|batao|likho|rakho|roko|lo|hai|hain|tha|thi|the|hoga|hoon|hun|raha|rahe|rahi|diya|gaya|"
    r"gayi|kiya|chahiye|jao|aao|kya|nahi|nahin|kar|likh lo)$", re.I)
_HINDI_APP = re.compile(rf"^(?:google|youtube|you tube|spotify|amazon|wikipedia|maps|whatsapp|chrome) "
                        rf"(?:{_PP[3:-1]}|ko|se|ka|ki|ke)\s", re.I)
_ENGLISH_FRAME = re.compile(r"^(?:search (?:for|youtube|google|amazon|wikipedia|spotify|on|in)\b|look up|play|open|put on|"
                            r"note that|remember|remind|add|set|start|listen)\b(?! (?:karo|kar|kardo|karna|kijiye)\b)", re.I)


def sounds_hindi(text: str) -> bool:
    """A sentence built in Hindi, which an English rule must not half-match ("google pe kuch mat dhundo").
    Hindi words inside an English command ("play Kal Ho Na Ho on spotify") don't count."""
    if len(text) > MAX_TEXT:
        return False
    t = transliterate(text).strip(" ,.!?")
    if _HINDI_APP.match(t) or re.match(r"(?:note|search|google|play) (?:karo|kar do|kar lo|likho|likh lo|karna|mat|(?<=note )kar(?= ))\b", t, re.I):
        return True
    if _ENGLISH_FRAME.match(t):
        return False
    return bool(_HINDI_END.search(t)) and len(t.split()) > 1


# ------------------------------------------------------------------ stop words and closers
# One list for every word after the first: a second, overlapping list inside the repeat made the
# matcher try every way to split "bas bas bas ..." (15 seconds for 24 of them).
_STOP_WORD = (r"(?:b[au]s(?: kar(?:o| do)?)?|chup(?: karo?| ho ja(?:o)?| raho| reh)?|ruk(?:o|iye| jao?)?|r[ea]hne d[oe]|khamosh|"
              r"shant ho jao|shaant|stop karo|cancel kar(?:o| do)|chh?odo|chh?od do)")
_STOP = re.compile(rf"{_STOP_WORD}(?: (?:{_STOP_WORD}|yaar|bhai|na|please|ab|atlas|buddy|abhi))*", re.I)
MAX_CLOSER = 80  # a stop word or a closer is short
_ACK = re.compile(
    r"(?:(?:theek|thik|thek|tik) ?hai|shukriya|dhanyavaa?d|dhanyawaa?d|accha theek hai|acha theek hai|achha|accha|acha|"
    r"ok(?:ay)?|bahut (?:badhiya|accha|acha|achha)|badhiya|mast|shabash|chalo theek hai|theek|thanks|thank you|"
    r"koi baat nahi|kuch nahi|kuchh nahi)(?: (?:yaar|bhai|atlas|buddy|ji|chalo|hai|na))*", re.I)
# "band karo" on its own: stop what is playing, or stop talking.
STOP_IT = re.compile(rf"(?:ab |abhi |please |yaar |bhai ){{0,4}}(?:{_BAND}|off)[ -]?(?:kar[ -]?{_DO}|(?:ka|ker|car|kur|kr)[ -]{_DO}|"
                     r"kar de|karo|kero|karoo|kar)(?: yaar| bhai| na| please| abhi){0,4}", re.I)


def _plain(text: str) -> str:
    if len(text) > MAX_CLOSER:
        return ""
    return " ".join(re.sub(r"[^\w\s']", " ", transliterate(text)).split()).lower()


def is_stop(text: str) -> bool:
    """ "chup", "ruk ja", "bas": the Hindi ways to say "stop"."""
    return bool(_STOP.fullmatch(_plain(text)))


def is_ack(text: str) -> bool:
    """ "theek hai", "accha", "shukriya": a closer that needs no reply."""
    return bool(_ACK.fullmatch(_plain(text)))
