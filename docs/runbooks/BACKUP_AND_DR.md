# Backup & Disaster-Recovery Runbook

**Status:** RC1 baseline (RC1-1.3 / #3613), full-backup decrypt and restore drill (RDB-3 / #7772),
streamed backups, per-scope retention and off-site pruning (RDB-4 / #7773), data-record export told
apart from database recovery (RDB-11 / #7780), encryption keys and stored documents (REL-19 / #8109)
· **Owner:** Platform / on-call · **Scope:** `apiome-db`

Apiome is the **source of truth** for an organization's schemas, contracts, and data. This
runbook is the operational backup, restore, and point-in-time-recovery (PITR) procedure that makes
that claim credible: scheduled encrypted backups, restore drills that can fail, and documented
RPO/RTO targets.

**Two mechanisms recover the database**, and you want both:

| Mechanism | Recovers | Loses at most |
|-----------|----------|---------------|
| **Full backup** (`backup create --full`, §3.2, §4.3) | The whole database as it was when the backup was taken | Everything since the last full backup |
| **WAL archiving with base backups**, or a managed service's PITR (§3.5, §4.4) | The whole database at any instant you choose | The last few minutes |

A **data-record export** (`backup create --tenant`) is neither: it holds three tables (§2).

**A database backup is not enough by itself.** Two more things must survive the loss of the server, and
no backup contains them: the **encryption keys** in `.env` (§3.6), and the **stored documents** when
they are kept outside the database (§3.7).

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
| **RPO** (Recovery Point Objective) | Maximum acceptable data loss, measured as the age of the newest recoverable change | **≤ 1 hour** | WAL archiving or the managed service's PITR (§3.5). With full backups alone the RPO is the time between them: 24 hours with the daily job of §3.2 |
| **RTO** (Recovery Time Objective) | Maximum acceptable time to restore service | **≤ 30 minutes** | A full `pg_restore` dominates it; the full drill (§5) measures it |

Each backup's manifest stores its **RPO marker** (the snapshot time for a full backup; for a
data-record export, the time of the newest event in it). The gap between consecutive full backups
bounds the RPO they can give. A drill (§5) measures the **actual** RTO — from before it reads the backup to after it has
verified the restore — and grades it `pass` / `warn` / `fail` against these targets.

---

## 2. What is backed up

`backup create` writes one of two things, both encrypted at rest (AES-256-GCM) and mirrored off-site:

1. **Data-record export** (`backup create --tenant <slug> [--project <slug>]`)
   - Exports three tables for one tenant or project: `class_schema`, `data_record` (the event log)
     and `data_snapshot` (each record's current state), from one consistent snapshot, streamed.
   - **It is not a backup of the workspace.** Projects, versions, classes, paths, members, API keys,
     pacts and contracts are not in it. Only a full backup has them.
   - `backup restore` replays the event log into one table, `replayed_records` (§4.1, §4.2). The
     exported class schemas and snapshots are there to read, not restored.
   - Nothing in Apiome writes data records since the Data API was removed, so on most installations
     the export holds class schemas only. Take it only if you have rows in `apiome.data_record`.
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

**Not in any backup:** the encryption keys (§3.6); stored documents kept in a bucket or a directory
(§3.7); and cluster-wide objects — roles, role passwords, tablespaces — and other
databases on the same server. In the Docker Compose deployment there are six roles: the
`POSTGRES_USER` the Postgres container creates on first start, so a new container recreates it;
`apiome_browse_ro`, the read-only role of Browse, which migration V510 creates; `apiome_mcp` and
`apiome_mock`, the roles of those services, which migration V517 creates (§4.3, step 3);
`apiome_metrics`, the role of the metrics collector, which migration V523 creates; and
`apiome_product_use`, which the worker takes on to count product use, and migration V525 creates. On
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
> workstream), separate from the backup artifacts. It opens the backup file only: the values inside the
> database are sealed with other keys, which you must save too (§3.6).

### 3.2 Cron schedule (recommended baseline)

```cron
# Daily full pg_dump at 02:00 (whole-database DR), retained 30 days.
0 2 * * *  APIOME_BACKUP_KEEP_DAYS=30 /opt/apiome/apiome-db/scripts/backup/scheduled-backup.sh full        >> /var/log/apiome-backup.log 2>&1
```

One full backup a day means up to a day of lost work. For less, turn on WAL archiving (§3.5), or run
the full job more often.

If you keep data records (§2), `scheduled-backup.sh tenant <slug>` exports them on a schedule. It
does not replace the full job.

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
backups, each tenant's exports, and each project's exports. `keep-last 7` therefore keeps the 7
newest full backups **and** the 7 newest exports of each tenant and project. Frequent exports
cannot use up the count and push the daily full out.

**The last good full is never pruned.** Whenever a full backup is about to be deleted, `prune`
first finds the newest full backup whose artifact is present and matches its manifest's SHA-256,
and keeps it whatever the policy says. If the full job has been failing for longer than
`keep-days`, or its recent output is damaged, the last full that can still be restored stays. The
command reports it: `Kept <id> past the policy: it is the newest full backup that verifies.` Treat
that line as an alert — the full backup job needs attention.

**One directory, one policy.** `prune` applies the values it is given to every group in the
directory. If you also schedule data-record exports with a shorter `APIOME_BACKUP_KEEP_DAYS`, that
job prunes the full backups by its own value too, down to the 7 newest. Give both jobs the same
`APIOME_BACKUP_KEEP_DAYS`, or raise `APIOME_BACKUP_KEEP_LAST`.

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

### 3.5 Point-in-time recovery: base backups and WAL archiving

PostgreSQL writes every change to its write-ahead log (WAL). A **base backup** (a copy of the data
directory) plus every WAL file written since can be replayed to any instant. `apiome-db` does not do
this for you; PostgreSQL or your database provider does.

**Managed PostgreSQL** (RDS, Cloud SQL, …): turn on the provider's automated backups with
point-in-time recovery, set the retention, and skip to the continuity check it offers (for example
the *latest restorable time*, which must stay within minutes of now).

**Your own server.** The Docker Compose deployment does not turn this on.

1. **Archive the WAL.** Set these on the server and restart it. `/mnt/wal-archive` must be storage
   outside the database host, writable by the server's user:
   ```ini
   wal_level = replica
   archive_mode = on
   archive_command = 'test ! -f /mnt/wal-archive/%f && cp %p /mnt/wal-archive/%f'
   archive_timeout = 300        # archive at least every 5 minutes, so a quiet system loses no more
   ```
2. **Take a base backup** every day or week (the replay starts from it, so an old one makes a
   recovery slow), as a role with `REPLICATION`, and check it:
   ```bash
   pg_basebackup --pgdata=/mnt/base-backups/2026-12-24 --checkpoint=fast --wal-method=stream
   pg_verifybackup /mnt/base-backups/2026-12-24
   ```
3. **Keep** each base backup and every WAL file since the oldest one you keep. Both are
   **unencrypted** copies of the whole database: put them on encrypted storage that only the
   database's operators can read.

**Continuity check (daily).** One missing WAL file ends every recovery at that file, and nothing
fails until you need it. Check two things:

- The server is still archiving. `last_archived_time` must be recent, and `last_failed_time` empty or
  older than it:
  ```sql
  SELECT last_archived_wal, last_archived_time, failed_count, last_failed_wal, last_failed_time
    FROM pg_stat_archiver;
  ```
- The archive has no gap from the base backup to that `last_archived_wal`. The first file is named in
  the base backup's `backup_label`:
  ```bash
  grep 'START WAL LOCATION' /mnt/base-backups/2026-12-24/backup_label
  # START WAL LOCATION: 0/F000028 (file 00000001000000000000000F)
  pg_waldump --quiet --path=/mnt/wal-archive 00000001000000000000000F 000000010000000000000011
  ```
  No output and exit code 0 mean the chain is whole. `could not find file "…"` names the missing
  one: take a new base backup at once, because no older one can be recovered past the gap.

Practise the recovery (§4.4) as often as the full drill (§5). `backup drill` does not cover it.

### 3.6 The keys a restore needs

Apiome encrypts credentials before it writes them to the database. A backup holds the encrypted
values; the keys are only in the services' settings (`.env`). Restore a backup without them and
everything looks normal, but every value in this table is lost for good.

**Save each of these in a secrets manager, away from the backups**, when you first set it and each time
you change it. Whoever has a backup and its keys can read every credential in it.

| Setting | Encrypts | Without it |
|---------|----------|------------|
| `APIOME_BACKUP_KEY` | The backup files | No encrypted backup can be opened |
| `BETTER_AUTH_SECRET` (and `BETTER_AUTH_SECRETS`, if set) | Two-factor secrets and recovery codes. Also signs sessions | Users with two-factor sign-in cannot sign in until it is reset for them; everybody signs in again |
| `AUTH_CONFIG_ENC_KEY` (and `AUTH_CONFIG_ENC_ACTIVE_KEY_ID`, if set) | Client secrets of sign-in providers and single sign-on, and SAML private keys | Those sign-in methods fail until each secret is entered again |
| `APIOME_LINKED_ACCOUNT_TOKEN_ENCRYPTION_KEYS` | Tokens of linked accounts (GitHub, GitLab, …). Also hashes the values that identify API consumers | Every user links their accounts again; consumer bindings are made again |
| `APIOME_MCP_CREDENTIAL_ENCRYPTION_KEYS` | Credentials of MCP servers, catalog connectors and refreshes, export storage and delivery, Slate Git connections; pact secrets, webhook secrets and migration sync | Each one is entered again |
| `APIOME_UPSTREAM_CREDENTIAL_ENCRYPTION_KEYS` | Credentials that agent toolsets present to your APIs | Each one is entered again; agent calls fail until then |
| `APIOME_SDK_REGISTRY_CREDENTIAL_ENCRYPTION_KEYS` | npm and PyPI publish tokens | Each one is entered again |
| `APIOME_SLATE_CDN_CREDENTIAL_ENCRYPTION_KEYS` | CDN purge credentials | Each one is entered again |
| `APIOME_BROKER_CREDENTIAL_ENCRYPTION_KEYS` | Kafka credentials of mock broker bindings | Each one is entered again |
| `APIOME_WEBHOOK_SIGNING_SECRET_ENCRYPTION_KEY` | Signing secrets of push and repository webhooks | Webhooks are not signed or accepted until each secret is replaced on both sides |

Three more settings encrypt nothing, but a new value breaks something that already exists. Save them too,
if you set them:

| Setting | With a new value |
|---------|------------------|
| `APIOME_SLATE_DOMAIN_VERIFICATION_SECRET` | The DNS records that prove customers own their domains no longer match |
| `APIOME_LINT_ATTESTATION_SIGNING_SECRET` | Signatures on earlier attestations cannot be checked |
| `APIOME_MOCK_BUNDLE_SIGNING_SECRET` | Signatures on earlier mock bundles cannot be checked |

The other secrets in `.env` (database passwords, service tokens, OAuth client secrets) can be replaced
with new ones after a loss. API keys and passwords are stored as hashes and need no key.

**Keep old key versions.** A `…_KEYS` setting maps versions to keys, and each row names the version that
sealed it. Rotating adds a version; it does not re-encrypt every row, and older backups always need the
older ones. Keep a version until no backup that uses it is left.

**Check what the database needs.** `backup keys` lists each key version the rows were sealed with, how
many values need it, and whether the current settings hold it. It opens a few of the rows with each key,
so a different key under the same version is found too. It prints versions, never a key:

```bash
docker compose --profile ops run --rm --entrypoint node backup dist/cli.js backup keys
```

| Status | Meaning |
|--------|---------|
| `held` | The key opens the rows |
| `missing from the settings` | No key of that version is set. Put it back from the secrets manager |
| `a different key is set…` | There is a key of that version, but not the one that sealed the rows |
| `not readable: …` | The setting is malformed |

It exits with code 1 unless every key is held. The full drill (§5) makes the same check on the restored
rows. Outside Docker Compose, run both with the services' settings in the environment: a setting the
command cannot see is reported as missing.

This shows that the **running** settings are right, not that you saved them. Once a quarter, run the
drill with the values taken from the secrets manager instead of `.env`.

### 3.7 Stored documents

Uploaded originals, frozen schemas, rendered documents and large exports are in the **document store**.
`APIOME_DOCUMENT_STORE` says where that is, and so what covers it:

| Value | Documents are in | Backed up by |
|-------|------------------|--------------|
| `db` (default) | The database | Every full backup. Nothing more to do |
| `s3` | Your bucket | **Nothing in Apiome.** Set it up as below |
| `filesystem` | The directory `APIOME_DOCUMENT_STORE_PATH` | **Nothing in Apiome.** Set it up as below |

After a move from `db` to a bucket, documents can be in both places. A workspace that keeps its documents
in a bucket of its own backs that bucket up itself.

A restored database with no documents still lists them, but opening an original or a frozen version
fails. Rendered documents are made again when needed.

**A bucket.** Do both:

1. Turn on **versioning**, and expire old versions only after more days than your oldest full backup is
   kept (30 by default, or the off-site value of §3.4). Apiome deletes a document when no version uses
   it any more, and a backup from before that still needs it:
   ```bash
   aws s3api put-bucket-versioning --bucket acme-apiome-documents \
     --versioning-configuration Status=Enabled
   ```
   Not every S3-compatible service has versioning. Without it, rely on the copy below.
2. **Copy** it to another account or provider, after each full backup. Leave out `--delete`, so that the
   copy keeps what Apiome has deleted since:
   ```bash
   aws s3 sync s3://acme-apiome-documents/apiome s3://acme-apiome-documents-copy/apiome
   ```
   `apiome` is `APIOME_DOCUMENT_STORE_PREFIX`. Stored documents never change, so each run copies only new
   ones.

If the bucket is encrypted with your own KMS key (`APIOME_DOCUMENT_STORE_KMS_KEY_ID`), that key is needed to
read it: never delete it while the bucket or a copy that uses it exists.

**A directory.** Copy it to another host after each full backup, also without deleting:

```bash
rsync -a /var/lib/apiome/documents/ backup-host:/backups/apiome-documents/
```

The drill (§5) does not read the bucket or the directory. After a restore, check them as in §4.3, step 6.

---

## 4. Restore procedures

> **Golden rule:** always restore somewhere isolated first — a **sandbox** schema for a
> data-record export, a new **database** for a full backup — and inspect before promoting over live data. The
> CLI never writes a restore into the live `apiome` schema.

### 4.1 Replay a data-record export into a sandbox

This brings back data records only (§2). To recover anything else, use §4.3 or §4.4.

1. **List** available backups and choose one:
   ```bash
   apiome-db backup list
   ```
2. **Replay** it into a sandbox schema:
   ```bash
   apiome-db backup restore <backup-id> --sandbox recovery_sandbox
   ```
3. **Inspect** the reconstructed records:
   ```sql
   SELECT record_id, data, last_sequence FROM recovery_sandbox.replayed_records;
   ```
4. **Promote** (manual, deliberate): once validated, copy the rows back into `apiome` under change
   control. Promotion over live data is intentionally a manual, audited step in RC1.

`backup restore` only takes data-record exports. Given a full backup it stops and points to §4.3. It
reads the export into memory, so one of more than about 500 MB is refused: export its projects one
at a time (`--project`).

### 4.2 Replay data records up to an instant

This is not recovery of the database (§4.4). It replays the exported event log to a specific
instant, e.g. to see the data records from just before an accidental mass delete at `2026-06-23T09:30:00Z`:

```bash
apiome-db backup restore <backup-id> \
  --sandbox replay_0929 \
  --as-of 2026-06-23T09:29:59Z
```

The fold applies every event up to and including `--as-of`, in per-record sequence order:
`created` sets the document, `updated` merges a delta, `deleted` removes the record from the live
set, and `restored` brings it back. Records deleted at the chosen point are excluded and reported
as `deleted at point`.

An event's time is when the transaction that wrote it **started**, not when it committed. Events of a
transaction that was still open at `--as-of` are therefore replayed too. If a long import ran around
the instant you chose, compare with a replay from before it started.

### 4.3 Full database restore (total loss)

1. **Choose** the newest full backup, and prove it restores before you rely on it:
   ```bash
   apiome-db backup list
   apiome-db backup drill --backup-id <full-backup-id>
   ```
   The drill (§5) restores it into a scratch database, checks it, and drops it. On a new server, first
   put the encryption keys from the secrets manager into `.env` (§3.6). A `FAIL` on an `encryption key` line
   means a key is missing or is not the right one: the backup is good, find the key. Any other `FAIL`
   means this backup cannot be trusted; drill the previous one.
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
   archive holds grants to four roles, and `pg_restore --exit-on-error` stops at the first one
   whose role is missing. Give each the password its service has:
   ```sql
   CREATE ROLE apiome_browse_ro LOGIN;
   \password apiome_browse_ro
   CREATE ROLE apiome_mcp LOGIN;
   \password apiome_mcp
   ALTER ROLE apiome_mcp SET statement_timeout = '30s';
   CREATE ROLE apiome_mock LOGIN;
   \password apiome_mock
   ALTER ROLE apiome_mock SET statement_timeout = '30s';
   -- No sign-in and no password: the worker takes it on. Grant it to the role of the worker's DATABASE_URL.
   CREATE ROLE apiome_product_use NOLOGIN;
   GRANT apiome_product_use TO CURRENT_USER;
   ```
   The archive grants nothing to `apiome_metrics`, so it can wait until the restore is done: run
   `apiome-db/scripts/V523__metrics_role_8175.sql`, then give it its password (`PRODUCTION_DEPLOY.md` §4.10).
4. **Create an empty database and restore** into it:
   ```bash
   createdb apiome_restore
   pg_restore --exit-on-error --dbname=apiome_restore /secure/restore/apiome.dump
   ```
   To restore without the original owners and grants (a server without those roles), add
   `--no-owner --no-privileges`; the restoring role then owns everything. The four
   roles then have no grants: run `psql -v ON_ERROR_STOP=1 -d apiome_restore -f` with
   `apiome-db/scripts/V510__browse_read_only_role_8096.sql`,
   `apiome-db/scripts/V517__mcp_and_mock_database_roles_8107.sql` and
   `apiome-db/scripts/V525__product_use_role_8189.sql`, and then with any later migration
   that grants to one of the roles: today that is `apiome-db/scripts/V526__workspace_activity_day_8199.sql`
   (the scripts can be run any number of times).
5. **Confirm** the schema version — the restored `public.flyway_schema_history` must show every
   migration as applied:
   ```bash
   apiome-db migrate status --database-url postgresql://…/apiome_restore
   ```
6. **Check the keys and the documents.** The settings must hold every key (§3.6):
   ```bash
   apiome-db backup keys --database-url postgresql://…/apiome_restore
   ```
   With documents in a bucket or a directory (§3.7), bring those back too if they were lost (for a bucket,
   the same `aws s3 sync` with the two addresses swapped). Then read every one, with `POSTGRES_DB` /
   the database URL already pointing at the restored database:
   ```bash
   docker compose run --rm --no-deps -v ./apiome-rest/scripts:/app/scripts:ro rest \
     python scripts/document_lifecycle.py --integrity-only --all
   ```
   It prints a report and exits with code 1 when a document is missing or changed.
7. **Switch over**: stop the app (`rest`, `mcp`, `caddy`), point `POSTGRES_DB` / the database URL at
   the restored database (or rename it to the live name), start the app, and take a new full backup.

The archive includes `public.flyway_schema_history`, so `migrate` recognizes the restored database.
If the history table is missing, `apiome-db migrate` refuses the database (exit code 2) instead of
rebuilding it from `V001`; restore the history table, or record the version the schema is at with
`apiome-db migrate --baseline <version>` (see *When `migrate` refuses a database with no history* on
the Operating Apiome docs page).

### 4.4 Point-in-time recovery of the database

Needs the base backups and WAL archive of §3.5. On a managed service, use its *restore to point in
time*, which makes a new instance, and go on from step 4.

1. **Choose the instant**, just before the damage, and the newest base backup from before it.
2. **Prepare a new data directory** on a server of the same PostgreSQL major version. Never use the
   live one:
   ```bash
   cp -R /mnt/base-backups/2026-12-24 /var/lib/postgresql/recovered
   chmod 700 /var/lib/postgresql/recovered
   touch /var/lib/postgresql/recovered/recovery.signal
   ```
   Add to its `postgresql.auto.conf`:
   ```ini
   restore_command = 'cp /mnt/wal-archive/%f %p'
   recovery_target_time = '2026-12-24 09:29:59+00'
   recovery_target_action = 'promote'
   archive_mode = off            # so it does not write into the live server's archive
   ```
3. **Start it on another port** and read its log. `recovery stopping before commit of transaction …`
   means it reached the instant. `recovery ended before configured recovery target was reached` means
   the archive does not go that far: look for a gap (§3.5), or choose an earlier instant.
   ```bash
   pg_ctl -D /var/lib/postgresql/recovered -o "-p 5433" -l recovered.log start
   ```
4. **Check it**: `apiome-db migrate status --database-url postgresql://…:5433/apiome`, and the data you
   came for.
5. **Check the keys and the documents** as in §4.3, step 6.
6. **Switch over** as in §4.3, step 7. Then turn archiving on again with a **new, empty** archive
   directory, and take a new base backup and a new full backup.

---

## 5. Disaster-recovery drill

A drill proves a backup is actually restorable and measures real RPO/RTO. It restores a backup into
something throwaway, compares the result with what the backup's **manifest** recorded when the
backup was taken, records the timings, and tears the restore down — the backup artifact and live
data are never modified.

```bash
# Full backup: pg_restore into a scratch database (the monthly proof for total loss).
apiome-db backup drill --full --rto-target-minutes 30 --rpo-target-minutes 60

# Data-record export (default: the newest tenant/project export).
apiome-db backup drill --rto-target-minutes 30 --rpo-target-minutes 60

# A specific backup, of either kind.
apiome-db backup drill --backup-id <id>
```

What each drill checks:

| Backup | Restored into | Checks against the manifest |
|--------|---------------|-----------------------------|
| **Full** | A scratch database `dr_drill_<backup id>` (override with `--scratch-database <name>`), created on the same server, restored with `pg_restore --no-owner --no-privileges --exit-on-error`, then dropped | The migration history (`schema history`: row count, newest version and a digest of every row) and the row count of **every** table (`table counts`; each table that differs is listed). Also that the current settings hold every encryption key the restored rows need (`encryption keys`; each key that is missing or wrong is listed by setting and version, §3.6) |
| **Data-record export** | A sandbox schema `dr_drill_<backup id>` (override with `--sandbox <schema>`), then dropped | The `class_schema`, `data_record` and `data_snapshot` row counts of the dataset read back, and that the sandbox holds every record the event fold produced |

Before anything is restored, the artifact's SHA-256 and the encryption key are checked, so a
corrupt artifact or a wrong key stops the drill with an error and nothing is created. The full
drill needs a role with `CREATEDB` (the Compose deployment's `POSTGRES_USER` has it); it only drops
a database it created, and refuses the name of the database it is connected to. If a drill is
killed, drop its `dr_drill_…` database by hand.

Output grades the drill, and lists each check as `ok` or `FAIL` (`--json` returns the same as
`checks`):

- **pass** — restored, every check agrees with the manifest, and within both targets.
- **warn** — restored and verified, but RPO or RTO exceeded its target (investigate cadence/sizing).
- **fail** — the restore failed, a check disagrees with the manifest, or an encryption key is missing
  or wrong (exit code 1; page the owner). A full backup taken before RDB-3 recorded no table counts or history, so its drill
  fails: take a new full backup.

RTO is measured from before the drill reads the backup until verification ends, so it includes
decryption, the restore and the checks.

**Schedule:** CI runs a full and a data-record drill every night
([`apiome-db-backup-drill.yml`](../../.github/workflows/apiome-db-backup-drill.yml)) against a
seeded database, and checks that a manifest altered by one row makes the drill fail. Run the full
drill against production backups **monthly**, and record each drill's result, measured RPO and
measured RTO in the DR log; these are exportable as recovery evidence for audits (SOC 2 CC9.1 /
availability).

### 5.1 What the monitor shows of the backups

The monitor site's Operations page (`/monitor`, **Safety net**) draws the last 30 nights of backups with the
missed ones marked, and says when a restore was last practised. How to read it:
[Read the Operations dashboard](../../apiome-docs/docs/admin/operations-dashboard.mdx#safety-net). Look there
first when you wonder whether last night's backup ran.

It reads the backup directory (`APIOME_BACKUP_DIR`, which apiome-rest must be able to read) and shows, for
the last 30 days (also `GET /v1/ops/backups/history?days=N`, platform administrator):

- **Each backup:** time, size and **duration**. The duration is written into the manifest as `durationSeconds` by
  backups taken from this release on; an older manifest has none and shows a dash.
- **Missed nights.** A night is a UTC calendar day. It is missed when it is over, it comes after the first backup in the
  directory, and no **full** backup was taken on it. A data-record export does not count. So a backup that was
  skipped shows as missed the next day, not the same day.
- **The last practised restore.** Every `backup drill` (pass or fail) writes `<backup id>.drill.json` next to the
  manifest: the time, the backup and the result. The newest record is shown. Do not delete these files; they are
  not pruned with the backups.

---

## 6. Quick reference

| Action | Command |
|--------|---------|
| Create full database backup | `apiome-db backup create --full --require-encryption` |
| Check that WAL archiving is whole | §3.5, *Continuity check* |
| Recover the database to an instant | §4.4 |
| Export a tenant's data records | `apiome-db backup create --tenant <slug> --require-encryption` |
| List backups | `apiome-db backup list` |
| Replay a data-record export into a sandbox | `apiome-db backup restore <id> --sandbox <schema>` |
| Replay it up to an instant | `apiome-db backup restore <id> --sandbox <schema> --as-of <iso8601>` |
| Check that the settings hold the database's encryption keys | `apiome-db backup keys` |
| Back up stored documents | §3.7 |
| Decrypt a backup for `pg_restore` | `apiome-db backup decrypt <id> --to <file>` |
| Restore a full backup | `createdb <db> && pg_restore --exit-on-error --dbname=<db> <file>` |
| Drill the newest full backup | `apiome-db backup drill --full --rto-target-minutes 30` |
| Drill the newest data-record export | `apiome-db backup drill --rto-target-minutes 30 --rpo-target-minutes 60` |
| Dated full backup, one per day | `apiome-db backup dump --require-encryption` |
| Enforce retention | `apiome-db backup prune --keep-days 30 --keep-last 7` |
| Enforce retention off-site too | `apiome-db backup prune --offsite-keep-days 90 --offsite-keep-last 7` |
| Scheduled job | `scripts/backup/scheduled-backup.sh full \| tenant <slug> \| project <tenant> <proj>` |

See [`apiome-db/README.md`](../../apiome-db/README.md#backups--disaster-recovery) for the
full command reference and configuration.
