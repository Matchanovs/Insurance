import pytest

from claimsos.checker import FileInfo, check_claim
from claimsos.classify import classify, detect_product
from claimsos.extract import extract
from claimsos.products import ChecklistError, load_products
from claimsos.replies import build_reply
from claimsos.textnorm import contains, normalize

from .conftest import HAS_OCR, ROOT, make_image, make_pdf

PRODUCTS = load_products(ROOT / "config" / "products")
VMI = PRODUCTS["vmi"]
INTL = PRODUCTS["international"]


def test_normalize_joins_scripts():
    assert normalize("ПАСПОРТ") == "pasport"
    assert normalize("Ҳисоб-варақ") == "hisob varaq"
    assert normalize("Sug'urta to‘lovi") == "sugurta tolovi"
    assert contains(normalize("Медицинская выписка, диагноз J18"), "диагноз")
    assert not contains(normalize("bosh og'rig'i"), "rx")      # short keywords need a whole word


def test_both_products_load():
    assert set(PRODUCTS) == {"vmi", "international", "apex_claim"}
    assert VMI.document("prescription").when == "medicines"
    assert INTL.document("sobriety_report").when == "driving_accident"


def test_bad_checklist_is_rejected(tmp_path):
    (tmp_path / "x.yaml").write_text("id: x\nnames: {en: X}\ndocuments:\n  - id: a\n    when: nope\n")
    with pytest.raises(ChecklistError):
        load_products(tmp_path)


@pytest.mark.parametrize("filename,text,expected", [
    ("passport.jpg", "", "passport"),
    ("IMG_0042.jpg", "ПАСПОРТ ГРАЖДАНИНА РЕСПУБЛИКИ УЗБЕКИСТАН", "passport"),
    ("scan.pdf", "Выписка из истории болезни. Диагноз: острый бронхит", "medical_report"),
    ("chek.jpg", "", "payment_proof"),
    ("doc1.pdf", "Ariza. Sug'urta to'lovi to'g'risida ariza", "application"),
    ("doc2.pdf", "Hisob-varaq: qabul 150 000, tahlil 80 000", "invoice"),
])
def test_classify(filename, text, expected):
    assert classify(VMI, filename, text)[0] == expected


def test_classify_unknown_and_multi():
    assert classify(VMI, "IMG_1.jpg", "some random words") == []
    both = classify(VMI, "polis_va_pasport.pdf", "")
    assert set(both) == {"policy", "passport"}


def test_detect_product():
    assert detect_product(PRODUCTS, "Xalqaro sug'urta bo'yicha to'lov") == "international"
    assert detect_product(PRODUCTS, "Возмещение по ДМС") == "vmi"
    assert detect_product(PRODUCTS, "Salom") is None


def _f(i, types, problems=(), dup=None):
    return FileInfo(i, f"f{i}.pdf", list(types), list(problems), dup)


def test_checker_missing_conditional_and_problems():
    files = [_f(1, ["application", "policy"]), _f(2, ["passport"], ["low_resolution"]), _f(3, [], ["unreadable"]),
             _f(4, ["invoice"], dup=1), _f(5, [])]
    r = check_claim(VMI, files, {"medicines": None})
    assert {d.id for d in r.received} == {"application", "policy", "passport"}
    assert {d.id for d in r.missing} == {"medical_report", "invoice", "payment_proof", "bank_details"}
    assert {d.id for d, _ in r.maybe_missing} == {"prescription", "pharmacy_receipt"}
    assert [f.id for f in r.problem_files] == [2, 3]
    assert [f.id for f in r.unrecognised] == [5]
    assert [f.id for f in r.duplicates] == [4]
    assert not r.complete


def test_checker_answers_change_the_list():
    base = [_f(1, [d.id]) for d in VMI.documents if not d.when]
    assert check_claim(VMI, base, {"medicines": False}).complete
    r = check_claim(VMI, base, {"medicines": True})
    assert {d.id for d in r.missing} == {"prescription", "pharmacy_receipt"}


def test_reply_is_bilingual_and_names_missing():
    r = check_claim(INTL, [_f(1, ["policy"])], {})
    text = build_reply("CLM-261216-1234", INTL, r, "uz+ru", "email")
    assert "CLM-261216-1234" in text
    assert "Yetishmayotgan hujjatlar" in text and "Недостающие документы" in text
    assert "Xorijga chiqish pasporti nusxasi" in text and "Копия загранпаспорта" in text
    assert "kompaniya tasdiqlangan tarjima" in text       # product note
    assert "Bu xabar avtomatik yuborildi" in text


def test_extract_text_pdf():
    ex = extract(make_pdf("Sug'urta polisi No 123", "Ixtiyoriy tibbiy sug'urta"), "a.pdf")
    assert ex.kind == "pdf" and "polisi" in ex.text and not ex.problems


def test_extract_problems():
    assert extract(b"", "a.pdf").problems == ["empty"]
    assert extract(b"not a pdf", "a.pdf").problems == ["unreadable"]
    assert extract(b"PK..", "a.zip").problems == ["unsupported_type"]
    small = make_image("x", size=(200, 150))
    assert "low_resolution" in extract(small, "a.png").problems


def test_extract_encrypted_pdf():
    import io
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(make_pdf("secret"))))
    w.encrypt("pw")
    buf = io.BytesIO()
    w.write(buf)
    assert extract(buf.getvalue(), "locked.pdf").problems == ["password_protected"]


@pytest.mark.skipif(not HAS_OCR, reason="tesseract not installed")
def test_ocr_photo_russian():
    img = make_image("ПАСПОРТ", "Фамилия ВАЛИЕВ", "Имя АЛИ")
    ex = extract(img, "IMG_7781.jpg", "image/jpeg")
    assert classify(VMI, "IMG_7781.jpg", ex.text)[0] == "passport"


@pytest.mark.skipif(not HAS_OCR, reason="tesseract not installed")
def test_ocr_scanned_pdf_uzbek():
    import io
    from PIL import Image
    img = Image.open(io.BytesIO(make_image("TO'LOV CHEKI", "Kassa: 0012", "Jami: 230 000 so'm")))
    buf = io.BytesIO()
    img.save(buf, "PDF")
    ex = extract(buf.getvalue(), "scan_0001.pdf")
    assert classify(VMI, "scan_0001.pdf", ex.text)[0] == "payment_proof"
