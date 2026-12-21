"""Phase 2: claims, transitions, deadlines, notes, access."""
from datetime import datetime, timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.claims import services
from apps.claims.models import Claim, ClaimTransition, Note, Party, Status
from apps.committee import services as committee
from apps.core.workdays import add_working_days
from apps.events.models import Notification
from apps.finance import services as finance

from .helpers import (
    LOAN,
    D,
    accept_documents,
    approved,
    drain,
    fill_facts,
    in_committee,
    make_claim,
    make_policy,
    page,
    under_review,
)


def test_create_from_policy_page(world):
    policy = make_policy(world)
    client = world.client(world.specialist)
    url = f"/claims/new/{policy.pk}/"
    assert "Karimov" in page(client.get(url))
    html = page(client.post(url, {"claim_type": "death", "applicant_name": "Karimova Lola",
                                  "applicant_phone": "+998901234567"}, follow=True))
    year = timezone.localdate().year
    assert f"K-{year}-0001" in html
    with world.as_system():
        claim = Claim.objects.get()
        assert (claim.status, claim.insured.full_name, claim.insured.pinfl) == (
            "DOCS_COLLECTING", "Karimov Alisher Botirovich", "31205780000001")
        assert claim.policy_snapshot["sum_insured"] == "5000000.00" or claim.policy_snapshot["sum_insured"] == "5000000"
        assert "pinfl" not in str(claim.policy_snapshot).lower()
        facts = {f.field: f for f in claim.facts.all()}
        assert facts["insured_full_name"].value == "Каримов Алишер Ботирович"
        assert facts["contract_date"].value == "2025-06-10" and not facts["contract_date"].confirmed_by


def test_codes_count_per_company(world, other_world):
    codes = [make_claim(world).code, make_claim(world, policy=make_policy(world, policy_number="2")).code]
    assert [c[-4:] for c in codes] == ["0001", "0002"]
    assert make_claim(other_world).code[-4:] == "0001"


def test_snapshot_does_not_follow_the_registry(world):
    claim = make_claim(world)
    with world.as_user(world.specialist):
        claim.policy.insured_full_name = "Boshqa Odam"
        claim.policy.save()
        claim.refresh_from_db()
        assert claim.policy_snapshot["insured_full_name"] == claim.insured.full_name == "Karimov Alisher Botirovich"


ALLOWED = {
    ("DOCS_COLLECTING", "UNDER_REVIEW"), ("UNDER_REVIEW", "DOCS_COLLECTING"), ("UNDER_REVIEW", "COMMITTEE_REVIEW"),
    ("COMMITTEE_REVIEW", "UNDER_REVIEW"), ("COMMITTEE_REVIEW", "APPROVED"), ("COMMITTEE_REVIEW", "REJECTED"),
    ("APPROVED", "PAID"), ("PAID", "CLOSED"), ("REJECTED", "CLOSED")}


@pytest.mark.parametrize("start", Status.values)
@pytest.mark.parametrize("end", Status.values)
def test_illegal_transitions_are_refused(world, start, end):
    assert set(services.TRANSITIONS) == ALLOWED
    if (start, end) in ALLOWED:
        return
    claim = make_claim(world)
    with world.as_system():
        Claim.objects.update(status=start)
    with world.as_user(world.specialist), pytest.raises(ValidationError):
        services.transition(claim, end)
    with world.as_system(), pytest.raises(ValidationError):
        services.transition(claim, end, system=True)


def test_legal_transitions_still_need_their_condition(world):
    """Status cannot be pushed past documents, checks or votes, even by the right person."""
    claim = make_claim(world)
    with world.as_user(world.specialist), pytest.raises(ValidationError, match="to'liq emas"):
        services.transition(claim, "UNDER_REVIEW")
    accept_documents(world, claim)
    with world.as_user(world.specialist), pytest.raises(ValidationError, match="loyihasini"):
        services.transition(claim, "COMMITTEE_REVIEW")
    with world.as_system():
        Claim.objects.update(status="COMMITTEE_REVIEW")
    for user, to in ((world.secretary, "UNDER_REVIEW"), (world.member, "REJECTED")):
        with world.as_user(user), pytest.raises(ValidationError, match="ovozi bilan"):
            services.transition(claim, to)
    with world.as_user(world.member), pytest.raises(PermissionDenied):
        services.transition(claim, "APPROVED")
    with world.as_user(world.member), pytest.raises(ValidationError, match="ovozi bilan"):
        services.transition(claim, "APPROVED", system=True)


def test_wrong_role_cannot_move_a_claim(world):
    claim = accept_documents(world, make_claim(world))
    for user in (world.admin, world.finance, world.member, world.viewer):
        with world.as_user(user), pytest.raises(PermissionDenied):
            services.transition(claim, "DOCS_COLLECTING")


def test_full_way_to_closed_is_recorded(world):
    claim = approved(world)
    with world.as_user(world.finance):
        finance.register_payment(claim, claim.payout_amount, timezone.localdate(), "77")
        finance.close(claim)
        claim.refresh_from_db()
        assert claim.status == "CLOSED" and claim.sla_due_at is None
        assert list(ClaimTransition.objects.values_list("to_status", flat=True)) == [
            "DOCS_COLLECTING", "UNDER_REVIEW", "COMMITTEE_REVIEW", "APPROVED", "PAID", "CLOSED"]
        assert AuditLog.objects.filter(action="claim.status").count() == 5


def test_deadlines(world, settings):
    claim = accept_documents(world, make_claim(world))
    with world.as_system():
        assert claim.sla_due_at == add_working_days(claim.status_since, 5)
    monday = timezone.make_aware(datetime(2026, 3, 2, 10))
    assert add_working_days(monday, 5) == monday + timedelta(days=7)
    assert add_working_days(monday + timedelta(days=4), 1) == monday + timedelta(days=7)
    with world.as_system():
        Claim.objects.update(sla_due_at=timezone.now() - timedelta(hours=1))
    client = world.client(world.specialist)
    assert claim.code in page(client.get("/claims/", {"overdue": 1}))
    assert "Muddati o'tgan" in page(client.get(f"/claims/{claim.pk}/"))


def test_list_filters(world):
    claim = make_claim(world)
    client = world.client(world.specialist)
    for params, found in (({"q": "karimov"}, True), ({"q": "каримов"}, True), ({"q": claim.code}, True),
                          ({"q": "yo'q-odam"}, False), ({"status": "PAID"}, False), ({"assignee": "me"}, True),
                          ({"status": "DOCS_COLLECTING"}, True), ({"assignee": world.specialist.username}, True)):
        assert (claim.code in page(client.get("/claims/", params))) is found, params


def test_notes(world):
    claim = make_claim(world)
    client = world.client(world.specialist)
    html = page(client.post(f"/claims/{claim.pk}/note/", {"kind": "call", "text": "<b>Qo'ng'iroq</b> qildim"},
                            follow=True))
    assert "&lt;b&gt;Qo&#x27;ng&#x27;iroq&lt;/b&gt;" in html
    with world.as_user(world.viewer), pytest.raises(PermissionDenied):
        services.add_note(claim, "salom")
    with world.as_system():
        assert Note.objects.get().kind == "call"
        assert AuditLog.objects.filter(action="note.created", claim_id=claim.pk).exists()


def second_specialist(world):
    from apps.accounts.models import Role, User

    return User.objects.create_user("ikkinchi", "x-paroli-2026", world.tenant, full_name="Ikkinchi Mutaxassis",
                                    roles=[Role.SPECIALIST])


def test_only_the_assigned_specialist_edits(world):
    claim = make_claim(world)
    other = second_specialist(world)
    with world.as_user(other):
        with pytest.raises(PermissionDenied):
            services.save_facts(claim, {"cause_text": "x"}, set())
        services.assign(claim, other)
        services.save_facts(claim, {"cause_text": "x"}, set())
    with world.as_user(world.specialist), pytest.raises(PermissionDenied):
        services.save_facts(claim, {"cause_text": "y"}, set())
    with world.as_user(world.specialist), pytest.raises(ValidationError):
        services.assign(claim, world.finance)
    client = world.client(other)
    page(client.get(f"/claims/{claim.pk}/?tab=facts"))
    assert client.post(f"/claims/{claim.pk}/assign/", {"user": world.specialist.pk}).status_code == 302
    claim.refresh_from_db()
    assert claim.assigned_to == world.specialist
    client.post(f"/claims/{claim.pk}/assign/", {"user": world.finance.pk})
    claim.refresh_from_db()
    assert claim.assigned_to == world.specialist


@pytest.mark.parametrize("tab", ["documents", "facts", "checks", "protocol", "committee", "history"])
def test_every_tab_opens_for_specialist(world, tab):
    claim = under_review(world)
    page(world.client(world.specialist).get(f"/claims/{claim.pk}/", {"tab": tab}))


def test_who_sees_which_claim(world, other_world):
    claim = make_claim(world)
    url = f"/claims/{claim.pk}/"
    expected = {"DOCS_COLLECTING": {"specialist"}, "UNDER_REVIEW": {"specialist"},
                "COMMITTEE_REVIEW": {"specialist", "secretary", "member"},
                "APPROVED": {"specialist", "secretary", "member", "finance"},
                "CLOSED": {"specialist", "secretary", "member", "finance"}}
    for status, names in expected.items():
        with world.as_system():
            Claim.objects.update(status=status)
        for name in ("specialist", "secretary", "member", "finance"):
            code = world.client(getattr(world, name)).get(url).status_code
            assert code == (200 if name in names else 404), (status, name)
        for name in ("viewer", "admin"):
            assert world.client(getattr(world, name)).get(url).status_code == 403
        assert other_world.client(other_world.specialist).get(url).status_code == 404


def test_finance_does_not_see_history(world):
    claim = approved(world)
    with world.as_user(world.specialist):
        services.add_note(claim, "ichki gap")
    html = page(world.client(world.finance).get(f"/claims/{claim.pk}/?tab=history"))
    assert "ichki gap" not in html


def test_facts_form_confirms_and_changed_value_needs_new_tick(world):
    claim = accept_documents(world, make_claim(world))
    client = world.client(world.specialist)
    url = f"/claims/{claim.pk}/facts/"
    form = client.get(f"/claims/{claim.pk}/?tab=facts").context["facts_form"]
    data = {k: form[k].value() or "" for k in form.fields if not k.startswith("ok_")}
    data = {k: v.isoformat() if hasattr(v, "isoformat") else str(v) for k, v in data.items()}
    data.update(cause_text="  юрак \x07 хасталиги ", ok_cause_text="on", ok_contract_number="on")
    assert client.post(url, data).status_code == 302
    with world.as_system():
        facts = {f.field: f for f in claim.facts.all()}
        assert facts["cause_text"].value == "юрак хасталиги" and facts["cause_text"].confirmed_by == world.specialist
        assert facts["contract_number"].confirmed_by == world.specialist
        assert facts["contract_number"].source == "polis reyestri"
        assert not facts["sum_insured"].confirmed_by
    data.pop("ok_cause_text")
    data["cause_text"] = "бошқа"
    client.post(url, data)
    with world.as_system():
        fact = claim.facts.get(field="cause_text")
        assert (fact.value, fact.confirmed_by) == ("бошқа", None)
    html = page(client.post(url, {**data, "event_date": "31.02.2026", "ok_cause_text": "on", "cause_text": ""}), 422)
    assert "tasdiqlab bo&#x27;lmaydi" in html


def test_suggestions_never_overwrite_people(world):
    claim = make_claim(world)
    with world.as_user(world.specialist):
        services.save_facts(claim, {"cause_text": "қўлда"}, set())
        services.suggest_fact(claim, "cause_text", "ocr", "OCR")
        assert claim.facts.get(field="cause_text").value == "қўлда"
        services.save_facts(claim, {"contract_number": "HS-2025/118"}, {"contract_number"})
        services.suggest_fact(claim, "contract_number", "boshqa", "OCR")
        assert claim.facts.get(field="contract_number").value == "HS-2025/118"


def test_payout_uses_bank_total_and_never_exceeds_sum_insured(world):
    claim = fill_facts(world, accept_documents(world, make_claim(world)),
                       loans=[LOAN, {**LOAN, "loan_contract_number": "KR-2", "total_stated": D("1000000.01")}])
    assert claim.payout_amount == D("3024124.20")
    fill_facts(world, claim, sum_insured=D("1000000"))
    assert claim.payout_amount == D("1000000.00")
    with world.as_system():
        assert services.payout(claim)["capped"]


def test_nothing_changes_once_the_committee_has_the_claim(world):
    claim = in_committee(world)
    with world.as_user(world.specialist):
        loan = claim.loans.get()
        for action in (lambda: services.save_facts(claim, {"cause_text": "x"}, set()),
                       lambda: services.save_loan(claim, loan), lambda: services.delete_loan(claim, loan.pk),
                       lambda: services.save_applicant(claim, Party(full_name="x"), "")):
            with pytest.raises(ValidationError, match="qo'mitaga yuborilgan"):
                action()


def test_loan_pages(world):
    claim = accept_documents(world, make_claim(world))
    client = world.client(world.specialist)
    url = f"/claims/{claim.pk}/loan/"
    page(client.get(url))
    data = {"loan_contract_number": "KR-1", "loan_amount": "5 000 000,00", "principal_balance": "100,50",
            "interest": "0,40", "total_stated": "100,95", "statement_date": "15.03.2026"}
    assert client.post(url, data).status_code == 302
    with world.as_system():
        loan = claim.loans.get()
        assert (loan.difference, loan.confirmed) == (D("0.05"), True)
    html = page(client.get(f"/claims/{claim.pk}/?tab=facts"))
    assert "farq 0,05" in html
    page(client.get(f"{url}{loan.pk}/"))
    assert client.post(f"{url}{loan.pk}/delete/").status_code == 302
    with world.as_system():
        assert not claim.loans.exists()


def test_applicant_page_hides_nothing_in_audit(world):
    claim = make_claim(world)
    client = world.client(world.specialist)
    url = f"/claims/{claim.pk}/applicant/"
    page(client.get(url))
    assert client.post(url, {"full_name": "Karimova Lola", "phones": "+998901234567", "passport": "AB1234567",
                             "pinfl": "41205780000002", "relation": "qizi"}).status_code == 302
    with world.as_system():
        claim.refresh_from_db()
        assert claim.applicant.passport == "AB1234567"
        text = str(list(AuditLog.objects.values_list("before", "after")))
        assert "AB1234567" not in text and "41205780000002" not in text


def test_notifications_follow_the_claim(world):
    claim = in_committee(world)
    drain()
    with world.as_user(world.member):
        assert Notification.objects.filter(user=world.member, text__contains="ovozi kutilmoqda").count() == 1
    with world.as_user(world.member):
        committee.vote(claim, "return", "Sana noto'g'ri")
    drain()
    with world.as_system():
        assert Notification.objects.filter(user=world.specialist, text__contains="izoh bilan qaytardi").exists()
    page(world.client(world.member).get("/notifications/"))


def test_dashboards_open_for_every_role(world):
    approved(world)
    for name in ("admin", "specialist", "secretary", "member", "finance", "viewer"):
        html = page(world.client(getattr(world, name)).get("/"))
        assert ("Karimov" in html) == (name == "specialist"), name
