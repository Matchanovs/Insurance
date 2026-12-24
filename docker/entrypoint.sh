#!/bin/sh
# Starts one role of the application: web, worker, beat, bot or backup. Anything else runs as a command.
set -e

# Local use only: create secrets once and keep them in a volume. In production they must come from .env.
# config/settings.py reads the file, so commands started with "docker compose exec" find it too.
if [ "$DEBUG" = "1" ] && [ -z "$SECRET_KEY" ]; then
  if [ ! -f /secrets/dev.env ]; then
    python - > /secrets/dev.env.tmp <<'PY'
import secrets
from cryptography.fernet import Fernet
print(f"SECRET_KEY={secrets.token_urlsafe(50)}\nFIELD_ENCRYPTION_KEY={Fernet.generate_key().decode()}")
PY
    mv /secrets/dev.env.tmp /secrets/dev.env
  fi
fi

case "$1" in
  web)
    python manage.py migrate --noinput
    if [ "$DEBUG" = "1" ]; then exec python manage.py runserver 0.0.0.0:8000; fi
    exec gunicorn config.wsgi --bind 0.0.0.0:8000 --workers "${WEB_WORKERS:-3}" --timeout 60 --access-logfile - ;;
  worker) exec celery -A config worker --loglevel INFO --concurrency "${WORKER_CONCURRENCY:-2}" ;;
  beat) exec celery -A config beat --loglevel INFO --schedule /tmp/celerybeat ;;
  backup) exec sh /app/docker/backup.sh loop ;;
  bot) exec python manage.py run_bots ;;
  *) exec "$@" ;;
esac
