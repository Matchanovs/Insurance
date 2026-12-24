"""Creates samples/fake: invented documents that look like the ones insurers receive."""
import io
import random
from pathlib import Path

import pypdfium2
from openpyxl import Workbook
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle

OUT = Path(__file__).parent / "fake"
FONTS = Path("/usr/share/fonts/truetype/liberation")
pdfmetrics.registerFont(TTFont("Serif", FONTS / "LiberationSerif-Regular.ttf"))
pdfmetrics.registerFont(TTFont("SerifBold", FONTS / "LiberationSerif-Bold.ttf"))


def pdf(draw, size=A4) -> bytes:
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=size, invariant=1)
    draw(c, *size)
    c.save()
    return out.getvalue()


def lines(c, x, y, rows, size=12, step=20):
    for row in rows:
        c.setFont("SerifBold" if row.startswith("*") else "Serif", size)
        c.drawString(x, y, row.lstrip("*"))
        y -= step
    return y


def bank_notice(c, w, h):
    lines(c, 60, h - 70, [
        "*«Namuna Bank» ATB", "Toshkent sh., Namuna ko'chasi, 1-uy", "15.03.2026 y.  № 118-04", "",
        "*Sug'urta kompaniyasiga", "", "*MA'LUMOTNOMA", "",
        "Bankimiz mijozi vafot etganligi munosabati bilan qarzdorlik haqida ma'lumot beramiz.", "",
        "Qarz oluvchi: Karimov Alisher Botirovich", "Tug'ilgan sanasi: 12.05.1978",
        "Kredit shartnomasi raqami: KR-884512", "Kredit summasi: 5 000 000,00", "Asosiy qarz: 2 000 000,00",
        "Hisoblangan foizlar: 24 124,15", "Jami qarzdorlik: 2 024 124,19", "Telefon: +998 90 123-45-67", "",
        "Bo'lim boshlig'i                         N. Namunaev"])


PEOPLE = [
    ["1", "Karimov Alisher Botirovich", "KR-884512", "12.05.1978", "5 000 000,00", "2 000 000,00", "24 124,15",
     "2 024 124,19", "901234567"],
    ["2", "Yo'ldosheva Nargiza Anvarovna", "KR-770031", "03.11.1985", "12 000 000,00", "8 450 300,50", "112 040,10",
     "8 562 340,60", "935551122"],
    ["3", "Tursunov Jahongir Olimovich", "KR-651120", "28.02.1969", "3 500 000,00", "900 000,00", "0,00",
     "900 000,00", "977001020"],
]


def bank_notice_many(c, w, h):
    y = lines(c, 50, h - 50, ["*«Namuna Bank» ATB", "20.03.2026 y.  № 121-04", "*Vafot etgan mijozlar ro'yxati"])
    table = Table([["№", "F.I.Sh.", "Shartnoma", "Tug'ilgan", "Kredit summasi", "Asosiy qarz", "Foiz", "Jami",
                    "Telefon"], *PEOPLE])
    table.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Serif", 9), ("GRID", (0, 0), (-1, -1), 0.5, "black")]))
    table.wrapOn(c, w, h)
    table.drawOn(c, 40, y - 90)


def certificate(c, w, h):
    lines(c, 60, h - 80, [
        "*ЎЗБЕКИСТОН РЕСПУБЛИКАСИ", "*ЎЛИМ ҲАҚИДА ГУВОҲНОМА", "", "Фуқаро: Каримов Алишер Ботирович", "",
        "Вафот этган санаси: 01.03.2026", "Далолатнома ёзуви № 214, санаси 03.03.2026",
        "Берилган санаси: 03.03.2026", "", "I-TN № 0123456"], size=17, step=34)


def passport(title):
    def draw(c, w, h):
        lines(c, 60, h - 80, ["*NAMUNA (haqiqiy hujjat emas)", "", f"*{title}", "", "Bu fayl faqat sinov uchun."], 16, 32)
    return draw


def picture(data: bytes, name, scan=False):
    document = pypdfium2.PdfDocument(data)
    image = document[0].render(scale=200 / 72).to_pil().convert("RGB")
    if scan:  # a slightly crooked, grainy phone photo
        image = image.rotate(0.6, fillcolor=(248, 247, 243), resample=Image.Resampling.BICUBIC)
        image = image.filter(ImageFilter.GaussianBlur(0.7))
        noise = Image.effect_noise(image.size, 14).convert("RGB")
        image = Image.blend(image, noise, 0.06)
    image.crop((0, 0, image.width, int(image.height * 0.72))).save(OUT / name, "JPEG", quality=80)


def registry():
    from datetime import date

    book = Workbook()
    sheet = book.active
    sheet.append(["Polislar reyestri"])
    sheet.append(["Polis raqami", "Shartnoma raqami", "Shartnoma sanasi", "Davr boshi", "Davr oxiri",
                  "Sug'urtalangan F.I.Sh.", "Tug'ilgan sana", "JSHSHIR", "Sug'urta puli", "Sug'urta mukofoti",
                  "To'langan sana", "Naf oluvchi", "Kredit shartnomasi"])
    good = [
        ["NM 0010001", "HS-2025/118", date(2025, 6, 10), date(2025, 6, 10), date(2026, 6, 9),
         "Karimov Alisher Botirovich", date(1978, 5, 12), "31205780000001", 5000000, 25000.5, date(2025, 6, 10),
         "«Namuna Bank» ATB", "KR-884512"],
        ["NM 0010002", "HS-2025/204", "01.09.2025", "01.09.2025", "31.08.2026", "Yo'ldosheva Nargiza Anvarovna",
         "03.11.1985", "40311850000002", "12 000 000,00", "60 000,00", "01.09.2025", "Namuna Bank ATB", "KR-770031"],
        ["NM 0010003", "HS-2025/077", "2025-04-15", "2025-04-15", "2026-04-14", "Tursunov Jahongir Olimovich",
         "28.02.1969", "", "3,500,000.00", "17500", "15.04.2025", "NAMUNA BANK", "KR-651120"],
    ]
    names = ["Rahimov Sardor", "Ismoilova Dilfuza", "Qodirov Bekzod", "Saidova Malika", "Ergashev Ulug'bek"]
    rng = random.Random(7)  # noqa: S311
    for i in range(4, 21):
        amount = rng.randrange(2, 40) * 1_000_000
        good.append([f"NM 001{i:04d}", f"HS-2025/{300 + i}", "05.10.2025", "05.10.2025", "04.10.2026",
                     f"{rng.choice(names)} {i}-namuna", "01.01.1980", "", amount, amount // 200, "05.10.2025",
                     rng.choice(["Namuna Bank ATB", "Boshqa Bank"]), f"KR-{900000 + i}"])
    for row in good:
        sheet.append(row)
    book.save(OUT / "policies.xlsx")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    (OUT / "bank_notice.pdf").write_bytes(pdf(bank_notice))
    (OUT / "bank_notice_many.pdf").write_bytes(pdf(bank_notice_many, landscape(A4)))
    picture(pdf(bank_notice), "bank_notice_scan.jpg", scan=True)
    picture(pdf(certificate), "death_certificate.jpg", scan=True)
    for name, title in (("passport_insured", "Marhumning pasporti"), ("passport_applicant", "Ariza beruvchi pasporti"),
                        ("application", "Ariza"), ("medical_death_certificate", "O'lim haqida ma'lumotnoma")):
        picture(pdf(passport(title)), f"{name}.jpg")
    registry()
