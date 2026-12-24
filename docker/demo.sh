#!/bin/bash
# Online demo with invented data: PostgreSQL, Redis, the worker and the website in one container (image built with
# DEMO=1). One container makes no outside connections, so the host can put it to sleep while nobody uses it.
# Never use this for real claims: there are no backups and no separation. See compose.prod.yaml for that.
set -euo pipefail

if [ "$(id -u)" = "0" ]; then  # a mounted disk belongs to root; PostgreSQL refuses to run as root
  mkdir -p /data && chown app:app /data
  exec setpriv --reuid=app --regid=app --init-groups env HOME=/home/app bash "$0"
fi

[ "${DEMO:-0}" = "1" ] || { echo "DEMO=1 is required"; exit 1; }
[ -n "${DEMO_PASSWORD:-}" ] || { echo "DEMO_PASSWORD is required"; exit 1; }
PG=/usr/lib/postgresql/16/bin
umask 077
mkdir -p /data/media

if [ ! -f /data/secrets.env ]; then
  python - > /data/secrets.env.tmp <<'PY'
import secrets
from cryptography.fernet import Fernet
print(f"SECRET_KEY={secrets.token_urlsafe(50)}\nFIELD_ENCRYPTION_KEY={Fernet.generate_key().decode()}")
PY
  mv /data/secrets.env.tmp /data/secrets.env
fi
set -a; . /data/secrets.env; set +a

HOST="${DEMO_DOMAIN:-${RAILWAY_PUBLIC_DOMAIN:-}}"
if [ -n "$HOST" ]; then
  export SITE_URL="https://$HOST" ALLOWED_HOSTS="$HOST,healthcheck.railway.app" CSRF_TRUSTED_ORIGINS="https://$HOST" TRUST_PROXY=1
fi
export DEBUG=0 MEDIA_ROOT=/data/media REQUIRE_ADMIN_2FA="${REQUIRE_ADMIN_2FA:-0}"
export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432 POSTGRES_USER=claimsos POSTGRES_DB=claimsos POSTGRES_PASSWORD=local
export REDIS_URL=redis://127.0.0.1:6379/0

if [ ! -f /data/pg/PG_VERSION ]; then
  rm -rf /data/pg.new
  "$PG/initdb" -D /data/pg.new -U claimsos --auth=trust --encoding=UTF8 --locale=C.UTF-8 > /dev/null
  mv /data/pg.new /data/pg
fi
rm -f /data/pg/postmaster.pid  # left behind when the previous container was stopped hard

stop() { trap - TERM INT EXIT; kill $(jobs -p) 2>/dev/null || true; "$PG/pg_ctl" -D /data/pg -m fast stop > /dev/null 2>&1 || true; }
trap 'stop; exit 0' TERM INT
trap stop EXIT

"$PG/postgres" -D /data/pg -k /tmp -c listen_addresses=127.0.0.1 -c shared_buffers=32MB -c max_connections=40 \
  -c max_wal_size=128MB -c min_wal_size=32MB &
redis-server --bind 127.0.0.1 --save "" --appendonly no --dir /tmp --loglevel warning &
for _ in $(seq 60); do "$PG/pg_isready" -q -h 127.0.0.1 -U claimsos && break; sleep 0.5; done
"$PG/psql" -h 127.0.0.1 -U claimsos -d postgres -tAc "select 1 from pg_database where datname='claimsos'" | grep -q 1 \
  || "$PG/createdb" -h 127.0.0.1 -U claimsos claimsos

python manage.py migrate --noinput
celery -A config worker --beat --schedule /tmp/celerybeat --loglevel INFO --concurrency 1 &
python manage.py seed_demo --if-missing
gunicorn config.wsgi --bind "0.0.0.0:${PORT:-8000}" --workers 1 --threads 4 --timeout 120 --access-logfile - &
wait -n || true
echo "a demo process stopped; restarting"
exit 1
