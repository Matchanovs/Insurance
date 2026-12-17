"""Settings page: saved values override Railway, secrets are sealed and masked, mailboxes, bot texts, filters."""
import json
import re

import pytest
from fastapi.testclient import TestClient

from claimsos.admin_settings import AdminSettings, check_bot_text
from claimsos.ai import ClaudeReader, OpenAICompatible, _parse_json, build_reader
from claimsos.channels.email_channel import EmailChannel
from claimsos.mailbox import Mailbox, from_form
from claimsos.secretbox import SecretBox, mask
from claimsos.web.app import create_app

AUTH = ("admin", "secret")
KEY = "k" * 32
H = {"origin": "http://testserver"}


@pytest.fixture
def admin(service):
    a = AdminSettings(service, SecretBox(KEY))
    service.admin = a
    return a


@pytest.fixture
def web(service, admin):
    ch = EmailChannel(service)
    ch.test_box = lambda box: []          # no network in tests
    return TestClient(create_app(service, ch), follow_redirects=False), ch


# ---- secrets ------------------------------------------------------------------
def test_mask_never_shows_more_than_last_four():
    assert mask("") == ""
    assert mask("short") == "••••"
    assert mask("sk-1234567890abcdef") == "••••cdef"


def test_secretbox_needs_a_key():
    assert not SecretBox("").ready
    box = SecretBox(KEY)
    sealed = box.seal("hello")
    assert "hello" not in sealed and box.open(sealed) == "hello"
    assert SecretBox("x" * 32).open(sealed) is None


# ---- saving -------------------------------------------------------------------
def test_panel_value_overrides_railway_and_reset_restores(service, admin):
    s = service.settings
    railway = s.review_days
    errors, changed = admin.save("general", {"company_name": "Test Co", "review_days": "7",
                                             "reply_language": s.reply_language, "max_file_mb": str(s.max_file_mb),
                                             "email_poll_seconds": str(s.email_poll_seconds)})
    assert errors == [] and {"company_name", "review_days"} <= changed
    assert s.review_days == 7 and s.company_name == "Test Co"
    assert admin.source("review_days") == "panel"
    admin.reset("review_days")
    assert s.review_days == railway


def test_bad_values_save_nothing(service, admin):
    errors, changed = admin.save("general", {"company_name": "X", "review_days": "500",
                                             "reply_language": "zz", "max_file_mb": "5", "email_poll_seconds": "60"})
    assert len(errors) == 3 and not changed
    assert service.settings.company_name != "X"


def test_secret_is_sealed_kept_when_empty_and_cleared(service, admin):
    token = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ_abcdefghi"
    errors, _ = admin.save("telegram", {"telegram_token": token, "telegram_ref_prefix": "APX",
                                        "telegram_staff_chat_id": "", "telegram_product": service.settings.telegram_product})
    assert errors == []
    raw = service.store.settings_rows()["telegram_token"]
    assert token not in raw["value"]
    assert service.settings.telegram_token == token
    base = {"telegram_ref_prefix": "APX", "telegram_product": service.settings.telegram_product}
    assert admin.save("telegram", {"telegram_token": "", **base})[0] == []
    assert service.settings.telegram_token == token          # empty box keeps it
    view = {x["f"].key: x for x in admin.view("telegram")}
    assert view["telegram_token"]["value"] == mask(token)
    assert admin.save("telegram", {"telegram_token__clear": "1", **base})[0] == []
    assert service.settings.telegram_token == ""


def test_secret_without_key_is_refused(service):
    a = AdminSettings(service, SecretBox(""))
    errors, _ = a.save("ai", {"ai_provider": "gemini", "ai_api_key": "AIzaSyD-test-key-1234567890"})
    assert errors and "SETTINGS_KEY" in errors[0]


def test_ai_settings_switch_the_reader(service, admin):
    errors, _ = admin.save("ai", {"ai_provider": "custom", "ai_api_key": "sk-test-1234567890", "ai_model": "m1"})
    assert errors                                            # custom needs an address
    errors, _ = admin.save("ai", {"ai_provider": "openai", "ai_api_key": "sk-test-1234567890",
                                  "ai_model": "gpt-test", "ai_base_url": ""})
    assert errors == []
    assert isinstance(service.gemini, OpenAICompatible) and service.gemini.model == "gpt-test"
    admin.save("ai", {"ai_provider": "anthropic", "ai_model": "", "ai_base_url": ""})
    assert isinstance(service.gemini, ClaudeReader) and service.gemini.model == "claude-opus-5-5"


def test_values_survive_a_restart(service, admin, settings):
    admin.save("general", {"company_name": "Kept Co", "review_days": "12", "reply_language": settings.reply_language,
                           "max_file_mb": str(settings.max_file_mb), "email_poll_seconds": str(settings.email_poll_seconds)})
    from claimsos.service import ClaimsService
    svc2 = ClaimsService(settings)
    AdminSettings(svc2, SecretBox(KEY)).apply()
    assert svc2.settings.review_days == 12 and svc2.settings.company_name == "Kept Co"


# ---- bot texts ------------------------------------------------------------------
def test_bot_text_checks():
    assert check_bot_text("Salom {name}", "Hello {name}") is None
    assert "qiymat" in check_bot_text("Salom {phone}", "Hello {name}")
    assert check_bot_text("Salom <b>{name}", "Hello {name}")
    assert check_bot_text("Salom { name", "Hello {name}")
    assert check_bot_text("", "x")


# ---- AI -------------------------------------------------------------------------
def test_build_reader_and_parse():
    assert build_reader("gemini", "", "", "") is None
    r = build_reader("deepseek", "sk-abcdefghijkl", "deepseek-chat", "")
    assert isinstance(r, OpenAICompatible) and r.reads == ("image",)
    assert build_reader("openai", "sk-abcdefghijkl", "gpt-x", "").reads == ("image", "pdf")
    assert _parse_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert _parse_json('Here: {"a": [1,2]} ok') == {"a": [1, 2]}


def test_claude_reader_sends_fallbacks_and_handles_refusal():
    calls = []

    class Resp:
        def __init__(self, stop, text):
            self.stop_reason = stop
            self.content = [type("B", (), {"type": "text", "text": text})()]

    class Beta:
        def __init__(self, resp):
            self.resp = resp

        def create(self, **kw):
            calls.append(kw)
            return self.resp

    r = ClaudeReader("sk-ant-test-123456", "claude-opus-5-5")
    r.client = type("C", (), {"beta": type("B", (), {"messages": Beta(Resp("end_turn", '{"doc_type": "receipt"}'))})()})()
    out = r._ask_doc("prompt", "a.pdf", b"%PDF-1.4", "application/pdf", "", {"type": "object"})
    assert out == {"doc_type": "receipt"}
    assert calls[0]["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in calls[0]["betas"]
    assert "temperature" not in calls[0]
    r.client.beta.messages = Beta(Resp("refusal", ""))
    from claimsos.ai import AIError
    with pytest.raises(AIError):
        r._ask_doc("prompt", "a.png", b"x", "image/png", "", {"type": "object"})


# ---- mailboxes --------------------------------------------------------------------
def test_mailbox_form():
    b = from_form({"address": "Claims@Gmail.com", "kind": "gmail", "password": "abcd efgh ijkl mnop", "enabled": "1"})
    assert b.address == "claims@gmail.com" and b.password == "abcdefghijklmnop" and b.imap_host == "imap.gmail.com"
    with pytest.raises(ValueError):
        from_form({"address": "x@co.uz", "kind": "domain", "password": "p"})
    d = from_form({"address": "x@co.uz", "kind": "domain", "password": "p w", "imap_host": "mail.co.uz",
                   "smtp_host": "mail.co.uz", "smtp_port": "587", "smtp_security": "starttls"})
    assert d.smtp_starttls and d.smtp_port == 587 and d.password == "p w"
    kept = from_form({"address": "x@co.uz", "kind": "domain", "password": "", "imap_host": "mail.co.uz",
                      "smtp_host": "mail.co.uz"}, old=d)
    assert kept.password == "p w" and kept.id == d.id
    assert "password" in Mailbox.from_dict(d.to_dict()).to_dict()


def test_mailboxes_are_sealed_and_used(service, admin, web):
    c, ch = web
    r = c.post("/settings/email/add", auth=AUTH, headers=H,
               data={"address": "claims@gmail.com", "kind": "gmail", "password": "abcdefghijklmnop"})
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    row = service.store.settings_rows()["mailboxes"]
    assert "abcdefghijklmnop" not in row["value"] and "claims@gmail.com" not in row["value"]
    assert [b.address for b in service.mailboxes] == ["claims@gmail.com"]
    assert ch.box(service.mailboxes[0].id).can_receive
    page = c.get("/settings?tab=email", auth=AUTH).text
    assert "claims@gmail.com" in page and "abcdefghijklmnop" not in page
    dup = c.post("/settings/email/add", auth=AUTH, headers=H,
                 data={"address": "claims@gmail.com", "kind": "gmail", "password": "x" * 16})
    assert "err=" in dup.headers["location"]
    bid = service.mailboxes[0].id
    c.post(f"/settings/email/{bid}/toggle", auth=AUTH, headers=H)
    assert not service.mailboxes[0].enabled
    c.post(f"/settings/email/{bid}/delete", auth=AUTH, headers=H)
    assert service.mailboxes == []


def test_reply_goes_from_the_box_the_claim_came_to(service, admin):
    ch = EmailChannel(service)
    admin.save_mailboxes([from_form({"address": "a@gmail.com", "kind": "gmail", "password": "p" * 16, "enabled": "1"}),
                          from_form({"address": "b@gmail.com", "kind": "gmail", "password": "q" * 16, "enabled": "1"})])
    second = service.mailboxes[1]
    claim_id = service.store.create_claim("email", "ali@example.com", None, None)["id"]
    service.store.set_claim_mailbox(claim_id, second.id)
    assert ch.sender_box(claim_id).address == "b@gmail.com"


# ---- pages -----------------------------------------------------------------------
@pytest.mark.parametrize("tab", ["general", "telegram", "ai", "email", "texts"])
def test_settings_pages_render(web, tab):
    c, _ = web
    r = c.get(f"/settings?tab={tab}", auth=AUTH)
    assert r.status_code == 200 and "Sozlamalar" in r.text


def test_settings_need_login(web):
    c, _ = web
    assert c.get("/settings").status_code == 401


def test_settings_post_refuses_other_sites(web):
    c, _ = web
    r = c.post("/settings/save/general", auth=AUTH, headers={"origin": "https://evil.example"}, data={})
    assert r.status_code == 403


def test_save_through_the_page(service, web):
    c, _ = web
    s = service.settings
    r = c.post("/settings/save/general", auth=AUTH, headers=H,
               data={"company_name": "Apex Test", "review_days": "9", "reply_language": s.reply_language,
                     "max_file_mb": str(s.max_file_mb), "email_poll_seconds": str(s.email_poll_seconds)})
    assert r.status_code == 303 and s.review_days == 9
    page = c.get("/settings?tab=general", auth=AUTH).text
    assert "Apex Test" in page and "Railway qiymatiga qaytarish" in page


def test_api_key_never_reaches_the_page(service, web):
    c, _ = web
    key = "sk-or-v1-supersecretvalue9876"
    c.post("/settings/save/ai", auth=AUTH, headers=H,
           data={"ai_provider": "openrouter", "ai_api_key": key, "ai_model": "some/model", "ai_base_url": ""})
    page = c.get("/settings?tab=ai", auth=AUTH).text
    assert key not in page and key[:-4] not in page and "••••9876" in page


def test_bot_text_edit_through_the_page(service, web):
    from claimsos.channels.telegram_flow import UI
    c, _ = web
    key = next(k for k, v in UI.items() if "{" not in v["uz"])
    r = c.post(f"/settings/texts/{key}/uz", auth=AUTH, headers=H, data={"text": "Yangi matn"})
    assert r.status_code == 303
    assert service.text_overrides[(key, "uz")] == "Yangi matn"
    page = c.get(f"/settings?tab=texts&key={key}", auth=AUTH).text
    assert "Yangi matn" in page and "Asl matnga qaytarish" in page
    c.post(f"/settings/texts/{key}/uz", auth=AUTH, headers=H, data={"text": "x", "reset": "1"})
    assert (key, "uz") not in service.text_overrides


# ---- Excel-style filters ---------------------------------------------------------
def test_column_filters_pick_several_statuses(web):
    c, _ = web
    r = c.get("/?status=in_review&status=complete", auth=AUTH)
    assert r.status_code == 200
    assert "xf" in r.text and "Hammasini tozalash" in r.text
    assert c.get("/?status=bogus", auth=AUTH).status_code == 200
    assert c.get("/accepted?due=overdue&due=soon", auth=AUTH).status_code == 200


def test_picked_semantics():
    from claimsos.web.app import picked
    allowed = ["a", "b", "c"]
    assert picked([], allowed) == []
    assert picked(["a", "b", "c"], allowed) == []
    assert picked(["a", "zz"], allowed) == ["a"]


def test_filter_links_are_real_urls(web):
    c, _ = web
    for url in ("/?status=in_review", "/?channel=telegram", "/accepted?status=accepted", "/accepted?due=overdue"):
        page = c.get(url, auth=AUTH).text
        assert "built-in method" not in page and "<bound method" not in page
        hrefs = re.findall(r'href="([^"]*)"', page)
        assert all(h.startswith(("/", "#", "http")) for h in hrefs), [h for h in hrefs if not h.startswith(("/", "#", "http"))]
