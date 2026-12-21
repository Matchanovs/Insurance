"""Phases 7, 8 and 9: protocol, committee, payment, reports."""
import hashlib
import io
from datetime import date, timedelta
from pathlib import Path

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone
from docx import Document as Docx
from openpyxl import load_workbook

from apps.claims.models import Claim
from apps.committee import services as committee
from apps.committee.models import CommitteeConfig, CommitteeMember, CommitteeRound
from apps.documents.models import Document
from apps.finance import services as finance
from apps.finance.models import Payment
from apps.policies.models import Product
from apps.protocols import docx, services
from apps.protocols.context import build_context
from apps.protocols.models import ProtocolDocument, ProtocolTemplate
from apps.protocols.tasks import make_pdf

from .helpers import (
    LOAN,
    D,
    accept_documents,
    approved,
    drain,
    fill_facts,
    in_committee,
    make_claim,
    page,
    set_committee,
    under_review,
    upload_file,
)

EXPECTED = Path(__file__).parent / "expected"


def test_draft_is_refused_when_a_setting_would_leave_a_gap(world):
    claim = accept_documents(world, make_claim(world))
    fill_facts(world, claim)
    set_committee(world)
    with world.as_user(world.specialist):
        Product.objects.update(rules_approved_date=None)
        with pytest.raises(ValidationError, match="qoidalar tasdiqlangan sana"):
            services.make_draft(claim)
        Product.objects.update(rules_approved_date=date(2024, 1, 15))
        assert services.make_draft(claim).text


def test_facts_form_shows_saved_dates_the_local_way(world):
    claim = fill_facts(world, accept_documents(world, make_claim(world)))
    html = page(world.client(world.specialist).get(f"/claims/{claim.pk}/?tab=facts"))
    assert 'value="01.03.2026"' in html and "2026-03-01" not in html


def content(field):
    with field.open("rb") as f:
        return f.read()


def spaces(text):
    return " ".join(text.split())


# --- protocol text ----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("claim_type", ["death", "disability"])
def test_protocol_text_is_exactly_as_expected(world, claim_type):
    """The fake sample of SPEC §7. The expected text was read by a person, not only generated."""
    with world.as_user(world.admin):
        for user, name, position in ((world.member, "Р.Раисов", "Бошқарув раиси"),
                                     (world.secretary, "К.Котибов", "Даъволар бўлими бошлиғи")):
            user.short_name_cyrillic, user.position_cyrillic = name, position
            user.save()
        t = world.tenant
        t.legal_name_cyrillic, t.city_cyrillic, t.address_cyrillic = (
            "«Намуна Ҳаёт» суғурта компанияси АЖ", "Тошкент шаҳри", "Намуна кўчаси, 1-уй")
        t.save()
        from datetime import date

        Product.objects.update(rules_approved_date=date(2024, 1, 15), offer_approved_date=date(2024, 2, 1))
    second = {**LOAN, "loan_contract_number": "KR-884513", "loan_amount": D("1000000"),
              "principal_balance": D("300000.50"), "interest": D("0"), "total_stated": D("300000.50")}
    claim = under_review(world, claim_type, loans=[LOAN, second])
    with world.as_system():
        text = services.current_document(claim).text
    expected = EXPECTED / f"protocol_{claim_type}.txt"
    if not expected.exists():
        expected.parent.mkdir(exist_ok=True)
        expected.write_text(text + "\n")
        pytest.fail("expected text was missing and has been written: read it")
    assert spaces(text) == spaces(expected.read_text())


def test_values_from_people_are_only_text(world):
    claim = under_review(world, cause_text="<b>юрак</b> & {{ company_name }} {% if x %}")
    with world.as_system():
        assert "<b>юрак</b> & {{ company_name }} {% if x %}" in services.current_document(claim).text


@pytest.mark.parametrize(("make", "message"), [
    (lambda d: d.add_paragraph("{{ nomalum_maydon }}"), "nomalum_maydon"),
    (lambda d: d.add_paragraph("{% for m in committee %}"), "Shablon xatosi"),
    (lambda d: d.add_paragraph("{{ company_name.__class__.__mro__ }}"), "Shablon"),
    (lambda d: d.add_paragraph("{{ loans.append(1) }}"), "Shablon")])
def test_broken_templates_are_refused(world, make, message):
    d, out = Docx(), io.BytesIO()
    make(d)
    d.save(out)
    client = world.client(world.admin)
    with world.as_system():
        product = Product.objects.get()
    html = page(client.post("/settings/templates/", {"product": product.pk, "claim_type": "death",
                                                     "decision": "approve", "file": upload_file("t.docx",
                                                                                                out.getvalue())}))
    assert message in html
    with world.as_system():
        assert ProtocolTemplate.objects.count() == 2


def test_new_template_version_and_going_back(world):
    d, out = Docx(), io.BytesIO()
    d.add_paragraph("Янги шакл {{ protocol_number }} {{ insured_full_name }}")
    d.save(out)
    client = world.client(world.admin)
    with world.as_system():
        product, old = Product.objects.get(), ProtocolTemplate.objects.get(claim_type="death")
    client.post("/settings/templates/", {"product": product.pk, "claim_type": "death", "decision": "approve",
                                         "file": upload_file("t.docx", out.getvalue())})
    claim = under_review(world)
    with world.as_system():
        assert services.current_document(claim).text == "Янги шакл ALI-01/0077/_____ Каримов Алишер Ботирович"
    client.post(f"/protocols/template/{old.pk}/activate/")
    with world.as_user(world.specialist):
        assert "ҚАРОР ҚИЛИНАДИ" in services.make_draft(claim).text
    # a template cannot change the sample data that later uploads are checked against
    from apps.protocols.context import SAMPLE

    assert SAMPLE["loans"][-1] != 1
    page(client.get("/settings/templates/"))
    assert client.get(f"/protocols/template/{old.pk}/download/").status_code == 200
    assert world.client(world.specialist).get(f"/protocols/template/{old.pk}/download/").status_code == 403


def test_corrected_word_file_becomes_the_official_one(world):
    claim = under_review(world)
    client = world.client(world.specialist)
    with world.as_system():
        draft = services.current_document(claim)
        d = Docx(io.BytesIO(content(draft.file)))
    d.add_paragraph("Қўлда қўшилган жумла.")
    out = io.BytesIO()
    d.save(out)
    url = f"/protocols/claim/{claim.pk}/upload/"
    client.post(url, {"file": upload_file("b.docx", out.getvalue())})
    assert "docx" in page(client.post(url, {"file": upload_file("c.docx", b"PK broken")}, follow=True))
    d = Docx()
    d.add_paragraph("raqamsiz")
    bad = io.BytesIO()
    d.save(bad)
    assert "yozuvi topilmadi" in page(client.post(url, {"file": upload_file("c.docx", bad.getvalue())}, follow=True))
    with world.as_user(world.specialist):
        committee.send(claim)
    for user in (world.member, world.secretary):
        with world.as_user(user):
            committee.vote(claim, "approve")
    with world.as_system():
        assert "Қўлда қўшилган жумла." in ProtocolDocument.objects.get(kind="frozen").text


def test_number_is_replaced_even_when_word_split_it():
    d = Docx()
    p = d.add_paragraph("№ ")
    for part in ("ALI-01/", "0077/__", "___", " - СОНЛИ"):
        p.add_run(part)
    table = d.add_table(1, 1)
    table.cell(0, 0).text = "ALI-01/0077/_____"
    out = io.BytesIO()
    d.save(out)
    data, count = docx.replace(out.getvalue(), "ALI-01/0077/_____", "ALI-01/0077/12")
    assert count == 2 and docx.to_text(data) == "№ ALI-01/0077/12 - СОНЛИ\nALI-01/0077/12"


def test_pdf_preview(world):
    claim = under_review(world)
    with world.as_system():
        document = services.current_document(claim)
    make_pdf(str(document.pk))
    client = world.client(world.specialist)
    html = page(client.get(f"/claims/{claim.pk}/?tab=protocol"))
    with world.as_system():
        document.refresh_from_db()
        data = content(document.pdf)
        assert data.startswith(b"%PDF")
        import pdfplumber

        with pdfplumber.open(io.BytesIO(data)) as pdf:
            text = "\n".join(p.extract_text() for p in pdf.pages)
    assert "Каримов Алишер Ботирович" in text and "Икки миллион йигирма тўрт минг" in spaces(text)
    assert "/files/protocol-pdf/" in html


def test_documents_cannot_be_changed(world):
    claim = under_review(world)
    with world.as_system():
        document = services.current_document(claim)
        document.text = "boshqa"
        with pytest.raises(TypeError):
            document.save()


# --- committee --------------------------------------------------------------------------------------------------
def test_approval_freezes_the_file_the_committee_saw(world):
    claim = in_committee(world)
    with world.as_system():
        seen = services.current_document(claim)
        world.tenant.settings = {"protocol_start_number": 240}
        world.tenant.save()
    client = world.client(world.secretary)
    assert claim.code in page(client.get("/committee/"))
    page(client.get(f"/claims/{claim.pk}/"))
    client.post(f"/committee/claim/{claim.pk}/vote/", {"vote": "approve"})
    claim.refresh_from_db()
    assert claim.status == "COMMITTEE_REVIEW" and claim.protocol_number == ""
    world.client(world.member).post(f"/committee/claim/{claim.pk}/vote/", {"vote": "approve"})
    claim.refresh_from_db()
    assert (claim.status, claim.protocol_number, claim.payout_amount) == (
        "APPROVED", "ALI-01/0077/240", D("2024124.19"))
    with world.as_system():
        frozen = ProtocolDocument.objects.get(kind="frozen")
        assert frozen.sha256 == hashlib.sha256(content(frozen.file)).hexdigest()
        assert frozen.text == seen.text.replace("ALI-01/0077/_____", "ALI-01/0077/240")
        assert "_____ -" not in frozen.text
    html = page(world.client(world.specialist).get(f"/committee/claim/{claim.pk}/signatures/"))
    assert frozen.sha256 in html and "Tasdiqladi" in html


def test_numbers_have_no_gaps(world):
    first = approved(world)
    from .helpers import accept_documents, make_policy, tick_all

    second = make_claim(world, policy=make_policy(world, policy_number="NM 2"))
    fill_facts(world, accept_documents(world, second))
    tick_all(world, second)
    with world.as_user(world.specialist):
        services.make_draft(second)
        committee.send(second)
    for user in (world.member, world.secretary):
        with world.as_user(user):
            committee.vote(second, "approve")
    second.refresh_from_db()
    assert (first.protocol_number, second.protocol_number) == ("ALI-01/0077/1", "ALI-01/0077/2")


def test_return_starts_a_new_round_and_everyone_votes_again(world):
    claim = in_committee(world)
    with world.as_user(world.secretary):
        committee.vote(claim, "approve")
    with world.as_user(world.member):
        with pytest.raises(ValidationError, match="sababini"):
            committee.vote(claim, "return", "  ")
        committee.vote(claim, "return", "Манзил нотўғри")
    claim.refresh_from_db()
    assert (claim.status, claim.round_no) == ("UNDER_REVIEW", 2)
    client = world.client(world.specialist)
    assert "Манзил нотўғри" in page(client.get(f"/claims/{claim.pk}/"))
    with world.as_user(world.specialist):
        with pytest.raises(ValidationError, match="qayta tayyorlang"):
            committee.send(claim)
        services.make_draft(claim)
        committee.send(claim)
    with world.as_user(world.member):
        committee.vote(claim, "approve")
        claim.refresh_from_db()
        assert claim.status == "COMMITTEE_REVIEW"  # the vote of round 1 does not count
    with world.as_user(world.secretary):
        committee.vote(claim, "approve")
        claim.refresh_from_db()
        assert claim.status == "APPROVED"
        assert list(CommitteeRound.objects.values_list("round_no", "outcome")) == [(2, "approved"), (1, "returned")]
    page(client.get(f"/claims/{claim.pk}/?tab=committee"))


def test_only_the_chair_rejects_with_a_reason(world):
    claim = in_committee(world)
    with world.as_user(world.secretary), pytest.raises(PermissionDenied):
        committee.vote(claim, "reject", "Асос", "exclusion")
    url = f"/committee/claim/{claim.pk}/vote/"
    client = world.client(world.member)
    assert "sababini tanlang" in page(client.post(url, {"vote": "reject", "comment": "x"}, follow=True))
    client.post(url, {"vote": "reject", "comment": "Қоидаларнинг 5.1-банди", "reason_code": "exclusion"})
    claim.refresh_from_db()
    assert claim.status == "REJECTED" and claim.protocol_number == ""
    with world.as_system():
        decision = ProtocolDocument.objects.get(kind="rejection")
        assert "Қоидаларнинг 5.1-банди" in decision.text
        assert not ProtocolDocument.objects.filter(kind="frozen").exists()
    with world.as_user(world.finance):
        with pytest.raises(ValidationError):
            finance.register_payment(claim, D("1"), timezone.localdate(), "1")
        finance.close(claim)
        claim.refresh_from_db()
        assert claim.status == "CLOSED"


def test_who_may_vote_and_how_often(world):
    claim = in_committee(world)
    for user in (world.specialist, world.admin, world.finance, world.viewer):
        with world.as_user(user), pytest.raises(PermissionDenied):
            committee.vote(claim, "approve")
    with world.as_user(world.member, via="mcp"), pytest.raises(PermissionDenied, match="veb"):
        committee.vote(claim, "approve")
    with world.as_user(world.member):
        committee.vote(claim, "approve")
        with pytest.raises(ValidationError, match="allaqachon"):
            committee.vote(claim, "approve")


def test_member_who_left_the_committee_role_cannot_vote(world):
    claim = in_committee(world)
    world.member.roles = ["viewer"]
    world.member.save()
    with world.as_user(world.member), pytest.raises(PermissionDenied):
        committee.vote(claim, "approve")


def test_changed_committee_does_not_touch_a_running_vote(world):
    claim = in_committee(world)
    with world.as_user(world.admin):
        CommitteeMember.objects.filter(user=world.secretary).delete()
    with world.as_user(world.member):
        committee.vote(claim, "approve")
    claim.refresh_from_db()
    assert claim.status == "COMMITTEE_REVIEW"
    with world.as_user(world.secretary):
        committee.vote(claim, "approve")
    claim.refresh_from_db()
    assert claim.status == "APPROVED"


def test_sending_needs_a_committee(world):
    claim = under_review(world)
    with world.as_system():
        CommitteeMember.objects.all().delete()
    with world.as_user(world.specialist), pytest.raises(ValidationError, match="sozlanmagan"):
        committee.send(claim)


def test_committee_settings_page(world):
    client = world.client(world.admin)
    page(client.get("/settings/committee/"))
    data = {"members-TOTAL_FORMS": 2, "members-INITIAL_FORMS": 0, "finance_director_short_name": "Б.Молиев",
            "members-0-user": world.member.pk, "members-0-role": "member", "members-0-order": 1,
            "members-0-required": "on",
            "members-1-user": world.secretary.pk, "members-1-role": "secretary", "members-1-order": 2}
    assert "bitta rais" in page(client.post("/settings/committee/", data))
    data["members-0-role"] = "chair"
    assert client.post("/settings/committee/", data).status_code == 302
    with world.as_system():
        config = CommitteeConfig.objects.get()
        assert [(m.role, m.required) for m in config.members.all()] == [("chair", True), ("secretary", False)]
    assert "rolini bering" in page(client.post("/settings/committee/", {
        **data, "members-INITIAL_FORMS": 0, "members-0-user": world.finance.pk}))


def test_optional_member_is_not_waited_for(world):
    set_committee(world)
    with world.as_user(world.admin):
        CommitteeMember.objects.filter(user=world.secretary).update(required=False)
    claim = in_committee(world)
    with world.as_user(world.member):
        committee.vote(claim, "approve")
    claim.refresh_from_db()
    assert claim.status == "APPROVED"


# --- payment and reports ------------------------------------------------------------------------------------------
def test_payment_pages(world):
    claim = approved(world)
    client = world.client(world.finance)
    assert claim.code in page(client.get("/finance/payments/"))
    url = f"/finance/payments/{claim.pk}/"
    assert "2 024 124,19" in page(client.get(url))
    today = timezone.localdate()
    data = {"amount": "2 024 124,19", "paid_at": today.isoformat(), "payment_order_no": "TT-55"}
    assert "Sababini izohda" in page(client.post(url, {**data, "amount": "2 024 124,18"}))
    assert "kelajakda" in page(client.post(url, {**data, "paid_at": (today + timedelta(days=1)).isoformat()}))
    assert "qaroridan oldin" in page(client.post(url, {**data, "paid_at": (today - timedelta(days=9)).isoformat()}))
    assert client.post(url, data).status_code == 302
    assert client.post(url, data).status_code == 404
    with world.as_system():
        payment = Payment.objects.get()
        assert (payment.amount, payment.bank.name) == (D("2024124.19"), "«Namuna Bank» ATB")
    client.post(f"/finance/payments/{claim.pk}/close/")
    claim.refresh_from_db()
    assert claim.status == "CLOSED"


def test_only_finance_registers_payments_and_only_in_the_browser(world):
    claim = approved(world)
    for user in (world.specialist, world.admin, world.member, world.secretary):
        with world.as_user(user), pytest.raises(PermissionDenied):
            finance.register_payment(claim, claim.payout_amount, timezone.localdate(), "1")
    with world.as_user(world.finance, via="mcp"), pytest.raises(PermissionDenied):
        finance.register_payment(claim, claim.payout_amount, timezone.localdate(), "1")
    assert world.client(world.specialist).get("/finance/payments/").status_code == 403


def test_excel_report(world):
    claim = approved(world)
    with world.as_system():
        Claim.objects.get().insured.__class__.objects.filter(pk=claim.insured_id).update(full_name="=1+1")
    with world.as_user(world.finance):
        finance.register_payment(claim, claim.payout_amount, timezone.localdate(), "TT-55")
    today = timezone.localdate().isoformat()
    client = world.client(world.finance)
    response = client.get("/finance/reports/", {"start": today, "end": today})
    book = load_workbook(io.BytesIO(response.content))
    row = [c.value for c in book["Da'volar"][2]]
    assert row[0] == claim.code and D(str(row[8])) == D("2024124.19")
    cell = book["Da'volar"]["E2"]
    assert (cell.value, cell.data_type) == ("=1+1", "s")
    assert book["To'lovlar"]["G2"].value == "TT-55"
    html = page(client.get("/finance/reports/"))
    assert "2 024 124,19" in html
    viewer = world.client(world.viewer)
    assert "Excel yuklab olish" not in page(viewer.get("/finance/reports/"))
    assert viewer.get("/finance/reports/", {"start": today, "end": today})["Content-Type"].startswith("text/html")


def test_statistics(world):
    claim = approved(world)
    with world.as_user(world.finance):
        finance.register_payment(claim, claim.payout_amount, timezone.localdate(), "1")
        stats = finance.statistics()
    assert {s: n for s, _, n in stats["statuses"]}["PAID"] == 1
    assert stats["months"][0]["total"] == D("2024124.19") and stats["overdue"] == 0


def test_whole_claim_is_visible_in_the_context(world):
    claim = under_review(world)
    with world.as_system():
        c = build_context(claim, "X")
        assert c["loans_total"]["total"] == "2 024 124,19" and c["secretary_short_name"] == "А.Ходимов"
        assert Document.objects.filter(claim=claim, review_status="accepted").count() == 6
    drain()
