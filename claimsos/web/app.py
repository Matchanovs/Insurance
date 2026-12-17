"""Staff dashboard: see claims, fix document types by hand, read and send
queued email replies. Protected with a username and password
(ADMIN_USER / ADMIN_PASSWORD)."""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlparse

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .. import statuses as st
from ..service import FIELD_ORDER, ClaimsService
from . import excel

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
TONES = {"collecting": "warn", "complete": "info", "in_review": "info", "needs_docs": "warn", "rejected": "bad",
         "closed": "mute", "cancelled": "mute", "accepted": "gold", "approved": "ok", "partial": "warn",
         "pay_denied": "bad", "paid": "ok"}
TEMPLATES.env.globals.update(status_label=st.label, tone=lambda x: TONES.get(x, "mute"))
STATIC_DIR = Path(__file__).parent / "static"
MONTHS = ["yan", "fev", "mar", "apr", "may", "iyun", "iyul", "avg", "sen", "okt", "noy", "dek"]
STATUSES = st.ALL
FIELD_LABELS = {
    "patient_name": "F.I.Sh.", "policy_no": "Polis raqami", "clinic": "Klinika", "diagnosis": "Tashxis",
    "icd10": "MKB-10", "service_date": "Xizmat sanasi", "receipt_no": "Chek raqami",
    "payment_date": "To'lov sanasi", "total_amount": "Chek bo'yicha summa", "currency": "Valyuta",
}
FLASH = {
    "sent": "Mijozga bot orqali yuborildi.", "outbox": "Xabar Outbox'ga qo'yildi (email).",
    "not sent": "Holat o'zgardi, mijozga xabar yuborilmadi.", "saved": "Saqlandi.",
    "extract": "Hujjatlar qayta o'qilmoqda. Bir necha soniyadan so'ng sahifani yangilang.",
    "no_gemini": "Gemini o'chiq, hujjatlarni avtomatik o'qib bo'lmaydi.",
}
TG_PROFILE_LABELS = [("full_name", "F.I.Sh."), ("phone", "Telefon"), ("pinfl", "JShShIR"),
                     ("passport", "Pasport"), ("birth_date", "Tug'ilgan sana")]


def _mask(v, keep: int = 4) -> str:
    v = str(v or "")
    return v if len(v) <= keep else "•" * (len(v) - keep) + v[-keep:]


def _money(v):
    return "{:,.2f}".format(v).replace(",", " ")


def _amount(v):
    """Read a stored amount for display; anything unreadable counts as missing."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    try:
        return _num(str(v)) if v not in (None, "") else None
    except HTTPException:
        return None


def _num(v):
    v = (v or "").strip().replace(" ", "").replace("\u00a0", "").replace(",", ".")
    if not v:
        return None
    try:
        return float(v)
    except ValueError:
        raise HTTPException(400, f"Raqam emas: {v}")


def _parse(ts) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.strptime(str(ts)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def make_time_helpers(offset_hours: int):
    tz = timezone(timedelta(hours=offset_hours))

    def local(ts):
        d = _parse(ts)
        return d.astimezone(tz) if d else None

    def dt(ts, with_year: bool = False) -> str:
        d = local(ts)
        if not d:
            return ""
        today = datetime.now(tz).date()
        if d.date() == today:
            day = "bugun"
        elif d.date() == today - timedelta(days=1):
            day = "kecha"
        else:
            day = f"{d.day} {MONTHS[d.month - 1]}" + (f" {d.year}" if with_year or d.year != today.year else "")
        return f"{day}, {d:%H:%M}"

    def ago(ts) -> str:
        d = _parse(ts)
        if not d:
            return ""
        sec = int((datetime.now(timezone.utc) - d).total_seconds())
        if sec < 60:
            return "hozirgina"
        if sec < 3600:
            return f"{sec // 60} daqiqa oldin"
        if sec < 86400:
            return f"{sec // 3600} soat oldin"
        return f"{sec // 86400} kun oldin"

    def is_today(ts) -> bool:
        d = local(ts)
        return bool(d and d.date() == datetime.now(tz).date())

    return local, dt, ago, is_today


def review_deadline(claim, days: int, local) -> dict | None:
    """Where an accepted claim stands against its review deadline."""
    if claim["status"] not in st.PART2 or not claim["accepted_at"]:
        return None
    start = _parse(claim["accepted_at"])
    due = start + timedelta(days=days)
    d_local = due.astimezone(local(claim["accepted_at"]).tzinfo)
    due_text = f"{d_local.day} {MONTHS[d_local.month - 1]}"
    if claim["status"] in st.DECIDED:
        took = (_parse(claim["decided_at"]) or _parse(claim["updated_at"])) - start
        late = took > timedelta(days=days)
        return {"state": "done", "late": late, "due": due_text,
                "text": f"{max(took.days, 0)} kunda ko'rib chiqildi" + (" (kechikib)" if late else "")}
    left = due - datetime.now(timezone.utc)
    if left.total_seconds() < 0:
        n = max(1, int(-left.total_seconds() // 86400))
        return {"state": "overdue", "due": due_text, "days": n, "text": f"{n} kun kechikdi"}
    n = max(1, -int(-left.total_seconds() // 86400))   # whole days left, rounded up
    state = "soon" if n <= 2 else "ok"
    return {"state": state, "due": due_text, "days": n, "text": f"{n} kun qoldi"}


def _flash(result: str) -> str:
    if result.startswith("failed"):
        return "Mijozga yuborilmadi: " + result.split(":", 1)[-1].strip()
    return FLASH.get(result, result)
MAX_TEMPLATE_BYTES = 10 * 1024 * 1024


def create_app(service: ClaimsService, email_channel=None) -> FastAPI:
    app = FastAPI(title="ClaimsOS", docs_url=None, redoc_url=None, openapi_url=None)
    security = HTTPBasic(auto_error=False)
    s = service.settings
    store = service.store

    def auth(request: Request, creds: HTTPBasicCredentials | None = Depends(security)):
        if not s.admin_password:
            raise HTTPException(503, "Set ADMIN_PASSWORD to open the dashboard.")
        ok = creds is not None and secrets.compare_digest(creds.username, s.admin_user) and \
            secrets.compare_digest(creds.password, s.admin_password)
        if not ok:
            raise HTTPException(401, "Login required", headers={"WWW-Authenticate": "Basic"})
        if request.method == "POST":
            # basic protection against other sites posting forms here
            src = request.headers.get("origin") or request.headers.get("referer")
            if src and urlparse(src).netloc != request.headers.get("host"):
                raise HTTPException(403, "Cross-site request refused")
        return True

    local, dt, ago, is_today = make_time_helpers(s.tz_offset_hours)
    TEMPLATES.env.filters.update(dt=dt, ago=ago)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def deadline(c):
        return review_deadline(c, s.review_days, local)

    def waiting_chats(chats=None) -> int:
        chats = store.chats("telegram") if chats is None else chats
        return sum(1 for ch in chats if ch["last"] and ch["last"]["direction"] == "in"
                   and ch["last"]["subject"] == "chat")

    def nav_counts() -> dict:
        stats = store.stats(submitted_only=True)
        open2 = store.list_claims("accepted", limit=5000)
        return {"review": sum(stats.get(x, 0) for x in st.TO_REVIEW),
                "accepted": len(open2),
                "overdue": sum(1 for c in open2 if (deadline(c) or {}).get("state") == "overdue"),
                "chat": waiting_chats(), "outbox": len(store.outbox())}

    def render(request: Request, name: str, **ctx):
        ctx.update(company=s.company_name, auto_reply=s.email_auto_reply,
                   email_on=s.email_enabled, telegram_on=s.telegram_enabled,
                   gemini_on=service.gemini is not None, nav=nav_counts(),
                   review_days=s.review_days, deadline=deadline)
        ctx.setdefault("page", name.split(".")[0])
        return TEMPLATES.TemplateResponse(request, name, ctx)

    @app.get("/health", response_class=PlainTextResponse)
    def health():
        return "ok"

    def claim_rows(claims, with_data=False):
        rows = []
        for c in claims:
            p = service.product(c)
            res = service.check(c["id"]) if p and c["status"] in st.FILLABLE + ("in_review",) else None
            row = {"c": store.claim(c["id"]), "product": p.name("uz") if p else "—",
                   "missing": len(res.missing) + len(res.maybe_missing) if res else None,
                   "files": len(store.files(c["id"])), "deadline": deadline(c)}
            if res:
                got = len(res.received)
                row["docs"] = (got, got + len(res.missing) + len(res.maybe_missing))
            if with_data:
                d = store.claim_data(c["id"])
                row["data"] = d
                row["items_total"] = sum(i["amount"] or 0 for i in store.items(c["id"]))
                f = (d or {}).get("fields") or {}
                total = _amount(f.get("total_amount"))
                if total is not None:
                    row["total"] = _money(total) + (" " + str(f.get("currency") or "")).rstrip()
                elif row["items_total"]:
                    row["total"] = _money(row["items_total"])
                else:
                    row["total"] = ""
            rows.append(row)
        return rows

    def claim_steps(c) -> list[dict]:
        """The status bar on the claim page: done / current / todo, with a side branch when needed."""
        status = c["status"]
        order = ["submitted", "review", "accepted", "decision", "paid"]
        names = {"submitted": "Yuborildi", "review": "Tekshiruv", "accepted": "Qabul qilindi",
                 "decision": "Qaror", "paid": "To'landi"}
        at = {"collecting": 0, "complete": 0, "in_review": 1, "needs_docs": 1, "rejected": 1, "closed": 1,
              "accepted": 2, "approved": 3, "partial": 3, "pay_denied": 3, "paid": 4}.get(status, 0)
        sub = {"submitted": c["submitted_at"] or c["created_at"], "accepted": c["accepted_at"],
               "decision": c["decided_at"]}
        steps = []
        for i, key in enumerate(order):
            state = "done" if i < at else ("current" if i == at else "todo")
            label = names[key]
            if i == at and status in ("needs_docs", "rejected", "closed", "approved", "partial", "pay_denied"):
                label = st.label(status)
            if i == at and status == "paid":
                state = "done"
            tone = "bad" if i == at and status in ("rejected", "pay_denied") else \
                "warn" if i == at and status == "needs_docs" else ""
            steps.append({"label": label, "state": state, "tone": tone, "when": dt(sub.get(key)) if sub.get(key) else ""})
        return steps

    def counts(statuses):
        stats = store.stats(submitted_only=True)
        return {x: stats.get(x, 0) for x in statuses}

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, status: str | None = None, q: str = "", _=Depends(auth)):
        if status not in st.PART1:
            status = None
        claims = store.list_claims(status, submitted_only=True, search=q) if status else \
            store.list_claims(statuses=st.PART1, submitted_only=True, search=q)
        visible = store.list_claims(statuses=st.ALL, submitted_only=True, limit=5000)
        kpi = {"review": sum(1 for c in visible if c["status"] in st.TO_REVIEW),
               "needs_docs": sum(1 for c in visible if c["status"] == "needs_docs"),
               "today": sum(1 for c in visible if is_today(c["submitted_at"] or c["created_at"])),
               "accepted_today": sum(1 for c in visible if is_today(c["accepted_at"]))}
        return render(request, "index.html", rows=claim_rows(claims), counts=counts(st.PART1), status=status,
                      statuses=st.PART1, q=q, kpi=kpi, total=sum(counts(st.PART1).values()))

    @app.get("/search", response_class=HTMLResponse)
    def search(request: Request, q: str = "", _=Depends(auth)):
        q = q.strip()
        if not q:
            return RedirectResponse("/", 303)
        claims = store.list_claims(statuses=st.ALL, submitted_only=True, search=q, limit=100)
        if len(claims) == 1:
            return RedirectResponse(f"/claims/{claims[0]['id']}", 303)
        return render(request, "search.html", rows=claim_rows(claims), q=q, page="search")

    @app.get("/accepted", response_class=HTMLResponse)
    def accepted(request: Request, status: str | None = None, q: str = "", due: str = "", _=Depends(auth)):
        if status not in st.PART2:
            status = None
        claims = store.list_claims(status, search=q) if status else store.list_claims(statuses=st.PART2, search=q)
        rows = claim_rows(claims, with_data=True)
        if due in ("overdue", "soon"):
            rows = [r for r in rows if (r["deadline"] or {}).get("state") == due]
        else:
            due = ""
        open2 = [c for c in store.list_claims("accepted", limit=5000)]
        states = [(deadline(c) or {}).get("state") for c in open2]
        paid = 0.0
        for c in store.list_claims("paid", limit=5000):
            paid += sum(i["amount"] or 0 for i in store.items(c["id"]))
        kpi = {"open": len(open2), "soon": states.count("soon"), "overdue": states.count("overdue"),
               "paid": _money(paid)}
        return render(request, "accepted.html", rows=rows, counts=counts(st.PART2),
                      status=status, statuses=st.PART2, q=q, due=due, kpi=kpi)

    @app.get("/accepted/export.xlsx")
    def export_all(status: str | None = None, _=Depends(auth)):
        claims = store.list_claims(status) if status in st.PART2 else store.list_claims(statuses=st.PART2, limit=5000)
        data = excel.claims_workbook(store, claims, FIELD_ORDER, FIELD_LABELS)
        return Response(data, media_type=excel.MIME,
                        headers={"Content-Disposition": 'attachment; filename="qabul-qilinganlar.xlsx"'})

    @app.get("/claims/{claim_id}", response_class=HTMLResponse)
    def claim_page(request: Request, claim_id: int, msg: str | None = None, _=Depends(auth)):
        c = store.claim(claim_id)
        if not c:
            raise HTTPException(404)
        p = service.product(c)
        result = service.check(claim_id) if p else None
        files = []
        for f in store.files(claim_id):
            files.append({"f": f, "types": json.loads(f["doc_types"]), "auto": json.loads(f["auto_doc_types"]),
                          "problems": json.loads(f["problems"]),
                          "fields": {k: v for k, v in json.loads(f["ai_fields"] or "{}").items() if v}})
        reply_preview = service.reply_for(claim_id, "email") if p and c["channel"] == "email" else None
        profile = []
        if c["channel"] == "telegram":
            prof = store.tg_profile(c["contact"])
            for key, lab in TG_PROFILE_LABELS:
                v = prof.get(key)
                if v:
                    profile.append((lab, _mask(v) if key in ("pinfl", "passport") else v))
            if prof.get("resident") is not None:
                profile.append(("Rezident", "ha" if prof["resident"] else "yo'q"))
        c = store.claim(claim_id)
        part = st.part_of(c["status"])
        items = store.items(claim_id)
        file_names = {f["id"]: f["filename"] for f in store.files(claim_id)}
        return render(request, "claim.html", page="claim", c=c, product=p, products=service.products,
                      result=result, files=files, messages=store.messages(claim_id),
                      answers=store.answers(c), reply_preview=reply_preview, part=part,
                      part1=st.PART1, part2=st.PART2, profile=profile, flash=msg,
                      data=store.claim_data(claim_id), field_order=FIELD_ORDER, field_labels=FIELD_LABELS,
                      items=items, items_total=sum(i["amount"] or 0 for i in items), file_names=file_names,
                      steps=claim_steps(c), dl=deadline(c))

    @app.post("/claims/{claim_id}/product")
    def set_product(claim_id: int, product_id: str = Form(...), _=Depends(auth)):
        if product_id not in service.products:
            raise HTTPException(400, "Unknown product")
        service.set_product(claim_id, product_id)
        return RedirectResponse(f"/claims/{claim_id}", 303)

    @app.post("/claims/{claim_id}/status")
    def set_status(claim_id: int, status: str = Form(...), note: str = Form(""), notify: str | None = Form(None),
                   _=Depends(auth)):
        if status not in STATUSES or not store.claim(claim_id):
            raise HTTPException(400)
        if status == "needs_docs" and not note.strip():
            raise HTTPException(400, "Kamchilikni yozing: mijozga nima yetishmayotganini.")
        result = service.set_status(claim_id, status, note, notify=bool(notify))
        return RedirectResponse(f"/claims/{claim_id}?msg={quote(_flash(result))}", 303)

    @app.post("/claims/{claim_id}/data")
    async def save_data(request: Request, claim_id: int, _=Depends(auth)):
        if not store.claim(claim_id):
            raise HTTPException(404)
        form = await request.form()
        d = store.claim_data(claim_id)
        fields, edited = dict(d["fields"]), set(d["edited"])
        for key in FIELD_ORDER:
            if f"f_{key}" not in form:
                continue
            raw = str(form.get(f"f_{key}") or "").strip()
            value = _num(raw) if key == "total_amount" else raw
            if value in (None, ""):
                if key in fields:
                    fields.pop(key)
                    edited.add(key)
            elif fields.get(key) != value:
                fields[key] = value
                edited.add(key)
        store.set_claim_data(claim_id, fields=fields, edited=sorted(edited))
        return RedirectResponse(f"/claims/{claim_id}?msg={quote(FLASH['saved'])}#jadval", 303)

    @app.post("/claims/{claim_id}/items")
    def add_item(claim_id: int, name: str = Form(...), quantity: str = Form(""), unit_price: str = Form(""),
                 amount: str = Form(""), _=Depends(auth)):
        if not store.claim(claim_id) or not name.strip():
            raise HTTPException(400)
        q, u, a = _num(quantity), _num(unit_price), _num(amount)
        if a is None and q is not None and u is not None:
            a = round(q * u, 2)
        store.add_item(claim_id, name.strip(), q, u, a, source="staff")
        return RedirectResponse(f"/claims/{claim_id}#jadval", 303)

    @app.post("/items/{item_id}")
    def edit_item(item_id: int, action: str = Form("save"), name: str = Form(""), quantity: str = Form(""),
                  unit_price: str = Form(""), amount: str = Form(""), _=Depends(auth)):
        it = store.item(item_id)
        if not it:
            raise HTTPException(404)
        if action == "delete":
            store.delete_item(item_id)
        else:
            store.update_item(item_id, name=name.strip() or it["name"], quantity=_num(quantity),
                              unit_price=_num(unit_price), amount=_num(amount), source="staff")
        return RedirectResponse(f"/claims/{it['claim_id']}#jadval", 303)

    @app.post("/claims/{claim_id}/extract")
    def rerun_extract(claim_id: int, _=Depends(auth)):
        if not store.claim(claim_id):
            raise HTTPException(404)
        ok = service.start_extraction(claim_id)
        return RedirectResponse(f"/claims/{claim_id}?msg={quote(FLASH['extract'] if ok else FLASH['no_gemini'] if service.gemini is None else 'Hujjatlar hozir o‘qilmoqda.')}#jadval", 303)

    @app.get("/claims/{claim_id}/export.xlsx")
    def export_one(claim_id: int, _=Depends(auth)):
        c = store.claim(claim_id)
        if not c:
            raise HTTPException(404)
        data = excel.claims_workbook(store, [c], FIELD_ORDER, FIELD_LABELS)
        return Response(data, media_type=excel.MIME,
                        headers={"Content-Disposition": f'attachment; filename="{c["ref"]}.xlsx"'})

    # ---- chat with Telegram customers ---------------------------------------------------
    @app.get("/chat", response_class=HTMLResponse)
    def chat_list(request: Request, _=Depends(auth)):
        return render(request, "chat.html", chats=store.chats("telegram"), current=None, page="chat")

    @app.get("/chat/{address}", response_class=HTMLResponse)
    def chat_page(request: Request, address: str, msg: str | None = None, _=Depends(auth)):
        prof = store.tg_profile(address)
        if not prof:
            raise HTTPException(404)
        claims = store.q("SELECT * FROM claims WHERE channel='telegram' AND contact=? AND submitted_at IS NOT NULL "
                         "ORDER BY id DESC", address)
        return render(request, "chat.html", chats=store.chats("telegram"), current=address, profile=prof,
                      conversation=store.conversation("telegram", address), claims=claims, flash=msg)

    @app.post("/chat/{address}")
    def chat_send(address: str, text: str = Form(...), _=Depends(auth)):
        if not store.tg_profile(address) or not text.strip():
            raise HTTPException(400)
        result = service.send_chat("telegram", address, text[:3500])
        note = "" if result == "sent" else f"?msg={quote(_flash(result))}"
        return RedirectResponse(f"/chat/{address}{note}#oxiri", 303)

    @app.post("/claims/{claim_id}/answers")
    async def set_answers(request: Request, claim_id: int, _=Depends(auth)):
        form = await request.form()
        c = store.claim(claim_id)
        p = service.product(c)
        for qid in (p.questions if p else {}):
            v = form.get(f"q_{qid}")
            service.set_answer(claim_id, qid, True if v == "yes" else False if v == "no" else None)
        return RedirectResponse(f"/claims/{claim_id}", 303)

    @app.post("/claims/{claim_id}/queue-reply")
    def queue_reply(claim_id: int, _=Depends(auth)):
        """Put the current missing-documents reply in the outbox (email claims)."""
        c = store.claim(claim_id)
        body = service.reply_for(claim_id, "email")
        if c["channel"] != "email" or not body:
            raise HTTPException(400, "Only for email claims with a product")
        last_in = store.one("SELECT * FROM messages WHERE claim_id=? AND direction='in' ORDER BY id DESC LIMIT 1", claim_id)
        subject = f"{c['ref']}: " + ("hujjatlar / документы")
        if last_in and last_in["subject"]:
            subject = last_in["subject"] if c["ref"] in (last_in["subject"] or "") else f"Re: {last_in['subject']} [{c['ref']}]"
        service.log_outgoing(claim_id, "email", c["contact"], subject, body, "outbox",
                             in_reply_to=last_in["external_id"] if last_in else None)
        return RedirectResponse("/outbox", 303)

    @app.post("/files/{file_id}/types")
    async def set_types(request: Request, file_id: int, _=Depends(auth)):
        form = await request.form()
        f = store.file(file_id)
        if not f:
            raise HTTPException(404)
        types = [t for t in form.getlist("types") if t]
        service.set_file_types(file_id, types, by_staff=True)
        return RedirectResponse(f"/claims/{f['claim_id']}", 303)

    @app.get("/files/{file_id}/download")
    def download(file_id: int, _=Depends(auth)):
        f = store.file(file_id)
        if not f or not f["path"]:
            raise HTTPException(404)
        path = Path(f["path"]).resolve()
        if not str(path).startswith(str(s.files_dir.resolve())) or not path.exists():
            raise HTTPException(404)
        return FileResponse(path, filename=f["filename"], media_type=f["mime"] or "application/octet-stream",
                            content_disposition_type="inline")

    @app.get("/outbox", response_class=HTMLResponse)
    def outbox(request: Request, _=Depends(auth)):
        return render(request, "outbox.html", messages=store.outbox(), smtp=bool(s.smtp_host))

    @app.post("/messages/{msg_id}/send")
    def send(msg_id: int, body: str = Form(...), _=Depends(auth)):
        m = store.message(msg_id)
        if not m or m["status"] != "outbox" or m["channel"] != "email":
            raise HTTPException(400, "Not an outbox email")
        store.update_message(msg_id, body=body)
        if email_channel is None:
            raise HTTPException(400, "Email is not configured")
        email_channel.send_queued(msg_id)
        return RedirectResponse("/outbox", 303)

    @app.post("/messages/{msg_id}/discard")
    def discard(msg_id: int, _=Depends(auth)):
        m = store.message(msg_id)
        if m and m["status"] == "outbox":
            store.update_message(msg_id, status="discarded")
        return RedirectResponse("/outbox", 303)

    def template_info(p):
        if not p.application_template:
            return None
        path = s.templates_dir / p.application_template
        return {"name": p.application_template, "size": path.stat().st_size if path.is_file() else None}

    @app.get("/checklists", response_class=HTMLResponse)
    def checklists(request: Request, saved: str | None = None, _=Depends(auth)):
        templates = {pid: template_info(p) for pid, p in service.products.items()}
        return render(request, "checklists.html", products=service.products, templates=templates, saved=saved)

    @app.post("/checklists/{product_id}/template")
    async def upload_template(product_id: str, file: UploadFile = File(...), _=Depends(auth)):
        p = service.products.get(product_id)
        if p is None or not p.application_template:
            raise HTTPException(404, "This checklist has no application_template set.")
        data = await file.read(MAX_TEMPLATE_BYTES + 1)
        if not data or len(data) > MAX_TEMPLATE_BYTES:
            raise HTTPException(400, "The file is empty or larger than 10 MB.")
        if not (data.startswith(b"%PDF") or data.startswith(b"PK")):
            raise HTTPException(400, "Upload a PDF or a Word (.docx) file.")
        s.templates_dir.mkdir(parents=True, exist_ok=True)
        target = s.templates_dir / p.application_template
        tmp = target.with_suffix(target.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(target)
        return RedirectResponse(f"/checklists?saved={product_id}", 303)

    return app
