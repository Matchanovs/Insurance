from django.core.exceptions import ValidationError
from django.db import transaction

from apps.audit.services import record
from apps.claims import services as claims
from apps.claims.fields import fields_for
from apps.claims.models import Claim, ClaimFact, LoanDebt, Status
from apps.documents.services import checklist
from apps.tenants.context import current

from .models import CheckResult, ExclusionTick, RuleConfig, Severity
from .rules import RULES, Data, Finding


def config() -> dict:
    """{code: {enabled, severity, params}} — stored values over the defaults."""
    stored = {r.rule_code: r for r in RuleConfig.objects.all()}
    out = {}
    for code, rule in RULES.items():
        r = stored.get(code)
        out[code] = {"enabled": r.enabled if r else rule.enabled, "severity": r.severity if r else rule.severity,
                     "params": {**rule.params, **(r.params if r else {})}}
    return out


def validate(data):
    errors = []
    if set(data) != set(RULES):
        errors.append(f"Qoidalar aynan shular bo'lishi kerak: {', '.join(RULES)}")
    for code, c in data.items():
        rule = RULES.get(code)
        if rule is None:
            continue
        if not isinstance(c, dict) or set(c) != {"enabled", "severity", "params"} or type(c["enabled"]) is not bool:
            errors.append(f"{rule.title}: enabled, severity va params kerak")
            continue
        if c["severity"] not in Severity.values:
            errors.append(f"{rule.title}: severity {', '.join(Severity.values)} dan biri bo'lishi kerak")
        if not isinstance(c["params"], dict) or set(c["params"]) != set(rule.params):
            errors.append(f"{rule.title}: parametrlar: {', '.join(rule.params) or 'yo`q'}")
            continue
        for key, value in c["params"].items():
            if type(value) is not type(rule.params[key]):
                errors.append(f"{rule.title}: {rule.param_labels[key]} turi noto'g'ri")
            elif isinstance(value, int) and not 0 <= value <= 3650:
                errors.append(f"{rule.title}: {rule.param_labels[key]} 0 dan 3650 gacha bo'lishi kerak")
            elif isinstance(value, list) and not all(isinstance(v, str) and 0 < len(v) <= 300 for v in value):
                errors.append(f"{rule.title}: ro'yxat faqat matnlardan iborat bo'lishi kerak")
    return errors


def apply(data):
    for code, c in data.items():
        RuleConfig.objects.update_or_create(rule_code=code, defaults=c)


def label_for(path):
    rule = RULES.get(path[0])
    text = rule.title if rule else str(path[0])
    if len(path) > 1:
        text += " → " + {"enabled": "yoqilgan", "severity": "darajasi", "params": "parametr"}.get(path[1], path[1])
    if len(path) > 2:
        text += f" → {rule.param_labels.get(path[2], path[2]) if rule else path[2]}"
    return text


def collect(claim) -> Data:
    from apps.protocols.services import current_document

    facts = {f.field: f for f in ClaimFact.objects.filter(claim=claim)}
    document = current_document(claim)
    return Data(
        claim=claim, facts=claims.facts_of(claim),
        unconfirmed=[f.label for f in fields_for(claim.claim_type)
                     if f.key in facts and facts[f.key].value and not facts[f.key].confirmed_by_id],
        loans=list(LoanDebt.objects.filter(claim=claim)), payout=claims.payout(claim),
        missing_documents=[r["item"].label for r in checklist(claim)
                           if r["item"].required and r["status"] != "accepted"],
        policy_name=claim.policy_snapshot.get("insured_full_name", ""),
        policy_bank=claim.policy_snapshot.get("beneficiary", ""),
        contract_date=None, protocol_text=document.text if document else None,
        ticks=set(ExclusionTick.objects.filter(claim=claim).values_list("item", flat=True)))


def evaluate(claim, rules=None) -> list[tuple]:
    """[(rule, severity, Finding or None)]"""
    rules = rules or config()
    data = collect(claim)
    out = []
    for code, rule in RULES.items():
        if rules[code]["enabled"] and claim.claim_type in rule.types:
            out.append((rule, rules[code]["severity"], rule.check(data, rules[code]["params"])))
    return out


@transaction.atomic
def run(claim) -> list[CheckResult]:
    """Re-evaluate everything. An override survives only while the finding stays exactly the same."""
    claim = claims.lock(claim)
    old = {r.rule_code: r for r in CheckResult.objects.filter(claim=claim)}
    results = []
    for rule, severity, finding in evaluate(claim):
        finding_ = finding or Finding("")
        r = old.pop(rule.code, None) or CheckResult(claim=claim, rule_code=rule.code)
        if r.passed is not (finding is None) or r.message != finding_.message or severity != r.severity:
            r.overridden_by, r.override_reason = None, ""
        r.title, r.severity, r.passed = rule.title, severity, finding is None
        r.message, r.details = finding_.message, finding_.details
        r.save()
        results.append(r)
    CheckResult.objects.filter(pk__in=[r.pk for r in old.values()]).delete()
    record("checks.run", claim, after={"failed": [r.rule_code for r in results if not r.passed]})
    return results


@transaction.atomic
def override(claim, rule_code, reason) -> CheckResult:
    claim = claims.editable(claim)
    result = CheckResult.objects.select_for_update().get(claim=claim, rule_code=rule_code)
    reason = (reason or "").strip()
    if result.passed or result.severity != Severity.WARNING:
        raise ValidationError("Faqat ogohlantirishni asoslab o'tkazib yuborish mumkin.")
    if len(reason) < 10:
        raise ValidationError("Asosni yozing (kamida 10 belgi).")
    result.overridden_by, result.override_reason = current().actor, reason[:2000]
    result.save()
    record("checks.overridden", result, after={"rule": rule_code, "finding": result.message, "reason": reason},
           claim=claim)
    return result


@transaction.atomic
def tick_exclusions(claim, items: list[str]):
    claim = claims.editable(claim)
    known = config()["EXCLUSIONS_REVIEWED"]["params"]["items"]
    before = set(ExclusionTick.objects.filter(claim=claim).values_list("item", flat=True))
    wanted = {i for i in items if i in known}
    ExclusionTick.objects.filter(claim=claim).exclude(item__in=wanted).delete()
    for item in wanted - before:
        ExclusionTick.objects.create(claim=claim, item=item)
    if wanted != before:
        record("checks.exclusions", claim, before={"items": sorted(before)}, after={"items": sorted(wanted)})


def dry_run(data):
    out = []
    for claim in Claim.objects.filter(status=Status.CLOSED).order_by("-status_since")[:20]:
        now = {r.code for r, _, f in evaluate(claim) if f}
        new = {r.code: f for r, _, f in evaluate(claim, data) if f}
        added = [RULES[c].title for c in new if c not in now]
        gone = [RULES[c].title for c in now if c not in new]
        if added:
            out.append(f"{claim.code}: qo'shimcha xato chiqardi: {', '.join(added)}")
        if gone:
            out.append(f"{claim.code}: endi xato chiqmaydi: {', '.join(gone)}")
    return out


def before_committee(claim, comment):
    """Condition of UNDER_REVIEW -> COMMITTEE_REVIEW."""
    from apps.protocols.services import current_document, is_fresh

    document = current_document(claim)
    if document is None:
        raise ValidationError("Avval bayonnoma loyihasini tayyorlang.")
    if not is_fresh(document, claim):
        raise ValidationError("Ma'lumotlar bayonnoma loyihasidan keyin o'zgargan. Loyihani qayta tayyorlang.")
    still_open = [r for r in run(claim) if r.open]
    if still_open:
        blocking = [r.title for r in still_open if r.severity == Severity.BLOCKING]
        warnings = [r.title for r in still_open if r.severity == Severity.WARNING]
        texts = []
        if blocking:
            texts.append(f"To'xtatuvchi xatolar: {', '.join(blocking)}.")
        if warnings:
            texts.append(f"Asoslash kerak bo'lgan ogohlantirishlar: {', '.join(warnings)}.")
        raise ValidationError(" ".join(texts))
