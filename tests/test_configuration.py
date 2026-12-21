"""Phase 10: settings, versioned changes, approval, rollback."""
import pytest
from django.core.exceptions import PermissionDenied, ValidationError

from apps.claims.models import Claim
from apps.configuration import services
from apps.configuration.models import ConfigChange, ConfigVersion
from apps.configuration.schema import get_setting
from apps.configuration.sections import get_section, make_patch, merge_patch
from apps.documents.models import ChecklistItem
from apps.policies.models import Product

from .helpers import accept_documents, approved, make_claim, page


def propose(world, section, patch, via="web"):
    with world.as_user(world.admin, via=via):
        return services.propose(section, patch, "sinov")


def decide(world, change, decision="approve"):
    client = world.client(world.admin)
    html = client.get(f"/settings/changes/{change.pk}/")
    return client.post(f"/settings/changes/{change.pk}/decide/", {
        "decision": decision, "fingerprint": html.context["fingerprint"]}, follow=True)


def test_merge_patch_round_trip():
    old, new = {"a": {"x": 1, "y": 2}, "b": 3}, {"a": {"x": 5, "z": 1}, "c": [1]}
    assert merge_patch(old, make_patch(old, new)) == new


def test_nothing_changes_before_approval(world):
    change = propose(world, "checklists", {"death": {"medical_death_certificate": {"required": False}}}, "mcp")
    with world.as_system():
        assert ChecklistItem.objects.get(doc_type="medical_death_certificate").required
    html = page(world.client(world.admin).get(f"/settings/changes/{change.pk}/"))
    assert "majburiy" in html
    page(decide(world, change))
    with world.as_system():
        assert not ChecklistItem.objects.get(doc_type="medical_death_certificate").required
        assert ConfigChange.objects.get().status == "approved"
        assert list(ConfigVersion.objects.order_by("number").values_list("number", flat=True)) == [1, 2]
    claim = accept_documents(world, make_claim(world), skip=("medical_death_certificate",))
    assert claim.status == "UNDER_REVIEW"


def test_new_document_type_and_rollback(world):
    before = None
    with world.as_system():
        before = get_section("checklists").read()
    change = propose(world, "checklists", {"death": {"heir_note": {"label": "Merosxo'r ma'lumotnomasi", "order": 9}}})
    decide(world, change)
    with world.as_system():
        assert ChecklistItem.objects.filter(doc_type="heir_note").exists()
        first = ConfigVersion.objects.get(number=1)
    client = world.client(world.admin)
    page(client.post(f"/settings/versions/{first.pk}/rollback/", follow=True))
    with world.as_system():
        assert get_section("checklists").read() == before
        assert ConfigVersion.objects.first().number == 3


def test_dry_run_shows_what_would_have_happened(world):
    claim = approved(world)
    with world.as_system():
        Claim.objects.update(status="CLOSED")
    change = propose(world, "checklists", {"death": {"heir_note": {"label": "Merosxo'r ma'lumotnomasi"}}})
    html = page(world.client(world.admin).get(f"/settings/changes/{change.pk}/"))
    assert f"{claim.code}: yetishmagan bo&#x27;lardi" in html
    change = propose(world, "rules", {"WAITING_PERIOD": {"enabled": True, "params": {"days": 300}}})
    assert "Kutish davri" in page(world.client(world.admin).get(f"/settings/changes/{change.pk}/"))


@pytest.mark.parametrize(("section", "patch"), [
    ("checklists", {"death": None}), ("checklists", {"death": {"BAD CODE": {"label": "x"}}}),
    ("checklists", {"death": {"x1": {"label": "x", "yomon": 1}}}), ("checklists", {"death": {"x1": {"label": 5}}}),
    ("checklists", {"death": {"x1": {"label": "x", "order": -5}}}), ("checklists", {"death": {"x1": 5}}),
    ("rules", {"YANGI": {"enabled": True}}), ("rules", {"PAYOUT_CAP": {"severity": "yomon"}}),
    ("rules", {"PAYOUT_CAP": None}), ("rules", {"WAITING_PERIOD": {"params": {"days": "30"}}}),
    ("rules", {"WAITING_PERIOD": {"params": {"days": -1}}}), ("rules", {"PAYOUT_CAP": {"enabled": "no"}}),
    ("messages", {"greeting": "{parol}"}), ("messages", {"greeting": ""}), ("messages", {"yangi": "x"}),
    ("settings", {"sla_committee_days": 0}), ("settings", {"sla_committee_days": True}), ("settings", {"boshqa": 1}),
    ("settings", {"protocol_number_format": "raqam"}), ("users", {}), ("settings", {}), ("settings", [1])])
def test_invalid_proposals_are_refused(world, section, patch):
    with pytest.raises(ValidationError):
        propose(world, section, patch)


def test_who_may_propose_and_approve(world):
    with world.as_user(world.specialist), pytest.raises(PermissionDenied):
        services.propose("settings", {"sla_committee_days": 4})
    change = propose(world, "settings", {"sla_committee_days": 4}, "mcp")
    with world.as_user(world.admin, via="mcp"):
        with pytest.raises(ValidationError, match="veb"):
            services.approve(change.pk, "x")
        with pytest.raises(ValidationError, match="veb"):
            services.reject(change.pk)
    with world.as_user(world.admin), pytest.raises(ValidationError, match="qaytadan"):
        services.approve(change.pk, "eski")
    decide(world, change, "reject")
    with world.as_system():
        assert get_setting("sla_committee_days") == 3
    with world.as_user(world.admin), pytest.raises(ValidationError, match="qaror qabul"):
        services.approve(change.pk, "x")


def test_change_of_another_company_is_invisible(world, other_world):
    change = propose(world, "settings", {"sla_committee_days": 4})
    assert other_world.client(other_world.admin).get(f"/settings/changes/{change.pk}/").status_code == 404
    decide(world, change)
    with other_world.as_system():
        assert get_setting("sla_committee_days") == 3


@pytest.mark.parametrize("path", ["", "company/", "settings/", "changes/", "committee/", "templates/", "checklists/",
                                  "rules/", "messages/", "products/", "products/new/", "banks/", "banks/new/",
                                  "mailboxes/", "mailboxes/new/", "bots/", "bots/new/"])
def test_admin_pages_open_only_for_admins(world, path):
    page(world.client(world.admin).get(f"/settings/{path}"))
    for user in (world.specialist, world.member, world.finance, world.viewer, world.secretary):
        assert world.client(user).get(f"/settings/{path}").status_code == 403


def form_data(response, *names):
    """The fields a browser would send back unchanged."""
    from html.parser import HTMLParser

    data, state = {}, {}

    class P(HTMLParser):
        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if tag == "input" and a.get("name") and (a.get("type") != "checkbox" or "checked" in a):
                data[a["name"]] = a.get("value") or ("on" if a.get("type") == "checkbox" else "")
            elif tag in ("select", "textarea"):
                state.update(tag=tag, name=a.get("name"))
                if tag == "textarea":
                    data[a["name"]] = ""
            elif tag == "option" and "selected" in a:
                data[state["name"]] = a["value"]

        def handle_endtag(self, tag):
            if tag == state.get("tag"):
                state.clear()

        def handle_data(self, text):
            if state.get("tag") == "textarea":
                data[state["name"]] += text

    P().feed(response.content.decode())
    data.pop("csrfmiddlewaretoken", None)
    return {k: v.removeprefix("\n") for k, v in data.items()}


@pytest.mark.parametrize(("path", "name", "value"), [
    ("rules/", "WAITING_PERIOD.days", "45"), ("messages/", "received", "Rahmat, {document} keldi"),
    ("settings/", "sla_committee_days", "4")])
def test_web_forms_become_proposals_with_a_diff(world, path, name, value):
    client = world.client(world.admin)
    data = form_data(client.get(f"/settings/{path}"))
    assert name in data
    unchanged = client.post(f"/settings/{path}", data, follow=True)
    assert "hech narsani o&#x27;zgartirmaydi" in page(unchanged)
    response = client.post(f"/settings/{path}", {**data, name: value}, follow=True)
    html = page(response)
    with world.as_system():
        change = ConfigChange.objects.get()
        assert change.status == "draft" and len(response.context["rows"]) == 1
    assert value in html


def test_checklist_form(world):
    client = world.client(world.admin)
    data = form_data(client.get("/settings/checklists/"))
    key = next(k for k, v in data.items() if v == "application" and k.startswith("death"))
    data[key.replace("doc_type", "label")] = "Ariza (asl nusxa)"
    response = client.post("/settings/checklists/", data, follow=True)
    row, = response.context["rows"]
    assert (row["old"], row["new"]) == ("Ariza", "Ariza (asl nusxa)")


def test_product_and_bank_pages(world):
    client = world.client(world.admin)
    with world.as_system():
        product = Product.objects.get()
    data = form_data(client.get(f"/settings/products/{product.pk}/"))
    data.update(rules_approved_date="2024-01-15")
    response = client.post(f"/settings/products/{product.pk}/", data)
    assert response.status_code == 302, response.context["form"].errors
    with world.as_system():
        product.refresh_from_db()
        assert str(product.rules_approved_date) == "2024-01-15" and product.clause("event_clause") == "4-бўлими 4.1 (б)"
    assert client.post("/settings/banks/new/", {"name": "Yangi Bank"}).status_code == 302
    assert "bor" in page(client.post("/settings/banks/new/", {"name": "«YANGI BANK» ATB"}))
