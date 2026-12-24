"""Starter Word templates built in code, in the structure of SPEC §7.

They let a new company work at once. The company's own Word protocol, turned into a template, replaces them in
Sozlamalar -> Bayonnoma shablonlari.
"""
import io

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt


def _doc():
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin, section.right_margin = Cm(2.5), Cm(1.5)
    section.top_margin = section.bottom_margin = Cm(2)
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "Times New Roman", Pt(12)
    style.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
    style.paragraph_format.space_after = Pt(6)
    return doc


def _p(doc, text, bold=False, align=None, indent=True):
    p = doc.add_paragraph()
    p.add_run(text).bold = bold
    p.alignment = {"center": WD_ALIGN_PARAGRAPH.CENTER, "left": WD_ALIGN_PARAGRAPH.LEFT}.get(
        align, WD_ALIGN_PARAGRAPH.JUSTIFY)
    if indent and align is None:
        p.paragraph_format.first_line_indent = Cm(1.25)
    return p


def _table(doc, rows, widths, borders=True, size=11, bold_rows=()):
    table = doc.add_table(rows=len(rows), cols=len(widths))
    if borders:
        table.style = "Table Grid"
    table.autofit = False
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            cell = table.cell(i, j)
            cell.width = Cm(widths[j])
            run = cell.paragraphs[0].add_run(text)
            run.font.size, run.bold = Pt(size), i in bold_rows
            cell.paragraphs[0].paragraph_format.space_after = Pt(2)
            cell.paragraphs[0].paragraph_format.keep_with_next = i in bold_rows and i < len(rows) - 1
        cant_split = OxmlElement("w:cantSplit")
        table.rows[i]._tr.get_or_add_trPr().append(cant_split)
    doc.add_paragraph()
    return table


def _bytes(doc):
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _head(doc):
    _p(doc, "{{ company_name }}", True, "center")
    _p(doc, "Суғурта даъволарини кўриб чиқиш бўйича суғурта қўмитасининг", True, "center")
    _p(doc, "{{ protocol_number }} - СОНЛИ БАЁННОМАСИ", True, "center")
    _table(doc, [["{{ protocol_date }} йил", "{{ city }}"],
                 ["Йиғилиш жойи: {{ meeting_address }}", "Вақти: {{ meeting_time }}"]], [10, 7], borders=False)
    _p(doc, "ҚАТНАШДИЛАР:", True, "left")
    _table(doc, [["{%tr for m in committee %}", "", ""],
                 ["{{ m.role_label }}", "{{ m.short_name }}", "{{ m.position }}"],
                 ["{%tr endfor %}", "", ""]], [5, 4, 8])


def _loans(doc):
    head = ["№", "Қарз олувчи", "Кредит шартномаси", "Кредит суммаси", "Асосий қарз", "Фоиз", "Жами"]
    row = ["{{ x.n }}", "{{ x.insured_full_name }}", "{{ x.loan_contract_number }}", "{{ x.loan_amount }}",
           "{{ x.principal }}", "{{ x.interest }}", "{{ x.total }}"]
    total = ["", "Жами", "", "{{ loans_total.loan_amount }}", "{{ loans_total.principal }}",
             "{{ loans_total.interest }}", "{{ loans_total.total }}"]
    blank = [""] * 6
    _table(doc, [head, ["{%tr for x in loans %}", *blank], row, ["{%tr endfor %}", *blank], total],
           [0.8, 3.7, 2.7, 2.6, 2.6, 2.1, 2.5], size=9, bold_rows=(0, 4))


def _signatures(doc):
    _p(doc, "ИМЗОЛАР:", True, "left")
    _table(doc, [["{%tr for m in committee %}", "", ""],
                 ["{{ m.role_label }}", "____________________", "{{ m.short_name }}"],
                 ["{%tr endfor %}", "", ""]], [7, 5, 5], borders=False)


_AGENDA = {
    "death": "Суғурталанган шахс {{ insured_full_name }}нинг вафоти муносабати билан «{{ product_name }}» "
             "маҳсулоти бўйича тушган аризани кўриб чиқиш.",
    "disability": "Суғурталанган шахс {{ insured_full_name }}га {{ disability_group }} гуруҳ ногиронлиги "
                  "белгиланиши муносабати билан «{{ product_name }}» маҳсулоти бўйича тушган аризани кўриб чиқиш.",
}
_EVENT = {
    "death": "Қўмита котиби {{ secretary_short_name }} маълум қилдики, суғурталанган шахс {{ insured_full_name }} "
             "({{ insured_birth_date }} йилда туғилган, яшаш манзили: {{ insured_address }}) {{ event_date }} йилда "
             "вафот этган. Ўлим сабаби: {{ cause_text }}.",
    "disability": "Қўмита котиби {{ secretary_short_name }} маълум қилдики, суғурталанган шахс "
                  "{{ insured_full_name }} ({{ insured_birth_date }} йилда туғилган, яшаш манзили: "
                  "{{ insured_address }})га {{ event_date }} йилда {{ disability_group }} гуруҳ ногиронлиги "
                  "белгиланган. Сабаби: {{ cause_text }}.",
}
_APPLICANT = {
    "death": "Марҳумнинг {{ applicant_relation }} {{ applicant_full_name }} {{ application_date }} йилда суғурта "
             "тўловини амалга ошириш ҳақида ариза берган.",
    "disability": "{{ applicant_full_name }} {{ application_date }} йилда суғурта тўловини амалга ошириш ҳақида "
                  "ариза берган.",
}
_PROOF = {
    "death": "Ўлим ҳолати {{ registry_office }} томонидан {{ registry_act_date }} йилда қайд этилган далолатнома "
             "ёзуви ҳамда {{ death_certificate_date }} йилда берилган {{ death_certificate_number }} рақамли ўлим "
             "ҳақидаги гувоҳнома билан тасдиқланган.",
    "disability": "Ногиронлик {{ tmek_office }}нинг {{ tmek_date }} йилдаги {{ tmek_number }}-сонли хулосаси билан "
                  "тасдиқланган.",
}


def approval_template(claim_type="death") -> bytes:
    doc = _doc()
    _head(doc)
    _p(doc, "КУН ТАРТИБИ:", True, "left")
    _p(doc, _AGENDA[claim_type])
    _p(doc, "ЭШИТИЛДИ:", True, "left")
    _p(doc, _EVENT[claim_type])
    _p(doc, _APPLICANT[claim_type])
    _p(doc, "Суғурталанган шахс билан {{ contract_date }} йилда {{ contract_number }}-сонли суғурта шартномаси "
            "тузилган ва {{ policy_number }} рақамли суғурта полиси берилган. Суғурта даври {{ period_start }} "
            "йилдан {{ period_end }} йилгача.")
    _p(doc, "Молия директори {{ finance_director_short_name }} суғурта пули {{ sum_insured_text }}ни ташкил "
            "этишини ҳамда суғурта мукофоти {{ premium_text }} миқдорида {{ premium_paid_date }} йилда тўлиқ "
            "тўланганини тасдиқлади.")
    _p(doc, _PROOF[claim_type])
    _p(doc, "{{ rules_approved_date }} йилда тасдиқланган Суғурта қоидаларининг {{ rules_event_clause }} бандига "
            "мувофиқ мазкур ҳолат суғурта ҳодисаси ҳисобланади. Қоидаларнинг {{ rules_exclusion_clause }}-бандида "
            "назарда тутилган истиснолар аниқланмади.")
    _p(doc, "Суғурта тўлови Суғурта қоидаларининг {{ rules_payout_clause }}-банди ҳамда {{ offer_approved_date }} "
            "йилда тасдиқланган Офертанинг {{ offer_payout_clause }}-бандига мувофиқ ҳисобланади.")
    _p(doc, "Суғурта шартномаси бўйича наф олувчи {{ beneficiary_name }} ҳисобланади. Банкнинг "
            "{{ bank_notice_date }} йилдаги маълумотномасига кўра қарздорлик қуйидагича:")
    _loans(doc)
    _p(doc, "Юқоридагиларни инобатга олиб, суғурта қўмитаси")
    _p(doc, "ҚАРОР ҚИЛИНАДИ:", True, "center")
    for i, text in enumerate((
        "Қўмита котиби {{ secretary_short_name }}нинг ахбороти маълумот учун қабул қилинсин.",
        "Мазкур ҳолат Суғурта қоидаларининг {{ rules_event_clause }} бандига мувофиқ суғурта ҳодисаси деб "
        "тан олинсин.",
        "Суғурта тўлови {{ payout_text }} миқдорида белгилансин.",
        "Бош бухгалтер {{ chief_accountant_short_name }} суғурта ҳодисаси далолатномаси асосида суғурта тўловини "
        "наф олувчи {{ beneficiary_name }}га ўтказиб берсин.",
        "Мазкур қарор ижросини назорат қилиш {{ control_person_short_name }} зиммасига юклансин.",
    ), 1):
        _p(doc, f"{i}. {text}")
    _signatures(doc)
    return _bytes(doc)


def rejection_template() -> bytes:
    doc = _doc()
    _p(doc, "{{ company_name }}", True, "center")
    _p(doc, "Суғурта қўмитасининг қарори", True, "center")
    _p(doc, "{{ protocol_date }} йил, {{ city }}", align="center")
    _p(doc, "Суғурталанган шахс: {{ insured_full_name }}. Суғурта полиси: {{ policy_number }}, шартнома "
            "{{ contract_number }}, {{ contract_date }} йил.")
    _p(doc, "Ариза берувчи: {{ applicant_full_name }}, ариза санаси {{ application_date }} йил.")
    _p(doc, "Суғурта қўмитаси тақдим этилган ҳужжатларни кўриб чиқиб, суғурта тўловини рад этишга қарор қилди.")
    _p(doc, "Асос: {{ rejection_reason }}")
    _signatures(doc)
    return _bytes(doc)
