import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from claimsos.channels.email_channel import EmailChannel
from claimsos.channels.telegram_flow import (Incoming, TelegramFlow, clean_birth, clean_name, clean_passport,
                                             clean_phone, clean_policy, pinfl_birth_date)
from claimsos.web.app import create_app

from .conftest import make_email, make_image, make_pdf

PDF = "application/pdf"
PINFL = "32503900000000"            # made up: born 25.03.1990
NAME = "Karimov Aziz Anvarovich"      # made up


def buttons(outs):
    return [d for o in outs for row in o.buttons for _, d in row]


def text(outs):
    return "\n".join(o.text for o in outs)


def register(flow, chat, lang="uz", resident=True):
    flow.callback(chat, None, f"l:{lang}")
    flow.text(chat, None, NAME)
    flow.callback(chat, None, "rc:y")
    flow.phone(chat, None, "998901234567", own=True)
    flow.callback(chat, None, "res:y" if resident else "res:n")
    if resident:
        flow.text(chat, None, PINFL)
    flow.text(chat, None, "AA 1234567" if resident else "X1234567")
    return flow.text(chat, None, "25.03.1990")


def open_claim(flow, chat, policy="POL-12345678"):
    flow.callback(chat, None, "m:claim")
    return flow.text(chat, None, policy)


def basics():
    return [Incoming("ariza.pdf", make_pdf("Xarajatlarni qoplash to'g'risida ariza"), PDF, 1),
            Incoming("tashxis.pdf", make_pdf("Klinika ma'lumotnoma. Tashxis: bronxit"), PDF, 2),
            Incoming("chek.pdf", make_pdf("Fiskal chek QR 230 000"), PDF, 3)]


# ---------------------------------------------------------------- validators ----

def test_validators():
    assert clean_name(NAME) == NAME
    assert clean_name("O'ktam Xo'jayev") == "O'ktam Xo'jayev"
    assert clean_name("Каримов Азиз") == "Каримов Азиз"
    assert clean_name("Aziz") is None and clean_name("Aziz 123") is None
    assert clean_phone("90 123 45 67") == "+998 90 123 45 67"
    assert clean_phone("+998901234567") == "+998 90 123 45 67"
    assert clean_phone("12345") is None
    assert pinfl_birth_date(PINFL) == date(1990, 3, 25)
    assert pinfl_birth_date("33213900000000") is None and pinfl_birth_date("123") is None
    assert clean_passport("aa1234567", True) == "AA 1234567"
    assert clean_passport("X1234567", True) is None and clean_passport("X1234567", False) == "X1234567"
    assert clean_birth("25.03.1990") == date(1990, 3, 25) and clean_birth("31.02.1990") is None
    assert clean_policy("pol-12345678") == "POL-12345678" and clean_policy("abc") is None


# ---------------------------------------------------------------- registration ----

def test_start_offers_three_languages_then_registration(service):
    flow = TelegramFlow(service)
    outs = flow.start("1", "Ali")
    assert buttons(outs) == ["l:uz", "l:ru", "l:en"]
    assert "Assalomu" in outs[0].text and "Здравствуйте" in outs[0].text
    outs = flow.callback("1", None, "l:uz")
    assert "Til muvaffaqiyatli tanlandi: O'zbek tili" in outs[0].text
    assert "F.I.Sh" in text(outs) and "Здравствуйте" not in text(outs)


def test_registration_steps(service):
    flow = TelegramFlow(service)
    flow.callback("2", None, "l:uz")
    assert "to'liq kiritilmadi" in text(flow.text("2", None, "Aziz"))
    outs = flow.text("2", None, NAME)
    assert "Barchasi to'g'rimi?" in outs[0].text and buttons(outs) == ["rc:y", "rc:n"]
    outs = flow.callback("2", None, "rc:y")
    assert outs[0].keyboard.startswith("contact:")                      # share-phone button
    outs = flow.phone("2", None, "+998 90 000 00 00", own=False)
    assert "o'zingizning" in outs[0].text                               # someone else's contact
    outs = flow.phone("2", None, "998901234567", own=True)
    assert outs[0].keyboard == "remove" and "+998 90 123 45 67" in outs[0].text
    assert buttons(outs) == ["res:y", "res:n"]
    outs = flow.callback("2", None, "res:y")
    assert "JShShIR" in text(outs)
    assert "noto'g'ri" in text(flow.text("2", None, "12345"))
    assert "AA 1234567" in text(flow.text("2", None, PINFL))
    assert "noto'g'ri" in text(flow.text("2", None, "A1234567"))
    flow.text("2", None, "aa1234567")
    outs = flow.text("2", None, "26.03.1990")
    assert "mos kelmadi" in text(outs)                                  # differs from the PINFL date
    outs = flow.text("2", None, "25.03.1990")
    assert "Ro'yxatdan o'tish muvaffaqiyatli yakunlandi" in text(outs)
    assert "Sizga qanday yordam bera olamiz?" in text(outs) and "m:claim" in buttons(outs)
    prof = service.store.tg_profile("2")
    assert prof["full_name"] == NAME and prof["passport"] == "AA 1234567" and prof["birth_date"] == "25.03.1990"


def test_non_resident_skips_pinfl(service):
    flow = TelegramFlow(service)
    outs = register(flow, "3", resident=False)
    assert "yakunlandi" in text(outs)
    assert service.store.tg_profile("3")["pinfl"] is None


def test_profile_masks_ids(service):
    flow = TelegramFlow(service)
    register(flow, "4")
    outs = flow.callback("4", None, "m:profile")
    assert PINFL not in outs[0].text and "1234567" not in outs[0].text and "0000" in outs[0].text


def test_documents_before_registration_ask_to_register(service):
    flow = TelegramFlow(service)
    flow.callback("5", None, "l:uz")
    outs = flow.files("5", None, basics()[:1])
    assert "F.I.Sh" in text(outs)
    assert service.store.open_claim_for("telegram", "5") is None


# ---------------------------------------------------------------- claim ----

def test_full_claim_flow(service):
    flow = TelegramFlow(service)
    register(flow, "10")
    outs = flow.callback("10", None, "m:claim")
    assert "POL-12345678" in outs[0].text                                # asks for the policy number
    assert "noto'g'ri" in text(flow.text("10", None, "x"))
    outs = flow.text("10", None, "POL-12345678")
    listing = outs[0].text
    for name in ("Xarajatlarni qoplash", "hisob-ma'lumotnoma va tashxis", "retseptlar", "Laboratoriya",
                 "fiskal cheklar"):
        assert name in listing
    assert listing.count("\n1. ") == 1 and "\n5. " in listing           # one combined request

    outs = flow.files("10", None, basics())
    assert "Barcha majburiy hujjatlar yuklandi" in outs[0].text and "rv" in buttons(outs)

    outs = flow.callback("10", None, "rv")
    t = outs[0].text
    assert "Ariza beruvchi: <b>" + NAME in t and "Polis raqami: <b>POL-12345678" in t
    assert "1. Xarajatlarni qoplash to'g'risida ariza: 1 ta fayl" in t
    assert "3. Dori-darmonlar" in t and "yuklanmagan" in t and "(majburiy)" not in t
    sub = next(d for d in buttons(outs) if d.startswith("sub:"))

    outs = flow.callback("10", None, sub)
    claim = service.store.latest_claim_for("telegram", "10")
    assert "Arizangiz muvaffaqiyatli qabul qilindi" in outs[0].text and claim["ref"] in outs[0].text
    assert claim["ref"].startswith("APX-") and claim["status"] == "in_review"
    assert claim["product_id"] == "apex_claim" and claim["policy_no"] == "POL-12345678"

    assert "allaqachon yuborilgan" in text(flow.callback("10", None, sub))  # second press
    assert "Ko'rib chiqilmoqda" in text(flow.callback("10", None, "check"))
    assert "Hujjat yuborish uchun avval ariza oching" in text(flow.files("10", None, basics()[:1]))


def test_review_flags_missing_required(service):
    flow = TelegramFlow(service)
    register(flow, "11")
    open_claim(flow, "11")
    flow.files("11", None, basics()[:1])
    outs = flow.callback("11", None, "rv")
    assert "yuklanmagan (majburiy)" in outs[0].text and "majburiy hujjatlarni ham yuklang" in outs[0].text
    assert not any(d.startswith("sub:") for d in buttons(outs))
    claim = service.store.open_claim_for("telegram", "11")
    outs = flow.callback("11", None, f"sub:{claim['id']}")              # a stale button can't submit it
    assert service.store.claim(claim["id"])["status"] == "collecting" and "majburiy" in outs[0].text


def test_unsent_claim_can_be_continued(service):
    flow = TelegramFlow(service)
    register(flow, "12")
    open_claim(flow, "12")
    outs = flow.callback("12", None, "m:menu")
    outs = flow.callback("12", None, "m:claim")
    assert "yuborilmagan ariza" in outs[0].text
    cont = next(d for d in buttons(outs) if d.startswith("cont:"))
    assert "Arizani yuborishdan oldin" in text(flow.callback("12", None, cont))


def test_application_template_is_sent_when_uploaded(service):
    flow = TelegramFlow(service)
    register(flow, "13")
    outs = open_claim(flow, "13")
    assert not any(o.document for o in outs)                            # not uploaded yet: no file
    tdir = service.settings.templates_dir
    tdir.mkdir(parents=True)
    (tdir / "apex-claim-application-template.pdf").write_bytes(make_pdf("Template"))
    flow.callback("13", None, "new")
    outs = flow.text("13", None, "POL-87654321")
    assert outs[1].document.endswith("apex-claim-application-template.pdf")
    assert "to'ldiring, imzolang" in outs[1].text and "namunasi quyida" in outs[0].text


def test_unrecognised_photo_asks_type(service):
    flow = TelegramFlow(service)
    register(flow, "14")
    open_claim(flow, "14")
    outs = flow.file("14", None, "photo_1.jpg", make_image("hello world"), "image/jpeg", message_id=7)
    assert "qaysi hujjat" in outs[0].text
    tag = next(d for d in buttons(outs) if d.endswith(":receipts"))
    outs = flow.callback("14", None, tag)
    assert "saqlandi" in outs[0].text


def test_cannot_touch_other_chats_claim(service):
    flow = TelegramFlow(service)
    register(flow, "20")
    open_claim(flow, "20")
    flow.files("20", None, basics())
    claim = service.store.latest_claim_for("telegram", "20")
    fid = service.store.files(claim["id"])[0]["id"]
    register(flow, "21")
    assert flow.callback("21", None, f"t:{fid}:receipts") == []
    flow.callback("21", None, f"sub:{claim['id']}")
    assert service.store.claim(claim["id"])["status"] != "in_review"


def test_russian_chat_gets_russian_only(service):
    flow = TelegramFlow(service)
    register(flow, "30", lang="ru")
    outs = open_claim(flow, "30")
    assert "Номер полиса принят" in outs[0].text and "Polis" not in outs[0].text
    outs = flow.files("30", None, basics())
    outs = flow.callback("30", None, "rv")
    assert "Заявитель" in outs[0].text and "Ariza" not in outs[0].text


def test_album_gets_one_answer(service):
    flow = TelegramFlow(service)
    register(flow, "31")
    open_claim(flow, "31")
    items = [basics()[0], Incoming("photo_AbC.jpg", make_image("hello world"), "image/jpeg", 11)]
    outs = flow.files("31", None, items)
    assert outs[0].reply_to == 1
    assert "<b>ariza.pdf</b>: Xarajatlarni" in outs[0].text and "<b>1-rasm</b>:" in outs[0].text
    assert len(outs) == 2 and outs[1].reply_to == 11


def test_text_is_escaped_html(service):
    flow = TelegramFlow(service)
    register(flow, "32")
    open_claim(flow, "32")
    outs = flow.files("32", None, [Incoming("a<b>&c.txt", b"nothing useful here", "text/plain", 5)])
    t = text(outs)
    assert "<b>&c" not in t


# ---------------------------------------------------------------- email and dashboard ----

def test_email_does_not_offer_the_telegram_checklist(service):
    out = EmailChannel(service).process(make_email("Salom", "hujjatlar"))
    assert "Tibbiy xarajatlarni qoplash" not in out["reply"]


def test_dashboard_template_upload(service):
    c = TestClient(create_app(service, EmailChannel(service)))
    page = c.get("/checklists", auth=("admin", "secret")).text
    assert "not uploaded yet" in page or "hali yuklanmagan" in page
    r = c.post("/checklists/apex_claim/template", auth=("admin", "secret"),
               files={"file": ("form.pdf", make_pdf("Form"), PDF)}, follow_redirects=False)
    assert r.status_code == 303
    assert (service.settings.templates_dir / "apex-claim-application-template.pdf").is_file()
    r = c.post("/checklists/apex_claim/template", auth=("admin", "secret"),
               files={"file": ("x.txt", b"hello", "text/plain")})
    assert r.status_code == 400


def test_old_claim_from_before_the_rebuild_is_not_reused(service):
    flow = TelegramFlow(service)
    old = service.store.create_claim("telegram", "40", None, "vmi")
    service.store.tg_set("40", old["id"])
    register(flow, "40")
    open_claim(flow, "40")
    claim = service.store.latest_claim_for("telegram", "40")
    assert claim["id"] != old["id"] and claim["product_id"] == "apex_claim"


# ---------------------------------------------------------------- insurance type menu ----

def test_menu_asks_insurance_type_before_policy(service):
    service.settings.telegram_menu = "apex_claim,international"
    flow = TelegramFlow(service)
    register(flow, "m1")
    outs = flow.callback("m1", None, "m:claim")
    assert "sug'urta turi" in text(outs)
    assert buttons(outs)[:2] == ["pr:apex_claim", "pr:international"]
    assert "Ixtiyoriy tibbiy sug'urta" in [t for o in outs for row in o.buttons for t, _ in row]

    # a typed message or a file before choosing shows the menu again
    assert "pr:international" in buttons(flow.text("m1", None, "POL-12345678"))
    outs = flow.files("m1", None, [Incoming("chek.pdf", make_pdf("Fiskal chek"), PDF, 9)])
    assert "pr:international" in buttons(outs)
    assert service.store.open_claim_for("telegram", "m1") is None

    outs = flow.callback("m1", None, "pr:international")
    assert "polis" in text(outs).lower()
    flow.text("m1", None, "POL-12345678")
    claim = service.store.open_claim_for("telegram", "m1")
    assert claim["product_id"] == "international" and claim["policy_no"] == "POL-12345678"


def test_menu_other_type_opens_a_fresh_claim(service):
    service.settings.telegram_menu = "apex_claim,international"
    flow = TelegramFlow(service)
    register(flow, "m2")
    flow.callback("m2", None, "m:claim")
    flow.callback("m2", None, "pr:apex_claim")
    first = service.store.open_claim_for("telegram", "m2")
    flow.callback("m2", None, "new")
    flow.callback("m2", None, "pr:international")
    claim_id, _ = service.store.tg_get("m2")
    assert claim_id is not None
    # an empty unsent claim is reused, but its checklist follows the new choice
    assert service.store.claim(claim_id)["product_id"] == "international"
    assert first is not None


def test_menu_ignores_unknown_type_and_is_off_with_one_product(service):
    service.settings.telegram_menu = "apex_claim,international"
    flow = TelegramFlow(service)
    register(flow, "m3")
    outs = flow.callback("m3", None, "pr:nope")
    assert "pr:apex_claim" in buttons(outs)
    service.settings.telegram_menu = "apex_claim,missing"
    outs = flow.callback("m3", None, "m:claim")
    assert not any(b.startswith("pr:") for b in buttons(outs))
    assert "polis" in text(outs).lower()


def test_menu_setting_is_checked_on_the_dashboard(service):
    from claimsos.admin_settings import AdminSettings
    from claimsos.secretbox import SecretBox
    admin = AdminSettings(service, SecretBox(""))
    base = {"telegram_ref_prefix": "APX", "telegram_product": service.settings.telegram_product,
            "telegram_staff_chat_id": ""}
    errors, _ = admin.save("telegram", {**base, "telegram_menu": "apex_claim,typo"})
    assert errors and "typo" in errors[0]
    errors, _ = admin.save("telegram", {**base, "telegram_menu": "apex_claim, international"})
    assert errors == [] and service.settings.telegram_menu == "apex_claim, international"
    assert TelegramFlow(service).menu_products == ["apex_claim", "international"]
