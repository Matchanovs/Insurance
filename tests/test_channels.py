import json

import pytest
from fastapi.testclient import TestClient

from claimsos.channels.email_channel import EmailChannel
from claimsos.channels.telegram_flow import TelegramFlow
from claimsos.web.app import create_app

from .conftest import make_email, make_image, make_pdf

PDF = "application/pdf"


def _all_vmi_basics():
    return [
        ("ariza.pdf", make_pdf("Sug'urta to'lovi to'g'risida ariza"), PDF),
        ("polis.pdf", make_pdf("Ixtiyoriy tibbiy sug'urta polisi No 5521"), PDF),
        ("pasport.pdf", make_pdf("Pasport AB1234567"), PDF),
        ("xulosa.pdf", make_pdf("Tibbiy xulosa. Tashxis: bronxit"), PDF),
        ("hisob.pdf", make_pdf("Hisob-varaq: qabul 150 000"), PDF),
        ("chek.pdf", make_pdf("Kassa cheki 230 000"), PDF),
        ("rekvizit.pdf", make_pdf("Bank rekvizitlari, hisob raqami 2020..."), PDF),
    ]


# ---------------------------------------------------------------- email ----

def test_email_first_message_creates_claim_and_queues_reply(service):
    ch = EmailChannel(service)
    raw = make_email("ДМС: возмещение за лечение", "Salom, hujjatlar ilova qilindi.",
                     _all_vmi_basics()[:3], msg_id="<m1@example.com>")
    out = ch.process(raw)
    assert out["action"] == "checked" and out["status"] == "outbox"   # nothing is sent by default
    claim = service.store.claim_by_ref(out["ref"])
    assert claim["product_id"] == "vmi" and claim["contact"] == "ali@example.com"
    assert "Tashxis ko'rsatilgan tibbiy xulosa" in out["reply"]       # missing
    assert "Медицинское заключение" in out["reply"]
    msgs = service.store.messages(claim["id"])
    assert [m["direction"] for m in msgs] == ["in", "out"]
    assert msgs[1]["status"] == "outbox" and out["ref"] in msgs[1]["subject"]
    assert msgs[1]["in_reply_to"] == "<m1@example.com>"


def test_email_followup_completes_claim(service):
    ch = EmailChannel(service)
    first = ch.process(make_email("ДМС выплата", "", _all_vmi_basics()[:4], msg_id="<a@x>"))
    done = []
    service.on_complete.append(done.append)
    second = ch.process(make_email(f"Re: ДМС выплата [{first['ref']}]", "", _all_vmi_basics()[4:], msg_id="<b@x>"))
    assert second["ref"] == first["ref"]
    claim = service.store.claim_by_ref(first["ref"])
    # medicines not answered by email -> listed as "if it applies"
    assert "Tegishli bo'lsa" in second["reply"] and "Shifokor retsepti" in second["reply"]
    service.set_answer(claim["id"], "medicines", False)
    res = service.check(claim["id"])
    assert res.complete and service.store.claim(claim["id"])["status"] == "complete"
    assert done and done[0]["ref"] == first["ref"]


def test_email_ref_from_another_address_starts_new_claim(service):
    ch = EmailChannel(service)
    first = ch.process(make_email("ДМС", "", _all_vmi_basics()[:2], msg_id="<r1@x>"))
    other = ch.process(make_email(f"Re: [{first['ref']}]", "", [], sender="stranger@example.com", msg_id="<r2@x>"))
    assert other["ref"] != first["ref"]
    assert "Sug'urta polisi" not in other["reply"].split("Yetishmayotgan")[0]


def test_email_without_product_asks_then_detects(service):
    ch = EmailChannel(service)
    out = ch.process(make_email("Hujjatlar", "Salom", [("IMG_1.png", make_image("hello"), "image/png")], msg_id="<c@x>"))
    assert out["action"] == "asked_product"
    assert "Xalqaro tibbiy sug'urta" in out["reply"]
    out2 = ch.process(make_email(f"Re: Hujjatlar [{out['ref']}]", "xalqaro sug'urta", [], msg_id="<d@x>"))
    assert out2["action"] == "checked"
    assert service.store.claim_by_ref(out["ref"])["product_id"] == "international"


def test_email_product_detected_from_document_text(service):
    ch = EmailChannel(service)
    att = [("doc.pdf", make_pdf("Polis strakhovaniya", "Travel insurance policy, international medical"), PDF)]
    out = ch.process(make_email("Claim", "see attached", att, msg_id="<e@x>"))
    assert service.store.claim_by_ref(out["ref"])["product_id"] == "international"


@pytest.mark.parametrize("headers,sender", [
    ({"Auto-Submitted": "auto-replied"}, "ali@example.com"),
    ({}, "mailer-daemon@mail.example"),
    ({}, "claims@insurer.example"),          # our own address: no loops
    ({"Precedence": "bulk"}, "news@shop.example"),
])
def test_email_ignores_automatic_mail(service, headers, sender):
    out = EmailChannel(service).process(make_email("Out of office", "", [], sender=sender, headers=headers, msg_id="<f@x>"))
    assert out["action"] == "ignored"
    assert service.store.list_claims() == []


def test_email_same_message_twice_is_skipped(service):
    ch = EmailChannel(service)
    raw = make_email("ДМС", "", [], msg_id="<same@x>")
    assert ch.process(raw)["action"] == "checked"
    assert ch.process(raw)["action"] == "duplicate"


def test_email_auto_reply_sends_and_limits(service, monkeypatch):
    service.settings.email_auto_reply = True
    service.settings.smtp_host = "smtp.example"
    ch = EmailChannel(service)
    sent = []
    monkeypatch.setattr(ch, "smtp_send", lambda m: sent.append(m))
    out = ch.process(make_email("ДМС", "", [], msg_id="<g1@x>"))
    assert out["status"] == "sent" and len(sent) == 1
    assert sent[0]["Auto-Submitted"] == "auto-replied" and sent[0]["In-Reply-To"] == "<g1@x>"
    for i in range(12):
        ch.process(make_email(f"ДМС [{out['ref']}]", "", [], msg_id=f"<g{i+2}@x>"))
    assert len(sent) == 10      # daily cap per address, the rest wait in the outbox


def test_duplicate_file_is_flagged(service):
    ch = EmailChannel(service)
    att = _all_vmi_basics()[:1]
    out = ch.process(make_email("ДМС", "", att + att, msg_id="<h@x>"))
    files = service.store.files(service.store.claim_by_ref(out["ref"])["id"])
    assert files[1]["duplicate_of"] == files[0]["id"]


# ------------------------------------------------------------- telegram ----

def test_telegram_full_flow(service):
    flow = TelegramFlow(service)
    chat = "777"
    outs = flow.start(chat, "Ali")
    assert [d for row in outs[0].buttons for _, d in row] == ["l:uz", "l:ru"]   # language first
    outs = flow.callback(chat, "Ali", "l:uz")
    assert any(data == "p:international" for row in outs[0].buttons for _, data in row)
    assert "Здравствуйте" not in outs[0].text                                  # one language only
    outs = flow.callback(chat, "Ali", "p:international")
    assert "Xorijga chiqish pasporti nusxasi" in outs[0].text
    claim = service.store.open_claim_for("telegram", chat)
    assert claim["product_id"] == "international"

    out = flow.file(chat, "Ali", "polis.pdf", make_pdf("Travel insurance policy"), PDF)
    assert "Sug'urta polisi" in out[0].text
    assert "ta</b> hujjat kerak" in out[0].text                                    # progress count

    out = flow.file(chat, "Ali", "photo_1.jpg", make_image("hello world"), "image/jpeg")
    assert "qaysi hujjat" in out[0].text             # not recognised -> asks with buttons
    tag = next(d for row in out[0].buttons for _, d in row if d.endswith(":passport"))
    flow.callback(chat, "Ali", tag)

    outs = flow.callback(chat, "Ali", "check")
    assert "Dori-darmon" in outs[0].text                 # asks the yes/no question first
    outs = flow.callback(chat, "Ali", "q:medicines:n")
    assert "transport" in outs[0].text                   # next question
    outs = flow.callback(chat, "Ali", "q:driving_accident:y")
    text = outs[0].text
    assert "Alkogol" in text and "Bank rekvizitlari" in text
    assert "Sug'urta polisi" in text and "✓" in text


def test_telegram_file_before_product(service):
    flow = TelegramFlow(service)
    out = flow.file("9", None, "pasport.pdf", make_pdf("Pasport"), PDF)
    assert "sug'urta turini tanlang" in out[0].text.lower()
    outs = flow.callback("9", None, "p:vmi")
    # the earlier file is recognised once the product is known
    claim = service.store.open_claim_for("telegram", "9")
    assert json.loads(service.store.files(claim["id"])[0]["doc_types"]) == ["passport"]
    assert any("Pasport yoki ID-karta" in o.text for o in outs)


def test_telegram_cannot_touch_other_chats_files(service):
    flow = TelegramFlow(service)
    flow.callback("1", None, "p:vmi")
    flow.file("1", None, "x.png", make_image("abc"), "image/png")
    fid = service.store.files(service.store.open_claim_for("telegram", "1")["id"])[0]["id"]
    assert flow.callback("2", None, f"t:{fid}:passport") == []


# ------------------------------------------------------------ dashboard ----

def _client(service, ch=None):
    return TestClient(create_app(service, ch or EmailChannel(service)))


def test_dashboard_needs_login(service):
    c = _client(service)
    assert c.get("/health").text == "ok"
    assert c.get("/").status_code == 401
    assert c.get("/", auth=("admin", "wrong")).status_code == 401
    assert c.get("/", auth=("admin", "secret")).status_code == 200


def test_dashboard_closed_without_password(service):
    service.settings.admin_password = ""
    assert _client(service).get("/", auth=("admin", "")).status_code == 503


def test_dashboard_claim_page_and_manual_type(service, monkeypatch):
    ch = EmailChannel(service)
    out = ch.process(make_email("ДМС", "", [("IMG_9.png", make_image("abc"), "image/png")], msg_id="<w@x>"))
    claim = service.store.claim_by_ref(out["ref"])
    c = _client(service, ch)
    auth = ("admin", "secret")
    page = c.get(f"/claims/{claim['id']}", auth=auth)
    assert page.status_code == 200 and out["ref"] in page.text and "not recognised" in page.text
    fid = service.store.files(claim["id"])[0]["id"]
    r = c.post(f"/files/{fid}/types", data={"types": ["passport", "policy"]}, auth=auth, follow_redirects=False)
    assert r.status_code == 303
    f = service.store.file(fid)
    assert json.loads(f["doc_types"]) == ["passport", "policy"] and f["set_by_staff"] == 1
    assert c.get(f"/files/{fid}/download", auth=auth).status_code == 200
    # cross-site form posts are refused
    r = c.post(f"/files/{fid}/types", data={"types": []}, auth=auth, headers={"origin": "https://evil.example"})
    assert r.status_code == 403


def test_dashboard_outbox_send(service, monkeypatch):
    service.settings.smtp_host = "smtp.example"
    ch = EmailChannel(service)
    sent = []
    monkeypatch.setattr(ch, "smtp_send", lambda m: sent.append(m))
    ch.process(make_email("ДМС", "", [], msg_id="<o@x>"))
    c = _client(service, ch)
    auth = ("admin", "secret")
    box = c.get("/outbox", auth=auth)
    assert "Send to ali@example.com" in box.text
    msg = service.store.outbox()[0]
    c.post(f"/messages/{msg['id']}/send", data={"body": "Edited by staff"}, auth=auth)
    assert sent and sent[0].get_content().strip() == "Edited by staff"
    assert service.store.message(msg["id"])["status"] == "sent"
    assert c.get("/checklists", auth=auth).status_code == 200


def test_telegram_russian_chat_gets_russian_only(service):
    flow = TelegramFlow(service)
    flow.callback("50", None, "l:ru")
    outs = flow.callback("50", None, "p:vmi")
    assert "Номер обращения" in outs[0].text and "Murojaat" not in outs[0].text
    outs = flow.callback("50", None, "check")
    text = "\n".join(o.text for o in outs)
    assert "Assalomu" not in text and "— — —" not in text


def test_telegram_language_guessed_from_app(service):
    flow = TelegramFlow(service)
    outs = flow.new("51", hint="ru-RU")
    assert "здравствуйте" in outs[0].text


def test_telegram_album_gets_one_answer(service):
    from claimsos.channels.telegram_flow import Incoming
    flow = TelegramFlow(service)
    flow.callback("52", None, "l:uz")
    flow.callback("52", None, "p:vmi")
    items = [
        Incoming("pasport.pdf", make_pdf("Pasport"), PDF, 10),
        Incoming("photo_AbC.jpg", make_image("hello world"), "image/jpeg", 11),
    ]
    outs = flow.files("52", None, items)
    assert outs[0].reply_to == 10
    assert "<b>pasport.pdf</b>: Pasport" in outs[0].text and "<b>1-rasm</b>: Hujjat turini aniqlay olmadik" in outs[0].text
    assert len(outs) == 2 and outs[1].reply_to == 11      # question attached to the photo
    claim = service.store.open_claim_for("telegram", "52")
    assert len(service.store.files(claim["id"])) == 2


def test_telegram_text_is_escaped_html(service):
    from claimsos.channels.telegram_flow import Incoming
    flow = TelegramFlow(service)
    flow.store.tg_set_lang("60", "uz")
    flow.choose_product("60", None, "vmi")
    outs = flow.files("60", None, [Incoming("a<b>&c.txt", b"nothing useful here", "text/plain", 5)])
    text = "\n".join(o.text for o in outs)
    assert "<b>&c" not in text and ("a&lt;b&gt;&amp;c.txt" in text or "a<b>" not in text)
