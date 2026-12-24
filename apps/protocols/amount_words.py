"""Uzbek (Cyrillic) amount-in-words, matching APEX LIFE protocol style.

Example: Decimal("2024124.19") ->
  "2 024 124,19 (Икки миллион йигирма тўрт минг бир юз йигирма тўрт) сўм 19 тийин"
"""
from decimal import Decimal, ROUND_HALF_UP

ONES = ["", "бир", "икки", "уч", "тўрт", "беш", "олти", "етти", "саккиз", "тўққиз"]
TENS = ["", "ўн", "йигирма", "ўттиз", "қирқ", "эллик", "олтмиш", "етмиш", "саксон", "тўқсон"]
SCALES = [(10**12, "триллион"), (10**9, "миллиард"), (10**6, "миллион"), (10**3, "минг")]


def _under_thousand(n: int) -> list[str]:
    words = []
    h, rest = divmod(n, 100)
    if h:
        words += [ONES[h], "юз"]          # 100 -> "бир юз" (protocol style)
    t, o = divmod(rest, 10)
    if t:
        words.append(TENS[t])
    if o:
        words.append(ONES[o])
    return words


def int_to_words(n: int) -> str:
    if n == 0:
        return "нол"
    words = []
    for value, name in SCALES:
        q, n = divmod(n, value)
        if q:
            words += _under_thousand(q) + [name]
    words += _under_thousand(n)
    return " ".join(words)


def format_number(amount: Decimal) -> str:
    amount = amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole, frac = f"{amount:.2f}".split(".")
    grouped = f"{int(whole):,}".replace(",", " ")
    return f"{grouped},{frac}"


def amount_in_words(amount: Decimal) -> str:
    amount = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    whole = int(amount)
    tiyin = int((amount - whole) * 100)
    text = int_to_words(whole)
    text = text[0].upper() + text[1:]
    return f"{format_number(amount)} ({text}) сўм {tiyin:02d} тийин"
