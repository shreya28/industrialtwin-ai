#!/usr/bin/env bash
# Back up the IndustrialTwin AI database to a compressed, checksummed pg_dump file.
#
#   scripts/backup_db.sh                       # local stack (docker compose, .env)
#   COMPOSE="docker compose -p industrialtwin-prod -f docker-compose.yml \
#     -f deploy/docker-compose.prod.yml --env-file deploy/.env.production" \
#     BACKUP_DIR=/var/backups/industrialtwin scripts/backup_db.sh
#
# Writes <BACKUP_DIR>/<db>-<UTC timestamp>.dump (custom format, restorable with
# scripts/restore_db.sh), a .sha256 checksum and a .counts file (row counts of the main
# tables just before the dump, used by scripts/test_restore.sh). The dump is verified by
# listing its table of contents. Then dumps older than BACKUP_RETENTION_DAYS (default 14)
# are removed from BACKUP_DIR — but the newest BACKUP_KEEP_MIN (default 3) are always kept.
# Only files this script created (matching <db>-*.dump) are ever removed.
set -euo pipefail

cd "$(dirname "$0")/.."
COMPOSE="${COMPOSE:-docker compose}"
BACKUP_DIR="${BACKUP_DIR:-backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
KEEP_MIN="${BACKUP_KEEP_MIN:-3}"

# Database name and user as the db container sees them (no password needed: local socket).
db_env() { $COMPOSE exec -T db sh -c "printf %s \"\$$1\""; }
DB_NAME="$(db_env POSTGRES_DB)"
DB_USER="$(db_env POSTGRES_USER)"
psql_db() { $COMPOSE exec -T db psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$DB_NAME" -qAt "$@"; }

mkdir -p "$BACKUP_DIR"
umask 077
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
dump="$BACKUP_DIR/$DB_NAME-$stamp.dump"
tmp="$dump.partial"
trap 'rm -f "$tmp"' EXIT

# Row counts of the main tables, for the restore check (scripts/test_restore.sh).
TABLES="organizations sites assets sensors users alerts incidents work_orders
        machine_predictions machine_readings audit_log"
: > "$dump.counts"
for t in $TABLES; do
  n="$(psql_db -c "SELECT CASE WHEN to_regclass('$t') IS NULL THEN -1
                              ELSE (SELECT count(*) FROM $t) END" 2>/dev/null || echo -1)"
  [ "$n" != "-1" ] && echo "$t $n" >> "$dump.counts"
done
echo "alembic_version $(psql_db -c 'SELECT version_num FROM alembic_version')" >> "$dump.counts"

echo "Dumping $DB_NAME ..."
# --no-owner/--no-privileges: restorable into a database owned by a different role.
$COMPOSE exec -T db pg_dump -U "$DB_USER" -d "$DB_NAME" --format=custom --compress=6 \
  --no-owner --no-privileges > "$tmp"

# A dump that cannot be listed is not a backup.
$COMPOSE exec -T db pg_restore --list < "$tmp" > /dev/null
mv "$tmp" "$dump"
if command -v sha256sum >/dev/null; then
  (cd "$BACKUP_DIR" && sha256sum "$(basename "$dump")" > "$(basename "$dump").sha256")
else
  (cd "$BACKUP_DIR" && shasum -a 256 "$(basename "$dump")" > "$(basename "$dump").sha256")
fi
size="$(du -h "$dump" | cut -f1)"
echo "Backup written: $dump ($size)"

# Retention: oldest first, never below KEEP_MIN, only our own files.
removed=0
i=0
# shellcheck disable=SC2045  # newest first; names are generated above (no spaces)
for f in $(ls -1t "$BACKUP_DIR"/"$DB_NAME"-*.dump 2>/dev/null); do
  i=$((i + 1))
  [ "$i" -le "$KEEP_MIN" ] && continue
  if [ -n "$(find "$f" -mtime +"$RETENTION_DAYS" -print)" ]; then
    rm -f -- "$f" "$f.sha256" "$f.counts"
    removed=$((removed + 1))
  fi
done
echo "Retention: $((i - removed)) backup(s) kept; $removed older than $RETENTION_DAYS days removed."
