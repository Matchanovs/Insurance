"""Fidelity check against a real signed protocol (SPEC §7). Runs on your own computer; nothing is saved or sent."""
import copy
import difflib
import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.protocols import docx
from apps.protocols.amount_words import amount_in_words, format_number
from apps.protocols.context import SAMPLE
from apps.protocols.default_template import approval_template

AMOUNTS = {"sum_insured_text": "sum_insured", "premium_text": "premium", "payout_text": "payout"}
LOAN_AMOUNTS = ("loan_amount", "principal", "interest", "total")


def skeleton():
    facts = {k: "" for k, v in SAMPLE.items() if isinstance(v, str) and k not in AMOUNTS and k != "rejection_reason"}
    facts.update({k: "0.00" for k in AMOUNTS.values()})
    facts["committee"] = [{"role": "chair", "role_label": "Қўмита раиси", "short_name": "", "position": ""}]
    facts["loans"] = [{"loan_contract_number": "", **{k: "0.00" for k in LOAN_AMOUNTS}}]
    return facts


def context(facts):
    unknown = set(facts) - set(skeleton())
    missing = set(skeleton()) - set(facts)
    if unknown or missing:
        raise CommandError(f"Noma'lum maydonlar: {sorted(unknown)}. Yetishmaydi: {sorted(missing)}.")
    try:
        c = {**copy.deepcopy(SAMPLE), **facts}
        c.update({text: amount_in_words(Decimal(facts[key])) for text, key in AMOUNTS.items()})
        loans = [{**x, **{k: Decimal(x[k]) for k in LOAN_AMOUNTS}} for x in facts["loans"]]
    except (InvalidOperation, KeyError, TypeError) as exc:
        raise CommandError(f"Summalarni «2024124.19» ko'rinishida yozing ({type(exc).__name__}: {exc}).") from exc
    c["loans"] = [{"n": i, "insured_full_name": facts["insured_full_name"], **x,
                   **{k: format_number(x[k]) for k in LOAN_AMOUNTS}} for i, x in enumerate(loans, 1)]
    c["loans_total"] = {k: format_number(sum((x[k] for x in loans), Decimal(0))) for k in LOAN_AMOUNTS}
    return c


def lines(data):
    return [re.sub(r"\s+", " ", line).strip() for line in docx.to_text(data).splitlines()]


class Command(BaseCommand):
    help = "Shablonni haqiqiy (imzolangan) bayonnoma bilan solishtiradi: matn aynan bir xil chiqishi kerak"

    def add_arguments(self, parser):
        parser.add_argument("original", nargs="?", help="haqiqiy bayonnoma, .docx")
        parser.add_argument("--facts", help="shu bayonnoma ma'lumotlari, .json")
        parser.add_argument("--template", help="shablon, .docx (berilmasa, platformaning boshlang'ich shabloni)")
        parser.add_argument("--claim-type", choices=["death", "disability"], default="death")
        parser.add_argument("--example", action="store_true", help="bo'sh facts.json namunasini chiqaradi")

    def handle(self, original, facts, template, claim_type, example, **options):
        if example:
            self.stdout.write(json.dumps(skeleton(), ensure_ascii=False, indent=2))
            return
        if not (original and facts):
            raise CommandError("Bayonnoma fayli va --facts kerak. Boshlash uchun: check_protocol --example")
        source = Path(template).read_bytes() if template else approval_template(claim_type)
        try:
            ours = lines(docx.render(source, context(json.loads(Path(facts).read_text("utf-8")))))
            real = lines(Path(original).read_bytes())
        except docx.TemplateProblem as exc:
            raise CommandError(str(exc)) from exc
        # differences in line breaks do not count, only the text
        if re.sub(r"\s", "", "".join(ours)) == re.sub(r"\s", "", "".join(real)):
            self.stdout.write(self.style.SUCCESS("MOS: matn aynan bir xil."))
            return
        for line in difflib.unified_diff(real, ours, "haqiqiy", "shablon", lineterm="", n=0):
            self.stdout.write(line)
        raise CommandError("MOS EMAS: yuqoridagi qatorlar farq qiladi (- haqiqiy, + shablon).")
