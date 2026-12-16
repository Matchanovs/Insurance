"""Staff dashboard: see claims, fix document types by hand, read and send
queued email replies. Protected with a username and password
(ADMIN_USER / ADMIN_PASSWORD)."""
from __future__ import annotations

import json
import secrets
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from ..service import ClaimsService

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
STATUSES = ["collecting", "complete", "in_review", "closed"]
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

    def render(request: Request, name: str, **ctx):
        ctx.update(company=s.company_name, auto_reply=s.email_auto_reply,
                   email_on=s.email_enabled, telegram_on=s.telegram_enabled)
        return TEMPLATES.TemplateResponse(request, name, ctx)

    @app.get("/health", response_class=PlainTextResponse)
    def health():
        return "ok"

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request, status: str | None = None, _=Depends(auth)):
        claims = store.list_claims(status if status in STATUSES else None)
        rows = []
        for c in claims:
            p = service.product(c)
            res = service.check(c["id"]) if p else None
            rows.append({"c": c, "product": p.name("uz") if p else "—",
                         "missing": len(res.missing) + len(res.maybe_missing) if res else None,
                         "files": len(store.files(c["id"]))})
        return render(request, "index.html", rows=rows, stats=store.stats(), status=status,
                      statuses=STATUSES, outbox=len(store.outbox()))

    @app.get("/claims/{claim_id}", response_class=HTMLResponse)
    def claim_page(request: Request, claim_id: int, _=Depends(auth)):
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
        reply_preview = service.reply_for(claim_id, c["channel"]) if p else None
        return render(request, "claim.html", c=store.claim(claim_id), product=p, products=service.products,
                      result=result, files=files, messages=store.messages(claim_id),
                      answers=store.answers(c), statuses=STATUSES, reply_preview=reply_preview)

    @app.post("/claims/{claim_id}/product")
    def set_product(claim_id: int, product_id: str = Form(...), _=Depends(auth)):
        if product_id not in service.products:
            raise HTTPException(400, "Unknown product")
        service.set_product(claim_id, product_id)
        return RedirectResponse(f"/claims/{claim_id}", 303)

    @app.post("/claims/{claim_id}/status")
    def set_status(claim_id: int, status: str = Form(...), _=Depends(auth)):
        if status not in STATUSES:
            raise HTTPException(400)
        store.update_claim(claim_id, status=status)
        return RedirectResponse(f"/claims/{claim_id}", 303)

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
