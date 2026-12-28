#!/usr/bin/env node
/**
 * apiome-db — direct-to-database admin CLI.
 *
 * Performs privileged operations (create users/tenants, assign membership, mint API keys)
 * straight against PostgreSQL, deliberately bypassing the REST API. It requires database
 * credentials and is intended for operators / break-glass use only.
 */

import { homedir } from "node:os";
import { join } from "node:path";

import { Command, CommanderError } from "commander";

import { runInteractiveRepl } from "./lib/interactive/repl.js";
import * as apikeys from "./commands/apikeys.js";
import * as backfill from "./commands/backfill.js";
import * as backup from "./commands/backup.js";
import * as migrate from "./commands/migrate.js";
import * as planCheck from "./commands/plan-check.js";
import * as tenants from "./commands/tenants.js";
import * as users from "./commands/users.js";
import { type ConnectionOptions, describeConnection, withClient } from "./db.js";
import { CliError } from "./errors.js";
import { note, printRecord, type OutputMode } from "./output.js";
import { generatePassword } from "./secrets.js";
import { readLineFromStdin, slugify } from "./util.js";

type GlobalOpts = ConnectionOptions & { json?: boolean; yes?: boolean };

function connectionOf(opts: GlobalOpts): ConnectionOptions {
  return {
    databaseUrl: opts.databaseUrl,
    host: opts.host,
    port: opts.port,
    user: opts.user,
    password: opts.password,
    database: opts.database,
  };
}

function modeOf(opts: GlobalOpts): OutputMode {
  return { json: Boolean(opts.json) };
}

type PasswordOpts = { password?: string; passwordStdin?: boolean; randomPassword?: boolean };

async function resolvePassword(opts: PasswordOpts): Promise<users.PasswordInput> {
  const provided = [
    opts.password !== undefined,
    Boolean(opts.passwordStdin),
    Boolean(opts.randomPassword),
  ].filter(Boolean).length;
  if (provided > 1) {
    throw new CliError("Use only one of --password, --password-stdin, or --random-password.");
  }
  if (opts.randomPassword) {
    return { plaintext: generatePassword(), generated: true };
  }
  if (opts.passwordStdin) {
    const line = (await readLineFromStdin()).trim();
    if (line === "") throw new CliError("No password received on stdin.");
    return { plaintext: line, generated: false };
  }
  if (opts.password !== undefined && opts.password !== "") {
    return { plaintext: opts.password, generated: false };
  }
  throw new CliError("A password is required.", {
    hint: "Pass --password <pw>, --password-stdin, or --random-password.",
  });
}

function parseCount(value: string | undefined, label: string): number | undefined {
  if (value === undefined) return undefined;
  const n = Number(value);
  if (!Number.isInteger(n) || n < 0) {
    throw new CliError(`${label} must be a non-negative integer (got "${value}").`);
  }
  return n;
}

/**
 * Parse a duration option given in seconds (decimals allowed).
 *
 * @param value - The option's text, or undefined when it was not given.
 * @param label - The option name, for the error.
 * @returns The seconds, or undefined when not given.
 * @throws CliError (exit 2) for anything but a non-negative number.
 */
function parseSeconds(value: string | undefined, label: string): number | undefined {
  if (value === undefined) return undefined;
  const n = Number(value);
  if (value.trim() === "" || !Number.isFinite(n) || n < 0) {
    throw new CliError(`${label} must be a non-negative number of seconds (got "${value}").`, { exitCode: 2 });
  }
  return n;
}

function parseExpiresDays(value: string | undefined): number | undefined {
  if (value === undefined) return undefined;
  const n = Number(value);
  if (!Number.isInteger(n) || n <= 0) {
    throw new CliError(`--expires-days must be a positive integer (got "${value}").`);
  }
  return n;
}

function buildProgram(interactive: boolean): Command {
  const program = new Command();

  // In the REPL each command line builds a fresh program (so option state never
  // leaks between lines); surface parse/help/version as thrown errors for the
  // caller to handle instead of letting Commander call process.exit().
  if (interactive) program.exitOverride();

program
  .name("apiome-db")
  .description("Direct-to-database admin CLI for Apiome (bypasses REST; needs DB credentials).")
  .version("0.1.0")
  .showHelpAfterError();

// Connection + output globals (each also reads env: APIOME_DB_URL/DATABASE_URL or POSTGRES_*).
program
  .option("--database-url <url>", "Postgres connection string (env: APIOME_DB_URL / DATABASE_URL)")
  .option("--host <host>", "DB host (env: POSTGRES_HOST; default localhost)")
  .option("--port <port>", "DB port (env: POSTGRES_PORT; default 5432)")
  .option("--user <user>", "DB user (env: POSTGRES_USER; default postgres)")
  .option("--password <password>", "DB password (env: POSTGRES_PASSWORD)")
  .option("--database <database>", "DB name (env: POSTGRES_DB; default apiome)")
  .option("--json", "Emit JSON instead of tables", false)
  .option("-y, --yes", "Skip confirmation prompts (required for destructive ops without a TTY)", false);

program
  .command("ping")
  .description("Verify the database connection")
  .action(async (_opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), async (client) => {
      await client.query("SELECT 1");
      printRecord(modeOf(g), { status: "ok", target: describeConnection(connectionOf(g)) });
    });
  });

const migrateCmd = program
  .command("migrate")
  .description("Apply pending Flyway migrations (V*__*.sql) from scripts/ (flyway_schema_history)")
  .option("--scripts-dir <path>", "Directory containing V*__*.sql migrations (default: package scripts/)")
  .option("--dry-run", "Print pending scripts without applying them", false)
  .option(
    "--baseline <version>",
    "History is missing but the schema is populated: record scripts up to <version> as applied without running them",
  )
  .option(
    "--lock-wait <seconds>",
    "Give up when another migrate still holds the migration lock after <seconds> (default: wait until it finishes)",
  )
  .option(
    "--lock-timeout <seconds>",
    "lock_timeout for each script: give up waiting for a table lock after <seconds> (default 5; 0 = no limit)",
  )
  .option("--lock-retries <n>", "Run a script again up to <n> times after it hit --lock-timeout (default 3)")
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    const migrateOpts = {
      scriptsDir: opts.scriptsDir,
      dryRun: Boolean(opts.dryRun),
      baseline: opts.baseline,
      lockWaitSeconds: parseSeconds(opts.lockWait, "--lock-wait"),
      lockTimeoutSeconds: parseSeconds(opts.lockTimeout, "--lock-timeout"),
      lockRetries: parseCount(opts.lockRetries, "--lock-retries"),
    };
    await withClient(connectionOf(g), (client) =>
      migrate.runMigrateApply(client, migrateOpts, modeOf(g)),
    );
  });

migrateCmd
  .command("status")
  .description("List applied and pending migration scripts")
  .option("--scripts-dir <path>", "Directory containing V*__*.sql migrations (default: package scripts/)")
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      migrate.runMigrateStatus(
        client,
        { scriptsDir: opts.scriptsDir },
        modeOf(g),
      ),
    );
  });

program
  .command("repair")
  .description("Realign flyway_schema_history checksums to the current files and drop failed rows")
  .option("--scripts-dir <path>", "Directory containing V*__*.sql migrations (default: package scripts/)")
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      migrate.runRepair(client, { scriptsDir: opts.scriptsDir }, modeOf(g)),
    );
  });

program
  .command("clean")
  .description("Drop the apiome schema and migration history (destructive; disabled by default)")
  .option("--force", "Override FLYWAY_CLEAN_DISABLED / NODE_ENV=production guards", false)
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      migrate.runClean(client, { yes: Boolean(g.yes), force: Boolean(opts.force) }, modeOf(g)),
    );
  });

program
  .command("seed")
  .description("Load dev seed data (sample user/tenant/license/API key), or the scale benchmark database; asks first, and refuses databases that hold other data")
  .option("--profile <name>", "dev (sample fixtures) or scale (large benchmark database)", "dev")
  .option("--scale-factor <n>", "scale profile: multiply every row count (1 = 20k projects, 1M classes)")
  .option("--dir <path>", "Seed directory of *.sql files (default: package seed/dev/)")
  .option("--dry-run", "List seed files (or scale steps) without applying them", false)
  .option("--force", "Allow seeding even when NODE_ENV=production", false)
  .option(
    "--i-know-this-is-a-scratch-database",
    "Seed even though the database holds data that is not seed data (dev: other users; scale: other tenants)",
    false,
  )
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      migrate.runSeed(
        client,
        {
          seedDir: opts.dir,
          dryRun: Boolean(opts.dryRun),
          force: Boolean(opts.force),
          profile: opts.profile,
          scaleFactor: opts.scaleFactor === undefined ? undefined : Number(opts.scaleFactor),
          yes: Boolean(g.yes),
          scratchDatabase: Boolean(opts.iKnowThisIsAScratchDatabase),
        },
        modeOf(g),
      ),
    );
  });

program
  .command("plan-check")
  .description("EXPLAIN ANALYZE the hot queries on the scale database; fail on large seq scans or slow plans")
  .option("--queries <file>", "Query list JSON (default: package plan-check/hot-queries.json)")
  .option("--row-threshold <n>", "Fail a sequential scan of a table above this many estimated rows")
  .option("--runs <n>", "Executions per query; the fastest counts", "2")
  .option("--only <names>", "Comma-separated query names to run")
  .option("--markdown <file>", "Append the Markdown report to this file (e.g. $GITHUB_STEP_SUMMARY)")
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      planCheck.runPlanCheckCommand(
        client,
        {
          queries: opts.queries,
          rowThreshold: opts.rowThreshold === undefined ? undefined : Number(opts.rowThreshold),
          runs: Number(opts.runs),
          only: opts.only ? String(opts.only).split(",").map((s: string) => s.trim()).filter(Boolean) : undefined,
          markdown: opts.markdown,
        },
        modeOf(g),
      ),
    );
  });

// ───────────────────────────── backfill ─────────────────────────────
const backfillCmd = program
  .command("backfill")
  .description("Run a resumable data backfill (also run by `migrate`)");

backfillCmd
  .command("mcp-version-facts")
  .description("Derive the stored facts of MCP endpoint versions that have none (V425); --verify checks them")
  .option("--batch <n>", "Snapshots per batch (each batch is one transaction)", "500")
  .option("--verify", "Compare stored facts with the recomputed ones instead of deriving; exit 1 on a mismatch", false)
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      backfill.runMcpVersionFactsBackfill(
        client,
        { batch: Number(opts.batch), verify: Boolean(opts.verify) },
        modeOf(g),
      ),
    );
  });

// ───────────────────────────── users ─────────────────────────────
const usersCmd = program.command("users").description("Create and manage users");

usersCmd
  .command("create")
  .description("Create a user")
  .requiredOption("--name <name>", "Full name")
  .requiredOption("--email <email>", "Email address (used to log in)")
  .option("--password <password>", "Password (visible in shell history — prefer --password-stdin)")
  .option("--password-stdin", "Read the password from stdin (one line)")
  .option("--random-password", "Generate a random password and print it once")
  .option("--unverified", "Mark the user email as not verified", false)
  .option("--disabled", "Create the user in a disabled state", false)
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    const password = await resolvePassword(opts);
    await withClient(connectionOf(g), (client) =>
      users.createUser(
        client,
        {
          name: opts.name,
          email: opts.email,
          password,
          verified: !opts.unverified,
          enabled: !opts.disabled,
        },
        modeOf(g),
      ),
    );
  });

usersCmd
  .command("list")
  .description("List users")
  .option("--all", "Include disabled and soft-deleted users", false)
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      users.listUsers(client, { all: Boolean(opts.all) }, modeOf(g)),
    );
  });

usersCmd
  .command("set-password <user>")
  .description("Set a user's password (user = email or id)")
  .option("--password <password>", "New password (prefer --password-stdin)")
  .option("--password-stdin", "Read the new password from stdin (one line)")
  .option("--random-password", "Generate a random password and print it once")
  .action(async (user: string, opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    const password = await resolvePassword(opts);
    await withClient(connectionOf(g), (client) =>
      users.setUserPassword(client, user, password, modeOf(g)),
    );
  });

usersCmd
  .command("delete <user>")
  .description("Soft-delete a user and release their email, phone and sign-ins; --hard removes the row of an account nothing refers to (user = email or id)")
  .option("--hard", "Permanently delete; refused when anything refers to the account", false)
  .action(async (user: string, opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      users.deleteUser(client, user, { hard: Boolean(opts.hard), yes: Boolean(g.yes) }, modeOf(g)),
    );
  });

// ──────────────────────────── tenants ────────────────────────────
const tenantsCmd = program.command("tenants").description("Create and manage tenants and membership");

tenantsCmd
  .command("create")
  .description("Create a tenant")
  .requiredOption("--name <name>", "Display name")
  .option("--slug <slug>", "URL slug (lowercase-hyphenated; derived from --name if omitted)")
  .option("--description <description>", "Optional description")
  .option("--disabled", "Create the tenant in a disabled state", false)
  .option(
    "--sample-creator <user>",
    "Make this user (email or id) the tenant's owner (member + administrator) and provision the sample project for them",
  )
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    const slug = typeof opts.slug === "string" && opts.slug.trim() !== "" ? opts.slug.trim() : slugify(opts.name);
    const creator =
      typeof opts.sampleCreator === "string" && opts.sampleCreator.trim() !== "" ? opts.sampleCreator.trim() : null;
    await withClient(connectionOf(g), (client) =>
      tenants.createTenantWithCreator(
        client,
        { name: opts.name, slug, description: opts.description, enabled: !opts.disabled },
        creator,
        modeOf(g),
      ),
    );
  });

tenantsCmd
  .command("list")
  .description("List tenants")
  .option("--all", "Include disabled and soft-deleted tenants", false)
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      tenants.listTenants(client, { all: Boolean(opts.all) }, modeOf(g)),
    );
  });

tenantsCmd
  .command("delete <tenant>")
  .description("Soft-delete (disable) a tenant; --hard purges one that is already soft-deleted (tenant = slug or id)")
  .option("--hard", "Purge a soft-deleted tenant and all its rows now (lists the rows per table, then asks for the slug)", false)
  .option("--confirm-slug <slug>", "With --hard: the tenant's slug, instead of typing it at the prompt (--yes is not enough)")
  .action(async (tenant: string, opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      tenants.deleteTenant(
        client,
        tenant,
        { hard: Boolean(opts.hard), yes: Boolean(g.yes), confirmSlug: opts.confirmSlug },
        modeOf(g),
      ),
    );
  });

tenantsCmd
  .command("add-user <tenant> <user>")
  .description("Assign a user to a tenant (tenant = slug/id, user = email/id)")
  .option("--admin", "Also grant tenant administrator role", false)
  .action(async (tenant: string, user: string, opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      tenants.addUserToTenant(client, tenant, user, { admin: Boolean(opts.admin) }, modeOf(g)),
    );
  });

tenantsCmd
  .command("remove-user <tenant> <user>")
  .description("Remove a user from a tenant (or just revoke admin with --admin-only)")
  .option("--admin-only", "Only revoke the administrator role; keep membership", false)
  .action(async (tenant: string, user: string, opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      tenants.removeUserFromTenant(
        client,
        tenant,
        user,
        { adminOnly: Boolean(opts.adminOnly), yes: Boolean(g.yes) },
        modeOf(g),
      ),
    );
  });

tenantsCmd
  .command("members <tenant>")
  .description("List a tenant's members and their admin flag")
  .action(async (tenant: string, _opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      tenants.listTenantMembers(client, tenant, modeOf(g)),
    );
  });

tenantsCmd
  .command("provision-sample <tenant> <user>")
  .description("Provision the curated sample project for a tenant, owned by <user> (idempotent)")
  .action(async (tenant: string, user: string, _opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      tenants.provisionSample(client, tenant, user, modeOf(g)),
    );
  });

// ──────────────────────────── api-keys ───────────────────────────
const apiKeysCmd = program
  .command("api-keys")
  .alias("apikeys")
  .description("Mint and manage tenant API keys");

apiKeysCmd
  .command("create")
  .description("Create an API key for a tenant (the key is printed once)")
  .requiredOption("--tenant <tenant>", "Tenant slug or id")
  .requiredOption("--name <name>", "Key name (unique within the tenant)")
  .option("--description <description>", "Optional description")
  .option("--expires-days <days>", "Expire the key after N days (default: never)")
  .option("--created-by <user>", "Attribute creation to a user (email or id)")
  .option(
    "--scopes <scopes>",
    "Comma-separated scopes: * (full access, default), diff:read, lint:read (CTG-2.3), usage:ingest (RDG-1.2), registry:read, registry:write (CDG-4.3), pact:read, pact:publish, pact:verify (PFX-4.2), contracts:check, contracts:read, contracts:write (SCT-1.4), agreements:read, agreements:write (CAG-1.1)",
  )
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    const expiresInDays = parseExpiresDays(opts.expiresDays);
    await withClient(connectionOf(g), (client) =>
      apikeys.createApiKey(
        client,
        {
          tenantRef: opts.tenant,
          name: opts.name,
          description: opts.description,
          expiresInDays,
          createdByRef: opts.createdBy,
          scopes: opts.scopes,
        },
        modeOf(g),
      ),
    );
  });

apiKeysCmd
  .command("list")
  .description("List a tenant's API keys (never shows the secret)")
  .requiredOption("--tenant <tenant>", "Tenant slug or id")
  .option("--all", "Include disabled and soft-deleted keys", false)
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      apikeys.listApiKeys(client, opts.tenant, { all: Boolean(opts.all) }, modeOf(g)),
    );
  });

apiKeysCmd
  .command("revoke <key>")
  .description("Revoke (disable) an API key; --hard removes the row (key = id or prefix)")
  .option("--hard", "Permanently delete instead of disabling", false)
  .action(async (key: string, opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      apikeys.revokeApiKey(client, key, { hard: Boolean(opts.hard), yes: Boolean(g.yes) }, modeOf(g)),
    );
  });

// ───────────────────────────── backup ────────────────────────────
const backupCmd = program
  .command("backup")
  .description("Take, list, decrypt, prune and drill database backups, and export / replay data records");

backupCmd
  .command("dump")
  .description(
    "Take today's dated full backup (backup-YYYY-MM-DD: compressed pg_dump archive + manifest); a same-day re-run replaces it only after the new dump succeeded",
  )
  .option("--out <dir>", "Backup directory (env: APIOME_BACKUP_DIR; default ./backups)")
  .option("--offsite <dir>", "Also mirror the backup to this off-site directory (env: APIOME_BACKUP_OFFSITE_DIR)")
  .option("--encrypt-key-file <path>", "32-byte AES-256 key file (env: APIOME_BACKUP_KEY)")
  .option("--require-encryption", "Fail rather than write an unencrypted backup", false)
  .option("--full", "Accepted for older scripts; every dump is a full backup", false)
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      backup.runBackupDump(
        client,
        connectionOf(g),
        {
          outDir: opts.out,
          offsiteDir: opts.offsite,
          keyFile: opts.encryptKeyFile,
          requireEncryption: Boolean(opts.requireEncryption),
        },
        modeOf(g),
      ),
    );
  });

backupCmd
  .command("create")
  .description("Back up the whole database (pg_dump), or with --tenant export its data records (class_schema, data_record, data_snapshot only)")
  .option("--tenant <tenant>", "Data-record export of this tenant (slug or id); not a backup of the workspace")
  .option("--project <project>", "Limit the data-record export to a project within --tenant (slug or id)")
  .option("--full", "The whole database via pg_dump (the default without --tenant; ignores --tenant/--project)", false)
  .option("--out <dir>", "Backup directory (env: APIOME_BACKUP_DIR; default ./backups)")
  .option("--offsite <dir>", "Also mirror the artifact to this off-site directory (env: APIOME_BACKUP_OFFSITE_DIR)")
  .option("--encrypt-key-file <path>", "32-byte AES-256 key file (env: APIOME_BACKUP_KEY)")
  .option("--require-encryption", "Fail rather than write an unencrypted backup", false)
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      backup.runBackupCreate(
        client,
        connectionOf(g),
        {
          tenant: opts.tenant,
          project: opts.project,
          full: Boolean(opts.full),
          outDir: opts.out,
          offsiteDir: opts.offsite,
          keyFile: opts.encryptKeyFile,
          requireEncryption: Boolean(opts.requireEncryption),
        },
        modeOf(g),
      ),
    );
  });

backupCmd
  .command("list")
  .description("List backups (reads the manifest sidecars in the backup directory; unreadable ones are skipped with a warning)")
  .option("--out <dir>", "Backup directory (env: APIOME_BACKUP_DIR; default ./backups)")
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await backup.runBackupList(opts.out, modeOf(g));
  });

backupCmd
  .command("restore <backup-id>")
  .description("Replay a data-record export into a sandbox schema (up to --as-of); never touches apiome")
  .requiredOption("--sandbox <schema>", "Target sandbox schema name (created/replaced)")
  .option("--as-of <timestamp>", "Data-record exports: replay events recorded up to this ISO 8601 instant (default: all)")
  .option("--out <dir>", "Backup directory (env: APIOME_BACKUP_DIR; default ./backups)")
  .option("--encrypt-key-file <path>", "32-byte AES-256 key file (env: APIOME_BACKUP_KEY)")
  .action(async (backupId: string, opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      backup.runBackupRestore(
        client,
        {
          backupId,
          sandbox: opts.sandbox,
          asOf: opts.asOf,
          outDir: opts.out,
          keyFile: opts.encryptKeyFile,
        },
        modeOf(g),
      ),
    );
  });

backupCmd
  .command("decrypt <backup-id>")
  .description("Verify a backup's SHA-256 and write its plaintext to a new file (mode 0600); a full backup becomes a pg_restore archive")
  .requiredOption("--to <file>", "File to write (must not exist)")
  .option("--out <dir>", "Backup directory (env: APIOME_BACKUP_DIR; default ./backups)")
  .option("--encrypt-key-file <path>", "32-byte AES-256 key file (env: APIOME_BACKUP_KEY)")
  .action(async (backupId: string, opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await backup.runBackupDecrypt(
      { backupId, to: opts.to, outDir: opts.out, keyFile: opts.encryptKeyFile },
      modeOf(g),
    );
  });

backupCmd
  .command("prune")
  .description(
    "Delete backups that have aged out of the retention policy (applied per kind and scope; the newest full backup that verifies is always kept)",
  )
  .option("--out <dir>", "Backup directory (env: APIOME_BACKUP_DIR; default ./backups)")
  .option("--keep-days <days>", "Delete backups older than N days (default 30)")
  .option("--keep-last <count>", "Always keep the N most-recent backups of each kind and scope (default 7)")
  .option("--offsite <dir>", "Off-site directory to prune with its own policy (env: APIOME_BACKUP_OFFSITE_DIR)")
  .option("--offsite-keep-days <days>", "Off-site: delete backups older than N days (no default: off-site is only pruned when an off-site option is given)")
  .option("--offsite-keep-last <count>", "Off-site: always keep the N most-recent backups of each kind and scope")
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await backup.runBackupPrune(
      {
        outDir: opts.out,
        keepDays: parseCount(opts.keepDays, "--keep-days"),
        keepLast: parseCount(opts.keepLast, "--keep-last"),
        offsiteDir: opts.offsite,
        offsiteKeepDays: parseCount(opts.offsiteKeepDays, "--offsite-keep-days"),
        offsiteKeepLast: parseCount(opts.offsiteKeepLast, "--offsite-keep-last"),
      },
      modeOf(g),
    );
  });

backupCmd
  .command("keys")
  .description(
    "List the encryption keys the database's rows need and whether the current settings hold them (key versions only, never a key); exits 1 when one is missing or wrong",
  )
  .action(async (_opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) => backup.runBackupKeys(client, modeOf(g)));
  });

backupCmd
  .command("drill")
  .description(
    "Restore a backup into a scratch database (full) or a throwaway sandbox schema (data-record export), verify it against its manifest, check that the settings hold its encryption keys (full), and measure RPO/RTO",
  )
  .option("--backup-id <id>", "Backup to drill (default: newest data-record export, or newest full backup with --full)")
  .option("--full", "Drill the newest full backup (pg_restore into a scratch database)", false)
  .option("--out <dir>", "Backup directory (env: APIOME_BACKUP_DIR; default ./backups)")
  .option("--encrypt-key-file <path>", "32-byte AES-256 key file (env: APIOME_BACKUP_KEY)")
  .option("--sandbox <schema>", "Data-record exports: sandbox schema name (default: derived from the backup id)")
  .option("--scratch-database <name>", "Full backups: scratch database to create and drop (default: derived from the backup id)")
  .option("--as-of <timestamp>", "Data-record exports: replay events recorded up to this ISO 8601 instant (default: all)")
  .option("--rto-target-minutes <n>", "Warn if measured restore time exceeds N minutes")
  .option("--rpo-target-minutes <n>", "Warn if the recovery-point age exceeds N minutes")
  .action(async (opts, cmd: Command) => {
    const g = cmd.optsWithGlobals() as GlobalOpts;
    await withClient(connectionOf(g), (client) =>
      backup.runBackupDrill(
        client,
        connectionOf(g),
        {
          backupId: opts.backupId,
          full: Boolean(opts.full),
          scratchDatabase: opts.scratchDatabase,
          outDir: opts.out,
          keyFile: opts.encryptKeyFile,
          sandbox: opts.sandbox,
          asOf: opts.asOf,
          rtoTargetMinutes: parseCount(opts.rtoTargetMinutes, "--rto-target-minutes"),
          rpoTargetMinutes: parseCount(opts.rpoTargetMinutes, "--rpo-target-minutes"),
        },
        modeOf(g),
      ),
    );
  });

// ──────────────────────── interactive (REPL) ─────────────────────
program
  .command("interactive")
  .alias("repl")
  .description("Start an interactive session (also the default when run with no command)")
  .action(async () => {
    await startRepl();
  });

  return program;
}

function reportError(err: unknown): void {
  if (err instanceof CliError) {
    note(`apiome-db: ${err.message}`);
    if (err.hint) note(`  hint: ${err.hint}`);
    return;
  }
  const message = err instanceof Error ? err.message : String(err);
  note(`apiome-db: ${message}`);
}

/** Execute one REPL command line in a fresh program; never exits the process. */
async function executeLine(argv: string[]): Promise<void> {
  try {
    await buildProgram(true).parseAsync(argv, { from: "user" });
  } catch (err) {
    // Commander already wrote help/version to stdout and parse errors to stderr.
    if (err instanceof CommanderError) return;
    reportError(err);
  }
}

async function startRepl(): Promise<void> {
  const color =
    Boolean(process.stdout.isTTY) &&
    (process.env.NO_COLOR === undefined || process.env.NO_COLOR === "");
  await runInteractiveRepl({
    binName: "apiome-db",
    versionLabel: "0.1.0",
    input: process.stdin,
    output: process.stdout,
    errorOutput: process.stderr,
    isTTY: Boolean(process.stdin.isTTY),
    color,
    execute: executeLine,
    historyFile: join(homedir(), ".apiome-db", "history"),
  });
}

async function main(): Promise<void> {
  // Run with no command → interactive session (TTY) or batch from stdin (pipe).
  if (process.argv.slice(2).length === 0) {
    await startRepl();
    return;
  }
  await buildProgram(false).parseAsync(process.argv);
}

main().catch((err: unknown) => {
  reportError(err);
  process.exit(err instanceof CliError ? err.exitCode : 1);
});
