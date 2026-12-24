"""Parsing of the numbers and dates found in Uzbek documents and exports. Never uses float for money text."""
import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CENT = Decimal("0.01")
SPACES = re.compile(r"[\s\u00a0\u2009\u202f'’]")


class ParseError(ValueError):
    pass


def parse_decimal(value) -> Decimal:
    """'2 024 124,19', '2,024,124.19', '2024124.19', 2024124.19 (Excel number) -> Decimal('2024124.19')."""
    if isinstance(value, bool) or value is None:
        raise ParseError("Summa kiritilmagan")
    if isinstance(value, (Decimal, int)):
        number = Decimal(value)
    elif isinstance(value, float):  # Excel stores numbers as floats; repr gives the shortest exact text
        number = Decimal(repr(value))
    else:
        text = SPACES.sub("", str(value))
        text = re.sub(r"(?i)(so['‘’ʻ`]?m|sum|сўм|сум|uzs)\.?$", "", text)
        commas, dots = text.count(","), text.count(".")
        if commas and dots:
            # the last separator is the decimal one
            if text.rfind(",") > text.rfind("."):
                text = text.replace(".", "").replace(",", ".")
            else:
                text = text.replace(",", "")
        elif commas > 1 or dots > 1:
            text = text.replace(",", "").replace(".", "")
        elif commas:
            # 1,234 is ambiguous; with exactly three digits after it we cannot guess safely
            if re.fullmatch(r"-?\d{1,3},\d{3}", text):
                raise ParseError(f"Summa noaniq: «{value}». Tiyinni 2 xona bilan yozing, masalan 1234,00")
            text = text.replace(",", ".")
        if not re.fullmatch(r"-?\d+(\.\d+)?", text):
            raise ParseError(f"Summa noto'g'ri: «{value}»")
        try:
            number = Decimal(text)
        except InvalidOperation as exc:
            raise ParseError(f"Summa noto'g'ri: «{value}»") from exc
    if not number.is_finite():
        raise ParseError(f"Summa noto'g'ri: «{value}»")
    return number.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_date(value) -> date:
    """DD.MM.YYYY (also with - or /), ISO, or an Excel date cell."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    text = re.sub(r"\s*(й|y|г)\.?$", "", text)
    text = re.sub(r"[ T]\d{1,2}:\d{2}(:\d{2})?(\.\d+)?$", "", text)
    m = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", text)
    try:
        if m:
            return date(int(m[3]), int(m[2]), int(m[1]))
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
        if m:
            return date(int(m[1]), int(m[2]), int(m[3]))
    except ValueError:
        pass
    raise ParseError(f"Sana noto'g'ri: «{value}» (kerak: KK.OO.YYYY)")


def format_money(amount) -> str:
    """Decimal('2024124.19') -> '2 024 124,19'."""
    if amount is None:
        return ""
    whole, frac = f"{Decimal(amount).quantize(CENT, rounding=ROUND_HALF_UP):.2f}".split(".")
    sign = "-" if whole.startswith("-") else ""
    return f"{sign}{int(whole.lstrip('-')):,}".replace(",", " ") + f",{frac}"


def format_date(value) -> str:
    return value.strftime("%d.%m.%Y") if value else ""
