"""Hinglish and Hindi commands, misheard app names and spelled-out names, all in the local rules."""

import time

import pytest

from buddy import db
from buddy.router import hinglish, rules
from buddy.tools import browser


@pytest.fixture(autouse=True)
def fake_apps(monkeypatch):
    db.connect()
    db.set_setting("voice.names", [])
    db.set_setting("memory.facts", [])
    names = {"chrome": "Google Chrome", "spotify": "Spotify", "whatsapp": "WhatsApp", "notepad": "Notepad",
             "vs code": "Visual Studio Code", "calculator": "Calculator", "discord": "Discord"}
    monkeypatch.setattr(rules, "resolve_app",
                        lambda n: {"Name": names[n.lower()], "AppID": "x"} if n.lower() in names else None)
    monkeypatch.setattr(rules, "_proc_names", lambda: set())
    monkeypatch.setattr(rules, "_running", lambda n: False)
    monkeypatch.setattr(browser.bridge, "ws", object())


def play(q):
    return [("spotify_play", {"query": q})]


def yt(q):
    return [("web_search", {"query": q, "engine": "youtube"})]


def ytp(q):  # playing on YouTube really plays the first video (searching stays yt)
    return [("youtube_play", {"query": q})]


def google(q):
    return [("web_search", {"query": q, "engine": "google"})]


def app(n):
    return [("open_app", {"name": n})]


def media(a):
    return [("media_control", {"action": a})]


TIME = [("current_time", {})]
VOL_UP, VOL_DOWN = [("change_volume", {"delta": 10})], [("change_volume", {"delta": -10})]
DIM, BRIGHT = [("change_brightness", {"delta": -15})], [("change_brightness", {"delta": 15})]
SHOT = [("take_screenshot", {})]


def timer(d):
    return [("set_timer", {"duration": d, "label": "Timer"})]


@pytest.mark.parametrize("text,expected", [
    # open and close
    ("spotify kholo", app("spotify")), ("Spotify khol do", app("Spotify".lower())), ("chrome kholo na", app("chrome")),
    ("zara chrome kholo", app("chrome")), ("bhai whatsapp kholo", app("whatsapp")), ("Yaar, notepad khol de", app("notepad")),
    ("Hey buddy, spotify kholo please", app("spotify")), ("chrome open karo", app("chrome")),
    ("kholo chrome", app("chrome")), ("kya tum spotify khol sakte ho", app("spotify")),
    ("chrome chalu karo", app("chrome")), ("spotify app kholo", app("spotify")), ("chrome ko kholo", app("chrome")),
    ("youtube kholo", [("open_website", {"site": "youtube"})]), ("gmail kholo", [("open_website", {"site": "gmail"})]),
    ("chrome band karo", [("close_app", {"name": "chrome"})]), ("chrome band kar do", [("close_app", {"name": "chrome"})]),
    ("spotify ko band kardo yaar", [("close_app", {"name": "spotify"})]), ("spotify close karo", [("close_app", {"name": "spotify"})]),
    ("band karo notepad", [("close_app", {"name": "notepad"})]), ("youtube band karo", [("close_tabs", {"match": "youtube"})]),
    ("chrome aur notepad kholo", app("chrome") + app("notepad")), ("notepad par jao", [("focus_app", {"name": "notepad"})]),
    ("chrome minimize karo", [("minimize_window", {"app": "chrome"})]),
    ("naya tab kholo", [("new_tab", {})]), ("tab band karo", [("close_tabs", {"match": "current"})]),
    # music
    ("gaana bajao", play("some music")), ("gana chalao", play("some music")), ("ek gaana laga do", play("some music")),
    ("koi accha sa gaana sunao", play("some music")), ("music chala do yaar", play("some music")),
    ("punjabi gaane bajao", play("punjabi songs")), ("kya aap gaana baja sakte ho", play("some music")),
    ("Kesariya gaana chalao spotify pe", play("Kesariya")), ("Kesariya gaana laga do spotify pe", play("Kesariya")),
    ("spotify pe Kesariya bajao", play("Kesariya")), ("spotify par Tum Hi Ho chala do", play("Tum Hi Ho")),
    ("Kesariya bajao", play("Kesariya")), ("Kabira chalao", play("Kabira")), ("zara Kabira bajao", play("Kabira")),
    ("Arijit Singh ke gaane bajao", play("Arijit Singh")), ("mujhe Arijit Singh ka gaana sunao", play("Arijit Singh")),
    ("Arijit Singh ka Kesariya bajao", play("Kesariya by Arijit Singh")), ("Ek Ladki Ko Dekha bajao", play("Ek Ladki Ko Dekha")),
    ("Zara Zara bajao", play("Zara Zara")),
    ("youtube pe lofi bajao", ytp("lofi")), ("youtube par Kesariya ka video chalao", ytp("Kesariya")),
    ("agla gaana", media("next")), ("agla gaana bajao", media("next")), ("next song lagao", media("next")),
    ("gaana badlo", media("next")), ("pichla gaana", media("previous")), ("pichla gana chalao", media("previous")),
    ("gaana roko", media("pause")), ("gaana band karo", media("pause")), ("gaana pause karo", media("pause")),
    ("gaana rok do na", media("pause")), ("music band kar do", media("pause")), ("video roko", media("pause")),
    ("gaana phir se chalu karo", media("play")), ("resume karo", media("play")),
    # sound and screen
    ("awaaz kam karo", VOL_DOWN), ("awaz kam kar do", VOL_DOWN), ("aawaz thodi kam karo", VOL_DOWN),
    ("volume kam karo", VOL_DOWN), ("awaaz zyada karo", VOL_UP), ("awaaz badhao", VOL_UP), ("volume badha do", VOL_UP),
    ("awaaz tez karo", VOL_UP), ("awaaz 30 karo", [("set_volume", {"percent": 30})]),
    ("volume 40 kar do", [("set_volume", {"percent": 40})]), ("awaaz pachas karo", [("set_volume", {"percent": 50})]),
    ("awaaz full karo", [("set_volume", {"percent": 100})]), ("awaaz band karo", [("mute", {"on": True})]),
    ("mute karo", [("mute", {"on": True})]), ("unmute kar do", [("mute", {"on": False})]),
    ("light kam karo", DIM), ("brightness kam karo", DIM), ("brightness thodi kam kar do", DIM),
    ("screen ki roshni badhao", BRIGHT), ("brightness zyada karo", BRIGHT),
    ("brightness 70 karo", [("set_brightness", {"percent": 70})]),
    ("screenshot lo", SHOT), ("ek screenshot le lo", SHOT), ("laptop lock karo", [("lock_screen", {})]),
    # time
    ("kitne baje hain", TIME), ("kitne baje hai?", TIME), ("time kya hua hai", TIME), ("abhi time kya ho raha hai", TIME),
    ("time batao", TIME), ("aaj kya tarikh hai", TIME), ("aaj ki date kya hai", TIME), ("aaj kaun sa din hai", TIME),
    # searching
    ("youtube pe lofi search karo", yt("lofi")), ("google pe best biryani in pune search karo", google("best biryani in pune")),
    ("google par weather dhundo", google("weather")), ("lofi beats youtube pe search karo", yt("lofi beats")),
    ("youtube par search karo carryminati", yt("carryminati")), ("amazon pe headphones dhundho", [("web_search", {"query": "headphones", "engine": "amazon"})]),
    ("spotify mein Kabira search karo", [("spotify_search", {"query": "Kabira"})]), ("best laptops search karo", google("best laptops")),
    # notes, memory, timers
    ("note likho doodh lana hai", [("add_note", {"text": "doodh lana hai"})]),
    ("ek note bana lo ki kal meeting hai", [("add_note", {"text": "kal meeting hai"})]),
    ("10 minute ka timer lagao", timer("10 minutes")), ("das minute ka timer laga do", timer("10 minutes")),
    ("aadhe ghante ka timer lagao".replace("aadhe ghante", "aadha ghanta"), timer("30 minutes")),
    ("10 minute baad yaad dilana ki chai peeni hai", [("set_timer", {"duration": "10 minutes", "label": "chai peeni hai"})]),
    ("mujhe 20 minute mein dawai lene ki yaad dilana", [("set_timer", {"duration": "20 minutes", "label": "dawai lene"})]),
    ("doodh to-do list mein add karo", [("add_todo", {"text": "doodh"})]),
    ("yaad rakhna ki meri gaadi neeli hai", [("remember", {"fact": "meri gaadi neeli hai"})]),
    ("mera naam Shashwat hai", [("add_name", {"name": "Shashwat", "mine": True})]),
    # two at once
    ("spotify kholo aur Kesariya bajao", play("Kesariya")), ("youtube kholo aur lofi search karo", yt("lofi")),
    ("chrome kholo aur awaaz 30 karo", app("chrome") + [("set_volume", {"percent": 30})]),
    ("youtube kholo aur lofi bajao", ytp("lofi")), ("maine bola spotify kholo", app("spotify")),
    ("nahi, maine kaha chrome kholo", app("chrome")),
])
def test_hinglish_commands(text, expected):
    got = rules.parse(text)
    low = lambda steps: [(n, {k: (v.lower() if n == "open_app" else v) for k, v in a.items()}) for n, a in steps or []]
    assert got is not None and low(got) == low(expected)


@pytest.mark.parametrize("text,expected", [
    ("स्पॉटिफाई खोलो", app("spotify")), ("क्रोम खोलो", app("chrome")), ("क्रोम बंद करो", [("close_app", {"name": "chrome"})]),
    ("यूट्यूब खोल दो", [("open_website", {"site": "youtube"})]), ("ओपन स्पॉटिफाई", app("spotify")),
    ("गाना बजाओ", play("some music")), ("केसरिया गाना चला दो स्पॉटिफाई पे", play("kesriya")),
    ("स्पॉटिफाई पर कबीरा बजाओ", play("kabira")), ("प्ले कबीरा", play("kabira")), ("अगला गाना", media("next")), ("पिछला गाना", media("previous")),
    ("गाना रोको", media("pause")), ("आवाज़ कम करो", VOL_DOWN), ("आवाज ज्यादा करो", VOL_UP),
    ("आवाज़ ३० करो", [("set_volume", {"percent": 30})]), ("कितने बजे हैं?", TIME), ("टाइम क्या हुआ है", TIME),
    ("आज क्या तारीख है", TIME), ("यूट्यूब पे लोफी सर्च करो", yt("lophi")), ("गूगल पर मौसम ढूंढो", google("mausam")),
    ("स्क्रीनशॉट लो", SHOT), ("ब्राइटनेस कम करो", DIM), ("दस मिनट का टाइमर लगाओ", timer("10 minutes")),
    ("नोट लिखो दूध लाना है", [("add_note", {"text": "dudh lana hai"})]), ("म्यूट करो", [("mute", {"on": True})]),
    ("हे बडी, गाना बंद करो।", media("pause")),
])
def test_devanagari_commands(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("dev,roman", [
    ("प्ले वारू", "play varu"), ("अरिजीत सिंह", "arijit singh"), ("दिलजीत दोसांझ", "diljit dosanjh"), ("कबीरा", "kabira"),
    ("तुम ही हो", "tum hi ho"), ("राम", "ram"), ("करना", "karna"), ("बंद", "band"), ("ज़रा", "zara"), ("५ मिनट", "5 minute"),
    ("play कबीरा on spotify", "play kabira on spotify"), ("hello", "hello"), ("शाश्वत", "shashvat"),
    ("समय", "samay"), ("नमस्ते", "namaste"),
])
def test_transliteration(dev, roman):
    assert hinglish.transliterate(dev) == roman


@pytest.mark.parametrize("text", [
    # ordinary talk, stories, questions and complaints
    "ab sorry google mein search kar raha hai", "oh sorry google my search okay", "usne darwaza band kar diya",
    "kal maine gaana bajaya tha", "gaana mat bajao", "spotify mat kholo", "awaaz kam mat karo", "gaana kaise bajaun",
    "spotify kaise kholu", "spotify kyun nahi khul raha", "kya tumne spotify khola", "chrome band ho gaya",
    "mera dil band karo", "apni aankhein band karo", "muh band karo", "darwaza kholo", "light band karo", "pankha band karo",
    "sab kuch band karo", "fan chalao", "gaadi chalao", "AC chala do",
    "ghanti bajao", "taali bajao", "horn mat bajao", "guitar bajao", "kahani sunao", "joke sunao", "ek chutkula sunao",
    # ("news sunao" is a web answer now: tests/test_web_answer.py; "whatsapp pe Rahul search karo" searches in WhatsApp:
    # test_whatsapp_search_is_in_whatsapp below)
    "mujhe gaana sunna pasand hai", "meri chabi dhundo", "file dhundo",
    "mummy ko call karo", "Rahul ko message karo", "kal 4 baje meeting hai", "mujhe kal yaad dilana", "yaad dilana",
    "mujhe bhook lagi hai", "kya haal hai", "kaise ho", "tum kaun ho", "baarish ho rahi hai", "kal kitne baje milna hai",
    "train kitne baje hai", "india ka time kya hai america mein", "google pe kuch mat dhundo", "main so raha hoon",
    "dimag mat kha", "paise do", "chai banao", "khana lagao", "jhadu lagao", "aag lagao", "dil lagao", "band baja do barat mein yaar kal",
    "zara", "karo", "kholo", "bajao", "band", "aur", "kya", "kholo band karo", "youtube pe gaana lagao",
    "mera naam kya hai", "mera naam nahi pata", "awaaz", "note", "timer lagao", "gaane ke baare mein batao",
    "sarkar ne note band kar diye", "delete karo", "file delete karo", "sab delete kar do",
    # English that only looks a little like it
    "what is a bandh", "open the band website tomorrow maybe", "I met a guy named Karo", "the main thing is me",
    "do you know how to kar", "play the main role", "let's go to the main hall", "he is on the par list",
])
def test_unsure_hinglish_goes_to_the_ai(text):
    assert rules.parse(text) is None


def test_whatsapp_search_is_in_whatsapp():
    # It used to go to the AI (an app to search in, which the rules couldn't do); now Atlas searches WhatsApp itself.
    assert rules.parse("whatsapp pe Rahul search karo") == [("app_search", {"app": "whatsapp", "query": "Rahul"})]


@pytest.mark.parametrize("text", [
    "open chrome", "play Kesariya on spotify", "search youtube for tum hi ho", "what is the capital of France",
    "set a timer for 10 minutes", "note that the wifi password is on the fridge", "close notepad", "pause the music",
    "I was told to open a bank account", "remember my car is the blue one", "tell me a joke", "is it raining",
    "search for salt and pepper", "make me a sandwich", "main street bakery", "the band is great", "me and you",
    "how far is Pune from Mumbai", "open the file I was editing", "can you do it", "band practice at 5",
])
def test_english_is_never_read_as_hinglish(text):
    assert hinglish.commands(text, rules.is_target) is None


@pytest.mark.parametrize("text,expected", [
    ("open spotify and play Kal Ho Na Ho", play("Kal Ho Na Ho")), ("play Tera Ban Jaunga on spotify", play("Tera Ban Jaunga")),
    ("search youtube for kya mujhe pyar hai", yt("kya mujhe pyar hai")), ("search for kal ho na ho", google("kal ho na ho")),
    ("play Kya Mujhe Pyar Hai on youtube", ytp("Kya Mujhe Pyar Hai")), ("note that mummy ko call karna hai", [("add_note", {"text": "mummy ko call karna hai"})]),
])
def test_hindi_words_inside_english_commands(text, expected):
    assert rules.parse(text) == expected


# ------------------------------------------------------------------ misheard app names
@pytest.mark.parametrize("text,expected", [
    ("Open the groom.", app("chrome")), ("open crome", app("chrome")), ("open what's up", app("whatsapp")),
    ("open whats app", app("whatsapp")), ("open spot if i", app("spotify")), ("launch sportify", app("spotify")),
    ("close the groom", [("close_app", {"name": "chrome"})]), ("open note pad", app("notepad")),
    ("open vs court", app("vs code")), ("open you tube", [("open_website", {"site": "youtube"})]),
    ("groom kholo", app("chrome")), ("sportify band karo", [("close_app", {"name": "spotify"})]),
    ("play Kabira on sportify", play("Kabira")), ("open groom and set volume to 20", app("chrome") + [("set_volume", {"percent": 20})]),
    ("switch to crome", [("focus_app", {"name": "chrome"})]),
])
def test_misheard_app_names(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("text", ["what's up", "hey buddy what's up", "the groom is late", "discard the draft",
                                  "who is the groom", "groom my dog", "open the groom's suitcase"])
def test_slips_only_in_the_app_position(text):
    assert rules.parse(text) is None


def test_a_real_app_with_that_name_wins(monkeypatch):
    monkeypatch.setattr(rules, "resolve_app", lambda n: {"Name": "Groom", "AppID": "x"} if n.lower() == "groom" else None)
    assert rules.parse("open the groom") == app("groom")


# ------------------------------------------------------------------ spelled names
@pytest.mark.parametrize("text,fixed", [
    ("open Spotify and search Varu V-A-R-O-O-N.", "open Spotify and search Varoon"), ("search Varu V A R O O N", "search Varoon"),
    ("play Kabila K-A-B-I-R-A on spotify", "play Kabira on spotify"),
    ("play Kesariya by Arjit A-R-I-J-I-T Singh", "play Kesariya by Arijit Singh"),
    ("my name is Sashwat, that's S-H-A-S-H-W-A-T", "my name is Shashwat"),
    ("search Varu spelled V A R double O N", "search Varoon"),
    # nothing in the sentence sounds like the letters, or they aren't a spelling
    ("play A B C D", "play A B C D"), ("what is an A P I", "what is an A P I"), ("AC/DC Back in Black", "AC/DC Back in Black"),
    ("I a m here", "I a m here"), ("play vitamin C", "play vitamin C"), ("open chrome", "open chrome"),
])
def test_fix_spelling(text, fixed):
    assert hinglish.fix_spelling(text) == fixed


# ------------------------------------------------------------------ sentences from the owner's log, 24 Nov 2026
@pytest.mark.parametrize("text,expected", [
    ("Hey buddy, open Spotify and search Varu V-A-R-O-O-N.", [("spotify_search", {"query": "Varoon"})]),
    ("But I said open Spotify and play Varu song in Spotify.", play("Varu")),
    ("But play Huss Huss from Devjit Doshanj.", play("Hass Hass by Diljit Dosanjh")),
    ("Searching with Spotify", [("spotify_search", {"query": ""})]),
    ("Open the groom.", app("chrome")), ("what time it is", TIME),
    ("play Kabila", play("Kabira")), ("I meant open chrome", app("chrome")), ("No, I said play Kesariya", play("Kesariya")),
    ("Yes, not played correctly.", None), ("No, it didn't work.", None), ("What do you know about me?", None),
])
def test_real_sentences(text, expected):
    assert rules.parse(text) == expected


# ------------------------------------------------------------------ verbs as English speech to text writes them
@pytest.mark.parametrize("text,expected", [
    ("Chrome Band Ka Do", [("close_app", {"name": "chrome"})]), ("chrome band ker do", [("close_app", {"name": "chrome"})]),
    ("chrome bund karo", [("close_app", {"name": "chrome"})]), ("chrome bund kar-doo.", [("close_app", {"name": "chrome"})]),
    ("chrome band kar doo na", [("close_app", {"name": "chrome"})]), ("chrome bandkaro", [("close_app", {"name": "chrome"})]),
    ("chrome ko band ker do yaar", [("close_app", {"name": "chrome"})]),
    ("chrome aur notepad Band Ka Do", [("close_app", {"name": "chrome"}), ("close_app", {"name": "notepad"})]),
    ("spotify khol do", app("spotify")), ("chrome kholo na", app("chrome")), ("chrome kolo", app("chrome")), ("chrome open ker do", app("chrome")),
    ("Kesariya chala do", play("Kesariya")), ("Kesariya Kagana chalao", play("Kesariya")), ("Kagana chalao", play("some music")),
    ("Arijit Singh kagana chalao", play("Arijit Singh")), ("gana cha lao", play("some music")), ("gaana cha la do", play("some music")),
    ("Spotify pe Kesariya ba jao", play("Kesariya")), ("spotify pay Kesariya bajao", play("Kesariya")),
    ("YouTube PE lofi bajao", ytp("lofi")), ("YouTube P.E. lofi bajao", ytp("lofi")), ("YouTube p.e. Kesariya chala do", ytp("Kesariya")),
    ("gaana Band Ka Do", media("pause")), ("gaana bund karo", media("pause")), ("volume kam ka do", VOL_DOWN), ("mute ka do", [("mute", {"on": True})]),
])
def test_misheard_verbs(text, expected):
    got = rules.parse(text)
    low = lambda steps: [(n, {k: (v.lower() if n.endswith("_app") else v) for k, v in a.items()}) for n, a in steps or []]
    assert low(got) == low(expected)


@pytest.mark.parametrize("text", ["darwaza Band Ka Do", "light bund kar do", "sab kuch Band Ka Do", "open car door", "band car show",
                                  "play ka do", "close the car door", "my band can do it", "google pay kholo", "what is the ghana flag", "ka do"])
def test_misheard_verbs_still_need_a_real_thing(text):
    assert rules.parse(text) is None


@pytest.mark.parametrize("text", ["band karo", "Band Ka Do", "bund karo", "band ker do", "bandh kar doo", "ab band karo na", "bandkaro"])
def test_band_karo_alone_is_a_stop(text):
    assert hinglish.STOP_IT.fullmatch(text)


# ------------------------------------------------------------------ "play X by Y" with no app named
@pytest.mark.parametrize("text,expected", [
    ("play Hussan by Anuv Jain", play("Hussan by Anuv Jain")), ("play Hussan by Enuvjain", play("Hussan by Anuv Jain")),
    ("play Shape of You by Ed Sheeran", play("Shape of You by Ed Sheeran")), ("play Borderline by Tame Impala", play("Borderline by Tame Impala")),
    ("play something by Tame Impala", play("Tame Impala")), ("play a song by Rahul Bose", play("Rahul Bose")),
])
def test_play_by_someone(text, expected):
    assert rules.parse(text) == expected


@pytest.mark.parametrize("text", [
    "play it by ear", "play hide and seek by the river", "play a trick by calling Rahul", "play it by the rules", "play chess by the pool",
    "play the recording by Neha Shah", "play that one by the door", "play it from the beginning", "play it from the start",
    "play the song from the beginning", "play this song again from the start", "start the song over", "play from the top",
    "play it from the beginning on spotify", "play the video from the start", "play the song all over again",
])
def test_play_that_names_no_song(text):
    assert rules.parse(text) is None


# ------------------------------------------------------------------ initials
@pytest.mark.parametrize("letters,word", [
    ("I B M", "IBM"), ("U S A", "USA"), ("H D F C", "HDFC"), ("A P I", "API"), ("S B I", "SBI"), ("T V", "TV"), ("P D F", "PDF"),
    ("R I A", "Ria"), ("R A J", "Raj"), ("D E V", "Dev"), ("A N U", "Anu"), ("A M I T", "Amit"), ("V-A-R-O-O-N", "Varoon"), ("V A R double O N", "Varoon"),
])
def test_initials_stay_capital(letters, word):
    assert hinglish.spelled(letters) == word


@pytest.mark.parametrize("text,yes", [
    ("chup", True), ("ruk ja", True), ("bas", True), ("bas karo yaar", True), ("चुप", True), ("ruko ruko", True),
    ("chup karo", True), ("rehne do", True), ("theek hai", False), ("bus stop kahan hai", False), ("stop", False),
    ("ruk kar dekho", False), ("basket", False), ("bus karo", True), ("bas bas bas", True), ("chup chup ruk ja yaar bas", True), ("bas kya", False),
    ("chhodo yaar", True), ("chhod do", True), ("chodo", True), ("rehne de bhai", True), ("cancel kar do", True), ("", False),
])
def test_stop_words(text, yes):
    assert hinglish.is_stop(text) is yes


@pytest.mark.parametrize("text", ["theek hai", "ठीक है", "accha", "shukriya", "dhanyavaad buddy", "chup", "Ruk ja."])
def test_hindi_closers_need_no_reply(text):
    assert rules.is_small_talk(text)


@pytest.mark.parametrize("text", ["accha gaana bajao", "haan", "nahi", "theek nahi hai", "kya theek hai yaar sab"])
def test_not_hindi_closers(text):
    assert not rules.is_small_talk(text)


def test_fast_and_never_raises():
    for t in ["", "   ", "।", "्", "करो" * 200, "a b c d e f g h", "karo " * 100, "‍‍", "🎵 बजाओ", ", , aur aur"]:
        rules.parse(t)
        hinglish.fix_spelling(t)
        hinglish.transliterate(t)
    start = time.perf_counter()
    for _ in range(20):
        hinglish.commands("ye ek lamba sa vakya hai jo kisi command se match nahi karta yaar", lambda n: False)
    assert (time.perf_counter() - start) / 20 < 0.05
