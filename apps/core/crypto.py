"""Field-level encryption (Fernet: AES-128-CBC + HMAC) with keys from the environment."""
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.db import models


class DecryptionError(Exception):
    """The stored value cannot be read with the configured keys."""


def _fernet():
    return MultiFernet([Fernet(k) for k in settings.FIELD_ENCRYPTION_KEYS])


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError("Value cannot be decrypted; check FIELD_ENCRYPTION_KEY") from exc


class EncryptedTextField(models.TextField):
    """Stored encrypted, plain in Python. Cannot be searched by value."""

    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        return encrypt(value) if value else value

    def from_db_value(self, value, expression, connection):
        return decrypt(value) if value else value

    def get_lookup(self, lookup_name):
        if lookup_name not in ("isnull",):
            raise TypeError("Encrypted fields cannot be used in filters")
        return super().get_lookup(lookup_name)


def mask(value: str | None, keep: int = 2) -> str:
    """'AB1234567' -> '•••••••67'."""
    if not value:
        return ""
    return "•" * max(len(value) - keep, 3) + value[-keep:]
