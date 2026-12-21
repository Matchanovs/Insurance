#!/bin/sh
# Replaces ALL data on this server with a backup. Usage: ./scripts/restore.sh backups/claimsos-....tar.gpg
set -eu
cd "$(dirname "$0")/.."
[ $# -ge 1 ] && [ -f "$1" ] || { echo "Foydalanish: ./scripts/restore.sh backups/claimsos-....tar.gpg"; exit 1; }
[ -f .env ] || { echo ".env yo'q. Eski serverdagi .env nusxasini shu papkaga qo'ying."; exit 1; }
FILE=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
C="docker compose -f compose.prod.yaml"
if [ "${2:-}" != "--yes" ]; then
  echo "DIQQAT: bu serverdagi hamma ma'lumot o'chadi va zaxiradagi holatga qaytadi."
  printf "Davom etish uchun HA deb yozing: "
  read -r answer
  [ "$answer" = "HA" ] || exit 1
fi
$C build
$C stop caddy web worker beat bot backup
$C up -d --wait db redis
$C run --rm --no-deps -v "$FILE:/restore.tar.gpg:ro" backup sh /app/docker/backup.sh restore /restore.tar.gpg
$C exec -T redis redis-cli FLUSHALL
$C up -d
echo "Tiklandi va ishga tushdi."
