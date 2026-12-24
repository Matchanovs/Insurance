"""Demo data and the comparison with a real protocol."""
import json
from pathlib import Path

import pytest
from django.core.management import CommandError, call_command
from django.urls import reverse

from apps.accounts.models import User
from apps.claims.models import Claim
from apps.intake.models import IntakeItem
from apps.protocols import docx
from apps.protocols.default_template import approval_template
from apps.protocols.management.commands.check_protocol import context, skeleton

from .helpers import drain, page


def test_demo_company_has_a_claim_at_every_stage(db, settings, capsys, client, django_capture_on_commit_callbacks):
    settings.DEBUG = True
    with django_capture_on_commit_callbacks(execute=True):
        call_command("seed_demo")
        drain()
    text = capsys.readouterr().out
    assert sorted(Claim.all_tenants.values_list("status", flat=True)) == [
        "APPROVED", "COMMITTEE_REVIEW", "DOCS_COLLECTING", "PAID", "UNDER_REVIEW"]
    item = IntakeItem.all_tenants.get()
    assert item.matched_policy.policy_number == "NM 0010001"
    password = text.split("parol: ")[1].split()[0]
    assert client.post(reverse("login"), {"username": "demo.mutaxassis", "password": password}).status_code == 302
    page(client.get("/"))
    with pytest.raises(CommandError):
        call_command("seed_demo")


def test_demo_is_refused_on_a_server(db, settings):
    settings.DEBUG = False
    with pytest.raises(CommandError):
        call_command("seed_demo")
    assert not User.objects.exists()


def test_demo_mode_seeds_once_with_the_chosen_password_and_warns(db, settings, capsys, client):
    settings.DEBUG, settings.DEMO, settings.DEMO_PASSWORD = False, True, "tanlangan-parol-1"
    call_command("seed_demo", if_missing=True)
    call_command("seed_demo", if_missing=True)
    assert User.objects.filter(username="demo.admin").count() == 1
    assert "tanlangan-parol-1" not in capsys.readouterr().out
    assert "Sinov muhiti" in client.get(reverse("login")).content.decode()
    assert client.login(username="demo.kotib", password="tanlangan-parol-1")
    settings.DEMO = False
    assert "Sinov muhiti" not in client.get(reverse("login")).content.decode()


@pytest.fixture
def real(tmp_path):
    """Stands in for a signed protocol of the company."""
    facts = {**skeleton(), "insured_full_name": "Каримов Алишер", "sum_insured": "5000000", "premium": "25000.50",
             "payout": "2024124.19", "loans": [{"loan_contract_number": "KR-1", "loan_amount": "5000000",
                                                "principal": "2000000", "interest": "24124.19",
                                                "total": "2024124.19"}]}
    (tmp_path / "facts.json").write_text(json.dumps(facts))
    (tmp_path / "real.docx").write_bytes(docx.render(approval_template("death"), context(facts)))
    return tmp_path


def test_protocol_comparison(real, capsys):
    call_command("check_protocol", str(real / "real.docx"), facts=str(real / "facts.json"))
    assert "MOS" in capsys.readouterr().out
    changed, n = docx.replace((real / "real.docx").read_bytes(), "2 024 124,19", "2 024 124,18")
    assert n
    (real / "real.docx").write_bytes(changed)
    with pytest.raises(CommandError):
        call_command("check_protocol", str(real / "real.docx"), facts=str(real / "facts.json"))
    assert "2 024 124,18" in capsys.readouterr().out


def test_protocol_comparison_names_missing_facts(real):
    facts = json.loads((real / "facts.json").read_text())
    del facts["city"]
    Path(real / "facts.json").write_text(json.dumps(facts))
    with pytest.raises(CommandError, match="city"):
        call_command("check_protocol", str(real / "real.docx"), facts=str(real / "facts.json"))


def test_background_tasks_can_be_queued():
    """Celery refuses to queue a task whose soft limit is above its hard limit."""
    from config.celery import app

    app.loader.import_default_modules()
    ours = [t for name, t in app.tasks.items() if name.startswith("apps.")]
    assert len(ours) > 4
    for task in ours:
        assert task.soft_time_limit <= task.time_limit, task.name
