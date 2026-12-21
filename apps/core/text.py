"""Uzbek Latin/Cyrillic handling for search and name comparison."""
import re
import unicodedata

_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "j", "з": "z", "и": "i",
    "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
    "у": "u", "ф": "f", "х": "x", "ц": "s", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "",
    "э": "e", "ю": "yu", "я": "ya", "ў": "o", "қ": "q", "ғ": "g", "ҳ": "x",
}
_APOSTROPHES = re.compile(r"[ʻʼ‘’'`´ʹ\"“”]")


def latin(text: str) -> str:
    """Lower-case plain Latin. Folds o'/ў, g'/ғ, h/x/х/ҳ, ye/e, apostrophes and accents."""
    text = unicodedata.normalize("NFC", text or "").lower()
    text = "".join(_CYR.get(ch, ch) for ch in text)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return _APOSTROPHES.sub("", text)


def name_key(name: str) -> str:
    """Two spellings of one person's name give the same key."""
    s = latin(name)
    s = re.sub(r"[^a-z0-9\s-]", " ", s).replace("-", " ")
    s = s.replace("sh", "S").replace("ch", "C").replace("kh", "x").replace("h", "x")
    s = re.sub(r"ye", "e", s)
    s = s.replace("iy", "i").replace("dj", "j")
    s = s.replace("w", "v")
    s = re.sub(r"([a-z])\1", r"\1", s)
    words = [{"ugli": "ogli", "kizi": "qizi", "kiz": "qizi", "qiz": "qizi"}.get(w, w) for w in s.split()]
    return " ".join(words)


def search_key(text: str) -> str:
    """For 'contains' search across alphabets."""
    return re.sub(r"\s+", " ", latin(text).replace("h", "x")).strip()


_LAT = [
    ("o'", "ў"), ("g'", "ғ"), ("sh", "ш"), ("ch", "ч"), ("yo", "ё"), ("yu", "ю"), ("ya", "я"), ("ye", "е"),
    ("a", "а"), ("b", "б"), ("c", "к"), ("d", "д"), ("e", "е"), ("f", "ф"), ("g", "г"), ("h", "ҳ"), ("i", "и"),
    ("j", "ж"), ("k", "к"), ("l", "л"), ("m", "м"), ("n", "н"), ("o", "о"), ("p", "п"), ("q", "қ"), ("r", "р"),
    ("s", "с"), ("t", "т"), ("u", "у"), ("v", "в"), ("w", "в"), ("x", "х"), ("y", "й"), ("z", "з"), ("'", "ъ"),
]


def to_cyrillic(text: str) -> str:
    """Suggested Cyrillic spelling of an Uzbek Latin text. A person must confirm it (x/h, э/е vary)."""
    text = re.sub("[ʻʼ‘’`´]", "'", text or "")
    out, i, start = [], 0, True
    while i < len(text):
        low = text[i:].lower()
        for lat, cyr in _LAT:
            if low.startswith(lat):
                if lat == "e" and start:
                    cyr = "э"
                src = text[i : i + len(lat)]
                if src[0].isupper():
                    cyr = cyr.upper()
                out.append(cyr)
                i += len(lat)
                start = False
                break
        else:
            start = not text[i].isalpha()
            out.append(text[i])
            i += 1
    return "".join(out)


def has_cyrillic(text: str) -> bool:
    return bool(re.search(r"[а-яёўқғҳ]", (text or "").lower()))


def initials(name: str) -> str:
    """'Karimov Alisher Botirovich' -> 'K. A. B.' (used to hide names from AI tools)."""
    return " ".join(f"{w[0].upper()}." for w in (name or "").split() if w)
