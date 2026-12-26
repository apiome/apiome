const connectionPool = require('./db');
const bcrypt = require('bcrypt');
import {
  entitlementLimitsFromLicenseSeats,
  FREE_ENTITLEMENT_LIMITS,
  FREE_PLAN_CODE,
} from './entitlement-limits-from-license-seats';
import { insertFreeTierEntitlements } from './plan-entitlements';
import { rollbackWith, withTransaction } from './with-transaction';
import {
  upsertCredentialAccountPassword,
  clearCredentialAccountPassword,
} from './credential-account';
import { tenantPurgeGraceDays } from './tenant-purge';

import {
  InvalidCursorError,
  clampListLimit,
  cursorTimestampSql,
  decodeKeyCursor,
  decodeTimeIdCursor,
  encodeKeyCursor,
  encodeTimeIdCursor,
  pageOf,
  searchPattern,
  withoutCursorColumns,
  type ListPage,
  type ListPageOptions,
} from './list-bounds';

// Helper to standardize error responses
const errorResponse = (error: string) => JSON.stringify({ success: false, error });
const successResponse = (data: any = {}) => JSON.stringify({ success: true, ...data });

// ==================== Paged lists (DBP-1.13, #7196) ====================

/**
 * What every paged admin list accepts: a page size (at most `MAX_LIST_ROWS`, 200; 50 when
 * omitted), the previous page's cursor, and a search the database applies — a capped list is
 * only usable when the reader can narrow it past the cap.
 */
export interface AdminListOptions extends ListPageOptions {
  /** Text matched, case-insensitively and anywhere, against the list's name-like columns. */
  search?: string | null;
}

/** How one admin list is read a page at a time. */
interface AdminPageQuery {
  /** The `SELECT` list (the cursor columns are added to it). */
  select: string;
  /** `FROM …` with its joins. */
  from: string;
  /** `WHERE` conditions, ANDed; they may use the placeholders of `params`. */
  where: string[];
  /** The parameters `where` already refers to. */
  params: unknown[];
  /** SQL expressions the `search` text is matched against. */
  searchColumns: string[];
  /**
   * The ordering, which is also the keyset:
   * - `time-id`: `timestamp DESC, id DESC`, cursor `{"t", "i"}`;
   * - `key`: every key ascending, cursor `{"k": [...]}`; `cast` is the placeholder's type.
   */
  order:
    | { kind: 'time-id'; timestamp: string; id: string }
    | { kind: 'key'; keys: Array<{ sql: string; cast: string }> };
}

/**
 * Read one page of an admin list: `limit + 1` rows after the cursor, in keyset order.
 *
 * @param query The list.
 * @param options The page size, cursor and search.
 * @returns The page, its rows free of the cursor-only columns.
 * @throws InvalidCursorError The cursor is not one this list issued.
 */
async function readAdminPage(
  query: AdminPageQuery,
  options: AdminListOptions = {}
): Promise<ListPage<Record<string, unknown>>> {
  const limit = clampListLimit(options?.limit);
  const params = [...query.params];
  const where = [...query.where];
  const bind = (value: unknown) => {
    params.push(value);
    return `$${params.length}`;
  };

  const pattern = searchPattern(options?.search);
  if (pattern && query.searchColumns.length > 0) {
    const placeholder = bind(pattern);
    where.push(`(${query.searchColumns.map((column) => `${column} ILIKE ${placeholder}`).join(' OR ')})`);
  }

  let cursorColumns: string[];
  let cursorSelect: string;
  let orderBy: string;
  let cursorOf: (row: Record<string, unknown>) => string;

  if (query.order.kind === 'time-id') {
    // A missing timestamp sorts as the epoch, so the row comparison always has a value.
    const stamp = `COALESCE(${query.order.timestamp}, 'epoch'::timestamptz)`;
    const id = query.order.id;
    cursorColumns = ['cursor_ts', 'cursor_id'];
    cursorSelect = `${cursorTimestampSql(stamp)} AS cursor_ts, (${id})::text AS cursor_id`;
    orderBy = `${stamp} DESC, ${id} DESC`;
    cursorOf = (row) => encodeTimeIdCursor(String(row.cursor_ts), String(row.cursor_id));
    if (options?.cursor) {
      const { t, i } = decodeTimeIdCursor(options.cursor);
      where.push(`(${stamp}, ${id}) < (${bind(t)}::timestamptz, ${bind(i)}::uuid)`);
    }
  } else {
    const keys = query.order.keys;
    cursorColumns = keys.map((_, index) => `cursor_k${index}`);
    cursorSelect = keys.map((key, index) => `(${key.sql})::text AS cursor_k${index}`).join(', ');
    orderBy = keys.map((key) => key.sql).join(', ');
    cursorOf = (row) => encodeKeyCursor(cursorColumns.map((column) => row[column]));
    if (options?.cursor) {
      const values = decodeKeyCursor(options.cursor, keys.length);
      if (!values.every((value) => typeof value === 'string')) {
        throw new InvalidCursorError('cursor does not match this list');
      }
      const placeholders = keys.map((key, index) => `${bind(values[index])}::${key.cast}`);
      where.push(`(${keys.map((key) => key.sql).join(', ')}) > (${placeholders.join(', ')})`);
    }
  }

  const result = await connectionPool.query(
    `SELECT ${query.select}, ${cursorSelect}
       ${query.from}
       WHERE ${where.join(' AND ')}
       ORDER BY ${orderBy}
       LIMIT ${bind(limit + 1)}`,
    params
  );
  const page = pageOf(result.rows as Record<string, unknown>[], limit, cursorOf);
  return { ...page, items: page.items.map((row) => withoutCursorColumns(row, cursorColumns)) };
}

/**
 * The response of a paged admin list: the rows under the key the list has always used, plus
 * `hasMore` and `nextCursor`.
 *
 * @param key The rows' key (`users`, `tenants`, `templates`).
 * @param page The page.
 * @param extra Further fields to carry.
 * @returns The JSON envelope.
 */
const pageResponse = (
  key: string,
  page: ListPage<Record<string, unknown>>,
  extra: Record<string, unknown> = {}
) => successResponse({ [key]: page.items, hasMore: page.hasMore, nextCursor: page.nextCursor, ...extra });

/**
 * The error envelope of a failed list read; a cursor this list did not issue reads as such.
 *
 * @param error What was thrown.
 * @returns The JSON envelope.
 */
const listErrorResponse = (error: unknown) =>
  errorResponse(
    error instanceof InvalidCursorError
      ? 'Invalid cursor'
      : error instanceof Error
        ? error.message
        : String(error)
  );

// ==================== User Management ====================

/**
 * One page of the live users, newest first (`created_at DESC, id DESC`).
 *
 * @param options Page size, cursor, and a search over name and email.
 * @returns `{ success, users, hasMore, nextCursor }`.
 */
export async function getAllUsers(options: AdminListOptions = {}) {
  try {
    const page = await readAdminPage(
      {
        select: 'id, name, email, verified, enabled, created_at, updated_at, deleted_at',
        from: 'FROM apiome.users',
        where: ['deleted_at IS NULL'],
        params: [],
        searchColumns: ['name', 'email'],
        order: { kind: 'time-id', timestamp: 'created_at', id: 'id' },
      },
      options
    );
    return pageResponse('users', page);
  } catch (error: any) {
    console.error('Error fetching users:', error);
    return listErrorResponse(error);
  }
}

/**
 * Get a single user by ID
 */
export async function getUserById(userId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT id, name, email, verified, enabled, created_at, updated_at
       FROM apiome.users 
       WHERE id = $1 AND deleted_at IS NULL`,
      [userId]
    );

    if (result.rows.length === 0) {
      return errorResponse('User not found');
    }

    return successResponse({ user: result.rows[0] });
  } catch (error: any) {
    console.error('Error fetching user:', error);
    return errorResponse(error.message);
  }
}

/**
 * Create a new user
 */
export async function createUser(
  name: string,
  email: string,
  password: string,
  verified: boolean = true,
  enabled: boolean = true
) {
  try {
    // Check if a live user already has the address. A deleted account no longer holds it (V319
    // moves it to `deleted_email`); the filter also covers a row deleted before that ran.
    const existingUser = await connectionPool.query(
      'SELECT id FROM apiome.users WHERE lower(email) = lower($1) AND deleted_at IS NULL',
      [email]
    );

    if (existingUser.rowCount > 0) {
      return errorResponse('User with this email already exists');
    }

    // Password should already be hashed if coming from signup
    // If not hashed (manual creation), hash it
    let hashedPassword = password;
    if (!password.startsWith('$2a$') && !password.startsWith('$2b$')) {
      const saltRounds = 10;
      hashedPassword = await bcrypt.hash(password, saltRounds);
    }

    const result = await connectionPool.query(
      `INSERT INTO apiome.users (name, email, password, verified, enabled)
       VALUES ($1, $2, $3, $4, $5)
       RETURNING id, name, email, verified, enabled, created_at`,
      [name, email, hashedPassword, verified, enabled]
    );

    // Mirror the credential password into the Better Auth account model (OLO-10.5). An empty hash
    // (OAuth-provisioned user) clears the row rather than creating a credential login. Best-effort.
    await upsertCredentialAccountPassword(result.rows[0].id, hashedPassword);

    // The Free plan, as self-signup gives it (RCU-5, #7809). Best-effort: the account exists, and
    // an account with no entitlement row is held to the Free limits anyway.
    try {
      await insertFreeTierEntitlements(result.rows[0].id);
    } catch (entitlementError) {
      console.error('Error giving a new user the Free plan:', entitlementError);
    }

    return successResponse({ user: result.rows[0] });
  } catch (error: any) {
    console.error('Error creating user:', error);
    return errorResponse(error.message);
  }
}

/**
 * Clears a user's password to the empty-string "no usable credential" sentinel.
 *
 * `apiome.users.password` is `NOT NULL`, so an account with no password login is represented by
 * an empty string (credentials login treats a falsy password as "no password"). OAuth self-signup
 * provisions the user with a throwaway random password to satisfy the column, then calls this to
 * mark the account password-less — which is what lets the OLO-2.4 last-sign-in-method guard tell a
 * genuine credentials user (who may unlink their last identity) from an OAuth-only user (who may
 * not). A user can later establish a real password through the normal credential flow.
 *
 * @param userId The user to mark password-less.
 * @returns JSON string `{ success: boolean, error? }`.
 */
export async function clearUserPassword(userId: string) {
  try {
    const result = await connectionPool.query(
      "UPDATE apiome.users SET password = '', updated_at = CURRENT_TIMESTAMP WHERE id = $1 RETURNING id",
      [userId]
    );
    if (result.rowCount === 0) {
      return errorResponse('User not found');
    }
    // Mark the account password-less on the Better Auth model too (OLO-10.5): remove the credential
    // account row so no email/password login survives the relocation. Best-effort.
    await clearCredentialAccountPassword(result.rows[0].id);
    return successResponse({ id: result.rows[0].id });
  } catch (error: any) {
    console.error('Error clearing user password:', error);
    return errorResponse(error.message);
  }
}

/**
 * Update a user's details from the admin console.
 *
 * Setting `enabled: false` also deletes every Better Auth session the user holds, in the same
 * transaction, so a disabled user is signed out everywhere at once (RCU-1, #7805).
 *
 * @param userId The user to update.
 * @param updates The fields to change; at least one is required.
 * @returns JSON string `{ success: true, user }`, or `{ success: false, error }` when nothing was
 *   given, the user does not exist or is deleted, or the database refused.
 */
export async function updateUser(
  userId: string,
  updates: {
    name?: string;
    verified?: boolean;
    enabled?: boolean;
    /** Suite Access (V320): shows the Designer and Developer suites. Set only here, per user. */
    suite_access?: boolean;
  }
) {
  try {
    const updateFields: string[] = [];
    const values: any[] = [];
    let paramIndex = 1;

    if (updates.name !== undefined) {
      updateFields.push(`name = $${paramIndex++}`);
      values.push(updates.name);
    }
    if (updates.verified !== undefined) {
      updateFields.push(`verified = $${paramIndex++}`);
      values.push(updates.verified);
    }
    if (updates.enabled !== undefined) {
      updateFields.push(`enabled = $${paramIndex++}`);
      values.push(updates.enabled);
    }
    if (updates.suite_access !== undefined) {
      updateFields.push(`suite_access = $${paramIndex++}`);
      values.push(updates.suite_access);
    }

    if (updateFields.length === 0) {
      return errorResponse('No updates provided');
    }

    updateFields.push(`updated_at = CURRENT_TIMESTAMP`);
    values.push(userId);

    // One transaction: disabling an account also ends every session it holds (RCU-1, #7805), so the
    // user is signed out at once rather than when a 30-day sliding session finally lapses.
    return await withTransaction(async (client) => {
      const result = await client.query(
        `UPDATE apiome.users
         SET ${updateFields.join(', ')}
         WHERE id = $${paramIndex} AND deleted_at IS NULL
         RETURNING id, name, email, verified, enabled, suite_access, updated_at`,
        values
      );

      if (result.rowCount === 0) {
        return rollbackWith(errorResponse('User not found or already deleted'));
      }

      if (updates.enabled === false) {
        await client.query('DELETE FROM apiome.session WHERE "userId" = $1', [userId]);
      }

      return successResponse({ user: result.rows[0] });
    });
  } catch (error: any) {
    console.error('Error updating user:', error);
    return errorResponse(error.message);
  }
}

/**
 * Soft delete a user
 */
export async function deleteUser(userId: string) {
  // One transaction: the account is marked deleted and its email address and sign-in identities
  // are released together (V319), so the person can sign up again with the same address or
  // provider, and nothing that could still sign in survives.
  try {
    return await withTransaction(async (client) => {
      const result = await client.query(
        `UPDATE apiome.users
         SET deleted_at = CURRENT_TIMESTAMP,
             enabled = false,
             deleted_email = email,
             email = 'deleted+' || id::text || '@deleted.invalid',
             updated_at = CURRENT_TIMESTAMP
         WHERE id = $1 AND deleted_at IS NULL
         RETURNING id`,
        [userId]
      );

      if (result.rowCount === 0) {
        return rollbackWith(errorResponse('User not found or already deleted'));
      }

      await client.query('DELETE FROM apiome.session WHERE "userId" = $1', [userId]);
      await client.query('DELETE FROM apiome.account WHERE "userId" = $1', [userId]);
      await client.query('DELETE FROM apiome.external_auth_providers WHERE user_id = $1', [userId]);
      await client.query('DELETE FROM apiome.email_verification_token WHERE user_id = $1', [userId]);

      return successResponse({ message: 'User deleted successfully' });
    });
  } catch (error: any) {
    console.error('Error deleting user:', error);
    return errorResponse(error.message);
  }
}

/**
 * Get user statistics
 */
export async function getUserStats() {
  try {
    const result = await connectionPool.query(
      `SELECT 
        COUNT(*) FILTER (WHERE deleted_at IS NULL) as total_users,
        COUNT(*) FILTER (WHERE enabled = true AND deleted_at IS NULL) as enabled_users,
        COUNT(*) FILTER (WHERE verified = true AND deleted_at IS NULL) as verified_users,
        COUNT(*) FILTER (WHERE created_at > NOW() - INTERVAL '30 days' AND deleted_at IS NULL) as new_users_30_days,
        COUNT(*) FILTER (WHERE created_at > NOW() - INTERVAL '7 days' AND deleted_at IS NULL) as new_users_7_days
       FROM apiome.users`
    );

    return successResponse({ stats: result.rows[0] });
  } catch (error: any) {
    console.error('Error fetching user stats:', error);
    return errorResponse(error.message);
  }
}

// ==================== Tenant Management ====================

/**
 * One page of the live tenants, newest first (`created_at DESC, id DESC`).
 *
 * @param options Page size, cursor, and a search over name and slug.
 * @returns `{ success, tenants, hasMore, nextCursor }`.
 */
export async function getAllTenants(options: AdminListOptions = {}) {
  try {
    const page = await readAdminPage(
      {
        select: 'id, name, description, slug, enabled, created_at, updated_at',
        from: 'FROM apiome.tenants',
        where: ['deleted_at IS NULL'],
        params: [],
        searchColumns: ['name', 'slug'],
        order: { kind: 'time-id', timestamp: 'created_at', id: 'id' },
      },
      options
    );
    return pageResponse('tenants', page);
  } catch (error: any) {
    console.error('Error fetching tenants:', error);
    return listErrorResponse(error);
  }
}

/**
 * One page of the live tenants with their member, administrator and project counts, newest
 * first (`created_at DESC, id DESC`).
 *
 * The counts are correlated subqueries over the page's tenants, so a page costs the same
 * whatever the number of tenants (the three-way join this replaces multiplied members by
 * administrators by projects for every tenant before grouping).
 *
 * `includeTotals` adds the console's four headline numbers, counted in SQL over every live
 * tenant — the page in hand can no longer answer them.
 *
 * @param options Page size, cursor, a search over name and slug, and `includeTotals`.
 * @returns `{ success, tenants, hasMore, nextCursor }`, plus
 *   `totals: { tenant_count, active_count, user_count, admin_count }` when asked for.
 */
export async function getTenantStats(options: AdminListOptions & { includeTotals?: boolean } = {}) {
  try {
    const page = await readAdminPage(
      {
        select: `t.id,
        t.name,
        t.slug,
        t.enabled,
        (SELECT COUNT(DISTINCT tu.user_id) FROM apiome.tenant_users tu WHERE tu.tenant_id = t.id) as user_count,
        (SELECT COUNT(DISTINCT ta.user_id) FROM apiome.tenant_administrators ta WHERE ta.tenant_id = t.id) as admin_count,
        (SELECT COUNT(*) FROM apiome.projects p WHERE p.tenant_id = t.id AND p.deleted_at IS NULL) as project_count`,
        from: 'FROM apiome.tenants t',
        where: ['t.deleted_at IS NULL'],
        params: [],
        searchColumns: ['t.name', 't.slug'],
        order: { kind: 'time-id', timestamp: 't.created_at', id: 't.id' },
      },
      options
    );
    if (!options?.includeTotals) return pageResponse('tenants', page);

    const totals = await connectionPool.query(
      `SELECT
         (SELECT COUNT(*) FROM apiome.tenants t WHERE t.deleted_at IS NULL)::int AS tenant_count,
         (SELECT COUNT(*) FROM apiome.tenants t WHERE t.deleted_at IS NULL AND t.enabled)::int AS active_count,
         (SELECT COUNT(DISTINCT (tu.tenant_id, tu.user_id))
            FROM apiome.tenant_users tu
            JOIN apiome.tenants t ON t.id = tu.tenant_id AND t.deleted_at IS NULL)::int AS user_count,
         (SELECT COUNT(DISTINCT (ta.tenant_id, ta.user_id))
            FROM apiome.tenant_administrators ta
            JOIN apiome.tenants t ON t.id = ta.tenant_id AND t.deleted_at IS NULL)::int AS admin_count`
    );
    return pageResponse('tenants', page, { totals: totals.rows[0] ?? null });
  } catch (error: any) {
    console.error('Error fetching tenant stats:', error);
    return listErrorResponse(error);
  }
}

/**
 * One page of a tenant's members, most recently added first (`added_at DESC, id DESC`).
 *
 * @param tenantId The tenant.
 * @param options Page size, cursor, and a search over name and email.
 * @returns `{ success, users, hasMore, nextCursor }`.
 */
export async function getTenantUsers(tenantId: string, options: AdminListOptions = {}) {
  try {
    const page = await readAdminPage(
      {
        select: `u.id,
        u.name,
        u.email,
        u.verified,
        u.enabled,
        tu.created_at as added_at,
        EXISTS(SELECT 1 FROM apiome.tenant_administrators ta WHERE ta.tenant_id = $1 AND ta.user_id = u.id) as is_admin`,
        from: `FROM apiome.users u
       JOIN apiome.tenant_users tu ON u.id = tu.user_id`,
        where: ['tu.tenant_id = $1', 'u.deleted_at IS NULL'],
        params: [tenantId],
        searchColumns: ['u.name', 'u.email'],
        order: { kind: 'time-id', timestamp: 'tu.created_at', id: 'u.id' },
      },
      options
    );
    return pageResponse('users', page);
  } catch (error: any) {
    console.error('Error fetching tenant users:', error);
    return listErrorResponse(error);
  }
}

/**
 * Create a new tenant
 */
export async function createTenant(
  name: string,
  description: string,
  slug: string,
  enabled: boolean = true
) {
  try {
    // Check if slug already exists
    const existingTenant = await connectionPool.query(
      'SELECT id FROM apiome.tenants WHERE slug = $1 AND deleted_at IS NULL',
      [slug]
    );

    if (existingTenant.rowCount > 0) {
      return errorResponse('A tenant with this slug already exists');
    }

    const result = await connectionPool.query(
      `INSERT INTO apiome.tenants (name, description, slug, enabled)
       VALUES ($1, $2, $3, $4)
       RETURNING id, name, description, slug, enabled, created_at`,
      [name, description, slug, enabled]
    );

    return successResponse({ tenant: result.rows[0] });
  } catch (error: any) {
    console.error('Error creating tenant:', error);
    return errorResponse(error.message);
  }
}

/**
 * Update tenant details
 */
export async function updateTenant(
  tenantId: string,
  updates: {
    name?: string;
    description?: string;
    slug?: string;
    enabled?: boolean;
  }
) {
  try {
    const updateFields: string[] = [];
    const values: any[] = [];
    let paramIndex = 1;

    if (updates.name !== undefined) {
      updateFields.push(`name = $${paramIndex++}`);
      values.push(updates.name);
    }
    if (updates.description !== undefined) {
      updateFields.push(`description = $${paramIndex++}`);
      values.push(updates.description);
    }
    if (updates.slug !== undefined) {
      // Check if slug is already taken by another tenant
      const existingTenant = await connectionPool.query(
        'SELECT id FROM apiome.tenants WHERE slug = $1 AND id != $2 AND deleted_at IS NULL',
        [updates.slug, tenantId]
      );

      if (existingTenant.rowCount > 0) {
        return errorResponse('This slug is already taken by another tenant');
      }

      updateFields.push(`slug = $${paramIndex++}`);
      values.push(updates.slug);
    }
    if (updates.enabled !== undefined) {
      updateFields.push(`enabled = $${paramIndex++}`);
      values.push(updates.enabled);
    }

    if (updateFields.length === 0) {
      return errorResponse('No updates provided');
    }

    updateFields.push(`updated_at = CURRENT_TIMESTAMP`);
    values.push(tenantId);

    const result = await connectionPool.query(
      `UPDATE apiome.tenants 
       SET ${updateFields.join(', ')}
       WHERE id = $${paramIndex} AND deleted_at IS NULL
       RETURNING id, name, description, slug, enabled, updated_at`,
      values
    );

    if (result.rowCount === 0) {
      return errorResponse('Tenant not found or already deleted');
    }

    return successResponse({ tenant: result.rows[0] });
  } catch (error: any) {
    console.error('Error updating tenant:', error);
    return errorResponse(error.message);
  }
}

/**
 * Revoke every API key and MCP key of a tenant that is not revoked yet.
 *
 * @param client The connection of the transaction to revoke in.
 * @param tenantId The workspace.
 */
async function revokeTenantKeys(client: { query: (sql: string, params: unknown[]) => Promise<unknown> }, tenantId: string) {
  await client.query(
    `UPDATE apiome.api_keys
     SET deleted_at = CURRENT_TIMESTAMP, enabled = false, updated_at = CURRENT_TIMESTAMP
     WHERE tenant_id = $1 AND deleted_at IS NULL`,
    [tenantId]
  );
  await client.query(
    'UPDATE apiome.mcp_api_keys SET revoked_at = CURRENT_TIMESTAMP WHERE tenant_id = $1 AND revoked_at IS NULL',
    [tenantId]
  );
}

/**
 * Delete a tenant: a soft delete, with its keys revoked (RCU-7, #7811).
 *
 * In one transaction the workspace is stamped (`deleted_at`, `updated_at`, `enabled = false`) and its
 * API keys and MCP keys are revoked for good — {@link restoreTenant} does not bring them back.
 * Nothing else is written: projects, versions and memberships stay for a restore, and every reader
 * leaves a deleted workspace out. A session keeps no current tenant of its own — it is derived from
 * the live memberships on each read — so no session has to be changed.
 *
 * @param tenantId The workspace.
 * @returns `{ success, message }`, or `{ success: false, error }` when it is missing or already deleted.
 */
export async function deleteTenant(tenantId: string) {
  try {
    return await withTransaction(async (client) => {
      const result = await client.query(
        `UPDATE apiome.tenants
         SET deleted_at = CURRENT_TIMESTAMP, enabled = false, updated_at = CURRENT_TIMESTAMP
         WHERE id = $1 AND deleted_at IS NULL
         RETURNING id`,
        [tenantId]
      );

      if (result.rowCount === 0) {
        return rollbackWith(errorResponse('Tenant not found or already deleted'));
      }

      await revokeTenantKeys(client, tenantId);

      return successResponse({ message: 'Tenant deleted successfully' });
    });
  } catch (error) {
    console.error('Error deleting tenant:', error);
    return errorResponse(error instanceof Error ? error.message : String(error));
  }
}

/**
 * One page of the deleted tenants, most recently deleted first.
 *
 * @param options Page size and cursor.
 * @returns `{ success, tenants, hasMore, nextCursor, purgeAfterDays }`; each tenant carries
 *   `deleted_at`, `purge_after` (when the restore window ends) and `restorable` (false once the window
 *   has ended or the document store has been emptied for it).
 */
export async function getDeletedTenants(options: AdminListOptions = {}) {
  try {
    const days = tenantPurgeGraceDays();
    const page = await readAdminPage(
      {
        select: `t.id,
        t.name,
        t.slug,
        t.deleted_at,
        t.deleted_at + make_interval(days => $1::int) AS purge_after,
        t.deleted_at > CURRENT_TIMESTAMP - make_interval(days => $1::int)
          AND NOT EXISTS (SELECT 1 FROM apiome.document_tenant_purges p WHERE p.tenant_id = t.id) AS restorable`,
        from: 'FROM apiome.tenants t',
        where: ['t.deleted_at IS NOT NULL'],
        params: [days],
        searchColumns: ['t.name', 't.slug'],
        order: { kind: 'time-id', timestamp: 't.deleted_at', id: 't.id' },
      },
      options
    );
    return pageResponse('tenants', page, { purgeAfterDays: days });
  } catch (error) {
    console.error('Error fetching deleted tenants:', error);
    return listErrorResponse(error);
  }
}

/**
 * Restore a deleted tenant inside its restore window, enabled again.
 *
 * Clears `deleted_at` and re-stamps `updated_at`, so the window starts again if it is deleted again.
 * Keys revoked by {@link deleteTenant} stay revoked. Keys still live are revoked here too: a workspace
 * deleted some other way (`apiome-db tenants delete`, or this console before #7811) kept them. A
 * workspace whose stored files have already been deleted cannot be restored.
 *
 * @param tenantId The workspace.
 * @returns `{ success, message }`, or `{ success: false, error }` when the tenant is not deleted or
 *   its restore window has ended or its files are gone.
 */
export async function restoreTenant(tenantId: string) {
  try {
    return await withTransaction(async (client) => {
      const result = await client.query(
        `UPDATE apiome.tenants
         SET deleted_at = NULL, enabled = true, updated_at = CURRENT_TIMESTAMP
         WHERE id = $1 AND deleted_at IS NOT NULL
           AND deleted_at > CURRENT_TIMESTAMP - make_interval(days => $2::int)
           AND NOT EXISTS (SELECT 1 FROM apiome.document_tenant_purges p WHERE p.tenant_id = tenants.id)
         RETURNING id`,
        [tenantId, tenantPurgeGraceDays()]
      );

      if (result.rowCount === 0) {
        return rollbackWith(errorResponse('Tenant is not deleted, or its restore window has ended'));
      }

      await revokeTenantKeys(client, tenantId);

      return successResponse({ message: 'Tenant restored successfully' });
    });
  } catch (error) {
    console.error('Error restoring tenant:', error);
    return errorResponse(error instanceof Error ? error.message : String(error));
  }
}

/**
 * Add a user to a tenant
 */
export async function addUserToTenant(tenantId: string, userId: string) {
  try {
    // Check if tenant exists
    const tenantCheck = await connectionPool.query(
      'SELECT id FROM apiome.tenants WHERE id = $1 AND deleted_at IS NULL',
      [tenantId]
    );

    if (tenantCheck.rowCount === 0) {
      return errorResponse('Tenant not found');
    }

    // Check if user exists
    const userCheck = await connectionPool.query(
      'SELECT id FROM apiome.users WHERE id = $1 AND deleted_at IS NULL',
      [userId]
    );

    if (userCheck.rowCount === 0) {
      return errorResponse('User not found');
    }

    // Check if user is already assigned
    const existingAssignment = await connectionPool.query(
      'SELECT id FROM apiome.tenant_users WHERE tenant_id = $1 AND user_id = $2',
      [tenantId, userId]
    );

    if (existingAssignment.rowCount > 0) {
      return errorResponse('User is already assigned to this tenant');
    }

    const result = await connectionPool.query(
      `INSERT INTO apiome.tenant_users (tenant_id, user_id)
       VALUES ($1, $2)
       RETURNING id, tenant_id, user_id, created_at`,
      [tenantId, userId]
    );

    return successResponse({ assignment: result.rows[0] });
  } catch (error: any) {
    console.error('Error adding user to tenant:', error);
    return errorResponse(error.message);
  }
}

/**
 * Remove a user from a tenant
 */
export async function removeUserFromTenant(tenantId: string, userId: string) {
  try {
    // Also remove from administrators if they are one
    await connectionPool.query(
      'DELETE FROM apiome.tenant_administrators WHERE tenant_id = $1 AND user_id = $2',
      [tenantId, userId]
    );

    const result = await connectionPool.query(
      'DELETE FROM apiome.tenant_users WHERE tenant_id = $1 AND user_id = $2 RETURNING user_id',
      [tenantId, userId]
    );

    if (result.rowCount === 0) {
      return errorResponse('User not found in this tenant');
    }

    return successResponse({ message: 'User removed from tenant successfully' });
  } catch (error: any) {
    console.error('Error removing user from tenant:', error);
    return errorResponse(error.message);
  }
}

/**
 * Add a user as tenant administrator
 */
export async function addTenantAdministrator(tenantId: string, userId: string) {
  try {
    // Check if user is a member of the tenant
    const memberCheck = await connectionPool.query(
      'SELECT id FROM apiome.tenant_users WHERE tenant_id = $1 AND user_id = $2',
      [tenantId, userId]
    );

    if (memberCheck.rowCount === 0) {
      return errorResponse('User must be a member of the tenant first');
    }

    // Check if already an admin
    const existingAdmin = await connectionPool.query(
      'SELECT id FROM apiome.tenant_administrators WHERE tenant_id = $1 AND user_id = $2',
      [tenantId, userId]
    );

    if (existingAdmin.rowCount > 0) {
      return errorResponse('User is already an administrator of this tenant');
    }

    const result = await connectionPool.query(
      `INSERT INTO apiome.tenant_administrators (tenant_id, user_id)
       VALUES ($1, $2)
       RETURNING id, tenant_id, user_id, created_at`,
      [tenantId, userId]
    );

    return successResponse({ admin: result.rows[0] });
  } catch (error: any) {
    console.error('Error adding tenant administrator:', error);
    return errorResponse(error.message);
  }
}

/**
 * Provision the curated sample project for a tenant via the shared, idempotent
 * `apiome.provision_sample_project()` routine (apiome-db migration V122), owned by `creatorId`.
 * Best-effort: callers should NOT fail tenant creation if this errors — a fresh tenant simply
 * starts empty. Returns the standard JSON envelope ({ success, project_id } | { success:false }).
 */
export async function provisionSampleProject(tenantId: string, creatorId: string) {
  try {
    const result = await connectionPool.query(
      'SELECT apiome.provision_sample_project($1, $2) AS project_id',
      [tenantId, creatorId]
    );
    // project_id is NULL when the sample already existed (idempotent no-op).
    return successResponse({ project_id: result.rows[0]?.project_id ?? null });
  } catch (error) {
    console.error('Error provisioning sample project:', error);
    return errorResponse(error instanceof Error ? error.message : String(error));
  }
}

/**
 * Remove a user as tenant administrator
 */
export async function removeTenantAdministrator(tenantId: string, userId: string) {
  try {
    const result = await connectionPool.query(
      'DELETE FROM apiome.tenant_administrators WHERE tenant_id = $1 AND user_id = $2 RETURNING user_id',
      [tenantId, userId]
    );

    if (result.rowCount === 0) {
      return errorResponse('User is not an administrator of this tenant');
    }

    return successResponse({ message: 'Administrator removed successfully' });
  } catch (error: any) {
    console.error('Error removing tenant administrator:', error);
    return errorResponse(error.message);
  }
}

/**
 * One page of the live users who are not members of a tenant (for assignment), by name
 * (`name, id`).
 *
 * @param tenantId The tenant.
 * @param options Page size, cursor, and a search over name and email.
 * @returns `{ success, users, hasMore, nextCursor }`.
 */
export async function getUsersNotInTenant(tenantId: string, options: AdminListOptions = {}) {
  try {
    const page = await readAdminPage(
      {
        select: 'u.id, u.name, u.email, u.verified, u.enabled',
        from: 'FROM apiome.users u',
        where: [
          'u.deleted_at IS NULL',
          'NOT EXISTS (SELECT 1 FROM apiome.tenant_users tu WHERE tu.tenant_id = $1 AND tu.user_id = u.id)',
        ],
        params: [tenantId],
        searchColumns: ['u.name', 'u.email'],
        order: {
          kind: 'key',
          keys: [
            { sql: 'u.name', cast: 'text' },
            { sql: 'u.id', cast: 'uuid' },
          ],
        },
      },
      options
    );
    return pageResponse('users', page);
  } catch (error: any) {
    console.error('Error fetching users not in tenant:', error);
    return listErrorResponse(error);
  }
}

// ==================== Property Template Management ====================

/** Filters of the admin property-template list, applied in SQL. */
export interface AdminPropertyTemplateListOptions extends AdminListOptions {
  /** Only templates of this category. */
  category?: string | null;
  /** Only system templates, or only tenant templates. */
  scope?: 'system' | 'tenant' | null;
}

/**
 * One page of the property templates (system and tenant), system templates first, then by
 * category and name (`is_system DESC, category, name, id`).
 *
 * @param options Page size, cursor, a search over name, description and tags, and the category
 *   and scope filters.
 * @returns `{ success, templates, hasMore, nextCursor }`.
 */
export async function getAllPropertyTemplates(options: AdminPropertyTemplateListOptions = {}) {
  try {
    const where = ['pt.deleted_at IS NULL'];
    const params: unknown[] = [];
    const category = typeof options?.category === 'string' ? options.category.trim() : '';
    if (category) {
      params.push(category);
      where.push(`pt.category = $${params.length}`);
    }
    if (options?.scope === 'system') where.push('pt.is_system');
    if (options?.scope === 'tenant') where.push('NOT pt.is_system');

    const page = await readAdminPage(
      {
        select: `pt.id, pt.name, pt.description, pt.category, pt.schema, pt.tags,
              pt.tenant_id, pt.created_by, pt.is_system, pt.is_public,
              pt.usage_count, pt.enabled, pt.created_at, pt.updated_at,
              t.name as tenant_name,
              u.name as creator_name, u.email as creator_email`,
        from: `FROM apiome.property_templates pt
       LEFT JOIN apiome.tenants t ON pt.tenant_id = t.id
       LEFT JOIN apiome.users u ON pt.created_by = u.id`,
        where,
        params,
        searchColumns: ['pt.name', 'pt.description', "array_to_string(pt.tags, ' ')"],
        order: {
          kind: 'key',
          keys: [
            // `NOT is_system` ascending is `is_system DESC`: one direction for the whole keyset.
            { sql: '(NOT pt.is_system)', cast: 'boolean' },
            { sql: 'pt.category', cast: 'text' },
            { sql: 'pt.name', cast: 'text' },
            { sql: 'pt.id', cast: 'uuid' },
          ],
        },
      },
      options
    );
    return pageResponse('templates', page);
  } catch (error: any) {
    console.error('Error fetching property templates:', error);
    return listErrorResponse(error);
  }
}

/**
 * Get property template categories with counts (admin view - all templates)
 */
export async function getPropertyTemplateCategoriesAdmin() {
  try {
    const result = await connectionPool.query(
      `SELECT category, COUNT(*) as count,
              SUM(CASE WHEN is_system = true THEN 1 ELSE 0 END) as system_count,
              SUM(CASE WHEN is_system = false THEN 1 ELSE 0 END) as tenant_count
       FROM apiome.property_templates
       WHERE deleted_at IS NULL
       GROUP BY category
       ORDER BY category`
    );
    return successResponse({ categories: result.rows });
  } catch (error: any) {
    console.error('Error fetching property template categories:', error);
    return errorResponse(error.message);
  }
}

/**
 * Create a new property template (admin can create system templates)
 */
export async function createPropertyTemplateAdmin(
  name: string,
  description: string | null,
  category: string,
  schema: any,
  tags: string[] = [],
  isSystem: boolean = false,
  isPublic: boolean = true
) {
  try {
    if (!name || name.trim().length === 0) {
      return errorResponse('Template name is required');
    }

    if (!category || category.trim().length === 0) {
      return errorResponse('Category is required');
    }

    if (!schema) {
      return errorResponse('Schema is required');
    }

    const result = await connectionPool.query(
      `INSERT INTO apiome.property_templates 
       (name, description, category, schema, tags, is_system, is_public, tenant_id, created_by)
       VALUES ($1, $2, $3, $4, $5, $6, $7, NULL, NULL)
       RETURNING id, name, description, category, schema, tags, tenant_id, created_by,
                 is_system, is_public, usage_count, enabled, created_at, updated_at`,
      [name.trim(), description, category.trim(), JSON.stringify(schema), tags, isSystem, isPublic]
    );

    return successResponse({ template: result.rows[0] });
  } catch (error: any) {
    console.error('Error creating property template:', error);

    if (error.code === '23505') {
      return errorResponse('A template with this name already exists in this category');
    }

    return errorResponse(error.message);
  }
}

/**
 * Update a property template (admin can update any template including system)
 */
export async function updatePropertyTemplateAdmin(
  templateId: string,
  name: string,
  description: string | null,
  category: string,
  schema: any,
  tags: string[] = [],
  isSystem: boolean = false,
  isPublic: boolean = true,
  enabled: boolean = true
) {
  try {
    if (!name || name.trim().length === 0) {
      return errorResponse('Template name is required');
    }

    if (!category || category.trim().length === 0) {
      return errorResponse('Category is required');
    }

    if (!schema) {
      return errorResponse('Schema is required');
    }

    const result = await connectionPool.query(
      `UPDATE apiome.property_templates 
       SET name = $1, description = $2, category = $3, schema = $4, tags = $5, 
           is_system = $6, is_public = $7, enabled = $8, updated_at = CURRENT_TIMESTAMP
       WHERE id = $9 AND deleted_at IS NULL
       RETURNING id, name, description, category, schema, tags, tenant_id, created_by,
                 is_system, is_public, usage_count, enabled, created_at, updated_at`,
      [name.trim(), description, category.trim(), JSON.stringify(schema), tags, isSystem, isPublic, enabled, templateId]
    );

    if (result.rowCount === 0) {
      return errorResponse('Template not found');
    }

    return successResponse({ template: result.rows[0] });
  } catch (error: any) {
    console.error('Error updating property template:', error);

    if (error.code === '23505') {
      return errorResponse('A template with this name already exists in this category');
    }

    return errorResponse(error.message);
  }
}

/**
 * Delete a property template (admin can delete any template)
 */
export async function deletePropertyTemplateAdmin(templateId: string) {
  try {
    const result = await connectionPool.query(
      `UPDATE apiome.property_templates 
       SET deleted_at = CURRENT_TIMESTAMP 
       WHERE id = $1 AND deleted_at IS NULL
       RETURNING id, name`,
      [templateId]
    );

    if (result.rowCount === 0) {
      return errorResponse('Template not found');
    }

    return successResponse({ deleted: result.rows[0] });
  } catch (error: any) {
    console.error('Error deleting property template:', error);
    return errorResponse(error.message);
  }
}

// ==================== License Management ====================

/**
 * Get all license definitions with their assigned feature flags
 */
export async function getAllLicenses() {
  try {
    const result = await connectionPool.query(
      `SELECT
         l.id, l.name, l.description, l.license_type, l.seats, l.enabled,
         l.created_at, l.updated_at,
         COALESCE(
           json_agg(
             json_build_object(
               'id',         ff.id,
               'name',       ff.name,
               'label',      ff.label,
               'is_preview', ff.is_preview
             ) ORDER BY ff.label
           ) FILTER (WHERE ff.id IS NOT NULL),
           '[]'
         ) AS feature_flags
       FROM apiome.licenses l
       LEFT JOIN apiome.license_feature_flags lff ON lff.license_id = l.id
       LEFT JOIN apiome.feature_flags ff           ON ff.id = lff.feature_flag_id
       GROUP BY l.id
       ORDER BY l.license_type, l.name`
    );
    return successResponse({ licenses: result.rows });
  } catch (error: any) {
    console.error('Error fetching licenses:', error);
    return errorResponse(error.message);
  }
}

/**
 * Get a single license by ID with its feature flags
 */
export async function getLicenseById(licenseId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT
         l.id, l.name, l.description, l.license_type, l.seats, l.enabled,
         l.created_at, l.updated_at,
         COALESCE(
           json_agg(
             json_build_object(
               'id',         ff.id,
               'name',       ff.name,
               'label',      ff.label,
               'is_preview', ff.is_preview
             ) ORDER BY ff.label
           ) FILTER (WHERE ff.id IS NOT NULL),
           '[]'
         ) AS feature_flags
       FROM apiome.licenses l
       LEFT JOIN apiome.license_feature_flags lff ON lff.license_id = l.id
       LEFT JOIN apiome.feature_flags ff           ON ff.id = lff.feature_flag_id
       WHERE l.id = $1
       GROUP BY l.id`,
      [licenseId]
    );
    if (result.rowCount === 0) return errorResponse('License not found');
    return successResponse({ license: result.rows[0] });
  } catch (error: any) {
    console.error('Error fetching license:', error);
    return errorResponse(error.message);
  }
}

/**
 * Create a new license plan
 */
export async function createLicense(
  name: string,
  description: string | null,
  licenseType: 'free' | 'paid' | 'sponsor',
  seats: Record<string, number>,
  featureFlagIds: string[] = []
) {
  try {
    const result = await connectionPool.query(
      `INSERT INTO apiome.licenses (name, description, license_type, seats)
       VALUES ($1, $2, $3, $4)
       RETURNING id, name, description, license_type, seats, enabled, created_at`,
      [name, description, licenseType, JSON.stringify(seats)]
    );
    const license = result.rows[0];

    if (featureFlagIds.length > 0) {
      const placeholders = featureFlagIds.map((_, i) => `($1, $${i + 2})`).join(', ');
      await connectionPool.query(
        `INSERT INTO apiome.license_feature_flags (license_id, feature_flag_id) VALUES ${placeholders}
         ON CONFLICT DO NOTHING`,
        [license.id, ...featureFlagIds]
      );
    }

    return successResponse({ license });
  } catch (error: any) {
    console.error('Error creating license:', error);
    return errorResponse(error.message);
  }
}

/**
 * Update an existing license plan
 */
export async function updateLicense(
  licenseId: string,
  updates: {
    name?: string;
    description?: string | null;
    licenseType?: 'free' | 'paid' | 'sponsor';
    seats?: Record<string, number>;
    enabled?: boolean;
    featureFlagIds?: string[];
  }
) {
  try {
    const fields: string[] = [];
    const values: any[] = [];
    let idx = 1;

    if (updates.name      !== undefined) { fields.push(`name = $${idx++}`);         values.push(updates.name); }
    if (updates.description !== undefined) { fields.push(`description = $${idx++}`); values.push(updates.description); }
    if (updates.licenseType !== undefined) { fields.push(`license_type = $${idx++}`); values.push(updates.licenseType); }
    if (updates.seats     !== undefined) { fields.push(`seats = $${idx++}`);         values.push(JSON.stringify(updates.seats)); }
    if (updates.enabled   !== undefined) { fields.push(`enabled = $${idx++}`);       values.push(updates.enabled); }

    if (fields.length > 0) {
      fields.push(`updated_at = CURRENT_TIMESTAMP`);
      values.push(licenseId);
      const result = await connectionPool.query(
        `UPDATE apiome.licenses SET ${fields.join(', ')} WHERE id = $${idx} RETURNING id`,
        values
      );
      if (result.rowCount === 0) return errorResponse('License not found');
    }

    if (updates.seats !== undefined) {
      const lim = entitlementLimitsFromLicenseSeats(updates.seats);
      await connectionPool.query(
        `UPDATE apiome.user_entitlements
         SET max_tenants = $1, max_projects = $2, max_versions = $3
         WHERE license_id = $4`,
        [lim.max_tenants, lim.max_projects, lim.max_versions, licenseId]
      );
    }

    if (updates.featureFlagIds !== undefined) {
      await connectionPool.query(
        `DELETE FROM apiome.license_feature_flags WHERE license_id = $1`, [licenseId]
      );
      if (updates.featureFlagIds.length > 0) {
        const placeholders = updates.featureFlagIds.map((_, i) => `($1, $${i + 2})`).join(', ');
        await connectionPool.query(
          `INSERT INTO apiome.license_feature_flags (license_id, feature_flag_id) VALUES ${placeholders}
           ON CONFLICT DO NOTHING`,
          [licenseId, ...updates.featureFlagIds]
        );
      }
    }

    return getLicenseById(licenseId);
  } catch (error: any) {
    console.error('Error updating license:', error);
    return errorResponse(error.message);
  }
}

/**
 * Delete a license (hard delete; blocks if users are assigned)
 */
export async function deleteLicense(licenseId: string) {
  try {
    const assigned = await connectionPool.query(
      `SELECT COUNT(*)::int AS c FROM apiome.user_entitlements WHERE license_id = $1`,
      [licenseId]
    );
    if ((assigned.rows[0]?.c ?? 0) > 0) {
      return errorResponse('Cannot delete: this license is currently assigned to one or more users. Reassign them first.');
    }
    const result = await connectionPool.query(
      `DELETE FROM apiome.licenses WHERE id = $1 RETURNING id, name`, [licenseId]
    );
    if (result.rowCount === 0) return errorResponse('License not found');
    return successResponse({ deleted: result.rows[0] });
  } catch (error: any) {
    console.error('Error deleting license:', error);
    return errorResponse(error.message);
  }
}

// ==================== Feature Flag Management ====================

function normalizeFeatureFlagUrlPatterns(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((entry): entry is string => typeof entry === 'string');
}

/**
 * Get all feature flags
 */
export async function getAllFeatureFlags() {
  try {
    const result = await connectionPool.query(
      `SELECT id, name, label, description, url_patterns, is_preview, enabled, created_at, updated_at
       FROM apiome.feature_flags
       ORDER BY label`
    );
    const featureFlags = result.rows.map((row: Record<string, unknown>) => ({
      ...row,
      url_patterns: normalizeFeatureFlagUrlPatterns(row.url_patterns),
    }));
    return successResponse({ featureFlags });
  } catch (error: any) {
    console.error('Error fetching feature flags:', error);
    return errorResponse(error.message);
  }
}

/**
 * Create a feature flag
 */
export async function createFeatureFlag(
  name: string,
  label: string,
  description: string | null,
  urlPatterns: string[],
  isPreview: boolean = false
) {
  try {
    const result = await connectionPool.query(
      `INSERT INTO apiome.feature_flags (name, label, description, url_patterns, is_preview)
       VALUES ($1, $2, $3, $4, $5)
       RETURNING id, name, label, description, url_patterns, is_preview, enabled, created_at`,
      [name, label, description, JSON.stringify(urlPatterns), isPreview]
    );
    const row = result.rows[0] as Record<string, unknown>;
    return successResponse({
      featureFlag: { ...row, url_patterns: normalizeFeatureFlagUrlPatterns(row.url_patterns) },
    });
  } catch (error: any) {
    if (error.code === '23505') return errorResponse(`A feature flag named "${name}" already exists`);
    console.error('Error creating feature flag:', error);
    return errorResponse(error.message);
  }
}

/**
 * Update a feature flag
 */
export async function updateFeatureFlag(
  flagId: string,
  updates: {
    label?: string;
    description?: string | null;
    urlPatterns?: string[];
    isPreview?: boolean;
    enabled?: boolean;
  }
) {
  try {
    const fields: string[] = [];
    const values: any[] = [];
    let idx = 1;

    if (updates.label       !== undefined) { fields.push(`label = $${idx++}`);        values.push(updates.label); }
    if (updates.description !== undefined) { fields.push(`description = $${idx++}`);  values.push(updates.description); }
    if (updates.urlPatterns !== undefined) { fields.push(`url_patterns = $${idx++}`); values.push(JSON.stringify(updates.urlPatterns)); }
    if (updates.isPreview   !== undefined) { fields.push(`is_preview = $${idx++}`);   values.push(updates.isPreview); }
    if (updates.enabled     !== undefined) { fields.push(`enabled = $${idx++}`);      values.push(updates.enabled); }

    if (fields.length === 0) return errorResponse('No updates provided');

    fields.push(`updated_at = CURRENT_TIMESTAMP`);
    values.push(flagId);

    const result = await connectionPool.query(
      `UPDATE apiome.feature_flags SET ${fields.join(', ')} WHERE id = $${idx}
       RETURNING id, name, label, description, url_patterns, is_preview, enabled, updated_at`,
      values
    );
    if (result.rowCount === 0) return errorResponse('Feature flag not found');
    const row = result.rows[0] as Record<string, unknown>;
    return successResponse({
      featureFlag: { ...row, url_patterns: normalizeFeatureFlagUrlPatterns(row.url_patterns) },
    });
  } catch (error: any) {
    console.error('Error updating feature flag:', error);
    return errorResponse(error.message);
  }
}

/**
 * Delete a feature flag (hard delete)
 */
export async function deleteFeatureFlag(flagId: string) {
  try {
    const result = await connectionPool.query(
      `DELETE FROM apiome.feature_flags WHERE id = $1 RETURNING id, name`, [flagId]
    );
    if (result.rowCount === 0) return errorResponse('Feature flag not found');
    return successResponse({ deleted: result.rows[0] });
  } catch (error: any) {
    console.error('Error deleting feature flag:', error);
    return errorResponse(error.message);
  }
}

// ==================== Feature Flag Groups (packages) ====================

/**
 * List all feature flag groups with their member flags
 */
export async function getAllFeatureFlagGroups() {
  try {
    const result = await connectionPool.query(
      `SELECT
         g.id,
         g.name,
         g.label,
         g.description,
         g.created_at,
         g.updated_at,
         COALESCE(
           json_agg(
             jsonb_build_object(
               'id',         ff.id,
               'name',       ff.name,
               'label',      ff.label,
               'is_preview', ff.is_preview
             )
             ORDER BY ff.label
           ) FILTER (WHERE ff.id IS NOT NULL),
           '[]'
         ) AS feature_flags
       FROM apiome.feature_flag_groups g
       LEFT JOIN apiome.feature_flag_group_members m ON m.group_id = g.id
       LEFT JOIN apiome.feature_flags ff ON ff.id = m.feature_flag_id
       GROUP BY g.id
       ORDER BY g.label`
    );
    return successResponse({ groups: result.rows });
  } catch (error: any) {
    console.error('Error fetching feature flag groups:', error);
    return errorResponse(error.message);
  }
}

/**
 * Create a feature flag group and optional initial members
 */
export async function createFeatureFlagGroup(
  name: string,
  label: string,
  description: string | null,
  featureFlagIds: string[]
) {
  try {
    return await withTransaction(async (client) => {
      const insert = await client.query(
        `INSERT INTO apiome.feature_flag_groups (name, label, description)
         VALUES ($1, $2, $3)
         RETURNING id, name, label, description, created_at, updated_at`,
        [name, label, description]
      );
      const group = insert.rows[0];
      const uniqueFlagIds = [...new Set(featureFlagIds)];
      if (uniqueFlagIds.length > 0) {
        const values = uniqueFlagIds.map((_, i) => `($1, $${i + 2})`).join(', ');
        await client.query(
          `INSERT INTO apiome.feature_flag_group_members (group_id, feature_flag_id) VALUES ${values}`,
          [group.id, ...uniqueFlagIds]
        );
      }
      return successResponse({ group });
    });
  } catch (error: any) {
    if (error.code === '23505') return errorResponse(`A feature flag package named "${name}" already exists`);
    console.error('Error creating feature flag group:', error);
    return errorResponse(error.message);
  }
}

/**
 * Update a feature flag group's metadata and/or replace its members
 */
export async function updateFeatureFlagGroup(
  groupId: string,
  updates: {
    label?: string;
    description?: string | null;
    featureFlagIds?: string[];
  }
) {
  if (
    updates.label === undefined &&
    updates.description === undefined &&
    updates.featureFlagIds === undefined
  ) {
    return errorResponse('No updates provided');
  }

  try {
    return await withTransaction(async (client) => {
      const fields: string[] = [];
      const values: unknown[] = [];
      let idx = 1;
      if (updates.label !== undefined) {
        fields.push(`label = $${idx++}`);
        values.push(updates.label);
      }
      if (updates.description !== undefined) {
        fields.push(`description = $${idx++}`);
        values.push(updates.description);
      }
      if (fields.length > 0) {
        fields.push(`updated_at = CURRENT_TIMESTAMP`);
        values.push(groupId);
        const res = await client.query(
          `UPDATE apiome.feature_flag_groups SET ${fields.join(', ')} WHERE id = $${idx} RETURNING id`,
          values
        );
        if (res.rowCount === 0) {
          return rollbackWith(errorResponse('Feature flag package not found'));
        }
      } else {
        const check = await client.query(`SELECT id FROM apiome.feature_flag_groups WHERE id = $1`, [groupId]);
        if (check.rowCount === 0) {
          return rollbackWith(errorResponse('Feature flag package not found'));
        }
      }

      if (updates.featureFlagIds !== undefined) {
        await client.query(`DELETE FROM apiome.feature_flag_group_members WHERE group_id = $1`, [groupId]);
        const uniqueIds = [...new Set(updates.featureFlagIds)];
        if (uniqueIds.length > 0) {
          const placeholders = uniqueIds.map((_, i) => `($1, $${i + 2})`).join(', ');
          await client.query(
            `INSERT INTO apiome.feature_flag_group_members (group_id, feature_flag_id) VALUES ${placeholders}`,
            [groupId, ...uniqueIds]
          );
        }
      }

      return successResponse({ message: 'Feature flag package updated' });
    });
  } catch (error: any) {
    console.error('Error updating feature flag group:', error);
    return errorResponse(error.message);
  }
}

/**
 * Delete a feature flag group (members removed by CASCADE)
 */
export async function deleteFeatureFlagGroup(groupId: string) {
  try {
    const result = await connectionPool.query(
      `DELETE FROM apiome.feature_flag_groups WHERE id = $1 RETURNING id, label`,
      [groupId]
    );
    if (result.rowCount === 0) return errorResponse('Feature flag package not found');
    return successResponse({ deleted: result.rows[0] });
  } catch (error: any) {
    console.error('Error deleting feature flag group:', error);
    return errorResponse(error.message);
  }
}

// ==================== User License Assignments ====================

/**
 * One page of the live users with their assigned license, by name (`name, id`).
 *
 * `includeTotals` adds how many live users hold a license, counted in SQL — the page in hand
 * can no longer answer it.
 *
 * @param options Page size, cursor, a search over name and email, and `includeTotals`.
 * @returns `{ success, users, hasMore, nextCursor }`, plus `totals: { assigned_count }` when
 *   asked for.
 */
export async function getAllUsersWithLicenses(
  options: AdminListOptions & { includeTotals?: boolean } = {}
) {
  try {
    const page = await readAdminPage(
      {
        select: `
         u.id, u.name, u.email, u.enabled, u.verified, u.suite_access,
         u.created_at, u.updated_at, u.last_login_at,
         -- Last active: the later of the last completed sign-in and the newest session refresh
         -- (Better Auth bumps "updatedAt" as a session is used). NULL for an account never used.
         GREATEST(
           u.last_login_at,
           (SELECT MAX(s."updatedAt") FROM apiome.session s WHERE s."userId" = u.id)
         ) AS last_active_at,
         COALESCE(u."twoFactorEnabled", false) AS two_factor_enabled,
         ue.license_id,
         l.name        AS license_name,
         l.license_type,
         l.seats,
         ue.plan_code`,
        from: `FROM apiome.users u
       LEFT JOIN apiome.user_entitlements ue ON ue.user_id = u.id
       LEFT JOIN apiome.licenses          l  ON l.id = ue.license_id`,
        where: ['u.deleted_at IS NULL'],
        params: [],
        searchColumns: ['u.name', 'u.email'],
        order: {
          kind: 'key',
          keys: [
            { sql: 'u.name', cast: 'text' },
            { sql: 'u.id', cast: 'uuid' },
          ],
        },
      },
      options
    );
    if (!options?.includeTotals) return pageResponse('users', page);

    const totals = await connectionPool.query(
      `SELECT COUNT(*)::int AS assigned_count
         FROM apiome.user_entitlements ue
         JOIN apiome.users u ON u.id = ue.user_id AND u.deleted_at IS NULL
        WHERE ue.license_id IS NOT NULL`
    );
    return pageResponse('users', page, { totals: totals.rows[0] ?? null });
  } catch (error: any) {
    console.error('Error fetching users with licenses:', error);
    return listErrorResponse(error);
  }
}

/**
 * Get the license assigned to a specific user, including effective feature flags
 */
export async function getUserLicense(userId: string) {
  try {
    // Anchor on users + LEFT JOIN entitlements so we still return a row (and user_overrides)
    // when user_feature_flags exist but there is no user_entitlements row yet.
    const result = await connectionPool.query(
      `SELECT
         l.id          AS license_id,
         l.name        AS license_name,
         l.license_type,
         l.seats,
         ue.plan_code,
         COALESCE(
           (
             SELECT json_agg(
               jsonb_build_object(
                 'id',         ff.id,
                 'name',       ff.name,
                 'label',      ff.label,
                 'is_preview', ff.is_preview
               ) ORDER BY ff.label
             )
             FROM apiome.license_feature_flags lff
             JOIN apiome.feature_flags ff ON ff.id = lff.feature_flag_id
             WHERE l.id IS NOT NULL AND lff.license_id = l.id
           ),
           '[]'::json
         ) AS license_feature_flags,
         COALESCE(
           (
             SELECT json_agg(
               jsonb_build_object(
                 'id',         uff_ff.id,
                 'name',       uff_ff.name,
                 'label',      uff_ff.label,
                 'enabled',    uff.enabled,
                 'is_preview', uff_ff.is_preview
               ) ORDER BY uff_ff.label
             )
             FROM apiome.user_feature_flags uff
             JOIN apiome.feature_flags uff_ff ON uff_ff.id = uff.feature_flag_id
             WHERE uff.user_id = u.id
           ),
           '[]'::json
         ) AS user_overrides
       FROM apiome.users u
       LEFT JOIN apiome.user_entitlements ue ON ue.user_id = u.id
       LEFT JOIN apiome.licenses l ON l.id = ue.license_id
       WHERE u.id = $1 AND u.deleted_at IS NULL`,
      [userId]
    );
    return successResponse({ license: result.rows[0] ?? null });
  } catch (error: any) {
    console.error('Error fetching user license:', error);
    return errorResponse(error.message);
  }
}

/**
 * Assign a license to a user (upserts user_entitlements)
 */
export async function assignLicenseToUser(userId: string, licenseId: string) {
  try {
    const licenseResult = await connectionPool.query(
      `SELECT license_type, seats FROM apiome.licenses WHERE id = $1`,
      [licenseId]
    );
    if (licenseResult.rowCount === 0) return errorResponse('License not found');

    const lim = entitlementLimitsFromLicenseSeats(licenseResult.rows[0].seats);

    await connectionPool.query(
      `INSERT INTO apiome.user_entitlements (user_id, plan_code, max_tenants, max_projects, max_versions, license_id)
       VALUES ($1, $2, $3, $4, $5, $6)
       ON CONFLICT (user_id) DO UPDATE
         SET license_id   = EXCLUDED.license_id,
             plan_code    = EXCLUDED.plan_code,
             max_tenants  = EXCLUDED.max_tenants,
             max_projects = EXCLUDED.max_projects,
             max_versions = EXCLUDED.max_versions`,
      [
        userId,
        licenseResult.rows[0].license_type,
        lim.max_tenants,
        lim.max_projects,
        lim.max_versions,
        licenseId,
      ]
    );
    return successResponse({ message: 'License assigned successfully' });
  } catch (error: any) {
    console.error('Error assigning license:', error);
    return errorResponse(error.message);
  }
}

/**
 * Remove the license assignment from a user. The user drops to the unlicensed feature set and to
 * the Free plan's limits: assignment copied the license's `plan_code` and `max_*` into the row, so
 * they are reset here too (RCU-5, #7809).
 *
 * @param userId The user's id.
 * @returns The JSON action response.
 */
export async function removeUserLicense(userId: string) {
  try {
    await connectionPool.query(
      `UPDATE apiome.user_entitlements
       SET license_id = NULL, plan_code = $2, max_tenants = $3, max_projects = $4, max_versions = $5
       WHERE user_id = $1`,
      [
        userId,
        FREE_PLAN_CODE,
        FREE_ENTITLEMENT_LIMITS.max_tenants,
        FREE_ENTITLEMENT_LIMITS.max_projects,
        FREE_ENTITLEMENT_LIMITS.max_versions,
      ]
    );
    return successResponse({ message: 'License removed' });
  } catch (error: any) {
    console.error('Error removing user license:', error);
    return errorResponse(error.message);
  }
}

// ==================== User Feature Flag Overrides ====================

/**
 * Set (upsert) a per-user feature flag override
 */
export async function setUserFeatureFlag(
  userId: string,
  featureFlagId: string,
  enabled: boolean,
  grantedBy?: string
) {
  try {
    await connectionPool.query(
      `INSERT INTO apiome.user_feature_flags (user_id, feature_flag_id, enabled, granted_by)
       VALUES ($1, $2, $3, $4)
       ON CONFLICT (user_id, feature_flag_id) DO UPDATE
         SET enabled    = EXCLUDED.enabled,
             granted_by = EXCLUDED.granted_by,
             granted_at = CURRENT_TIMESTAMP`,
      [userId, featureFlagId, enabled, grantedBy ?? null]
    );
    return successResponse({ message: 'Feature flag override saved' });
  } catch (error: any) {
    console.error('Error setting user feature flag:', error);
    return errorResponse(error.message);
  }
}

/**
 * Remove a per-user feature flag override (reverts to license default)
 */
export async function removeUserFeatureFlag(userId: string, featureFlagId: string) {
  try {
    await connectionPool.query(
      `DELETE FROM apiome.user_feature_flags WHERE user_id = $1 AND feature_flag_id = $2`,
      [userId, featureFlagId]
    );
    return successResponse({ message: 'Feature flag override removed' });
  } catch (error: any) {
    console.error('Error removing user feature flag:', error);
    return errorResponse(error.message);
  }
}

// ==================== Tenant Feature Flag Overrides ====================

/**
 * Set (upsert) a per-tenant feature flag override
 */
export async function setTenantFeatureFlag(
  tenantId: string,
  featureFlagId: string,
  enabled: boolean,
  grantedBy?: string
) {
  try {
    await connectionPool.query(
      `INSERT INTO apiome.tenant_feature_flags (tenant_id, feature_flag_id, enabled, granted_by)
       VALUES ($1, $2, $3, $4)
       ON CONFLICT (tenant_id, feature_flag_id) DO UPDATE
         SET enabled    = EXCLUDED.enabled,
             granted_by = EXCLUDED.granted_by,
             granted_at = CURRENT_TIMESTAMP`,
      [tenantId, featureFlagId, enabled, grantedBy ?? null]
    );
    return successResponse({ message: 'Tenant feature flag override saved' });
  } catch (error: any) {
    console.error('Error setting tenant feature flag:', error);
    return errorResponse(error.message);
  }
}

/**
 * Remove a per-tenant feature flag override
 */
export async function removeTenantFeatureFlag(tenantId: string, featureFlagId: string) {
  try {
    await connectionPool.query(
      `DELETE FROM apiome.tenant_feature_flags WHERE tenant_id = $1 AND feature_flag_id = $2`,
      [tenantId, featureFlagId]
    );
    return successResponse({ message: 'Tenant feature flag override removed' });
  } catch (error: any) {
    console.error('Error removing tenant feature flag:', error);
    return errorResponse(error.message);
  }
}

/**
 * Get all feature flag overrides for a tenant
 */
export async function getTenantFeatureFlags(tenantId: string) {
  try {
    const result = await connectionPool.query(
      `SELECT
         ff.id, ff.name, ff.label, ff.description, ff.is_preview,
         tff.enabled, tff.granted_at
       FROM apiome.tenant_feature_flags tff
       JOIN apiome.feature_flags ff ON ff.id = tff.feature_flag_id
       WHERE tff.tenant_id = $1
       ORDER BY ff.label`,
      [tenantId]
    );
    return successResponse({ featureFlags: result.rows });
  } catch (error: any) {
    console.error('Error fetching tenant feature flags:', error);
    return errorResponse(error.message);
  }
}

/**
 * Toggle property template enabled status
 */
export async function togglePropertyTemplateStatus(templateId: string, enabled: boolean) {
  try {
    const result = await connectionPool.query(
      `UPDATE apiome.property_templates 
       SET enabled = $1, updated_at = CURRENT_TIMESTAMP 
       WHERE id = $2 AND deleted_at IS NULL
       RETURNING id, name, enabled`,
      [enabled, templateId]
    );

    if (result.rowCount === 0) {
      return errorResponse('Template not found');
    }

    return successResponse({ template: result.rows[0] });
  } catch (error: any) {
    console.error('Error toggling property template status:', error);
    return errorResponse(error.message);
  }
}

/**
 * Get property template statistics
 */
export async function getPropertyTemplateStats() {
  try {
    const result = await connectionPool.query(
      `SELECT 
         COUNT(*) as total_templates,
         SUM(CASE WHEN is_system = true THEN 1 ELSE 0 END) as system_templates,
         SUM(CASE WHEN is_system = false THEN 1 ELSE 0 END) as tenant_templates,
         SUM(CASE WHEN enabled = true THEN 1 ELSE 0 END) as enabled_templates,
         SUM(CASE WHEN enabled = false THEN 1 ELSE 0 END) as disabled_templates,
         SUM(usage_count) as total_usage,
         COUNT(DISTINCT category) as category_count
       FROM apiome.property_templates
       WHERE deleted_at IS NULL`
    );
    return successResponse({ stats: result.rows[0] });
  } catch (error: any) {
    console.error('Error fetching property template stats:', error);
    return errorResponse(error.message);
  }
}
