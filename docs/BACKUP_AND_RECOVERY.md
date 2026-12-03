# Backup and recovery (milestone 12)

What to back up, how to restore it, and how to roll back a release. Every command here
**reads** the live database or writes to a **new** one. None of them drops or overwrites
existing data. Replacing a live database is a separate, deliberate manual step (section 4).

## 1. What holds state

| Volume / file | Contents | Backed up by |
|---|---|---|
| `db-data` | PostgreSQL + TimescaleDB: every tenant's data, users, audit log, telemetry | `scripts/backup_db.sh` |
| `models` | Trained ML models and RL policies | Copy the volume, or re-train them (`ml-train` / `rl-train` services) |
| `redis-data` | Cache and rate-limit counters only | Not needed |
| `mqtt-data` | Broker persistence (in-flight messages) | Not needed |
| `caddy-data` | TLS certificates and ACME account | Optional; Caddy re-issues them |
| `deploy/.env.production`, `deploy/mosquitto/passwd` | Secrets | Keep in a password manager or secret store, **not** next to the database dumps |

## 2. Taking backups

```bash
COMPOSE="docker compose -p industrialtwin-prod -f docker-compose.yml -f deploy/docker-compose.prod.yml --env-file deploy/.env.production" \
  BACKUP_DIR=/var/backups/industrialtwin scripts/backup_db.sh
```

The script does the following:
- Writes `<db>-<UTC timestamp>.dump` (`pg_dump -Fc`, compressed), plus a `.sha256` checksum and
  a `.counts` file. The `.counts` file holds row counts of the main tables and the Alembic
  version at backup time.
- Verifies the dump by reading its table of contents (`pg_restore --list`).
- Writes the file with mode `600`, and writes it under a `.partial` name first, so a failed run
  never leaves a half-written dump that looks complete.
- Applies retention:
  - deletes dumps older than `BACKUP_RETENTION_DAYS` (default 14);
  - always keeps the newest `BACKUP_KEEP_MIN` (default 3);
  - only touches files it created itself.

`scripts/deploy.sh` takes a backup before every deploy.

**Schedule.** Run it daily from cron on the server, for example:

```cron
30 2 * * * cd /opt/industrialtwin && COMPOSE="docker compose -p industrialtwin-prod -f docker-compose.yml -f deploy/docker-compose.prod.yml --env-file deploy/.env.production" BACKUP_DIR=/var/backups/industrialtwin scripts/backup_db.sh >> /var/log/industrialtwin-backup.log 2>&1
```

**Off-site copies.** A backup on the same disk as the database does not survive losing that
server. Copy `BACKUP_DIR` to separate storage after each run (object storage, another server,
or a backup service), and encrypt it there. The dumps contain every tenant's data. Off-site
copying is not automated in this repository, because it depends on the hosting choice.

pg_dump prints warnings about circular foreign keys in TimescaleDB's own catalog. They are
expected and harmless.

## 3. Testing a restore

A backup is only trusted once it has been restored. Do this at least monthly, and after any
upgrade of PostgreSQL or TimescaleDB:

```bash
scripts/test_restore.sh                                   # take a fresh backup and test it
scripts/test_restore.sh /var/backups/industrialtwin/x.dump  # test an existing backup
```

The script:
1. restores the dump into a throwaway database, `itw_restore_check_<timestamp>`;
2. compares the Alembic version and the row counts with the `.counts` file;
3. drops the throwaway database.

The live database is only read.

**Result recorded for this milestone** (development database, 3 December 2026):
- dump of 41 MB;
- the Alembic version (`0011`) and all 11 tables matched;
- `machine_readings` held 717,249 rows when the counts were taken and 717,259 in the restored
  copy, because the simulator kept writing while the dump ran; the check allows for growth in
  that table;
- PASSED, in 7 seconds.

## 4. Recovering

1. **Restore into a new database.** This never replaces an existing one:

   ```bash
   COMPOSE="…as above…" scripts/restore_db.sh /var/backups/industrialtwin/industrialtwin-<ts>.dump industrialtwin_restored
   ```

   The script:
   - verifies the checksum;
   - refuses a database name that already exists;
   - runs TimescaleDB's `timescaledb_pre_restore()` / `post_restore()` around `pg_restore`;
   - runs `ANALYZE`.
2. **Check it.** Connect with `psql` and look at recent data, or point a staging API at it.
3. **Swap it in.** This is a manual step that changes production; do it deliberately.
   - Stop everything that writes: `docker compose … stop api simulator`.
   - Rename, keeping the old copy:
     ```sql
     ALTER DATABASE industrialtwin RENAME TO industrialtwin_old_<date>;
     ALTER DATABASE industrialtwin_restored RENAME TO industrialtwin;
     ```
   - Start again: `docker compose … up -d --wait`.

   Keep `industrialtwin_old_<date>` until you are sure. Drop it only by a separate, deliberate
   decision.

## 5. Rolling back a release

- **Code.** Deploy the previous commit: `scripts/deploy.sh` at the older SHA, or the deploy
  workflow's manual dispatch with that SHA. Images are built from source on the server.
- **Migrations.** Every migration (`0001`–`0011`) has a `downgrade()`. To step back one
  revision:

  ```bash
  docker compose … run --rm api-init alembic downgrade -1
  ```

  Then deploy the code that matches. The API refuses to become ready while the schema and the
  code disagree (`/readyz`), so a mismatch is visible rather than silent.
- **Downgrades can lose data.** Downgrading a migration that created tables or columns drops
  them, and everything written to them since the upgrade. Take a backup immediately before any
  downgrade. When data written since the release matters, prefer restoring the pre-deploy
  backup (section 4) over a downgrade. Migrations that have already been applied are never
  edited; a fix goes in a new migration.

## 6. Retention of operational data

- **Database dumps:** 14 days by default, and never fewer than 3 dumps (section 2).
- **Container logs:** about 100 MB per service, 5 rotated 20 MB files (`json-file` driver).
- **Telemetry and audit data** are kept in the database. Raw readings are stored at full
  resolution and minute aggregates are computed alongside them. Chunks older than 7 days are
  compressed by TimescaleDB (policies from migrations `0001`/`0002`). No automatic deletion of tenant
  data has been added in this milestone. If a retention policy is wanted (for example
  TimescaleDB `add_retention_policy` on raw readings), it is a product decision: it deletes
  customer data, so it needs explicit approval.
