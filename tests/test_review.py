"""Staff review in the dashboard: two parts, notes sent by the bot, the data table, chat."""
import io

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from claimsos.channels.email_channel import EmailChannel
from claimsos.channels.telegram_flow import Incoming, TelegramFlow
from claimsos.web.app import create_app

from .conftest import make_email, make_image, make_pdf
from .test_telegram import basics, buttons, open_claim, register, text

AUTH = ("admin", "secret")


def client(service):
    return TestClient(create_app(service, EmailChannel(service)))


def submitted_claim(service, chat="501"):
    flow = TelegramFlow(service)
    register(flow, chat)
    open_claim(flow, chat)
    flow.files(chat, None, basics())
    claim = service.store.latest_claim_for("telegram", chat)
    flow.submit(chat, claim["id"])
    return flow, service.store.claim(claim["id"])


class FakeGemini:
    """Stands in for Gemini: answers by the file name."""
    def __init__(self):
        self.calls = 0

    def extract_data(self, filename, data, mime, text=""):
        self.calls += 1
        if filename.startswith("chek"):
            return {"fields": {"receipt_no": "123", "total_amount": 230000.0, "currency": "UZS",
                               "payment_date": "2026-12-01"},
                    "items": [{"name": "Amoksitsillin", "quantity": 2, "unit_price": 15000, "amount": 30000},
                              {"name": "Konsultatsiya", "quantity": 1, "unit_price": 200000, "amount": 200000}]}
        if filename.startswith("tashxis"):
            return {"fields": {"diagnosis": "Bronxit", "icd10": "J20", "clinic": "Test klinika",
                               "service_date": "2026-11-30", "patient_name": "Test Bemor"},
                    "items": [{"name": "Takror bo'lmasin", "quantity": 1, "unit_price": 1, "amount": 1}]}
        return {"fields": {"patient_name": "Ariza Egasi"}, "items": []}


def test_staff_note_goes_to_the_client_and_claim_reopens(service):
    flow, claim = submitted_claim(service)
    assert claim["status"] == "in_review"
    sent = []
    service.client_notifiers["telegram"] = lambda c, status, body: sent.append((c["contact"], status, body))
    assert service.set_status(claim["id"], "needs_docs", "Chek xira, qayta yuboring.") == "sent"
    assert sent[0][0] == "501" and sent[0][1] == "needs_docs" and "Chek xira" in sent[0][2]
    claim = service.store.claim(claim["id"])
    assert claim["status"] == "needs_docs" and claim["staff_note"] == "Chek xira, qayta yuboring."
    # the client sees the note and can add files and send again
    outs = flow.review("501")
    assert "Chek xira" in text(outs) and f"sub:{claim['id']}" in buttons(outs)
    flow.files("501", None, [Incoming("chek2.pdf", make_pdf("Fiskal chek QR 50 000"), "application/pdf", 9)])
    flow.submit("501", claim["id"])
    assert service.store.claim(claim["id"])["status"] == "in_review"
    assert any(m["body"].startswith("Arizangiz bo'yicha qo'shimcha hujjat kerak") for m in service.store.messages(claim["id"]))


def test_note_is_needed_and_bot_off_is_reported(service):
    _, claim = submitted_claim(service, "502")
    try:
        service.set_status(claim["id"], "needs_docs", "  ")
        raise AssertionError("needs a note")
    except ValueError:
        pass
    assert service.set_status(claim["id"], "rejected", "Polis amal qilmaydi").startswith("failed")
    last = service.store.messages(claim["id"])[-1]
    assert last["status"] == "failed" and "Polis amal qilmaydi" in last["body"]


def test_email_claim_notice_goes_to_outbox(service):
    ch = EmailChannel(service)
    out = ch.process(make_email("ДМС", "", [("IMG_1.png", make_image("abc"), "image/png")], msg_id="<r@x>"))
    claim = service.store.claim_by_ref(out["ref"])
    assert service.set_status(claim["id"], "rejected", "Test") == "outbox"
    assert service.store.outbox()[0]["address"] == claim["contact"]


def test_accepting_moves_to_part_two_and_reads_documents(service):
    _, claim = submitted_claim(service, "503")
    c = client(service)                     # the app loads AI settings first, then the fake replaces it
    service.gemini = FakeGemini()
    service.client_notifiers["telegram"] = lambda *a: None
    r = c.post(f"/claims/{claim['id']}/status", data={"status": "accepted", "notify": "1"}, auth=AUTH)
    assert r.status_code == 200 and "Mijozga bot orqali yuborildi" in r.text
    for t in __import__("threading").enumerate():
        if t.name == f"extract-{claim['id']}":
            t.join(5)
    data = service.store.claim_data(claim["id"])
    assert data["state"] == "done"
    f = data["fields"]
    assert f["diagnosis"] == "Bronxit" and f["icd10"] == "J20" and f["clinic"] == "Test klinika"
    assert f["patient_name"] == "Ariza Egasi"            # the application form comes first for the name
    assert f["total_amount"] == 230000.0 and f["receipt_no"] == "123" and f["policy_no"] == "POL-12345678"
    items = service.store.items(claim["id"])
    assert [i["name"] for i in items] == ["Amoksitsillin", "Konsultatsiya"]   # only lines from the receipt

    assert claim["ref"] not in c.get("/", auth=AUTH).text
    page = c.get("/accepted", auth=AUTH).text
    assert claim["ref"] in page and "Bronxit" in page

    # staff correct a value and a row, add a row; a re-read keeps their value
    c.post(f"/claims/{claim['id']}/data", data={"f_diagnosis": "O'tkir bronxit", "f_total_amount": "230 000"}, auth=AUTH)
    c.post(f"/items/{items[0]['id']}", data={"name": "Amoksitsillin 500", "quantity": "2", "unit_price": "15000",
                                             "amount": "30000"}, auth=AUTH)
    c.post(f"/claims/{claim['id']}/items", data={"name": "Taksi", "quantity": "1", "unit_price": "20000"}, auth=AUTH)
    c.post(f"/items/{items[1]['id']}", data={"action": "delete"}, auth=AUTH)
    service.start_extraction(claim["id"], wait=True)
    data = service.store.claim_data(claim["id"])
    assert data["fields"]["diagnosis"] == "O'tkir bronxit" and "diagnosis" in data["edited"]
    names = [i["name"] for i in service.store.items(claim["id"])]
    assert "Taksi" in names and "Amoksitsillin 500" in names     # staff rows stay

    page = c.get(f"/claims/{claim['id']}", auth=AUTH).text
    assert "Hujjatlardan olingan ma'lumotlar" in page and "Taksi" in page and "/files/" in page

    x = c.get(f"/claims/{claim['id']}/export.xlsx", auth=AUTH)
    ws = load_workbook(io.BytesIO(x.content)).active
    rows = list(ws.values)
    assert rows[0][0] == "Murojaat raqami" and any("Taksi" in [str(v) for v in r] for r in rows[1:])
    assert c.get("/accepted/export.xlsx", auth=AUTH).status_code == 200

    # part 2 status change tells the client
    got = []
    service.client_notifiers["telegram"] = lambda cl, status, body: got.append(body)
    c.post(f"/claims/{claim['id']}/status", data={"status": "paid", "note": "Kartaga o'tkazildi", "notify": "1"}, auth=AUTH)
    assert service.store.claim(claim["id"])["status"] == "paid" and "To'landi" in got[0]


def test_without_gemini_the_table_is_filled_by_hand(service):
    _, claim = submitted_claim(service, "504")
    service.gemini = None
    service.set_status(claim["id"], "accepted", notify=False)
    assert service.store.claim_data(claim["id"])["state"] == "failed"
    c = client(service)
    page = c.get("/accepted", auth=AUTH)
    assert page.status_code == 200 and claim["ref"] in page.text
    assert c.get("/accepted/export.xlsx", auth=AUTH).status_code == 200
    assert c.get(f"/claims/{claim['id']}", auth=AUTH).status_code == 200


def test_accepted_list_survives_an_odd_amount(service):
    _, claim = submitted_claim(service, "505")
    service.gemini = None
    service.set_status(claim["id"], "accepted", notify=False)
    service.store.set_claim_data(claim["id"], fields={"total_amount": "kelishilgan", "currency": "UZS"})
    assert client(service).get("/accepted", auth=AUTH).status_code == 200
    service.store.set_claim_data(claim["id"], fields={"total_amount": 1250000, "currency": "UZS"})
    assert "1 250 000.00 UZS" in client(service).get("/accepted", auth=AUTH).text


def test_chat_with_a_bot_customer(service):
    flow = TelegramFlow(service)
    register(flow, "600")
    outs = flow.text("600", None, "Salom, arizam qachon ko'rib chiqiladi?")
    assert "xodimlarimizga yetkazildi" in text(outs)
    c = client(service)
    page = c.get("/chat", auth=AUTH).text
    assert "/chat/600" in page and "yangi xabar" in page
    sent = []
    service.chat_senders["telegram"] = lambda addr, body: sent.append((addr, body))
    r = c.post("/chat/600", data={"text": "Ertaga javob beramiz <ok>"}, auth=AUTH)
    assert r.status_code == 200
    assert sent == [("600", "<b>Apex Life Insurance xodimi:</b>\nErtaga javob beramiz &lt;ok&gt;")]
    page = c.get("/chat/600", auth=AUTH).text
    assert "arizam qachon" in page and "Ertaga javob beramiz" in page
    # the passport and PINFL typed while registering are not in the chat
    assert "AA 1234567" not in page and "32503900000000" not in page
    assert c.get("/chat/999", auth=AUTH).status_code == 404


def test_panel_shows_a_bot_claim_only_after_submit(service):
    flow = TelegramFlow(service)
    register(flow, "700")
    open_claim(flow, "700")
    flow.files("700", None, basics())
    claim = service.store.latest_claim_for("telegram", "700")
    c = client(service)
    assert claim["ref"] not in c.get("/", auth=AUTH).text
    assert claim["ref"] not in c.get("/?status=complete", auth=AUTH).text
    flow.submit("700", claim["id"])
    assert claim["ref"] in c.get("/", auth=AUTH).text
    assert service.store.claim(claim["id"])["submitted_at"]


def test_client_can_cancel_only_an_unsent_claim(service):
    flow = TelegramFlow(service)
    register(flow, "701")
    open_claim(flow, "701")
    flow.files("701", None, basics())
    claim = service.store.latest_claim_for("telegram", "701")
    paths = [f["path"] for f in service.store.files(claim["id"])]
    outs = flow.review("701")
    assert f"cx:{claim['id']}" in buttons(outs)
    outs = flow.callback("701", None, f"cx:{claim['id']}")
    assert "bekor qilasizmi" in text(outs) and f"cxy:{claim['id']}" in buttons(outs)
    outs = flow.callback("701", None, f"cxy:{claim['id']}")
    assert "Ariza bekor qilindi" in text(outs)
    assert service.store.claim(claim["id"])["status"] == "cancelled"
    assert service.store.files(claim["id"]) == [] and not any(__import__("os").path.exists(p) for p in paths)
    assert claim["ref"] not in client(service).get("/", auth=AUTH).text
    # a new claim starts fresh; files no longer go to the cancelled one
    open_claim(flow, "701", "POL-99999999")
    assert service.store.latest_claim_for("telegram", "701")["id"] != claim["id"]

    # once submitted (or sent back by staff) it cannot be cancelled
    _, sent = submitted_claim(service, "702")
    flow2 = TelegramFlow(service)
    assert "bekor qilib bo'lmaydi" in text(flow2.callback("702", None, f"cxy:{sent['id']}"))
    assert service.store.claim(sent["id"])["status"] == "in_review"
    service.client_notifiers["telegram"] = lambda *a: None
    service.set_status(sent["id"], "needs_docs", "Chek kerak")
    assert f"cx:{sent['id']}" not in buttons(flow2.review("702"))
    # someone else's claim cannot be cancelled
    other = service.store.latest_claim_for("telegram", "701")
    flow2.callback("702", None, f"cxy:{other['id']}")
    assert service.store.claim(other["id"])["status"] != "cancelled"
