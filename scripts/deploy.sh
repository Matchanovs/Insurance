#!/bin/sh
# First start and every later update on the server. Usage: ./scripts/deploy.sh claims.example.uz
set -eu
cd "$(dirname "$0")/.."
command -v docker >/dev/null || { echo "Avval Docker o'rnating (docs/DEPLOY.md)"; exit 1; }
if [ ! -f .env ]; then
  [ $# -eq 1 ] || { echo "Foydalanish: ./scripts/deploy.sh claims.example.uz"; exit 1; }
  python3 scripts/make_env.py "$1"
fi
C="docker compose -f compose.prod.yaml"
$C build --pull
if [ -n "$($C ps -q db 2>/dev/null)" ]; then
  echo "Yangilashdan oldin zaxira olinmoqda..."
  $C run --rm --no-deps backup sh /app/docker/backup.sh once
fi
$C up -d --remove-orphans --wait --wait-timeout 300 caddy web worker beat bot db redis
$C up -d backup
$C ps
echo "Tayyor. Sayt: $(sed -n 's/^SITE_URL=//p' .env)"
echo "Birinchi marta bo'lsa, administrator yarating:"
echo "  $C exec web python manage.py bootstrap_tenant"
