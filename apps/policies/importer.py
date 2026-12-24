"""Reading policy exports (.xlsx, .csv) and creating or updating policies by policy number."""
import csv
import io
import re
import zipfile

from django.db import transaction
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from apps.core.parsing import ParseError, parse_date, parse_decimal
from apps.core.text import search_key

from .models import Bank, Policy, bank_key


class ImportError_(ValueError):
    """The file as a whole cannot be used; the text is shown to the user."""


# field -> (label, required, kind, words that suggest the column)
FIELDS = {
    "policy_number": ("Polis raqami", True, "text",
                      ["polis raqami", "polis nomeri", "nomer polisa", "polis", "policy"]),
    "contract_number": ("Shartnoma raqami", False, "text", ["shartnoma raqami", "nomer dogovora", "contract no"]),
    "contract_date": ("Shartnoma sanasi", False, "date", ["shartnoma sanasi", "data dogovora", "contract date"]),
    "period_start": ("Davr boshi", True, "date", ["davr boshi", "boshlanish", "nachalo", "data nachala", "start"]),
    "period_end": ("Davr oxiri", True, "date", ["davr oxiri", "tugash", "okonchani", "end"]),
    "insured_full_name": ("Sug'urtalangan F.I.Sh.", True, "text",
                          ["sugurtalangan", "f.i.sh", "fio", "f.i.o", "insured", "qarz oluvchi", "zayemsh"]),
    "insured_birth_date": ("Tug'ilgan sana", False, "date", ["tugilgan", "rojdeni", "birth"]),
    "insured_pinfl": ("PINFL", False, "pinfl", ["pinfl", "jshshir"]),
    "sum_insured": ("Sug'urta puli", True, "money", ["sugurta puli", "sugurta summasi", "straxovaya summa",
                                                     "sum insured"]),
    "premium": ("Sug'urta mukofoti", False, "money", ["mukofot", "premiya", "premium"]),
    "premium_paid_date": ("Mukofot to'langan sana", False, "date", ["tolangan sana", "data oplat", "paid date"]),
    "beneficiary": ("Naf oluvchi bank", False, "text", ["naf oluvchi", "bank", "vigodopriobretatel", "beneficiary"]),
    "loan_contract_number": ("Kredit shartnomasi raqami", False, "text",
                             ["kredit shartnoma", "kredit", "loan"]),
}
MAX_ROWS = 100_000


def read_rows(file, filename):
    """Yields (row number, list of cell values); the first yielded row is the header."""
    if filename.lower().endswith((".xlsx", ".xlsm")):
        try:
            book = load_workbook(file, read_only=True, data_only=True)
        except (InvalidFileException, zipfile.BadZipFile, KeyError, OSError) as exc:
            raise ImportError_("Excel fayl ochilmadi. Faylni .xlsx shaklida qayta saqlab ko'ring.") from exc
        rows = enumerate(book.active.iter_rows(values_only=True), start=1)
    elif filename.lower().endswith(".csv"):
        data = file.read()
        for encoding in ("utf-8-sig", "cp1251"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ImportError_("CSV faylning kodirovkasi noma'lum. UTF-8 shaklida saqlang.")
        first = text.split("\n", 1)[0]
        delimiter = max(";,\t", key=first.count)
        rows = enumerate(csv.reader(io.StringIO(text), delimiter=delimiter), start=1)
    else:
        raise ImportError_("Faqat .xlsx yoki .csv fayl yuklang.")
    started = False
    for number, row in rows:
        cells = list(row)
        filled = sum(1 for c in cells if c not in (None, ""))
        if not started and filled < 2:  # titles above the table
            continue
        started = True
        if filled:
            yield number, cells
        if number > MAX_ROWS:
            raise ImportError_(f"Fayl juda katta: {MAX_ROWS} qatordan oshmasin.")


def header_and_preview(file, filename, limit=20):
    rows = read_rows(file, filename)
    first = next(rows, None)
    if first is None:
        raise ImportError_("Fayl bo'sh.")
    header = [str(c).strip() if c not in (None, "") else f"({i + 1}-ustun)" for i, c in enumerate(first[1])]
    preview = []
    for _, row in rows:
        preview.append([show(c) for c in row])
        if len(preview) >= limit:
            break
    return header, preview


def show(cell):
    if cell is None:
        return ""
    if hasattr(cell, "strftime"):
        return cell.strftime("%d.%m.%Y")
    return str(cell)


def guess_mapping(header, remembered=None):
    """{field: header text}. Columns chosen last time win, then name similarity."""
    mapping, used = {}, set()
    for field, column in (remembered or {}).items():
        if column in header and field in FIELDS:
            mapping[field] = column
            used.add(column)
    keys = {h: search_key(h) for h in header}
    order = sorted(FIELDS, key=lambda f: -max(len(w) for w in FIELDS[f][3]))
    for position in range(max(len(f[3]) for f in FIELDS.values())):
        for field in order:
            words = FIELDS[field][3]
            if field in mapping or position >= len(words):
                continue
            for column, key in keys.items():
                if column not in used and search_key(words[position]) in key:
                    mapping[field] = column
                    used.add(column)
                    break
    return mapping


def clean_row(row, header, mapping):
    """-> (values, errors). Empty optional cells become None."""
    values, errors = {}, []
    for field, (label, required, kind, _) in FIELDS.items():
        column = mapping.get(field)
        raw = None
        if column in header:
            i = header.index(column)
            raw = row[i] if i < len(row) else None
        if isinstance(raw, str):
            raw = raw.strip()
        if raw in (None, "", "-", "—"):
            if required:
                errors.append(f"{label} bo'sh")
            values[field] = None
            continue
        try:
            if kind == "money":
                values[field] = parse_decimal(raw)
                if values[field] < 0:
                    raise ParseError("Summa manfiy bo'lishi mumkin emas")
            elif kind == "date":
                values[field] = parse_date(raw)
            elif kind == "pinfl":
                digits = re.sub(r"\D", "", str(int(raw)) if isinstance(raw, float) else str(raw))
                if len(digits) != 14:
                    raise ParseError("PINFL 14 ta raqamdan iborat bo'lishi kerak")
                values[field] = digits
            else:
                text = str(int(raw)) if isinstance(raw, float) and raw.is_integer() else str(raw)
                values[field] = re.sub(r"\s+", " ", text)
                limit = 200 if field in ("insured_full_name", "beneficiary") else 80
                if len(values[field]) > limit:
                    raise ParseError("matn juda uzun")
        except ParseError as exc:
            errors.append(f"{label}: {exc}")
    start, end = values.get("period_start"), values.get("period_end")
    if start and end and end < start:
        errors.append("Davr oxiri boshidan oldin")
    return values, errors


def run_import(job) -> dict:
    """Imports good rows and lists bad ones. Each row stands alone, so one error does not stop the rest."""
    with job.file.open("rb") as f:
        rows = read_rows(f, job.filename)
        header = [str(c).strip() if c not in (None, "") else f"({i + 1}-ustun)" for i, c in enumerate(next(rows)[1])]
        report = {"created": 0, "updated": 0, "unchanged": 0, "errors": [], "error_count": 0}
        banks = {b.name_key: b for b in Bank.objects.all()}
        seen = {}
        for number, row in rows:
            values, errors = clean_row(row, header, job.mapping)
            policy_number = values.get("policy_number")
            if policy_number and policy_number in seen:
                errors.append(f"Polis raqami {seen[policy_number]}-qatorda ham bor")
            if errors:
                report["error_count"] += 1
                if len(report["errors"]) < 500:
                    report["errors"].append({"row": number, "policy": policy_number or "", "text": "; ".join(errors)})
                continue
            seen[policy_number] = number
            report[_save(job, values, banks)] += 1
    return report


@transaction.atomic
def _save(job, values, banks):
    mapped = {f for f in FIELDS if job.mapping.get(f)}
    bank_name = values.pop("beneficiary")
    bank = None
    if bank_name:
        key = bank_key(bank_name)
        bank = banks.get(key)
        if bank is None:
            bank = banks[key] = Bank.objects.get_or_create(name_key=key, defaults={"name": bank_name})[0]
    policy = Policy.objects.filter(policy_number=values["policy_number"]).first()
    created = policy is None
    policy = policy or Policy(source="import")
    before = {f.attname: getattr(policy, f.attname) for f in Policy._meta.concrete_fields}
    policy.product = job.product
    for field, value in values.items():
        if field in mapped:  # columns missing from this file keep their old value
            blank = "" if Policy._meta.get_field(field).get_internal_type() in ("CharField", "TextField") else None
            setattr(policy, field, blank if value is None else value)
    if "beneficiary" in mapped:
        policy.beneficiary = bank
    after = {f.attname: getattr(policy, f.attname) for f in Policy._meta.concrete_fields}
    if not created and before == after:
        return "unchanged"
    policy.save()
    return "created" if created else "updated"
