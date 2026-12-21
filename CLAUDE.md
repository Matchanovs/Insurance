# ClaimsOS — rules for working in this repository

Credit life insurance claims platform (death, group I disability) for insurers in Uzbekistan.
Read `docs/SPEC.md` (what) and `docs/BUILD_PLAN.md` (in which order) first.

## Stack
Python 3.12, Django 5.2, Postgres 16, Celery + Redis, server-rendered templates with Bootstrap (vendored in
`static/vendor`, no CDN and no front-end build). Telegram: aiogram. OCR: pdfplumber + Tesseract.

## Layout
- `config/` settings, urls, celery · `templates/` all pages · `static/` · `tests/` · `samples/fake/` invented documents
- `apps/core` shared helpers (encryption, text normalisation, dates, files)
- `apps/tenants` Tenant, tenant context, `TenantModel` · `apps/accounts` users, roles, 2FA · `apps/audit` audit log
- `apps/events` outbox, notifications · `apps/configuration` tenant settings, versioned config changes
- `apps/policies` · `apps/claims` · `apps/documents` · `apps/intake` · `apps/telegram_bot` · `apps/checks`
- `apps/protocols` · `apps/committee` · `apps/finance` · `apps/mcp_server`

## Hard rules
1. **Tenant isolation.** Every tenant table extends `TenantModel`. Its default manager only returns rows of the
   current tenant and raises `TenantNotSet` when there is none. `Model.all_tenants` is for system code only
   (bot/poller loops), never for views. Background tasks run inside `tenant_context(tenant)`.
2. **All changes go through a service function** (`services.py`), which checks permission, runs in a transaction
   and writes the audit log. Views, the bot and MCP call the same services. Claim status changes only through
   `apps.claims.services.transition`.
3. **Audit log is append-only** (also enforced by a Postgres trigger). Never put secrets, PINFL or passport
   numbers in it, or in application logs.
4. **Encrypted fields** (`EncryptedTextField`) for PINFL, passport numbers, passwords, bot tokens.
5. **Money is `Decimal`**, never float. Amounts in words come only from `apps/protocols/amount_words.py`.
6. **Checks are deterministic.** No AI in checks, payout or protocol text.
7. Business values (clauses, limits, texts, committee) are configuration, never constants in code. Open business
   questions are in SPEC §11: use the default and keep it configurable.
8. Side effects (Telegram, notifications) go through the outbox; handlers must be idempotent.
9. Real customer documents live only in `samples/private/` (git-ignored). Never commit them.
10. The mailbox is read-only: never delete, move or mark mail.

## Conventions
- UI texts in Uzbek (Latin); protocol texts in Uzbek (Cyrillic). Code, comments and commits in English.
- Forms on tenant data extend `TenantForm` / `TenantModelForm` so choices stay inside the tenant.
- Tests: `pytest` (needs Postgres; see README). Do not mock our own code; use a real IMAP server and a fake
  Telegram HTTP server. Every rule, transition and permission has a test. Never skip a test to get green.
- After each phase: summary and manual test steps in Uzbek (`docs/phases/`).
