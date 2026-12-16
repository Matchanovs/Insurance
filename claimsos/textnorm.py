"""Text normalisation so that Uzbek (Latin and Cyrillic), Russian and English
words can be matched against one keyword list.

Everything is lowercased, Cyrillic is transliterated to Latin, apostrophes
(o', g', ʻ, ʼ ...) are dropped and every other non-letter becomes a space.
"""
from __future__ import annotations

import re
import unicodedata

_CYR = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "j", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "x", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sh", "ъ": "",
    "ы": "i", "ь": "", "э": "e", "ю": "yu", "я": "ya",
    # Uzbek Cyrillic letters
    "ў": "o", "қ": "q", "ғ": "g", "ҳ": "h",
}

_APOSTROPHES = "'`ʻʼ’‘´"
_NON_WORD = re.compile(r"[^a-z0-9]+")


def normalize(text: str) -> str:
    """Return a lowercase Latin-only version of ``text`` with single spaces."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKC", text).lower()
    out = []
    for ch in text:
        if ch in _APOSTROPHES:
            continue
        out.append(_CYR.get(ch, ch))
    text = "".join(out)
    # strip accents that are left (ü -> u, é -> e)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = _NON_WORD.sub(" ", text)
    return " ".join(text.split())


def contains(haystack_norm: str, keyword: str) -> bool:
    """True when the normalised keyword appears in the normalised text.

    The keyword must start at a word boundary; it may end inside a word so
    that a stem such as ``alkogol`` also matches ``alkogolli``.
    Keywords shorter than 4 letters must match a whole word.
    """
    kw = normalize(keyword)
    if not kw:
        return False
    if len(kw.replace(" ", "")) < 4:
        return re.search(rf"(?:^| ){re.escape(kw)}(?: |$)", haystack_norm) is not None
    return re.search(rf"(?:^| ){re.escape(kw)}", haystack_norm) is not None
