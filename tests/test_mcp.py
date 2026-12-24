"""Phase 11: the MCP server, called the way Claude calls it."""
import json
import os
import re
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
from django.utils import timezone

from apps.accounts.models import Role
from apps.audit.models import AuditLog
from apps.claims.models import Claim, Note, PendingAction, Status
from apps.configuration.models import ConfigChange
from apps.mcp_server import services
from apps.mcp_server.models import ApiToken
from apps.mcp_server.tools import TOOLS, region

from .helpers import approved, make_claim, make_policy, page, under_review

ROOT = Path(__file__).resolve().parents[1]


def token(world, user=None, *scopes):
    with world.as_user(user or world.specialist):
        return services.create_token("Claude", list(scopes) or ["work"])[1]


def rpc(client, raw, method, params=None, **extra):
    return client.post("/mcp", json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}),
                       content_type="application/json", headers={"Authorization": f"Bearer {raw}", **extra})


def call(client, raw, name, **arguments):
    result = rpc(client, raw, "tools/call", {"name": name, "arguments": arguments}).json()["result"]
    text = result["content"][0]["text"]
    return text if result["isError"] else json.loads(text)


def test_handshake_and_tool_list(world, client):
    raw = token(world)
    result = rpc(client, raw, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert result["protocolVersion"] == "2025-06-18" and "Uzbek" in result["instructions"]
    names = {t["name"] for t in rpc(client, raw, "tools/list").json()["result"]["tools"]}
    assert names == {"list_claims", "get_claim", "missing_documents", "get_check_results", "draft_reminder",
                     "send_reminder", "get_protocol_draft", "add_note", "search_policies"}
    config = {t["name"] for t in rpc(client, token(world, world.admin, "config"), "tools/list").json()["result"][
        "tools"]}
    assert config == {"get_config", "propose_config_change"}
    note = client.post("/mcp", '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                       content_type="application/json", headers={"Authorization": f"Bearer {raw}"})
    assert (note.status_code, note.content) == (202, b"")


def test_forbidden_things_do_not_exist_as_tools():
    assert not [n for n in TOOLS if re.search("vote|approve|pay|delete|role|audit|user|close|transition", n)]


def test_tokens_are_checked(world, client):
    raw = token(world)
    assert client.post("/mcp", "{}", content_type="application/json").status_code == 401
    assert rpc(client, "cos_yolgon", "ping").status_code == 401
    assert client.get("/mcp").status_code == 405
    assert rpc(client, raw, "ping", Origin="https://evil.example").status_code == 403
    assert rpc(client, raw, "ping").status_code == 200
    with world.as_system():
        row = ApiToken.objects.get()
        assert raw not in row.token_hash and row.last_used_at
        ApiToken.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
    assert rpc(client, raw, "ping").status_code == 401
    with world.as_system():
        ApiToken.objects.update(expires_at=timezone.now() + timedelta(days=1))
    world.specialist.is_active = False
    world.specialist.save()
    assert rpc(client, raw, "ping").status_code == 401


@pytest.mark.parametrize("body", ["", "x", "[]", '"a"', "[1]",
                                  '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":[]}',
                                  '{"jsonrpc":"2.0","id":1,"method":"yoq"}',
                                  '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":5}}'])
def test_bad_messages_do_not_crash(world, client, body):
    response = client.post("/mcp", body, content_type="application/json",
                           headers={"Authorization": f"Bearer {token(world)}"})
    assert response.status_code in (200, 202, 400)


def test_token_page(world):
    client = world.client(world.specialist)
    html = page(client.post("/tokens/", {"name": "Claude", "scopes": ["work"]}))
    raw = re.search(r"cos_[\w-]{30,}", html)[0]
    assert "claude_desktop_config.json" in html and raw not in page(client.get("/tokens/"))
    client.post("/tokens/", {"name": "x", "scopes": ["config"]})  # only for administrators
    with world.as_system():
        row = ApiToken.objects.get()
        assert raw not in str(list(AuditLog.objects.values_list("after", "object_label")))
    assert world.client(world.admin).post(f"/tokens/{row.pk}/revoke/").status_code == 404
    client.post(f"/tokens/{row.pk}/revoke/")
    assert rpc(client, raw, "ping").status_code == 401


def test_work_tools(world, client):
    claim, raw = under_review(world), token(world)
    waiting = make_claim(world, policy=make_policy(world, policy_number="NM 2", loan_contract_number="KR-2"))
    listed = call(client, raw, "list_claims")
    assert listed["total"] == 2
    row = next(c for c in listed["claims"] if c["code"] == waiting.code)
    assert "O'lim guvohnomasi" in row["missing_documents"]
    assert call(client, raw, "list_claims", status="UNDER_REVIEW")["total"] == 1
    assert call(client, raw, "list_claims", overdue=True)["total"] == 0
    got = call(client, raw, "get_claim", code=claim.code.lower())
    assert got["payout_amount"] == "2024124.19" and got["loans"][0]["contract"] == "KR-884512"
    assert len(call(client, raw, "missing_documents", code=waiting.code)["missing"]) == 6
    checks = call(client, raw, "get_check_results", code=claim.code)["checks"]
    assert checks and all(c["passed"] for c in checks)
    draft = call(client, raw, "get_protocol_draft", code=claim.code)
    assert draft["draft_exists"] and draft["fields"]["event_date"]["confirmed"]
    assert waiting.code in call(client, raw, "draft_reminder", code=waiting.code)["text"]
    assert call(client, raw, "add_note", code=claim.code, text="Eslatma")["saved"]
    assert call(client, raw, "search_policies", query="KR-2")["policies"][0]["policy_number"] == "NM 2"
    with world.as_system():
        assert Note.objects.get().text == "[AI] Eslatma"
        assert set(AuditLog.objects.filter(action__in=["note.created", "mcp.call"]).values_list("via", flat=True)) == {
            "mcp"}
        assert "Eslatma" not in str(AuditLog.objects.filter(action="mcp.call").values_list("after", flat=True))


def test_reminder_is_only_a_proposal(world, client):
    claim, raw = make_claim(world), token(world)
    assert call(client, raw, "send_reminder", code=claim.code, text="Salom")["status"] == "waiting_for_confirmation"
    with world.as_system():
        assert PendingAction.objects.get().status == "waiting"
    assert "Salom" in page(world.client(world.specialist).get("/claims/ai/"))


def test_personal_data_is_hidden(world, client):
    claim, raw = under_review(world), token(world)
    call(client, raw, "add_note", code=claim.code,
         text="Karimovning qizi +998 90 123-45-67, pasport AB1234567, Каримовага айтилди")
    answers = json.dumps([call(client, raw, n, **a) for n, a in (
        ("list_claims", {}), ("get_claim", {"code": claim.code}), ("get_check_results", {"code": claim.code}),
        ("get_protocol_draft", {"code": claim.code}), ("search_policies", {"query": "karimov"}))], ensure_ascii=False)
    for secret in ("Karimov", "Каримов", "Алишер", "31205780000001", "123-45-67", "901234567", "AB1234567", "0123456\"",
                   "Боғ кўчаси", "1978-05-12"):
        assert secret not in answers, secret
    assert "К. А. Б." in answers and "Тошкент шаҳри" in answers
    with world.as_system():
        world.tenant.settings = {"mcp_mask_personal_data": False}
        world.tenant.save()
    assert call(client, raw, "get_claim", code=claim.code)["insured"] == "Karimov Alisher Botirovich"


def test_region_only():
    assert region("Боғ кўчаси 7, Самарқанд вилояти, Ургут") == "Самарқанд вилояти"
    assert region("Bog' ko'chasi 7") == "yashirilgan" and region("") == ""


def test_tools_have_the_rights_of_their_owner(world, other_world, client):
    claim = make_claim(world)
    for who in (world.member, world.finance):  # these roles do not see a claim in collection
        assert "topilmadi" in call(client, token(world, who), "get_claim", code=claim.code)
    assert "ruxsat" in call(client, token(world, world.viewer), "list_claims").lower()
    assert "topilmadi" in call(client, token(other_world), "get_claim", code=claim.code)
    assert call(client, token(other_world), "list_claims")["total"] == 0
    raw = token(world, world.finance)
    assert "ruxsat" in call(client, raw, "add_note", code=approved_code(world, claim), text="x").lower()
    assert "yo'q" in call(client, raw, "get_config", section="rules")  # scope


def approved_code(world, claim):
    with world.as_system():
        Claim.objects.filter(pk=claim.pk).update(status=Status.APPROVED)
    return claim.code


def test_role_change_applies_at_once(world, client):
    raw = token(world, world.admin, "config")
    assert "data" in call(client, raw, "get_config", section="rules")
    world.admin.roles = [Role.VIEWER]
    world.admin.save()
    assert "ruxsat" in call(client, raw, "get_config", section="rules").lower()


def test_argument_checks(world, client):
    raw = token(world)
    for name, arguments in (("get_claim", {}), ("get_claim", {"code": 5}), ("get_claim", {"code": "x", "y": 1}),
                            ("list_claims", {"status": "yomon"}), ("add_note", {"code": "K-1", "text": ""}),
                            ("yoq", {})):
        assert isinstance(call(client, raw, name, **arguments), str)


def test_config_change_needs_approval_in_the_browser(world, client):
    raw = token(world, world.admin, "config")
    data = call(client, raw, "get_config", section="checklists")
    assert data["data"]["death"]["application"]["label"] == "Ariza"
    answer = call(client, raw, "propose_config_change", section="checklists",
                  change={"death": {"heir_note": {"label": "Merosxo'r ma'lumotnomasi"}}}, summary="Yangi hujjat")
    assert answer["status"] == "waiting_for_approval"
    with world.as_system():
        change = ConfigChange.objects.get()
        assert (change.status, change.via) == ("draft", "mcp") and str(change.pk) in answer["review_page"]
    assert "Merosxo" in page(world.client(world.admin).get(f"/settings/changes/{change.pk}/"))
    assert "kerak" in call(client, raw, "propose_config_change", section="rules", change={"X": {"enabled": True}})


def test_request_limit(world, client, monkeypatch):
    monkeypatch.setattr("apps.mcp_server.views.PER_MINUTE", 3)
    raw = token(world)
    assert [rpc(client, raw, "ping").status_code for _ in range(4)] == [200, 200, 200, 429]


@pytest.mark.django_db(transaction=True)
def test_with_the_official_client(live_server, settings):
    """The real MCP client library, through our small stdio program and directly over HTTP."""
    import asyncio

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from .conftest import World

    settings.SITE_URL = live_server.url
    world = World("Mcp Life")
    claim = approved(world)
    raw = token(world)
    parameters = StdioServerParameters(
        command=sys.executable, args=["-m", "apps.mcp_server.stdio", "--url", live_server.url], cwd=str(ROOT),
        env={"CLAIMSOS_TOKEN": raw, "PATH": os.environ["PATH"], "PYTHONPATH": str(ROOT)})

    async def main():
        async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            answer = await session.call_tool("get_claim", {"code": claim.code})
            return len(tools.tools), json.loads(answer.content[0].text)

    count, answer = asyncio.run(asyncio.wait_for(main(), 20))
    assert count == 9 and answer["protocol_number"] == "ALI-01/0077/1"


def test_stdio_reports_problems():
    run = subprocess.run(
        [sys.executable, "-m", "apps.mcp_server.stdio", "--url", "http://127.0.0.1:9", "--token", "x"], cwd=ROOT,
        input=b'{"jsonrpc":"2.0","id":7,"method":"ping"}\n\nnot json\n', capture_output=True, timeout=20)
    message = json.loads(run.stdout)
    assert message["id"] == 7 and "bog'lanib bo'lmadi" in message["error"]["message"]
