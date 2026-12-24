# ClaimsOS MVP — Specification

Product: credit life insurance claims (death + group I disability) for life insurers in Uzbekistan.
Volume per insurer: up to ~50 claims/month. Current cycle: 1–2 weeks. **The slowest step today is writing the
committee protocol** — the MVP's main value is generating it automatically and correctly.

---

## 1. Actors and roles

| Role (code) | Uzbek label | Who | Can |
| --- | --- | --- | --- |
| `admin` | Administrator | Company admin | Configure everything for the tenant; manage users. Cannot see claim personal data unless also given another role |
| `specialist` | Da'vo mutaxassisi | Claims specialist | Create/edit claims assigned to them, request documents, run checks, draft protocol, send to committee |
| `secretary` | Qo'mita kotibi | Committee secretary | Prepare the meeting, finalize protocol numbering, collect approvals |
| `committee_member` | Qo'mita a'zosi | Chair, deputy, members, legal counsel | Read claims sent to committee, **approve** or **return with comment** |
| `finance` | Moliya | Accountant | See approved claims, register payment, close claim |
| `viewer` | Kuzatuvchi | Management | Read-only dashboards |

A user can hold several roles. External parties do **not** log in: the **bank** sends email; **relatives**
use the Telegram bot or email.

## 2. End-to-end process (credit life, death)

1. **Bank notice arrives by email** to a mailbox the insurer connected. Attachment: PDF/JPG/PNG
   "ma'lumotnoma" containing: borrower full name, loan contract number, loan amount, principal balance,
   accrued interest, total debt, relatives' contact phones. One email can contain one or several borrowers.
2. System creates an **Intake item**, runs OCR, extracts candidate fields, tries to match a **Policy**
   (by loan contract number, then by borrower full name + birth date) in the policy registry.
3. Specialist reviews the intake, corrects fields, and clicks **"Da'vo ochish"** → a **Claim** is created
   (status `DOCS_COLLECTING`), linked to the policy, with the bank as beneficiary.
4. Specialist calls a relative by phone and sends them a **Telegram deep link** (or the bot's name + claim
   code) from the claim page. Relative opens the bot, confirms phone number, sees the checklist and uploads:
   - death certificate (o'lim guvohnomasi)
   - medical certificate of death with cause (o'lim haqida ma'lumotnoma)
   - passport of the deceased
   - passport of the applicant (relative)
   - application (ariza) — free-form or the company's form
   Relatives may also email documents; the system matches them to the claim by claim code in the subject, or the
   specialist attaches them manually from the intake inbox.
5. Reminders: specialist can press "Eslatma yuborish" (Telegram message), and/or the system sends an automatic
   reminder every N days (configurable, default 3) while documents are missing. Phone follow-ups are logged
   manually as a note.
6. When the checklist is complete → status `UNDER_REVIEW`. Specialist fills/confirms the **claim facts form**
   (pre-filled from OCR, every field editable, each field shows its source document) and runs **Checks** (§6).
7. Specialist clicks **"Bayonnoma loyihasi"** → the system renders the protocol .docx from the company
   template (§7). Specialist downloads/previews, fixes facts in the form if needed and regenerates.
   (Editing the Word file by hand is allowed: the specialist can upload a corrected final .docx.)
8. Specialist sends to committee → status `COMMITTEE_REVIEW`. Every configured committee member gets a
   notification (web + optional Telegram). Each member opens the claim, reads the protocol and either
   **Approves** or **Returns with a comment**. Approvals are parallel (order not enforced).
   - Any **return** → status back to `UNDER_REVIEW`, all collected approvals are cleared, comment shown to the
     specialist. After fixes, it goes to committee again (new round, round number shown).
   - All required members approved → status `APPROVED`. Protocol number is assigned at this moment
     (format configurable, default `ALI-01/0077/{seq}` with a per-tenant sequence) and the final .docx is
     generated and frozen (stored as a separate immutable file with SHA-256).
9. Finance sees approved claims, records the payment to the bank (date, amount, payment order no.) → `PAID`.
   Then `CLOSED`.
10. **Rejection**: the committee can decide to reject (a member with `chair` flag chooses "Rad etish" with
    reason code + text) → `REJECTED` → `CLOSED`. A rejection protocol template is configurable (see §11 OPEN-4).

Group I disability follows the same flow with a different checklist (§5) and different protocol template.

## 3. Claim statuses and allowed transitions

| From | To | Who | Condition |
| --- | --- | --- | --- |
| — | `DOCS_COLLECTING` | specialist | created from intake or manually |
| `DOCS_COLLECTING` | `UNDER_REVIEW` | system/specialist | all required documents present and accepted |
| `UNDER_REVIEW` | `DOCS_COLLECTING` | specialist | a document rejected/missing |
| `UNDER_REVIEW` | `COMMITTEE_REVIEW` | specialist | protocol draft exists, no blocking check failures (warnings require a written justification) |
| `COMMITTEE_REVIEW` | `UNDER_REVIEW` | committee member | "Return" with mandatory comment |
| `COMMITTEE_REVIEW` | `APPROVED` | system | all required members approved |
| `COMMITTEE_REVIEW` | `REJECTED` | chair | rejection with reason |
| `APPROVED` | `PAID` | finance | payment registered |
| `PAID`, `REJECTED` | `CLOSED` | finance/system | — |

SLA timers per status are configurable (defaults: `UNDER_REVIEW` 5 working days, `COMMITTEE_REVIEW` 3 working
days). Time in `DOCS_COLLECTING` is shown but not counted against the company (waiting on the client).

## 4. Data model (main tables)

All tables have `id` (UUID), `tenant_id`, `created_at`, `updated_at`, `created_by`.

| Model | Key fields |
| --- | --- |
| `Tenant` | name, legal_name_cyrillic, address_cyrillic (meeting place), settings JSON |
| `User` | full_name, short_name_cyrillic (e.g. "А.Умаров"), position_cyrillic, roles, telegram_chat_id, is_active |
| `Product` | code (`credit_life`), name, rules_title, rules_approved_date, offer_approved_date, clause refs (JSON) |
| `Bank` (beneficiary) | name as written in policies (e.g. «TBC Bank» АТБ), notice mailbox addresses, contacts |
| `Policy` | policy_number (e.g. EAPLH 0944001), contract_number, contract_date, period_start, period_end, insured_full_name, insured_birth_date, insured_pinfl (encrypted), sum_insured, premium, premium_paid_date, beneficiary(Bank), loan_contract_number, status, source (`import`) |
| `Party` | full_name, birth_date, pinfl (encrypted), passport (encrypted), address, phones, telegram_chat_id |
| `Claim` | code (short human code for relatives, e.g. `K-2026-0142`), product, claim_type (`death`/`disability`), policy, insured(Party), applicant(Party), applicant_relation, application_date, event_date, cause_text, status, assigned_to, round_no, protocol_number, protocol_date, payout_amount |
| `ClaimFacts` | one row per claim holding every protocol field with `value`, `source_document`, `confirmed_by` (see §7 field list) |
| `LoanDebt` | claim, loan_contract_number, loan_amount, principal_balance, interest, total_stated, total_computed, statement_date |
| `IntakeItem` | channel (`email`/`telegram`/`manual`), mailbox/bot, sender, subject, received_at, raw_message_ref, status (`new`/`linked`/`ignored`), linked_claim |
| `Document` | claim (nullable until linked), intake_item, doc_type, file, mime, sha256, ocr_text, ocr_lang, extracted JSON, review_status (`pending`/`accepted`/`rejected`), rejection_reason |
| `ChecklistTemplate` / `ChecklistItem` | product + claim_type → list of doc_type, required flag, label_uz, help text for the bot |
| `CheckResult` | claim, rule_code, severity (`info`/`warning`/`blocking`), message_uz, details JSON, overridden_by, override_reason |
| `ProtocolTemplate` | product, claim_type, decision (`approve`/`reject`), .docx file, version, is_active |
| `ProtocolDocument` | claim, round_no, kind (`draft`/`uploaded_final`/`frozen`), file, sha256, generated_at |
| `CommitteeConfig` / `CommitteeMember` | per product: members with role_in_committee (`chair`, `deputy`, `member`, `secretary`, `legal`), display order, required flag |
| `CommitteeVote` | claim, round_no, member, vote (`approve`/`return`/`reject`), comment, at |
| `Payment` | claim, amount, paid_at, payment_order_no, bank |
| `Note` | claim, author, text, kind (`call`/`internal`) |
| `MessageTemplate` | code (e.g. `docs_request`, `reminder`, `received`), channel, text_uz with placeholders |
| `Mailbox` | tenant, purpose (`bank_notices`/`relatives`), imap_host, port, username, password (encrypted), folder, last_uid, is_active |
| `TelegramBot` | tenant, bot_token (encrypted), username, is_active |
| `ApiToken` | user, name, token hash, scopes (`config`, `work`), last_used_at |
| `ConfigChange` | proposed_by, via (`web`/`mcp`), target, diff JSON, status (`draft`/`approved`/`rejected`), approved_by |
| `OutboxEvent` | type, payload JSON, processed_at, attempts |
| `AuditLog` | actor, via, action, object_type, object_id, before JSON, after JSON, at, ip |

Encrypt PINFL, passport numbers, bank credentials, bot tokens and IMAP passwords at field level
(`django-cryptography`-style or Fernet with key from env).

## 5. Document checklists (defaults, editable per tenant)

**Death (`death`)**: bank notice (ma'lumotnoma), death certificate, medical certificate of death (cause),
passport of deceased, passport of applicant, application.

**Disability (`disability`)**: bank notice, **TMEK conclusion (group I only)**, passport of insured,
application, medical documents (optional).

## 6. Checks (rule engine — deterministic, no AI)

Each rule is a Python function registered with a code, enabled/disabled and parametrised per tenant.

| Code | Rule | Default severity |
| --- | --- | --- |
| `EVENT_IN_POLICY_PERIOD` | event date within `period_start..period_end` | blocking |
| `WAITING_PERIOD` | days from contract_date to event_date < N (N configurable, default **off** — OPEN-3) | warning |
| `DEBT_SUM_MATCHES` | `principal + interest == total_stated`; show difference in tiyin | warning |
| `PAYOUT_CAP` | payout = min(total debt, sum_insured); if debt > sum insured show both (OPEN-1) | warning |
| `REGISTRY_DATE_CONSISTENT` | civil-registry (FHDYo) act date ≥ death date and same year; certificate issue date ≥ act date | warning |
| `APPLICATION_AFTER_EVENT` | application date ≥ event date | blocking |
| `BENEFICIARY_MATCHES` | bank in notice == beneficiary on policy | blocking |
| `NAME_MATCHES` | insured name on policy == name in death certificate / passport (normalised Latin/Cyrillic transliteration, tolerant to o'/ў, g'/ғ, x/х) | warning |
| `DISABILITY_GROUP_I` | TMEK conclusion group == I | blocking |
| `DOCS_COMPLETE` | all required checklist items accepted | blocking |
| `TEXT_QUOTES_BALANCED` | generated protocol has balanced quotes « » “ ” " | warning |

These rules come from real errors found in sample protocols (6 of 6 approved; 3 had stated totals that differ from
principal + interest by 1–23 tiyin; 1 had a registry act dated one year before the death; 2 had an unclosed quote).

## 7. Protocol generation

Template = the insurer's own Word protocol converted to a `docxtpl` template (Phase 7 does this from a real sample
in `samples/private/`). Structure of the approval protocol (credit life, death):

1. Header: company name, "Суғурта даъволарини кўриб чиқиш бўйича суғурта қўмитасининг",
   `{{ protocol_number }} - СОНЛИ БAЁННОМAСИ`
2. Date + city, meeting place + time
3. "ҚАТНАШДИЛАР" table: chair, deputy, members, secretary — **rendered from CommitteeConfig** (loop rows)
4. "КУН ТАРТИБИ": product name + insured name
5. "ЭШИТИЛДИ": secretary's report — event, cause, applicant & relation, application date, contract, policy,
   period; finance director confirms sum insured and premium; registry act + death certificate; rules clauses;
   payout-calculation clause; beneficiary; **debt table** (one row per loan: name, loan contract, loan amount,
   principal, interest, total; plus "Жами" row)
6. "ҚAРОР ҚИЛИНАДИ": 5 numbered decisions (info accepted; event recognised under clause; payout amount;
   chief accountant pays beneficiary per insurance-event act; control assigned to claims director)
7. Signature blocks for all committee members + legal counsel

### Placeholders (all come from `ClaimFacts` / config, never from code)

`company_name`, `protocol_number`, `protocol_date`, `city`, `meeting_address`, `meeting_time`,
`committee` (list of {role_label, short_name, position}), `secretary_short_name`, `finance_director_short_name`,
`product_name`, `insured_full_name`, `insured_birth_date`, `event_date`, `cause_text`, `applicant_full_name`,
`applicant_relation`, `application_date`, `insured_address`, `contract_date`, `contract_number`,
`policy_number`, `period_start`, `period_end`, `sum_insured_text`, `premium_text`, `premium_paid_date`,
`registry_office`, `registry_act_date`, `death_certificate_number`, `death_certificate_date`,
`rules_approved_date`, `rules_event_clause` (e.g. "4-бўлими 4.1 (б)"), `rules_exclusion_clause` ("5.1"),
`rules_payout_clause` ("13.1"), `offer_approved_date`, `offer_payout_clause` ("8.1"), `beneficiary_name`,
`bank_notice_date`, `loans` (list of {n, insured_full_name, loan_contract_number, loan_amount, principal,
interest, total}), `loans_total` {loan_amount, principal, interest, total}, `payout_text`,
`chief_accountant_short_name`, `control_person_short_name`.

`*_text` amounts use `reference/amount_words.py` → e.g.
`2 024 124,19 (Икки миллион йигирма тўрт минг бир юз йигирма тўрт) сўм 19 тийин`. That function is verified
against all 16 amounts in the real protocols — reuse it, do not rewrite it.

### Fidelity test (mandatory)

For each real sample protocol in `samples/private/` (local only, not in CI): extract its facts, render the
template with them, convert both documents to plain text and assert they are identical except for whitespace.
For CI, commit one **fake** sample (invented names/numbers) rendered from the template and its expected text.

## 8. Intake channels

### Email (IMAP)
- Tenant admin adds mailboxes in the admin UI (host, port, SSL, username, app password, folder, purpose).
  A "Test connection" button must work.
- Celery beat polls every 2 minutes, fetches messages with UID > `last_uid`, stores the raw .eml, saves
  attachments (pdf/jpg/jpeg/png/heic→jpg), creates `IntakeItem` + `Document`s, queues OCR.
- Never delete or move mail on the server in the MVP (read-only); remember `last_uid`.
- Messages whose subject contains a claim code (`K-2026-0142`) are auto-linked to that claim.

### Telegram bot (each insurer connects its own bot)
- Admin pastes the BotFather token; "Test" shows the bot username.
- Deep link `https://t.me/<bot>?start=<one-time token>` generated on the claim page (valid 14 days).
- Bot flow (Uzbek, buttons): greeting with company name → request phone via "share contact" button → show the
  claim's checklist with ✅/⏳ → user picks a document type → uploads photo(s)/PDF → bot confirms
  "Qabul qilindi" → checklist refreshes. Multiple photos per document allowed (e.g. passport pages).
- Bot also sends: reminders, "all documents received", and status updates using `MessageTemplate`s.
- Templates for the bot flow: a default template is shipped; the tenant can edit texts and the checklist.
  (Full custom question builder is post-MVP.)

### Web panel (staff)
Pages: Login · Inbox (intake items) · Claims list (filters by status, assignee, SLA overdue) · Claim page
(summary, timeline, documents with preview, checklist, facts form with source per field, checks, protocol
drafts, committee votes, notes, payment) · Committee queue · Finance queue · Policy registry + import ·
Admin settings (mailboxes, bot, committee, checklists, templates, messages, rules, users, API tokens,
config changes) · Audit log viewer.

## 9. Policy registry (instead of EAIS in the MVP)

EAIS/NAPP integration is **out of MVP** (no public API spec). Policies are imported from the insurer's export
(.xlsx/.csv) with a column-mapping screen; re-import updates by `policy_number`. Show import report
(created/updated/errors). The claim stores a snapshot of the policy fields used in the protocol.

## 10. MCP server (connect the user's own AI)

- Each user creates a personal API token in the web UI with scopes `work` and/or `config`.
  The AI acts **as that user** — same tenant, same role permissions, never more.
- **Work tools** (`work` scope): `list_claims(status?, overdue?)`, `get_claim(code)`,
  `missing_documents(code)`, `get_check_results(code)`, `draft_reminder(code)` → returns text, does not send,
  `send_reminder(code, text)` → creates a pending action the user confirms in the web UI,
  `get_protocol_draft(code)` → field values + download URL, `add_note(code, text)`, `search_policies(query)`.
- **Config tools** (`config` scope, admin only): `get_config(section)`, `propose_config_change(section, change)`
  → creates `ConfigChange(status=draft)`; the admin reviews a human-readable diff in the web UI and approves.
  Config tools never return claim personal data.
- Tenant setting `mcp_mask_personal_data` (default **on**): names → initials, PINFL/passport hidden,
  addresses → region only.
- Every MCP call writes `AuditLog(via='mcp')`.
- Transports: stdio script for Claude Desktop on the same computer (calls the local HTTP API with the token);
  Streamable HTTP endpoint `/mcp` when deployed behind HTTPS.
- MCP must never: approve in committee, change payment data, change audit, change roles, delete anything.

## 11. Open business questions (use the default, keep configurable, report in phase summary)

| ID | Question | MVP default |
| --- | --- | --- |
| OPEN-1 | If total debt > sum insured, what is paid? | pay min(debt, sum insured), warning shown |
| OPEN-2 | If bank's stated total ≠ principal + interest, which wins? | stated total used, warning with difference |
| OPEN-3 | Exclusions in rules clause 5.1 (waiting period, pre-existing illness, suicide…)? | waiting-period rule present but disabled; checklist of exclusions as a manual tick list |
| OPEN-4 | Rejection protocol template | needs a sample; until then rejection produces a simple decision record |
| OPEN-5 | "Insurance event act" (sug'urta hodisasi dalolatnomasi) — generate too? | not generated; template slot exists |
| OPEN-6 | Disability protocol template | needs a sample; uses death template structure with disability wording slot |
| OPEN-7 | E-IMZO signatures | not in MVP: in-platform approval + audit; printed protocol is signed on paper |
