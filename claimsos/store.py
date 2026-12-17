"""SQLite storage for claims, their files and the messages sent or queued."""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY,
    ref TEXT UNIQUE NOT NULL,
    product_id TEXT,
    channel TEXT NOT NULL,            -- email | telegram
    contact TEXT NOT NULL,            -- email address or telegram chat id
    contact_name TEXT,
    status TEXT NOT NULL DEFAULT 'collecting',  -- see statuses.py
    answers TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_claims_contact ON claims(channel, contact);

CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY,
    claim_id INTEGER NOT NULL REFERENCES claims(id),
    filename TEXT NOT NULL,
    mime TEXT,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    path TEXT NOT NULL,
    kind TEXT,
    doc_types TEXT NOT NULL DEFAULT '[]',
    auto_doc_types TEXT NOT NULL DEFAULT '[]',
    set_by_staff INTEGER NOT NULL DEFAULT 0,
    problems TEXT NOT NULL DEFAULT '[]',
    duplicate_of INTEGER,
    text_excerpt TEXT,
    classified_by TEXT,
    ai_fields TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_files_claim ON files(claim_id);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    claim_id INTEGER REFERENCES claims(id),
    direction TEXT NOT NULL,          -- in | out
    channel TEXT NOT NULL,
    address TEXT,
    subject TEXT,
    body TEXT,
    status TEXT NOT NULL,             -- received | outbox | sent | failed
    external_id TEXT,
    in_reply_to TEXT,
    error TEXT,
    created_at TEXT NOT NULL,
    sent_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_claim ON messages(claim_id);

CREATE TABLE IF NOT EXISTS processed (
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (source, external_id)
);

CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,        -- secrets are stored encrypted (see secretbox.py)
    secret INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tg_profile (
    chat_id TEXT PRIMARY KEY,
    full_name TEXT,
    phone TEXT,
    resident INTEGER,
    pinfl TEXT,
    passport TEXT,
    birth_date TEXT,
    registered_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS claim_data (
    claim_id INTEGER PRIMARY KEY REFERENCES claims(id),
    fields TEXT NOT NULL DEFAULT '{}',      -- values read from the documents, staff can edit
    edited TEXT NOT NULL DEFAULT '[]',      -- field names staff changed by hand
    state TEXT NOT NULL DEFAULT 'none',     -- none | running | done | failed
    error TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS claim_items (
    id INTEGER PRIMARY KEY,
    claim_id INTEGER NOT NULL REFERENCES claims(id),
    file_id INTEGER,
    name TEXT,
    quantity REAL,
    unit_price REAL,
    amount REAL,
    source TEXT NOT NULL DEFAULT 'ai',      -- ai | staff
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_claim ON claim_items(claim_id);

CREATE TABLE IF NOT EXISTS tg_state (
    chat_id TEXT PRIMARY KEY,
    claim_id INTEGER,
    pending TEXT NOT NULL DEFAULT '{}'
);
"""


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, db_path: Path, files_dir: Path):
        self.db_path = Path(db_path)
        self.files_dir = Path(files_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.executescript(SCHEMA)
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(files)")}
        if "classified_by" not in cols:
            self._conn.execute("ALTER TABLE files ADD COLUMN classified_by TEXT")
        if "ai_fields" not in cols:
            self._conn.execute("ALTER TABLE files ADD COLUMN ai_fields TEXT NOT NULL DEFAULT '{}'")
        claim_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(claims)")}
        if "policy_no" not in claim_cols:
            self._conn.execute("ALTER TABLE claims ADD COLUMN policy_no TEXT")
        if "staff_note" not in claim_cols:
            self._conn.execute("ALTER TABLE claims ADD COLUMN staff_note TEXT")
        if "submitted_at" not in claim_cols:
            self._conn.execute("ALTER TABLE claims ADD COLUMN submitted_at TEXT")
            # claims already past the claimant's own "submit" count as submitted
            self._conn.execute("UPDATE claims SET submitted_at=updated_at "
                               "WHERE status NOT IN ('collecting', 'complete', 'cancelled')")
        if "accepted_at" not in claim_cols:
            self._conn.execute("ALTER TABLE claims ADD COLUMN accepted_at TEXT")
            # claims already in part 2: count from their last change
            self._conn.execute("UPDATE claims SET accepted_at=updated_at WHERE status IN "
                               "('accepted', 'approved', 'partial', 'pay_denied', 'paid')")
        if "decided_at" not in claim_cols:
            self._conn.execute("ALTER TABLE claims ADD COLUMN decided_at TEXT")
            self._conn.execute("UPDATE claims SET decided_at=updated_at WHERE status IN "
                               "('approved', 'partial', 'pay_denied', 'paid')")
        if "mailbox" not in claim_cols:
            # which of the company's mailboxes an email claim came in on (replies go out from it)
            self._conn.execute("ALTER TABLE claims ADD COLUMN mailbox TEXT")
        tg_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(tg_state)")}
        if "lang" not in tg_cols:
            self._conn.execute("ALTER TABLE tg_state ADD COLUMN lang TEXT")

    @contextmanager
    def tx(self):
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def q(self, sql: str, *args) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, args))

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        rows = self.q(sql, *args)
        return rows[0] if rows else None

    # ---- claims -----------------------------------------------------------
    def _new_ref(self, prefix: str = "CLM") -> str:
        today = datetime.now(timezone.utc)
        day = today.strftime("%y%m%d") if prefix == "CLM" else today.strftime("%Y%m%d")
        while True:
            ref = f"{prefix}-{day}-{secrets.randbelow(9000) + 1000}"
            if not self.one("SELECT 1 FROM claims WHERE ref=?", ref):
                return ref

    def create_claim(self, channel: str, contact: str, contact_name: str | None, product_id: str | None,
                     ref_prefix: str = "CLM") -> sqlite3.Row:
        with self.tx() as c:
            ref = self._new_ref(ref_prefix)
            ts = now()
            c.execute(
                "INSERT INTO claims(ref, product_id, channel, contact, contact_name, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (ref, product_id, channel, contact, contact_name, ts, ts),
            )
        return self.claim_by_ref(ref)

    def claim(self, claim_id: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM claims WHERE id=?", claim_id)

    def claim_by_ref(self, ref: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM claims WHERE ref=?", ref.upper())

    def latest_claim_for(self, channel: str, contact: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM claims WHERE channel=? AND contact=? ORDER BY id DESC LIMIT 1", channel, contact)

    def open_claim_for(self, channel: str, contact: str) -> sqlite3.Row | None:
        return self.one(
            "SELECT * FROM claims WHERE channel=? AND contact=? AND status IN ('collecting', 'needs_docs') ORDER BY id DESC LIMIT 1",
            channel, contact,
        )

    # A Telegram claim reaches the staff only once the claimant presses "submit";
    # an email claim is there from its first message.
    VISIBLE = "(channel != 'telegram' OR submitted_at IS NOT NULL)"

    def list_claims(self, status: str | None = None, limit: int = 200, statuses=None,
                    submitted_only: bool = False, search: str = "", channels=None) -> list[sqlite3.Row]:
        where, args = [], []
        if channels:
            where.append(f"channel IN ({','.join('?' for _ in channels)})")
            args += list(channels)
        search = (search or "").strip()
        if search:
            like = "%" + search.replace("\\", "").replace("%", "").replace("_", "") + "%"
            where.append("(ref LIKE ? OR contact_name LIKE ? OR contact LIKE ? OR policy_no LIKE ?)")
            args += [like] * 4
        if status:
            where.append("status=?")
            args.append(status)
        elif statuses is not None:
            where.append(f"status IN ({','.join('?' for _ in statuses) or chr(39) * 2})")
            args += list(statuses)
        if submitted_only:
            where.append(self.VISIBLE)
        sql = "SELECT * FROM claims" + (" WHERE " + " AND ".join(where) if where else "")
        return self.q(sql + " ORDER BY updated_at DESC LIMIT ?", *args, limit)

    def delete_claim_files(self, claim_id: int) -> int:
        """Remove a claim's uploaded files: the bytes on disk and their rows."""
        rows = self.files(claim_id)
        root = self.files_dir.resolve()
        for f in rows:
            if f["path"]:
                p = Path(f["path"]).resolve()
                if str(p).startswith(str(root)) and p.is_file():
                    p.unlink()
        with self.tx() as c:
            c.execute("DELETE FROM claim_items WHERE claim_id=?", (claim_id,))
            c.execute("DELETE FROM claim_data WHERE claim_id=?", (claim_id,))
            c.execute("DELETE FROM files WHERE claim_id=?", (claim_id,))
        return len(rows)

    def update_claim(self, claim_id: int, **fields) -> None:
        if "answers" in fields and not isinstance(fields["answers"], str):
            fields["answers"] = json.dumps(fields["answers"])
        fields["updated_at"] = now()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.tx() as c:
            c.execute(f"UPDATE claims SET {cols} WHERE id=?", (*fields.values(), claim_id))

    @staticmethod
    def answers(claim: sqlite3.Row) -> dict:
        return json.loads(claim["answers"] or "{}")

    # ---- data read from the documents (part 2) ------------------------------
    def claim_data(self, claim_id: int) -> dict:
        row = self.one("SELECT * FROM claim_data WHERE claim_id=?", claim_id)
        if not row:
            return {"fields": {}, "edited": [], "state": "none", "error": None, "updated_at": None}
        return {"fields": json.loads(row["fields"] or "{}"), "edited": json.loads(row["edited"] or "[]"),
                "state": row["state"], "error": row["error"], "updated_at": row["updated_at"]}

    def set_claim_data(self, claim_id: int, **f) -> None:
        for key in ("fields", "edited"):
            if key in f and not isinstance(f[key], str):
                f[key] = json.dumps(f[key], ensure_ascii=False)
        f["updated_at"] = now()
        with self.tx() as c:
            c.execute("INSERT OR IGNORE INTO claim_data(claim_id) VALUES (?)", (claim_id,))
            cols = ", ".join(f"{k}=?" for k in f)
            c.execute(f"UPDATE claim_data SET {cols} WHERE claim_id=?", (*f.values(), claim_id))

    def items(self, claim_id: int) -> list[sqlite3.Row]:
        return self.q("SELECT * FROM claim_items WHERE claim_id=? ORDER BY id", claim_id)

    def item(self, item_id: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM claim_items WHERE id=?", item_id)

    def add_item(self, claim_id: int, name, quantity=None, unit_price=None, amount=None, file_id=None,
                 source: str = "ai") -> int:
        with self.tx() as c:
            return c.execute(
                "INSERT INTO claim_items(claim_id, file_id, name, quantity, unit_price, amount, source, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)", (claim_id, file_id, name, quantity, unit_price, amount, source, now()),
            ).lastrowid

    def update_item(self, item_id: int, **f) -> None:
        cols = ", ".join(f"{k}=?" for k in f)
        with self.tx() as c:
            c.execute(f"UPDATE claim_items SET {cols} WHERE id=?", (*f.values(), item_id))

    def delete_item(self, item_id: int) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM claim_items WHERE id=?", (item_id,))

    def clear_ai_items(self, claim_id: int) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM claim_items WHERE claim_id=? AND source='ai'", (claim_id,))

    # ---- files ------------------------------------------------------------
    def save_file_bytes(self, claim_ref: str, sha: str, filename: str, data: bytes) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in (filename or "file"))[-80:]
        folder = self.files_dir / claim_ref
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{sha[:12]}_{safe}"
        if not path.exists():
            path.write_bytes(data)
        return path

    def add_file(self, claim_id: int, **f) -> int:
        for key in ("doc_types", "auto_doc_types", "problems", "ai_fields"):
            if key in f and not isinstance(f[key], str):
                f[key] = json.dumps(f[key])
        f.setdefault("created_at", now())
        cols = ", ".join(["claim_id", *f.keys()])
        marks = ", ".join("?" for _ in range(len(f) + 1))
        with self.tx() as c:
            cur = c.execute(f"INSERT INTO files({cols}) VALUES ({marks})", (claim_id, *f.values()))
            fid = cur.lastrowid
        self.update_claim(claim_id)
        return fid

    def files(self, claim_id: int) -> list[sqlite3.Row]:
        return self.q("SELECT * FROM files WHERE claim_id=? ORDER BY id", claim_id)

    def file(self, file_id: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM files WHERE id=?", file_id)

    def file_by_hash(self, claim_id: int, sha: str) -> sqlite3.Row | None:
        return self.one("SELECT * FROM files WHERE claim_id=? AND sha256=? AND duplicate_of IS NULL", claim_id, sha)

    def set_file_types(self, file_id: int, doc_types: list[str], by_staff: bool) -> None:
        with self.tx() as c:
            c.execute(
                "UPDATE files SET doc_types=?, set_by_staff=? WHERE id=?",
                (json.dumps(doc_types), 1 if by_staff else 0, file_id),
            )

    # ---- messages ---------------------------------------------------------
    def add_message(self, **m) -> int:
        m.setdefault("created_at", now())
        cols = ", ".join(m.keys())
        marks = ", ".join("?" for _ in m)
        with self.tx() as c:
            return c.execute(f"INSERT INTO messages({cols}) VALUES ({marks})", tuple(m.values())).lastrowid

    def update_message(self, msg_id: int, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.tx() as c:
            c.execute(f"UPDATE messages SET {cols} WHERE id=?", (*fields.values(), msg_id))

    def messages(self, claim_id: int) -> list[sqlite3.Row]:
        return self.q("SELECT * FROM messages WHERE claim_id=? ORDER BY id", claim_id)

    def outbox(self) -> list[sqlite3.Row]:
        return self.q("SELECT m.*, c.ref FROM messages m LEFT JOIN claims c ON c.id=m.claim_id WHERE m.status='outbox' ORDER BY m.id DESC")

    def message(self, msg_id: int) -> sqlite3.Row | None:
        return self.one("SELECT * FROM messages WHERE id=?", msg_id)

    def last_out_message(self, claim_id: int, channel: str) -> sqlite3.Row | None:
        return self.one(
            "SELECT * FROM messages WHERE claim_id=? AND direction='out' AND channel=? ORDER BY id DESC LIMIT 1",
            claim_id, channel,
        )

    # ---- dedup ------------------------------------------------------------
    def mark_processed(self, source: str, external_id: str) -> bool:
        """Return False if this item was processed before."""
        try:
            with self.tx() as c:
                c.execute("INSERT INTO processed(source, external_id, created_at) VALUES (?,?,?)", (source, external_id, now()))
            return True
        except sqlite3.IntegrityError:
            return False

    # ---- telegram conversation state --------------------------------------
    def tg_get(self, chat_id: str) -> tuple[int | None, dict]:
        row = self.one("SELECT * FROM tg_state WHERE chat_id=?", chat_id)
        if not row:
            return None, {}
        return row["claim_id"], json.loads(row["pending"] or "{}")

    def tg_set(self, chat_id: str, claim_id: int | None, pending: dict | None = None) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO tg_state(chat_id, claim_id, pending) VALUES (?,?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET claim_id=excluded.claim_id, pending=excluded.pending",
                (chat_id, claim_id, json.dumps(pending or {})),
            )

    def tg_lang(self, chat_id: str) -> str | None:
        row = self.one("SELECT lang FROM tg_state WHERE chat_id=?", chat_id)
        return row["lang"] if row else None

    def tg_set_lang(self, chat_id: str, lang: str) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO tg_state(chat_id, lang) VALUES (?,?) "
                "ON CONFLICT(chat_id) DO UPDATE SET lang=excluded.lang",
                (chat_id, lang),
            )

    # ---- telegram profile (registration) -------------------------------------
    PROFILE_FIELDS = ("full_name", "phone", "resident", "pinfl", "passport", "birth_date", "registered_at")

    def tg_profile(self, chat_id: str) -> dict:
        row = self.one("SELECT * FROM tg_profile WHERE chat_id=?", chat_id)
        return dict(row) if row else {}

    def tg_profile_set(self, chat_id: str, **fields) -> None:
        bad = set(fields) - set(self.PROFILE_FIELDS)
        if bad:
            raise ValueError(f"unknown profile fields: {bad}")
        with self.tx() as c:
            c.execute("INSERT OR IGNORE INTO tg_profile(chat_id, updated_at) VALUES (?,?)", (chat_id, now()))
            for k, v in fields.items():
                c.execute(f"UPDATE tg_profile SET {k}=?, updated_at=? WHERE chat_id=?", (v, now(), chat_id))

    def tg_profile_clear(self, chat_id: str) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM tg_profile WHERE chat_id=?", (chat_id,))

    # ---- settings changed on the dashboard ------------------------------------------------
    def settings_rows(self) -> dict[str, sqlite3.Row]:
        return {r["key"]: r for r in self.q("SELECT * FROM app_settings")}

    def setting_put(self, key: str, value: str, secret: bool = False) -> None:
        with self.tx() as c:
            c.execute("INSERT INTO app_settings(key, value, secret, updated_at) VALUES (?, ?, ?, ?) "
                      "ON CONFLICT(key) DO UPDATE SET value=excluded.value, secret=excluded.secret, "
                      "updated_at=excluded.updated_at", (key, value, int(secret), now()))

    def set_claim_mailbox(self, claim_id: int, mailbox: str | None) -> None:
        with self.tx() as c:
            c.execute("UPDATE claims SET mailbox=? WHERE id=?", (mailbox, claim_id))

    def setting_delete(self, key: str) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM app_settings WHERE key=?", (key,))

    def kv_get(self, key: str, default: str | None = None) -> str | None:
        row = self.one("SELECT value FROM kv WHERE key=?", key)
        return row["value"] if row else default

    def kv_set(self, key: str, value: str) -> None:
        with self.tx() as c:
            c.execute("INSERT INTO kv(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def count_out_today(self, channel: str, address: str) -> int:
        day = now()[:10]
        row = self.one(
            "SELECT COUNT(*) n FROM messages WHERE direction='out' AND channel=? AND address=? AND substr(created_at,1,10)=?",
            channel, address, day,
        )
        return row["n"] if row else 0

    def conversation(self, channel: str, address: str, limit: int = 300) -> list[sqlite3.Row]:
        """Messages exchanged with one person (all their claims, plus chat), oldest first."""
        rows = self.q("SELECT m.*, c.ref FROM messages m LEFT JOIN claims c ON c.id=m.claim_id "
                      "WHERE m.channel=? AND m.address=? ORDER BY m.id DESC LIMIT ?", channel, address, limit)
        return list(reversed(rows))

    def chats(self, channel: str = "telegram") -> list[dict]:
        """Everyone who wrote to the bot, newest conversation first."""
        rows = self.q(
            "SELECT p.chat_id AS address, p.full_name, p.phone, "
            "(SELECT MAX(id) FROM messages m WHERE m.channel=? AND m.address=p.chat_id) AS last_id, "
            "(SELECT COUNT(*) FROM claims c WHERE c.channel=? AND c.contact=p.chat_id AND c.submitted_at IS NOT NULL) AS claims "
            "FROM tg_profile p", channel, channel)
        out = []
        for r in rows:
            last = self.message(r["last_id"]) if r["last_id"] else None
            out.append({"address": r["address"], "name": r["full_name"], "phone": r["phone"],
                        "claims": r["claims"], "last": last})
        out.sort(key=lambda x: x["last"]["id"] if x["last"] else 0, reverse=True)
        return out

    def stats(self, submitted_only: bool = False) -> dict:
        where = f" WHERE {self.VISIBLE}" if submitted_only else ""
        rows = self.q(f"SELECT status, COUNT(*) n FROM claims{where} GROUP BY status")
        return {r["status"]: r["n"] for r in rows}
