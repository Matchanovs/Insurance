# ClaimsOS: claim document intake

ClaimsOS receives insurance claim documents by **email** and through a **Telegram bot**,
recognises which document each file is, compares them with the checklist for the
insurance product, and answers the claimant with what was received and what is missing.

First products: **ixtiyoriy tibbiy sug'urta** (voluntary medical, `vmi`) and
**xalqaro tibbiy sug'urta** (international medical, `international`).

> The two checklists in `config/products/` are **drafts**. Replace them with your
> company's real lists before using this with claimants.

## How it works

1. **Email.** A claimant writes to the claims mailbox with files attached. ClaimsOS
   opens a claim with a reference like `CLM-261216-4821`, guesses the product from the
   subject, text or the documents themselves, reads every file and prepares a reply in
   Uzbek and Russian listing what is missing. When the claimant answers with more files
   and keeps the reference in the subject, they are added to the same claim.
2. **Telegram.** The claimant presses /start, picks the insurance type and gets the
   document list. Each photo or PDF they send is recognised at once; if it isn't, the
   bot asks "which document is this?" with buttons. The **Check** button asks the yes/no
   questions that decide optional documents (for example "Did you buy medicines?") and
   then replies with what is missing.
3. **Dashboard.** Staff open the web page, see every claim, open the files, fix a
   document type by hand, answer the yes/no questions, and change the status
   (collecting, complete, in review, closed). A Telegram group can be told when a claim
   has every document.

### How files are recognised

**With Gemini (optional).** If `GEMINI_API_KEY` is set, each file (PDF or photo) is sent
to Google's Gemini model, which says which checklist document it is, whether it is
readable (not blurry, not cut off) and reads the patient name, date and amount. The
dashboard shows "by AI (Gemini)" next to the result. If Gemini fails or is not set,
the keyword rules below are used instead, so the platform keeps working without it.

> Privacy: with Gemini on, claim documents (passports, medical reports) are sent to
> Google. Use a paid Gemini API plan (Google does not use paid API data to train its
> models) and check this with your company's data-protection rules first.

**Keyword rules (always available, no AI):**

* Text inside PDFs and Word files is read directly.
* Photos and scanned PDFs are read with **Tesseract OCR** (Uzbek Latin and Cyrillic,
  Russian, English).
* The file name and text are matched against the keywords of each document in the
  checklist. Cyrillic and Latin spellings are treated as the same word.
* Files that can't be recognised are shown as "not recognised": the claimant (Telegram)
  or staff (dashboard) choose the type.
* Empty, broken, password-protected, too small/blurry, unsupported and duplicate files
  are reported back to the claimant.

### Safety switches

* `EMAIL_AUTO_REPLY=false` (default): email replies are **not sent**. They wait in the
  dashboard **Outbox**, where staff can edit and press Send. Turn it to `true` only
  after testing. Even then, at most 10 replies per address per day go out
  automatically, and automatic emails (out-of-office, mailing lists, bounces, our own
  address) never get a reply.
* The mailbox is read without marking emails as read, and on the first start only
  emails from today (or `EMAIL_SINCE`) are processed, never the old history.

## Changing a checklist

Open `config/products/vmi.yaml` or `international.yaml`. Each document has:

| field | meaning |
|---|---|
| `id` | short code, no spaces |
| `names` | the name in `uz`, `ru`, `en` that the claimant sees |
| `keywords` | words that appear on that document or in its file name |
| `required` | `true` = always needed |
| `when` | needed only if the answer to this question is yes (questions are listed under `questions:`) |

To add a new product, copy one file, change `id`, the names and the documents.
The dashboard page **Checklists** shows what is loaded.

## Running on Railway

Everything is in this repository: `Dockerfile` installs OCR, `railway.json` sets the
health check. In Railway:

1. **New Project → Deploy from GitHub repo**, pick this repository (a new project,
   separate from other bots).
2. Add a **Volume** mounted at `/data` (database and claim files live there).
3. In **Variables**, add the values from `.env.example`. At minimum `ADMIN_PASSWORD`.
   Add the email values to switch email on, and `TELEGRAM_BOT_TOKEN` (from @BotFather,
   for a new bot) to switch Telegram on. Add `GEMINI_API_KEY` (from Google AI Studio)
   to switch on AI recognition. Type keys only into Railway Variables, never into
   chat, email or this repository.
4. **Settings → Networking → Generate Domain** to get the dashboard address.

Keep `EMAIL_AUTO_REPLY=false` until you've tried it with a test mailbox.

### Gmail as the claims mailbox
Turn on 2-step verification, create an **App password**, and use it as
`IMAP_PASSWORD`. Hosts: `imap.gmail.com` (993) and `smtp.gmail.com` (465).

## For developers

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt        # also install tesseract-ocr + poppler-utils for OCR
pytest -q
ADMIN_PASSWORD=pw python -m claimsos run   # dashboard on http://localhost:8000
python -m claimsos check --product vmi --no medicines file1.pdf photo.jpg
```

Code map: `claimsos/extract.py` (reading files, OCR), `classify.py` (which document),
`checker.py` (what is missing), `replies.py` (reply texts), `channels/` (email and
Telegram), `web/` (dashboard), `store.py` (SQLite).
