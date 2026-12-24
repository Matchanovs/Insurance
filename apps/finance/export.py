"""Excel report of claims and payments."""
import io

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from apps.claims.models import Claim

from .models import Payment


def build(start, end) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Da'volar"
    claims = Claim.objects.filter(created_at__date__range=(start, end)).select_related(
        "policy__beneficiary", "insured", "assigned_to").order_by("created_at")
    _fill(sheet, ["Kod", "Turi", "Holati", "Ochilgan sana", "Sug'urtalangan", "Polis", "Bank", "Mutaxassis",
                  "To'lov summasi", "Bayonnoma raqami", "Bayonnoma sanasi"], (
        [c.code, c.get_claim_type_display(), c.get_status_display(), _day(c.created_at), c.insured.full_name,
         c.policy.policy_number, str(c.policy.beneficiary or ""), str(c.assigned_to or ""), c.payout_amount,
         c.protocol_number, c.protocol_date] for c in claims))
    payments = Payment.objects.filter(paid_at__range=(start, end)).select_related(
        "claim__policy", "claim__insured", "bank").order_by("paid_at")
    _fill(book.create_sheet("To'lovlar"), ["Sana", "Da'vo", "Polis", "Sug'urtalangan", "Bank", "Summa",
                                           "To'lov topshirig'i", "Bayonnoma raqami", "Izoh"], (
        [p.paid_at, p.claim.code, p.claim.policy.policy_number, p.claim.insured.full_name, str(p.bank or ""),
         p.amount, p.payment_order_no, p.claim.protocol_number, p.comment] for p in payments))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _day(moment):
    from django.utils import timezone

    return timezone.localtime(moment).date()


def _fill(sheet, header, rows):
    sheet.append(header)
    widths = [len(h) for h in header]
    for row in rows:
        sheet.append(row)
        for i, cell in enumerate(sheet[sheet.max_row]):
            if isinstance(cell.value, str):
                cell.data_type = "s"  # text starting with "=" must never run as a formula
            elif hasattr(cell.value, "year"):
                cell.number_format = "DD.MM.YYYY"
            elif cell.value is not None:
                cell.number_format = "#,##0.00"
            widths[i] = min(max(widths[i], len(str(cell.value or ""))), 45)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width + 2
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
