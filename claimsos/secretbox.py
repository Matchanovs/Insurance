"""Encrypts secrets (bot token, API keys, mailbox passwords) kept in the database.

The key comes from the SETTINGS_KEY environment variable (Railway Variables), so a
copy of the database alone does not reveal the secrets. Without the key, secrets
can't be saved from the dashboard and the environment variables are used instead.
"""
from __future__ import annotations

import base64
import hashlib
import os

from cryptography.fernet import Fernet, InvalidToken


class SecretBox:
    def __init__(self, key: str | None = None):
        key = (key if key is not None else os.environ.get("SETTINGS_KEY", "")).strip()
        # any reasonably long string works: it is stretched into a Fernet key
        self._f = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.encode()).digest())) if len(key) >= 16 else None

    @property
    def ready(self) -> bool:
        return self._f is not None

    def seal(self, plain: str) -> str:
        if not self._f:
            raise RuntimeError("SETTINGS_KEY is not set")
        return self._f.encrypt(plain.encode()).decode()

    def open(self, sealed: str) -> str | None:
        """The secret, or None when it can't be read (missing or changed key)."""
        if not self._f or not sealed:
            return None
        try:
            return self._f.decrypt(sealed.encode()).decode()
        except (InvalidToken, ValueError):
            return None


def mask(secret: str | None) -> str:
    """What the dashboard shows for a saved secret: never more than the last 4 characters."""
    if not secret:
        return ""
    return "••••" + secret[-4:] if len(secret) >= 12 else "••••"
