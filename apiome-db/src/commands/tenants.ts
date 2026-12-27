import type pg from "pg";

import { appendCliAudit } from "../audit.js";
import { CliError } from "../errors.js";
import { isUniqueViolation, resolveDeletedTenant, resolveTenant, resolveUser, withTransaction } from "../db.js";
import { note, printRecord, printRows, type OutputMode } from "../output.js";
import { countTenantRows, type TableRows } from "../tenant-rows.js";
import { confirmDestructive, confirmTyped, isValidSlug } from "../util.js";

export type CreateTenantInput = {
  name: string;
  slug: string;
  description?: string;
  enabled: boolean;
};

/** What a command prints when it is done. */
type OutputRecord = Record<string, unknown>;

/**
 * Insert a tenant and its audit row.
 *
 * @param tx - the connection, inside the caller's transaction.
 * @param input - the tenant to create.
 * @returns the record to print.
 * @throws CliError on an invalid or taken slug.
 */
async function createTenant(tx: pg.Client, input: CreateTenantInput): Promise<OutputRecord> {
  if (!isValidSlug(input.slug)) {
    throw new CliError(`Invalid slug: ${input.slug}`, {
      hint: "Slugs are lowercase letters/digits separated by single hyphens (e.g. acme-corp).",
    });
  }
  try {
    const res = await tx.query(
      `INSERT INTO apiome.tenants (name, slug, description, enabled)
       VALUES ($1, $2, $3, $4)
       RETURNING id, name, slug, enabled, created_at`,
      [input.name, input.slug, input.description ?? null, input.enabled],
    );
    const row = res.rows[0] as OutputRecord;
    await appendCliAudit(tx, {
      tenantId: String(row.id),
      action: "cli.tenant.created",
      target: input.slug,
      detail: { name: input.name, enabled: input.enabled },
    });
    return row;
  } catch (err) {
    if (isUniqueViolation(err)) {
      throw new CliError(`A tenant with slug ${input.slug} already exists. A deleted tenant keeps its slug.`);
    }
    throw err;
  }
}

/**
 * Provision the curated sample project for a tenant, owned by `userRef`. Delegates to the shared,
 * idempotent `apiome.provision_sample_project()` routine (migration V122) — the same one used by the
 * dev seed and the UI tenant-creation paths. Reports the new project id, or that the sample was
 * already present. The project and its audit row are one transaction.
 */
export async function provisionSample(
  client: pg.Client,
  tenantRef: string,
  userRef: string,
  mode: OutputMode,
): Promise<void> {
  printRecord(mode, await withTransaction(client, (tx) => provisionSampleIn(tx, tenantRef, userRef)));
}

/** `provisionSample` inside the caller's transaction; returns the record to print. */
async function provisionSampleIn(
  tx: pg.Client,
  tenantRef: string,
  userRef: string,
): Promise<OutputRecord> {
  const tenant = await resolveTenant(tx, tenantRef);
  const user = await resolveUser(tx, userRef);
  const res = await tx.query<{ project_id: string | null }>(
    "SELECT apiome.provision_sample_project($1, $2) AS project_id",
    [tenant.id, user.id],
  );
  const projectId = res.rows[0]?.project_id ?? null;
  if (projectId !== null) {
    await appendCliAudit(tx, {
      tenantId: tenant.id,
      action: "cli.tenant.sample_provisioned",
      target: tenant.slug,
      detail: { project_id: projectId, creator_id: user.id },
    });
  }
  return {
    tenant: tenant.slug,
    creator: user.email,
    project_id: projectId ?? "(already provisioned)",
  };
}

/**
 * `tenants create`, optionally with `--sample-creator`: create the tenant and, when a creator is
 * named, make them its owner — a member and an administrator — and provision the sample project
 * they own (RDB-6, #7775). All of it, audit rows included, is one transaction: an unknown creator or
 * a failed provisioning leaves no tenant behind.
 *
 * @param client - an open connection.
 * @param input - the tenant to create.
 * @param creatorRef - the owner's email or id, or `null` for a tenant with no owner.
 * @param mode - output mode.
 * @throws CliError on an invalid or taken slug, or an unknown creator.
 */
export async function createTenantWithCreator(
  client: pg.Client,
  input: CreateTenantInput,
  creatorRef: string | null,
  mode: OutputMode,
): Promise<void> {
  if (creatorRef !== null) await resolveUser(client, creatorRef);
  const records = await withTransaction(client, async (tx) => {
    const created = [await createTenant(tx, input)];
    if (creatorRef !== null) {
      created.push(await addUserIn(tx, input.slug, creatorRef, { admin: true }));
      created.push(await provisionSampleIn(tx, input.slug, creatorRef));
    }
    return created;
  });
  for (const record of records) printRecord(mode, record);
}

export async function listTenants(
  client: pg.Client,
  opts: { all: boolean },
  mode: OutputMode,
): Promise<void> {
  const where = opts.all ? "" : "WHERE deleted_at IS NULL";
  const res = await client.query(
    `SELECT id, slug, name, enabled, created_at, deleted_at
     FROM apiome.tenants ${where}
     ORDER BY created_at`,
  );
  printRows(mode, res.rows as Record<string, unknown>[], [
    { key: "id", label: "ID" },
    { key: "slug", label: "Slug" },
    { key: "name", label: "Name" },
    { key: "enabled", label: "Enabled" },
    { key: "created_at", label: "Created" },
  ]);
}

/** How `tenants delete` was asked to delete, and how it was confirmed. */
export type DeleteTenantOptions = {
  hard: boolean;
  /** `--yes`: confirms a soft delete only. */
  yes: boolean;
  /** `--confirm-slug`: confirms a hard delete when it is the tenant's slug. */
  confirmSlug?: string;
};

/**
 * `tenants delete`: soft-delete a tenant, or with `--hard` purge one that is already soft-deleted.
 *
 * @param client - an open connection.
 * @param ref - the tenant's slug or id.
 * @param opts - see `DeleteTenantOptions`.
 * @param mode - output mode.
 * @throws CliError when the tenant is unknown, the delete is not confirmed, or `--hard` names a
 *   tenant that is not deleted.
 */
export async function deleteTenant(
  client: pg.Client,
  ref: string,
  opts: DeleteTenantOptions,
  mode: OutputMode,
): Promise<void> {
  if (opts.hard) return purgeTenant(client, ref, opts.confirmSlug, mode);
  const tenant = await resolveTenant(client, ref);
  if (!(await confirmDestructive(`soft-delete (disable) tenant ${tenant.slug} (${tenant.id})?`, opts.yes))) {
    note("Aborted.");
    return;
  }
  await withTransaction(client, async (tx) => {
    await tx.query(
      "UPDATE apiome.tenants SET deleted_at = CURRENT_TIMESTAMP, enabled = false, updated_at = CURRENT_TIMESTAMP WHERE id = $1",
      [tenant.id],
    );
    await appendCliAudit(tx, {
      tenantId: tenant.id,
      action: "cli.tenant.deleted",
      target: tenant.slug,
      detail: { tenant_id: tenant.id, mode: "soft" },
    });
  });
  printRecord(mode, { id: tenant.id, slug: tenant.slug, deleted: "soft" });
}

/**
 * `tenants delete --hard`: purge a soft-deleted tenant now, without waiting for its restore window
 * to end (RDB-13, #7782). Lists how many rows each table would lose, then wants the tenant's slug.
 *
 * The first step and the audit row are one transaction; every later step commits by itself. A purge
 * that is interrupted is finished by the REST API's daily job, or by the same command.
 *
 * A tenant with its own document bucket is only marked: its files have to go first, and only
 * apiome-rest can reach them. The document lifecycle job deletes them, then the daily job the rows.
 */
async function purgeTenant(
  client: pg.Client,
  ref: string,
  confirmSlug: string | undefined,
  mode: OutputMode,
): Promise<void> {
  const tenant = await resolveDeletedTenant(client, ref);
  const { tables, tablesChecked } = await countTenantRows(client, tenant.id);
  note(`HARD-DELETE tenant ${tenant.slug} (${tenant.id}): permanent, and takes these rows with it:`);
  for (const line of describeTableRows(tables, tablesChecked)) note(line);
  if (!(await confirmTyped(tenant.slug, confirmSlug, "--confirm-slug"))) {
    note("Aborted.");
    return;
  }
  const purgeStep = async (tx: pg.Client): Promise<boolean> => {
    const res = await tx.query<{ purged: boolean }>("SELECT apiome.purge_tenant($1) AS purged", [tenant.id]);
    return Boolean(res.rows[0]?.purged);
  };
  const waiting = await client.query<{ waiting: boolean }>(
    `SELECT EXISTS (SELECT 1 FROM apiome.tenant_document_stores WHERE tenant_id = $1)
            AND NOT EXISTS (SELECT 1 FROM apiome.document_tenant_purges WHERE tenant_id = $1) AS waiting`,
    [tenant.id],
  );
  let purged = await withTransaction(client, async (tx) => {
    const done = await purgeStep(tx);
    await appendCliAudit(tx, {
      // The tenant's own chain is deleted with it, so the purge is recorded outside it.
      tenantId: null,
      action: "cli.tenant.deleted",
      target: tenant.slug,
      detail: {
        tenant_id: tenant.id,
        mode: "hard",
        rows: Object.fromEntries(tables.map((t) => [t.table, t.rows])),
      },
    });
    return done;
  });
  if (waiting.rows[0]?.waiting === true) {
    note("Its files are in the tenant's own bucket and are deleted first, by the REST API's document lifecycle job.");
    note("The daily tenant purge then deletes the rows. The tenant can no longer be restored.");
    printRecord(mode, { id: tenant.id, slug: tenant.slug, deleted: "queued" });
    return;
  }
  while (!purged) purged = await purgeStep(client);
  note("Its stored files are deleted by the next run of the REST API's document lifecycle job.");
  printRecord(mode, { id: tenant.id, slug: tenant.slug, deleted: "hard" });
}

/** The lines that list a tenant's rows per table, then the total. */
function describeTableRows(tables: TableRows[], tablesChecked: number): string[] {
  const width = Math.max(0, ...tables.map((t) => t.table.length));
  const total = tables.reduce((sum, t) => sum + t.rows, 0);
  return [
    ...tables.map((t) => `  ${t.table.padEnd(width)}  ${t.rows}`),
    `  ${total} row(s) in ${tables.length} table(s); ${tablesChecked - tables.length} other table(s) hold none.`,
  ];
}

/**
 * `tenants add-user`: make a user a member of a tenant, and with `--admin` an administrator. The
 * change and its audit row are one transaction; nothing changed records nothing.
 *
 * @param client - an open connection.
 * @param tenantRef - the tenant's slug or id.
 * @param userRef - the user's email or id.
 * @param opts - whether to grant the administrator role too.
 * @param mode - output mode.
 */
export async function addUserToTenant(
  client: pg.Client,
  tenantRef: string,
  userRef: string,
  opts: { admin: boolean },
  mode: OutputMode,
): Promise<void> {
  printRecord(mode, await withTransaction(client, (tx) => addUserIn(tx, tenantRef, userRef, opts)));
}

/** `addUserToTenant` inside the caller's transaction; returns the record to print. */
async function addUserIn(
  tx: pg.Client,
  tenantRef: string,
  userRef: string,
  opts: { admin: boolean },
): Promise<OutputRecord> {
  const tenant = await resolveTenant(tx, tenantRef);
  const user = await resolveUser(tx, userRef);

  const memberRes = await tx.query(
    `INSERT INTO apiome.tenant_users (tenant_id, user_id)
     VALUES ($1, $2)
     ON CONFLICT (tenant_id, user_id) DO NOTHING
     RETURNING id`,
    [tenant.id, user.id],
  );
  const addedMember = (memberRes.rowCount ?? 0) > 0;

  let addedAdmin = false;
  if (opts.admin) {
    const adminRes = await tx.query(
      `INSERT INTO apiome.tenant_administrators (tenant_id, user_id)
       VALUES ($1, $2)
       ON CONFLICT (tenant_id, user_id) DO NOTHING
       RETURNING id`,
      [tenant.id, user.id],
    );
    addedAdmin = (adminRes.rowCount ?? 0) > 0;
  }

  if (addedMember || addedAdmin) {
    await appendCliAudit(tx, {
      tenantId: tenant.id,
      action: addedMember ? "cli.member.added" : "cli.member.admin_granted",
      target: user.email,
      detail: { user_id: user.id, member_added: addedMember, admin_granted: addedAdmin },
    });
  }
  return {
    tenant: tenant.slug,
    user: user.email,
    member: addedMember ? "added" : "already a member",
    admin: opts.admin ? (addedAdmin ? "added" : "already an admin") : "unchanged",
  };
}

export async function removeUserFromTenant(
  client: pg.Client,
  tenantRef: string,
  userRef: string,
  opts: { adminOnly: boolean; yes: boolean },
  mode: OutputMode,
): Promise<void> {
  const tenant = await resolveTenant(client, tenantRef);
  const user = await resolveUser(client, userRef);

  const what = opts.adminOnly
    ? `revoke admin role for ${user.email} on ${tenant.slug}`
    : `remove ${user.email} from ${tenant.slug} (membership + admin)`;
  const ok = await confirmDestructive(`${what}?`, opts.yes);
  if (!ok) {
    note("Aborted.");
    return;
  }

  const { removedAdmin, removedMember } = await withTransaction(client, async (tx) => {
    const adminRes = await tx.query(
      "DELETE FROM apiome.tenant_administrators WHERE tenant_id = $1 AND user_id = $2",
      [tenant.id, user.id],
    );
    const memberRes = opts.adminOnly
      ? null
      : await tx.query("DELETE FROM apiome.tenant_users WHERE tenant_id = $1 AND user_id = $2", [
          tenant.id,
          user.id,
        ]);
    const removed = {
      removedAdmin: (adminRes.rowCount ?? 0) > 0,
      removedMember: (memberRes?.rowCount ?? 0) > 0,
    };
    if (removed.removedAdmin || removed.removedMember) {
      await appendCliAudit(tx, {
        tenantId: tenant.id,
        action: removed.removedMember ? "cli.member.removed" : "cli.member.admin_revoked",
        target: user.email,
        detail: {
          user_id: user.id,
          member_removed: removed.removedMember,
          admin_revoked: removed.removedAdmin,
        },
      });
    }
    return removed;
  });

  printRecord(mode, {
    tenant: tenant.slug,
    user: user.email,
    admin_removed: removedAdmin,
    member_removed: opts.adminOnly ? "kept" : removedMember,
  });
}

export async function listTenantMembers(
  client: pg.Client,
  tenantRef: string,
  mode: OutputMode,
): Promise<void> {
  const tenant = await resolveTenant(client, tenantRef);
  const res = await client.query(
    `SELECT u.id, u.email, u.name, u.enabled,
            (ta.user_id IS NOT NULL) AS is_admin
     FROM apiome.tenant_users tu
     JOIN apiome.users u ON u.id = tu.user_id
     LEFT JOIN apiome.tenant_administrators ta
            ON ta.tenant_id = tu.tenant_id AND ta.user_id = tu.user_id
     WHERE tu.tenant_id = $1 AND u.deleted_at IS NULL
     ORDER BY u.email`,
    [tenant.id],
  );
  printRows(mode, res.rows as Record<string, unknown>[], [
    { key: "id", label: "ID" },
    { key: "email", label: "Email" },
    { key: "name", label: "Name" },
    { key: "enabled", label: "Enabled" },
    { key: "is_admin", label: "Admin" },
  ]);
}
