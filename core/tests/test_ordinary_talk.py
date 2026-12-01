"""Ordinary talk must set nothing off in the local rules: not on its own, and not as a follow-up to what Buddy just did."""

import pytest

from buddy import db
from buddy.router import context, hinglish, rules
from buddy.tools import browser

TALK = """
I love this weather|My mom is calling me|We should go out for dinner tonight|The meeting went well today|I am so tired of this
She closed the door behind her|He opened a new shop in Pune|They are playing cricket outside|I have to stop eating so much sugar
Can you believe what he said|The music at the party was too loud|I said no to the offer|I said hello to my mom|I wanted to sleep early
I told him to shut up|Close your eyes and relax|Open your mind a little|The window is open|Turn left at the next signal
Kill the lights when you leave|He killed it on stage|Let me lock the door first|I will delete that photo later|Forget about him
Forget it yaar|Never mind that|That is not what I meant|I mean honestly|I said sorry to him|We closed the deal yesterday
The chrome on this bike is shiny|A bird flew out of the window|Put the laptop on the table|Take the notes to class tomorrow
Did you lock the car|She is on the next flight|What a beautiful song that was|That song from the movie was nice|The one by the door is mine
Play with the dog for a while|Play it by ear|Play it from the beginning|Play nice with your brother|Let the kids play outside
He plays the guitar well|Stop bothering your sister|Stop it right there|Pause for a moment and think|Skip the line if you can
Remember when we went to Goa|Remind your father about the bill|Set the table please mom|Set an example for others|Add some salt to the curry
Search your bag again|Look up at the sky|Find your keys before we go|Go to your room|Go to sleep now beta|Switch to a better job
Snap out of it|Minimise your expenses|Maximise your chances|Volume one of the book is better|The brightness of the moon is amazing
Time flies so fast|Next time bring your friends|Previous owners left a mess|Last night was crazy|Again and again he does this
Once more unto the breach|Repeat after me children|Try again next year|Quit your job if you hate it|Exit through the back gate
Launch day is on Friday maybe|Start the car and wait|Run for your life|Load the dishwasher|Pull up a chair|Bring up the topic gently
My name is not important here|The name is hard to pronounce|My name was on the list|They call me the king|Spell it out for me
By the way how is your dad|By tomorrow it will be done|From the top of the hill|Version two is better|The red one looks good on you
I B M is a big company|The U S A won the match|It is o k a y|No thanks I am full|No way that is true|Nope not today|Yes that works for me
But I did not do it|But he said he would come|And then we went home|Wait for me outside|Hold on to the rail|Actually it was my fault
I asked for tea not coffee|I wanted something else|I meant tomorrow|I said good night already|I told you about the party
mujhe neend aa rahi hai|kal office jaana hai|mummy ne khana banaya hai|bahar bahut garmi hai|usne mujhe phone kiya tha
main ghar ja raha hoon|tum kab aaoge|mera dost kal aa raha hai|darwaza band kar do|khidki khol do|pankha chala do|light band ka do
AC band kar do|fridge band karo|mera muh band mat karo|dukaan band ho gayi|school kal band hai|sadak band hai|aankhein band karo
gaadi chalao dhyan se|cycle chala raha tha|paise laga do share mein|dil laga ke kaam karo|khana laga do|bistar laga do|jhadu laga do
taali bajao|ghanti baja do|seeti mat bajao|horn baja raha hai|kahani sunao na|apni baat sunao|chutkula suna do|sach bolo
mera naam kharab hai|mera naam list mein hai|mera naam galat likha hai|uska naam yaad nahi|naam mein kya rakha hai
note kar liya maine|yaad hai tumhe wo din|yaad aa rahi hai uski|timer kharab hai|awaaz aa rahi hai bahar se|awaaz mat karo bachche so rahe hain
wo wala accha tha|paise wala aadmi|sabzi wala aaya hai|chai wala bhaiya|ruk kar dekho zara|bas aa gayi kya|bus stand kahan hai
chup chap baith jao|rehne do main kar lunga na|phir se wahi baat|ek baar aur socho|dobara mat aana|wapas kab aaoge
isko mat chhedo|usko bulao jaldi|ye kya ho raha hai|wo band khatam ho gaya|band ka concert kal hai|band baja barat|bund paani ki
file delete mat karna|sab kuch khatam|computer kharab ho gaya|mera laptop band ho gaya|phone band ker do|sab band kar do|tv band kar do
nahi yaar kal milte hain|nahi mujhe nahi chahiye|arre kya baat hai|maine kaha tha na|maine bola tha usko|mera matlab wo nahi tha
Ghana is a country in Africa|my banker do not call|the car door is open|cold do you feel|a band can do that|Anuv is my cousin|Varun is coming
repeat that story to him|say that to my face|what did you say to your boss|pardon my french|come again tomorrow|tell me that is not true
""".strip().replace("\n", "|").split("|")

# What ordinary talk may lead to: nothing, or looking something up.
HARMLESS = {"current_time", "list_events", "web_search", "spotify_search"}
BEFORE = {
    "nothing": None,
    "open app": [("open_app", {"name": "notepad"})],
    "open spotify": [("open_app", {"name": "spotify"})],
    "open youtube": [("open_website", {"site": "youtube"})],
    "close app": [("close_app", {"name": "chrome"})],
    "song": [("spotify_play", {"query": "Kabira"})],
    "song search": [("spotify_search", {"query": "Kabira"})],
    "web search": [("web_search", {"query": "rahul dravid", "engine": "google"})],
    "volume": [("change_volume", {"delta": 10})],
}


@pytest.fixture(autouse=True)
def desk(monkeypatch):
    db.connect()
    db.set_setting("voice.names", [])
    db.set_setting("memory.facts", [])
    apps = {"chrome": "Google Chrome", "spotify": "Spotify", "whatsapp": "WhatsApp", "notepad": "Notepad", "word": "Word", "paint": "Paint",
            "phone link": "Phone Link", "vs code": "Visual Studio Code", "calculator": "Calculator"}
    monkeypatch.setattr(rules, "resolve_app", lambda n: {"Name": apps[n.lower()], "AppID": "x"} if n.lower() in apps else None)
    monkeypatch.setattr(rules, "_proc_names", lambda: {"chrome", "notepad", "spotify"})
    monkeypatch.setattr(rules, "_running", lambda n: n.lower() in ("chrome", "notepad", "spotify"))
    monkeypatch.setattr(browser.bridge, "ws", object())


def test_there_are_enough():
    assert len(TALK) >= 200 and len(set(TALK)) == len(TALK)


@pytest.mark.parametrize("before", list(BEFORE))
def test_ordinary_talk_does_nothing(before):
    did = []
    for text in TALK:
        for said in (text, text + ".", "Hey buddy, " + text):
            m = context.Memory()
            m.next_turn()
            if BEFORE[before]:
                m.note(BEFORE[before], ["ok"])
            m.next_turn()
            steps = context.followup(said, m)
            if steps is None:
                steps = context.redirect(rules.parse(said) or [], said, m) or context.play_here(said, m)
            if steps and not {n for n, _ in steps} <= HARMLESS:
                did.append((said, steps))
    assert not did, "; ".join(f"{a!r}: {b}" for a, b in did[::3])


def test_ordinary_talk_is_not_a_stop():
    assert [t for t in TALK if hinglish.STOP_IT.fullmatch(t) or hinglish.is_stop(t)] == []


# The commands next door must keep working, or the rules above would be easy to pass.
@pytest.mark.parametrize("text", [
    "close chrome", "open notepad", "play Kesariya", "chrome band karo", "chrome Band Ka Do", "gaana bajao", "search for cats", "volume up",
    "take a note buy milk", "my name is Priya", "lock the screen", "spotify kholo", "kitne baje hain", "pause", "next song",
])
def test_commands_still_work(text):
    assert rules.parse(text)
