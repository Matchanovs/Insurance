"""Create .env for a server with strong random secrets. Usage: python3 scripts/make_env.py claims.example.uz"""
import base64
import os
import re
import secrets
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
target = root / ".env"
if len(sys.argv) != 2 or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", sys.argv[1]):
    sys.exit("Foydalanish: python3 scripts/make_env.py claims.example.uz")
if target.exists():
    sys.exit(".env allaqachon bor. Ustidan yozilmadi: eski kalitlarsiz ma'lumotlar o'qilmay qoladi.")
values = {
    "SITE_URL": f"https://{sys.argv[1]}",
    "ALLOWED_HOSTS": sys.argv[1],
    "CSRF_TRUSTED_ORIGINS": f"https://{sys.argv[1]}",
    "SECRET_KEY": secrets.token_urlsafe(50),
    "FIELD_ENCRYPTION_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode(),
    "POSTGRES_PASSWORD": secrets.token_urlsafe(24),
    "BACKUP_PASSPHRASE": secrets.token_urlsafe(32),
}
text = (root / ".env.example").read_text()
for key, value in values.items():
    text = re.sub(rf"(?m)^{key}=.*$", lambda _m, k=key, v=value: f"{k}={v}", text)
fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    f.write(text)
print(".env yaratildi.")
print("FIELD_ENCRYPTION_KEY va BACKUP_PASSPHRASE nusxasini serverdan tashqarida, xavfsiz joyda saqlang.")
