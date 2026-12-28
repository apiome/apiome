# apiome-db

Database migrations **and** the `apiome-db` admin CLI for the Apiome platform.

- **Migrations** — [Flyway](https://documentation.red-gate.com/flyway)-style versioned SQL
  scripts in [`scripts/`](./scripts) (`V<version>__<description>.sql`) applied by
  `apiome-db migrate`, tracked in a Flyway-shaped `flyway_schema_history` table. See
  [Migrations](#migrations) below and the [`Dockerfile`](./Dockerfile).
- **Seed data** — idempotent dev fixtures in [`seed/dev/`](./seed/dev) loaded with
  `apiome-db seed` (development only).
- **Admin CLI** — a direct-to-database tool for privileged operations (users, tenants,
  membership, API keys), documented below.

## Migrations

Migrations follow Flyway conventions (a self-contained TypeScript engine — no Java required):

- **Naming** — `V<version>__<description>.sql`. The version is a zero-padded sequential number
  (`V001`, `V002`, … e.g. `V001__multitenant_init.sql`); scripts apply in version order. When
  adding a migration, use the next number after the highest existing one.
- **Tracking** — applied scripts are recorded in `flyway_schema_history` (in the `public`
  schema by default, so it survives `clean` dropping the app `apiome` schema) with a CRC32 `checksum`
  of each script's contents.
- **Validation** — on every run the recorded checksum of each applied script is compared with
  the file on disk; editing an already-applied migration is rejected (resolve with `repair`).
- **Baseline guard** — when the history records nothing but the `apiome` schema already holds
  tables (history table moved by `FLYWAY_DEFAULT_SCHEMA` / `FLYWAY_SCHEMA_HISTORY_TABLE`, or a
  restore without it), `migrate` refuses with exit code 2 instead of running every script from
  `V001`. `migrate --baseline <version>` records the scripts up to `<version>` as applied (type
  `BASELINE`) without running them, then runs the rest. No script may drop a schema or a database,
  or truncate a table, outside the allowlist in `test/migration-destructive-statements.test.ts`.
- **Transactions** — each migration runs in its own transaction (the history insert included),
  so a failure rolls back cleanly with no orphan row. Session settings a script makes (`SET
  search_path`, …) are reset with `RESET ALL` after it, so every script must set its own search
  path; a fresh install and an upgrade run each script the same way.
- **One migrator at a time** — `migrate` and `repair` take a session advisory lock
  (`pg_try_advisory_lock(hashtext('apiome-db:migrate'))`) before they read the history. A second
  migrator (another replica's init container, a manual run during a deploy) waits for the first,
  asking again every 250 ms, and then finds its scripts applied; `--lock-wait <seconds>` makes it give up (exit 1) instead of
  waiting without limit. The history table holds one successful row per version (unique index
  `flyway_schema_history_version_success_uidx`); if an earlier double run left two, `migrate`
  says so and `repair` keeps the first.
- **Lock timeout** — each script runs with `lock_timeout` 5 s (`--lock-timeout <seconds>`, 0 for
  no limit), so an `ALTER TABLE` stuck behind a long query gives up instead of stalling every
  query on that table behind it. The script is then rolled back and run again, up to 3 more times
  (`--lock-retries <n>`), waiting 2 s, 4 s, 6 s between tries.
- **Invalid indexes** — `migrate` (and `--dry-run`) refuses with exit code 1 while an index in the
  `apiome` schema is INVALID, which a failed `CREATE INDEX CONCURRENTLY` leaves behind: `CREATE INDEX
  IF NOT EXISTS` would keep it by name, and the script could then drop the index it replaces. The
  message prints the `REINDEX` or `DROP` that repairs each one. An index that a pending
  `-- apiome:no-transaction` script drops and rebuilds is let through.
- **Outside a transaction** — a script whose opening comments include the line
  `-- apiome:no-transaction` runs one statement at a time in autocommit, so it can use
  `CREATE INDEX CONCURRENTLY`. Its history row is written first with `success = false` and set
  to `true` at the end; a run that stops half-way leaves the script pending, and the next run
  starts it again from the top. A statement that hits the lock timeout also starts the script
  again from its first statement, not that statement alone. So every statement in it must be safe to run twice:
  `test/migration-no-transaction.test.ts` accepts `SET`, `DROP … IF EXISTS`, `CREATE … IF NOT
  EXISTS`, `REINDEX … CONCURRENTLY`, `ANALYZE` and the like, rejects `BEGIN` / `COMMIT`, and wants
  `DROP INDEX CONCURRENTLY IF EXISTS` before every `CREATE INDEX CONCURRENTLY IF NOT EXISTS` of the
  same index (an interrupted build leaves an INVALID index that `IF NOT EXISTS` would keep):

  ```sql
  -- Index versions by x without blocking writes (#1234).
  -- apiome:no-transaction
  SET search_path TO apiome, public;
  DROP INDEX CONCURRENTLY IF EXISTS apiome.idx_versions_x;
  CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_versions_x ON apiome.versions (x);
  ```
- **State the locks truthfully** — a script holds every lock it takes until it commits. `ADD
  CONSTRAINT … NOT VALID` followed by `VALIDATE CONSTRAINT` **in the same script** therefore still
  scans the table under the `ACCESS EXCLUSIVE` lock of the `ADD`: put the `VALIDATE` in a separate,
  later script. The headers of V407, V457 and V479 say that their one-script form takes no long
  lock. That is wrong; don't copy it. (They stay as released: a changed comment changes the
  checksum.) For the same reason, build indexes before you drop any, and put a backfill last.

```bash
apiome-db migrate                 # apply pending migrations
apiome-db migrate status          # list applied / pending
apiome-db migrate --dry-run       # show what would apply
apiome-db repair                  # realign checksums + drop failed rows
apiome-db clean                   # drop the apiome schema + history (guarded; see below)
apiome-db seed                    # load dev fixtures (development only)
```

`clean` is **destructive** and **disabled by default** (matching Flyway 10): it refuses unless
`FLYWAY_CLEAN_DISABLED=false` (or `--force`), refuses under `NODE_ENV=production`, and requires
`--yes`/a TTY confirmation. Flyway behaviour is tunable via env (see
[`.env.example`](./.env.example)): `FLYWAY_SCHEMA_HISTORY_TABLE`, `FLYWAY_DEFAULT_SCHEMA`,
`FLYWAY_CLEAN_DISABLED`, and `APIOME_DB_SEED_DIR`.

`clean` drops the history table first, then the schema's tables 20 at a time (one transaction
per batch), then the schema. A single `DROP SCHEMA … CASCADE` would lock over 11,000 objects in one
transaction, more than a default server's lock table holds ("out of shared memory"). An interrupted
`clean` leaves a populated schema with no history, which `migrate` refuses; run `clean` again to
finish.

### Migration headers

Start a new script from [`migration-template.sql`](./migration-template.sql). The comment block above
the first statement must give:

- the **ticket** (`#1234`);
- **`Lock impact:`** which tables are locked, in what mode and for how long, and whether any is
  scanned or rewritten;
- **`Rollback:`** (or `Rollback notes:`) the statements that undo the script and anything to roll
  back first, or why it cannot be undone.

`test/migration-header.test.ts` fails a script newer than `V511` that lacks one of them. Older
scripts are released and stay as they are: a changed comment changes the checksum. A script that
runs outside a transaction also needs the `apiome:no-transaction` line described above.

### Names of deleted rows

A row with `deleted_at` set keeps its name or slug until it is permanently deleted or renamed. A
workspace slug is unique in the database; every other name is unique in its workspace, or in its
parent. So a unique index must not say `WHERE deleted_at IS NULL`, and a check for a free name must
count deleted rows.

`test/soft-delete-unique-indexes.test.ts` fails a unique index that skips deleted rows, unless
`test/soft-delete-unique-index-allowlist.json` lists it with a reason: a link that has no name, for
example, or a name that clients register by themselves.

### Seed data (development only)

`apiome-db seed` applies the idempotent `*.sql` files in [`seed/dev/`](./seed/dev) (override
with `--dir` or `APIOME_DB_SEED_DIR`), creating a runnable local fixture:

| Fixture | Value |
|---------|-------|
| User | `ada@example.com` / password `apiome-dev` |
| Tenant | `acme-corp` (Ada is a member + administrator) |
| License | `Dev` (free tier) — a sample *catalog* row; the seeded tenant and users hold `Paid` |
| API key | prefix `sk_devseed00...` (raw key in [`seed/dev/005_api_key.sql`](./seed/dev/005_api_key.sql)) |
| Credential accounts | Better Auth `providerId='credential'` rows for the seed users, so the documented passwords sign in ([`seed/dev/008_credential_accounts.sql`](./seed/dev/008_credential_accounts.sql)) |
| Entitlements | `Paid` for both seed users and for `acme-corp` — the lowest catalog tier bundling the Authoring products, so a fresh stack reaches the commercial surfaces without manual SQL ([`seed/dev/009_entitlements.sql`](./seed/dev/009_entitlements.sql)) |
| Test-stack data | `globex`, where Ada is only a Viewer (Inventory API); in `acme-corp`, `orders-api` (1.0.0 and 1.1.0 published and public, 2.0.0 draft) and `legacy-billing` (RAML, a beta format) — what pull requests' *How to test* steps ask for ([`seed/dev/010_test_stack.sql`](./seed/dev/010_test_stack.sql), `scripts/test-stack.sh`) |

The seed installs **published credentials** (the passwords above, the API key with every scope),
so it is guarded against being aimed at a real database (#7774). It is not wired into the Docker
entrypoint, and in `docker-compose.yml` — the local dev stack, whose database is a throwaway
container — it runs as the one-shot `seed` service; `docker-compose.prod.yml` parks that service
behind the `dev-only` profile, so a production `up` skips it. The command:

- refuses under `NODE_ENV=production` without `--force`;
- **names its target and asks** (`Load dev seed data … into host:port/database? [y/N]`); without a
  terminal it refuses unless `--yes` is passed;
- **refuses a database that holds users other than the fixtures** (and the administrator the first
  migration creates), so a database exported by `DATABASE_URL` or `APIOME_DB_URL` for a real
  environment is turned away. If the database really is a scratch one, pass
  `--i-know-this-is-a-scratch-database`;
- does nothing to the database under `--dry-run`, which skips the checks.

### Scale profile and plan check (DBP-1.1)

`apiome-db seed --profile scale` builds a large, deterministic benchmark database on a **scratch**
database (migrate it first). It asks first (`--yes` without a terminal) and **refuses a database
that has any tenant other than `scale-…` or the one the first migration creates**, unless
`--i-know-this-is-a-scratch-database` is passed; its bulk `UPDATE` and public-catalog refresh only
touch the projects of its own `scale-…` tenants. It builds: 200 tenants, 20,000 projects (5,000 in the skewed tenant
`scale-large`), 200,000 versions, 1,000,000 classes (20,000 in one version), 3,100,000 class
properties, 600,000 paths, 1,200,000 operations, MCP endpoints, versions and capability items,
usage rows and audit rows, then fills Home's per-revision count rollup (`version_content_counts`,
V423), the publish counts Browse cards read (`versions.operation_count` / `schema_count`, V424)
the derived facts of every MCP endpoint version (V425) and the public-catalog summary Browse reads
(`browse_public_projects`, V431) the way a busy deployment has them. `--scale-factor <n>` multiplies every count. Each table is filled by one
`INSERT … SELECT generate_series(…)` statement ([`src/seed-scale.ts`](./src/seed-scale.ts)); ids are
`md5('apiome-scale:<kind>:<n>')::uuid`, so a run is reproducible, and a re-run skips every step whose
last row exists. The bulk revision-content steps insert with `session_replication_role = replica`
(no user triggers) when the role may set it; seeded users cannot sign in. About two minutes at
factor 1 on a laptop.

`apiome-db plan-check` runs every query in [`plan-check/hot-queries.json`](./plan-check/hot-queries.json)
with `EXPLAIN (ANALYZE, BUFFERS)` in a rolled-back transaction and fails when a plan sequentially
scans a table above `rowThreshold` estimated rows or exceeds its `budgetMs`. Parameters written
`scale:<kind>:<n>` resolve to seeded ids. A query the audit found slow carries `known` (the ticket that
fixes it) and is reported without failing; remove `known` in the fixing PR. A query can also carry
`settings` — session settings its application's pool applies, such as `{ "jit": "off" }` for
apiome-browse — and `allowSeqScan`, a list of `{ relation, reason }` for sequential scans that are by
design (a scan that stops at a `LIMIT`, a catalog-wide count that runs once per cache interval).
An allowed scan is reported with its reason and is not a violation; the time budget still applies.
[`plan-check/broken-query.json`](./plan-check/broken-query.json) is a deliberately broken query that
the check must fail. Both run nightly in `.github/workflows/apiome-db-scale.yml`.

### Resumable backfills (DBP-1.17)

A migration is one transaction, so a large backfill inside it would hold its locks until the last
row and start over if interrupted. A backfill that can be large is instead a SQL function that does
one bounded batch, added by its migration, and `apiome-db` calls it in a loop, each call its own
transaction ([`src/backfill.ts`](./src/backfill.ts)):

- `apiome-db migrate` runs every backfill after applying the migrations — on every run, so one that
  was interrupted is finished by the next. With nothing pending it costs one index probe.
- `apiome-db backfill <name>` runs one on demand; `--verify` checks it and exits `1` on a mismatch.

Readers must stay correct while a backfill is pending: they recompute a value that is not stored yet.

| Backfill | Migration | What it fills |
| --- | --- | --- |
| `mcp-version-facts` | `V425` | Per-kind counts, safety flags, widest tool and change count of each `mcp_endpoint_versions` row recorded before the columns existed. `mcp_endpoint_versions` is write-once; its guard lets through only this update. |

### Tests

`yarn workspace apiome-db test` runs the whole suite. Tests that need a database are skipped unless
`APIOME_DB_SCHEMA_TEST_URL` names one migrated to the current head; they run inside transactions
that are rolled back. `test/database-lifecycle.test.ts` instead creates its own scratch databases
on that server (the role needs CREATEDB) and runs the CLI for real: `migrate` twice, `seed` twice,
a corrupted checksum then `repair`, `backup create --full` → `backup decrypt` → `pg_restore`, and
`clean`. It needs `pg_dump` and `pg_restore` on PATH.

```bash
createdb apiome_t && node dist/cli.js migrate --database-url postgresql://localhost/apiome_t
APIOME_DB_SCHEMA_TEST_URL=postgresql://localhost/apiome_t yarn workspace apiome-db test
dropdb apiome_t
```

CI's `schema` job (`.github/workflows/apiome-db.yml`) runs the whole suite that way with
`APIOME_DB_SCHEMA_TESTS_REQUIRED=1`, so a missing or unmigrated database fails the job
(`test/schema-test-database-guard.test.ts`) instead of every database test being skipped. The `cli`
job runs the suite without a database.

Prefer catalog assertions on the migrated database (`pg_get_constraintdef`, `pg_get_indexdef`,
`pg_get_functiondef`) over assertions on a script's text: text assertions fail when a script is
reformatted and pass when it has a runtime error. Convert them as you touch the scripts they cover.

## Admin CLI

### Security model

The CLI talks **directly to PostgreSQL** and deliberately **bypasses the REST API**. This is
intentional: provisioning users, tenants, and API keys is privileged, break-glass work that
should not be exposed over an HTTP service. Consequences:

- It requires **database credentials** and network access to Postgres. There is no app-level
  authentication — whoever can run it with valid DB creds has full control over these tables.
- Secrets (passwords, API keys) are **generated/printed once** and stored only as bcrypt
  hashes, exactly matching what `apiome-ui` writes and `apiome-rest` validates:
  - API key = `sk_` + 32 random bytes hex; stored `key_prefix = key[:12] + "..."`,
    `key_hash = bcrypt(key, 10)`. The REST service looks up by prefix and verifies with
    `bcrypt.checkpw(rawKey, key_hash)`.
  - Passwords = `bcrypt(password, 10)`.
- Treat it like `psql`: run it from a trusted operator host, prefer `--password-stdin` /
  `--random-password` over passing secrets as visible CLI args.
- Every command that changes a user, a tenant, a membership or an API key writes a row to
  `apiome.access_audit` in the same transaction (see [Audit trail](#audit-trail)).

### Build / run

```bash
yarn workspace apiome-db build      # compile to dist/
yarn workspace apiome-db dev -- <args>   # run from TS without building (tsx)
node apiome-db/dist/cli.js <args>   # run the built CLI
# or, once linked on PATH: apiome-db <args>
```

### Connecting to the database

Resolution order (first match wins):

1. `--database-url <url>` flag
2. `APIOME_DB_URL` env
3. `DATABASE_URL` env
4. Individual flags `--host/--port/--user/--password/--database`
5. `POSTGRES_HOST/PORT/USER/PASSWORD/DB` env (the same vars used by `docker-compose.yml`),
   defaulting to `localhost:5432/apiome` as user `postgres`.

```bash
export APIOME_DB_URL="postgresql://postgres:pw@localhost:5432/apiome"
apiome-db ping
```

Global flags: `--json` (machine-readable output), `-y, --yes` (skip confirmation prompts;
required for destructive operations when there is no TTY).

### Commands

```
apiome-db ping                         Verify the database connection
apiome-db interactive                  Interactive session (alias: repl; also what `apiome-db`
                                       with no command starts)

migrate [--dry-run] [--scripts-dir <path>] [--baseline <version>]
        [--lock-wait <seconds>] [--lock-timeout <seconds>] [--lock-retries <n>]
                                            Apply pending Flyway migrations (V*__*.sql); --baseline
                                            records scripts up to <version> without running them
                                            (only when the history is empty and the schema is not).
                                            Waits for another migrate (--lock-wait bounds it); each
                                            script gets lock_timeout 5 s and 3 retries by default
migrate status [--scripts-dir <path>]       List applied / pending migrations
repair [--scripts-dir <path>]               Realign flyway_schema_history checksums; drop failed and
                                            duplicate successful rows
clean [--force]                             Drop the apiome schema + history (destructive; guarded)
seed [--dir <path>] [--dry-run] [--force] [--yes] [--i-know-this-is-a-scratch-database]
                                            Load dev seed data (development only; asks first)
seed --profile scale [--scale-factor <n>] [--yes] [--i-know-this-is-a-scratch-database]
                                            Build the scale benchmark database (scratch databases only)
plan-check [--queries <file>] [--row-threshold <n>] [--runs <n>] [--only <names>] [--markdown <file>]
                                            EXPLAIN ANALYZE the hot queries; fail on large seq scans / slow plans
backfill mcp-version-facts [--batch <n>] [--verify]
                                            Derive the stored facts of MCP endpoint versions that have none
                                            (V425); --verify compares stored facts with recomputed ones

users create   --name --email (--password | --password-stdin | --random-password)
                                            [--unverified] [--disabled]
users list     [--all]
users set-password <email|id> (--password | --password-stdin | --random-password)
users delete   <email|id> [--hard]             --hard: only an account nothing refers to

tenants create      --name [--slug] [--description] [--disabled] [--sample-creator <email|id>]
tenants list        [--all]
tenants delete      <slug|id> [--hard [--confirm-slug <slug>]]
                                            --hard: purge one that is already soft-deleted
tenants add-user    <slug|id> <email|id> [--admin]
tenants remove-user <slug|id> <email|id> [--admin-only]
tenants members     <slug|id>
tenants provision-sample <slug|id> <email|id>
                                            Add the sample project, owned by the user (idempotent)

api-keys create  --tenant <slug|id> --name <name> [--description]
                 [--expires-days N] [--created-by <email|id>] [--scopes <a,b,…>]
                                            Without --scopes the key has full access (*)
api-keys list    --tenant <slug|id> [--all]
api-keys revoke  <id|prefix> [--hard]
                                            (apikeys is an alias of api-keys)
```

Soft-delete is the default for `delete`/`revoke` (`deleted_at` set, row disabled); `--hard`
removes the row. References accept either a UUID id or the natural key (user email, tenant
slug, API-key prefix).

`users delete` without `--hard` calls `apiome.soft_delete_user(uuid)` (V516), as the admin console
does. It ends the user's sessions and releases their email address, phone number, linked sign-ins and
unused confirmation links, so the person can sign up again; that makes a new account, and the deleted
one cannot be restored. It also removes the user's tenant memberships, roles and license. It refuses,
and changes nothing, when the user is the only administrator of a tenant that is not deleted: run
`tenants add-user <tenant> <user> --admin` for someone else first, or delete the tenant. To block someone
and keep their account, disable it in the admin console.

`users delete --hard` removes the row, and only when nothing refers to the account: no project, version,
audit row or other record names it, and it administers no tenant. Otherwise it lists the tables that
refer to it and deletes nothing.

`api-keys create --scopes` takes a comma-separated list: `*` (full access, the default),
`diff:read`, `lint:read`, `usage:ingest`, `registry:read`, `registry:write`, `pact:read`,
`pact:publish`, `pact:verify`, `contracts:check`, `contracts:read`, `contracts:write`,
`agreements:read` and `agreements:write`.

In an interactive session, type a command without the `apiome-db` prefix; `help` lists them and
`exit` leaves. With input piped in, each line runs as one command.

`tenants delete --hard` purges a tenant now instead of when its restore window ends. It is permanent and
works only on a tenant that is already soft-deleted. It first lists how many rows each table would
lose, then asks you to type the tenant's slug. `--yes` does not confirm it; without a terminal, pass
`--confirm-slug <slug>`. Run it without either to see the list and delete nothing. A tenant with its own
document bucket is only marked: apiome-rest deletes its files first, then its rows.

#### How deleting works

| What | Delete | Permanent delete |
|------|--------|------------------|
| Tenant | `tenants.deleted_at`; can be restored for `APIOME_TENANT_PURGE_GRACE_DAYS` (30) | `apiome.purge_tenant(uuid, integer)` (V514), by apiome-rest's daily job or `tenants delete --hard` |
| User | `apiome.soft_delete_user(uuid)` (V516); the row stays, its identities are released and its memberships removed; cannot be restored; refused for a live tenant's only administrator | Only an account nothing refers to: `users delete --hard` |
| Project | `projects.deleted_at` | apiome-rest and apiome-ui, in a fixed order; refused while an audit row refers to it |

`purge_tenant` deletes a bounded number of rows a call; commit and call it until it returns true. It reads
the foreign keys to find the tenant's tables and to put every table before the ones it references, so
it covers a new table by itself. Keys that do not cascade (`classes` → `versions`, `projects` → `users`
and others) are kept on purpose: they stop a stray `DELETE`. When you add a table:

- **It holds a tenant's data.** Give it a foreign key that leads to `tenants`. A table with a `tenant_id`
  that the purge does not reach fails `test/purge-tenant.test.ts`, unless it is listed there with the
  reason it outlives the tenant.
- **It names a user as evidence** (who approved, who signed). Use `ON DELETE SET NULL` and keep the
  person's name or email address in a `…_label` column. Use `ON DELETE CASCADE` only for the account's own
  rows, such as sessions and preferences.

#### Audit trail

The row is written in the transaction that makes the change, so a change that cannot be recorded is
not made, and a command that changes nothing records nothing. `actor_id` is NULL (the CLI signs in to
the database, not as a person), `actor_label` is `apiome-db CLI` and `source` is `cli`. Rows join the
tenant's hash chain, so administrators see them in **Access audit**.

| Action | Written by | Chain |
|--------|------------|-------|
| `cli.user.created`, `cli.user.password_reset`, `cli.user.deleted` | `users create`, `set-password`, `delete` | none (`tenant_id` NULL) |
| `cli.tenant.created`, `cli.tenant.sample_provisioned` | `tenants create`, `provision-sample` | the tenant's |
| `cli.tenant.deleted` | `tenants delete` | the tenant's; with `--hard`, none, with the row counts in `detail`. The daily job's purges are in `apiome.tenant_purges` only |
| `cli.member.added`, `cli.member.admin_granted` | `tenants add-user` | the tenant's |
| `cli.member.removed`, `cli.member.admin_revoked` | `tenants remove-user` | the tenant's |
| `cli.api_key.created`, `cli.api_key.revoked` | `api-keys create`, `revoke` | the tenant's |

`detail` holds ids, scopes and flags, never a password or a key. To read the rows without a tenant:

```sql
SELECT created_at, action, target, detail FROM apiome.access_audit
 WHERE tenant_id IS NULL AND action LIKE 'cli.%' ORDER BY created_at DESC;
```

## Backups & disaster recovery

Scheduled, encrypted full backups of the database, and a data-record export / replay, exposed
through the `backup` command group. The full operational procedure — RPO/RTO targets, scheduling,
restore steps, and the monthly DR drill — is in
[`docs/runbooks/BACKUP_AND_DR.md`](../docs/runbooks/BACKUP_AND_DR.md).

`backup create` writes one of two things, both AES-256-GCM encrypted at rest and mirrored off-site:

- **Full database backup** (`--full`) — a `pg_dump` (custom format) of the connected database. This
  is the backup to rely on. Roles and other cluster-wide objects are not included (see the runbook).
- **Data-record export** (`--tenant`/`--project`) — three tables as a JSON dataset: `class_schema`,
  `data_record` and `data_snapshot`. **It is not a backup of the workspace**: projects, versions,
  members, API keys, pacts and contracts are not in it. The three tables are read in one read-only
  `REPEATABLE READ` transaction, so they agree with each other, and through a cursor, so the export's
  size is not limited by memory. `backup restore` replays its events into one table,
  `<sandbox>.replayed_records`.

**Point-in-time recovery of the database** is not something this CLI does. It takes `pg_basebackup`
with WAL archiving, or your managed service's PITR: the runbook has the set-up, the check that the
archive has no gap (§3.5) and the recovery (§4.4).

Each backup writes the (encrypted) artifact plus a plaintext `*.manifest.json` sidecar recording
scope, size, SHA-256 integrity, encryption status, recovery-point marker, and row counts. A full
backup's manifest records every table's row count and the migration history from the same
snapshot `pg_dump` read, so a drill can check a restore against them.

Backups are written as a stream, so their size is not limited by memory: `pg_dump` output goes
through the cipher straight to `<artifact>.partial`, is flushed to disk and renamed into place only
after `pg_dump` exited successfully, and the manifest is written after that (also through a temp
file). A failed run leaves no artifact and no manifest, and never touches an earlier backup.
Encrypted artifacts use a chunked format (1 MiB frames, each authenticated); artifacts written by
versions before 0.322.0 are still read.

```
backup dump   [--out <dir>] [--offsite <dir>] [--encrypt-key-file <path>]
              [--require-encryption]        Take today's dated full backup (backup-YYYY-MM-DD);
                                            a same-day re-run replaces it only on success
backup create [--tenant <slug|id>] [--project <slug|id>] [--full]
              [--out <dir>] [--offsite <dir>] [--encrypt-key-file <path>]
              [--require-encryption]        Back up the database (pg_dump), or with --tenant export
                                            its data records
backup list   [--out <dir>]                 List backups from manifest sidecars (an unreadable
                                            manifest is skipped with a warning)
backup restore <id> --sandbox <schema>
              [--as-of <iso8601>] [--out <dir>] [--encrypt-key-file <path>]
                                            Replay a data-record export into an isolated sandbox
                                            schema (up to --as-of: events whose transaction started
                                            by then); never touches the live apiome schema
backup decrypt <id> --to <file> [--out <dir>] [--encrypt-key-file <path>]
                                            Verify SHA-256 + key, then stream the plaintext to a
                                            new file (mode 0600); a full backup becomes an
                                            archive for pg_restore
backup prune  [--keep-days N] [--keep-last N] [--out <dir>]
              [--offsite <dir>] [--offsite-keep-days N] [--offsite-keep-last N]
                                            Delete backups that have aged out of retention, per
                                            kind and scope; the newest full backup that verifies
                                            is always kept. The off-site directory is pruned
                                            only when an --offsite-keep-* option is given
backup keys                                 List the encryption keys the database's rows need, and
                                            whether the current settings hold them. Prints key
                                            versions, never a key; exits 1 when one is missing or
                                            does not open its rows
backup drill  [--backup-id <id>] [--full] [--sandbox <schema>]
              [--scratch-database <name>] [--as-of <iso8601>]
              [--rto-target-minutes N] [--rpo-target-minutes N]
                                            Restore to a scratch database (full, via pg_restore)
                                            or a throwaway sandbox schema (data records), verify
                                            against the manifest, check the encryption keys as
                                            `backup keys` does (full), measure RPO/RTO, then tear
                                            it down (pass/warn/fail)
```

Configuration is via env (or flags): `APIOME_BACKUP_DIR`, `APIOME_BACKUP_OFFSITE_DIR`,
`APIOME_BACKUP_KEY` (32-byte AES-256 key as hex/base64), and — read by the scheduled wrapper and
passed to `backup prune` as flags — `APIOME_BACKUP_KEEP_DAYS`, `APIOME_BACKUP_KEEP_LAST`,
`APIOME_BACKUP_OFFSITE_KEEP_DAYS`, `APIOME_BACKUP_OFFSITE_KEEP_LAST` (see
[`.env.example`](./.env.example)). The encryption key is the key recovery dependency — store it in
a secrets manager, **separate from the artifacts**.

`backup keys` and `backup drill --full` also read the settings that encrypt values inside the
database (`BETTER_AUTH_SECRET`, `AUTH_CONFIG_ENC_KEY`, the `APIOME_*_ENCRYPTION_KEYS`). Give the
command the same values as the services. What each one protects:
[`BACKUP_AND_DR.md` §3.6](../docs/runbooks/BACKUP_AND_DR.md).

### Examples

```bash
# One-time: generate and export the data key (store it in a secrets manager).
openssl rand -hex 32 > /secure/apiome-backup.key
export APIOME_BACKUP_KEY="$(cat /secure/apiome-backup.key)"
export APIOME_BACKUP_DIR=/var/backups/apiome
export APIOME_BACKUP_OFFSITE_DIR=/mnt/offsite/apiome

# Create an encrypted, off-site-mirrored backup of the database.
apiome-db backup create --full --require-encryption
apiome-db backup list

# Export a tenant's data records, and replay them up to an instant into a sandbox.
apiome-db backup create --tenant acme-corp --require-encryption
apiome-db backup restore tenant-acme-corp-20260623T094730Z \
  --sandbox recovery --as-of 2026-06-23T09:29:59Z
#   SELECT * FROM recovery.replayed_records;

# Prove restorability and measure RPO/RTO.
apiome-db backup drill --rto-target-minutes 30 --rpo-target-minutes 60
apiome-db backup drill --full --rto-target-minutes 30

# Total loss: decrypt the newest full backup and pg_restore it into a new database.
apiome-db backup decrypt full-20260623T020000Z --to /secure/restore/apiome.dump
createdb apiome_restore
pg_restore --exit-on-error --dbname=apiome_restore /secure/restore/apiome.dump
```

Scheduling uses [`scripts/backup/scheduled-backup.sh`](./scripts/backup/scheduled-backup.sh)
(`full` | `tenant <slug>` | `project <tenant> <proj>`), which always encrypts and then prunes per
the retention policy — see the runbook for cron examples.

### One dated backup per day (`backup dump`)

`backup dump` takes a full backup through the same path as `backup create --full` and names it
after the local calendar day, so a simple daily job keeps exactly one backup per day:

- `backup-YYYY-MM-DD.dump.enc` — the compressed custom-format `pg_dump` archive, encrypted (plain
  `.dump` when no key is configured; pass `--require-encryption` to refuse that).
- `backup-YYYY-MM-DD.manifest.json` — its manifest (SHA-256, size, row counts, migration history).

```bash
export APIOME_BACKUP_DIR=/var/backups/apiome
export APIOME_BACKUP_KEY="$(cat /secure/apiome-backup.key)"

apiome-db backup dump --require-encryption      # backup-2026-06-23.dump.enc + manifest
apiome-db backup drill --backup-id backup-2026-06-23   # prove it restores
```

Running it again on the same day replaces that day's backup, but only after the new dump has been
written completely. If the re-run fails (for example `pg_dump` loses its connection), the earlier
backup of the day is left exactly as it was.

The result is an ordinary full backup: `backup list` shows it, `backup drill` and `backup decrypt`
work on it, `backup prune` retains it with the other full backups, and it is mirrored off-site.
Restore it as in the runbook (decrypt, `createdb`, `pg_restore`).

**Files from before 0.322.0.** `backup dump` used to write plain SQL (`backup-YYYY-MM-DD.sql`) and,
on later days, a unified diff from the previous day (`backup-YYYY-MM-DD.sql.patch`). Those files
are no longer written and are never deleted or pruned by the CLI. To restore one of those days,
start from the most recent `.sql` on or before it and apply each later `.patch` in date order with
the standard `patch` tool, then remove the files once you no longer need them:

```bash
cp backup-2026-06-22.sql restored.sql           # latest full ≤ target day
patch restored.sql backup-2026-06-23.sql.patch  # apply each later day's diff, in order
psql -d apiome_restore -f restored.sql          # load into a fresh database
```

### Docker

The image runs the compiled CLI. By default it applies migrations:

```bash
docker run --rm \
  -e POSTGRES_HOST=db -e POSTGRES_USER=postgres -e POSTGRES_PASSWORD=secret \
  -e POSTGRES_DB=apiome \
  apiome-db:latest

# Other subcommands
docker run --rm -e POSTGRES_HOST=db ... apiome-db:latest migrate status
docker run --rm -e POSTGRES_HOST=db ... apiome-db:latest ping
```

### Examples

```bash
# Apply pending migrations
apiome-db migrate
apiome-db migrate status
apiome-db migrate --dry-run

# Create a user with a generated password (printed once)
apiome-db users create --name "Ada Lovelace" --email ada@example.com --random-password

# Create a tenant (slug derived from the name if omitted) and make Ada an admin
apiome-db tenants create --name "Acme Corp"
apiome-db tenants add-user acme-corp ada@example.com --admin

# Mint an API key for the tenant (the key is shown exactly once)
apiome-db api-keys create --tenant acme-corp --name ci-key --expires-days 90

# Pipe a password instead of putting it in shell history
printf '%s' "$NEW_PW" | apiome-db users set-password ada@example.com --password-stdin

# Revoke a key non-interactively
apiome-db --yes api-keys revoke sk_265e18808...
```

### Notes

- All core tables are addressed in the `apiome` schema (`apiome.users`, `apiome.tenants`, `apiome.api_keys`,
  …), matching `apiome-rest`.
- `api-keys create` writes `created_by_user_id` when the column exists and transparently falls
  back for older databases (same behavior as the REST service).
- `users create` and `users set-password` write the password to the Better Auth credential row
  (`apiome.account`, `providerId = 'credential'`) that sign-in reads, as well as to
  `users.password`. `users create` also gives the user the Free plan (`user_entitlements`), and
  `users set-password` ends every session the user holds. Each runs in one transaction.
- `tenants create --sample-creator <user>` makes the user a member and an administrator of the new
  tenant, then provisions the sample project they own, in one transaction.

### Type registry (extends `apiome.primitives`)

The JSON Schema type registry is **not** a separate database. It lives in this same
`apiome-db` database, in the `apiome` schema, by **extending the existing `apiome.primitives`
table in place**. Primitives are tenant-scoped (each row's `tenant_id`) **and** system-wide
(`is_system` / `is_public`), so a tenant's own types and the shared `std/*` types compose across
the tenant's projects with ordinary same-database foreign keys.

Migration `V111__consolidate_the_type_registry_into_objec.sql` adds these registry
columns to `apiome.primitives` (no new tables, no separate schema):

| Column | Role |
|--------|------|
| `namespace` | Namespace path, e.g. `std/v0/types` (system-wide) or `tenant/<slug>/types` (tenant-owned) |
| `base_uri` | Import-source base URL the relative `$ref` values resolve against (Epic 3) |
| `schema_id` | The JSON Schema `$id` (namespace base + name) |
| `draft` | JSON Schema dialect/draft, default `2020-12` |
| `source` | Provenance: `human` or `imported` (`primitives_source_ck` check) |
| `refs` | JSONB array of `$ref` edges: `[{relative_ref, resolved_target, status ∈ {resolved, unresolved, circular}}]` |

The same migration drops the obsolete `otr` schema if an earlier build created it (the separate
`apiome-types-db` design was reversed — see #3446). Tenant vs system scope reuses the
existing `tenant_id` / `is_system` columns; the `std/v0` core system primitives are seeded in
#3449; `$ref` resolution (`relative_ref` → `resolved_target`) is implemented in Epic 3.
