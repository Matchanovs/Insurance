"""Start-up housekeeping: a storage summary in the log, and an optional one-time
removal of uploaded files (PURGE_UPLOADED_FILES=<channel>-<label>, e.g.
telegram-20261216). Each label runs once; nothing personal is logged."""
from __future__ import annotations

import logging
import os
import shutil

from .store import Store

log = logging.getLogger("claimsos")


def summary(store: Store) -> dict:
    s = {}
    for r in store.q("SELECT channel, COUNT(*) n, COUNT(DISTINCT contact) people FROM claims GROUP BY channel"):
        s[f"claims_{r['channel']}"] = r["n"]
        s[f"people_{r['channel']}"] = r["people"]
    for r in store.q("SELECT c.channel, COUNT(f.id) n, COALESCE(SUM(f.size),0) bytes "
                     "FROM files f JOIN claims c ON c.id=f.claim_id GROUP BY c.channel"):
        s[f"files_{r['channel']}"] = r["n"]
        s[f"bytes_{r['channel']}"] = r["bytes"]
    on_disk = [p for p in store.files_dir.rglob("*") if p.is_file()]
    s["files_on_disk"] = len(on_disk)
    s["bytes_on_disk"] = sum(p.stat().st_size for p in on_disk)
    return s


def purge_files(store: Store, channel: str) -> tuple[int, int]:
    """Delete every uploaded file of claims from one channel: the bytes on disk and the
    file rows (with the text and fields read from them). Claim records stay."""
    claims = store.q("SELECT id, ref FROM claims WHERE channel=?", channel)
    removed_rows = removed_disk = 0
    with store.tx():
        for c in claims:
            removed_rows += store._conn.execute("DELETE FROM files WHERE claim_id=?", (c["id"],)).rowcount
            # values read from those files go too
            store._conn.execute("DELETE FROM claim_items WHERE claim_id=?", (c["id"],))
            store._conn.execute("DELETE FROM claim_data WHERE claim_id=?", (c["id"],))
        if channel == "telegram":
            store._conn.execute("UPDATE tg_state SET pending='{}'")
    for c in claims:
        folder = store.files_dir / c["ref"]
        if folder.is_dir():
            removed_disk += sum(1 for p in folder.rglob("*") if p.is_file())
            shutil.rmtree(folder)
    with store._lock:
        store._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        store._conn.execute("VACUUM")
    return removed_rows, removed_disk


def run(store: Store) -> None:
    try:
        # a restart stops any document reading that was under way
        with store.tx() as c:
            c.execute("UPDATE claim_data SET state='failed', error='restarted' WHERE state='running'")
        log.info("storage: %s", summary(store))
        label = os.environ.get("PURGE_UPLOADED_FILES", "").strip()
        if not label:
            return
        channel = label.split("-", 1)[0]
        if channel not in ("telegram", "email"):
            log.warning("storage: PURGE_UPLOADED_FILES=%s not understood, nothing removed", label)
            return
        key = f"purge:{label}"
        if store.kv_get(key):
            log.info("storage: purge %s already done, skipping", label)
            return
        rows, disk = purge_files(store, channel)
        store.kv_set(key, "done")
        log.info("storage: purge %s removed %d file record(s) and %d file(s) on disk; now %s",
                 label, rows, disk, summary(store))
    except Exception:
        log.exception("storage: housekeeping failed")
