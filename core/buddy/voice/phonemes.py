"""Text to Kokoro phonemes, for English, Roman Hinglish and Devanagari replies.

sherpa-onnx 2.x no longer ships espeak-ng: Kokoro reads only words in its English lexicon and skips the rest
("OOV word skipped"). Names ("Arijit", "Andheri") and Hinglish ("kya haal hai") would vanish. So Atlas writes
the phonemes itself and hands them over as GenerationConfig.phoneme_codepoints:

- English words: Kokoro's own lexicon (lexicon-us-en.txt, the misaki phoneme set it was trained on).
- Hindi in Roman letters, Hindi in Devanagari, and words the lexicon doesn't know: rules below, in the IPA that
  Kokoro's Hindi voices were trained on (espeak-ng style: ə aː iː ʈ ɖ ʰ ...).

pick_language() decides whether a reply is said by the English or the Hindi voice.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from pathlib import Path

log = logging.getLogger("buddy.phonemes")

DEVANAGARI = re.compile(r"[ऀ-ॿ]")

# ------------------------------------------------------------------ which voice

# Words that only Hinglish uses (common English words like "main", "band", "log" are left out on purpose).
HINGLISH_MARKERS = frozenset("""
hai hain hoon hun hu kya kyun kyon kyunki nahi nahin nhi mujhe tujhe tumhe humein unhe usko isko tumhara tumhari
tera teri mera meri mere apna apni apne aap aapka aapki aapke hum kuch kuchh bhi toh kar karo karna karke karte
karti kiya kiye raha rahi rahe gaya gayi gaye wala wali wale haan accha acha achha achchha theek thik thoda thodi
bahut bohot bahot abhi phir fir aur lekin matlab kaise kaisa kaisi kahan kitna kitne kitni yahan wahan mein hogi
hoga hoge sakta sakte sakti chahiye chalo yaar bhai dekho suno bolo batao bata diya liya karein karenge jao aaj
waqt baje ghanta sab sabhi koi kisi kaun isliye agar bas sirf wahi yahi yeh woh unka unki iska uska gaana gana
awaaz awaz kholo bajao chalao lagao ji shukriya dhanyavaad dhanyawad namaste zaroor zarur bilkul pakka bhaiya didi
ghar kaam baat paani khana raat subah shaam mausam hoon tha thi bhej bhejo samjha samjhe samajh pata
""".split())


def pick_language(text: str) -> str:
    """"hi" when the reply is Hindi (Devanagari) or clearly Hinglish, else "en"."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return "en"
    dev = sum(1 for c in letters if DEVANAGARI.match(c))
    if dev / len(letters) >= 0.3:
        return "hi"
    words = re.findall(r"[a-z]+", text.lower())
    if not words:
        return "en"
    marks = sum(1 for w in words if w in HINGLISH_MARKERS)
    ratio = marks / len(words)
    if len(words) <= 4:
        return "hi" if marks >= 1 and ratio >= 0.3 else "en"
    return "hi" if marks >= 2 and ratio >= 0.25 else "en"


# ------------------------------------------------------------------ Roman Hindi -> IPA

# Common words whose spelling doesn't say how they sound (nasal vowels, long vowels written short).
ROMAN_WORDS = {
    "hai": "ɦɛː", "hain": "ɦɛ̃ː", "main": "mɛ̃ː", "mein": "mẽː", "me": "meː", "nahi": "nəɦiː", "nahin": "nəɦĩː",
    "nhi": "nəɦiː", "kya": "kjaː", "kyun": "kjũː", "kyon": "kjõː", "kyunki": "kjũːki", "haan": "ɦãː", "han": "ɦãː",
    "hoon": "ɦũː", "hun": "ɦũː", "hu": "ɦũː", "accha": "əʧʰaː", "acha": "əʧʰaː", "achha": "əʧʰaː",
    "achchha": "əʧʰaː", "theek": "ʈʰiːk", "thik": "ʈʰiːk", "yahan": "jəɦãː", "wahan": "ʋəɦãː", "kahan": "kəɦãː",
    "jahan": "ʤəɦãː", "yeh": "jeː", "ye": "jeː", "woh": "ʋoː", "wo": "ʋoː", "vo": "ʋoː", "aap": "aːp",
    "hum": "ɦəm", "tum": "tʊm", "aur": "ɔːɹ", "par": "pəɹ", "pe": "peː", "se": "seː", "ko": "koː", "ki": "kiː",
    "ke": "keː", "ka": "kaː", "na": "naː", "to": "toː", "toh": "toː", "do": "doː", "ho": "ɦoː", "hi": "ɦiː",
    "bhi": "bʰiː", "ji": "ʤiː", "gaya": "ɡəjaː", "gayi": "ɡəjiː", "gaye": "ɡəjeː", "raha": "ɹəɦaː", "rahi": "ɹəɦiː",
    "rahe": "ɹəɦeː", "kuch": "kʊʧʰ", "kuchh": "kʊʧʰ", "mujhe": "mʊʤʰeː", "tujhe": "tʊʤʰeː", "bahut": "bəɦʊt",
    "bohot": "bəɦʊt", "bahot": "bəɦʊt", "abhi": "əbʰiː", "phir": "pʰɪɹ", "fir": "pʰɪɹ", "lekin": "leːkɪn",
    "matlab": "mətləb", "kaise": "kɛːseː", "kaisa": "kɛːsaː", "kaisi": "kɛːsiː",
    "chahiye": "ʧaːɦɪjeː", "namaste": "nəməsteː", "shukriya": "ʃʊkɹɪjaː", "dhanyavaad": "dʰənjəʋaːd",
    "bilkul": "bɪlkʊl", "zaroor": "zəɹuːɹ", "zarur": "zəɹuːɹ", "yaar": "jaːɹ", "bhai": "bʰaːiː", "tha": "tʰaː",
    "thi": "tʰiː", "the": "tʰeː", "sab": "səb", "kaun": "kɔːn", "aaj": "aːʤ", "kal": "kəl", "baje": "bəʤeː",
    "mausam": "mɔːsəm", "paani": "paːniː", "pani": "paːniː", "gaana": "ɡaːnaː", "gana": "ɡaːnaː",
    "awaaz": "aːʋaːz", "awaz": "aːʋaːz", "band": "bənd", "log": "loːɡ", "din": "dɪn", "ab": "əb", "jab": "ʤəb",
    "tab": "təb", "bas": "bəs", "logon": "loːɡõː", "unhe": "ʊnɦẽː", "humein": "ɦəmẽː", "tumhe": "tʊmɦẽː",
}

# Words that are also English ("to", "do", "the", "main", "band"): Hindi only next to Hindi.
AMBIGUOUS = frozenset("""main me to do ho hi the na par pe se ko ki ke ka band log din ab jab tab bas ye""".split())

_ROMAN_UNITS = [
    ("chh", "ʧʰ"), ("ksh", "kʃ"),
    ("aa", "aː"), ("ai", "ɛː"), ("au", "ɔː"), ("ee", "iː"), ("ii", "iː"), ("oo", "uː"), ("ou", "ɔː"), ("ei", "eː"),
    ("ae", "ɛː"),
    ("ch", "ʧ"), ("kh", "kʰ"), ("gh", "ɡʰ"), ("jh", "ʤʰ"), ("th", "tʰ"), ("dh", "dʰ"), ("ph", "pʰ"), ("bh", "bʰ"),
    ("sh", "ʃ"), ("ck", "k"),
    ("a", "ə"), ("i", "ɪ"), ("u", "ʊ"), ("e", "eː"), ("o", "oː"),
    ("b", "b"), ("c", "k"), ("d", "d"), ("f", "f"), ("g", "ɡ"), ("h", "ɦ"), ("j", "ʤ"), ("k", "k"), ("l", "l"),
    ("m", "m"), ("n", "n"), ("p", "p"), ("q", "k"), ("r", "ɹ"), ("s", "s"), ("t", "t"), ("v", "ʋ"), ("w", "ʋ"),
    ("x", "ks"), ("y", "j"), ("z", "z"),
]
_VOWELS = set("əaɪiʊueoɛɔ")
_FINAL_LONG = {"ə": "aː", "ɪ": "iː", "ʊ": "uː"}


def roman_to_ipa(word: str) -> str:
    """Hindi written in Roman letters ("bajao", "Kesariya", "Andheri") as IPA. Also used for names."""
    w = word.lower()
    if w in ROMAN_WORDS:
        return ROMAN_WORDS[w]
    w = re.sub(r"[^a-z]", "", w)
    out: list[str] = []
    i = 0
    while i < len(w):
        for unit, ipa in _ROMAN_UNITS:
            if w.startswith(unit, i):
                if unit == "a" and w[i + 1:i + 2] in ("o", "e"):
                    ipa = "aː"  # "bajao", "jao", "khaega": the a before another vowel is long
                # A doubled consonant is one long consonant ("accha", "pakka"), not two.
                if out and unit == w[i - len(unit):i] and ipa[0] not in _VOWELS:
                    ipa = ""
                # "h" after a vowel at the end of a word is barely said ("yeh", "wah").
                if unit == "h" and i == len(w) - 1 and out and out[-1][-1] in _VOWELS | {"ː"}:
                    ipa = ""
                out.append(ipa)
                i += len(unit)
                break
        else:
            i += 1
    out = [p for p in out if p]
    if out and out[-1] in _FINAL_LONG and len(out) > 1:
        out[-1] = _FINAL_LONG[out[-1]]  # "raha", "nahi", "kabhi": a written short vowel at the end is long
    if len(out) == 1 and out[0] in _FINAL_LONG:
        out[0] = _FINAL_LONG[out[0]]
    return _stress("".join(out))


def _stress(ipa: str) -> str:
    """Primary stress before the first vowel of a word with two or more vowels, as the voices were trained."""
    vowels = [i for i, c in enumerate(ipa) if c in _VOWELS]
    if len(vowels) < 2 or "ˈ" in ipa:
        return ipa
    return ipa[: vowels[0]] + "ˈ" + ipa[vowels[0]:]


# ------------------------------------------------------------------ Devanagari -> IPA

_D_CONS = {
    "क": "k", "ख": "kʰ", "ग": "ɡ", "घ": "ɡʰ", "ङ": "ŋ", "च": "ʧ", "छ": "ʧʰ", "ज": "ʤ", "झ": "ʤʰ", "ञ": "ɲ",
    "ट": "ʈ", "ठ": "ʈʰ", "ड": "ɖ", "ढ": "ɖʰ", "ण": "ɳ", "त": "t", "थ": "tʰ", "द": "d", "ध": "dʰ", "न": "n",
    "ऩ": "n", "प": "p", "फ": "pʰ", "ब": "b", "भ": "bʰ", "म": "m", "य": "j", "र": "ɹ", "ऱ": "ɹ", "ल": "l",
    "ळ": "l", "व": "ʋ", "श": "ʃ", "ष": "ʂ", "स": "s", "ह": "ɦ",
}
_D_NUKTA = {"क": "k", "ख": "x", "ग": "ɣ", "ज": "z", "ड": "ɽ", "ढ": "ɽʰ", "फ": "f", "य": "j"}  # with a nukta
_D_VOWEL = {"अ": "ə", "आ": "aː", "इ": "ɪ", "ई": "iː", "उ": "ʊ", "ऊ": "uː", "ऋ": "ɹɪ", "ए": "eː", "ऐ": "ɛː",
            "ओ": "oː", "औ": "ɔː", "ऑ": "ɔ", "ऍ": "ɛ", "ऎ": "e", "ऒ": "o"}
_D_SIGN = {"ा": "aː", "ि": "ɪ", "ी": "iː", "ु": "ʊ", "ू": "uː", "ृ": "ɹɪ", "े": "eː", "ै": "ɛː", "ो": "oː",
           "ौ": "ɔː", "ॉ": "ɔ", "ॅ": "ɛ", "ॆ": "e", "ॊ": "o"}
_VIRAMA, _ANUSVARA, _CANDRA, _VISARGA, _NUKTA = "्", "ं", "ँ", "ः", "़"
_NASAL_FOR = {"k": "ŋ", "ɡ": "ŋ", "ʧ": "ɲ", "ʤ": "ɲ", "ʈ": "ɳ", "ɖ": "ɳ", "t": "n", "d": "n", "p": "m", "b": "m"}


def devanagari_to_ipa(word: str) -> str:
    """One Devanagari word as IPA, with Hindi's dropped schwas ("समझना" is səməʤʰnaː, not səməʤʰənaː)."""
    w = unicodedata.normalize("NFD", word)  # a letter with a nukta is the letter and the nukta
    # Segments: ("C", ipa) consonant, ("V", ipa) vowel, ("S", ipa) an inherent schwa that may be dropped.
    segs: list[list[str]] = []
    i = 0
    while i < len(w):
        c = w[i]
        if c in _D_CONS:
            ipa = _D_CONS[c]
            if i + 1 < len(w) and w[i + 1] == _NUKTA:
                ipa = _D_NUKTA.get(c, ipa)
                i += 1
            segs.append(["C", ipa])
            nxt = w[i + 1] if i + 1 < len(w) else ""
            if nxt in _D_SIGN:
                segs.append(["V", _D_SIGN[nxt]])
                i += 1
            elif nxt == _VIRAMA:
                i += 1
            else:
                segs.append(["S", "ə"])
        elif c in _D_VOWEL:
            segs.append(["V", _D_VOWEL[c]])
        elif c in (_ANUSVARA, _CANDRA):
            segs.append(["N", c])
        elif c == _VISARGA:
            segs.append(["C", "ɦ"])
        i += 1
    # The schwa at the end of a word is not said, unless the word is one letter ("न").
    kinds = [s[0] for s in segs]
    if len(segs) > 2 and kinds[-1] == "S":
        segs[-1][1] = ""
    # Then, right to left, a schwa between a vowel+consonant and a consonant+vowel is not said either.
    for j in range(len(segs) - 2, 1, -1):
        if segs[j][0] != "S" or not segs[j][1]:
            continue
        prev_v = segs[j - 2][0] in ("V", "S") and segs[j - 2][1] and segs[j - 1][0] == "C"
        nxt_cv = j + 2 < len(segs) and segs[j + 1][0] == "C" and segs[j + 2][0] in ("V", "S") and segs[j + 2][1]
        if prev_v and nxt_cv:
            segs[j][1] = ""
    out: list[str] = []
    for k, (kind, ipa) in enumerate(segs):
        if kind == "N":
            nxt = next((s[1] for s in segs[k + 1:] if s[0] == "C"), "")
            if ipa == _ANUSVARA and nxt and _NASAL_FOR.get(nxt[0]) and (k + 1 < len(segs) and segs[k + 1][0] == "C"):
                out.append(_NASAL_FOR[nxt[0]])
            else:
                out.append("̃")
        else:
            out.append(ipa)
    return _stress("".join(out))


# ------------------------------------------------------------------ numbers

_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen " \
        "seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def number_words(n: int) -> str:
    if n < 0:
        return "minus " + number_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + number_words(n % 100))
    for size, name in ((10 ** 7, "crore"), (10 ** 5, "lakh"), (1000, "thousand")):
        if n >= size:
            return number_words(n // size) + " " + name + ("" if n % size == 0 else " " + number_words(n % size))
    return str(n)


def _spell_numbers(text: str) -> str:
    # "-5 degrees" is "minus five" (not "5-10", a range, or "COVID-19", a name).
    text = re.sub(r"(?<![\w.])[-−](?=\d)", " minus ", text)
    text = re.sub(r"(\d+):(\d\d)\b", lambda m: f"{m[1]} {'' if m[2] == '00' else ('oh ' + m[2][1] if m[2][0] == '0' else m[2])}",
                  text)
    text = re.sub(r"(\d+)\.(\d+)", lambda m: f"{m[1]} point {' '.join(m[2])}", text)
    text = re.sub(r"(?<=\d),(?=\d\d)", "", text)
    text = text.replace("%", " percent").replace("&", " and ").replace("₹", " rupees ").replace("°", " degrees ")
    # A phone number, a PNR or an ID: digit by digit, in words (bare digits are not spoken at all).
    return re.sub(r"\d+", lambda m: " " + (number_words(int(m[0])) if len(m[0]) < 10
                                           else " ".join(_ONES[int(d)] for d in m[0])) + " ", text)


# ------------------------------------------------------------------ the whole sentence

_TOKEN = re.compile(r"[ऀ-ॿ‌‍]+|[A-Za-z]+(?:'[A-Za-z]+)?|[,.!?;:—…]")
_FALLBACK = {"ɦ": "h", "ʋ": "v", "ɡ": "g", "ɳ": "n", "ʂ": "ʃ", "ɽ": "ɾ", "ɣ": "ɡ", "x": "k", "ɲ": "n", "ɛ": "e",
             "ɔ": "o", "ʈ": "t", "ɖ": "d", "ɹ": "r", "r": "ɹ", "g": "ɡ", "e": "ɛ", "o": "ɔ", "ʧ": "ʧ", "—": ","}


class Phonemizer:
    """Kokoro phonemes for a sentence. `vocab` is what the model knows (tokens.txt); `lexicon` maps English
    words to their phonemes (lexicon-us-en.txt). Both load lazily from the model folder."""

    def __init__(self, model_dir: Path | None = None, vocab: set[str] | None = None,
                 lexicon: dict[str, str] | None = None) -> None:
        self.model_dir = model_dir
        self._vocab = vocab
        self._lexicon = lexicon

    @property
    def vocab(self) -> set[str]:
        if self._vocab is None:
            self._vocab = load_vocab(self.model_dir / "tokens.txt") if self.model_dir else set()
        return self._vocab

    @property
    def lexicon(self) -> dict[str, str]:
        if self._lexicon is None:
            path = self.model_dir / "lexicon-us-en.txt" if self.model_dir else None
            self._lexicon = load_lexicon(path) if path and path.exists() else {}
        return self._lexicon

    def word(self, w: str, lang: str, hindi_near: bool) -> str:
        low = w.lower()
        if DEVANAGARI.match(w):
            return devanagari_to_ipa(w)
        if lang == "hi":
            if low in ROMAN_WORDS and (low not in AMBIGUOUS or hindi_near):
                return ROMAN_WORDS[low]
            if low in HINGLISH_MARKERS:
                return roman_to_ipa(low)
        found = self.lexicon.get(low) or (self.lexicon.get(low[:-2]) and self.lexicon[low[:-2]] + "z"
                                          if low.endswith("'s") else None)
        if found:
            return found
        if low.isupper() or (w.isupper() and 1 < len(w) <= 4):
            return " ".join(self.lexicon.get(c.lower(), c.lower()) for c in w)  # "UPI", "AC": letter by letter
        return roman_to_ipa(low)

    def sentence(self, text: str, lang: str) -> str:
        text = unicodedata.normalize("NFC", _spell_numbers(text))
        tokens = _TOKEN.findall(text)
        hindi = [bool(DEVANAGARI.match(t)) or t.lower() in HINGLISH_MARKERS for t in tokens]
        parts: list[str] = []
        for i, tok in enumerate(tokens):
            if tok in ",.!?;:—…":
                if parts:
                    parts[-1] += "," if tok == "—" else tok
                continue
            near = (i > 0 and hindi[i - 1]) or (i + 1 < len(tokens) and hindi[i + 1])
            parts.append(self.word(tok, lang, near))
        return self.clean(" ".join(p for p in parts if p))

    def clean(self, ipa: str) -> str:
        """Only symbols the model knows: a close one in place of a missing one, else nothing."""
        vocab = self.vocab
        if not vocab:
            return ipa
        out = []
        for c in ipa:
            if c in vocab:
                out.append(c)
            elif _FALLBACK.get(c) in vocab:
                out.append(_FALLBACK[c])
        return re.sub(r" {2,}", " ", "".join(out)).strip()


def load_vocab(path: Path) -> set[str]:
    """tokens.txt: one "symbol id" per line; the space symbol is a line starting with a space."""
    out: set[str] = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.rstrip("\r\n")
            if not line:
                continue
            sym = line.rsplit(" ", 1)[0] if " " in line.strip() else line.strip()
            if line.startswith(" ") and line.strip().isdigit():
                sym = " "
            if sym:
                out.add(sym)
    return out


def load_lexicon(path: Path) -> dict[str, str]:
    """lexicon-us-en.txt: a word, then its phonemes separated by spaces. The first spelling of a word wins."""
    out: dict[str, str] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) >= 2 and parts[0].lower() not in out:
                out[parts[0].lower()] = "".join(parts[1:])
    log.info("English lexicon: %d words", len(out))
    return out
