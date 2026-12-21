"""Settings for tests. Values already set (compose, CI) win."""
import os

for key, value in {
    "DEBUG": "0", "SECRET_KEY": "test-only", "POSTGRES_PASSWORD": "t", "POSTGRES_HOST": "localhost",
    "FIELD_ENCRYPTION_KEY": "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=", "REQUIRE_ADMIN_2FA": "0",
}.items():
    if not os.environ.get(key):
        os.environ[key] = value

from .settings import *  # noqa: E402,F403
