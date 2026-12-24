"""Tools an AI assistant may use (SPEC §10). They act as the token's owner and never do more than that user can.

Not offered on purpose: committee votes, payments, roles, audit changes, deletions, sending messages.
"""
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from django.core.exceptions import PermissionDenied, ValidationError
from django.utils import timezone

from apps.accounts.models import Role
from apps.accounts.permissions import check_role
from apps.audit.services import record
from apps.checks.models import CheckResult
from apps.claims import services as claims
from apps.claims.access import visible_claims
from apps.claims.fields import BY_KEY, fields_for
from apps.claims.models import ClaimFact, Note, Status
from apps.configuration.schema import get_setting
from apps.configuration.sections import get_section, sections
from apps.configuration.services import propose
from apps.core.text import initials
from apps.documents.services import checklist
from apps.policies.services import search_policies
from apps.tenants.context import current, require_tenant


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    run: Callable
    scope: str
    properties: dict = field(default_factory=dict)
    required: tuple = ()
    read_only: bool = True

    def schema(self):
        return {"name": self.name, "description": self.description,
                "inputSchema": {"type": "object", "properties": self.properties, "required": list(self.required),
                                "additionalProperties": False},
                "annotations": {"readOnlyHint": self.read_only, "destructiveHint": False, "openWorldHint": False}}


TOOLS: dict[str, Tool] = {}
CODE = {"code": {"type": "string", "description": "Claim code, for example K-2026-0142"}}
STAFF = (Role.SPECIALIST, Role.SECRETARY, Role.COMMITTEE, Role.FINANCE)


def tool(name, description, scope="work", properties=None, required=(), read_only=True):
    def decorator(fn):
        TOOLS[name] = Tool(name, description, fn, scope, properties or {}, required, read_only)
        return fn

    return decorator


# --- hiding personal data -------------------------------------------------------------------------------------
PERSON_FIELDS = {"insured_full_name", "applicant_full_name", "certificate_full_name"}
ID_FIELDS = {"death_certificate_number", "tmek_number"}


def masking() -> bool:
    return get_setting("mcp_mask_personal_data")


def person(name):
    return initials(name) if masking() else name or ""


def region(address):
    """Only the region or city of an address."""
    parts = [p.strip() for p in re.split(r"[,;]", address or "") if p.strip()]
    for p in parts:
        if re.search(r"(?i)viloyat|вилоят|область|toshkent sh|тошкент ш|respublika|республика", p):
            return p
    return "yashirilgan" if parts else ""


def scrub(claim, text):
    """Free text may repeat names, phones and document numbers; remove what we know and what looks like an ID."""
    if not masking() or not text:
        return text
    names = {claim.insured.full_name, claim.policy_snapshot.get("insured_full_name", "")}
    if claim.applicant:
        names.add(claim.applicant.full_name)
    names |= set(ClaimFact.objects.filter(claim=claim, field__in=PERSON_FIELDS).values_list("value", flat=True))
    words = {w for n in names for w in re.findall(r"[^\W\d_]{3,}", n or "")}
    for w in sorted(words, key=len, reverse=True):
        # Uzbek adds case endings to names: Karimovning, Каримовга
        text = re.sub(rf"(?i)(?<!\w){re.escape(w)}\w{{0,5}}", f"{w[0].upper()}.", text)
    text = re.sub(r"\+?\d[\d ()-]{7,}\d", "[raqam]", text)
    return re.sub(r"\b[A-ZА-Я]{2}\s?\d{7}\b", "[hujjat]", text)


# --- helpers --------------------------------------------------------------------------------------------------
def _claim(code):
    check_role(current().actor, *STAFF)
    claim = visible_claims(current().actor).filter(code=str(code).strip().upper()).first()
    if claim is None:
        raise ValidationError("Bunday da'vo topilmadi yoki uni ko'rish ruxsatingiz yo'q.")
    return claim


def _row(c):
    return {"code": c.code, "type": c.get_claim_type_display(), "status": c.status,
            "status_label": c.get_status_display(), "insured": person(c.insured.full_name),
            "assigned_to": str(c.assigned_to) if c.assigned_to else None,
            "opened": c.created_at.date().isoformat(), "days_in_status": (timezone.now() - c.status_since).days,
            "due": timezone.localtime(c.sla_due_at).date().isoformat() if c.sla_due_at else None,
            "overdue": c.is_overdue}


def _missing(claim):
    return [{"document": r["item"].label, "type": r["item"].doc_type,
             "state": {"missing": "kelmagan", "pending": "keldi, tekshirilmagan",
                       "rejected": "rad etilgan"}[r["status"]]}
            for r in checklist(claim) if r["item"].required and r["status"] != "accepted"]


# --- work tools -----------------------------------------------------------------------------------------------
@tool("list_claims", "List insurance claims you may see, newest first. Optionally filter by status or overdue; "
      "each claim in document collection includes its missing documents.",
      properties={"status": {"type": "string", "enum": list(Status.values)}, "overdue": {"type": "boolean"}})
def list_claims(status=None, overdue=None):
    check_role(current().actor, *STAFF)
    found = visible_claims(current().actor)
    if status:
        found = found.filter(status=status)
    if overdue is not None:
        late = {"sla_due_at__lt": timezone.now()}
        found = found.filter(**late) if overdue else found.exclude(**late)
    rows = []
    for c in found[:100]:
        row = _row(c)
        if c.status == Status.DOCS_COLLECTING:
            row["missing_documents"] = [m["document"] for m in _missing(c)]
        rows.append(row)
    return {"claims": rows, "total": found.count()}


@tool("get_claim", "Details of one claim: status, policy, debts, payout, notes.", properties=CODE, required=("code",))
def get_claim(code):
    c = _claim(code)
    data = _row(c)
    data.update({
        "policy_number": c.policy.policy_number, "bank": str(c.policy.beneficiary or ""), "round": c.round_no,
        "protocol_number": c.protocol_number or None,
        "payout_amount": str(c.payout_amount) if c.payout_amount is not None else None,
        "applicant": person(c.applicant.full_name) if c.applicant else None,
        "telegram_connected": bool(c.applicant and c.applicant.telegram_chat_id),
        "loans": [{"contract": x.loan_contract_number, "principal": str(x.principal_balance),
                   "interest": str(x.interest), "total_stated": str(x.total_stated), "confirmed": x.confirmed}
                  for x in c.loans.all()],
        "missing_documents": _missing(c),
    })
    if current().actor.has_role(Role.SPECIALIST, Role.SECRETARY):
        data["notes"] = [{"at": n.created_at.isoformat(timespec="minutes"), "kind": n.get_kind_display(),
                          "text": scrub(c, n.text)} for n in c.notes.all()[:20]]
    return data


@tool("missing_documents", "Required documents that are still missing or not accepted for a claim.", properties=CODE,
      required=("code",))
def missing_documents(code):
    c = _claim(code)
    return {"code": c.code, "missing": _missing(c)}


@tool("get_check_results", "Results of the automatic checks of a claim (from their last run).", properties=CODE,
      required=("code",))
def get_check_results(code):
    c = _claim(code)
    return {"code": c.code, "checks": [
        {"rule": r.rule_code, "title": r.title, "passed": r.passed, "severity": r.severity,
         "message": scrub(c, r.message), "overridden": bool(r.overridden_by_id)}
        for r in CheckResult.objects.filter(claim=c)]}


@tool("draft_reminder", "Text of a reminder about missing documents. Nothing is sent.", properties=CODE,
      required=("code",))
def draft_reminder(code):
    from apps.telegram_bot.services import missing_text, reminder_text

    c = _claim(code)
    if not missing_text(c):
        return {"code": c.code, "text": "", "note": "Qarindosh yuborishi kerak bo'lgan hujjat qolmagan."}
    return {"code": c.code, "text": reminder_text(c), "sent": False}


@tool("send_reminder", "Propose a reminder to the relative. It is NOT sent until a specialist confirms it in the "
      "ClaimsOS web page («AI takliflari»).",
      properties={**CODE, "text": {"type": "string", "maxLength": 3000}}, required=("code", "text"), read_only=False)
def send_reminder(code, text):
    c = _claim(code)
    claims.propose_reminder(c, text)
    return {"code": c.code, "status": "waiting_for_confirmation",
            "note": "Taklif saqlandi. Mutaxassis uni veb-sahifadagi «AI takliflari» bo'limida tasdiqlashi kerak."}


@tool("get_protocol_draft", "Values of the protocol fields and a link to the current draft (opens in the browser for "
      "logged-in users).", properties=CODE, required=("code",))
def get_protocol_draft(code):
    from django.conf import settings
    from django.urls import reverse

    from apps.protocols.services import current_document

    c = _claim(code)
    facts = {f.field: f for f in ClaimFact.objects.filter(claim=c)}
    values = {}
    for f in fields_for(c.claim_type):
        value = facts[f.key].value if f.key in facts else ""
        if masking() and value:
            if f.key in PERSON_FIELDS:
                value = initials(value)
            elif f.key in ID_FIELDS:
                value = "yashirilgan"
            elif f.key == "insured_address":
                value = region(value)
            elif f.key == "insured_birth_date":
                value = value[:4]
            elif BY_KEY[f.key].kind in ("text", "long"):
                value = scrub(c, value)
        values[f.key] = {"label": f.label, "value": value,
                         "confirmed": f.key in facts and bool(facts[f.key].confirmed_by_id)}
    document = current_document(c)
    return {"code": c.code, "fields": values, "draft_exists": document is not None,
            "page": settings.SITE_URL + reverse("claims:detail", args=[c.pk]) + "?tab=protocol"}


@tool("add_note", "Add an internal note to a claim.",
      properties={**CODE, "text": {"type": "string", "maxLength": 4000}}, required=("code", "text"), read_only=False)
def add_note(code, text):
    c = _claim(code)
    claims.add_note(c, f"[AI] {text}", Note.Kind.INTERNAL)
    return {"code": c.code, "saved": True}


@tool("search_policies", "Search the policy registry by policy, contract or loan contract number, or by name.",
      properties={"query": {"type": "string", "minLength": 3}}, required=("query",))
def find_policies(query):
    check_role(current().actor, Role.SPECIALIST, Role.SECRETARY, Role.FINANCE)
    if len(query.strip()) < 3:
        raise ValidationError("Kamida 3 ta belgi yozing.")
    return {"policies": [
        {"policy_number": p.policy_number, "insured": person(p.insured_full_name),
         "loan_contract_number": p.loan_contract_number, "bank": str(p.beneficiary or ""),
         "period": f"{p.period_start} – {p.period_end}", "sum_insured": str(p.sum_insured)}
        for p in search_policies(query)[:20]]}


# --- configuration tools --------------------------------------------------------------------------------------
@tool("get_config", "Read one configuration section as JSON: settings, checklists, rules or messages. Contains no "
      "claim data.", "config", {"section": {"type": "string"}}, ("section",))
def get_config(section):
    check_role(current().actor, Role.ADMIN)
    s = get_section(section)
    return {"section": s.key, "label": s.label, "data": s.read(), "all_sections": [x.key for x in sections()]}


@tool("propose_config_change", "Propose a configuration change as a JSON merge patch against get_config data (null "
      "removes a key). It takes effect only after an administrator approves the diff in the web page.", "config",
      {"section": {"type": "string"}, "change": {"type": "object"},
       "summary": {"type": "string", "description": "One sentence in Uzbek for the reviewer", "maxLength": 300}},
      ("section", "change"), read_only=False)
def propose_config_change(section, change, summary=""):
    from django.conf import settings
    from django.urls import reverse

    draft = propose(section, change, summary)
    return {"status": "waiting_for_approval",
            "review_page": settings.SITE_URL + reverse("configuration:change", args=[draft.pk])}


# --- calling --------------------------------------------------------------------------------------------------
class ToolError(Exception):
    pass


KINDS = {"string": str, "boolean": bool, "object": dict}


def tools_for(token):
    return [t for t in TOOLS.values() if t.scope in token.scopes]


def call(token, name, arguments):
    """Run one tool as the token's owner. The surrounding request has already set tenant, user and via='mcp'."""
    selected = TOOLS.get(name)
    if selected is None or selected.scope not in token.scopes:
        raise ToolError("Bunday vosita yo'q yoki tokenda unga ruxsat yo'q.")
    if not isinstance(arguments, dict):
        raise ToolError("Argumentlar obyekt bo'lishi kerak.")
    unknown, absent = set(arguments) - set(selected.properties), set(selected.required) - set(arguments)
    if unknown or absent:
        raise ToolError(f"Noto'g'ri argumentlar: {', '.join(sorted(unknown | absent))}")
    for key, value in arguments.items():
        spec = selected.properties[key]
        if not isinstance(value, KINDS[spec["type"]]) or ("enum" in spec and value not in spec["enum"]):
            raise ToolError(f"{key}: qiymat noto'g'ri")
    logged = {k: v if k in ("code", "status", "overdue", "section") else "…" for k, v in arguments.items()}
    error = None
    try:
        result = selected.run(**arguments)
    except (PermissionDenied, ValidationError) as exc:
        error = " ".join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
    record("mcp.call", token, after={"tool": name, "arguments": logged, "ok": error is None,
                                     "tenant": require_tenant().name})
    if error is not None:
        raise ToolError(error)
    return result
