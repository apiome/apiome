import { sanitizeTeamParam } from '@lib/owners';
import { validatePassword } from '@lib/auth/password-policy';
import { isValidVersionBranchName } from '../version-branch-utils';
import { isValidVersionTagName } from '../version-tag-utils';
import { getPlanBlockMessageForNewProject, getPlanBlockMessageForNewVersion } from './plan-entitlements';
import { authorizeProjectAction } from './project-access';
import { getAuthSession } from '../auth/server-session';
import { normalizeApiKeyScopes } from '@/app/utils/apiKeyScopes';
import { AUTH_ERROR_CODES } from '../auth/account-resolution';
import { upsertCredentialAccountPassword } from './credential-account';
import { deleteProviderAccountRow, syncProviderAccountRow } from './provider-account';
import { bulkInsert } from './import-bulk';
import { loadDashboardStats } from './dashboard-stats-query';
import { TtlCache } from './ttl-cache';
import { PROJECT_COLUMNS, VERSION_COLUMNS, columnList } from './row-columns';
import {
  InvalidCursorError,
  MAX_UNPAGED_ROWS,
  clampListLimit,
  decodeKeyCursor,
  encodeKeyCursor,
  pageOf,
  withoutCursorColumns,
  type ListPageOptions,
} from './list-bounds';
import {
  KEYS_SETTING as TOKEN_KEYS_SETTING,
  sealToken,
  sealTokenOrNull,
  tokenEncryptionConfigured,
  unsealToken,
} from '../auth/linked-account-token-crypto';

const connectionPool = require('./db');
const bcrypt = require('bcrypt');
const crypto = require('crypto');

// Helper to standardize error responses
const errorResponse = (error: string) => JSON.stringify({ success: false, error });
const successResponse = (data: any = {}) => JSON.stringify({ success: true, ...data });

// Explicit projections (DBP-1.13, #7196). No statement in this file selects `*`: a new column —
// a password hash, a 1536-dimension embedding — must be asked for by name before it travels.

/** `apiome.users` as account resolution reads it. Never the `password` hash. */
const USER_IDENTITY_COLUMNS =
  'id, name, email, verified, enabled, created_at, updated_at, last_login_at';

/** `apiome.tenants` as `TenantRecord` (tenantsModel.ts) declares it. */
const TENANT_COLUMNS = [
  'id', 'name', 'description', 'slug', 'enabled', 'deleted_at', 'created_at', 'updated_at',
] as const;

/** `apiome.api_keys` as the key list shows it (`ApiKeyRecord`). Never `key_hash`. */
const API_KEY_LIST_COLUMNS =
  'id, tenant_id, name, description, key_prefix, scopes, last_used_at, expires_at, enabled, ' +
  'created_at, updated_at, created_by_user_id, kind, cli_login';

/**
 * The Published list's sort keys. `published_at DESC` has always drawn a missing timestamp
 * first; `infinity` keeps that order while giving the keyset comparison a value to compare.
 */
const PUBLISHED_SORT_PUBLISHED_AT = "COALESCE(v.published_at, 'infinity'::timestamptz)";
const PUBLISHED_SORT_CREATED_AT = "COALESCE(v.created_at, 'infinity'::timestamptz)";

/**
 * Reserved named layout used when a tenant admin pins a quick snapshot as the team default (#175).
 * Must match the client-side constant TEAM_QUICK_SNAPSHOT_PINNED_LAYOUT_NAME in quick-layout-snapshots.ts.
 */
const TEAM_QUICK_SNAPSHOT_PINNED_LAYOUT_NAME = 'Team default (quick snapshot)';

/** Strip BYTEA from layout rows before JSON serialization (Buffers are not JSON-safe). */
function layoutRowWithoutBinarySnapshot(row: any) {
  if (!row) return row;
  const { snapshot_image: _s, ...rest } = row;
  return rest;
}

/**
 * Look up a live user by email address. The input is canonicalized (trim/lowercase) and compared
 * case-insensitively so lookups match the V180 canonical storage (OLO-1.1: one email, one
 * account). Soft-deleted rows — including duplicates quarantined by the canonicalization
 * migration — never match.
 */
export const getUserByEmail = async (emailAddress: string) =>
  connectionPool.query(
    `SELECT ${USER_IDENTITY_COLUMNS} FROM apiome.users WHERE lower(email) = $1 AND deleted_at IS NULL`,
    [String(emailAddress ?? '').trim().toLowerCase()]
  );

export const getUserById = async (userId: string) =>
  connectionPool.query(
    `SELECT ${USER_IDENTITY_COLUMNS} FROM apiome.users WHERE id = $1 AND deleted_at IS NULL`,
    [userId]
  );

const emptyStats = {
  total_tenants: 0, admin_tenants: 0, total_projects: 0, created_projects: 0,
  total_versions: 0, created_versions: 0, published_versions: 0, total_classes: 0,
  total_properties: 0, total_class_properties: 0, last_activity: null
};

/**
 * How long Home's counters are served from memory before they are read again (DBP-1.15, #7198).
 * Documented on the Home page of the docs: a change can take up to this long to show in the counts.
 */
export const DASHBOARD_STATS_CACHE_MS = 60_000;

/** Readers whose counters are kept at once; the oldest is dropped beyond it. */
const DASHBOARD_STATS_CACHE_ENTRIES = 5_000;

/** The counters last read per user, as the JSON string the action returns. */
const dashboardStatsCache = new TtlCache<string>(DASHBOARD_STATS_CACHE_MS, DASHBOARD_STATS_CACHE_ENTRIES);

/**
 * Forget the cached counters — every reader's, or one reader's.
 *
 * @param userId The reader whose entry to drop; omitted drops every entry.
 */
export function clearDashboardStatsCache(userId?: string): void {
  if (userId === undefined) dashboardStatsCache.clear();
  else dashboardStatsCache.delete(userId);
}

/**
 * Home's and the launcher's counters for a user, across every workspace they belong to.
 *
 * Read through the per-revision count rollup (`./dashboard-stats-query.ts`) and then served from
 * memory for {@link DASHBOARD_STATS_CACHE_MS} (DBP-1.15, #7198): the counts do not depend on the
 * selected workspace, so the entry is per user. A failed read is not cached.
 *
 * @param userId The user, already checked against the session by the action wrapper.
 * @returns The counters as a JSON string; the zero counters when the read fails.
 */
export async function getDashboardStats(userId: string) {
  const cached = dashboardStatsCache.get(userId);
  if (cached !== undefined) return cached;
  try {
    const row = await loadDashboardStats((sql, params) => connectionPool.query(sql, params), userId);
    const payload = JSON.stringify(row ?? emptyStats);
    dashboardStatsCache.set(userId, payload);
    return payload;
  } catch (error: any) {
    console.error('Error fetching dashboard stats:', error);
    return JSON.stringify(emptyStats);
  }
}

export async function getRecentActivity(userId: string, limit: number = 10) {
  try {
    const result = await connectionPool.query(
      `SELECT * FROM (
        SELECT 'project' as type, p.id, p.name, p.description, p.created_at, t.name as tenant_name, t.slug as tenant_slug
        FROM apiome.projects p JOIN apiome.tenants t ON p.tenant_id = t.id
        WHERE p.creator_id = $1 AND p.deleted_at IS NULL
        UNION ALL
        SELECT 'version' as type, v.id, v.version_id as name, v.description, v.created_at, t.name as tenant_name, t.slug as tenant_slug
        FROM apiome.versions v JOIN apiome.projects p ON v.project_id = p.id JOIN apiome.tenants t ON p.tenant_id = t.id
        WHERE v.creator_id = $1 AND v.deleted_at IS NULL
        UNION ALL
        SELECT 'class' as type, c.id, c.name, c.description, c.created_at, t.name as tenant_name, t.slug as tenant_slug
        FROM apiome.classes c JOIN apiome.versions v ON c.version_id = v.id JOIN apiome.projects p ON v.project_id = p.id JOIN apiome.tenants t ON p.tenant_id = t.id
        WHERE p.creator_id = $1 AND c.deleted_at IS NULL AND v.deleted_at IS NULL
        UNION ALL
        SELECT 'property' as type, pr.id, pr.name, pr.description, pr.created_at, t.name as tenant_name, t.slug as tenant_slug
        FROM apiome.properties pr JOIN apiome.projects p ON pr.project_id = p.id JOIN apiome.tenants t ON p.tenant_id = t.id
        WHERE p.creator_id = $1 AND pr.deleted_at IS NULL
      ) activities ORDER BY created_at DESC LIMIT $2`,
      [userId, limit]
    );

    return JSON.stringify(result.rows);
  } catch (error: any) {
    console.error('Error fetching recent activity:', error);
    return JSON.stringify([]);
  }
}

/**
 * The live tenants a user belongs to or administers.
 *
 * A safety bound, not a page: at most `MAX_UNPAGED_ROWS` (1,000) tenants are read.
 *
 * @param userId The `apiome.users.id`.
 * @returns A JSON array of tenant rows (`TenantRecord`).
 */
export async function getTenantsForUser(userId: string) {
  const result = await connectionPool.query(
    `SELECT DISTINCT ${columnList(TENANT_COLUMNS, 'a')}
     FROM apiome.tenants a
     INNER JOIN (
       SELECT tenant_id FROM apiome.tenant_users WHERE user_id = $1
       UNION
       SELECT tenant_id FROM apiome.tenant_administrators WHERE user_id = $1
     ) access ON access.tenant_id = a.id
     WHERE a.deleted_at IS NULL
     LIMIT $2`,
    [userId, MAX_UNPAGED_ROWS]
  );
  return JSON.stringify(result.rows);
}

/**
 * Tenants where the user holds a *live* membership per the V121 lifecycle
 * (OLO-4.4, #4208): a `tenant_users` row with status `active` or `pending`,
 * or a legacy `tenant_administrators` entry (admins count as active).
 * Suspended memberships are excluded — a suspended row must neither route the
 * user into the tenant nor count as a membership for onboarding.
 *
 * @param userId The `apiome.users.id` to look up.
 * @returns JSON array of `{ id, name, status }` rows; when a user has both an
 *   admin entry and a member row, `active` wins over `pending`.
 */
export async function getTenantMembershipsForUser(userId: string) {
  const result = await connectionPool.query(
    `SELECT DISTINCT ON (a.id) a.id, a.name, access.status
     FROM apiome.tenants a
     INNER JOIN (
       SELECT tenant_id, status FROM apiome.tenant_users
        WHERE user_id = $1 AND status IN ('active', 'pending')
       UNION
       SELECT tenant_id, 'active' AS status FROM apiome.tenant_administrators WHERE user_id = $1
     ) access ON access.tenant_id = a.id
     WHERE a.deleted_at IS NULL
     ORDER BY a.id, access.status`,
    [userId]
  );
  return JSON.stringify(result.rows);
}

export async function getTenantById(tenantId: string) {
  const result = await connectionPool.query(
    'SELECT id, name, slug, description, enabled FROM apiome.tenants WHERE id = $1 AND deleted_at IS NULL',
    [tenantId]
  );
  return result.rows.length > 0 ? result.rows[0] : null;
}

/**
 * Whether a tenant slug is already in use (HIVE-4.3, #5297).
 *
 * The same question `createTenant` asks before inserting, exposed as a read so
 * a sign-up form can answer it before the reader presses the button. Soft-deleted
 * tenants do not hold their slug, matching the uniqueness rule the insert applies.
 *
 * Callers are responsible for shape-validating and normalizing the slug first
 * (`validateTenantSlug`), and for deciding who is allowed to ask — this function
 * is a plain lookup with no authorization of its own.
 *
 * @param slug Candidate slug, already trimmed and lowercased.
 * @returns True when a live tenant holds this slug.
 */
export async function isTenantSlugTaken(slug: string): Promise<boolean> {
  const normalized = String(slug ?? '').trim().toLowerCase();
  if (!normalized) return false;
  const result = await connectionPool.query(
    'SELECT 1 FROM apiome.tenants WHERE slug = $1 AND deleted_at IS NULL LIMIT 1',
    [normalized]
  );
  return (result.rowCount ?? 0) > 0;
}

/**
 * The `tenant_administrators` rows of one user, joined to the user.
 *
 * A safety bound, not a page: at most `MAX_UNPAGED_ROWS` (1,000) rows are read.
 *
 * @param userId The `apiome.users.id`.
 * @returns A JSON array of `{ id, tenant_id, user_id, name, email }`.
 */
export async function getTenantsAdministratedByUser(userId: string) {
  const result = await connectionPool.query(
    `SELECT ta.id, ta.tenant_id, ta.user_id, u.name, u.email
     FROM apiome.tenant_administrators ta
     INNER JOIN apiome.users u ON u.id = ta.user_id
     WHERE ta.user_id = $1
     LIMIT $2`,
    [userId, MAX_UNPAGED_ROWS]
  );
  return JSON.stringify(result.rows);
}

/** True when the user is in apiome.tenant_administrators for this tenant (source of truth for admin role). */
export async function isUserTenantAdministrator(userId: string, tenantId: string): Promise<boolean> {
  if (!String(userId ?? '').trim() || !String(tenantId ?? '').trim()) return false;
  const r = await connectionPool.query(
    `SELECT 1 FROM apiome.tenant_administrators WHERE user_id = $1 AND tenant_id = $2 LIMIT 1`,
    [userId, tenantId]
  );
  return (r.rowCount ?? 0) > 0;
}

/**
 * Prefer JWT is_tenant_admin; if false/missing, fall back to DB so API matches Versions dashboard effectiveIsAdmin
 * (session token can be stale after admin promotion).
 */
export async function resolveTenantAdminForSession(
  userId: string | undefined,
  tenantId: string | undefined,
  jwtIsTenantAdmin: boolean | undefined
): Promise<boolean> {
  if (jwtIsTenantAdmin) return true;
  if (!userId || !tenantId) return false;
  return isUserTenantAdministrator(userId, tenantId);
}

/**
 * The `tenant_users` rows of one tenant, joined to their users.
 *
 * A safety bound, not a page: at most `MAX_UNPAGED_ROWS` (1,000) members are read.
 *
 * @param tenantId The tenant.
 * @returns A JSON array of `{ id, tenant_id, user_id, name, email }`.
 */
export async function getTenantUsers(tenantId: string) {
  const result = await connectionPool.query(
    `SELECT a.id, a.tenant_id, a.user_id, b.name, b.email FROM apiome.tenant_users a, apiome.users b 
     WHERE b.id = a.user_id AND a.tenant_id = $1
     LIMIT $2`,
    [tenantId, MAX_UNPAGED_ROWS]);
  return JSON.stringify(result.rows);
}

export async function addTenantAdministrator(tenantId: string, userEmail: string) {
  try {
    const userResult = await connectionPool.query('SELECT id FROM apiome.users WHERE email = $1', [userEmail]);
    if (userResult.rowCount === 0) return errorResponse('User not found');

    const userId = userResult.rows[0].id;
    const existingAdmin = await connectionPool.query(
      'SELECT id FROM apiome.tenant_administrators WHERE tenant_id = $1 AND user_id = $2', [tenantId, userId]);
    if (existingAdmin.rowCount > 0) return errorResponse('User is already an administrator');

    await connectionPool.query('INSERT INTO apiome.tenant_administrators (tenant_id, user_id) VALUES ($1, $2)', [tenantId, userId]);

    // Ensure user is also in tenant_users
    const existingUser = await connectionPool.query(
      'SELECT id FROM apiome.tenant_users WHERE tenant_id = $1 AND user_id = $2', [tenantId, userId]);
    if (existingUser.rowCount === 0) {
      await connectionPool.query('INSERT INTO apiome.tenant_users (tenant_id, user_id) VALUES ($1, $2)', [tenantId, userId]);
    }

    return successResponse();
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

export async function addTenantUser(tenantId: string, userEmail: string) {
  try {
    const userResult = await connectionPool.query('SELECT id FROM apiome.users WHERE email = $1', [userEmail]);
    if (userResult.rowCount === 0) return errorResponse('User not found');

    const userId = userResult.rows[0].id;
    const existingUser = await connectionPool.query(
      'SELECT id FROM apiome.tenant_users WHERE tenant_id = $1 AND user_id = $2', [tenantId, userId]);
    if (existingUser.rowCount > 0) return errorResponse('User is already a member of this tenant');

    await connectionPool.query('INSERT INTO apiome.tenant_users (tenant_id, user_id) VALUES ($1, $2)', [tenantId, userId]);
    return successResponse();
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

export async function removeTenantAdministrator(adminRecordId: string) {
  try {
    await connectionPool.query('DELETE FROM apiome.tenant_administrators WHERE id = $1', [adminRecordId]);
    return successResponse();
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

export async function removeTenantUser(userRecordId: string) {
  try {
    await connectionPool.query('DELETE FROM apiome.tenant_users WHERE id = $1', [userRecordId]);
    return successResponse();
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

const slugRegex = /^[a-z0-9-]+$/;
const generateSlug = (name: string) =>
  name.toLowerCase().trim().replace(/[^\w\s-]/g, '').replace(/[\s_-]+/g, '-').replace(/^-+|-+$/g, '');

const validateSlug = (slug: string) => {
  if (!slugRegex.test(slug)) return 'Slug must contain only lowercase letters, numbers, and dashes';
  return null;
};

export async function updateTenant(tenantId: string, name: string, description: string, customSlug?: string) {
  try {
    if (!name?.trim()) return errorResponse('Tenant name cannot be empty');

    const slug = customSlug?.trim() || generateSlug(name);
    const slugError = validateSlug(slug);
    if (slugError) return errorResponse(slugError);

    const existingTenant = await connectionPool.query(
      'SELECT id FROM apiome.tenants WHERE slug = $1 AND id != $2', [slug, tenantId]);
    if (existingTenant.rowCount > 0) return errorResponse('A tenant with this slug already exists');

    await connectionPool.query(
      'UPDATE apiome.tenants SET name = $1, slug = $2, description = $3, updated_at = CURRENT_TIMESTAMP WHERE id = $4',
      [name.trim(), slug, description.trim(), tenantId]);
    return successResponse({ slug });
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

export async function updateUserName(userId: string, name: string) {
  try {
    if (!name?.trim()) return errorResponse('Name cannot be empty');
    await connectionPool.query('UPDATE apiome.users SET name = $1, updated_at = CURRENT_TIMESTAMP WHERE id = $2', [name.trim(), userId]);
    return successResponse();
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

/** Persists successful login time for the user (credentials or OAuth). Errors are logged only; login must not fail. */
export async function updateUserLastLoginAt(userId: string) {
  try {
    await connectionPool.query(
      'UPDATE apiome.users SET last_login_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = $1 AND deleted_at IS NULL',
      [userId]
    );
  } catch (error: any) {
    console.error('Error updating user last_login_at:', error);
  }
}

export async function getCurrentUserLastLoginAt() {
  try {
    const session = await getAuthSession();
    const userId = (session?.user as any)?.user_id;
    if (!userId) {
      return errorResponse('Unauthorized');
    }
    const result = await connectionPool.query(
      'SELECT last_login_at FROM apiome.users WHERE id = $1 AND deleted_at IS NULL',
      [userId]
    );
    if (!result.rowCount) {
      return errorResponse('User not found');
    }
    return successResponse({ lastLoginAt: result.rows[0].last_login_at });
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

export async function updateUserPassword(userId: string, currentPassword: string, newPassword: string) {
  try {
    const validationError = validatePassword(newPassword);
    if (validationError) return errorResponse(validationError);

    const userResult = await connectionPool.query('SELECT password FROM apiome.users WHERE id = $1', [userId]);
    if (userResult.rowCount === 0) return errorResponse('User not found');

    const isPasswordValid = await bcrypt.compare(currentPassword, userResult.rows[0].password);
    if (!isPasswordValid) return errorResponse('Current password is incorrect');

    const newPasswordHash = await bcrypt.hash(newPassword, 10);
    await connectionPool.query('UPDATE apiome.users SET password = $1, updated_at = CURRENT_TIMESTAMP WHERE id = $2', [newPasswordHash, userId]);
    // Mirror the new bcrypt hash into the Better Auth credential account row (OLO-10.5) so a cutover
    // to Better Auth authenticates against the just-changed password. Best-effort; users.password
    // above stays the authoritative rollback source.
    await upsertCredentialAccountPassword(userId, newPasswordHash);
    return successResponse();
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

// Project Management Functions

/**
 * @deprecated This function has been replaced with REST API calls.
 * Use `/api/projects` endpoint instead for fetching projects.
 * This function is kept for backward compatibility but should not be used in new code.
 * 
 * To fetch projects, use:
 * ```typescript
 * const response = await fetch('/api/projects');
 * const data = await response.json();
 * if (data.success && data.projects) {
 *   // Use data.projects
 * }
 * ```
 *
 * A safety bound, not a page: at most `MAX_UNPAGED_ROWS` (1,000) projects are read, newest first.
 */
export async function getProjectsForTenant(tenantId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT ${columnList(PROJECT_COLUMNS, 'p')}, u.name as creator_name, u.email as creator_email FROM apiome.projects p 
       LEFT JOIN apiome.users u ON p.creator_id = u.id WHERE p.tenant_id = $1 AND p.deleted_at IS NULL ORDER BY p.created_at DESC
       LIMIT $2`,
      [tenantId, MAX_UNPAGED_ROWS]);
    return JSON.stringify(result.rows);
  } catch (error: any) {
    return JSON.stringify([]);
  }
}

export async function createProject(tenantId: string, creatorId: string, name: string, description: string, slug: string, metadata?: any) {
  try {
    if (!name?.trim()) return errorResponse('Project name is required');
    if (!slug?.trim()) return errorResponse('Project slug is required');
    const slugError = validateSlug(slug.trim());
    if (slugError) return errorResponse(slugError);

    // A server action is a public endpoint: the caller must hold projects:create in their *current*
    // tenant, and may only create there and as themselves (see `project-access.ts`).
    const access = await authorizeProjectAction('create');
    if (!access.ok) return errorResponse(access.error);
    const sessionUserId = access.userId;
    if (sessionUserId !== creatorId || access.tenantId !== tenantId) return errorResponse('Unauthorized');

    const planErr = await getPlanBlockMessageForNewProject(sessionUserId);
    if (planErr) return errorResponse(planErr);

    const result = await connectionPool.query(
      `INSERT INTO apiome.projects (tenant_id, creator_id, name, description, slug, metadata) VALUES ($1, $2, $3, $4, $5, $6) RETURNING ${columnList(PROJECT_COLUMNS)}`,
      [tenantId, creatorId, name.trim(), description?.trim() || null, slug.trim().toLowerCase(), metadata ? JSON.stringify(metadata) : '{}']);
    return successResponse({ project: result.rows[0] });
  } catch (error: any) {
    if (error.code === '23505') return errorResponse('A project with this slug already exists in this tenant');
    return errorResponse(error.message);
  }
}

/**
 * Save the Edit project dialog.
 *
 * @param publicPayloadCheck - Whether anonymous readers may check a payload against the project's
 *   published, public versions (SCT-7.5, #7416); left out, the switch keeps its value.
 */
export async function updateProject(projectId: string, name: string, description: string, slug: string, enabled: boolean, metadata?: any, publicPayloadCheck?: boolean) {
  try {
    if (!name?.trim()) return errorResponse('Project name is required');
    if (!slug?.trim()) return errorResponse('Project slug is required');
    const slugError = validateSlug(slug.trim());
    if (slugError) return errorResponse(slugError);

    const access = await authorizeProjectAction('edit', projectId);
    if (!access.ok) return errorResponse(access.error);

    await connectionPool.query(
      `UPDATE apiome.projects SET name = $1, description = $2, slug = $3, enabled = $4, metadata = $5, public_payload_check = COALESCE($8::boolean, public_payload_check), updated_at = CURRENT_TIMESTAMP WHERE id = $6 AND tenant_id = $7 AND deleted_at IS NULL`,
      [name.trim(), description?.trim() || null, slug.trim().toLowerCase(), enabled, metadata ? JSON.stringify(metadata) : '{}', projectId, access.tenantId, publicPayloadCheck ?? null]);
    return successResponse();
  } catch (error: any) {
    if (error.code === '23505') return errorResponse('A project with this slug already exists in this tenant');
    return errorResponse(error.message);
  }
}

export async function deleteProject(projectId: string) {
  try {
    const access = await authorizeProjectAction('delete', projectId);
    if (!access.ok) return errorResponse(access.error);
    await connectionPool.query(
      `UPDATE apiome.projects SET pre_delete_enabled = enabled, enabled = false, deleted_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP WHERE id = $1 AND tenant_id = $2 AND deleted_at IS NULL`,
      [projectId, access.tenantId]);
    return successResponse();
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

export async function restoreProject(projectId: string) {
  try {
    // Restore is an edit, as apiome-rest's restore route enforces (projects:edit).
    const access = await authorizeProjectAction('edit', projectId);
    if (!access.ok) return errorResponse(access.error);
    const result = await connectionPool.query(
      // A project staged by an import awaiting approval also has deleted_at set (DBP-1.9, #7192):
      // only accepting the import may make it visible, so it is not a project to restore.
      `UPDATE apiome.projects p SET deleted_at = NULL, enabled = COALESCE(pre_delete_enabled, TRUE), pre_delete_enabled = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = $1 AND tenant_id = $2 AND deleted_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM apiome.versions sv WHERE sv.project_id = p.id AND sv.import_pending_at IS NOT NULL)`,
      [projectId, access.tenantId]
    );
    if (!result.rowCount) {
      return errorResponse('Project not found or not deleted');
    }
    return successResponse();
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

export async function permanentDeleteProject(projectId: string) {
  try {
    const access = await authorizeProjectAction('delete', projectId);
    if (!access.ok) return errorResponse(access.error);
    // Begin transaction to ensure all related data is deleted atomically
    const client = await connectionPool.connect();
    try {
      await client.query('BEGIN');

      // Get all version IDs for this project
      const versionsResult = await client.query(
        `SELECT id FROM apiome.versions WHERE project_id = $1`,
        [projectId]
      );
      const versionIds = versionsResult.rows.map((row: any) => row.id);

      if (versionIds.length > 0) {
        // Get all class IDs for these versions
        const classesResult = await client.query(
          `SELECT id FROM apiome.classes WHERE version_id = ANY($1)`,
          [versionIds]
        );
        const classIds = classesResult.rows.map((row: any) => row.id);

        if (classIds.length > 0) {
          // shared_path_response.class_id -> classes ON DELETE SET NULL. Rows that only defined
          // schema via class_id would have all of (class_id, inline_schema, data) null after the
          // FK update and violate check_response_schema_defined. Ensure legacy `data` is set first.
          await client.query(
            `UPDATE apiome.shared_path_response
             SET data = COALESCE(data, '{}'::jsonb)
             WHERE class_id = ANY($1::uuid[])
               AND data IS NULL
               AND inline_schema IS NULL`,
            [classIds]
          );

          // Same pattern: request body content uses class_id OR inline_schema (request_body_content_schema_check).
          await client.query(
            `UPDATE apiome.shared_path_request_body_content
             SET inline_schema = COALESCE(
               inline_schema,
               '{"type":"object","properties":[]}'::jsonb
             )
             WHERE class_id = ANY($1::uuid[])
               AND inline_schema IS NULL`,
            [classIds]
          );

          // Delete all class_properties for these classes
          await client.query(
            `DELETE FROM apiome.class_properties WHERE class_id = ANY($1)`,
            [classIds]
          );

          // Delete all classes for these versions
          await client.query(
            `DELETE FROM apiome.classes WHERE version_id = ANY($1)`,
            [versionIds]
          );
        }

        // Delete all versions for this project
        await client.query(
          `DELETE FROM apiome.versions WHERE project_id = $1`,
          [projectId]
        );
      }

      // Delete all properties directly linked to the project
      await client.query(
        `DELETE FROM apiome.properties WHERE project_id = $1`,
        [projectId]
      );

      // Finally, delete the project itself
      await client.query(
        `DELETE FROM apiome.projects WHERE id = $1`,
        [projectId]
      );

      await client.query('COMMIT');
      return successResponse();
    } catch (error: any) {
      await client.query('ROLLBACK');
      throw error;
    } finally {
      client.release();
    }
  } catch (error: any) {
    return errorResponse(error.message);
  }
}

// Version Management Functions

/**
 * @deprecated This function has been replaced by REST API calls.
 * Use `/api/versions?projectId=${projectId}` endpoint instead.
 * 
 * Example:
 * const response = await fetch(`/api/versions?projectId=${projectId}`);
 * const data = await response.json();
 * if (data.success && data.versions) {
 *   // Use data.versions
 * }
 * 
 * This function is kept for backward compatibility and testing purposes only.
 *
 * A safety bound, not a page: at most `MAX_UNPAGED_ROWS` (1,000) versions are read, newest
 * first. The search columns (`mcp_public_embedding`, `mcp_public_doc_tsv`) are never selected.
 */
export async function getVersionsForProject(projectId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT ${columnList(VERSION_COLUMNS, 'v')}, u.name as creator_name, u.email as creator_email FROM apiome.versions v 
       LEFT JOIN apiome.users u ON v.creator_id = u.id WHERE v.project_id = $1 AND v.deleted_at IS NULL ORDER BY v.created_at DESC
       LIMIT $2`,
      [projectId, MAX_UNPAGED_ROWS]);
    return JSON.stringify(result.rows);
  } catch (error: any) {
    return JSON.stringify([]);
  }
}

export async function getLatestVersionForProject(projectId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT version_id FROM apiome.versions WHERE project_id = $1 AND deleted_at IS NULL ORDER BY created_at DESC LIMIT 1`,
      [projectId]);
    return result.rowCount > 0 ? result.rows[0].version_id : null;
  } catch (error: any) {
    return null;
  }
}

/**
 * Get a version by its record id (UUID). Returns id and version_id string for use in sub-version creation (#590).
 */
export async function getVersionById(versionRecordId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT id, version_id FROM apiome.versions WHERE id = $1 AND deleted_at IS NULL`,
      [versionRecordId]
    );
    if (result.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Version not found' });
    }
    const row = result.rows[0];
    return JSON.stringify({ success: true, id: row.id, version_id: row.version_id });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

const parseSemanticVersion = (version: string) => {
  const match = version.match(/^(\d+)\.(\d+)\.(\d+)$/);
  return match ? { major: parseInt(match[1], 10), minor: parseInt(match[2], 10), patch: parseInt(match[3], 10) } : null;
};

/** Accept X.Y.Z or X.Y.Z with prerelease (e.g. 1.0.0b, 1.0.0-beta). Used for createVersion when allowing sub-versions (#590). */
const parseSemanticVersionWithPrerelease = (version: string) => {
  const strict = parseSemanticVersion(version);
  if (strict) return true;
  const withPrerelease = version.match(/^(\d+)\.(\d+)\.(\d+)([-a-zA-Z0-9.]*)$/);
  return withPrerelease != null && withPrerelease[4].length > 0;
};

/**
 * Derive base numeric version (X.Y.Z) from a version string that may include prerelease (e.g. 1.0.0b -> 1.0.0).
 */
const getBaseVersion = (version: string): string => {
  const parsed = parseSemanticVersion(version);
  if (parsed) return `${parsed.major}.${parsed.minor}.${parsed.patch}`;
  const match = version.match(/^(\d+)\.(\d+)\.(\d+)/);
  return match ? `${match[1]}.${match[2]}.${match[3]}` : '0.1.0';
};

/**
 * Create a sub-version identifier from a base version (e.g. 1.0.0 + "b" -> 1.0.0b). Used for "import as new version" (#590).
 * Async to satisfy Server Actions (file has 'use server').
 */
export async function bumpPrereleaseVersion(baseVersionId: string, suffix: string): Promise<string> {
  const base = getBaseVersion(baseVersionId);
  const s = (suffix || 'b').trim().replace(/^[-.]/, '');
  return s ? `${base}${s}` : `${base}b`;
}

const bumpMinorVersion = (version: string) => {
  const parsed = parseSemanticVersion(version);
  return parsed ? `${parsed.major}.${parsed.minor + 1}.0` : '0.1.0';
};

const bumpPatchVersion = (version: string) => {
  const parsed = parseSemanticVersion(version);
  return parsed ? `${parsed.major}.${parsed.minor}.${parsed.patch + 1}` : '0.1.0';
};

export async function copyClassesFromVersion(sourceVersionId: string, targetVersionId: string) {
  try {
    // Copy all classes from source version to target version (including canvas_metadata for layout preservation)
    const result = await connectionPool.query(
      `INSERT INTO apiome.classes (version_id, name, description, schema, enabled, canvas_metadata)
       SELECT $1, name, description, schema, enabled, canvas_metadata
       FROM apiome.classes
       WHERE version_id = $2 AND deleted_at IS NULL
       RETURNING id, name`,
      [targetVersionId, sourceVersionId]
    );

    const copiedClasses = result.rows;

    // For each copied class, copy its properties
    for (const copiedClass of copiedClasses) {
      // Find the original class by name in the source version
      const originalClassResult = await connectionPool.query(
        `SELECT id FROM apiome.classes
         WHERE version_id = $1 AND name = $2 AND deleted_at IS NULL`,
        [sourceVersionId, copiedClass.name]
      );

      if (originalClassResult.rowCount > 0) {
        const originalClassId = originalClassResult.rows[0].id;
        const newClassId = copiedClass.id;

        // Copy all class properties (including parent_id for nested properties)
        // We need to map old property IDs to new ones to maintain parent-child relationships

        // First, get all properties from the original class
        const originalPropertiesResult = await connectionPool.query(
          `SELECT id, property_id, name, description, data, parent_id
           FROM apiome.class_properties
           WHERE class_id = $1`,
          [originalClassId]
        );

        const oldToNewIdMap = new Map<string, string>();
        const allProperties = originalPropertiesResult.rows;
        const processedIds = new Set<string>();

        // Recursive function to copy properties level by level (breadth-first)
        // This ensures parent properties are created before their children
        const copyPropertiesRecursively = async (parentId: string | null) => {
          // Find all properties with the given parent_id
          const propsAtThisLevel = allProperties.filter(
            (p: any) => (p.parent_id === parentId || (p.parent_id === null && parentId === null)) && !processedIds.has(p.id)
          );

          // Copy each property at this level
          for (const prop of propsAtThisLevel) {
            // Resolve the new parent_id (will be null for top-level, or mapped ID for nested)
            const newParentId = prop.parent_id ? oldToNewIdMap.get(prop.parent_id) || null : null;

            // Insert the property with the updated parent_id
            const insertResult = await connectionPool.query(
              `INSERT INTO apiome.class_properties (class_id, property_id, name, description, data, parent_id)
               VALUES ($1, $2, $3, $4, $5, $6)
               RETURNING id`,
              [newClassId, prop.property_id, prop.name, prop.description, prop.data, newParentId]
            );

            // Map the old property ID to the new one
            const newId = insertResult.rows[0].id;
            oldToNewIdMap.set(prop.id, newId);
            processedIds.add(prop.id);

            // Recursively copy children of this property
            await copyPropertiesRecursively(prop.id);
          }
        };

        // Start with top-level properties (parent_id = null)
        await copyPropertiesRecursively(null);
      }
    }

    return JSON.stringify({ success: true, copiedCount: copiedClasses.length });
  } catch (error: any) {
    console.error('Error copying classes from version:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function createVersion(projectId: string, creatorId: string, versionId: string | null, description: string, changeLog: string, sourceVersionId?: string | null, bumpStrategy?: 'patch' | 'minor') {
  try {
    let finalVersionId = versionId;

    // If no version ID provided, auto-generate by bumping the latest version
    if (!finalVersionId || finalVersionId.trim().length === 0) {
      const latestVersion = await getLatestVersionForProject(projectId);
      if (latestVersion) {
        // Use the provided bump strategy, default to 'patch' if not specified
        finalVersionId = (bumpStrategy === 'minor')
          ? bumpMinorVersion(latestVersion)
          : bumpPatchVersion(latestVersion);
      } else {
        finalVersionId = '0.1.0';
      }
    }

    // Validate semantic versioning format (X.Y.Z or X.Y.Z with prerelease, e.g. 1.0.0b)
    if (!parseSemanticVersion(finalVersionId) && !parseSemanticVersionWithPrerelease(finalVersionId)) {
      return JSON.stringify({ success: false, error: 'Version ID must follow semantic versioning format (e.g., 1.0.0 or 1.0.0b)' });
    }

    const session = await getAuthSession();
    const sessionUserId = (session?.user as any)?.user_id;
    if (!sessionUserId) return JSON.stringify({ success: false, error: 'Unauthorized' });
    if (sessionUserId !== creatorId) return JSON.stringify({ success: false, error: 'Unauthorized' });

    const planErr = await getPlanBlockMessageForNewVersion(sessionUserId);
    if (planErr) return JSON.stringify({ success: false, error: planErr });

    const result = await connectionPool.query(
      `INSERT INTO apiome.versions (project_id, creator_id, version_id, description, change_log)
       VALUES ($1, $2, $3, $4, $5)
       RETURNING ${columnList(VERSION_COLUMNS)}`,
      [projectId, creatorId, finalVersionId.trim(), description?.trim() || null, changeLog?.trim() || null]
    );

    const newVersion = result.rows[0];

    // If a source version was provided, copy its classes and properties
    if (sourceVersionId && sourceVersionId.trim().length > 0) {
      const copyResult = await copyClassesFromVersion(sourceVersionId, newVersion.id);
      const copyResponse = JSON.parse(copyResult);

      if (!copyResponse.success) {
        // If copy fails, still return success but include warning
        return JSON.stringify({
          success: true,
          version: newVersion,
          copyWarning: copyResponse.error
        });
      }

      return JSON.stringify({
        success: true,
        version: newVersion,
        copiedClasses: copyResponse.copiedCount
      });
    }

    return JSON.stringify({ success: true, version: newVersion });
  } catch (error: any) {
    if (error.code === '23505') { // Unique constraint violation
      return JSON.stringify({ success: false, error: 'A version with this ID already exists for this project' });
    }
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function updateVersion(versionRecordId: string, description: string, changeLog: string, enabled: boolean) {
  try {
    // Check if version is published (frozen)
    const versionCheck = await connectionPool.query(
      'SELECT published FROM apiome.versions WHERE id = $1 AND deleted_at IS NULL',
      [versionRecordId]
    );

    if (versionCheck.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Version not found' });
    }

    if (versionCheck.rows[0].published) {
      return JSON.stringify({ success: false, error: 'Cannot edit a published version. Published versions are frozen.' });
    }

    await connectionPool.query(
      `UPDATE apiome.versions 
       SET description = $1, change_log = $2, enabled = $3, updated_at = CURRENT_TIMESTAMP
       WHERE id = $4 AND deleted_at IS NULL`,
      [description?.trim() || null, changeLog?.trim() || null, enabled, versionRecordId]
    );

    return JSON.stringify({ success: true });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function publishVersion(versionRecordId: string, userId: string, visibility: 'public' | 'private' = 'private') {
  try {
    const visibilityValue = visibility === 'public' ? 'public' : 'private';
    const result = await connectionPool.query(
      `UPDATE apiome.versions v
       SET published = true, published_at = CURRENT_TIMESTAMP, visibility = $3, updated_at = CURRENT_TIMESTAMP
       WHERE v.id = $1
         AND v.deleted_at IS NULL
         AND (
           v.creator_id = $2
           OR EXISTS (
             SELECT 1
             FROM apiome.projects p
             JOIN apiome.tenant_administrators ta ON ta.tenant_id = p.tenant_id
             WHERE p.id = v.project_id
               AND ta.user_id = $2
           )
         )`,
      [versionRecordId, userId, visibilityValue]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Only the version owner or a tenant administrator can publish this version' });
    }

    return JSON.stringify({ success: true });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function unpublishVersion(versionRecordId: string, userId: string) {
  try {
    const result = await connectionPool.query(
      `UPDATE apiome.versions v
       SET published = false, published_at = NULL, updated_at = CURRENT_TIMESTAMP
       WHERE v.id = $1
         AND v.deleted_at IS NULL
         AND (
           v.creator_id = $2
           OR EXISTS (
             SELECT 1
             FROM apiome.projects p
             JOIN apiome.tenant_administrators ta ON ta.tenant_id = p.tenant_id
             WHERE p.id = v.project_id
               AND ta.user_id = $2
           )
         )`,
      [versionRecordId, userId]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Only the version owner or a tenant administrator can unpublish this version' });
    }

    return JSON.stringify({ success: true });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

/**
 * Every published, undeleted revision in one tenant, newest publication first.
 *
 * Returns a JSON envelope rather than a bare array (HIVE-8.1, #5327): the previous shape
 * reported a failed query as `[]`, so a database outage reached the Published screen as
 * "you have not published anything yet" — the one sentence guaranteed to be wrong at that
 * moment. The screen now draws the read's failure as the table's error state, with a retry.
 *
 * Each row carries its project's `owner` (CDG-2.4): the confirmed owner team, else the first
 * suggestion, in the shape apiome-rest's list envelopes use — a published version is owned by the
 * project it belongs to. `team` narrows the read, in SQL, to projects that team owns.
 *
 * The list is paged (DBP-1.13, #7196): one call reads at most `MAX_LIST_ROWS` (200) revisions —
 * `DEFAULT_LIST_ROWS` (50) when no `limit` is named — and answers whether more exist. The order
 * is the one the screen has always drawn, with `id` as the final tie-breaker so a cursor names
 * exactly one position: `published_at DESC, created_at DESC, id DESC`.
 *
 * @param tenantId The workspace's id.
 * @param team A team slug to filter by, or `null` / omitted for every owner.
 * @param options `limit` and the previous page's `cursor`.
 * @returns `{"success": true, "versions": [...], "hasMore": boolean, "nextCursor": string | null}`,
 *   or `{"success": false, "error": "..."}` (a cursor this list did not issue is an error).
 */
export async function getPublishedVersionsForTenant(
  tenantId: string,
  team: string | null = null,
  options: ListPageOptions = {}
) {
  try {
    const limit = clampListLimit(options?.limit);
    const params: unknown[] = [tenantId, sanitizeTeamParam(team)];
    let cursorSql = '';
    if (options?.cursor) {
      const key = decodeKeyCursor(options.cursor, 3);
      if (!key.every((value) => typeof value === 'string' && value)) {
        throw new InvalidCursorError('cursor does not match this list');
      }
      params.push(...key);
      cursorSql = `AND (${PUBLISHED_SORT_PUBLISHED_AT}, ${PUBLISHED_SORT_CREATED_AT}, v.id)
               < ($3::timestamptz, $4::timestamptz, $5::uuid)`;
    }
    params.push(limit + 1);
    const result = await connectionPool.query(
      `SELECT 
        v.id,
        v.version_id,
        v.description,
        v.visibility,
        v.published_at,
        v.created_at,
        v.mock_enabled,
        -- The imported format (#5729, XPC-1.1): a GraphQL version's Mock cell points at its
        -- /graphql endpoint instead of the REST base URL.
        v.source_format,
        -- Whether the version's hosted mock is bound to a Kafka broker (#5735, XPC-2.1): an AsyncAPI
        -- version's Mock cell says "no broker bound" when it is served over WebSocket/SSE only.
        EXISTS (
          SELECT 1 FROM apiome.mock_broker_bindings bb
          WHERE bb.version_id = v.id AND bb.protocol = 'kafka'
        ) AS mock_broker_bound,
        -- Revision JSON (#507, #748, V076): the Published surface reads lifecycle,
        -- deprecated and sunsetAt out of it to draw the Deprecated pill (HIVE-8.1, #5327).
        v.metadata,
        p.id as project_id,
        p.name as project_name,
        p.slug as project_slug,
        t.id as tenant_id,
        t.name as tenant_name,
        t.slug as tenant_slug,
        u.name as creator_name,
        u.email as creator_email,
        own.owner,
        -- The sort key as text, for the cursor: a JS Date would drop the microseconds.
        ${PUBLISHED_SORT_PUBLISHED_AT}::text AS cursor_published_at,
        ${PUBLISHED_SORT_CREATED_AT}::text AS cursor_created_at
       FROM apiome.versions v
       JOIN apiome.projects p ON v.project_id = p.id
       JOIN apiome.tenants t ON p.tenant_id = t.id
       LEFT JOIN apiome.users u ON v.creator_id = u.id
       -- The project's owner (CDG-2.4), shaped as apiome-rest's owner_envelope_join shapes it.
       LEFT JOIN LATERAL (
         SELECT jsonb_build_object(
                  'team', jsonb_build_object('id', ot.id::text, 'slug', ot.slug, 'name', ot.name),
                  'status', eo.status,
                  'source', eo.source
                ) AS owner
         FROM apiome.entity_owners eo
         JOIN apiome.teams ot ON ot.id = eo.team_id AND ot.deleted_at IS NULL
         WHERE eo.tenant_id = p.tenant_id AND eo.entity_id = p.id
           AND eo.entity_kind IN ('project', 'catalog_item')
         ORDER BY (eo.status = 'confirmed') DESC, eo.created_at, eo.id
         LIMIT 1
       ) own ON TRUE
       WHERE p.tenant_id = $1 
         AND v.published = true 
         AND v.deleted_at IS NULL
         AND p.deleted_at IS NULL
         AND t.deleted_at IS NULL
         AND ($2::text IS NULL OR own.owner->'team'->>'slug' = $2::text)
         ${cursorSql}
       ORDER BY ${PUBLISHED_SORT_PUBLISHED_AT} DESC, ${PUBLISHED_SORT_CREATED_AT} DESC, v.id DESC
       LIMIT $${params.length}`,
      params
    );

    const page = pageOf(result.rows as Record<string, unknown>[], limit, (row) =>
      encodeKeyCursor([row.cursor_published_at, row.cursor_created_at, row.id])
    );
    return JSON.stringify({
      success: true,
      versions: page.items.map((row) =>
        withoutCursorColumns(row, ['cursor_published_at', 'cursor_created_at'])
      ),
      hasMore: page.hasMore,
      nextCursor: page.nextCursor,
    });
  } catch (error: any) {
    if (error instanceof InvalidCursorError) {
      return JSON.stringify({ success: false, error: 'Invalid cursor' });
    }
    console.error('Error fetching published versions:', error);
    return JSON.stringify({ success: false, error: error?.message ?? 'Unknown database error' });
  }
}

/**
 * Flip one published revision between `public` and `private`.
 *
 * A statement that matched no row is reported as a failure (HIVE-8.1, #5327), not as a
 * success: the revision was deleted or unpublished under the reader, and answering "done" to
 * a change that did not happen leaves the table showing a visibility the database does not
 * hold.
 *
 * @param versionRecordId The `versions.id` UUID.
 * @param visibility The visibility to move to.
 * @returns `{"success": true}`, or `{"success": false, "error": "..."}`.
 */
export async function updateVersionVisibility(versionRecordId: string, visibility: 'public' | 'private') {
  try {
    const result = await connectionPool.query(
      `UPDATE apiome.versions
       SET visibility = $1, updated_at = CURRENT_TIMESTAMP
       WHERE id = $2 AND deleted_at IS NULL AND published = true`,
      [visibility, versionRecordId]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({
        success: false,
        error: 'This version is no longer published, so its visibility cannot be changed.',
      });
    }

    return JSON.stringify({ success: true });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

async function insertVersionProtectionAudit(input: {
  tenantId: string;
  projectId: string | null;
  actorId: string | null;
  action: string;
  resourceType: string;
  resourceId: string;
  outcome: 'denied' | 'allowed' | 'policy_change';
  detail?: Record<string, unknown> | null;
}) {
  try {
    await connectionPool.query(
      `INSERT INTO apiome.version_protection_audit
        (tenant_id, project_id, actor_id, action, resource_type, resource_id, outcome, detail)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)`,
      [
        input.tenantId,
        input.projectId,
        input.actorId,
        input.action,
        input.resourceType,
        input.resourceId,
        input.outcome,
        input.detail ? JSON.stringify(input.detail) : null,
      ]
    );
  } catch (e) {
    console.error('insertVersionProtectionAudit:', e);
  }
}

export async function deleteVersion(versionRecordId: string) {
  try {
    const session = await getAuthSession();
    const userId = (session?.user as { user_id?: string })?.user_id;
    const tenantId = (session?.user as { current_tenant_id?: string })?.current_tenant_id;
    if (!userId || !tenantId) {
      return JSON.stringify({ success: false, error: 'Unauthorized', code: 'UNAUTHORIZED' });
    }
    // A tenant administrator may delete anyone's revision, and a locked one. The session carries
    // no admin flag, so ask the table apiome-rest's own creator-or-admin checks read (RC6-H5,
    // #6212) — only when the answer matters.
    let tenantAdmin: boolean | undefined;
    const isTenantAdmin = async () => {
      tenantAdmin ??=
        (
          await connectionPool.query(
            'SELECT 1 FROM apiome.tenant_administrators WHERE tenant_id = $1 AND user_id = $2 LIMIT 1',
            [tenantId, userId]
          )
        ).rows.length > 0;
      return tenantAdmin;
    };

    const row = await connectionPool.query(
      `SELECT v.id, v.creator_id, v.revision_locked, v.project_id
       FROM apiome.versions v
       JOIN apiome.projects p ON v.project_id = p.id
       WHERE v.id = $1 AND v.deleted_at IS NULL AND p.tenant_id = $2 AND p.deleted_at IS NULL`,
      [versionRecordId, tenantId]
    );
    if (row.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Version not found' });
    }
    const v = row.rows[0] as {
      id: string;
      creator_id: string | null;
      revision_locked: boolean;
      project_id: string;
    };

    const mayManage = v.creator_id === userId || (await isTenantAdmin());
    if (!mayManage) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId: v.project_id,
        actorId: userId,
        action: 'version.delete',
        resourceType: 'version',
        resourceId: versionRecordId,
        outcome: 'denied',
        detail: { reason: 'not_owner_or_admin' },
      });
      return JSON.stringify({
        success: false,
        error: 'Only the version creator or a tenant admin can delete this version',
        code: 'FORBIDDEN',
      });
    }

    if (v.revision_locked && !(await isTenantAdmin())) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId: v.project_id,
        actorId: userId,
        action: 'version.delete',
        resourceType: 'version',
        resourceId: versionRecordId,
        outcome: 'denied',
        detail: { reason: 'revision_locked' },
      });
      return JSON.stringify({
        success: false,
        error: 'This revision is locked by policy and cannot be deleted',
        code: 'REVISION_LOCKED',
      });
    }

    const upd = await connectionPool.query(
      `UPDATE apiome.versions
       SET deleted_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
       WHERE id = $1 AND deleted_at IS NULL`,
      [versionRecordId]
    );
    if ((upd.rowCount ?? 0) === 0) {
      return JSON.stringify({ success: false, error: 'Version not found or already deleted', code: 'NOT_FOUND' });
    }

    if (v.revision_locked && (await isTenantAdmin())) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId: v.project_id,
        actorId: userId,
        action: 'version.delete',
        resourceType: 'version',
        resourceId: versionRecordId,
        outcome: 'allowed',
        detail: { reason: 'admin_override_locked_revision' },
      });
    }

    return JSON.stringify({ success: true });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

// Property Management Functions
// NOTE: Property CRUD operations have been moved to REST API endpoints.
// Use /api/properties/[projectId] for GET and POST operations.
// Use /api/properties/[projectId]/[propertyId] for GET, PUT, and DELETE operations.

// Class Management Functions

/**
 * Bulk load all classes with their properties and tags for a version.
 * This is much more efficient than loading properties/tags one class at a time.
 * Uses 3 queries instead of 2N+1 queries (where N is number of classes).
 */
export async function getClassesWithPropertiesAndTags(versionId: string) {
  try {
    // Query 1: Get all classes for the version
    const classesResult = await connectionPool.query(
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
    // Include p.data as property_source_data to get the original type/constraint definitions
    const propertiesResult = await connectionPool.query(
      `SELECT cp.id, cp.class_id, cp.property_id, cp.name, cp.description, cp.data, cp.parent_id,
              p.id as property_source_id, p.name as property_source_name, p.data as property_source_data
       FROM apiome.class_properties cp
       LEFT JOIN apiome.properties p ON cp.property_id = p.id
       WHERE cp.class_id = ANY($1)
       ORDER BY cp.class_id, cp.parent_id NULLS FIRST, cp.name ASC`,
      [classIds]
    );

    // Query 3: Get all tags for all classes in one query
    const tagsResult = await connectionPool.query(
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

/**
 * Fetch a single class by ID with its properties and tags.
 * This is more efficient than fetching all classes when only one class needs to be updated.
 */
export async function getClassWithPropertiesAndTags(classId: string) {
  try {
    // Query 1: Get the class
    const classResult = await connectionPool.query(
      `SELECT id, version_id, name, description, schema, enabled, canvas_metadata, created_at, updated_at
       FROM apiome.classes
       WHERE id = $1 AND deleted_at IS NULL`,
      [classId]
    );

    if (classResult.rows.length === 0) {
      return JSON.stringify(null);
    }

    const cls = classResult.rows[0];

    // Query 2: Get all properties for this class
    // Include p.data as property_source_data to get the original type/constraint definitions
    const propertiesResult = await connectionPool.query(
      `SELECT cp.id, cp.class_id, cp.property_id, cp.name, cp.description, cp.data, cp.parent_id,
              p.id as property_source_id, p.name as property_source_name, p.data as property_source_data
       FROM apiome.class_properties cp
       LEFT JOIN apiome.properties p ON cp.property_id = p.id
       WHERE cp.class_id = $1
       ORDER BY cp.parent_id NULLS FIRST, cp.name ASC`,
      [classId]
    );

    // Query 3: Get all tags for this class
    const tagsResult = await connectionPool.query(
      `SELECT ct.id, ct.class_id, ct.tag_id, ct.created_at,
              t.name as tag_name, t.color as tag_color, t.description as tag_description,
              t.project_id
       FROM apiome.class_tags ct
       JOIN apiome.tags t ON ct.tag_id = t.id
       WHERE ct.class_id = $1
       ORDER BY t.name ASC`,
      [classId]
    );

    // Combine class with its properties and tags
    const classWithData = {
      ...cls,
      properties: propertiesResult.rows,
      tags: tagsResult.rows
    };

    return JSON.stringify(classWithData);
  } catch (error: any) {
    console.error('Error loading class with properties and tags:', error);
    return JSON.stringify(null);
  }
}

export async function getClassesForVersion(versionId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT id, version_id, name, description, schema, enabled, canvas_metadata, created_at, updated_at
       FROM apiome.classes
       WHERE version_id = $1 AND deleted_at IS NULL
       ORDER BY name ASC`,
      [versionId]
    );

    return JSON.stringify(result.rows);
  } catch (error: any) {
    console.error('Error fetching classes:', error);
    return JSON.stringify([]);
  }
}

/** Class IDs for a version (canvas import: restrict layout JSON to classes that exist here). */
export async function getClassIdsForVersion(versionId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT id FROM apiome.classes WHERE version_id = $1 AND deleted_at IS NULL`,
      [versionId]
    );
    return successResponse({ classIds: result.rows.map((r: { id: string }) => r.id) });
  } catch (error: any) {
    console.error('Error fetching class ids for version:', error);
    return errorResponse(error.message);
  }
}

export async function createClass(versionId: string, name: string, description: string | null, schema: any) {
  try {
    if (!name || name.trim().length === 0) {
      return JSON.stringify({ success: false, error: 'Class name is required' });
    }

    if (!schema) {
      return JSON.stringify({ success: false, error: 'Class schema is required' });
    }

    const result = await connectionPool.query(
      `INSERT INTO apiome.classes (version_id, name, description, schema)
       VALUES ($1, $2, $3, $4)
       RETURNING id, version_id, name, description, schema, enabled, canvas_metadata, created_at, updated_at`,
      [versionId, name.trim(), description, JSON.stringify(schema)]
    );

    return JSON.stringify({ success: true, class: result.rows[0] });
  } catch (error: any) {
    console.error('Error creating class:', error);

    // Handle unique constraint violation (duplicate name in same version)
    if (error.code === '23505') {
      return JSON.stringify({ success: false, error: 'A class with this name already exists in this version' });
    }

    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function updateClass(classId: string, name: string, description: string | null, schema: any) {
  try {
    if (!name || name.trim().length === 0) {
      return JSON.stringify({ success: false, error: 'Class name is required' });
    }

    if (!schema) {
      return JSON.stringify({ success: false, error: 'Class schema is required' });
    }

    // Get the old class name before updating
    const oldClassResult = await connectionPool.query(
      `SELECT name, version_id FROM apiome.classes WHERE id = $1 AND deleted_at IS NULL`,
      [classId]
    );

    if (oldClassResult.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Class not found' });
    }

    const oldClassName = oldClassResult.rows[0].name;
    const versionId = oldClassResult.rows[0].version_id;
    const newClassName = name.trim();

    // Update the class
    const result = await connectionPool.query(
      `UPDATE apiome.classes
       SET name = $1, description = $2, schema = $3, updated_at = CURRENT_TIMESTAMP
       WHERE id = $4 AND deleted_at IS NULL
       RETURNING id, version_id, name, description, schema, enabled, canvas_metadata, created_at, updated_at`,
      [newClassName, description, JSON.stringify(schema), classId]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Class not found' });
    }

    // If the class name changed, update all $ref values that reference it
    if (oldClassName !== newClassName) {
      const oldRefPath = `#/components/schemas/${oldClassName}`;
      const newRefPath = `#/components/schemas/${newClassName}`;

      // Get all classes in the same version
      const classesInVersion = await connectionPool.query(
        `SELECT id FROM apiome.classes WHERE version_id = $1 AND deleted_at IS NULL`,
        [versionId]
      );

      const classIds = classesInVersion.rows.map((row: any) => row.id);

      if (classIds.length > 0) {
        // Get all class properties for these classes
        const propertiesResult = await connectionPool.query(
          `SELECT id, data FROM apiome.class_properties WHERE class_id = ANY($1)`,
          [classIds]
        );

        // Update each property that references the old class name
        for (const prop of propertiesResult.rows) {
          const propData = typeof prop.data === 'string' ? JSON.parse(prop.data) : prop.data;
          let updated = false;

          // Check direct $ref
          if (propData.$ref === oldRefPath) {
            propData.$ref = newRefPath;
            updated = true;
          }

          // Check array items $ref
          if (propData.type === 'array' && propData.items?.$ref === oldRefPath) {
            propData.items.$ref = newRefPath;
            updated = true;
          }

          // Update the property if it was changed
          if (updated) {
            await connectionPool.query(
              `UPDATE apiome.class_properties SET data = $1 WHERE id = $2`,
              [JSON.stringify(propData), prop.id]
            );
          }
        }
      }
    }

    return JSON.stringify({ success: true, class: result.rows[0] });
  } catch (error: any) {
    console.error('Error updating class:', error);

    // Handle unique constraint violation
    if (error.code === '23505') {
      return JSON.stringify({ success: false, error: 'A class with this name already exists in this version' });
    }

    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function deleteClass(classId: string) {
  try {
    // Soft delete - set deleted_at timestamp
    const result = await connectionPool.query(
      `UPDATE apiome.classes
       SET deleted_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
       WHERE id = $1 AND deleted_at IS NULL
       RETURNING id`,
      [classId]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Class not found' });
    }

    return JSON.stringify({ success: true });
  } catch (error: any) {
    console.error('Error deleting class:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

/**
 * Update canvas metadata for a class (position, dimensions, styling).
 * This is UI-only data and does not affect the class schema for code generation or exports.
 *
 * @param classId - The ID of the class to update
 * @param canvasMetadata - Canvas metadata object containing position, dimensions, and style
 * @returns JSON response with success status
 */
export async function updateClassCanvasMetadata(classId: string, canvasMetadata: {
  position?: { x: number; y: number };
  dimensions?: { width?: number; height?: number };
  style?: {
    backgroundColor?: string;
    borderColor?: string;
    headerGradient?: string;
    textColor?: string;
    headerTextColor?: string;
    icon?: string; // Custom icon from lucide-react
    collapsed?: boolean;
    zIndex?: number;
  };
  group?: string | null;
} | null) {
  try {
    const result = await connectionPool.query(
      `UPDATE apiome.classes
       SET canvas_metadata = $1, updated_at = CURRENT_TIMESTAMP
       WHERE id = $2 AND deleted_at IS NULL
       RETURNING id, canvas_metadata`,
      [canvasMetadata ? JSON.stringify(canvasMetadata) : null, classId]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Class not found' });
    }

    return JSON.stringify({ success: true, canvas_metadata: result.rows[0].canvas_metadata });
  } catch (error: any) {
    console.error('Error updating class canvas metadata:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function extractObjectPropertyToClass(
  classPropertyId: string,
  newClassName: string,
  newClassDescription: string | null
) {
  try {
    if (!newClassName || newClassName.trim().length === 0) {
      return JSON.stringify({ success: false, error: 'New class name is required' });
    }

    // Get the class property to extract
    const propertyResult = await connectionPool.query(
      `SELECT cp.id, cp.class_id, cp.name, cp.description, cp.data, cp.parent_id,
              c.version_id
       FROM apiome.class_properties cp
       JOIN apiome.classes c ON cp.class_id = c.id
       WHERE cp.id = $1`,
      [classPropertyId]
    );

    if (propertyResult.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Property not found' });
    }

    const classProperty = propertyResult.rows[0];
    const rawData = classProperty?.data;
    const propData = rawData == null
      ? {}
      : (typeof rawData === 'string' ? (() => { try { return JSON.parse(rawData); } catch { return {}; } })() : rawData);

    // Validate that it's an object type
    const propType = (propData as any)?.type;
    const isDirectObject = propType === 'object' && !(propData as any)?.$ref;
    const isArrayOfObjects = propType === 'array' && (propData as any)?.items?.type === 'object' && !(propData as any)?.items?.$ref;

    if (!isDirectObject && !isArrayOfObjects) {
      return JSON.stringify({
        success: false,
        error: 'Only object properties or arrays of objects can be extracted to a class'
      });
    }

    // Check if class name already exists in this version
    const existingClassCheck = await connectionPool.query(
      `SELECT id FROM apiome.classes 
       WHERE version_id = $1 AND name = $2 AND deleted_at IS NULL`,
      [classProperty.version_id, newClassName.trim()]
    );

    if (existingClassCheck.rowCount > 0) {
      return JSON.stringify({
        success: false,
        error: `A class named "${newClassName}" already exists in this version`
      });
    }

    // Get nested properties if any exist
    const nestedPropsResult = await connectionPool.query(
      `SELECT id, property_id, name, description, data
       FROM apiome.class_properties
       WHERE parent_id = $1
       ORDER BY name ASC`,
      [classPropertyId]
    );

    // Extract the object schema
    const objectSchema = isArrayOfObjects ? propData.items : propData;

    // Create the new class with the object schema
    const newClassResult = await connectionPool.query(
      `INSERT INTO apiome.classes (version_id, name, description, schema)
       VALUES ($1, $2, $3, $4)
       RETURNING id, name`,
      [
        classProperty.version_id,
        newClassName.trim(),
        newClassDescription || `Extracted from ${classProperty.name}`,
        JSON.stringify(objectSchema)
      ]
    );

    const newClass = newClassResult.rows[0];

    // Get ALL nested properties recursively using a CTE that tracks depth
    // We need to fetch the entire hierarchy and process level by level to maintain parent-child relationships
    const allNestedPropsResult = await connectionPool.query(
      `WITH RECURSIVE nested_props AS (
        -- Base case: direct children of the extracted property (depth 1)
        SELECT id, property_id, name, description, data, parent_id, 1 as depth
        FROM apiome.class_properties
        WHERE parent_id = $1
        
        UNION ALL
        
        -- Recursive case: children of children (depth + 1)
        SELECT cp.id, cp.property_id, cp.name, cp.description, cp.data, cp.parent_id, np.depth + 1
        FROM apiome.class_properties cp
        INNER JOIN nested_props np ON cp.parent_id = np.id
      )
      SELECT id, property_id, name, description, data, parent_id, depth FROM nested_props
      ORDER BY depth ASC, name ASC`,
      [classPropertyId]
    );

    // Map old property IDs to new property IDs to maintain parent-child relationships
    const oldToNewIdMap = new Map<string, string | null>();
    oldToNewIdMap.set(classPropertyId, null); // The extracted property becomes the root (NULL parent)

    // Copy all nested properties level by level (parents before children)
    // Due to constraint 'class_properties_null_property_id_is_reference', we can only copy properties that:
    // 1. Have property_id !== NULL (from property library), OR
    // 2. Are references (have $ref in data)
    for (const nestedProp of allNestedPropsResult.rows) {
      const rawNested = nestedProp?.data;
      const nestedData = rawNested == null
        ? {}
        : (typeof rawNested === 'string' ? (() => { try { return JSON.parse(rawNested); } catch { return {}; } })() : rawNested);

      // Check if this property satisfies the database constraint
      const hasPropertyId = nestedProp.property_id !== null;
      const isReference = (nestedData as any)?.$ref || ((nestedData as any)?.type === 'array' && (nestedData as any)?.items?.$ref);
      const canBeCopied = hasPropertyId || isReference;

      if (!canBeCopied) {
        console.warn(`Skipping inline property "${nestedProp.name}" at depth ${nestedProp.depth} - not from library and not a reference`);
        continue;
      }

      // Determine the new parent_id by looking up the old parent_id in our map
      const oldParentId = nestedProp.parent_id;
      const newParentId = oldToNewIdMap.get(oldParentId) !== undefined
        ? oldToNewIdMap.get(oldParentId)
        : null;

      // Insert the property into the new class
      const insertResult = await connectionPool.query(
        `INSERT INTO apiome.class_properties (class_id, property_id, name, description, data, parent_id)
         VALUES ($1, $2, $3, $4, $5, $6)
         RETURNING id`,
        [
          newClass.id,
          nestedProp.property_id, // Preserve property_id (NULL for references, ID for library properties)
          nestedProp.name,
          nestedProp.description,
          nestedProp.data,
          newParentId
        ]
      );

      // Store the mapping of old ID to new ID for this property
      oldToNewIdMap.set(nestedProp.id, insertResult.rows[0].id);
    }

    // Update the original property to reference the new class
    const updatedPropData: any = { ...(propData as any) };
    if (isArrayOfObjects) {
      updatedPropData.items = {
        $ref: `#/components/schemas/${newClassName.trim()}`
      };
    } else {
      updatedPropData.$ref = `#/components/schemas/${newClassName.trim()}`;
      delete updatedPropData.type;
      delete updatedPropData.properties;
      delete updatedPropData.additionalProperties;
    }

    await connectionPool.query(
      `UPDATE apiome.class_properties
       SET data = $1
       WHERE id = $2`,
      [JSON.stringify(updatedPropData), classPropertyId]
    );

    // Delete the nested properties from the original location
    await connectionPool.query(
      `DELETE FROM apiome.class_properties
       WHERE parent_id = $1`,
      [classPropertyId]
    );

    return JSON.stringify({
      success: true,
      newClassId: newClass.id,
      newClassName: newClass.name,
      message: `Successfully extracted "${classProperty.name}" to new class "${newClass.name}"`
    });
  } catch (error: any) {
    console.error('Error extracting property to class:', error);
    if (error.code === '23505') {
      return JSON.stringify({
        success: false,
        error: 'A class with this name already exists in this version'
      });
    }
    return JSON.stringify({ success: false, error: error.message });
  }
}

// Class-Property Relationship Management Functions

export async function getPropertiesForClass(classId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT cp.id, cp.class_id, cp.property_id, cp.name, cp.description, cp.data, cp.parent_id,
              p.id as property_source_id, p.name as property_source_name
       FROM apiome.class_properties cp
       LEFT JOIN apiome.properties p ON cp.property_id = p.id
       WHERE cp.class_id = $1
       ORDER BY cp.parent_id NULLS FIRST, cp.name ASC`,
      [classId]
    );

    return JSON.stringify(result.rows);
  } catch (error: any) {
    console.error('Error fetching class properties:', error);
    return JSON.stringify([]);
  }
}

/**
 * Fetch class_properties for many classes in one query (Studio sidebar $ref warnings).
 * Returns JSON: `Record<classId, rows[]>` with the same row shape as {@link getPropertiesForClass}.
 */
export async function getPropertiesForClassesBatch(classIds: string[]) {
  try {
    const unique = [...new Set(classIds.filter(Boolean))];
    if (unique.length === 0) {
      return JSON.stringify({});
    }
    const result = await connectionPool.query(
      `SELECT cp.id, cp.class_id, cp.property_id, cp.name, cp.description, cp.data, cp.parent_id,
              p.id as property_source_id, p.name as property_source_name
       FROM apiome.class_properties cp
       LEFT JOIN apiome.properties p ON cp.property_id = p.id
       WHERE cp.class_id = ANY($1::uuid[])
       ORDER BY cp.class_id, cp.parent_id NULLS FIRST, cp.name ASC`,
      [unique]
    );

    const byClass: Record<string, unknown[]> = {};
    for (const row of result.rows) {
      const cid = String((row as { class_id: string }).class_id);
      if (!byClass[cid]) byClass[cid] = [];
      byClass[cid].push(row);
    }
    return JSON.stringify(byClass);
  } catch (error: any) {
    console.error('Error batch-fetching class properties:', error);
    return JSON.stringify({});
  }
}

export async function addPropertyToClass(classId: string, propertyId: string | null, name: string, description: string | null, data: any, parentId: string | null = null) {
  try {
    if (!name || name.trim().length === 0) {
      return JSON.stringify({ success: false, error: 'Property name is required' });
    }

    if (!data) {
      return JSON.stringify({ success: false, error: 'Property data is required' });
    }

    // Check if property already exists in this class with the same parent
    const existingCheck = await connectionPool.query(
      'SELECT id FROM apiome.class_properties WHERE class_id = $1 AND name = $2 AND (parent_id = $3 OR (parent_id IS NULL AND $3 IS NULL))',
      [classId, name, parentId]
    );

    if (existingCheck.rowCount > 0) {
      return JSON.stringify({ success: false, error: 'A property with this name already exists at this level' });
    }

    const result = await connectionPool.query(
      `INSERT INTO apiome.class_properties (class_id, property_id, name, description, data, parent_id)
       VALUES ($1, $2, $3, $4, $5, $6)
       RETURNING id, class_id, property_id, name, description, data, parent_id`,
      [classId, propertyId, name.trim(), description, JSON.stringify(data), parentId]
    );

    return JSON.stringify({ success: true, classProperty: result.rows[0] });
  } catch (error: any) {
    console.error('Error adding property to class:', error);

    // Handle unique constraint violation
    if (error.code === '23505') {
      return JSON.stringify({ success: false, error: 'A property with this name already exists at this level' });
    }

    return JSON.stringify({ success: false, error: error.message });
  }
}

/**
 * Delete all class_properties for a class (#587 overwrite existing).
 * Used when replacing an existing class with an imported schema.
 */
export async function deleteClassPropertiesForClass(classId: string) {
  await connectionPool.query(
    `DELETE FROM apiome.class_properties WHERE class_id = $1`,
    [classId]
  );
}

// Class Property Management Functions
// NOTE: Class property CRUD operations have been moved to REST API endpoints.
// Use /api/classes/[classId]/properties for POST operations (add property).
// Use /api/classes/[classId]/properties/[classPropertyId] for PUT (update) and DELETE (delete) operations.

// OpenAPI Import Functions

/** Options for OpenAPI import: paths, securitySchemes, servers (#425) */
export interface OpenAPIImportOptions {
  paths?: Array<{
    path: string;
    summary?: string;
    description?: string;
    parameters?: Array<{ name: string; in: string; required?: boolean; description?: string; schema?: Record<string, unknown> }>;
    operations: Array<{
      method: string;
      operationId?: string;
      summary?: string;
      description?: string;
      tags?: string[];
      deprecated?: boolean;
      parameters: Array<{ name: string; in: string; required?: boolean; description?: string; schema?: Record<string, unknown> }>;
      requestBody?: { required?: boolean; description?: string; content: Record<string, { schema?: Record<string, unknown>; $ref?: string }> };
      responses: Record<string, { description?: string; content?: Record<string, { schema?: Record<string, unknown>; $ref?: string }>; headers?: Record<string, unknown>; links?: Record<string, unknown> }>;
      security?: Record<string, string[]>;
    }>;
  }>;
  securitySchemes?: Array<{
    scheme_name: string;
    scheme_type: 'apiKey' | 'http' | 'oauth2' | 'openIdConnect' | 'mutualTLS';
    in_location?: 'header' | 'query' | 'cookie';
    param_name?: string;
    http_scheme?: string;
    description?: string;
    data?: Record<string, unknown>;
  }>;
  servers?: Array<{ url: string; description?: string; variables?: Record<string, { default: string; enum?: string[]; description?: string }> }>;
}

export async function importProjectFromOpenAPI(
  tenantId: string,
  creatorId: string,
  projectName: string,
  projectSlug: string,
  projectDescription: string | null,
  versionId: string,
  versionDescription: string | null,
  classes: any[],
  options?: OpenAPIImportOptions
) {
  const client = await connectionPool.connect();

  // Helper: deep sort object keys for stable equality checks
  const sortKeysDeep = (value: any): any => {
    if (Array.isArray(value)) {
      return value.map(sortKeysDeep);
    }
    if (value && typeof value === 'object') {
      const sorted: any = {};
      Object.keys(value).sort().forEach((k) => {
        const v = (value as any)[k];
        if (v !== undefined) {
          sorted[k] = sortKeysDeep(v);
        }
      });
      return sorted;
    }
    return value;
  };

  // Helper: stable stringify for equality comparison
  const stableStringify = (obj: any) => JSON.stringify(sortKeysDeep(obj));

  // Helper: remove class-specific flags from root property data (e.g., required)
  const sanitizeRootPropertyData = (data: any): any => {
    if (!data || typeof data !== 'object') return data;
    const clone = JSON.parse(JSON.stringify(data));
    if (typeof clone.required === 'boolean') delete clone.required; // class-level concern only
    return clone;
  };

  const extractRefName = (ref: string | undefined): string | null => {
    if (!ref) return null;
    const parts = ref.split('/');
    return parts[parts.length - 1] || null;
  };

  // Produce a compact alphanumeric type code
  const typeCodeFor = (data: any): string => {
    if (!data || typeof data !== 'object') return 'X';
    if (data.$ref) {
      const refName = extractRefName(data.$ref) || 'Ref';
      return 'R' + refName.replace(/[^A-Za-z0-9]/g, '').slice(0, 20);
    }
    const t = data.type;
    if (t === 'array') {
      const items = data.items || {};
      if (items.$ref) {
        const refName = extractRefName(items.$ref) || 'Ref';
        return 'A' + refName.replace(/[^A-Za-z0-9]/g, '').slice(0, 20);
      }
      if (items.type) {
        return 'A' + String(items.type).replace(/[^A-Za-z0-9]/g, '').slice(0, 20).toUpperCase();
      }
      return 'A';
    }
    if (t) {
      const map: Record<string,string> = {
        string: 'S', integer: 'I', number: 'N', boolean: 'B', object: 'O'
      };
      return map[t] || String(t).replace(/[^A-Za-z0-9]/g, '').slice(0, 5).toUpperCase() || 'X';
    }
    if (data.oneOf) return 'ONEOF';
    if (data.anyOf) return 'ANYOF';
    if (data.allOf) return 'ALLOF';
    return 'SCHEMA';
  };

  const shortHash = (s: string) => crypto.createHash('sha1').update(s).digest('hex').slice(0, 8).toUpperCase();
  const sanitizeBase = (name: string): string => {
    const cleaned = name.replace(/[^A-Za-z0-9]/g, '');
    return cleaned.length > 0 ? cleaned : 'Property';
  };

  try {
    await client.query('BEGIN');

    // 1. Create project
    const projectResult = await client.query(
      `INSERT INTO apiome.projects (tenant_id, creator_id, name, description, slug)
       VALUES ($1, $2, $3, $4, $5)
       RETURNING id`,
      [tenantId, creatorId, projectName.trim(), projectDescription?.trim() || null, projectSlug.trim().toLowerCase()]
    );
    const project = projectResult.rows[0];

    // 2. Create version
    const versionResult = await client.query(
      `INSERT INTO apiome.versions (project_id, creator_id, version_id, description)
       VALUES ($1, $2, $3, $4)
       RETURNING id`,
      [project.id, creatorId, versionId.trim(), versionDescription?.trim() || null]
    );
    const version = versionResult.rows[0];

    // 2b. Import servers (OpenAPI 3.1 servers array) - #425
    // One statement per table from here on (DBP-1.9, #7192): rows carry their own ids.
    if (options?.servers?.length) {
      const serverRows = options.servers
        .map((s, i) => ({ s, i }))
        .filter(({ s }) => Boolean(s?.url))
        .map(({ s, i }) => ({
          version_id: version.id,
          name: null,
          url: s.url.trim(),
          description: s.description?.trim() || null,
          sort_order: i,
          variables: s.variables && Object.keys(s.variables).length > 0 ? s.variables : {},
        }));
      await bulkInsert(
        client,
        'version_server',
        ['version_id', 'name', 'url', 'description', 'sort_order', 'variables'],
        serverRows,
      );
    }

    // 3. Flatten properties (include nested)
    type PropertyInfo = { name: string; data: any; description?: string; _className?: string };
    const allPropsFlat: PropertyInfo[] = [];
    const collectAll = (props: any[], className: string) => {
      for (const p of props || []) {
        allPropsFlat.push({ name: p.name, data: p.data, description: p.description, _className: className });
        if (p.children && p.children.length) collectAll(p.children, className);
      }
    };
    for (const cls of classes) collectAll(cls.properties || [], cls.name);

    // Helper: check if property data is a reference ($ref at root or items.$ref for arrays)
    const isReference = (data: any): boolean => {
      if (!data || typeof data !== 'object') return false;
      if (data.$ref) return true;
      if (data.type === 'array' && data.items?.$ref) return true;
      return false;
    };

    // Group signatures per original base name (exclude references - they won't go into property library)
    interface SigRecord { canonical: any; sig: string; typeCode: string; original: PropertyInfo; }
    const baseToSigRecords = new Map<string, SigRecord[]>();

    for (const p of allPropsFlat) {
      // Skip references - they will be created directly as class properties
      if (isReference(p.data)) continue;

      const canonical = sanitizeRootPropertyData(p.data);
      const sig = stableStringify(canonical);
      const typeCode = typeCodeFor(canonical);
      const arr = baseToSigRecords.get(p.name) || [];
      // Avoid storing duplicate identical signature records (same schema reused across classes)
      if (!arr.some(r => r.sig === sig)) {
        arr.push({ canonical, sig, typeCode, original: p });
      }
      baseToSigRecords.set(p.name, arr);
    }

    // 4. Decide project-level property names (alphanumeric only)
    const projectNameToData = new Map<string, { canonical: any; description?: string }>();
    const signatureToProjectName = new Map<string, string>(); // sig -> project name

    for (const [baseName, records] of baseToSigRecords.entries()) {
      const multi = records.length > 1;
      const baseSanitized = sanitizeBase(baseName); // sanitized base for naming

      for (const rec of records) {
        let projectPropName: string;
        if (!multi) {
          // Single signature group: prefer base sanitized
            projectPropName = baseSanitized;
            // Collision fallback: if name already taken by different signature, decorate
            if (projectNameToData.has(projectPropName)) {
              const existingSig = Array.from(signatureToProjectName.entries()).find(([s,n]) => n === projectPropName)?.[0];
              if (existingSig && existingSig !== rec.sig) {
                projectPropName = `${baseSanitized}${rec.typeCode}${shortHash(rec.sig)}`.slice(0,255);
              }
            }
        } else {
          // Multiple distinct signatures: decorate with type code + hash
          projectPropName = `${baseSanitized}${rec.typeCode}${shortHash(rec.sig)}`;
          if (projectPropName.length > 255) projectPropName = projectPropName.slice(0,255);
        }

        // Ensure only alphanumeric (sanitization might have left non-alnum from typeCode/hash but both are alnum already)
        projectPropName = projectPropName.replace(/[^A-Za-z0-9]/g, '');

        if (!projectNameToData.has(projectPropName)) {
          projectNameToData.set(projectPropName, { canonical: rec.canonical, description: rec.original.description });
          signatureToProjectName.set(rec.sig, projectPropName);
        } else {
          // If identical signature but different candidate name (rare), reuse existing mapping
          const existingName = signatureToProjectName.get(rec.sig);
          if (!existingName) signatureToProjectName.set(rec.sig, projectPropName);
        }
      }
    }

    // 5. Insert project-level properties (reuse by computed alphanumeric name)
    const propertyIdByProjectName = new Map<string, string>();
    const propertyRows: Record<string, unknown>[] = [];
    for (const [propName, payload] of projectNameToData.entries()) {
      const id = crypto.randomUUID();
      propertyIdByProjectName.set(propName, id);
      propertyRows.push({
        id,
        project_id: project.id,
        name: propName,
        description: payload.description?.trim() || null,
        data: payload.canonical,
      });
    }
    await bulkInsert(client, 'properties', ['id', 'project_id', 'name', 'description', 'data'], propertyRows);

    // 6. Create classes and link properties (preserve original class property names)
    const classRows: Record<string, unknown>[] = [];
    const classPropertyRows: Record<string, unknown>[] = [];
    const linkProperties = (classId: string, props: any[], parentId: string | null = null) => {
      for (const p of props || []) {
        let propertyId: string | null = null;

        // Check if this is a reference property
        if (isReference(p.data)) {
          // References are created directly as class properties without a property_id
          // They are class-specific relationships, not reusable properties
          propertyId = null;
        } else {
          // Non-reference properties use the property library
          const canonical = sanitizeRootPropertyData(p.data);
          const sig = stableStringify(canonical);
          const projectName = signatureToProjectName.get(sig);
          if (!projectName) continue; // safety
          const pid = propertyIdByProjectName.get(projectName);
          if (!pid) continue;
          propertyId = pid;
        }

        // A parent is listed before its children, so it is inserted first.
        const classPropertyId = crypto.randomUUID();
        classPropertyRows.push({
          id: classPropertyId,
          class_id: classId,
          property_id: propertyId,
          name: p.name.trim(),
          description: p.description?.trim() || null,
          data: p.data,
          parent_id: parentId,
        });

        if (p.children && p.children.length) {
          linkProperties(classId, p.children, classPropertyId);
        }
      }
    };

    for (const cls of classes) {
      // Use the schema from the class if available, otherwise default to { type: 'object' }
      const classId = crypto.randomUUID();
      classRows.push({
        id: classId,
        version_id: version.id,
        name: cls.name.trim(),
        description: cls.description?.trim() || null,
        schema: cls.schema || { type: 'object' },
      });
      linkProperties(classId, cls.properties || [], null);
    }
    await bulkInsert(client, 'classes', ['id', 'version_id', 'name', 'description', 'schema'], classRows);
    await bulkInsert(
      client,
      'class_properties',
      ['id', 'class_id', 'property_id', 'name', 'description', 'data', 'parent_id'],
      classPropertyRows,
    );

    await client.query('COMMIT');

    // Import paths and security schemes (OpenAPI 3.1 pathing + components.securitySchemes) - #425
    if (options?.paths?.length || options?.securitySchemes?.length) {
      const { importOpenAPIPathsAndSecurity } = await import('./import-openapi-paths-security');
      // On the same client: this import never holds two (DBP-1.9, #7192).
      const pathResult = await importOpenAPIPathsAndSecurity(
        version.id,
        options.paths ?? [],
        options.securitySchemes ?? [],
        client,
      );
      if (!pathResult.success) {
        return JSON.stringify({ success: false, error: pathResult.error || 'Failed to import paths or security schemes' });
      }
    }

    return JSON.stringify({ success: true, projectId: project.id, versionId: version.id });
  } catch (error: any) {
    try { await client.query('ROLLBACK'); } catch {}

    if (error && error.code === '23505') {
      const msg = (error.detail || error.message || '').toLowerCase();
      if (msg.includes('projects') && msg.includes('slug')) {
        return JSON.stringify({ success: false, error: 'A project with this slug already exists in this tenant' });
      }
      if (msg.includes('versions') && msg.includes('version_id')) {
        return JSON.stringify({ success: false, error: 'A version with this ID already exists for this project' });
      }
      if (msg.includes('properties') && msg.includes('project_id') && msg.includes('name')) {
        return JSON.stringify({ success: false, error: 'A property with this name already exists in this project' });
      }
    }

    return JSON.stringify({ success: false, error: error?.message || 'Failed to import project from OpenAPI' });
  } finally {
    client.release();
  }
}

/**
 * The tenant's live workspace API keys, newest first.
 *
 * Agent keys (`kind = 'agent'`, AGX-3.1 / #4537) are left out: they are MCP credentials bound to
 * one toolset and a tool allowlist, managed through apiome-rest's `/agent-keys` API, and this
 * table would otherwise present one as a full-access workspace key.
 *
 * A safety bound, not a page: at most `MAX_UNPAGED_ROWS` (1,000) keys are read. The stored
 * `key_hash` is never selected.
 *
 * @param tenantId The tenant.
 * @returns A JSON array of `api_keys` rows (`[]` on any error).
 */
export async function getApiKeysForTenant(tenantId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT ${API_KEY_LIST_COLUMNS} FROM apiome.api_keys 
       WHERE tenant_id = $1 AND deleted_at IS NULL AND kind = 'workspace'
       ORDER BY created_at DESC
       LIMIT $2`,
      [tenantId, MAX_UNPAGED_ROWS]
    );

    return JSON.stringify(result.rows);
  } catch (error: any) {
    return JSON.stringify([]);
  }
}

export async function createApiKey(
  tenantId: string,
  name: string,
  description: string,
  expiresInDays: number | null,
  scopes: string[] | null = null,
) {
  try {
    if (!name || name.trim().length === 0) {
      return JSON.stringify({ success: false, error: 'API key name is required' });
    }

    let normalizedScopes: string[];
    try {
      normalizedScopes = normalizeApiKeyScopes(scopes);
    } catch (scopeErr: any) {
      return JSON.stringify({ success: false, error: scopeErr?.message || 'Invalid scopes' });
    }

    const session = await getAuthSession();
    const sessionUser = session?.user as { id?: string } | undefined;
    const createdByUserId =
      typeof sessionUser?.id === 'string' && sessionUser.id.trim() !== '' ? sessionUser.id.trim() : null;

    // Generate a random API key
    const apiKey = 'sk_' + crypto.randomBytes(32).toString('hex');
    const keyPrefix = apiKey.substring(0, 12) + '...';

    // Hash the API key for storage
    const saltRounds = 10;
    const keyHash = await bcrypt.hash(apiKey, saltRounds);

    // Calculate expiration date if provided
    let expiresAt = null;
    if (expiresInDays && expiresInDays > 0) {
      const expirationDate = new Date();
      expirationDate.setDate(expirationDate.getDate() + expiresInDays);
      expiresAt = expirationDate;
    }

    // Insert the API key (created_by_user_id: REST uses this as creator_id for API-key writes)
    const result = await connectionPool.query(
      `INSERT INTO apiome.api_keys (tenant_id, name, description, key_hash, key_prefix, expires_at, created_by_user_id, scopes)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
       RETURNING id, key_prefix, scopes, created_at`,
      [tenantId, name.trim(), description?.trim() || null, keyHash, keyPrefix, expiresAt, createdByUserId, normalizedScopes]
    );

    // Return the plain API key (only time it will be visible)
    return JSON.stringify({
      success: true,
      apiKey: apiKey,
      id: result.rows[0].id,
      keyPrefix: result.rows[0].key_prefix,
      scopes: result.rows[0].scopes,
      createdAt: result.rows[0].created_at
    });
  } catch (error: any) {
    if (error.code === '23505') { // Unique constraint violation
      return JSON.stringify({ success: false, error: 'An API key with this name already exists for this tenant' });
    }
    // Pre-V177 DB without scopes column — retry without scopes (full-access legacy).
    if (error.code === '42703' || String(error.message || '').toLowerCase().includes('scopes')) {
      try {
        const session = await getAuthSession();
        const sessionUser = session?.user as { id?: string } | undefined;
        const createdByUserId =
          typeof sessionUser?.id === 'string' && sessionUser.id.trim() !== '' ? sessionUser.id.trim() : null;
        const apiKey = 'sk_' + crypto.randomBytes(32).toString('hex');
        const keyPrefix = apiKey.substring(0, 12) + '...';
        const keyHash = await bcrypt.hash(apiKey, 10);
        let expiresAt = null;
        if (expiresInDays && expiresInDays > 0) {
          const expirationDate = new Date();
          expirationDate.setDate(expirationDate.getDate() + expiresInDays);
          expiresAt = expirationDate;
        }
        const result = await connectionPool.query(
          `INSERT INTO apiome.api_keys (tenant_id, name, description, key_hash, key_prefix, expires_at, created_by_user_id)
           VALUES ($1, $2, $3, $4, $5, $6, $7)
           RETURNING id, key_prefix, created_at`,
          [tenantId, name.trim(), description?.trim() || null, keyHash, keyPrefix, expiresAt, createdByUserId]
        );
        return JSON.stringify({
          success: true,
          apiKey: apiKey,
          id: result.rows[0].id,
          keyPrefix: result.rows[0].key_prefix,
          scopes: ['*'],
          createdAt: result.rows[0].created_at
        });
      } catch (retryErr: any) {
        return JSON.stringify({ success: false, error: retryErr.message });
      }
    }
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function deleteApiKey(apiKeyId: string) {
  try {
    // Soft delete the API key
    await connectionPool.query(
      'UPDATE apiome.api_keys SET deleted_at = CURRENT_TIMESTAMP WHERE id = $1',
      [apiKeyId]
    );

    return JSON.stringify({ success: true });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

/**
 * Replace a key's secret in place, and hand back the new one.
 *
 * The row keeps its id, name, description, scopes, switch and expiry; only `key_hash` and
 * `key_prefix` change, so every caller holding the old secret is refused from its next request
 * while nothing else about the key has to be set up again. `last_used_at` is cleared because the
 * new secret has not been used. Deleted and expired keys are refused: an expired key would come
 * back with a secret that is already dead.
 *
 * @param apiKeyId The key.
 * @returns A JSON envelope with the plaintext `apiKey` (the only time it is visible) and the new
 *   `keyPrefix`, or `{ success: false, error }`.
 */
export async function regenerateApiKey(apiKeyId: string) {
  try {
    const apiKey = 'sk_' + crypto.randomBytes(32).toString('hex');
    const keyPrefix = apiKey.substring(0, 12) + '...';
    const keyHash = await bcrypt.hash(apiKey, 10);

    const result = await connectionPool.query(
      `UPDATE apiome.api_keys
       SET key_hash = $1, key_prefix = $2, last_used_at = NULL, updated_at = CURRENT_TIMESTAMP
       WHERE id = $3
         AND deleted_at IS NULL
         AND (expires_at IS NULL OR expires_at > CURRENT_TIMESTAMP)
       RETURNING id, key_prefix, scopes`,
      [keyHash, keyPrefix, apiKeyId]
    );
    if (result.rows.length === 0) {
      return JSON.stringify({
        success: false,
        error: 'Only a key that has not expired or been deleted can be regenerated',
      });
    }

    return JSON.stringify({
      success: true,
      apiKey,
      id: result.rows[0].id,
      keyPrefix: result.rows[0].key_prefix,
      scopes: result.rows[0].scopes,
    });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function toggleApiKeyStatus(apiKeyId: string, enabled: boolean) {
  try {
    await connectionPool.query(
      'UPDATE apiome.api_keys SET enabled = $1, updated_at = CURRENT_TIMESTAMP WHERE id = $2',
      [enabled, apiKeyId]
    );

    return JSON.stringify({ success: true });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function updateApiKeyLastUsed(apiKeyId: string) {
  try {
    await connectionPool.query(
      'UPDATE apiome.api_keys SET last_used_at = CURRENT_TIMESTAMP WHERE id = $1',
      [apiKeyId]
    );

    return JSON.stringify({ success: true });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function validateApiKey(apiKey: string) {
  try {
    // Extract prefix for faster lookup
    const keyPrefix = apiKey.substring(0, 12) + '...';

    // Get all API keys with matching prefix
    const result = await connectionPool.query(
      `SELECT ak.id, ak.tenant_id, ak.key_hash, ak.expires_at, ak.enabled, t.id as tenant_id, t.name as tenant_name
       FROM apiome.api_keys ak
       JOIN apiome.tenants t ON ak.tenant_id = t.id
       WHERE ak.key_prefix = $1 
       AND ak.deleted_at IS NULL 
       AND ak.enabled = true
       AND t.deleted_at IS NULL
       AND t.enabled = true`,
      [keyPrefix]
    );

    // Check each result to find matching hash
    for (const row of result.rows) {
      const isValid = await bcrypt.compare(apiKey, row.key_hash);

      if (isValid) {
        // Check expiration
        if (row.expires_at && new Date(row.expires_at) < new Date()) {
          return JSON.stringify({ success: false, error: 'API key has expired' });
        }

        // Update last used timestamp
        await updateApiKeyLastUsed(row.id);

        return JSON.stringify({
          success: true,
          tenantId: row.tenant_id,
          tenantName: row.tenant_name,
          apiKeyId: row.id
        });
      }
    }

    return JSON.stringify({ success: false, error: 'Invalid API key' });
  } catch (error: any) {
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function updateClassPropertyRef(classPropertyId: string, targetClassId: string) {
  try {
    // Load current class property data and owning class
    const cpRes = await connectionPool.query(
      `SELECT cp.id, cp.class_id, cp.data
       FROM apiome.class_properties cp
       WHERE cp.id = $1`,
      [classPropertyId]
    );
    if (cpRes.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Class property not found' });
    }

    const classId = cpRes.rows[0].class_id;
    const rawData = cpRes.rows[0].data;
    const data = typeof rawData === 'string' ? JSON.parse(rawData) : (rawData || {});

    // Load target class name for $ref construction
    const clsRes = await connectionPool.query(
      `SELECT name FROM apiome.classes WHERE id = $1 AND deleted_at IS NULL`,
      [targetClassId]
    );
    if (clsRes.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Target class not found' });
    }
    const targetClassName = clsRes.rows[0].name;
    const refPath = `#/components/schemas/${targetClassName}`;

    // Update $ref depending on array vs non-array
    if (data && data.type === 'array') {
      const items = data.items && typeof data.items === 'object' ? { ...data.items } : {};
      // Assign items.$ref and remove conflicting items.type
      items.$ref = refPath;
      if (items.type) delete items.type;
      data.items = items;
    } else {
      // Assign direct $ref and remove conflicting type
      data.$ref = refPath;
      if (data.type) delete data.type;
      // If had inline properties for object, keep them as-is; UI may still allow.
    }

    await connectionPool.query(
      `UPDATE apiome.class_properties SET data = $1 WHERE id = $2`,
      [JSON.stringify(data), classPropertyId]
    );

    return JSON.stringify({ success: true, classId });
  } catch (error: any) {
    console.error('Error updating class property $ref:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

// External Authentication Provider Functions

/**
 * Bind a linked-account server action to its authenticated caller (OLO-7.3 threat-model fix).
 *
 * `helper.ts` is a `'use server'` module, so every exported async function is a callable server
 * action whose arguments are fully client-controlled. The linked-account / personal-access-token
 * actions historically took `userId` as a plain argument and used it directly in their SQL
 * `WHERE ... user_id = $userId` clauses — which only ever compared the target against the value the
 * *caller* supplied, providing no authorization. That let any authenticated user pass a victim's id
 * to read the victim's linked providers / PAT suffixes or unlink / overwrite / wipe their tokens
 * (a cross-user IDOR).
 *
 * This helper re-derives the acting user from the server-side session and only proceeds when the
 * requested `userId` matches it, so the incoming argument can never widen access beyond the caller.
 *
 * @param userId The user id the caller is asking to act on (from the client bundle — untrusted).
 * @returns The authenticated session user id when it equals `userId`; otherwise `null`
 *   (unauthenticated, or an attempt to act on another user). Callers must treat `null` as "refuse",
 *   returning their own not-found/empty shape so the response does not distinguish the two cases.
 */
async function resolveOwnLinkedAccountUserId(userId: string): Promise<string | null> {
  const session = await getAuthSession();
  const sessionUserId = (session?.user as { user_id?: string } | undefined)?.user_id;
  if (typeof sessionUserId !== 'string' || sessionUserId.trim() === '') {
    return null;
  }
  return sessionUserId === userId ? sessionUserId : null;
}

/** How many trailing characters of a stored token the linked-accounts panel may show. */
const ACCESS_TOKEN_SUFFIX_LENGTH = 6;

/**
 * Swap a linked-account row's stored token for the short suffix the panel shows (#4960).
 *
 * @param row A row carrying the raw (sealed or legacy plaintext) `access_token` column.
 * @returns The row without `access_token`, plus `access_token_suffix`: the last six characters of
 *   the token, or `null` when the account holds none or its sealed token cannot be opened.
 */
function withAccessTokenSuffix<T extends { access_token?: unknown }>(row: T) {
  const { access_token: stored, ...rest } = row;
  const token = unsealToken(stored);
  return { ...rest, access_token_suffix: token ? token.slice(-ACCESS_TOKEN_SUFFIX_LENGTH) : null };
}

/**
 * Replace a linked-account row's sealed token columns with the plaintext tokens (#4960).
 *
 * @param row A row carrying the raw `access_token` / `refresh_token` columns.
 * @returns The same row with both tokens unsealed (`null` when absent or undecryptable), ready for
 *   a server-side provider call.
 */
function withUnsealedTokens<T extends { access_token?: unknown; refresh_token?: unknown }>(row: T) {
  return {
    ...row,
    access_token: unsealToken(row.access_token),
    refresh_token: unsealToken(row.refresh_token),
  };
}

/** The refusal returned when a personal access token cannot be sealed, so it is not stored (#4960). */
const TOKEN_ENCRYPTION_UNAVAILABLE_ERROR =
  `Personal access tokens cannot be saved because token encryption is not configured on this server. ` +
  `Ask an administrator to set ${TOKEN_KEYS_SETTING}.`;

export async function getLinkedAccountsForUser(userId: string) {
  try {
    const authedUserId = await resolveOwnLinkedAccountUserId(userId);
    if (!authedUserId) {
      // Not signed in, or asking for another user's identities — disclose nothing.
      return JSON.stringify([]);
    }
    const result = await connectionPool.query(
      `SELECT id, provider, provider_user_id, provider_email, email_verified, provider_username,
              access_token,
              created_at, last_login_at
       FROM apiome.external_auth_providers
       WHERE user_id = $1
       ORDER BY created_at DESC`,
      [authedUserId]
    );

    // The column holds ciphertext (#4960), so the "PAT set" hint can no longer be cut in SQL: unseal
    // here and hand the client only the last six characters — the token itself never leaves.
    return JSON.stringify(result.rows.map(withAccessTokenSuffix));
  } catch (error: any) {
    console.error('Error fetching linked accounts:', error);
    return JSON.stringify([]);
  }
}

/**
 * Links an external OAuth identity to a user, enforcing the OLO-1.2 identity invariants.
 *
 * Rejections carry a stable machine-readable `code` (the structured auth error contract,
 * OLO-1.5 — see `apiome-ui/docs/AUTH_ERROR_CODES.md`) alongside the human-readable `error`:
 *   - `provider-already-linked`: this user already has an identity for this provider.
 *   - `identity-linked-elsewhere`: this provider identity is already bound to a *different* user.
 *
 * @param emailVerified Whether the provider proved the address is verified. Stored on the identity
 *   so the account-resolution engine (1.3) can refuse to auto-link on an unverified email.
 *
 * The provider tokens are sealed before they are written (#4960). When token encryption is not
 * configured the identity is still linked — sign-in does not need the token — but the tokens are
 * left NULL rather than stored in plaintext.
 */
export async function linkExternalAccount(
  userId: string,
  provider: string,
  providerUserId: string,
  providerEmail: string,
  providerUsername: string | null,
  accessToken: string | null,
  refreshToken: string | null,
  tokenExpiresAt: Date | null,
  profileData: any,
  emailVerified: boolean = false
) {
  try {
    // Check if this provider is already linked to this user
    const existingLink = await connectionPool.query(
      'SELECT id FROM apiome.external_auth_providers WHERE user_id = $1 AND provider = $2',
      [userId, provider]
    );

    if (existingLink.rowCount > 0) {
      return JSON.stringify({
        success: false,
        code: AUTH_ERROR_CODES.PROVIDER_ALREADY_LINKED,
        error: `You have already linked a ${provider} account`
      });
    }

    // Check if this provider account is already linked to another user. This is the identity-uniqueness
    // rejection required by OLO-1.2: an identity bound to a different user is never re-bound here.
    const existingProviderAccount = await connectionPool.query(
      'SELECT user_id FROM apiome.external_auth_providers WHERE provider = $1 AND provider_user_id = $2',
      [provider, providerUserId]
    );

    if (existingProviderAccount.rowCount > 0) {
      return JSON.stringify({
        success: false,
        code: AUTH_ERROR_CODES.IDENTITY_LINKED_ELSEWHERE,
        error: 'This provider account is already linked to another user'
      });
    }

    // Insert the linked account
    const result = await connectionPool.query(
      `INSERT INTO apiome.external_auth_providers (
        user_id, provider, provider_user_id, provider_email, email_verified, provider_username,
        access_token, refresh_token, token_expires_at, profile_data, last_login_at
      ) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, CURRENT_TIMESTAMP)
      RETURNING id, provider, provider_username, provider_email, email_verified`,
      [
        userId,
        provider,
        providerUserId,
        providerEmail,
        emailVerified,
        providerUsername,
        sealTokenOrNull(accessToken),
        sealTokenOrNull(refreshToken),
        tokenExpiresAt,
        profileData ? JSON.stringify(profileData) : null
      ]
    );

    // Better Auth's own `account` row for the identity (#7823): without it, Better Auth falls back
    // to an e-mail lookup at the next sign-in. Best-effort here — every admitted sign-in syncs it
    // again (`resolution-store.ts`) — so a failure never undoes the binding just written.
    await syncProviderAccountRow(userId, provider, providerUserId);

    return JSON.stringify({
      success: true,
      linkedAccount: result.rows[0]
    });
  } catch (error: any) {
    console.error('Error linking external account:', error);
    if (error.code === '23505') { // Unique constraint violation
      return JSON.stringify({
        success: false,
        code: AUTH_ERROR_CODES.IDENTITY_LINKED_ELSEWHERE,
        error: 'This account is already linked'
      });
    }
    return JSON.stringify({ success: false, error: error.message });
  }
}

/**
 * Whether the user has a usable password sign-in method.
 *
 * `apiome.users.password` is `NOT NULL`, but OAuth-provisioned accounts are stored with an
 * empty string (no usable credential — see `oauth-signup-actions.ts`), and credentials login
 * treats a falsy password as "no password" (`lib/auth/credentials.ts`). So "has a usable
 * password" means the column is a non-empty value. Used by the last-sign-in-method guard
 * (OLO-2.4) and surfaced to the linked-accounts panel so it can pre-disable the final unlink.
 *
 * @param userId The user whose credential state to check.
 * @returns JSON string `{ hasPassword: boolean }`; `hasPassword` is false on error (fail-safe:
 *   the guard then treats the account as password-less and refuses the last unlink).
 */
export async function getUserHasPassword(userId: string) {
  try {
    const authedUserId = await resolveOwnLinkedAccountUserId(userId);
    if (!authedUserId) {
      // Fail-safe: an unauthenticated / cross-user caller learns nothing and the
      // last-unlink guard treats the account as password-less.
      return JSON.stringify({ hasPassword: false });
    }
    const result = await connectionPool.query(
      "SELECT (password IS NOT NULL AND password <> '') AS has_password FROM apiome.users WHERE id = $1",
      [authedUserId]
    );
    if (result.rowCount === 0) {
      return JSON.stringify({ hasPassword: false });
    }
    return JSON.stringify({ hasPassword: !!result.rows[0].has_password });
  } catch (error: any) {
    console.error('Error checking user password state:', error);
    return JSON.stringify({ hasPassword: false });
  }
}

/**
 * Unlinks an external OAuth identity from a user, guarding the last sign-in method (OLO-2.4).
 *
 * A user must always retain at least one way to sign in. Sign-in methods are the user's linked
 * external identities plus a usable password (`getUserHasPassword`). The unlink is refused —
 * with the stable `last-sign-in-method` code — when it would remove the user's only remaining
 * method (their last linked identity and they have no usable password), because that would lock
 * them out of their own account.
 *
 * The check and delete run in one transaction with `SELECT ... FOR UPDATE` on the user row, so
 * two concurrent unlinks of a user's last two identities cannot both pass the count check and
 * strand the account. Better Auth's `account` row for the identity is deleted in the same
 * transaction (#7823).
 *
 * @param userId The owning user.
 * @param linkedAccountId The `external_auth_providers.id` of the identity to remove.
 * @returns JSON string. On success `{ success: true, provider }`. On refusal
 *   `{ success: false, code, error }` (`code` is `last-sign-in-method` for the guard; other
 *   failures — not found / not owned — carry only `error`).
 */
export async function unlinkExternalAccount(userId: string, linkedAccountId: string) {
  const authedUserId = await resolveOwnLinkedAccountUserId(userId);
  if (!authedUserId) {
    // Same wording as the not-owned case below so the response never reveals whether
    // the target account exists for another user.
    return JSON.stringify({
      success: false,
      error: 'Linked account not found or does not belong to you'
    });
  }
  userId = authedUserId;
  const client = await connectionPool.connect();
  try {
    await client.query('BEGIN');

    // Lock the user row so concurrent unlinks for this user serialize through the same lock —
    // this is what makes the "keep at least one method" count race-free.
    const userResult = await client.query(
      'SELECT password FROM apiome.users WHERE id = $1 FOR UPDATE',
      [userId]
    );
    if (userResult.rowCount === 0) {
      await client.query('ROLLBACK');
      return JSON.stringify({
        success: false,
        error: 'Linked account not found or does not belong to you'
      });
    }
    const storedPassword = userResult.rows[0].password;
    const hasUsablePassword = typeof storedPassword === 'string' && storedPassword.length > 0;

    // Confirm the identity exists and belongs to this user before we count anything.
    const ownership = await client.query(
      'SELECT id FROM apiome.external_auth_providers WHERE id = $1 AND user_id = $2',
      [linkedAccountId, userId]
    );
    if (ownership.rowCount === 0) {
      await client.query('ROLLBACK');
      return JSON.stringify({
        success: false,
        error: 'Linked account not found or does not belong to you'
      });
    }

    // Count the user's linked identities. When the password is not a usable method, the linked
    // identities are the only sign-in methods, so the last one must not be removed.
    const countResult = await client.query(
      'SELECT COUNT(*)::int AS count FROM apiome.external_auth_providers WHERE user_id = $1',
      [userId]
    );
    const identityCount = countResult.rows[0].count as number;

    if (identityCount <= 1 && !hasUsablePassword) {
      await client.query('ROLLBACK');
      return JSON.stringify({
        success: false,
        code: AUTH_ERROR_CODES.LAST_SIGN_IN_METHOD,
        error:
          'This is your only sign-in method. Set a password or link another provider before unlinking it, so you keep access to your account.'
      });
    }

    const deleted = await client.query(
      'DELETE FROM apiome.external_auth_providers WHERE id = $1 AND user_id = $2 RETURNING provider, provider_user_id',
      [linkedAccountId, userId]
    );
    // Better Auth's `account` row goes with the binding (#7823), in the same transaction.
    await deleteProviderAccountRow(
      client,
      userId,
      deleted.rows[0]?.provider,
      deleted.rows[0]?.provider_user_id
    );
    await client.query('COMMIT');

    return JSON.stringify({
      success: true,
      provider: deleted.rows[0].provider
    });
  } catch (error: any) {
    await client.query('ROLLBACK').catch(() => undefined);
    console.error('Error unlinking external account:', error);
    return JSON.stringify({ success: false, error: error.message });
  } finally {
    client.release();
  }
}

export async function getLinkedAccountByProvider(provider: string, providerUserId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT id, user_id, provider, provider_user_id, provider_email, email_verified, provider_username,
              token_expires_at, profile_data,
              created_at, last_login_at
       FROM apiome.external_auth_providers
       WHERE provider = $1 AND provider_user_id = $2`,
      [provider, providerUserId]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({ found: false });
    }

    return JSON.stringify({ found: true, account: result.rows[0] });
  } catch (error: any) {
    console.error('Error fetching linked account by provider:', error);
    return JSON.stringify({ found: false, error: error.message });
  }
}

/**
 * Refreshes the identity's per-sign-in columns. `last_login_at` is always stamped; when the current
 * OAuth response carries them, `provider_email` and `email_verified` are refreshed too so these
 * columns stay populated on *every* sign-in (OLO-1.2), not just the first link. Passing `undefined`
 * for either leaves the stored value untouched (COALESCE), so a provider response that omits the
 * email never blanks a previously-known one.
 */
export async function updateLinkedAccountLastLogin(
  provider: string,
  providerUserId: string,
  providerEmail?: string | null,
  emailVerified?: boolean
) {
  try {
    await connectionPool.query(
      `UPDATE apiome.external_auth_providers
       SET last_login_at = CURRENT_TIMESTAMP,
           provider_email = COALESCE($3, provider_email),
           email_verified = COALESCE($4, email_verified)
       WHERE provider = $1 AND provider_user_id = $2`,
      [
        provider,
        providerUserId,
        providerEmail === undefined ? null : providerEmail,
        emailVerified === undefined ? null : emailVerified,
      ]
    );

    return JSON.stringify({ success: true });
  } catch (error: any) {
    console.error('Error updating last login:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function getLinkedAccountById(accountId: string, userId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT id, user_id, provider, provider_user_id, provider_email, email_verified, provider_username,
              access_token, refresh_token, token_expires_at, profile_data,
              created_at, last_login_at
       FROM apiome.external_auth_providers
       WHERE id = $1 AND user_id = $2`,
      [accountId, userId]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({ found: false, error: 'Account not found or does not belong to user' });
    }

    return JSON.stringify({ found: true, account: withUnsealedTokens(result.rows[0]) });
  } catch (error: any) {
    console.error('Error fetching linked account by ID:', error);
    return JSON.stringify({ found: false, error: error.message });
  }
}

// Personal Access Token (PAT) Management Functions
//
// A PAT is sealed before it is written (#4960). Unlike an OAuth link, saving one is refused outright
// when token encryption is not configured: the token is the whole point of the request, so there is
// nothing useful to store without it, and it is never written in plaintext.

export async function updatePersonalAccessToken(
  userId: string,
  accountId: string,
  accessToken: string
) {
  try {
    const authedUserId = await resolveOwnLinkedAccountUserId(userId);
    if (!authedUserId) {
      return JSON.stringify({
        success: false,
        error: 'Account not found or does not belong to you'
      });
    }
    userId = authedUserId;
    if (!tokenEncryptionConfigured()) {
      return JSON.stringify({ success: false, error: TOKEN_ENCRYPTION_UNAVAILABLE_ERROR });
    }
    // Verify the account belongs to this user and update the token
    const result = await connectionPool.query(
      `UPDATE apiome.external_auth_providers 
       SET access_token = $1, last_login_at = CURRENT_TIMESTAMP
       WHERE id = $2 AND user_id = $3
       RETURNING id, provider`,
      [sealToken(accessToken), accountId, userId]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({
        success: false,
        error: 'Account not found or does not belong to you'
      });
    }

    return JSON.stringify({
      success: true,
      provider: result.rows[0].provider
    });
  } catch (error: any) {
    console.error('Error updating personal access token:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function removePersonalAccessToken(
  userId: string,
  accountId: string
) {
  try {
    const authedUserId = await resolveOwnLinkedAccountUserId(userId);
    if (!authedUserId) {
      return JSON.stringify({
        success: false,
        error: 'Account not found or does not belong to you'
      });
    }
    userId = authedUserId;
    // Verify the account belongs to this user and remove the PAT by setting it to null
    const result = await connectionPool.query(
      `UPDATE apiome.external_auth_providers 
       SET access_token = NULL
       WHERE id = $1 AND user_id = $2
       RETURNING id, provider`,
      [accountId, userId]
    );

    if (result.rowCount === 0) {
      return JSON.stringify({
        success: false,
        error: 'Account not found or does not belong to you'
      });
    }

    return JSON.stringify({
      success: true,
      provider: result.rows[0].provider
    });
  } catch (error: any) {
    console.error('Error removing personal access token:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

// =============================================================================
// TAG MANAGEMENT FUNCTIONS
// =============================================================================

/**
 * A project's tags, by name.
 *
 * A safety bound, not a page: at most `MAX_UNPAGED_ROWS` (1,000) tags are read.
 *
 * @param projectId The project.
 * @returns A JSON array of tag rows (`[]` on any error).
 */
export async function getTagsForProject(projectId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT id, project_id, name, color, description, created_at, updated_at
       FROM apiome.tags
       WHERE project_id = $1
       ORDER BY name ASC
       LIMIT $2`,
      [projectId, MAX_UNPAGED_ROWS]
    );

    return JSON.stringify(result.rows);
  } catch (error: any) {
    console.error('Error fetching tags:', error);
    return JSON.stringify([]);
  }
}

// =============================================================================
// PROPERTY TEMPLATES
// =============================================================================

export interface PropertyTemplate {
  id: string;
  name: string;
  description: string | null;
  category: string;
  schema: any;
  tags: string[];
  tenant_id: string | null;
  created_by: string | null;
  is_system: boolean;
  is_public: boolean;
  usage_count: number;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export interface PropertyTemplateCategory {
  category: string;
  count: number;
}

// =============================================================================
// CANVAS LAYOUT FUNCTIONS
// =============================================================================

/**
 * Get the default canvas layout for a version (optionally user-specific)
 */
export async function getDefaultCanvasLayout(versionId: string, userId?: string) {
  try {
    // First try to get user-specific default layout
    if (userId) {
      const userResult = await connectionPool.query(
        `SELECT id, version_id, user_id, name, is_default, viewport, nodes, edges,
                grid_settings, minimap_settings, metadata, created_at, updated_at
         FROM apiome.canvas_layouts 
         WHERE version_id = $1 AND user_id = $2 AND is_default = true`,
        [versionId, userId]
      );
      if (userResult.rowCount > 0) {
        return successResponse({ layout: userResult.rows[0] });
      }
    }

    // Fall back to shared default layout (user_id IS NULL)
    const sharedResult = await connectionPool.query(
      `SELECT id, version_id, user_id, name, is_default, viewport, nodes, edges,
              grid_settings, minimap_settings, metadata, created_at, updated_at
       FROM apiome.canvas_layouts 
       WHERE version_id = $1 AND user_id IS NULL AND is_default = true`,
      [versionId]
    );

    if (sharedResult.rowCount > 0) {
      return successResponse({ layout: sharedResult.rows[0] });
    }

    return successResponse({ layout: null });
  } catch (error: any) {
    console.error('Error fetching default canvas layout:', error);
    return errorResponse(error.message);
  }
}

/**
 * Resolve which named layout to prefer on first open: user → tenant → built-in "Development Layout".
 */
export async function getEffectiveDefaultLayoutName(
  versionId: string,
  userId: string | undefined,
  tenantId: string | undefined
) {
  try {
    if (userId) {
      const userRow = await connectionPool.query(
        `SELECT layout_name FROM apiome.user_canvas_layout_defaults
         WHERE user_id = $1 AND version_id = $2`,
        [userId, versionId]
      );
      if (userRow.rowCount && userRow.rows[0].layout_name) {
        const n = String(userRow.rows[0].layout_name).trim();
        if (n) {
          return successResponse({ layoutName: n });
        }
      }
    }
    if (tenantId) {
      const tenantRow = await connectionPool.query(
        `SELECT layout_name FROM apiome.tenant_canvas_layout_defaults
         WHERE tenant_id = $1 AND version_id = $2`,
        [tenantId, versionId]
      );
      if (tenantRow.rowCount && tenantRow.rows[0].layout_name) {
        const n = String(tenantRow.rows[0].layout_name).trim();
        if (n) {
          return successResponse({ layoutName: n });
        }
      }
    }
    return successResponse({ layoutName: 'Development Layout' });
  } catch (error: any) {
    console.error('Error resolving default layout name:', error);
    return errorResponse(error.message);
  }
}

export async function isTenantAdmin(tenantId: string) {
  try {
    const session = await getAuthSession();
    const userId = (session?.user as any)?.user_id;
    if (!userId) {
      return successResponse({ isAdmin: false });
    }
    const result = await connectionPool.query(
      `SELECT 1 FROM apiome.tenant_administrators WHERE tenant_id = $1 AND user_id = $2`,
      [tenantId, userId]
    );
    return successResponse({ isAdmin: Boolean(result.rowCount) });
  } catch (error: any) {
    console.error('Error checking tenant admin status:', error);
    return errorResponse(error.message);
  }
}

/**
 * Get a named canvas layout for a version, preferring user-specific layout.
 * For the reserved team-default name, always loads the shared (user_id = null) layout so that
 * a personal layout saved with the same name cannot shadow the team default.
 */
export async function getNamedCanvasLayout(versionId: string, userId: string | null, name: string) {
  try {
    const nameValue = name.trim();
    if (!nameValue) {
      return successResponse({ layout: null });
    }

    // The pinned team-default is always shared; never allow a personal row to shadow it.
    const isReserved = nameValue === TEAM_QUICK_SNAPSHOT_PINNED_LAYOUT_NAME;
    const effectiveUserId = isReserved ? null : userId;

    const result = await connectionPool.query(
      `SELECT id, version_id, user_id, name, is_default, viewport, nodes, edges,
              grid_settings, minimap_settings, metadata, snapshot_image, created_at, updated_at
       FROM apiome.canvas_layouts
       WHERE version_id = $1
         AND name = $2
         AND (user_id = $3 OR user_id IS NULL)
       ORDER BY (user_id = $3) DESC NULLS LAST, updated_at DESC
       LIMIT 1`,
      [versionId, nameValue, effectiveUserId]
    );

    if (result.rowCount === 0) {
      return successResponse({ layout: null });
    }

    const raw = result.rows[0];
    const snapshotImageBase64 =
      raw.snapshot_image && Buffer.isBuffer(raw.snapshot_image)
        ? raw.snapshot_image.toString('base64')
        : undefined;
    return successResponse({
      layout: {
        ...layoutRowWithoutBinarySnapshot(raw),
        ...(snapshotImageBase64 ? { snapshotImageBase64 } : {})
      }
    });
  } catch (error: any) {
    console.error('Error fetching named canvas layout:', error);
    return errorResponse(error.message);
  }
}

// ============================================================================
// CANVAS NOTES (#2394 DUX-2.1)
// Sticky notes / callouts persist as `noteNode` entries inside the default
// canvas layout's `nodes` JSON payload. These helpers read and merge them so
// exports can embed x-apiome-note / x-apiome-canvas extensions and imports can
// restore annotations.
// ============================================================================

// ============================================================================
// GROUPS MANAGEMENT
// Functions for managing canvas groups stored in dedicated tables
// ============================================================================

/* ==========================================
 * PRIMITIVES MANAGEMENT
 * ========================================== */

export interface Primitive {
  id: string;
  tenant_id: string;
  name: string;
  description: string | null;
  category: string;
  schema: any;
  tags: string[];
  created_by: string | null;
  is_system: boolean;
  is_public: boolean;
  usage_count: number;
  enabled: boolean;
  created_at: string;
  updated_at: string;
}

export async function assertProjectInTenant(projectId: string, tenantId: string): Promise<boolean> {
  const r = await connectionPool.query(
    `SELECT 1 FROM apiome.projects p WHERE p.id = $1 AND p.tenant_id = $2 AND p.deleted_at IS NULL`,
    [projectId, tenantId]
  );
  return (r.rowCount ?? 0) > 0;
}

/**
 * List named branches for a project (tips are version row ids).
 *
 * A safety bound, not a page: at most `MAX_UNPAGED_ROWS` (1,000) branches are read, by name.
 */
export async function listVersionBranches(projectId: string, tenantId: string) {
  try {
    const ok = await assertProjectInTenant(projectId, tenantId);
    if (!ok) return JSON.stringify({ success: false, error: 'Project not found' });
    const result = await connectionPool.query(
      `SELECT b.id, b.project_id, b.name, b.tip_version_id, b.is_default, b.protected, b.require_merge_path, b.created_by, b.created_at, b.updated_at,
              v.version_id AS tip_version_string
       FROM apiome.version_branches b
       JOIN apiome.versions v ON v.id = b.tip_version_id AND v.project_id = b.project_id
       JOIN apiome.projects p ON b.project_id = p.id
       WHERE b.project_id = $1 AND p.tenant_id = $2 AND v.deleted_at IS NULL
       ORDER BY b.name ASC
       LIMIT $3`,
      [projectId, tenantId, MAX_UNPAGED_ROWS]
    );
    return JSON.stringify({ success: true, branches: result.rows });
  } catch (error: any) {
    console.error('listVersionBranches:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

/** Create a named branch whose tip is an existing version (revision). */
export async function createVersionBranch(
  projectId: string,
  tenantId: string,
  name: string,
  fromVersionId: string,
  userId: string
) {
  try {
    const trimmed = name.trim();
    if (!isValidVersionBranchName(trimmed)) {
      return JSON.stringify({
        success: false,
        error:
          'Branch name must start with a letter and contain only letters, digits, . _ - / (max 255 chars)',
      });
    }
    const ok = await assertProjectInTenant(projectId, tenantId);
    if (!ok) return JSON.stringify({ success: false, error: 'Project not found' });
    const ver = await connectionPool.query(
      `SELECT v.id, v.project_id FROM apiome.versions v
       JOIN apiome.projects p ON v.project_id = p.id
       WHERE v.id = $1 AND v.project_id = $2 AND p.tenant_id = $3 AND v.deleted_at IS NULL`,
      [fromVersionId, projectId, tenantId]
    );
    if (ver.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Source version not found in this project' });
    }
    const ins = await connectionPool.query(
      `INSERT INTO apiome.version_branches (project_id, name, tip_version_id, created_by)
       VALUES ($1, $2, $3, $4)
       RETURNING id, project_id, name, tip_version_id, created_by, created_at, updated_at`,
      [projectId, trimmed, fromVersionId, userId]
    );
    return JSON.stringify({ success: true, branch: ins.rows[0] });
  } catch (error: any) {
    if (error.code === '23505') {
      return JSON.stringify({ success: false, error: 'A branch with this name already exists for this project' });
    }
    console.error('createVersionBranch:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function deleteVersionBranch(
  branchId: string,
  projectId: string,
  tenantId: string,
  userId: string,
  isTenantAdmin: boolean
) {
  try {
    const ok = await assertProjectInTenant(projectId, tenantId);
    if (!ok) return JSON.stringify({ success: false, error: 'Project not found' });
    const row = await connectionPool.query(
      `SELECT b.id, b.created_by, b.protected, b.name, b.is_default FROM apiome.version_branches b
       JOIN apiome.projects p ON b.project_id = p.id
       WHERE b.id = $1 AND b.project_id = $2 AND p.tenant_id = $3`,
      [branchId, projectId, tenantId]
    );
    if (row.rowCount === 0) return JSON.stringify({ success: false, error: 'Branch not found' });
    const br = row.rows[0] as {
      created_by: string | null;
      protected: boolean;
      name: string;
      is_default?: boolean | null;
    };
    const nameNorm = String(br.name ?? '').trim().toLowerCase();
    if (br.is_default === true) {
      return JSON.stringify({
        success: false,
        error: 'The default branch cannot be deleted',
        code: 'BRANCH_DELETE_FORBIDDEN',
      });
    }
    if (nameNorm === 'main') {
      return JSON.stringify({
        success: false,
        error: 'The main branch cannot be deleted',
        code: 'BRANCH_DELETE_FORBIDDEN',
      });
    }
    if (br.protected && !isTenantAdmin) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId,
        actorId: userId,
        action: 'branch.delete',
        resourceType: 'version_branch',
        resourceId: branchId,
        outcome: 'denied',
        detail: { reason: 'branch_protected' },
      });
      return JSON.stringify({
        success: false,
        error: 'This branch is protected and cannot be deleted',
        code: 'BRANCH_PROTECTED',
      });
    }
    if (!isTenantAdmin && br.created_by !== userId) {
      return JSON.stringify({ success: false, error: 'Only the branch creator or a tenant admin can delete this branch' });
    }
    await connectionPool.query(`DELETE FROM apiome.version_branches WHERE id = $1`, [branchId]);
    if (br.protected && isTenantAdmin) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId,
        actorId: userId,
        action: 'branch.delete',
        resourceType: 'version_branch',
        resourceId: branchId,
        outcome: 'allowed',
        detail: { reason: 'admin_override_branch_protection' },
      });
    }
    return JSON.stringify({ success: true });
  } catch (error: any) {
    console.error('deleteVersionBranch:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

/** Tenant admins only: set branch protection policy (Git-like branch protection). */
export async function updateVersionBranchProtection(
  branchId: string,
  projectId: string,
  tenantId: string,
  userId: string,
  isTenantAdmin: boolean,
  branchProtected?: boolean,
  requireMergePath?: boolean
) {
  try {
    if (!isTenantAdmin) {
      return JSON.stringify({
        success: false,
        error: 'Only tenant administrators can change branch protection',
        code: 'FORBIDDEN',
      });
    }
    const hasProtected = typeof branchProtected === 'boolean';
    const hasRequireMerge = typeof requireMergePath === 'boolean';
    if (!hasProtected && !hasRequireMerge) {
      return JSON.stringify({
        success: false,
        error: 'Provide protected and/or requireMergePath',
        code: 'INVALID_INPUT',
      });
    }
    const ok = await assertProjectInTenant(projectId, tenantId);
    if (!ok) return JSON.stringify({ success: false, error: 'Project not found' });
    const sets: string[] = [];
    const params: unknown[] = [];
    let n = 1;
    if (hasProtected) {
      sets.push(`protected = $${n++}`);
      params.push(branchProtected);
    }
    if (hasRequireMerge) {
      sets.push(`require_merge_path = $${n++}`);
      params.push(requireMergePath);
    }
    sets.push('updated_at = CURRENT_TIMESTAMP');
    const whereStart = n;
    params.push(branchId, projectId, tenantId);
    const upd = await connectionPool.query(
      `UPDATE apiome.version_branches b SET ${sets.join(', ')}
       FROM apiome.projects p
       WHERE b.id = $${whereStart} AND b.project_id = $${whereStart + 1} AND b.project_id = p.id AND p.tenant_id = $${whereStart + 2}
       RETURNING b.id, b.project_id, b.name, b.tip_version_id, b.protected, b.require_merge_path, b.created_by, b.created_at, b.updated_at`,
      params
    );
    if (upd.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Branch not found' });
    }
    const auditDetail: Record<string, boolean> = {};
    if (hasProtected) auditDetail.protected = branchProtected as boolean;
    if (hasRequireMerge) auditDetail.requireMergePath = requireMergePath as boolean;
    await insertVersionProtectionAudit({
      tenantId,
      projectId,
      actorId: userId,
      action: 'branch.protection_policy',
      resourceType: 'version_branch',
      resourceId: branchId,
      outcome: 'policy_change',
      detail: auditDetail,
    });
    return JSON.stringify({ success: true, branch: upd.rows[0] });
  } catch (error: any) {
    console.error('updateVersionBranchProtection:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

/** Tenant admins only: lock or unlock a schema revision against soft-delete. */
export async function setVersionRevisionLock(
  versionRecordId: string,
  projectId: string,
  tenantId: string,
  userId: string,
  isTenantAdmin: boolean,
  revisionLocked: boolean
) {
  try {
    if (!isTenantAdmin) {
      return JSON.stringify({
        success: false,
        error: 'Only tenant administrators can lock or unlock revisions',
        code: 'FORBIDDEN',
      });
    }
    const ok = await assertProjectInTenant(projectId, tenantId);
    if (!ok) return JSON.stringify({ success: false, error: 'Project not found' });
    const upd = await connectionPool.query(
      `UPDATE apiome.versions v SET revision_locked = $1, updated_at = CURRENT_TIMESTAMP
       FROM apiome.projects p
       WHERE v.id = $2 AND v.project_id = $3 AND v.project_id = p.id AND p.tenant_id = $4 AND v.deleted_at IS NULL
       RETURNING v.id, v.project_id, v.version_id, v.revision_locked`,
      [revisionLocked, versionRecordId, projectId, tenantId]
    );
    if (upd.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Version not found' });
    }
    await insertVersionProtectionAudit({
      tenantId,
      projectId,
      actorId: userId,
      action: 'version.revision_lock',
      resourceType: 'version',
      resourceId: versionRecordId,
      outcome: 'policy_change',
      detail: { revision_locked: revisionLocked },
    });
    return JSON.stringify({ success: true, version: upd.rows[0] });
  } catch (error: any) {
    console.error('setVersionRevisionLock:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

/**
 * List named tags for a project (pointers to version row ids).
 *
 * A safety bound, not a page: at most `MAX_UNPAGED_ROWS` (1,000) tags are read, by name.
 */
export async function listVersionTags(projectId: string, tenantId: string) {
  try {
    const ok = await assertProjectInTenant(projectId, tenantId);
    if (!ok) return JSON.stringify({ success: false, error: 'Project not found' });
    const result = await connectionPool.query(
      `SELECT t.id, t.project_id, t.version_id, t.name, t.message, t.channel, t.immutable, t.protected,
              t.created_by, t.created_at, t.updated_at, v.version_id AS target_version_string
       FROM apiome.version_tags t
       JOIN apiome.versions v ON v.id = t.version_id AND v.project_id = t.project_id
       JOIN apiome.projects p ON t.project_id = p.id
       WHERE t.project_id = $1 AND p.tenant_id = $2 AND v.deleted_at IS NULL
       ORDER BY t.name ASC
       LIMIT $3`,
      [projectId, tenantId, MAX_UNPAGED_ROWS]
    );
    return JSON.stringify({ success: true, tags: result.rows });
  } catch (error: any) {
    console.error('listVersionTags:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

/** Create a tag pointing at an existing schema revision (version row). */
export async function createVersionTag(
  projectId: string,
  tenantId: string,
  name: string,
  targetVersionId: string,
  userId: string,
  opts?: { message?: string | null; channel?: string | null; immutable?: boolean; protected?: boolean },
  isTenantAdmin = false
) {
  try {
    const trimmed = name.trim();
    if (!isValidVersionTagName(trimmed)) {
      return JSON.stringify({
        success: false,
        error:
          'Tag name must be 1–255 chars, start with a letter or digit, and contain only letters, digits, . _ - /',
      });
    }
    const wantProtected = Boolean(opts?.protected);
    if (wantProtected && !isTenantAdmin) {
      return JSON.stringify({
        success: false,
        error: 'Only tenant administrators can create a protected tag',
        code: 'PROTECTED_TAG_ADMIN_ONLY',
      });
    }
    const ok = await assertProjectInTenant(projectId, tenantId);
    if (!ok) return JSON.stringify({ success: false, error: 'Project not found' });
    const ver = await connectionPool.query(
      `SELECT v.id FROM apiome.versions v
       JOIN apiome.projects p ON v.project_id = p.id
       WHERE v.id = $1 AND v.project_id = $2 AND p.tenant_id = $3 AND v.deleted_at IS NULL`,
      [targetVersionId, projectId, tenantId]
    );
    if (ver.rowCount === 0) {
      return JSON.stringify({ success: false, error: 'Target version not found in this project' });
    }
    const message = opts?.message?.trim() || null;
    const channel =
      opts?.channel && String(opts.channel).trim() ? String(opts.channel).trim().slice(0, 64) : null;
    const immutable = Boolean(opts?.immutable);
    const ins = await connectionPool.query(
      `INSERT INTO apiome.version_tags (project_id, version_id, name, message, channel, immutable, protected, created_by)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
       RETURNING id, project_id, version_id, name, message, channel, immutable, protected, created_by, created_at, updated_at`,
      [projectId, targetVersionId, trimmed, message, channel, immutable, wantProtected, userId]
    );
    return JSON.stringify({ success: true, tag: ins.rows[0] });
  } catch (error: any) {
    if (error.code === '23505') {
      return JSON.stringify({
        success: false,
        error: 'A tag with this name already exists for this project',
        code: 'TAG_NAME_CONFLICT',
      });
    }
    console.error('createVersionTag:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function updateVersionTag(
  tagId: string,
  projectId: string,
  tenantId: string,
  userId: string,
  isTenantAdmin: boolean,
  body: { versionId?: string; immutable?: boolean; protected?: boolean }
) {
  try {
    const ok = await assertProjectInTenant(projectId, tenantId);
    if (!ok) return JSON.stringify({ success: false, error: 'Project not found' });
    const row = await connectionPool.query(
      `SELECT t.id, t.version_id, t.immutable, t.protected, t.created_by
       FROM apiome.version_tags t
       JOIN apiome.projects p ON t.project_id = p.id
       WHERE t.id = $1 AND t.project_id = $2 AND p.tenant_id = $3`,
      [tagId, projectId, tenantId]
    );
    if (row.rowCount === 0) return JSON.stringify({ success: false, error: 'Tag not found' });
    const tag = row.rows[0] as {
      id: string;
      version_id: string;
      immutable: boolean;
      protected: boolean;
      created_by: string | null;
    };
    if (tag.immutable) {
      return JSON.stringify({
        success: false,
        error: 'This tag is immutable and cannot be changed',
        code: 'TAG_IMMUTABLE',
      });
    }
    if (body.protected !== undefined && !isTenantAdmin) {
      return JSON.stringify({
        success: false,
        error: 'Only tenant administrators can change tag protection policy',
        code: 'TAG_PROTECT_POLICY_ADMIN_ONLY',
      });
    }
    if (tag.protected && !isTenantAdmin) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId,
        actorId: userId,
        action: 'tag.update',
        resourceType: 'version_tag',
        resourceId: tagId,
        outcome: 'denied',
        detail: { reason: 'tag_protected' },
      });
      return JSON.stringify({
        success: false,
        error: 'This tag is protected: only tenant admins may move it or change policy',
        code: 'TAG_PROTECTED',
      });
    }
    if (!isTenantAdmin && tag.created_by !== userId) {
      return JSON.stringify({
        success: false,
        error: 'Only the tag creator or a tenant admin can update this tag',
      });
    }
    const newVersionId = typeof body.versionId === 'string' ? body.versionId.trim() : '';
    const wantImmutable = body.immutable === true;
    const policyProtected =
      typeof body.protected === 'boolean' ? body.protected : undefined;
    if (newVersionId) {
      const ver = await connectionPool.query(
        `SELECT v.id FROM apiome.versions v
         JOIN apiome.projects p ON v.project_id = p.id
         WHERE v.id = $1 AND v.project_id = $2 AND p.tenant_id = $3 AND v.deleted_at IS NULL`,
        [newVersionId, projectId, tenantId]
      );
      if (ver.rowCount === 0) {
        return JSON.stringify({ success: false, error: 'Target version not found in this project' });
      }
    }
    if (!newVersionId && !wantImmutable && policyProtected === undefined) {
      return JSON.stringify({
        success: false,
        error: 'Provide versionId, immutable: true, and/or protected (admin only)',
      });
    }
    const sets: string[] = ['updated_at = CURRENT_TIMESTAMP'];
    const params: unknown[] = [];
    if (newVersionId) {
      params.push(newVersionId);
      sets.push(`version_id = $${params.length}`);
    }
    if (wantImmutable) {
      sets.push('immutable = true');
    }
    if (policyProtected !== undefined) {
      params.push(policyProtected);
      sets.push(`protected = $${params.length}`);
    }
    params.push(tagId, projectId);
    const idSlot = params.length - 1;
    const projSlot = params.length;
    const upd = await connectionPool.query(
      `UPDATE apiome.version_tags SET ${sets.join(', ')}
       WHERE id = $${idSlot} AND project_id = $${projSlot}
       RETURNING id, project_id, version_id, name, message, channel, immutable, protected, created_by, created_at, updated_at`,
      params
    );
    if (tag.protected && isTenantAdmin && (newVersionId || wantImmutable)) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId,
        actorId: userId,
        action: 'tag.update',
        resourceType: 'version_tag',
        resourceId: tagId,
        outcome: 'allowed',
        detail: { reason: 'admin_override_tag_protection' },
      });
    }
    if (policyProtected !== undefined) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId,
        actorId: userId,
        action: 'tag.protection_policy',
        resourceType: 'version_tag',
        resourceId: tagId,
        outcome: 'policy_change',
        detail: { protected: policyProtected },
      });
    }
    return JSON.stringify({ success: true, tag: upd.rows[0] });
  } catch (error: any) {
    console.error('updateVersionTag:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

export async function deleteVersionTag(
  tagId: string,
  projectId: string,
  tenantId: string,
  userId: string,
  isTenantAdmin: boolean
) {
  try {
    const ok = await assertProjectInTenant(projectId, tenantId);
    if (!ok) return JSON.stringify({ success: false, error: 'Project not found' });
    const row = await connectionPool.query(
      `SELECT t.id, t.immutable, t.protected, t.created_by FROM apiome.version_tags t
       JOIN apiome.projects p ON t.project_id = p.id
       WHERE t.id = $1 AND t.project_id = $2 AND p.tenant_id = $3`,
      [tagId, projectId, tenantId]
    );
    if (row.rowCount === 0) return JSON.stringify({ success: false, error: 'Tag not found' });
    const tag = row.rows[0] as { immutable: boolean; protected: boolean; created_by: string | null };
    if (tag.immutable) {
      return JSON.stringify({
        success: false,
        error: 'This tag is immutable and cannot be deleted',
        code: 'TAG_IMMUTABLE',
      });
    }
    if (tag.protected && !isTenantAdmin) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId,
        actorId: userId,
        action: 'tag.delete',
        resourceType: 'version_tag',
        resourceId: tagId,
        outcome: 'denied',
        detail: { reason: 'tag_protected' },
      });
      return JSON.stringify({
        success: false,
        error: 'This tag is protected and cannot be deleted',
        code: 'TAG_PROTECTED',
      });
    }
    if (!isTenantAdmin && tag.created_by !== userId) {
      return JSON.stringify({
        success: false,
        error: 'Only the tag creator or a tenant admin can delete this tag',
      });
    }
    await connectionPool.query(`DELETE FROM apiome.version_tags WHERE id = $1`, [tagId]);
    if (tag.protected && isTenantAdmin) {
      await insertVersionProtectionAudit({
        tenantId,
        projectId,
        actorId: userId,
        action: 'tag.delete',
        resourceType: 'version_tag',
        resourceId: tagId,
        outcome: 'allowed',
        detail: { reason: 'admin_override_tag_protection' },
      });
    }
    return JSON.stringify({ success: true });
  } catch (error: any) {
    console.error('deleteVersionTag:', error);
    return JSON.stringify({ success: false, error: error.message });
  }
}

