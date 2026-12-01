"""Local rules for looking things up: web answers and document summaries, in English and Hinglish.

steps(s, t) is called from rules._one: s is the lowercased sentence, t the same in the user's casing.
It returns [("web_answer", {...})] for an obvious factual or current question ("what's the weather",
"latest news", "gold price today", "who won the match", "who is Virat Kohli", "aaj ka mausam",
"kal match kisne jeeta"), [("summarize_file", {...})] for "summarize this PDF", or None. Anything less
obvious goes to the free AI, which has the same tools. Commands ("play ...", "search ...", "open ...")
are never taken here: a search stays a search.
"""

from __future__ import annotations

import re

from ..tools import research

Step = tuple[str, dict]

# A sentence that starts with a command, or names an app or site, is not a question to look up.
_ACTION = re.compile(
    r"^(?:play|open|launch|start|close|quit|search|google|look|find|put|watch|show|set|turn|add|note|remind|remember|"
    r"forget|type|write|send|call|message|take|download|install|delete|move|copy|go|switch|stop|pause|resume|mute|"
    r"unmute|lock|create|make|save|new|minimi[sz]e|maximi[sz]e|snap|visit|navigate|youtube|you tube|spotify|amazon|"
    r"github|wikipedia|maps|whatsapp|chrome|gmail|netflix|ask|tell claude|use claude|claude)\b", re.I)
_Q = r"(?:what(?:['’]?s| is| are| was| will be)|how(?:['’]?s| is| was| will be)|tell me|give me|any|do you know)"
_WHEN = (r"(?: (?:today|tomorrow|tonight|now|right now|this (?:week|weekend|morning|evening)|currently|outside|"
         r"(?:at|by|around) \d{1,2}(?::\d\d)?(?: ?[ap]\.?m\.?)?|in the (?:morning|evening|afternoon)))*")
_PLACE = r"(?: (?:in|at|for|of|near) [a-z][a-z .'-]{1,40})?"

# --- weather ------------------------------------------------------------------------------------
_WEATHER_EN = re.compile(
    rf"(?:{_Q} )?(?:the )?(?:current |today['’]?s |tomorrow['’]?s )?(?:weather|temperature|forecast|weather forecast|"
    rf"humidity|aqi|air quality)(?: like| report| update)?{_WHEN}{_PLACE}{_WHEN}|"
    rf"(?:will|is) it (?:going to )?(?:rain|snow|be (?:hot|cold|sunny|cloudy|windy|humid))(?:ing)?{_WHEN}{_PLACE}{_WHEN}|"
    rf"(?:is it|will it be) raining{_WHEN}{_PLACE}|do i need an umbrella{_WHEN}{_PLACE}{_WHEN}|"
    rf"how (?:hot|cold|warm|humid) (?:is it|will it be){_WHEN}{_PLACE}{_WHEN}", re.I)
_MAUSAM = r"(?:mausam|mosam|mausam ka haal|weather|temperature|tapman)"
_WEATHER_HI = re.compile(
    rf"(?:aaj|aj|kal|abhi|is hafte)?(?: (?:ka|ki|ke))?(?: ?(?P<p>[a-z][a-z ]{{1,25}}?) (?:ka|mein|me|main|mai))?(?: aaj ka| kal ka)? ?"
    rf"{_MAUSAM}(?: (?:kaisa|kaisi|kya|kitna|kitni))?(?: (?:hai|hoga|rahega|rahegi|hone wala hai|batao|bata do|bataiye))*|"
    rf"(?:aaj|aj|kal|abhi)? ?(?:kya )?(?:barish|baarish|baris|baarsih)(?: (?:hogi|hone wali hai|aayegi|ayegi))(?: kya)?(?: (?:aaj|kal))?|"
    rf"(?:aaj|aj|kal|abhi)? ?(?:kya (?:barish|baarish|baris) ho rahi hai|(?:barish|baarish|baris) ho rahi hai kya)(?: (?:bahar|aaj))?|"
    rf"(?:bahar|aaj|abhi)? ?(?:kitni|kitna) (?:garmi|sardi|thand|thandi)(?: hai| hogi| padegi)?(?: (?:aaj|kal|bahar))?", re.I)

# --- news ------------------------------------------------------------------------------------------
_NEWS_EN = re.compile(
    rf"(?:{_Q} )?(?:the |today['’]?s |the latest |latest |top |breaking |some )*(?:news|headlines)(?: today| now| headlines)?"
    rf"(?: (?:about|on|of|in|from|for) .{{2,60}})?|"
    rf"(?:{_Q} )?(?:the )?(?:latest|news) (?:on|about|in|with) .{{2,60}}|"
    rf"(?:the )?(?:latest )?[a-z0-9][a-z0-9 .'-]{{1,40}} (?:news|headlines)(?: today| now)?", re.I)
_NEWS_HI = re.compile(
    r"(?:aaj|aj|abhi)? ?(?:ki|ka|ke)? ?(?:taaza|taza|latest|badi|top)? ?(?:khabar|khabren|khabrein|news|samachar|headlines)"
    r"(?: (?:kya hai|kya hain|batao|bata do|sunao|suna do|dikhao|kya))*|"
    r"(?P<x>[a-z0-9][a-z0-9 .'-]{1,40}?) (?:ki|ka|ke) (?:taaza |latest |nayi |aaj ki )?(?:khabar|khabren|news|update)"
    r"(?: (?:kya hai|batao|bata do|sunao|kya))*", re.I)

# --- prices and markets ----------------------------------------------------------------------------
_PRICE_EN = re.compile(
    rf"(?:{_Q} )?(?:the )?(?:current |today['’]?s |latest |live )?(?:price|rate|cost|value) of (?:a |an |the |one )?.{{2,50}}?"
    rf"(?: in [a-z .]{{2,30}})?{_WHEN}|"
    rf"(?:{_Q} )?(?:the )?(?:today['’]?s |current |latest |live )?[a-z0-9][a-z0-9 .'-]{{1,30}} (?:price|prices|rate|rates|share price|"
    rf"stock price)(?: in [a-z .]{{2,30}})?{_WHEN}|"
    rf"(?:{_Q} )?(?:the )?(?:sensex|nifty|share market|stock market|bitcoin|gold|silver|petrol|diesel|dollar|usd)"
    rf"(?: (?:price|rate|today|now|right now|level|to inr|in rupees))+", re.I)
_PRICE_HI = re.compile(
    r"(?:aaj )?(?P<x>[a-z0-9][a-z0-9 .'-]{1,30}?) (?:ka|ki|ke) (?:aaj ka |aaj ki )?(?:price|rate|bhav|bhaav|daam|dam|keemat|kimat|"
    r"qeemat)(?: (?:kya|kitna|kitni|kitne))?(?: (?:hai|chal raha hai|chal rahi hai|ho gaya|ho gayi))?(?: aaj)?", re.I)

# --- scores and results ----------------------------------------------------------------------------
_SCORE_EN = re.compile(
    r"who (?:won|is winning|['’]?s winning|lost|will win)(?: the| in the| yesterday['’]?s| today['’]?s| last night['’]?s| last)? .{2,60}|"
    r"(?:what(?:['’]?s| is| was) )?(?:the )?(?:live |latest |final )?score(?:s)?(?: of| in| for)? .{2,60}|"
    r"(?:the )?(?:live )?(?:ipl|cricket|football|match|t20|odi|test match) (?:score|result|results|update)s?(?: today| now)?|"
    r"did [a-z][a-z .'-]{1,40} (?:win|lose|beat .{2,40})(?: the| yesterday| today| last night| .{2,40})?|"
    r"(?:what(?:['’]?s| is| was) )?(?:the )?result(?:s)? of (?:the |yesterday['’]?s |today['’]?s )?.{2,60}", re.I)
_SCORE_HI = re.compile(
    r".{0,40}\b(?:kisne|kaun|kon|kaunsi team|konsi team) (?:jeeta|jeeti|jita|jiti|jeet raha|jeet rahi|haara|hara|haari|hari)\b.{0,30}|"
    r".{2,40} (?:jeeta|jeeti|jita|jiti|haara|haari|hara|hari) kya|"
    r"(?:.{2,40} )?score (?:kya|kitna) (?:hai|hua|ho gaya|chal raha hai)|"
    r"(?:.{2,40} )?(?:match|game) (?:ka )?(?:result|natija|score) (?:kya|batao|bata do)(?: (?:hai|hua|tha|raha))?", re.I)

# --- who is ----------------------------------------------------------------------------------------
_WHO_EN = re.compile(r"(?:who(?:['’]?s| is| was| are| were)|who the hell is) (?P<x>.{2,70})", re.I)
_WHO_HI = re.compile(r"(?P<x>.{2,60}?) (?:kaun|kon) (?:hai|hain|tha|thi|the)", re.I)
# "who is calling", "who are you", "who is my wife": not a person to look up on the web.
_NOT_SOMEONE = re.compile(
    r"^(?:you|u|i|me|my|mine|your|yours|we|us|our|he|she|they|him|her|them|it|this|that|these|those|there|here|"
    r"the(?: one)? (?:best|boss|man|guy|girl|winner)? ?(?:of )?(?:my|your|us|me|you)|"
    r"calling|speaking|online|next|first|last|better|right|wrong|playing|singing|talking|texting|messaging|typing|"
    r"ye|yeh|wo|woh|vo|tum|aap|main|mai|hum|koi|"
    r"atlas|buddy|claude)\b", re.I)

# --- latest ----------------------------------------------------------------------------------------
_LATEST = re.compile(r"(?:(?:what(?:['’]?s| is| are)|which is) )?(?:the )?latest .{2,80}|.{2,60} latest(?: version| update| news| model)?",
                     re.I)

# About the user's own life or a remark, not a question for the web: "I have some news", "that's good news".
_PERSONAL = re.compile(r"^(?:i|i['’]m|im|i['’]ve|i['’]ll|i['’]d|we|my|our|that|that['’]s|thats|this|it['’]s|its|you|your|he|she|"
                       r"they|main|mai|maine|mera|meri|mere|hum|humne|tum|tumne|aap|aapne|mujhe)\b", re.I)
_NOT_NEWS = re.compile(r"\b(?:good|bad|great|sad|happy|exciting|big|no|fake) (?:news|khabar)\b", re.I)
# About someone in the conversation or the user's own things anywhere in the sentence ("the latest email from
# Ravi", "the result of my blood test", "did you win"): the words would go to search engines as they are, and
# the answer is in the user's mail or messages, or in the conversation. Those stay with the AI and its tools.
_MINE = re.compile(r"\b(?:my|mine|our|ours|your|yours|his|her|hers|their|theirs|i|i['’]m|i['’]ve|you|she|they|we|"
                   r"him|them|mera|meri|mere|hamara|hamari|hamare|tera|teri|tere|tumhara|tumhari|tumhare|aapka|aapki|"
                   r"aapke|apna|apni|apne|uska|uski|uske|unka|unki|unke|mujhe|humko|hume|tumhe|tujhe)\b", re.I)
_PRIVATE_THING = re.compile(
    r"\b(?:e-?mails?|mails?|inbox|messages?|msgs?|whatsapp|sms|texts? from|missed calls?|calls? from|voicemail|"
    r"orders?|deliver(?:y|ies)|parcel|package|resume|cv|otp|account|balance|password|appointment|meeting|calendar|"
    r"reminders?|blood test|test results?|lab report|reports? card|heart rate|blood pressure|bp|sugar level|"
    r"files?|documents?|downloads?|photos?|screenshots?|notes?|to-?dos?|alarms?|timers?)\b", re.I)
# "the result of 25 times 4" is arithmetic, not a result to look up.
_SUM = re.compile(r"\d\s*(?:times|x|\*|into|plus|\+|minus|-|divided by|by|/|multiplied by|over|percent of|% of)\s*\d", re.I)
# The question words a sentence may start with, which say nothing about whose thing it is.
_LEAD = re.compile(rf"^(?:(?:hey|ok|okay) (?:atlas|buddy),? )?(?:{_Q}|can you tell me|could you tell me|please tell me|"
                   r"do you know|tell me|let me know) ", re.I)


# "the latest from Mom", "any news from Ravi", "latest update from Priya": news from someone the user knows,
# which is in their messages or the conversation, not on the web. "the latest from ISRO" is still looked up.
_FROM_WHO = re.compile(r"\b(?:latest|news|updates?|word|anything(?: new)?|something new|heard)\b.*?\bfrom "
                       r"(?:the |my |our )?(?P<who>[a-z][a-z'’-]*)(?: (?:today|now|lately|recently|yet|so far))?$", re.I)
_FAMILY = re.compile(r"mom|mum|mummy|mommy|mother|maa|ma|mamma|dad|daddy|papa|pappa|pa|father|bhai|bhaiya|didi|di|"
                     r"sister|sis|brother|bro|wife|husband|hubby|son|daughter|beta|beti|grandma|grandpa|granny|nani|"
                     r"nana|dadi|dada|uncle|aunty|auntie|aunt|chacha|chachi|mama|mami|mausi|bua|boss|friend|friends|"
                     r"girlfriend|boyfriend|bf|gf|family|cousin|cousins|manager|colleague|colleagues|landlord|"
                     r"neighbour|neighbor|teacher|team|home|school|office", re.I)


def _from_someone(rest: str) -> bool:
    m = _FROM_WHO.search(rest)
    if not m:
        return False
    from .. import names

    who = m.group("who").lower()
    return bool(_FAMILY.fullmatch(who) or names.is_first_name(who) or _taught_name(who))


def _about_someone(s: str) -> bool:
    """True for a question about the user, a person in the conversation, or the user's own things."""
    rest = _LEAD.sub("", s)
    if re.fullmatch(r"(?:do i need an umbrella|should i (?:carry|take) an umbrella).*", rest):
        return False  # the weather, said about oneself
    return bool(_MINE.search(rest) or _PRIVATE_THING.search(rest) or _SUM.search(rest) or _from_someone(rest))
_HINDI_KAL_PAST = re.compile(r"\bkal\b.*\b(?:jeeta|jeeti|jita|jiti|haara|haari|hua|tha|thi|the|kiya)\b", re.I)
_PRICE_WORDS = {"sone": "gold", "sona": "gold", "chandi": "silver", "chaandi": "silver", "petrol": "petrol",
                "diesel": "diesel", "pyaaz": "onion", "pyaz": "onion", "tamatar": "tomato", "dollar": "dollar",
                "bitcoin": "bitcoin", "sensex": "sensex", "nifty": "nifty"}


def _ask(t: str, query: str = "") -> list[Step]:
    args = {"question": t.strip(" ,")}
    if query and query.lower() != args["question"].lower():
        args["query"] = query
    return [("web_answer", args)]


def _weather_query(s: str, t: str) -> str:
    place = research.weather_place(t)
    hi = _WEATHER_HI.fullmatch(s)
    if hi and hi.group("p") and not re.fullmatch(r"(?:aaj|kal|abhi|bahar|is hafte)", hi.group("p")):
        place = place or t[hi.start("p"):hi.end("p")].strip()
    when = "tomorrow" if re.search(r"\btomorrow\b|\bkal\b.*\b(?:hoga|hogi|rahega|rahegi|aayegi|ayegi)\b", s) else "today"
    return " ".join(x for x in ("weather", place, when) if x)


_TEAM = re.compile(r"\b(india|pakistan|australia|england|south africa|new zealand|sri lanka|bangladesh|afghanistan|"
                   r"west indies|zimbabwe|ireland|netherlands|rcb|csk|mi|kkr|srh|dc|pbks|rr|lsg|gt|team india|"
                   r"real madrid|barcelona|man(?:chester)? (?:united|city)|liverpool|arsenal|chelsea)\b", re.I)
_SPORT = re.compile(r"\b(?:match|matches|cricket|ipl|t20|t20i|odi|test match|world cup|series|toss|innings|game|final|"
                    r"semi ?final|football|hockey|kabaddi|tennis|wicket|run chase|score)\b", re.I)
# What can be won besides a match: elections, shows, awards.
_CONTEST = re.compile(r"\b(?:election|elections|chunav|poll|polls|vote|show|season|award|awards|oscar|oscars|grammy|"
                      r"trophy|cup|title|championship|league|tournament|race|grand prix|medal|olympics|contest|reality)\b",
                      re.I)
# "did you hear the news", "anyone heard the news": not news to look up.
_AUX_START = re.compile(r"^(?:did|do|does|have|has|had|can|could|will|would|should|shall|why|anyone|anybody|someone|"
                        r"somebody|everyone|everybody|nobody)\b", re.I)
# "who is at the door", "who is coming to the party", "who's up for pizza", "who's the guy in the photo".
_WHO_HERE = re.compile(r"^(?:at|in|on|to|up|out|inside|outside|behind|near|there|here|coming|going|knocking|ringing|"
                       r"sitting|standing|waiting|next|free|ready|available|online|home|awake|asleep|hungry)\b|"
                       r"\b(?:coming|going|knocking|ringing|up for|at the door|in the (?:photo|picture|pic|image|video|"
                       r"room|house|kitchen|car|call|meeting|group)|the (?:guy|girl|man|woman|person|lady|kid|boy|one) "
                       r"(?:in|on|at|with|next|who|that))\b", re.I)
_HI_PLACE = re.compile(r"(?:.* )?(?:pe|par|per|mein|me|main|ke paas|ke bahar|ke andar|ke saath|ke peeche)|"
                       r"(?:bahar|andar|ghar|ghar pe|darwaze|darwaza|door|upar|neeche|wahan|yahan|udhar|idhar|room|"
                       r"kamre|phone|call|line)(?: .*)?", re.I)
# Things whose price is looked up; "dosti ki keemat" is a saying, not a price.
_PRICED = re.compile(r"\b(?:gold|silver|sona|sone|chandi|chaandi|petrol|diesel|cng|lpg|gas|cylinder|onion|pyaaz|pyaz|"
                     r"tomato|tamatar|aloo|potato|wheat|gehu|atta|rice|chawal|dal|milk|doodh|sugar|cheeni|dollar|euro|"
                     r"pound|dirham|rupee|bitcoin|crypto|ethereum|sensex|nifty|share|shares|stock|iphone|samsung|"
                     r"oneplus|pixel|redmi|vivo|oppo|laptop|macbook|car|bike|scooter|tesla|ticket|flight|plot|flat|"
                     r"property|zameen|bhaav)\b|\d", re.I)
# Not a place: "shaadi ka mausam" (the wedding season), "pyaar ka mausam".
_NOT_WEATHER_PLACE = re.compile(r"(?:.* )?(?:shaadi|shadi|byah|pyaar|pyar|ishq|mohabbat|dil|chunav|election|exam|"
                                r"imtihan|pariksha|tyohar|tyohaar|festival|sale|cricket|ipl|shopping|holi|diwali|party|"
                                r"zindagi|life|aam|mango|season)(?: .*)?", re.I)
_TIME_HI = re.compile(r"\b(?:aaj|aj|kal|parso|abhi|ab|is baar|is bar|pichhli baar|last time)\b", re.I)


def _taught_name(x: str) -> bool:
    """A name the user taught Atlas or mentioned in a remembered fact: someone they know, not a public figure."""
    try:
        from .. import names

        known = {n.lower() for n in names.user_names() + names._fact_names()}
    except Exception:
        return False
    words = [w for w in re.split(r"[\s,]+", x.lower()) if w]
    return bool(words) and (" ".join(words) in known or (len(words) == 1 and words[0] in known))


def _score_hi(s: str, t: str) -> list[Step] | None:
    """ "kal match kisne jeeta" (cricket), "india jeeta kya", "bihar election kisne jeeta" (that election)."""
    when = "yesterday" if _HINDI_KAL_PAST.search(s) else "today"
    team = _TEAM.search(s)
    if team or _SPORT.search(s):
        return _ask(t, f"{team.group(1) if team else 'cricket'} match result {when}")
    m = re.match(r"(?P<x>.*?)\s*\b(?:kisne|kaun|kon|kaunsi team|konsi team|jeeta|jeeti|jita|jiti|haara|haari|hara|hari)\b",
                 s)
    subject = _TIME_HI.sub(" ", m.group("x") if m else "")
    subject = " ".join(w for w in subject.split() if w not in ("ka", "ki", "ke", "mein", "me", "main", "is", "us", "ye"))
    if not subject or _NOT_A_CONTEST.search(subject) or len(subject.split()) > 6:
        return None  # "kisne jeeta" alone, or "dil kisne jeeta": for the AI, with the conversation
    return _ask(t, f"{subject} winner")


# What is "won" in a saying, not a contest: "dil kisne jeeta".
_NOT_A_CONTEST = re.compile(r"\b(?:dil|dilo|pyaar|pyar|ishq|mohabbat|zindagi|bazi|baazi|ladai|jhagda|jhagde|bahas|"
                            r"behes|fight|argument|sabka|sab|kaun|kya|kisne)\b", re.I)


def web_question(s: str, t: str) -> list[Step] | None:
    """A factual or current question, obvious enough to look up without asking the AI first."""
    s = s.strip(" ?.!")
    t = t.strip(" ?.!")
    if not s or len(s) > 200 or _ACTION.match(s) or _PERSONAL.match(s) or _NOT_NEWS.search(s) or _about_someone(s):
        return None
    if _WEATHER_EN.fullmatch(s):
        return _ask(t, _weather_query(s, t))
    m = _WEATHER_HI.fullmatch(s)
    if m and research.is_weather(s) and not (m.group("p") and _NOT_WEATHER_PLACE.fullmatch(m.group("p").strip())):
        return _ask(t, _weather_query(s, t))
    if _SCORE_EN.fullmatch(s):
        d = re.match(r"did (?P<x>.+?) (?:win|lose|beat)\b", s)
        if d:
            # "did India win the match", not "did he lose his phone": a team, a name or a contest is named.
            x_t = t[d.start("x"):d.end("x")]
            if not (_TEAM.search(s) or _SPORT.search(s) or _CONTEST.search(s) or re.search(r"(?:^|\s)[A-Z]", x_t)) \
                    or _NOT_SOMEONE.match(d.group("x")) or _taught_name(d.group("x")):
                return None
        return _ask(t)
    if _SCORE_HI.fullmatch(s):
        return _score_hi(s, t)
    if _PRICE_EN.fullmatch(s):
        return _ask(t)
    m = _PRICE_HI.fullmatch(s)
    if m and not _NOT_SOMEONE.match(m.group("x")) and _PRICED.search(m.group("x")):
        item = " ".join(_PRICE_WORDS.get(w, w) for w in m.group("x").split() if w not in ("aaj", "ka", "ki", "ke"))
        return _ask(t, f"{item} price today")
    if _NEWS_EN.fullmatch(s) and not re.fullmatch(r"(?:any|some) news", s) and not _AUX_START.match(s):
        return _ask(t)
    m = _NEWS_HI.fullmatch(s)
    if m and not re.fullmatch(r"(?:kya )?(?:khabar|news)(?: hai)?", s):  # "kya khabar hai" is "what's up"
        topic = (m.group("x") or "").strip()
        return _ask(t, f"latest {topic} news".replace("  ", " ") if topic else "latest news India today")
    m = _WHO_EN.fullmatch(s)
    x = m.group("x").strip() if m else ""
    # "who is the groom" needs the conversation, not the web: after "the", a role needs more words.
    if m and not _NOT_SOMEONE.match(x) and not re.search(r"\b(?:my|me|i|you|your|us|our)\b", x) \
            and not re.fullmatch(r"(?:the|a|an|this|that) \w+", x) and not _WHO_HERE.search(x) and not _taught_name(x):
        return _ask(t)
    m = _WHO_HI.fullmatch(s)
    x = m.group("x").strip() if m else ""
    if m and not _NOT_SOMEONE.match(x) and not re.search(r"\b(?:mera|meri|mere|tera|teri|tum|aap)\b", x) \
            and not _HI_PLACE.fullmatch(x) and not _taught_name(x):
        return _ask(t, f"who is {x}")
    if _LATEST.fullmatch(s) and (s.startswith(("what", "which", "latest", "the latest")) or t.endswith("?")):
        return _ask(t)
    return None


# --- "summarize this PDF" ---------------------------------------------------------------------------
_DOC = r"(?P<k>pdf|pdf file|document|doc|file|word (?:file|document|doc)|word|docx|excel(?: file| sheet)?|spreadsheet|sheet|csv(?: file)?)"
_NEWEST = re.compile(r"\b(?:latest|newest|last|recent|just downloaded|i (?:just )?downloaded|in (?:my )?downloads|"
                     r"from (?:my )?downloads|downloads? (?:wali|wala|ki|ka|folder)|download ki|download kiya|abhi wali|"
                     r"abhi wala)\b", re.I)
# In English, "word" alone is a word ("explain the word serendipity"): a Word file is "word file/document/doc".
_DOC_EN = (r"(?P<k>pdf|pdf file|document|doc|file|word (?:file|document|doc)|docx|excel(?: file| sheet)?|spreadsheet|"
           r"sheet|csv(?: file)?)")
# Only these may follow the file: anything else ("the file structure of react", "the document with me") is
# another question, for the AI.
_DOC_TAIL = (r"(?: (?:(?:that |which )?i (?:just |have just |recently )?(?:downloaded|opened|selected|got)(?: today| now)?|"
             r"(?:in|from) (?:my |the )?downloads?(?: folder)?|on my desktop|for me|please|quickly|briefly|in short|"
             r"in (?:a few|two|three|3|2|5|five) (?:lines|sentences|points|words)|"
             r"say|says|contain|contains|mean|is about|is saying|selected|here|right now|now))*")
_SUMMARY_EN = re.compile(
    rf"(?:summari[sz]e|give me (?:a |the )?(?:quick |short )?summary of|(?:a |the )?(?:quick |short )?summary of|"
    rf"what(?:['’]?s| is) in|what does|tell me what(?:['’]?s| is) in|explain|go through)"
    rf"(?: (?:this|that|the|my|the selected|this selected|the latest|the newest|the last|my latest|my newest|my last))+ "
    rf"{_DOC_EN}{_DOC_TAIL}", re.I)
_SUMMARY_HI = re.compile(
    rf"(?:(?:ye|yeh|is|iss|us|wo|woh|meri|mera|download ki hui|download wali|abhi wali|latest|nayi|last) )*{_DOC}"
    rf"(?: (?:ko|ka|ki|mein|me))? (?:summari[sz]e (?:karo|kar do|kardo)|summary (?:do|de do|batao|bata do|bolo|sunao|"
    rf"chahiye)|saar (?:batao|bata do)|kya (?:hai|likha hai) (?:batao|bata do)?|padh ke batao|padhkar batao)(?: .*)?", re.I)
_KIND = {"pdf": "pdf", "pdf file": "pdf", "word": "word", "docx": "word", "excel": "excel", "spreadsheet": "excel",
         "sheet": "excel", "csv": "excel"}


def document(s: str) -> list[Step] | None:
    """ "summarize this PDF" (the file selected in File Explorer), "summarize the PDF I just downloaded"
    (the newest one in Downloads), "ye pdf summarize karo"."""
    s = s.strip(" ?.!")
    m = _SUMMARY_EN.fullmatch(s) or _SUMMARY_HI.fullmatch(s)
    if not m:
        return None
    if re.match(r"what does", s) and not re.search(r"\b(?:say|says|contain|mean)\b", s):
        return None
    k = m.group("k").lower()
    kind = _KIND.get(k.split()[0] if k.startswith(("excel", "word", "csv")) else k, "document")
    which = "newest" if _NEWEST.search(s) else "selected"
    return [("summarize_file", {"which": which, "kind": kind})]


def steps(s: str, t: str) -> list[Step] | None:
    """The hook rules._one calls."""
    return document(s) or web_question(s, t)
