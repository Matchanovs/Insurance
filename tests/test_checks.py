"""Phase 6: one test (or more) per rule, overrides, and the gate to the committee."""
from datetime import date

import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from apps.audit.models import AuditLog
from apps.checks import services as checks
from apps.checks.models import CheckResult, RuleConfig
from apps.checks.rules import RULES, same_person, unbalanced_quotes
from apps.claims import services as claims
from apps.committee import services as committee
from apps.protocols import services as protocols

from .helpers import LOAN, D, accept_documents, fill_facts, make_claim, page, under_review


def results(world, claim):
    with world.as_user(world.specialist):
        return {r.rule_code: r for r in checks.run(claim)}


def with_facts(world, claim_type="death", **facts):
    return under_review(world, claim_type, **facts)


def test_clean_claim_passes_every_rule(world):
    for claim_type in ("death",):
        found = results(world, under_review(world, claim_type))
        assert {c for c, r in found.items() if not r.passed} == set()
        assert set(found) == set(RULES) - {"WAITING_PERIOD", "DISABILITY_GROUP_I"}


def test_clean_disability_claim_passes(world):
    found = results(world, under_review(world, "disability"))
    assert {c for c, r in found.items() if not r.passed} == set()
    assert "DISABILITY_GROUP_I" in found and "REGISTRY_DATE_CONSISTENT" not in found


@pytest.mark.parametrize(("day", "ok"), [("2025-06-09", False), ("2025-06-10", True), ("2026-06-09", True),
                                         ("2026-06-10", False)])
def test_event_in_policy_period(world, day, ok):
    d = date.fromisoformat(day)
    r = results(world, with_facts(world, event_date=d, registry_act_date=d, death_certificate_date=d,
                                  application_date=date(2026, 6, 20)))["EVENT_IN_POLICY_PERIOD"]
    assert (r.passed, r.severity) == (ok, "blocking")
    if not ok:
        assert "10.06.2025 – 09.06.2026" in r.message


@pytest.mark.parametrize("tiyin", range(1, 24))
def test_every_tiyin_difference_of_the_real_protocols_is_found(world, tiyin):
    claim = make_claim(world)
    total = D("2024124.19") + D(tiyin) / 100
    fill_facts(world, accept_documents(world, claim), loans=[{**LOAN, "total_stated": total}])
    r = results(world, claim)["DEBT_SUM_MATCHES"]
    assert not r.passed and r.severity == "warning" and f"({tiyin} tiyin ko'p)" in r.message
    assert r.details == {"difference_tiyin": {"KR-884512": tiyin}}


def test_debt_difference_downwards_and_missing(world):
    claim = with_facts(world, loans=[LOAN, {**LOAN, "loan_contract_number": "KR-2", "total_stated": D("2024124.18")}])
    r = results(world, claim)["DEBT_SUM_MATCHES"]
    assert "KR-2" in r.message and "(1 tiyin kam)" in r.message and "KR-884512" not in r.message
    fill_facts(world, claim, loans=[])
    assert not results(world, claim)["DEBT_SUM_MATCHES"].passed


@pytest.mark.parametrize(("cap", "ok"), [("2024124.19", True), ("2024124.18", False), ("5000000", True)])
def test_payout_cap(world, cap, ok):
    r = results(world, with_facts(world, sum_insured=D(cap)))["PAYOUT_CAP"]
    assert r.passed is ok
    if not ok:
        assert "2 024 124,18" in r.message


def test_registry_act_a_year_before_the_death(world):
    """The mistake found in one of the real protocols."""
    r = results(world, with_facts(world, registry_act_date=date(2025, 3, 3)))["REGISTRY_DATE_CONSISTENT"]
    assert not r.passed and "03.03.2025" in r.message and "01.03.2026" in r.message and "oldin" in r.message


@pytest.mark.parametrize("facts", [
    {"death_certificate_date": date(2026, 3, 2)},  # issued before the act
    {"event_date": date(2025, 12, 31), "registry_act_date": date(2026, 1, 5), "death_certificate_date":
        date(2026, 1, 5)}])  # another year: allowed only with a written reason
def test_other_registry_date_problems(world, facts):
    assert not results(world, with_facts(world, **facts))["REGISTRY_DATE_CONSISTENT"].passed


def test_application_after_event(world):
    r = results(world, with_facts(world, application_date=date(2026, 2, 28)))["APPLICATION_AFTER_EVENT"]
    assert not r.passed and r.severity == "blocking"
    fill_facts(world, r.claim, application_date=date(2026, 3, 1))
    assert results(world, r.claim)["APPLICATION_AFTER_EVENT"].passed


@pytest.mark.parametrize(("bank", "ok"), [("ATB «NAMUNA BANK»", True), ("Намуна Банк АТБ", True),
                                          ("«Boshqa Bank» ATB", False)])
def test_beneficiary(world, bank, ok):
    r = results(world, with_facts(world, notice_bank_name=bank))["BENEFICIARY_MATCHES"]
    assert (r.passed, r.severity) == (ok, "blocking")


@pytest.mark.parametrize(("a", "b", "same"), [
    ("Karimov Alisher Botirovich", "Каримов Алишер Ботирович", True),
    ("Алишер Каримов", "Karimov Alisher Botirovich", True),
    ("Yo'ldosheva Nargiza Anvar qizi", "Йўлдошева Наргиза Анвар қизи", True),
    ("Karimov Alisher Botirovich", "Karimova Alisher Botirovich", False),
    ("Karimov Alisher Botirovich", "Karimov Alisher Olimovich", False),
    ("Karimov", "Karimov Alisher Botirovich", False)])
def test_same_person(a, b, same):
    assert same_person(a, b) is same


def test_name_rule(world):
    r = results(world, with_facts(world, certificate_full_name="Каримов Алишер Олимович"))["NAME_MATCHES"]
    assert not r.passed and "Guvohnomadagi" in r.message


@pytest.mark.parametrize(("group", "ok"), [("I", True), ("II", False), ("III", False)])
def test_disability_group(world, group, ok):
    r = results(world, with_facts(world, "disability", disability_group=group))["DISABILITY_GROUP_I"]
    assert (r.passed, r.severity) == (ok, "blocking")


def test_documents_facts_and_exclusions(world):
    claim = make_claim(world)
    found = results(world, claim)
    assert "O'lim guvohnomasi" in found["DOCS_COMPLETE"].message
    assert "Sababi" in found["FACTS_CONFIRMED"].message and "Tasdiqlanmagan" in found["FACTS_CONFIRMED"].message
    assert not found["EXCLUSIONS_REVIEWED"].passed and not found["TEXT_QUOTES_BALANCED"].passed
    # nothing passes just because the data is missing
    for code in ("EVENT_IN_POLICY_PERIOD", "APPLICATION_AFTER_EVENT", "BENEFICIARY_MATCHES", "PAYOUT_CAP"):
        assert not found[code].passed and "kiritilmagan" in found[code].message, code
    fill_facts(world, accept_documents(world, claim), confirm=False)
    assert "Tasdiqlanmagan" in results(world, claim)["FACTS_CONFIRMED"].message


def test_waiting_period_is_off_by_default_and_configurable(world):
    claim = with_facts(world, event_date=date(2025, 6, 25), registry_act_date=date(2025, 6, 26),
                       death_certificate_date=date(2025, 6, 26))
    assert "WAITING_PERIOD" not in results(world, claim)
    with world.as_system():
        RuleConfig.objects.create(rule_code="WAITING_PERIOD", enabled=True, severity="blocking", params={"days": 30})
    r = results(world, claim)["WAITING_PERIOD"]
    assert not r.passed and "15 kun" in r.message and r.severity == "blocking"


def test_quotes():
    assert unbalanced_quotes("«a» “b” \"c\"\n«a «b» c»") == []
    assert unbalanced_quotes("«TBC Bank АТБ") and unbalanced_quotes("a» b") and unbalanced_quotes('"x')


def test_quotes_in_the_protocol_text(world):
    claim = with_facts(world, beneficiary_name="«Намуна Банк АТБ")
    r = results(world, claim)["TEXT_QUOTES_BALANCED"]
    assert not r.passed and "Намуна Банк" in r.message


# --- the gate -------------------------------------------------------------------------------------------------
def test_blocking_check_stops_the_claim_until_fixed(world):
    claim = with_facts(world, application_date=date(2026, 2, 1))
    with world.as_user(world.specialist):
        with pytest.raises(ValidationError, match="To'xtatuvchi xatolar: Ariza hodisadan"):
            committee.send(claim)
        with pytest.raises(ValidationError, match="ogohlantirishni"):
            checks.override(claim, "APPLICATION_AFTER_EVENT", "Menimcha to'g'ri yozilgan")
    fill_facts(world, claim)
    with world.as_user(world.specialist):
        with pytest.raises(ValidationError, match="qayta tayyorlang"):
            committee.send(claim)
        protocols.make_draft(claim)
        committee.send(claim)
    claim.refresh_from_db()
    assert claim.status == "COMMITTEE_REVIEW"


def test_warning_needs_a_written_reason(world):
    claim = with_facts(world, registry_act_date=date(2025, 3, 3))
    client = world.client(world.specialist)
    assert "Asoslash kerak" in page(client.post(f"/committee/claim/{claim.pk}/send/", follow=True))
    url = f"/claims/{claim.pk}/override/"
    rule = {"rule": "REGISTRY_DATE_CONSISTENT"}
    assert "kamida 10 belgi" in page(client.post(url, {**rule, "reason": "ha"}, follow=True))
    client.post(url, {**rule, "reason": "FHDYo arxivi xatoni yozma tasdiqladi"})
    assert "yuborildi" in page(client.post(f"/committee/claim/{claim.pk}/send/", follow=True))
    with world.as_system():
        entry = AuditLog.objects.get(action="checks.overridden")
        assert entry.actor == world.specialist and "arxivi" in entry.after["reason"]


def test_override_dies_when_the_finding_changes(world):
    claim = with_facts(world, registry_act_date=date(2025, 3, 3))
    with world.as_user(world.specialist):
        checks.override(claim, "REGISTRY_DATE_CONSISTENT", "Arxiv tasdiqladi, xat bor")
    assert results(world, claim)["REGISTRY_DATE_CONSISTENT"].overridden_by == world.specialist
    fill_facts(world, claim, registry_act_date=date(2025, 3, 4))
    assert results(world, claim)["REGISTRY_DATE_CONSISTENT"].overridden_by is None


def test_only_the_specialist_of_the_claim_overrides(world):
    claim = with_facts(world, registry_act_date=date(2025, 3, 3))
    for user in (world.admin, world.member, world.finance):
        with world.as_user(user), pytest.raises(PermissionDenied):
            checks.override(claim, "REGISTRY_DATE_CONSISTENT", "Arxiv tasdiqladi, xat bor")


def test_switched_off_rule_disappears(world):
    claim = with_facts(world, application_date=date(2026, 2, 1))
    assert not results(world, claim)["APPLICATION_AFTER_EVENT"].passed
    with world.as_system():
        RuleConfig.objects.create(rule_code="APPLICATION_AFTER_EVENT", enabled=False, severity="blocking")
    assert "APPLICATION_AFTER_EVENT" not in results(world, claim)
    with world.as_system():
        assert not CheckResult.objects.filter(rule_code="APPLICATION_AFTER_EVENT").exists()


def test_checks_are_deterministic(world):
    claim = with_facts(world, application_date=date(2026, 2, 1), registry_act_date=date(2025, 3, 3))
    first = {k: (r.passed, r.message, r.details) for k, r in results(world, claim).items()}
    assert first == {k: (r.passed, r.message, r.details) for k, r in results(world, claim).items()}
    with world.as_system():
        assert claims.payout(claim)["amount"] == D("2024124.19")
