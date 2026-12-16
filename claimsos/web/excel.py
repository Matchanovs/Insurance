"""Excel export of accepted claims: one row per paid item, with the claim's values beside it."""
from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from .. import statuses as st

MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def claims_workbook(store, claims, field_order, field_labels) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Da'volar"
    head = ["Murojaat raqami", "Holati"] + [field_labels[k] for k in field_order] + \
           ["Xizmat / dori", "Soni", "Narxi", "Summa", "Qatorlar jami"]
    ws.append(head)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for c in claims:
        fields = store.claim_data(c["id"])["fields"]
        items = store.items(c["id"])
        total = round(sum(i["amount"] or 0 for i in items), 2)
        base = [c["ref"], st.label(c["status"])] + [fields.get(k) for k in field_order]
        if not items:
            ws.append(base + [None, None, None, None, total])
        for it in items:
            ws.append(base + [it["name"], it["quantity"], it["unit_price"], it["amount"], total])
    for i, h in enumerate(head, 1):
        ws.column_dimensions[get_column_letter(i)].width = max(12, min(40, len(h) + 4))
    ws.freeze_panes = "A2"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
