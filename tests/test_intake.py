"""Phase 4: bank mail. Uses a real IMAP/SMTP server (GreenMail), started by docker compose --profile test."""
import imaplib
import os
import smtplib
import uuid
from email.message import EmailMessage

import pytest

from apps.claims.models import Claim
from apps.documents.models import Document
from apps.events.models import Notification
from apps.intake import services
from apps.intake.mail import CODE, parse
from apps.intake.models import IntakeItem, Mailbox
from apps.intake.tasks import poll_mailbox, poll_mailboxes

from .helpers import approved, drain, fake, image, make_claim, make_policy, page

HOST = os.environ.get("GREENMAIL_HOST")
IMAP, SMTP = int(os.environ.get("GREENMAIL_IMAP", 3143)), int(os.environ.get("GREENMAIL_SMTP", 3025))
pytestmark = pytest.mark.xdist_group("mail")


NOTICE = (("xat.pdf", fake("bank_notice.pdf")),)


def letter(subject="Ma'lumotnoma", files=NOTICE, text="Ilovada xat.", **headers):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "claims@namunabank.test", "bank@example.test", subject
    m["Message-ID"] = headers.get("message_id", f"<{uuid.uuid4()}@namunabank.test>")
    m.set_content(text)
    for name, data in files:
        kind = ("application", "pdf") if name.endswith("pdf") else ("image", "png")
        m.add_attachment(data, maintype=kind[0], subtype=kind[1], filename=name)
    return m


def box(world, **changes):
    with world.as_user(world.admin):
        return Mailbox.objects.create(**{"name": "Bank", "imap_host": HOST or "x", "port": IMAP, "use_ssl": False,
                                         "username": "bank", "password": "secret", **changes})


def read(world, message, mailbox=None):
    with world.as_system():
        return services.receive(message.as_bytes(), mailbox or box(world))


# --- against the mail server ------------------------------------------------------------------------------------
@pytest.fixture
def server(settings):
    if not HOST:
        if os.environ.get("CI"):
            pytest.fail("GREENMAIL_HOST kerak")
        pytest.skip("GREENMAIL_HOST berilmagan (docker compose --profile test run --rm test)")
    settings.ALLOW_PRIVATE_MAIL_HOSTS = True

    def imap():
        c = imaplib.IMAP4(HOST, IMAP)
        c.login("bank", "secret")
        c.select("INBOX")
        return c

    c = imap()
    c.uid("store", "1:*", "+FLAGS", "(\\Deleted)")
    c.expunge()
    c.logout()

    def send(*messages):
        with smtplib.SMTP(HOST, SMTP) as s:
            for m in messages:
                s.send_message(m)

    send.imap = imap
    return send


def test_mail_becomes_inbox_item_with_documents(world, server, django_capture_on_commit_callbacks):
    policy = make_policy(world)
    mailbox = box(world)
    server(letter("Маълумотнома: Каримов"), letter("Ikkinchi", files=[("a.exe.png", b"MZ"), ("b.png", image())]))
    poll_mailboxes()
    with django_capture_on_commit_callbacks(execute=True):
        drain()
    with world.as_system():
        first = IntakeItem.objects.get(subject="Маълумотнома: Каримов")
        document = first.documents.get()
        assert (document.doc_type, document.ocr_status, document.channel) == ("bank_notice", "done", "email")
        assert first.matched_policy == policy and first.status == "new"
        assert b"Subject:" in first.raw.read() and first.raw.name.startswith(f"{world.tenant.pk}/mail/")
        second = IntakeItem.objects.get(subject="Ikkinchi")
        assert second.documents.count() == 1 and "a.exe.png" in second.problems[0]
        assert Notification.objects.filter(user=world.specialist).count() == 2
        mailbox.refresh_from_db()
        assert mailbox.last_uid > 0 and mailbox.last_error == ""
    # nothing changed on the server: still there, still unread
    c = server.imap()
    assert len(c.uid("search", None, "UNSEEN")[1][0].split()) == 2
    c.logout()
    poll_mailbox(str(mailbox.pk))
    server(letter("Uchinchi"))
    poll_mailbox(str(mailbox.pk))
    with world.as_system():
        assert IntakeItem.objects.count() == 3


def test_renumbered_folder_does_not_duplicate(world, server):
    mailbox = box(world)
    server(letter())
    poll_mailbox(str(mailbox.pk))
    with world.as_system():
        Mailbox.objects.update(uid_validity="1")
    poll_mailbox(str(mailbox.pk))
    with world.as_system():
        assert IntakeItem.objects.count() == 1


def test_connection_button(world, server):
    client = world.client(world.admin)
    good, bad = box(world), box(world, name="Yomon", username="bank2", password="xato")
    assert "Ulanish ishladi" in page(client.post(f"/inbox/mailbox/{good.pk}/test/", follow=True))
    folder = box(world, name="Papka", folder="Yo'q")
    assert "papkasi topilmadi" in page(client.post(f"/inbox/mailbox/{folder.pk}/test/", follow=True))
    html = page(client.post(f"/inbox/mailbox/{bad.pk}/test/", follow=True))
    # this test server accepts unknown users, so only the absence of a crash is certain here
    assert "Ulanish ishladi" in html or "qabul qilinmadi" in html
    assert "secret" not in html and "xato" not in page(client.get(f"/settings/mailboxes/{bad.pk}/"))


def test_unreachable_server_is_shown_in_the_inbox(world, settings):
    settings.ALLOW_PRIVATE_MAIL_HOSTS = True
    mailbox = box(world, imap_host="127.0.0.1", port=1)
    poll_mailbox(str(mailbox.pk))
    assert "Serverga ulanib bo&#x27;lmadi" in page(world.client(world.specialist).get("/inbox/"))


def test_internal_addresses_are_refused(world, settings):
    settings.ALLOW_PRIVATE_MAIL_HOSTS = False
    mailbox = box(world, imap_host="127.0.0.1")
    html = page(world.client(world.admin).post(f"/inbox/mailbox/{mailbox.pk}/test/", follow=True))
    assert "ichki tarmoq" in html


# --- handling one message ---------------------------------------------------------------------------------------
def test_same_message_twice(world):
    m, mailbox = letter(), box(world)
    assert read(world, m, mailbox) is not None
    assert read(world, m, mailbox) is None


def test_strange_messages():
    raw = b"Subject: =?utf-8?b?broken\r\nDate: yesterday\r\n\r\nsalom"
    data = parse(raw)
    assert data["message_id"].startswith("sha256:") and data["received_at"] and data["body"] == "salom"
    html = EmailMessage()
    html["Subject"] = "x y"
    html.set_content("<style>p{}</style><p>Salom&nbsp;<b>aka</b></p><script>x()</script>", subtype="html")
    body = parse(html.as_bytes())["body"]
    assert "Salom" in body and "aka" in body and "x()" not in body and "<" not in body


def test_small_signature_pictures_are_ignored():
    m = letter(files=())
    m.add_attachment(image(), maintype="image", subtype="png", filename="logo.png", disposition="inline")
    assert parse(m.as_bytes())["attachments"] == []


def test_claim_code_in_subject_links_to_the_claim(world):
    claim = make_claim(world)
    assert CODE.findall(f"RE: {claim.code.lower()} hujjat") == [claim.code.lower()]
    relatives = box(world, purpose="relatives")
    item = read(world, letter(f"RE: {claim.code.lower()}", files=[("p.png", image())]), relatives)
    with world.as_system():
        item.refresh_from_db()
        assert (item.status, item.linked_claim) == ("linked", claim)
        document = claim.documents.get()
        assert (document.doc_type, document.review_status) == ("", "pending")
    drain()
    with world.as_system():
        assert Notification.objects.filter(user=world.specialist, text__contains="yangi hujjat").exists()


def test_code_of_a_finished_claim_stays_in_the_inbox(world):
    claim = approved(world)
    item = read(world, letter(claim.code, files=[("p.png", image(999))]))
    with world.as_system():
        assert item.status == "new" and claim.documents.count() == 6


def test_code_of_another_company_is_ignored(world, other_world):
    claim = make_claim(other_world)
    assert read(world, letter(claim.code)).status == "new"
    with other_world.as_system():
        assert claim.documents.count() == 0


def test_open_claim_from_inbox_page(world, django_capture_on_commit_callbacks):
    policy = make_policy(world)
    item = read(world, letter())
    with django_capture_on_commit_callbacks(execute=True):
        drain()
    client = world.client(world.specialist)
    html = page(client.get(f"/inbox/{item.pk}/", {"policy": policy.pk}))
    assert "Polis topildi" in html and "+998901234567" in html and "KR-884512" in html
    html = page(client.post(f"/inbox/{item.pk}/open/", {"policy": policy.pk, "claim_type": "death"}, follow=True))
    with world.as_system():
        claim = Claim.objects.get()
        assert claim.code in html
        item.refresh_from_db()
        assert item.linked_claim == claim and claim.documents.get().doc_type == "bank_notice"
        assert claim.loans.get().loan_contract_number == "KR-884512"
        assert claim.facts.get(field="bank_notice_date").value == "2026-03-15"


def test_one_notice_opens_several_claims(world, django_capture_on_commit_callbacks):
    first = make_policy(world)
    second = make_policy(world, policy_number="NM 2", loan_contract_number="KR-770031",
                         insured_full_name="Yo'ldosheva Nargiza Anvarovna")
    item = read(world, letter(files=[("x.pdf", fake("bank_notice_many.pdf"))]))
    with django_capture_on_commit_callbacks(execute=True):
        drain()
    client = world.client(world.specialist)
    for policy in (first, second):
        client.post(f"/inbox/{item.pk}/open/", {"policy": policy.pk, "claim_type": "death"})
    with world.as_system():
        loans = {c.policy.policy_number: c.loans.get().loan_contract_number for c in Claim.objects.all()}
        assert loans == {"NM 0010001": "KR-884512", "NM 2": "KR-770031"}
        assert Document.objects.count() == 2
    page(client.get(f"/inbox/{item.pk}/"))


def test_link_and_ignore(world, other_world):
    claim = make_claim(world)
    mailbox = box(world)
    item, spam = read(world, letter(), mailbox), read(world, letter("Reklama"), mailbox)
    client = world.client(world.specialist)
    assert "topilmadi" in page(client.post(f"/inbox/{item.pk}/link/", {"code": "K-1999-0001"}, follow=True))
    assert client.post(f"/inbox/{item.pk}/link/", {"code": claim.code}).status_code == 302
    client.post(f"/inbox/{spam.pk}/ignore/")
    with world.as_system():
        assert claim.documents.count() == 1
        spam.refresh_from_db()
        assert spam.status == "ignored"
    assert "Reklama" in page(client.get("/inbox/", {"status": "ignored"}))
    client.post(f"/inbox/{spam.pk}/ignore/")
    assert "Reklama" in page(client.get("/inbox/"))
    assert world.client(world.finance).get("/inbox/").status_code == 403
    assert other_world.client(other_world.specialist).get(f"/inbox/{item.pk}/").status_code == 404


def test_mailbox_form_keeps_password_private(world):
    client = world.client(world.admin)
    data = {"name": "Bank", "purpose": "bank_notices", "imap_host": "imap.gmail.com", "port": 993, "use_ssl": "on",
            "username": "a@b.uz", "new_password": "abcd efgh ijkl mnop", "folder": "INBOX", "is_active": "on"}
    assert client.post("/settings/mailboxes/new/", data).status_code == 302
    with world.as_system():
        mailbox = Mailbox.objects.get()
        assert mailbox.password == "abcdefghijklmnop"
        from django.db import connection

        with connection.cursor() as c:
            c.execute("select password from intake_mailbox")
            assert "abcd" not in c.fetchone()[0]
    url = f"/settings/mailboxes/{mailbox.pk}/"
    assert "abcd" not in page(client.get(url))
    # a changed server must not receive the stored password
    moved = {**data, "new_password": "", "imap_host": "evil.example.com"}
    assert "qayta kiriting" in page(client.post(url, moved))
    assert client.post(url, {**data, "new_password": "", "name": "Yangi nom"}).status_code == 302
    from apps.audit.models import AuditLog

    with world.as_system():
        assert "abcd" not in str(list(AuditLog.objects.values_list("before", "after")))
