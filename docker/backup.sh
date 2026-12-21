#!/bin/sh
# Daily encrypted backup of the database and all documents.
#   backup.sh loop            every night at 02:30 (Asia/Tashkent); keeps 14 days, and the first of each month for a year
#   backup.sh once            one backup now
#   backup.sh restore FILE    replaces ALL data with the backup; used by scripts/restore.sh
set -eu
umask 077
export PGPASSWORD="${POSTGRES_PASSWORD:?}" PGHOST="${POSTGRES_HOST:-db}" PGUSER="${POSTGRES_USER:-claimsos}" \
       PGDATABASE="${POSTGRES_DB:-claimsos}" GNUPGHOME=/tmp/gnupg
: "${MEDIA_ROOT:?}" "${BACKUP_PASSPHRASE:?BACKUP_PASSPHRASE .env faylida kerak}"
mkdir -p /backups "$GNUPGHOME"

encrypt() { printf %s "$BACKUP_PASSPHRASE" | gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --symmetric \
  --cipher-algo AES256 -o "$2" "$1" 3<&0; }
decrypt() { printf %s "$BACKUP_PASSPHRASE" | gpg --batch --quiet --pinentry-mode loopback --passphrase-fd 3 --decrypt \
  -o "$2" "$1" 3<&0; }

once() {
  work=$(mktemp -d)
  trap 'rm -rf "${work:?}"' EXIT
  name="claimsos-$(TZ=Asia/Tashkent date +%Y%m%d-%H%M%S).tar.gpg"
  # database first: files are only ever added, so every file the database knows is in the archive
  pg_dump --format=custom --no-owner --file="$work/db.dump"
  pg_restore --list "$work/db.dump" >/dev/null
  mkdir -p "$MEDIA_ROOT"
  tar -cf "$work/all.tar" -C "$work" db.dump -C "$MEDIA_ROOT" .
  encrypt "$work/all.tar" "$work/all.gpg"
  # read it back before trusting it
  decrypt "$work/all.gpg" "$work/check.tar"
  cmp "$work/all.tar" "$work/check.tar"
  cp "$work/all.gpg" "/backups/.partial"
  mv "/backups/.partial" "/backups/$name"
  clean
  echo "Zaxira tayyor: $name"
}

clean() {
  for f in /backups/claimsos-*.tar.gpg; do
    month=$(basename "$f" | cut -c10-15)
    first=$(ls /backups/claimsos-"$month"*.tar.gpg | head -n 1)
    if [ "$f" = "$first" ]; then days=366; else days=14; fi
    find "$f" -mtime "+$days" -delete
  done
}

restore() {
  work=$(mktemp -d)
  trap 'rm -rf "${work:?}"' EXIT
  decrypt "$1" "$work/all.tar"
  mkdir "$work/files"
  tar -xf "$work/all.tar" -C "$work/files"
  pg_restore --list "$work/files/db.dump" >/dev/null
  psql -v ON_ERROR_STOP=1 -q -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
  pg_restore --no-owner --exit-on-error --single-transaction --dbname="$PGDATABASE" "$work/files/db.dump"
  mv "$work/files/db.dump" "$work/db.dump"
  mkdir -p "$MEDIA_ROOT"
  # files the backup does not know stay on disk; nothing points to them
  cp -r "$work/files/." "$MEDIA_ROOT/"
  chown -R app:app "$MEDIA_ROOT"
  echo "Tiklandi."
}

case "${1:-once}" in
  once) once ;;
  restore) restore "$2" ;;
  loop)
    while true; do
      now=$(date +%s)
      next=$(TZ=Asia/Tashkent date -d "02:30" +%s)
      [ "$next" -gt "$now" ] || next=$(TZ=Asia/Tashkent date -d "tomorrow 02:30" +%s)
      sleep $((next - now))
      sh "$0" once || echo "XATO: zaxira olinmadi" >&2
    done ;;
esac
