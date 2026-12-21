"""Phase 1: policy registry and import."""
import io
from datetime import date
from decimal import Decimal

import pytest
from openpyxl import Workbook

from apps.audit.models import AuditLog
from apps.core.parsing import ParseError, parse_date, parse_decimal
from apps.policies.importer import guess_mapping
from apps.policies.models import Bank, ImportMapping, Policy, PolicyImport, Product, bank_key
from apps.policies.services import match_policy, search_policies

from .helpers import fake, make_policy, page, upload_file


def run_import(world, django_capture_on_commit_callbacks, name="policies.xlsx", data=None, change=None):
    client = world.client(world.specialist)
    with world.as_system():
        product = Product.objects.get()
    response = client.post("/policies/import/", {"product": product.pk, "file": upload_file(name, data or fake(name))})
    assert response.status_code == 302, page(response)
    url = response["Location"]
    form = client.get(url).context["form"]
    mapping = {k: v for k, v in form.initial.items() if v}
    mapping.update(change or {})
    with django_capture_on_commit_callbacks(execute=True):
        assert client.post(url, mapping).status_code == 302
    return client.get(url)


def test_import_keeps_exact_money_dates_and_reports_nothing_wrong(world, django_capture_on_commit_callbacks):
    html = page(run_import(world, django_capture_on_commit_callbacks))
    assert "20" in html
    with world.as_system():
        job = PolicyImport.objects.get()
        assert (job.status, job.report["created"], job.report["error_count"]) == ("done", 20, 0), job.report
        p = Policy.objects.get(policy_number="NM 0010001")
        assert (p.sum_insured, p.premium) == (Decimal("5000000.00"), Decimal("25000.50"))
        assert (p.period_start, p.period_end) == (date(2025, 6, 10), date(2026, 6, 9))
        assert p.insured_pinfl == "31205780000001"
        q = Policy.objects.get(policy_number="NM 0010002")
        assert (q.sum_insured, q.contract_date) == (Decimal("12000000.00"), date(2025, 9, 1))
        r = Policy.objects.get(policy_number="NM 0010003")
        assert (r.sum_insured, r.contract_date) == (Decimal("3500000.00"), date(2025, 4, 15))
        # three spellings of one bank
        assert p.beneficiary == q.beneficiary == r.beneficiary
        assert Bank.objects.count() == 2


def test_second_import_updates_by_policy_number(world, django_capture_on_commit_callbacks):
    run_import(world, django_capture_on_commit_callbacks)
    run_import(world, django_capture_on_commit_callbacks)
    with world.as_system():
        assert Policy.objects.count() == 20
        assert PolicyImport.objects.first().report["unchanged"] == 20


def test_bad_rows_are_listed_and_good_rows_are_saved(world, django_capture_on_commit_callbacks):
    csv = ("Polis raqami;F.I.Sh.;Davr boshi;Davr oxiri;Sug'urta puli\n"
           "A-1;Aliyev Vali;01.01.2026;31.12.2026;1 000 000,55\n"
           "A-2;;01.01.2026;31.12.2026;100\n"
           "A-3;Aliyev Gani;31.02.2026;31.12.2026;100\n"
           "A-4;Aliyev Sami;01.01.2026;31.12.2026;yuz ming\n"
           "A-5;Aliyev Olim;01.01.2027;31.12.2026;100\n"
           "A-1;Aliyev Takror;01.01.2026;31.12.2026;100\n").encode()
    run_import(world, django_capture_on_commit_callbacks, "p.csv", csv)
    with world.as_system():
        report = PolicyImport.objects.get().report
        assert (report["created"], report["error_count"]) == (1, 5)
        assert [e["row"] for e in report["errors"]] == [3, 4, 5, 6, 7]
        assert Policy.objects.get().sum_insured == Decimal("1000000.55")


def test_mapping_is_remembered(world, django_capture_on_commit_callbacks):
    def book(number):
        out, wb = io.BytesIO(), Workbook()
        wb.active.append(["X1", "X2", "X3", "X4", "X5"])
        wb.active.append([number, "Aliyev Vali", date(2026, 1, 1), date(2026, 12, 31), 1500000.25])
        wb.save(out)
        return out.getvalue()

    chosen = {"policy_number": "X1", "insured_full_name": "X2", "period_start": "X3", "period_end": "X4",
              "sum_insured": "X5"}
    run_import(world, django_capture_on_commit_callbacks, "a.xlsx", book("B-1"), chosen)
    with world.as_system():
        remembered = ImportMapping.objects.get().mapping
        assert guess_mapping(["X1", "X2", "X3", "X4", "X5"], remembered) == chosen
    run_import(world, django_capture_on_commit_callbacks, "a.xlsx", book("B-2"))
    with world.as_system():
        assert Policy.objects.count() == 2


def test_broken_file_gets_an_uzbek_message(world):
    client = world.client(world.specialist)
    with world.as_system():
        product = Product.objects.get()
    response = client.post("/policies/import/", {"product": product.pk, "file": upload_file("x.xlsx", b"nope")},
                           follow=True)
    assert "ochilmadi" in page(response)


@pytest.mark.parametrize(("text", "value"), [
    ("2 024 124,19", "2024124.19"), ("2,024,124.19", "2024124.19"), ("2.024.124,19", "2024124.19"),
    (2024124.19, "2024124.19"), ("2 024 124.19", "2024124.19"), ("100 so'm", "100.00"), (0.1, "0.10")])
def test_money_parsing(text, value):
    assert parse_decimal(text) == Decimal(value)


@pytest.mark.parametrize("text", ["", "abc", "1,234", None, True, "1e5", float("nan")])
def test_unclear_money_is_refused(text):
    with pytest.raises(ParseError):
        parse_decimal(text)


def test_dates():
    assert parse_date("01.03.2026 й.") == parse_date("2026-03-01") == parse_date("1/3/2026") == date(2026, 3, 1)
    with pytest.raises(ParseError):
        parse_date("31.02.2026")


@pytest.mark.parametrize("text", ["KR-884512", "NM 0010001", "HS-2025/118", "karimov alisher", "Каримов", "алишер кар",
                                  "botirovich karimov"])
def test_search_by_name_policy_and_loan(world, text):
    policy = make_policy(world)
    make_policy(world, policy_number="ZZ-1", contract_number="Z", loan_contract_number="Z", insured_full_name="Boshqa")
    with world.as_system():
        assert list(search_policies(text)) == [policy]
    assert "NM 0010001" in page(world.client(world.specialist).get("/policies/", {"q": text}))


def test_matching_never_guesses(world):
    policy = make_policy(world)
    twin = make_policy(world, policy_number="NM 2", loan_contract_number="KR-2")
    with world.as_system():
        assert match_policy("KR-884512", "Boshqa Odam")[0] == policy
        assert match_policy("kr-2")[0] == twin
        assert match_policy("", "Каримов Алишер Ботирович", date(1978, 5, 12)) == (None, "")
        Policy.objects.filter(pk=twin.pk).update(name_key="boshqa")
        assert match_policy("", "Каримов Алишер Ботирович", date(1978, 5, 12))[0] == policy
        assert match_policy("", "Karimov Alisher Botirovich", date(1979, 5, 12))[0] is None


def test_bank_spellings():
    assert bank_key("«TBC Bank» АТБ") == bank_key('ATB "TBC BANK"') == bank_key("tbc bank")
    assert bank_key("Namuna Bank") != bank_key("Boshqa Bank")


def test_registry_pages(world, other_world):
    policy = make_policy(world)
    html = page(world.client(world.specialist).get(f"/policies/{policy.pk}/"))
    assert "Karimov Alisher Botirovich" in html and "Da'vo ochish" in html and "31205780000001" not in html
    for user in (world.viewer, world.member):
        assert world.client(user).get("/policies/").status_code == 403
    assert other_world.client(other_world.specialist).get(f"/policies/{policy.pk}/").status_code == 404
    with world.as_system():
        assert "31205780000001" not in str(list(AuditLog.objects.values_list("after", "before")))
