/**
 * Transaction-aware database functions for imports.
 * These functions accept an optional client parameter to run within a transaction.
 */

import { getPlanBlockMessageForNewProject, getPlanBlockMessageForNewVersion } from './plan-entitlements';
import { withTransaction, type TransactionClient } from './with-transaction';
import { bulkInsert } from './import-bulk';
import {
  CLASS_COLUMNS,
  CLASS_PROPERTY_COLUMNS,
  PROJECT_COLUMNS,
  PROPERTY_COLUMNS,
  VERSION_COLUMNS,
  columnList,
} from './row-columns';

const connectionPool = require('./db');

// Type for a Postgres client (from pool)
export type PoolClient = {
  query: (text: string, params?: any[]) => Promise<any>;
  release: () => void;
};

// Helper to standardize responses
const errorResponse = (error: string) => JSON.stringify({ success: false, error });
const successResponse = (data: any = {}) => JSON.stringify({ success: true, ...data });

// Get a new client from the pool for transaction use
export async function getTransactionClient(): Promise<PoolClient> {
  return connectionPool.connect();
}

// Begin a transaction
export async function beginTransaction(client: PoolClient): Promise<void> {
  await client.query('BEGIN');
}

// Commit a transaction
export async function commitTransaction(client: PoolClient): Promise<void> {
  await client.query('COMMIT');
}

// Rollback a transaction
export async function rollbackTransaction(client: PoolClient): Promise<void> {
  await client.query('ROLLBACK');
}

// Release client back to pool
export async function releaseClient(client: PoolClient): Promise<void> {
  client.release();
}

// Slug validation helper
function validateSlug(slug: string): string | null {
  if (!slug) return 'Slug is required';
  if (slug.length < 2) return 'Slug must be at least 2 characters';
  if (slug.length > 100) return 'Slug must be 100 characters or less';
  if (!/^[a-z0-9][a-z0-9-]*[a-z0-9]$|^[a-z0-9]$/.test(slug)) {
    return 'Slug must start and end with a letter or number, and contain only lowercase letters, numbers, and hyphens';
  }
  if (/--/.test(slug)) return 'Slug cannot contain consecutive hyphens';
  return null;
}

/**
 * Create a project for an import, when the plan has room for it.
 *
 * @param client The import's client. With `pending` it is inside the import's transaction; without,
 *   it is not in one (incremental mode commits as it goes), and the project is added in its own.
 * @param opts `pending` stages the project for an import awaiting approval (DBP-1.9, #7192): it is
 *   written with `deleted_at` set, so no reader shows it until the import is accepted
 *   (`lib/db/import-staging.ts`).
 */
export async function createProjectTx(
  client: PoolClient,
  tenantId: string,
  creatorId: string,
  name: string,
  description: string,
  slug: string,
  metadata?: any,
  opts?: { pending?: boolean }
): Promise<string> {
  try {
    if (!name?.trim()) return errorResponse('Project name is required');
    if (!slug?.trim()) return errorResponse('Project slug is required');
    const slugError = validateSlug(slug.trim());
    if (slugError) return errorResponse(slugError);

    const pending = opts?.pending === true;
    const insert = async (tx: TransactionClient) => {
      // A staged project does not count until it is accepted, so staging only looks (#8118).
      const planErr = await getPlanBlockMessageForNewProject(creatorId, { tenantId, claim: !pending }, tx);
      if (planErr) return errorResponse(planErr);

      const result = await tx.query(
        `INSERT INTO apiome.projects (tenant_id, creator_id, name, description, slug, metadata, deleted_at)
         VALUES ($1, $2, $3, $4, $5, $6, CASE WHEN $7::boolean THEN CURRENT_TIMESTAMP END)
         RETURNING ${columnList(PROJECT_COLUMNS)}`,
        [
          tenantId,
          creatorId,
          name.trim(),
          description?.trim() || null,
          slug.trim().toLowerCase(),
          metadata ? JSON.stringify(metadata) : '{}',
          pending,
        ]
      );
      return successResponse({ project: result.rows[0] });
    };
    // The claim and the row must be one transaction: two imports at once take one last place once.
    return pending ? await insert(client) : await withTransaction<string>(insert, client);
  } catch (error: any) {
    if (error.code === '23505') {
      return errorResponse(`A project with slug "${slug.trim().toLowerCase()}" already exists in this tenant`);
    }
    if (error.code === '23503') {
      // Foreign key constraint violation
      if (error.constraint === 'projects_tenant_id_fkey') {
        return errorResponse('Invalid tenant ID. The tenant may no longer exist or you may need to switch to a valid tenant.');
      }
      if (error.constraint === 'projects_creator_id_fkey') {
        return errorResponse('Invalid user ID. Please try logging out and back in.');
      }
      return errorResponse(`Database constraint error: ${error.detail || error.message}`);
    }
    return errorResponse(error.message);
  }
}

/**
 * When importing OpenAPI into an existing catalog project, persist enriched description
 * (fill-if-blank) and shallow-merge spec-derived metadata into `apiome.projects.metadata`.
 *
 * `metadataFillOnly` keeps every key the project already has and only adds missing ones — used
 * when a lower-precedence repository file of a multi-repository project is imported (REPO-5.7),
 * so the project information stays the first contributing file's.
 *
 * Only a live project of `tenantId` is touched (RCU-29, #7833): another workspace's project
 * reads as "Project not found".
 *
 * @param client Transaction client.
 * @param projectId The project the import lands in.
 * @param tenantId The importing workspace.
 * @param opts The spec's description and metadata, and whether existing keys win.
 * @returns A JSON `{ success }` / `{ success: false, error }` response.
 */
export async function mergeProjectImportOpenApiFieldsTx(
  client: PoolClient,
  projectId: string,
  tenantId: string,
  opts: {
    descriptionFromSpec?: string | null;
    metadataPatch?: Record<string, unknown> | null;
    metadataFillOnly?: boolean;
  },
): Promise<string> {
  try {
    const row = await client.query(
      `SELECT description, metadata FROM apiome.projects WHERE id = $1 AND tenant_id = $2 AND deleted_at IS NULL`,
      [projectId, tenantId],
    );
    if (!row.rows?.length) {
      return errorResponse('Project not found');
    }

    const curDesc = row.rows[0].description as string | null | undefined;
    const rawMeta = row.rows[0].metadata;

    let metaObj: Record<string, unknown> = {};
    if (rawMeta != null) {
      if (typeof rawMeta === 'string') {
        try {
          const p = JSON.parse(rawMeta) as unknown;
          if (p !== null && typeof p === 'object' && !Array.isArray(p)) {
            metaObj = { ...(p as Record<string, unknown>) };
          }
        } catch {
          metaObj = {};
        }
      } else if (typeof rawMeta === 'object' && !Array.isArray(rawMeta)) {
        metaObj = { ...(rawMeta as Record<string, unknown>) };
      }
    }

    const patch =
      opts.metadataPatch !== undefined && opts.metadataPatch !== null && typeof opts.metadataPatch === 'object'
        ? opts.metadataPatch
        : {};
    const mergedMeta = opts.metadataFillOnly ? { ...patch, ...metaObj } : { ...metaObj, ...patch };

    const incDesc = (opts.descriptionFromSpec ?? '').trim();
    const curDescTrim = typeof curDesc === 'string' ? curDesc.trim() : '';
    const nextDesc = incDesc !== '' && curDescTrim === '' ? incDesc : curDesc ?? null;

    await client.query(
      `UPDATE apiome.projects SET description = $1, metadata = $2::jsonb, updated_at = CURRENT_TIMESTAMP
       WHERE id = $3 AND tenant_id = $4 AND deleted_at IS NULL`,
      [nextDesc === '' ? null : nextDesc, JSON.stringify(mergedMeta), projectId, tenantId],
    );
    return successResponse({});
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

/**
 * Create a version within a transaction.
 *
 * @param opts `parentVersionUuid` is the revision the new one follows; `projectSlug` names the
 *   project in a duplicate-version error; `pending` stages the version for an import awaiting
 *   approval (DBP-1.9, #7192) — `deleted_at` and `import_pending_at` are set, so no reader shows it
 *   until the import is accepted (`lib/db/import-staging.ts`); `tenantId` is the importing
 *   workspace — a project outside it reads as "Project not found" and nothing is inserted
 *   (RCU-29, #7833); `stagedProject` says the project was created by this same import with
 *   `createProjectTx(..., { pending: true })`, so it is still hidden (`deleted_at` set) and is
 *   checked with {@link isStagedProjectInTenantTx} instead of the live-project check (RCU-67,
 *   #7871). Pass it only for a project this transaction has just created.
 * @returns A JSON `{ success, version }` / `{ success: false, error }` response.
 */
export async function createVersionTx(
  client: PoolClient,
  projectId: string,
  creatorId: string,
  versionId: string,
  description: string,
  changeLog: string,
  opts: {
    tenantId: string;
    parentVersionUuid?: string | null;
    projectSlug?: string | null;
    pending?: boolean;
    stagedProject?: boolean;
  }
): Promise<string> {
  try {
    if (!versionId?.trim()) return errorResponse('Version ID is required');
    const projectInTenant =
      opts.stagedProject === true && opts.pending === true
        ? await isStagedProjectInTenantTx(client, projectId, opts.tenantId)
        : await isProjectInTenantTx(client, projectId, opts.tenantId);
    if (!projectInTenant) return errorResponse('Project not found');

    const planErr = await getPlanBlockMessageForNewVersion(creatorId, projectId, client);
    if (planErr) return errorResponse(planErr);

    const parentUuid = opts?.parentVersionUuid?.trim() || null;
    const result = await client.query(
      `INSERT INTO apiome.versions
         (project_id, creator_id, version_id, description, change_log, parent_version_id, deleted_at, import_pending_at)
       VALUES ($1, $2, $3, $4, $5, $6,
               CASE WHEN $7::boolean THEN CURRENT_TIMESTAMP END,
               CASE WHEN $7::boolean THEN CURRENT_TIMESTAMP END)
       RETURNING ${columnList(VERSION_COLUMNS)}`,
      [
        projectId,
        creatorId,
        versionId.trim(),
        description?.trim() || null,
        changeLog?.trim() || null,
        parentUuid,
        opts?.pending === true,
      ]
    );
    return successResponse({ version: result.rows[0] });
  } catch (error: any) {
    if (error.code === '23505') {
      const version = versionId.trim();
      const projectSlug = opts?.projectSlug?.trim();
      return errorResponse(
        projectSlug
          ? `A version with ID "${version}" already exists in project "${projectSlug}"`
          : `A version with ID "${version}" already exists in this project`
      );
    }
    return errorResponse(error.message);
  }
}

/**
 * Whether a live (not deleted) project belongs to a workspace (RCU-29, #7833).
 *
 * Every write an import makes into an existing project checks this first, so a project id from
 * another workspace is never read from or written to.
 *
 * @param q Query target (a transaction client or the pool).
 * @param projectId The project id.
 * @param tenantId The workspace id.
 * @returns `true` when the project exists, is not deleted and belongs to the workspace.
 */
export async function isProjectInTenantTx(
  q: Pick<PoolClient, 'query'>,
  projectId: string,
  tenantId: string,
): Promise<boolean> {
  const result = await q.query(
    `SELECT 1 FROM apiome.projects WHERE id = $1 AND tenant_id = $2 AND deleted_at IS NULL`,
    [projectId, tenantId],
  );
  return (result.rows?.length ?? 0) > 0;
}

/**
 * Whether a project staged by an import awaiting approval belongs to a workspace (RCU-67, #7871).
 *
 * A transaction-mode import into a new project writes the project with `deleted_at` set
 * (`createProjectTx(..., { pending: true })`), so {@link isProjectInTenantTx} cannot see it. This
 * check accepts only such a project: in the workspace, still hidden, and with no version yet, so a
 * deleted project that holds revisions can never be revived through this path.
 *
 * @param q Query target (the import's transaction client).
 * @param projectId The project id `createProjectTx` returned.
 * @param tenantId The workspace id.
 * @returns `true` when the staged project exists in the workspace and has no version.
 */
export async function isStagedProjectInTenantTx(
  q: Pick<PoolClient, 'query'>,
  projectId: string,
  tenantId: string,
): Promise<boolean> {
  const result = await q.query(
    `SELECT 1 FROM apiome.projects p
      WHERE p.id = $1 AND p.tenant_id = $2 AND p.deleted_at IS NOT NULL
        AND NOT EXISTS (SELECT 1 FROM apiome.versions v WHERE v.project_id = p.id)`,
    [projectId, tenantId],
  );
  return (result.rows?.length ?? 0) > 0;
}

/** A canonical UUID (any version): ids are checked before they reach a `uuid` column. */
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Whether an import may land in `projectId` for `tenantId` — the `startImport` action's check
 * (RCU-29, #7833). Runs on the pool, outside any transaction.
 *
 * @param projectId The requested existing project id (trimmed here).
 * @param tenantId The importing workspace.
 * @returns `true` only for a well-formed id of a live project of the workspace.
 */
export async function isImportTargetProjectInTenant(projectId: string, tenantId: string): Promise<boolean> {
  const id = projectId?.trim() ?? '';
  const tenant = tenantId?.trim() ?? '';
  if (!UUID_RE.test(id) || !UUID_RE.test(tenant)) return false;
  return isProjectInTenantTx(connectionPool, id, tenant);
}

/**
 * Resolve an existing project's id by tenant + slug (case-insensitive, matching createProjectTx's
 * lowercasing). Used so importing a *new version of an existing API* (same project slug, different
 * version) reuses the project instead of failing on the unique-slug constraint — only a duplicate
 * project **and** version is a hard error.
 */
export async function getProjectIdBySlugTx(
  client: PoolClient,
  tenantId: string,
  slug: string
): Promise<string | null> {
  const normalized = slug?.trim().toLowerCase();
  if (!normalized) return null;
  const result = await client.query(
    `SELECT id FROM apiome.projects
     WHERE tenant_id = $1 AND slug = $2 AND deleted_at IS NULL
     LIMIT 1`,
    [tenantId, normalized]
  );
  const row = result.rows[0];
  return row?.id ? (row.id as string) : null;
}

/** Latest non-deleted revision (versions.id) for a project — used as parent for incremental catalog imports. */
export async function getLatestVersionUuidForProjectTx(
  client: PoolClient,
  projectId: string
): Promise<string | null> {
  const result = await client.query(
    `SELECT id FROM apiome.versions
     WHERE project_id = $1 AND deleted_at IS NULL
     ORDER BY created_at DESC NULLS LAST, id DESC
     LIMIT 1`,
    [projectId]
  );
  const row = result.rows[0];
  return row?.id ? (row.id as string) : null;
}

/**
 * Every live version label (`versions.version_id`) of a project — #590.
 *
 * The importer checks the requested label against these before it inserts, and picks a free
 * sub-version (`1.0.0b`) when the label is taken: a duplicate INSERT inside the import transaction
 * would abort the whole transaction, so the label is resolved first rather than retried.
 */
export async function listVersionLabelsForProjectTx(client: PoolClient, projectId: string): Promise<string[]> {
  const result = await client.query(
    `SELECT version_id FROM apiome.versions
     WHERE project_id = $1 AND deleted_at IS NULL`,
    [projectId]
  );
  return result.rows.map((row: { version_id: string }) => String(row.version_id));
}

/** Existing revision row id (`versions.id`) for a catalog version line (`versions.version_id`). */
export async function getVersionUuidForCatalogVersionLineTx(
  client: PoolClient,
  projectId: string,
  catalogVersionId: string
): Promise<string | null> {
  const vid = catalogVersionId?.trim();
  if (!vid) return null;
  const result = await client.query(
    `SELECT id FROM apiome.versions
     WHERE project_id = $1 AND version_id = $2 AND deleted_at IS NULL
     LIMIT 1`,
    [projectId, vid]
  );
  const row = result.rows[0];
  return row?.id ? (row.id as string) : null;
}

/**
 * Property library rows for reuse when importing another revision into the same project.
 *
 * Soft-deleted rows are listed too, flagged `deleted` and without their `data`: a deleted
 * property cannot be reused, but `properties_project_name_unique` still holds its name, so the
 * importer must not pick that name for a new property (DBP-1.9, #7192).
 */
export async function listProjectLibraryPropertiesTx(
  client: PoolClient,
  projectId: string
): Promise<Array<{ id: string; name: string; description: string | null; data: any; deleted?: boolean }>> {
  const result = await client.query(
    `SELECT id, name, description,
            CASE WHEN deleted_at IS NULL THEN data END AS data,
            (deleted_at IS NOT NULL) AS deleted
     FROM apiome.properties
     WHERE project_id = $1`,
    [projectId]
  );
  return result.rows as Array<{
    id: string;
    name: string;
    description: string | null;
    data: any;
    deleted?: boolean;
  }>;
}

/**
 * Create a property within a transaction
 */
export async function createPropertyTx(
  client: PoolClient,
  projectId: string,
  name: string,
  description: string | null,
  data: any
): Promise<string> {
  try {
    if (!name || name.trim().length === 0) {
      return errorResponse('Property name is required');
    }

    if (!data) {
      return errorResponse('Property data is required');
    }

    const result = await client.query(
      `INSERT INTO apiome.properties (project_id, name, description, data)
       VALUES ($1, $2, $3, $4)
       RETURNING ${PROPERTY_COLUMNS}`,
      [projectId, name.trim(), description, JSON.stringify(data)]
    );

    return successResponse({ property: result.rows[0] });
  } catch (error: any) {
    // Handle unique constraint violation (duplicate name in same project)
    if (error.code === '23505') {
      return errorResponse('A property with this name already exists in this project');
    }
    return errorResponse(error.message);
  }
}

/**
 * Row to insert into apiome.properties. id is supplied by the caller so a whole batch of
 * library shapes can be written in one statement and the ids fed straight into the
 * class-property links without a second round-trip.
 */
export interface PropertyInsert {
  id: string;
  projectId: string;
  name: string;
  description: string | null;
  data: any;
}

/**
 * Bulk-create project library properties: one statement per 5,000 rows (DBP-1.9, #7192).
 *
 * A name the project already uses — live or soft-deleted, `properties_project_name_unique`
 * covers both — is skipped by `ON CONFLICT DO NOTHING` and reported in `failed`, so one collision
 * neither aborts the batch nor needs a savepoint and a per-row retry.
 * Returns { inserted, failed: [{ name, error }] }.
 */
export async function createPropertiesBatchTx(
  client: PoolClient,
  rows: PropertyInsert[]
): Promise<string> {
  if (rows.length === 0) return successResponse({ inserted: 0, failed: [] });
  try {
    const result = await bulkInsert(
      client,
      'properties',
      ['id', 'project_id', 'name', 'description', 'data'],
      rows.map((r) => ({
        id: r.id,
        project_id: r.projectId,
        name: r.name.trim(),
        description: r.description,
        data: r.data,
      })),
      { conflict: 'ON CONFLICT (project_id, name) DO NOTHING', returning: 'id' }
    );
    const insertedIds = new Set<string>(result.rows.map((row: { id: string }) => String(row.id)));
    const failed = rows
      .filter((r) => !insertedIds.has(r.id))
      .map((r) => ({ name: r.name, error: 'A property with this name already exists in this project' }));
    return successResponse({ inserted: rows.length - failed.length, failed });
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

/**
 * Create a class within a transaction
 */
export async function createClassTx(
  client: PoolClient,
  versionId: string,
  name: string,
  description: string | null,
  schema: any
): Promise<string> {
  try {
    if (!name || name.trim().length === 0) {
      return errorResponse('Class name is required');
    }

    if (!schema) {
      return errorResponse('Class schema is required');
    }

    const result = await client.query(
      `INSERT INTO apiome.classes (version_id, name, description, schema)
       VALUES ($1, $2, $3, $4)
       RETURNING ${CLASS_COLUMNS}`,
      [versionId, name.trim(), description, JSON.stringify(schema)]
    );

    return successResponse({ class: result.rows[0] });
  } catch (error: any) {
    // Handle unique constraint violation (duplicate name in same version)
    if (error.code === '23505') {
      return errorResponse('A class with this name already exists in this version');
    }
    return errorResponse(error.message);
  }
}

/**
 * Add a property to a class within a transaction
 */
export async function addPropertyToClassTx(
  client: PoolClient,
  classId: string,
  propertyId: string | null,
  name: string,
  description: string | null,
  data: any,
  parentId: string | null = null
): Promise<string> {
  try {
    if (!name || name.trim().length === 0) {
      return errorResponse('Property name is required');
    }

    // Validate: either propertyId must be set, or data must contain $ref
    const hasRef = data && (data.$ref || (data.type === 'array' && data.items?.$ref));
    if (!propertyId && !hasRef) {
      return errorResponse('Property must have either a library reference (propertyId) or a schema $ref');
    }

    const result = await client.query(
      `INSERT INTO apiome.class_properties (class_id, property_id, name, description, data, parent_id)
       VALUES ($1, $2, $3, $4, $5, $6)
       RETURNING ${CLASS_PROPERTY_COLUMNS}`,
      [classId, propertyId, name.trim(), description, JSON.stringify(data), parentId]
    );

    return successResponse({ classProperty: result.rows[0] });
  } catch (error: any) {
    // Handle unique constraint violation (duplicate name in same class under same parent)
    if (error.code === '23505') {
      return errorResponse('A property with this name already exists in this class');
    }
    return errorResponse(error.message);
  }
}

/**
 * Row to insert into apiome.class_properties. The id is supplied by the caller so the
 * full property tree (including parent links) can be flattened and inserted in a
 * single multi-row statement instead of one round-trip per property.
 */
export interface ClassPropertyInsert {
  id: string;
  classId: string;
  propertyId: string | null;
  name: string;
  description: string | null;
  data: any;
  parentId: string | null;
}

const CLASS_PROPERTIES_COLS = 7;
const CLASS_PROPERTIES_INSERT_HEAD =
  'INSERT INTO apiome.class_properties (id, class_id, property_id, name, description, data, parent_id) VALUES ';

function classPropertyValues(r: ClassPropertyInsert): any[] {
  return [r.id, r.classId, r.propertyId, r.name.trim(), r.description, JSON.stringify(r.data), r.parentId];
}

/**
 * Bulk-insert class properties in one (chunked) multi-row INSERT.
 *
 * #perf: replaces the per-property N+1 round-trips in writeClassWithProperties. The
 * caller pre-assigns each row's UUID (the id column defaults to uuid_generate_v4()
 * but accepts a supplied value), so parent/child links are resolved client-side and
 * the whole tree goes to the DB in a single statement. Rows are chunked to stay well
 * under the Postgres 65535 bound-parameter limit (7 cols/row → ~9362 rows max).
 *
 * The batch runs inside a SAVEPOINT so a failure (e.g. a duplicate name) can be
 * recovered without poisoning the surrounding transaction. On failure it rolls back
 * and retries row-by-row (each in its own savepoint), so one bad property is skipped
 * while the rest still import — preserving the graceful-degradation contract (#733).
 * Returns { inserted, failed: [{ name, error }] }; `failed` is only populated when
 * the per-row fallback ran.
 */
export async function addPropertiesToClassBatchTx(
  client: PoolClient,
  rows: ClassPropertyInsert[]
): Promise<string> {
  if (rows.length === 0) return successResponse({ inserted: 0, failed: [] });

  const CHUNK = 1000; // 1000 * 7 = 7000 params, far below the 65535 limit
  const SP = 'imp_props_batch';

  try {
    await client.query(`SAVEPOINT ${SP}`);
  } catch (error: any) {
    // Not inside a transaction (shouldn't happen on the import paths) — surface it.
    return errorResponse(error.message);
  }

  // Fast path: chunked multi-row inserts.
  try {
    let inserted = 0;
    for (let start = 0; start < rows.length; start += CHUNK) {
      const chunk = rows.slice(start, start + CHUNK);
      const params: any[] = [];
      const valueGroups = chunk.map((r, i) => {
        const b = i * CLASS_PROPERTIES_COLS;
        params.push(...classPropertyValues(r));
        return `($${b + 1}, $${b + 2}, $${b + 3}, $${b + 4}, $${b + 5}, $${b + 6}, $${b + 7})`;
      });
      const result = await client.query(
        CLASS_PROPERTIES_INSERT_HEAD + valueGroups.join(', '),
        params
      );
      inserted += result.rowCount ?? chunk.length;
    }
    await client.query(`RELEASE SAVEPOINT ${SP}`);
    return successResponse({ inserted, failed: [] });
  } catch (_batchError: any) {
    // Recover the transaction and retry row-by-row so a single bad row doesn't drop the
    // whole class (graceful degradation). This path only runs on the rare failure case.
    try {
      await client.query(`ROLLBACK TO SAVEPOINT ${SP}`);
      const failed: Array<{ name: string; error: string }> = [];
      let inserted = 0;
      const ROW_SP = 'imp_prop_row';
      for (const r of rows) {
        await client.query(`SAVEPOINT ${ROW_SP}`);
        try {
          await client.query(
            `${CLASS_PROPERTIES_INSERT_HEAD}($1, $2, $3, $4, $5, $6, $7)`,
            classPropertyValues(r)
          );
          await client.query(`RELEASE SAVEPOINT ${ROW_SP}`);
          inserted++;
        } catch (rowError: any) {
          await client.query(`ROLLBACK TO SAVEPOINT ${ROW_SP}`);
          failed.push({
            name: r.name,
            error:
              rowError?.code === '23505'
                ? 'A property with this name already exists in this class'
                : rowError?.message || 'insert failed',
          });
        }
      }
      await client.query(`RELEASE SAVEPOINT ${SP}`);
      return successResponse({ inserted, failed });
    } catch (recoverError: any) {
      return errorResponse(recoverError.message);
    }
  }
}

/** Row to insert into apiome.classes; the caller assigns `id` so its properties can name it. */
export interface ClassInsert {
  id: string;
  versionId: string;
  name: string;
  description: string | null;
  schema: any;
}

/**
 * Write a whole import's classes and their properties: one statement for the classes and one per
 * 5,000 properties, instead of about six statements per class (DBP-1.9, #7192).
 *
 * All or nothing: any row that cannot be written (a duplicate class name, a duplicate nested
 * property name) fails the statement. The caller wraps the call in a savepoint or transaction
 * and, on failure, writes class by class so one bad class is skipped and reported (#733).
 * Property rows must list a parent before its children.
 *
 * @param client The import's transaction client.
 * @param classes The classes.
 * @param properties Every class's properties, flattened.
 * @throws Error when a class has no name, or PostgreSQL rejects a row.
 */
export async function createClassesWithPropertiesBulkTx(
  client: PoolClient,
  classes: ClassInsert[],
  properties: ClassPropertyInsert[]
): Promise<void> {
  for (const cls of classes) {
    if (!cls.name || cls.name.trim().length === 0) throw new Error('Class name is required');
  }
  await bulkInsert(
    client,
    'classes',
    ['id', 'version_id', 'name', 'description', 'schema'],
    classes.map((c) => ({
      id: c.id,
      version_id: c.versionId,
      name: c.name.trim(),
      description: c.description,
      schema: c.schema,
    }))
  );
  await bulkInsert(
    client,
    'class_properties',
    ['id', 'class_id', 'property_id', 'name', 'description', 'data', 'parent_id'],
    properties.map((r) => ({
      id: r.id,
      class_id: r.classId,
      property_id: r.propertyId,
      name: r.name.trim(),
      description: r.description,
      data: r.data,
      parent_id: r.parentId,
    }))
  );
}

/** What an import expects of one class, for {@link verifyImportCountsTx}. */
export interface ExpectedClassCount {
  name: string;
  /** Properties at every depth. */
  properties: number;
  /** Whether the class schema carries a discriminator. */
  discriminator: boolean;
}

/**
 * Check an import in the database instead of reading it back (DBP-1.9, #7192): compare each
 * expected class's property count and discriminator with what the version holds, and return only
 * the names that differ. A clean import returns no rows, so nothing but the comparison's result
 * crosses the wire; the importer fetches the rows themselves only to explain a difference.
 *
 * @param client The import's client.
 * @param versionId The version just written.
 * @param expected One entry per imported class.
 * @returns `mismatched`: expected classes that are missing or differ; `extra`: live classes of
 *   the version the import did not expect (carried by a merge, usually).
 */
export async function verifyImportCountsTx(
  client: PoolClient,
  versionId: string,
  expected: ExpectedClassCount[]
): Promise<{ mismatched: string[]; extra: string[] }> {
  const result = await client.query(
    `WITH expected AS (
       SELECT name, properties, discriminator
         FROM jsonb_to_recordset($2::jsonb) AS e(name text, properties int, discriminator boolean)
     ), actual AS (
       SELECT c.name,
              (c.schema ? 'discriminator') AS discriminator,
              (SELECT count(*) FROM apiome.class_properties cp WHERE cp.class_id = c.id)::int AS properties
         FROM apiome.classes c
        WHERE c.version_id = $1 AND c.deleted_at IS NULL
     )
     SELECT COALESCE(e.name, a.name) AS name, (e.name IS NULL) AS extra
       FROM expected e
       FULL JOIN actual a ON a.name = e.name
      WHERE e.name IS NULL
         OR a.name IS NULL
         OR a.properties <> e.properties
         OR a.discriminator IS DISTINCT FROM e.discriminator`,
    [versionId, JSON.stringify(expected)]
  );
  const mismatched: string[] = [];
  const extra: string[] = [];
  for (const row of result.rows as Array<{ name: string; extra: boolean }>) {
    (row.extra ? extra : mismatched).push(String(row.name));
  }
  return { mismatched, extra };
}

/**
 * Get classes with properties and tags for a version (for verification)
 */
export async function getClassesWithPropertiesAndTagsTx(
  client: PoolClient,
  versionId: string
): Promise<string> {
  try {
    // Query 1: Get all classes for the version
    const classesResult = await client.query(
      `SELECT id, version_id, name, description, schema, enabled, canvas_metadata, created_at, updated_at
       FROM apiome.classes
       WHERE version_id = $1 AND deleted_at IS NULL
       ORDER BY name ASC`,
      [versionId]
    );

    const classes = classesResult.rows;

    if (classes.length === 0) {
      return JSON.stringify([]);
    }

    const classIds = classes.map((c: any) => c.id);

    // Query 2: Get all properties for all classes in one query
    const propertiesResult = await client.query(
      `SELECT cp.id, cp.class_id, cp.property_id, cp.name, cp.description, cp.data, cp.parent_id,
              p.id as property_source_id, p.name as property_source_name
       FROM apiome.class_properties cp
       LEFT JOIN apiome.properties p ON cp.property_id = p.id
       WHERE cp.class_id = ANY($1)
       ORDER BY cp.class_id, cp.parent_id NULLS FIRST, cp.name ASC`,
      [classIds]
    );

    // Query 3: Get all tags for all classes in one query
    const tagsResult = await client.query(
      `SELECT ct.id, ct.class_id, ct.tag_id, ct.created_at,
              t.name as tag_name, t.color as tag_color, t.description as tag_description,
              t.project_id
       FROM apiome.class_tags ct
       JOIN apiome.tags t ON ct.tag_id = t.id
       WHERE ct.class_id = ANY($1)
       ORDER BY ct.class_id, t.name ASC`,
      [classIds]
    );

    // Group properties by class_id
    const propertiesByClass = new Map<string, any[]>();
    for (const prop of propertiesResult.rows) {
      const classId = prop.class_id;
      if (!propertiesByClass.has(classId)) {
        propertiesByClass.set(classId, []);
      }
      propertiesByClass.get(classId)!.push(prop);
    }

    // Group tags by class_id
    const tagsByClass = new Map<string, any[]>();
    for (const tag of tagsResult.rows) {
      const classId = tag.class_id;
      if (!tagsByClass.has(classId)) {
        tagsByClass.set(classId, []);
      }
      tagsByClass.get(classId)!.push(tag);
    }

    // Combine classes with their properties and tags
    const classesWithData = classes.map((cls: any) => ({
      ...cls,
      properties: propertiesByClass.get(cls.id) || [],
      tags: tagsByClass.get(cls.id) || []
    }));

    return JSON.stringify(classesWithData);
  } catch (error: any) {
    console.error('Error bulk loading classes with properties and tags:', error);
    return JSON.stringify([]);
  }
}

