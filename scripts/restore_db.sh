#!/usr/bin/env bash
# Restore a backup made by scripts/backup_db.sh into a NEW database. Existing databases are
# never dropped or overwritten: to recover, restore into a new name, check it, then swap
# names with the API stopped (docs/BACKUP_AND_RECOVERY.md).
#
#   scripts/restore_db.sh backups/industrialtwin-20261203T101500Z.dump industrialtwin_restored
#
# Use the same COMPOSE variable as scripts/backup_db.sh for a non-default stack.
set -euo pipefail

cd "$(dirname "$0")/.."
dump="${1:?usage: $0 <dump file> <new database name>}"
target="${2:?usage: $0 <dump file> <new database name>}"
COMPOSE="${COMPOSE:-docker compose}"

case "$target" in
  *[!a-z0-9_]* | "") echo "Database name may only contain a-z, 0-9 and _" >&2; exit 2 ;;
esac
[ -f "$dump" ] || { echo "No such file: $dump" >&2; exit 2; }
if [ -f "$dump.sha256" ]; then
  (cd "$(dirname "$dump")" && { sha256sum -c "$(basename "$dump").sha256" 2>/dev/null \
    || shasum -a 256 -c "$(basename "$dump").sha256"; }) >/dev/null \
    || { echo "Checksum mismatch for $dump" >&2; exit 1; }
  echo "Checksum OK."
fi

# shellcheck disable=SC2016  # expanded by the container's shell, not this one
DB_USER="$($COMPOSE exec -T db sh -c 'printf %s "$POSTGRES_USER"')"
psql_admin() { $COMPOSE exec -T db psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d postgres -qAt "$@"; }
psql_target() { $COMPOSE exec -T db psql -v ON_ERROR_STOP=1 -U "$DB_USER" -d "$target" -qAt "$@"; }

exists="$(psql_admin -c "SELECT 1 FROM pg_database WHERE datname = '$target'")"
if [ -n "$exists" ]; then
  echo "Database $target already exists; refusing to overwrite it. Choose a new name." >&2
  exit 1
fi

echo "Creating $target ..."
psql_admin -c "CREATE DATABASE \"$target\""
# TimescaleDB: restore hypertables in the extension's restore mode.
psql_target -c "CREATE EXTENSION IF NOT EXISTS timescaledb" >/dev/null 2>&1 || true
timescale="$(psql_target -c "SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")"
[ -n "$timescale" ] && psql_target -c "SELECT timescaledb_pre_restore()" >/dev/null

echo "Restoring $dump into $target ..."
$COMPOSE exec -T db pg_restore -U "$DB_USER" -d "$target" --no-owner --no-privileges \
  --exit-on-error < "$dump"

[ -n "$timescale" ] && psql_target -c "SELECT timescaledb_post_restore()" >/dev/null
psql_target -c "ANALYZE" >/dev/null
echo "Restored into $target (migration $(psql_target -c 'SELECT version_num FROM alembic_version'))."
