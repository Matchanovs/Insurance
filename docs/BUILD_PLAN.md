# ClaimsOS MVP — Build plan

Build strictly in this order. Each phase ends with working software the owner can test by hand.
Prompt to start any phase (the owner pastes it into Claude Code):

> Read CLAUDE.md, docs/SPEC.md and docs/BUILD_PLAN.md. Implement **Phase N** only.
> First show me your plan for this phase and wait for my "ok". Then build it, run all tests,
> and finish with the summary in Uzbek and the manual test steps.

---

## Phase 0 — Foundations
**Goal:** the app starts with one command, staff can log in, every action is audited.
- Docker Compose: `web` (Django + gunicorn/runserver), `db` (Postgres 16), `redis`, `worker` (Celery),
  `beat` (Celery beat). Healthchecks. Volumes for db and media.
- Django project per CLAUDE.md layout; settings from `.env`; `.env.example` complete.
- Apps: `tenants`, `accounts` (custom User, roles), `audit` (AuditLog + helper + middleware for request user/IP),
  `configuration` (Tenant settings page).
- Login/logout, password change, role-based menu, Uzbek UI base layout.
- Management command `bootstrap_tenant` (creates a tenant + first admin interactively).
- Field encryption helper (Fernet key from env) with tests.
- Tenant isolation manager + test that tenant A cannot read tenant B.

**Acceptance:** `docker compose up --build` on a clean machine → open http://localhost:8000 → log in → see empty
dashboard; audit log page shows the login. All tests pass.

## Phase 1 — Policy registry
- Models `Product`, `Bank`, `Policy`. Seed product `credit_life` with clause refs editable in admin.
- Import .xlsx/.csv → column-mapping screen (remember mapping per tenant) → preview first 20 rows →
  import with report (created/updated/errors with row numbers). Decimal and DD.MM.YYYY parsing with tests.
- Policy list with search (policy no., contract no., loan contract no., name) and policy detail page.

**Acceptance:** owner imports a real export of ~100 policies; errors are clearly listed; search finds a policy
by loan contract number.

## Phase 2 — Claims core
- Models `Party`, `Claim`, `LoanDebt`, `Note`, `ClaimFacts` (fields from SPEC §7, each with source + confirmed).
- `claims.services.transition` with the transition table of SPEC §3, permission checks, audit, `OutboxEvent`.
- Outbox dispatcher (Celery task, idempotent handlers, retries).
- Claims list (filters, SLA badge), claim page (summary, timeline from audit, notes), manual "create claim"
  from a policy, assignment to specialist. Claim code generator `K-YYYY-NNNN` per tenant.

**Acceptance:** owner creates a claim from a policy, adds a call note, sees the timeline; an illegal transition
is refused with a clear Uzbek message (tested).

## Phase 3 — Documents, OCR, checklist
- Models `Document`, `ChecklistTemplate`, `ChecklistItem`; default checklists from SPEC §5.
- Upload on the claim page (drag & drop, multiple files), preview images/PDF in the browser, SHA-256 dedupe.
- OCR task: text PDFs via pdfplumber; scans/images via Tesseract (`uzb+uzb_cyrl+rus+eng`); store text + language.
- Extraction for the **bank notice**: regex/heuristic parsers for loan contract no., amounts, names, phones,
  with confidence; owner can correct. Unit tests on `samples/fake/` documents (create realistic fake ones).
- Specialist accepts/rejects each document with reason; checklist ✅/⏳; auto-transition to `UNDER_REVIEW`
  when complete.

**Acceptance:** owner uploads a real bank notice photo; amounts and loan number are suggested; she corrects one
field; checklist updates.

## Phase 4 — Email intake (real IMAP)
- `Mailbox` admin with "Test connection". Celery beat polling every 2 min (configurable). Read-only.
- Intake inbox page: new items, attachments, OCR suggestions, matched policy, buttons "Da'vo ochish",
  "Mavjud da'voga biriktirish", "E'tiborsiz qoldirish".
- Auto-link by claim code in subject. Handle duplicates (same Message-ID) and large attachments.
- Tests with a local IMAP test server (e.g. GreenMail in compose `profiles: [test]`) — no mocks of our own code.

**Acceptance:** owner connects a real mailbox (Gmail app password or company mail), sends an email with a PDF from
her phone, and within 2–3 minutes it appears in the inbox; she opens a claim from it.

## Phase 5 — Telegram bot (real bot)
- `TelegramBot` admin with token + "Test". Separate `bot` service in compose (aiogram, long polling).
- Deep link per claim; phone verification via contact share; checklist flow; photo/PDF upload into the claim;
  confirmations; reminders (manual button + automatic every N days); `MessageTemplate` editing in admin.
- Rate limiting and file-size limits; clear Uzbek errors.

**Acceptance:** owner creates her own test bot in BotFather, connects it, opens the deep link on her phone,
uploads a passport photo — it appears on the claim page under the right checklist item within seconds.

## Phase 6 — Facts form + checks
- Facts form on the claim page: every protocol field, pre-filled from extracted data, with the source document
  link and a "tasdiqlandi" tick; validation for dates and money.
- Rules engine with all rules of SPEC §6, per-tenant enable/parameters, results panel with severity colours,
  override with mandatory justification (audited). Blocking failures prevent sending to committee.
- Tests: one test per rule, including the real-world cases (1–23 tiyin difference; registry act a year early).

**Acceptance:** owner enters a debt where principal + interest ≠ total and sees the warning with the exact difference.

## Phase 7 — Protocol generator
- Convert the owner's real approval protocol (`samples/private/*.docx`) into `templates/credit_life_death_approve.docx`
  for `docxtpl`, keeping all formatting; committee and loans as table loops. Store as `ProtocolTemplate` (upload
  in admin; versioned).
- Use `reference/amount_words.py` (copy into `apps/protocols/`) with its 16 tests.
- Render draft .docx from `ClaimFacts`; download and in-browser preview (convert to PDF with LibreOffice headless
  in the worker). Upload of a hand-corrected final .docx.
- **Fidelity test** (SPEC §7) against each private sample locally + one committed fake sample in CI.

**Acceptance:** for each of the owner's 6 real protocols, re-entering the facts produces a document whose text is
identical to the original (except the known typos, which the checks flag).

## Phase 8 — Committee
- `CommitteeConfig` admin (members, roles, order, required flag) per product.
- Send to committee → notifications (web + Telegram for members who linked their Telegram).
- Committee queue; claim view for members; Approve / Return (comment required) / Reject (chair only).
- Rounds: a return clears approvals and increments `round_no`; history of all rounds visible.
- All approved → assign protocol number from the tenant sequence, render the final protocol, freeze it (SHA-256),
  status `APPROVED`. Printable signature sheet.

**Acceptance:** owner sets up 3 test members, one returns with a comment, specialist fixes, second round is
approved by all, the final protocol has a number and cannot be changed.

## Phase 9 — Payment, closing, reports
- Finance queue; register payment (amount defaults to payout, order no., date) → `PAID` → `CLOSED`.
- Dashboard: claims by status, overdue SLA, average days per stage, monthly totals.
- Excel export of claims and payments for a date range.

**Acceptance:** a claim goes from bank email to `CLOSED` without leaving the platform; the export opens in Excel.

## Phase 10 — MCP server
- `ApiToken` UI (create, name, scopes, revoke; token shown once).
- MCP tools of SPEC §10 with permission checks identical to the web UI, masking setting, audit `via='mcp'`.
- stdio entry point `python -m apps.mcp_server.stdio --url http://localhost:8000 --token ...` and documented
  Claude Desktop config snippet; Streamable HTTP endpoint `/mcp` for later deployment.
- Pending-action pattern: `send_reminder` from MCP appears in the web UI as "AI taklifi" to confirm.
- Tests: each tool, permission denial, masking, tenant isolation.

**Acceptance:** owner connects Claude Desktop to her local ClaimsOS, asks "qaysi da'volarda hujjat yetishmayapti?",
gets a correct answer; asks it to draft a reminder; confirms it in the web UI; relative receives it in Telegram.

## Phase 11 — Configuration via AI, with approval and versions
- `ConfigChange` drafts from web or MCP, human-readable diff page, approve/reject, version history, one-click
  rollback. Config tools of SPEC §10.
- "Dry run": before approving a checklist/rule change, show how the last 20 closed claims would be affected.

**Acceptance:** owner tells her AI "nogironlik uchun TMEK xulosasini majburiy qil", sees the draft and diff,
approves it, and the checklist changes; rollback restores the old version.

## Phase 12 — Production deployment
- Production compose (gunicorn, nginx/Caddy with automatic HTTPS), Telegram webhook option, daily encrypted
  Postgres + media backups with a tested restore script, Sentry, basic uptime check.
- Step-by-step Uzbek guide to rent a VPS in Uzbekistan, point a domain, and deploy with one script.
- Security checklist: DEBUG off, strong secrets, admin 2FA (django-otp), session timeout 30 min, file access via
  signed short-lived URLs.

**Acceptance:** the platform runs at https://<domain>, survives a server reboot, and a backup restores on a fresh server.
