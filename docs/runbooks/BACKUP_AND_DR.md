# Backup & Disaster-Recovery Runbook

**Status:** RC1 baseline (RC1-1.3 / #3613), full-backup decrypt and restore drill (RDB-3 / #7772),
streamed backups, per-scope retention and off-site pruning (RDB-4 / #7773)
· **Owner:** Platform / on-call · **Scope:** `apiome-db`

Apiome is the **source of truth** for an organization's schemas, contracts, and data. This
runbook is the operational backup, restore, and point-in-time-recovery (PITR) procedure that makes
that claim credible: scheduled encrypted backups, restore drills that can fail, and documented
RPO/RTO targets.

Every step uses a command that ships in the `apiome-db` CLI (`backup` command group), the
[`scheduled-backup.sh`](../../apiome-db/scripts/backup/scheduled-backup.sh) wrapper, or the
standard PostgreSQL client tools (`pg_restore`, `createdb`). Nothing here requires the REST API —
backups are privileged, direct-to-database operations. In the Docker Compose deployment, run the
CLI through the `backup` service:
`docker compose --profile ops run --rm --entrypoint node backup dist/cli.js backup <command>` (see
[`PRODUCTION_DEPLOY.md`](PRODUCTION_DEPLOY.md) §6).

---

## 1. Recovery objectives (RPO / RTO)

| Objective | Definition | RC1 target | How it is met |
|-----------|------------|-----------|---------------|
| **RPO** (Recovery Point Objective) | Maximum acceptable data loss, measured as the age of the newest recoverable change | **≤ 1 hour** | Hourly logical backups of the event log (`apiome.data_record`); the manifest's `recovery-point` (RPO marker) records the newest captured event |
| **RTO** (Recovery Time Objective) | Maximum acceptable time to restore service | **≤ 30 minutes** | Logical restore into a sandbox is seconds-to-minutes for typical tenants; a full `pg_restore` dominates RTO for whole-platform loss, and the full drill (§5) measures it |

Each backup's manifest stores its **RPO marker** (the timestamp of the newest event it captured;
the snapshot time for a full backup). The gap between consecutive backups bounds the achievable
RPO. A drill (§5) measures the **actual** RTO — from before it reads the backup to after it has
verified the restore — and grades it `pass` / `warn` / `fail` against these targets.

---

## 2. What is backed up

Two complementary backup kinds, both encrypted at rest (AES-256-GCM) and mirrored off-site:

1. **Logical, scoped backup** (`backup create --tenant <slug> [--project <slug>]`)
   - Exports the event/snapshot model for one tenant or project: `class_schema`, `data_record`
     (the event log), and `data_snapshot` (materialized current state).
   - This is the substrate for **PITR** — events can be replayed to any second within the window.
   - Format: a JSON dataset (`.json`, or `.json.enc` encrypted) plus a `*.manifest.json` sidecar
     with the row count of each of the three tables.

2. **Full database backup** (`backup create --full`)
   - A `pg_dump` of the **one** database the CLI connects to (custom format, `-Fc`): every schema,
     including `apiome` and `public.flyway_schema_history`. Since RDB-3 the archive keeps object
     owners and grants; a restore chooses whether to apply them.
   - The manifest records, from the **same snapshot** `pg_dump` read, the row count of every table
     in the archive (keyed `schema.table`) and a summary of the migration history (row count,
     newest version, digest). The full drill (§5) checks a restore against both.
   - Format: `full-<timestamp>.dump.enc` — the `pg_dump` archive inside apiome's AES-256-GCM
     envelope. `backup decrypt` (§4.3) turns it back into a file `pg_restore` reads.
   - `backup dump` takes the same kind of backup but names it after the day
     (`backup-YYYY-MM-DD.dump.enc`), one per calendar day: running it again the same day replaces
     the day's backup only after the new one has been written completely.

**Not in any backup:** cluster-wide objects — roles, role passwords, tablespaces — and other
databases on the same server. In the Docker Compose deployment there are two roles: the
`POSTGRES_USER` the Postgres container creates on first start, so a new container recreates it, and
`apiome_browse_ro`, the read-only role of Browse, which migration V510 creates (§4.3, step 3). On
a managed or shared server, keep the role definitions yourself, for example
`pg_dumpall --globals-only --no-role-passwords > globals.sql` after every role change, stored with
your infrastructure code.

Every backup writes an **artifact** + a plaintext **manifest** (scope, size, SHA-256, encryption
flag, RPO marker, row counts, and for full backups the migration history). The manifest carries no
secrets, so operators can audit the backup catalog without the encryption key.

**How a backup is written.** The backup is streamed, so its size is not limited by memory. The
`pg_dump` output passes through the cipher into `<artifact>.partial`; that file is flushed to disk
and renamed to its final name only after `pg_dump` has exited successfully. The manifest is written
next, and then both are copied off-site the same way (the off-site copy's SHA-256 is compared with
the original). Consequences you can rely on:

- A backup that failed part-way leaves no artifact and no manifest, and never changes an earlier
  backup. A `*.partial` file means a run was killed; the next run overwrites it, or delete it.
- A manifest always describes a complete artifact.
- If one manifest cannot be read (damaged by hand or by the storage), `list`, `restore`, `drill`
  and `prune` skip it with a `WARNING: skipping unreadable backup manifest …` line and carry on
  with the others. Its files are left alone; investigate, then remove them by hand.

Encrypted artifacts written since RDB-4 use a chunked format (1 MiB frames, each authenticated), so
decryption never releases unauthenticated data and a truncated artifact is detected. Artifacts
written earlier are still read by every command.

---

## 3. Scheduling & retention

### 3.1 Keys & storage (one-time setup)

```bash
# Generate the 32-byte data key ONCE and store it in your secrets manager, NOT next to backups.
openssl rand -hex 32 > /secure/apiome-backup.key
export APIOME_BACKUP_KEY="$(cat /secure/apiome-backup.key)"
export APIOME_BACKUP_DIR=/var/backups/apiome           # primary
export APIOME_BACKUP_OFFSITE_DIR=/mnt/offsite/apiome    # off-site mirror
```

> The encryption key is **the** recovery dependency. If it is lost, encrypted backups are
> unrecoverable. Store it in a managed secret store (and aligned with the BYOK/key-management
> workstream), separate from the backup artifacts.

### 3.2 Cron schedule (recommended baseline)

```cron
# Hourly tenant logical backup (low RPO for the data layer) + retention prune.
0 * * * *  APIOME_BACKUP_KEEP_DAYS=7  /opt/apiome/apiome-db/scripts/backup/scheduled-backup.sh tenant acme-corp >> /var/log/apiome-backup.log 2>&1

# Daily full pg_dump at 02:00 (whole-database DR), retained 30 days.
0 2 * * *  APIOME_BACKUP_KEEP_DAYS=30 /opt/apiome/apiome-db/scripts/backup/scheduled-backup.sh full        >> /var/log/apiome-backup.log 2>&1
```

`scheduled-backup.sh` **requires** `APIOME_BACKUP_KEY` and always passes
`--require-encryption`, so a scheduled job can never silently write plaintext off-site.

### 3.3 Retention policy

Retention has two independent guards that compose conservatively — a backup is pruned only when it
is **both** older than `keep-days` **and** not among the `keep-last` most recent copies:

| Guard | Env / flag | Default |
|-------|------------|---------|
| Age | `APIOME_BACKUP_KEEP_DAYS` / `--keep-days` | 30 |
| Count | `APIOME_BACKUP_KEEP_LAST` / `--keep-last` | 7 |

This guarantees a quiet system never prunes its only good copies just because they aged out.

```bash
apiome-db backup prune --keep-days 30 --keep-last 7
```

**Per kind and scope.** The guards are applied to each group of backups separately: the full
backups, each tenant's backups, and each project's backups. `keep-last 7` therefore keeps the 7
newest full backups **and** the 7 newest backups of each tenant and project. Hourly tenant backups
can no longer use up the count and push the daily full out.

**The last good full is never pruned.** Whenever a full backup is about to be deleted, `prune`
first finds the newest full backup whose artifact is present and matches its manifest's SHA-256,
and keeps it whatever the policy says. If the full job has been failing for longer than
`keep-days`, or its recent output is damaged, the last full that can still be restored stays. The
command reports it: `Kept <id> past the policy: it is the newest full backup that verifies.` Treat
that line as an alert — the full backup job needs attention.

**One directory, one policy.** `prune` applies the values it is given to every group in the
directory. The schedule in §3.2 runs the tenant job with 7 days and the full job with 30, so the
hourly run also prunes full backups older than 7 days down to the 7 newest. If you want full
backups kept for 30 days, give both jobs the same `APIOME_BACKUP_KEEP_DAYS`, or raise
`APIOME_BACKUP_KEEP_LAST`.

### 3.4 Off-site retention

The off-site mirror has its own policy and **no default**: it is pruned only when you set one.
Until then every off-site copy is kept, and `prune` says so
(`Off-site … not pruned: no off-site policy set`).

| Guard | Env (wrapper) / flag | Default |
|-------|----------------------|---------|
| Age | `APIOME_BACKUP_OFFSITE_KEEP_DAYS` / `--offsite-keep-days` | none |
| Count | `APIOME_BACKUP_OFFSITE_KEEP_LAST` / `--offsite-keep-last` | none |

```bash
# Keep 30 days locally and 90 days off-site.
apiome-db backup prune --keep-days 30 --keep-last 7 --offsite-keep-days 90 --offsite-keep-last 7
```

The off-site directory is `APIOME_BACKUP_OFFSITE_DIR` (or `--offsite <dir>`). The same rules apply
there: per kind and scope, and the newest full backup that verifies is always kept. With
`scheduled-backup.sh`, set the two variables in the job's environment (in Docker Compose, in
`.env`). Choose the off-site values before you set them: the first run deletes every off-site copy
the policy no longer covers.

---

## 4. Restore procedures

> **Golden rule:** always restore somewhere isolated first — a **sandbox** schema for a logical
> backup, a new **database** for a full one — and inspect before promoting over live data. The
> CLI never writes a restore into the live `apiome` schema.

### 4.1 Restore the latest state to a sandbox (logical backups)

1. **List** available backups and choose one:
   ```bash
   apiome-db backup list
   ```
2. **Restore** it into a sandbox schema:
   ```bash
   apiome-db backup restore <backup-id> --sandbox recovery_sandbox
   ```
3. **Inspect** the reconstructed records:
   ```sql
   SELECT record_id, data, last_sequence FROM recovery_sandbox.pitr_records;
   ```
4. **Promote** (manual, deliberate): once validated, copy the rows back into `apiome` under change
   control. Promotion over live data is intentionally a manual, audited step in RC1.

`backup restore` only takes logical backups. Given a full backup it stops and points to §4.3.

### 4.2 Point-in-time recovery (PITR)

Replay the event log to a specific instant — e.g. to recover state from just before an accidental
mass delete at `2026-06-23T09:30:00Z`:

```bash
apiome-db backup restore <backup-id> \
  --sandbox pitr_0929 \
  --as-of 2026-06-23T09:29:59Z
```

The fold applies every event up to and including `--as-of`, in per-record sequence order:
`created` sets the document, `updated` merges a delta, `deleted` removes the record from the live
set, and `restored` brings it back. Records deleted at the chosen point are excluded and reported
as `deleted at point`.

### 4.3 Full database restore (total loss)

1. **Choose** the newest full backup, and prove it restores before you rely on it:
   ```bash
   apiome-db backup list
   apiome-db backup drill --backup-id <full-backup-id>
   ```
   The drill (§5) restores it into a scratch database, checks it, and drops it. A `FAIL` means
   this backup cannot be trusted; drill the previous one.
2. **Decrypt** the artifact into a `pg_restore` archive:
   ```bash
   apiome-db backup decrypt <full-backup-id> --to /secure/restore/apiome.dump
   ```
   The command checks the artifact's SHA-256 against its manifest and that the key authenticates
   it before it writes anything, then streams the decrypted archive to a temp file (mode `0600`)
   that it renames to the `--to` path only once decryption has finished cleanly. It refuses to
   overwrite an existing file. Keep the plaintext archive on encrypted storage, and delete it once
   the restore is done.
3. **Recreate roles** the database needs (§2, *Not in any backup*), if this is a new server. The
   archive holds grants to `apiome_browse_ro`, and `pg_restore --exit-on-error` stops at the first
   one when the role is missing:
   ```sql
   CREATE ROLE apiome_browse_ro LOGIN;
   \password apiome_browse_ro
   ```
4. **Create an empty database and restore** into it:
   ```bash
   createdb apiome_restore
   pg_restore --exit-on-error --dbname=apiome_restore /secure/restore/apiome.dump
   ```
   To restore without the original owners and grants (a server without those roles), add
   `--no-owner --no-privileges`; the restoring role then owns everything. Browse's role then has no
   grants: run `psql -v ON_ERROR_STOP=1 -d apiome_restore -f` with
   `apiome-db/scripts/V510__browse_read_only_role_8096.sql`, and again with any later migration that
   grants to `apiome_browse_ro` (that script can be run any number of times).
5. **Confirm** the schema version — the restored `public.flyway_schema_history` must show every
   migration as applied:
   ```bash
   apiome-db migrate status --database-url postgresql://…/apiome_restore
   ```
6. **Switch over**: stop the app (`rest`, `mcp`, `caddy`), point `POSTGRES_DB` / the database URL at
   the restored database (or rename it to the live name), start the app, and take a new full backup.

The archive includes `public.flyway_schema_history`, so `migrate` recognizes the restored database.
If the history table is missing, `apiome-db migrate` refuses the database (exit code 2) instead of
rebuilding it from `V001`; restore the history table, or record the version the schema is at with
`apiome-db migrate --baseline <version>` (see *When `migrate` refuses a database with no history* on
the Operating Apiome docs page).

---

## 5. Disaster-recovery drill

A drill proves a backup is actually restorable and measures real RPO/RTO. It restores a backup into
something throwaway, compares the result with what the backup's **manifest** recorded when the
backup was taken, records the timings, and tears the restore down — the backup artifact and live
data are never modified.

```bash
# Full backup: pg_restore into a scratch database (the monthly proof for total loss).
apiome-db backup drill --full --rto-target-minutes 30 --rpo-target-minutes 60

# Logical backup (default: the newest tenant/project backup).
apiome-db backup drill --rto-target-minutes 30 --rpo-target-minutes 60

# A specific backup, of either kind.
apiome-db backup drill --backup-id <id>
```

What each drill checks:

| Backup | Restored into | Checks against the manifest |
|--------|---------------|-----------------------------|
| **Full** | A scratch database `dr_drill_<backup id>` (override with `--scratch-database <name>`), created on the same server, restored with `pg_restore --no-owner --no-privileges --exit-on-error`, then dropped | The migration history (`schema history`: row count, newest version and a digest of every row) and the row count of **every** table (`table counts`; each table that differs is listed) |
| **Logical** | A sandbox schema `dr_drill_<backup id>` (override with `--sandbox <schema>`), then dropped | The `class_schema`, `data_record` and `data_snapshot` row counts of the dataset read back, and that the sandbox holds every record the event fold produced |

Before anything is restored, the artifact's SHA-256 and the encryption key are checked, so a
corrupt artifact or a wrong key stops the drill with an error and nothing is created. The full
drill needs a role with `CREATEDB` (the Compose deployment's `POSTGRES_USER` has it); it only drops
a database it created, and refuses the name of the database it is connected to. If a drill is
killed, drop its `dr_drill_…` database by hand.

Output grades the drill, and lists each check as `ok` or `FAIL` (`--json` returns the same as
`checks`):

- **pass** — restored, every check agrees with the manifest, and within both targets.
- **warn** — restored and verified, but RPO or RTO exceeded its target (investigate cadence/sizing).
- **fail** — the restore failed, or a check disagrees with the manifest (exit code 1; page the
  owner). A full backup taken before RDB-3 recorded no table counts or history, so its drill
  fails: take a new full backup.

RTO is measured from before the drill reads the backup until verification ends, so it includes
decryption, the restore and the checks.

**Schedule:** CI runs a full and a logical drill every night
([`apiome-db-backup-drill.yml`](../../.github/workflows/apiome-db-backup-drill.yml)) against a
seeded database, and checks that a manifest altered by one row makes the drill fail. Run the full
drill against production backups **monthly**, and record each drill's result, measured RPO and
measured RTO in the DR log; these are exportable as recovery evidence for audits (SOC 2 CC9.1 /
availability).

---

## 6. Quick reference

| Action | Command |
|--------|---------|
| Create tenant backup (encrypted, off-site) | `apiome-db backup create --tenant <slug> --require-encryption` |
| Create full database backup | `apiome-db backup create --full --require-encryption` |
| List backups | `apiome-db backup list` |
| Restore latest to sandbox (logical) | `apiome-db backup restore <id> --sandbox <schema>` |
| PITR restore (logical) | `apiome-db backup restore <id> --sandbox <schema> --as-of <iso8601>` |
| Decrypt a backup for `pg_restore` | `apiome-db backup decrypt <id> --to <file>` |
| Restore a full backup | `createdb <db> && pg_restore --exit-on-error --dbname=<db> <file>` |
| Drill the newest full backup | `apiome-db backup drill --full --rto-target-minutes 30` |
| Drill the newest logical backup | `apiome-db backup drill --rto-target-minutes 30 --rpo-target-minutes 60` |
| Dated full backup, one per day | `apiome-db backup dump --require-encryption` |
| Enforce retention | `apiome-db backup prune --keep-days 30 --keep-last 7` |
| Enforce retention off-site too | `apiome-db backup prune --offsite-keep-days 90 --offsite-keep-last 7` |
| Scheduled job | `scripts/backup/scheduled-backup.sh full \| tenant <slug> \| project <tenant> <proj>` |

See [`apiome-db/README.md`](../../apiome-db/README.md#backups--disaster-recovery) for the
full command reference and configuration.
