'use server';

/**
 * Home's added panels, resolved on the server (HIVE-4.6, #5300).
 *
 * `/ade/dashboard` used to be six stat cards and a Recent Activity list in the left half of a
 * two-column grid — the right half was empty, and there was no path from the overview into
 * work. This module fills that half, and every figure in it is data the app already holds:
 *
 * - **Pick up where you left off** — the newest revision of each project the reader can reach,
 *   with the lifecycle and the *stored* quality score the Versions list shows (`versions.
 *   quality_score`, captured at import by V124 / MFI-4.2). Nothing is linted here: #5259 made
 *   the list stored-first precisely so that rendering a score costs no lint run, and Home is
 *   not the surface to reintroduce one.
 * - **Pinned projects** (#513) — the projects the reader pinned in the current workspace, from
 *   `apiome.project_pins`, which `./project-pins.ts` writes.
 * - **Time spent** (#544) — the reader's own active time per project over 7 and 30 days, from
 *   `apiome.project_time`, which `./project-time.ts` credits from the Versions page's heartbeat.
 * - **Recently viewed** (#510) — the reader's own history from `apiome.project_views`, which the
 *   Versions page writes through `./project-views.ts` each time the reader opens a project.
 * - **Needs attention** — the sunset schedule (`versions.metadata.sunsetAt`, the same column
 *   the sunset timeline reads), blocking findings in the stored lint report, API keys near
 *   expiry, and the reviews the reader owes a decision on or has had changes requested on
 *   (COL-2.4, #4520).
 * - **Publishing pulse** — `versions.published_at` over twelve weeks.
 *
 * Everything derived from those rows lives in `./dashboard-home-model.ts`, which is React- and
 * database-free and unit-tested directly; a `'use server'` module may export only async
 * functions, so it could not have held them anyway.
 *
 * ## Misuse safeguards
 *
 * - **The reader comes from the session, never from the caller.** {@link
 *   getDashboardHomeForSession} takes no arguments, so a client cannot ask for another user's
 *   workspaces the way a `userId` parameter would let it. This is the same seam
 *   `launcher-summary.ts` uses.
 * - **Every query is scoped to the reader's tenants** by the same subquery
 *   `getDashboardStats` uses (`./member-tenants.ts`), so Home can never surface a project, revision
 *   or key from a workspace the reader is not in — not one whose id leaked from elsewhere, one
 *   that suspended them, or one that is disabled or deleted (RCU-35, #7839).
 * - **API keys need the grant.** Key names and expiry dates are read only for workspaces where the
 *   reader holds `api_keys:view`, as the API keys page requires.
 * - **Every section fails soft, on its own.** A Home that cannot count publishes still lists
 *   projects; the page's own job is to be the way into work, so a degraded panel is drawn
 *   empty (and, for "Needs attention", not drawn at all) rather than replaced by an error page.
 *   The four queries therefore run independently and a rejection is confined to its section.
 * - **Row counts are capped in SQL.** The candidate limits below are what stops a workspace
 *   with ten thousand deprecated revisions from serialising all of them to the client to fill a
 *   five-row panel.
 */

import type { Pool } from 'pg';

// db.ts is CommonJS (module.exports); keep parity with helper-database.ts.
// eslint-disable-next-line @typescript-eslint/no-require-imports -- CommonJS pool singleton
const connectionPool = require('./db') as Pool;

import { fetchTenantGrants, grantsAllow, type ActionCaller } from '../auth/action-guard';
import { getAuthSession } from '../auth/server-session';
import { queryPinnedProjects } from './pinned-projects-query';
// The one definition of "needs attention for lint", shared with the launcher's hero chip.
import { LINT_ATTENTION_FROM_WHERE } from './lint-attention-query';
import { createConcurrencyLimit } from './limit-concurrency';
import { memberTenantsSql } from './member-tenants';
import {
  ATTENTION_LIMIT,
  CONTINUE_PROJECT_LIMIT,
  KEY_EXPIRY_ATTENTION_DAYS,
  PULSE_WINDOW_DAYS,
  RECENTLY_VIEWED_LIMIT,
  TIME_SPENT_CANDIDATES,
  pulseWeeksFromCounts,
  emptyDashboardHome,
  keyAttention,
  lintAttention,
  rankAttention,
  reviewAttention,
  revisionStatus,
  sunsetAttention,
  type AttentionItem,
  type ContinueProject,
  type DashboardHome,
  type KeyRow,
  type LintRow,
  type PinnedProject,
  type PulseWeek,
  type RecentlyViewedProject,
  type TimeSpent,
  type ReviewAttentionRow,
  type SunsetRow,
} from './dashboard-home-model';

/**
 * The tenant scope every query below shares.
 *
 * Spelled once so the four cannot drift apart on the one thing that must not drift: which
 * workspaces the reader is allowed to see.
 */
const MEMBER_TENANTS = memberTenantsSql();

/**
 * How many candidate rows each attention query may return.
 *
 * More than {@link ATTENTION_LIMIT} because the three sources are ranked *together* — taking
 * five sunsets and five keys and then keeping the five most urgent of the ten is what lets a
 * key expiring tomorrow displace a sunset a month out. Bounded well below the size of a real
 * workspace so the cost is fixed either way.
 */
const ATTENTION_CANDIDATES = ATTENTION_LIMIT * 4;

/**
 * How many Home sections may run a query at once — and so how many pooled clients one Home render
 * may hold (DBP-1.15, #7198). The UI pool has 10 by default; ten sections started together used to
 * take all of them.
 */
const HOME_MAX_CONNECTIONS = 3;

/* -------------------------------------------------------------------------
   Row coercion
   ------------------------------------------------------------------------- */

/**
 * Read a `pg` value as a number.
 *
 * `COUNT(*)` arrives as a string because `bigint` does not fit a JS number safely, and
 * `quality_score` arrives as a number or `null`. One coercion handles both, and anything
 * unparseable becomes the fallback rather than `NaN` — a `NaN` would reach the DOM as the text
 * "NaN" on a card that is supposed to say how many classes a revision has.
 *
 * @param value Whatever the driver returned for the column.
 * @param fallback What to use when the value is absent or not a finite number.
 * @returns A finite number.
 */
function asNumber(value: unknown, fallback = 0): number {
  if (typeof value === 'number') return Number.isFinite(value) ? value : fallback;
  if (typeof value === 'string') {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : fallback;
  }
  return fallback;
}

/**
 * Read a `pg` timestamp as an ISO string.
 *
 * `timestamptz` columns arrive as `Date` objects, but the same column read out of `jsonb` (the
 * sunset instants) arrives as a string, and a serialised server action has to hand the client
 * one form. ISO is the form the rest of the app's relative-time formatting already takes.
 *
 * @param value A `Date`, an ISO string, or neither.
 * @returns The instant as an ISO string, or `null` when there is no usable instant.
 */
function asInstant(value: unknown): string | null {
  if (value instanceof Date) return Number.isFinite(value.getTime()) ? value.toISOString() : null;
  if (typeof value === 'string') {
    const trimmed = value.trim();
    if (!trimmed) return null;
    const parsed = Date.parse(trimmed);
    return Number.isFinite(parsed) ? new Date(parsed).toISOString() : null;
  }
  return null;
}

/**
 * Read a `pg` value as a non-empty trimmed string.
 *
 * @param value Whatever the driver returned.
 * @returns The trimmed string, or `null` when it is absent or blank.
 */
function asText(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const trimmed = value.trim();
  return trimmed || null;
}

/**
 * Run one section's query, and swallow its failure.
 *
 * @param section Which panel is being loaded, for the log line.
 * @param load The query and its mapping.
 * @param fallback What the panel shows when the query fails.
 * @returns The loaded value, or `fallback`.
 */
async function section<T>(section: string, load: () => Promise<T>, fallback: T): Promise<T> {
  try {
    return await load();
  } catch (error) {
    console.error(`[dashboard-home] ${section} failed; drawing it empty`, error);
    return fallback;
  }
}

/* -------------------------------------------------------------------------
   The four queries
   ------------------------------------------------------------------------- */

/**
 * The projects the reader most recently touched, with their newest revision.
 *
 * Two steps, both inside the database (DBP-1.15, #7198):
 *
 * 1. `latest` walks the reader's live projects and, per project, takes its newest live revision
 *    with a `LATERAL … LIMIT 1` — one probe of `idx_versions_project_created` each, reading only
 *    the dates — then keeps the `limit` most recently touched.
 * 2. Only for those few rows does it read the revision's `metadata`, scores and the two counts.
 *
 * It used to run `DISTINCT ON (project_id)` over every live revision of every project, `metadata`
 * included, to keep three rows.
 *
 * @param userId The reader, from the session.
 * @param limit How many cards to fill.
 * @returns One {@link ContinueProject} per project, most recently touched first.
 */
async function loadContinueProjects(userId: string, limit: number): Promise<ContinueProject[]> {
  const result = await connectionPool.query(
    `WITH latest AS (
       SELECT
         p.id AS project_id, p.name AS project_name, p.tenant_id,
         lv.version_row_id, lv.version_id, lv.published, lv.published_at, lv.updated_at, lv.created_at,
         GREATEST(
           COALESCE(lv.published_at, lv.created_at),
           COALESCE(lv.updated_at, lv.created_at)
         ) AS touched_at
       FROM apiome.projects p
       CROSS JOIN LATERAL (
         SELECT v.id AS version_row_id, v.version_id, v.published, v.published_at, v.updated_at, v.created_at
         FROM apiome.versions v
         WHERE v.project_id = p.id
           AND v.deleted_at IS NULL
         ORDER BY v.created_at DESC NULLS LAST, v.id DESC
         LIMIT 1
       ) lv
       WHERE p.tenant_id IN ${MEMBER_TENANTS}
         AND p.deleted_at IS NULL
       ORDER BY touched_at DESC
       LIMIT $2
     )
     SELECT
       l.project_id,
       l.project_name,
       t.name AS tenant_name,
       l.version_id,
       l.published,
       l.published_at,
       l.updated_at,
       l.created_at,
       v.metadata,
       v.quality_score,
       v.quality_grade,
       (SELECT COUNT(*) FROM apiome.classes c
         WHERE c.version_id = l.version_row_id AND c.deleted_at IS NULL) AS class_count,
       (SELECT COUNT(*) FROM apiome.class_properties cp
         JOIN apiome.classes c2 ON c2.id = cp.class_id
         WHERE c2.version_id = l.version_row_id AND c2.deleted_at IS NULL) AS property_count
     FROM latest l
     JOIN apiome.versions v ON v.id = l.version_row_id
     JOIN apiome.tenants t ON t.id = l.tenant_id
     ORDER BY l.touched_at DESC`,
    [userId, limit],
  );

  const now = new Date();
  return result.rows.map((row) => {
    const published = row.published === true;
    const publishedAt = asInstant(row.published_at);
    const updatedAt = asInstant(row.updated_at);
    const createdAt = asInstant(row.created_at);

    // A publish is only the headline when it is the *most recent* thing that happened: a
    // revision edited after it was published has been worked on since, and saying "Published
    // 3d ago" would hide that.
    const editedAt = updatedAt ?? createdAt;
    const publishIsNewest =
      published && publishedAt != null && (editedAt == null || Date.parse(publishedAt) >= Date.parse(editedAt));

    return {
      projectId: String(row.project_id),
      projectName: asText(row.project_name) ?? 'Untitled project',
      tenantName: asText(row.tenant_name) ?? '',
      versionLabel: asText(row.version_id),
      status: revisionStatus({ published, metadata: row.metadata }, now),
      qualityScore: row.quality_score == null ? null : asNumber(row.quality_score),
      qualityGrade: asText(row.quality_grade),
      classCount: asNumber(row.class_count),
      propertyCount: asNumber(row.property_count),
      touchedAt: (publishIsNewest ? publishedAt : editedAt) ?? new Date(0).toISOString(),
      touchedKind: publishIsNewest ? 'published' : 'edited',
    } satisfies ContinueProject;
  });
}

/**
 * The projects the reader pinned in the current workspace (#513), newest pin first.
 *
 * Scoped and re-checked exactly like {@link loadRecentlyViewed}: the session's workspace, joined
 * against the reader's memberships, trashed projects left out. The statement is shared with the Profile
 * card and the command palette (`./pinned-projects-query.ts`, #542).
 *
 * @param userId The reader, from the session.
 * @param tenantId The session's current workspace id.
 * @returns One {@link PinnedProject} per pin, at most `PROJECT_PIN_LIMIT`.
 */
async function loadPinnedProjects(userId: string, tenantId: string): Promise<PinnedProject[]> {
  return queryPinnedProjects((sql, params) => connectionPool.query(sql, params), userId, tenantId);
}

/** What the time section draws when there is no time, or the read fails. */
const NO_TIME: TimeSpent = { projects: [], total7: 0, total30: 0 };

/**
 * The reader's active time per project in the current workspace (#544), for both windows in one
 * read.
 *
 * Thirty UTC days counting today are read once; `FILTER` splits out the last seven, and the
 * window `SUM(...) OVER ()` totals carry the time on *every* project, not only the candidates the
 * `LIMIT` keeps — so the panel's total is honest even when its bars show five projects of forty.
 * Scoped and re-checked like the other sections: the session's workspace, joined against
 * the reader's memberships, trashed projects left out.
 *
 * @param userId The reader, from the session.
 * @param tenantId The session's current workspace id.
 * @returns The candidates (most time in 30 days first) and both totals.
 */
async function loadTimeSpent(userId: string, tenantId: string): Promise<TimeSpent> {
  const result = await connectionPool.query(
    `SELECT
       p.id AS project_id,
       p.name AS project_name,
       COALESCE(SUM(pt.active_seconds) FILTER (
         WHERE pt.day > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date - 7
       ), 0) AS seconds_7,
       SUM(pt.active_seconds) AS seconds_30,
       SUM(COALESCE(SUM(pt.active_seconds) FILTER (
         WHERE pt.day > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date - 7
       ), 0)) OVER () AS total_7,
       SUM(SUM(pt.active_seconds)) OVER () AS total_30
     FROM apiome.project_time pt
     JOIN apiome.projects p ON p.id = pt.project_id
     WHERE pt.user_id = $1
       AND pt.tenant_id = $2
       AND pt.tenant_id IN ${MEMBER_TENANTS}
       AND p.tenant_id = pt.tenant_id
       AND p.deleted_at IS NULL
       AND pt.day > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date - 30
     GROUP BY p.id, p.name
     HAVING SUM(pt.active_seconds) > 0
     ORDER BY seconds_30 DESC, p.name ASC
     LIMIT $3`,
    [userId, tenantId, TIME_SPENT_CANDIDATES],
  );

  if (result.rows.length === 0) return NO_TIME;
  // Each candidate row carries the 7-day figure the ranking for that window needs; a project
  // busy this week but not in the 30-day top twenty is a case the cap accepts.
  return {
    projects: result.rows.map((row) => ({
      projectId: String(row.project_id),
      projectName: asText(row.project_name) ?? 'Untitled project',
      seconds7: asNumber(row.seconds_7),
      seconds30: asNumber(row.seconds_30),
    })),
    total7: asNumber(result.rows[0].total_7),
    total30: asNumber(result.rows[0].total_30),
  };
}

/**
 * The projects the reader most recently opened in the current workspace (#510).
 *
 * Scoped to the session's workspace — the same scope as `GET /v1/projects/{tenant}/recently-viewed`
 * — and re-checked against the reader's memberships, so a stale `current_tenant_id` lists nothing rather
 * than a workspace the reader has left. Trashed projects drop off; the newest revision's label is
 * a bounded lateral read per row.
 *
 * @param userId The reader, from the session.
 * @param tenantId The session's current workspace id.
 * @param limit How many rows to fill.
 * @returns One {@link RecentlyViewedProject} per project, last opened first.
 */
async function loadRecentlyViewed(
  userId: string,
  tenantId: string,
  limit: number,
): Promise<RecentlyViewedProject[]> {
  const result = await connectionPool.query(
    `SELECT
       p.id AS project_id,
       p.name AS project_name,
       pv.last_viewed_at,
       pv.view_count,
       lv.version_id
     FROM apiome.project_views pv
     JOIN apiome.projects p ON p.id = pv.project_id
     LEFT JOIN LATERAL (
       SELECT v.version_id
       FROM apiome.versions v
       WHERE v.project_id = p.id AND v.deleted_at IS NULL
       ORDER BY v.created_at DESC, v.id DESC
       LIMIT 1
     ) lv ON true
     WHERE pv.user_id = $1
       AND pv.tenant_id = $2
       AND pv.tenant_id IN ${MEMBER_TENANTS}
       AND p.tenant_id = pv.tenant_id
       AND p.deleted_at IS NULL
     ORDER BY pv.last_viewed_at DESC, p.name ASC
     LIMIT $3`,
    [userId, tenantId, limit],
  );

  return result.rows.flatMap((row) => {
    const lastViewedAt = asInstant(row.last_viewed_at);
    if (!lastViewedAt) return [];
    return [
      {
        projectId: String(row.project_id),
        projectName: asText(row.project_name) ?? 'Untitled project',
        versionLabel: asText(row.version_id),
        lastViewedAt,
        viewCount: Math.max(1, asNumber(row.view_count, 1)),
      } satisfies RecentlyViewedProject,
    ];
  });
}

/**
 * Revisions with a sunset already reached or coming up.
 *
 * The date is `versions.sunset_at` (V422, DBP-1.15 #7198): a stored generated column holding the
 * first non-empty of `metadata.sunsetAt`, `sunsetDate` and `sunset_date`. REST's
 * `list_sunset_timeline_entries` reads the same column, so Home and the sunset timeline agree, and
 * the filter no longer detoasts `metadata` for every live revision. The window is applied in SQL as well
 * as in {@link sunsetAttention} — SQL to bound the rows fetched, the model to make the
 * threshold a tested number rather than an interval buried in a string.
 *
 * @param userId The reader, from the session.
 * @returns Candidate rows, nearest sunset first.
 */
async function loadSunsetRows(userId: string): Promise<SunsetRow[]> {
  const result = await connectionPool.query(
    `SELECT
       v.id AS version_row_id,
       v.version_id,
       v.published,
       p.name AS project_name,
       v.sunset_at
     FROM apiome.versions v
     JOIN apiome.projects p ON p.id = v.project_id
     WHERE p.tenant_id IN ${MEMBER_TENANTS}
       AND p.deleted_at IS NULL
       AND v.deleted_at IS NULL
       AND v.sunset_at IS NOT NULL
     ORDER BY v.sunset_at ASC
     LIMIT $2`,
    [userId, ATTENTION_CANDIDATES],
  );

  return result.rows.flatMap((row) => {
    const sunsetAt = asText(row.sunset_at);
    const versionLabel = asText(row.version_id);
    if (!sunsetAt || !versionLabel) return [];
    return [
      {
        versionRowId: String(row.version_row_id),
        versionLabel,
        projectName: asText(row.project_name) ?? 'Untitled project',
        sunsetAt,
        published: row.published === true,
      } satisfies SunsetRow,
    ];
  });
}

/**
 * Unpublished revisions whose stored lint report counts at least one blocking finding.
 *
 * Unpublished only: a blocking finding matters here because it is what the *publish gate* will
 * reject, and a revision already published is past that gate — surfacing it would be advice
 * the reader can no longer act on from this panel.
 *
 * `jsonb_typeof(...) = 'number'` guards the cast. Without it a report whose `severity_counts`
 * held a string would abort the whole statement, and the panel would vanish for a reason that
 * has nothing to do with the reader's workspace.
 *
 * @param userId The reader, from the session.
 * @returns Candidate rows, most findings first.
 */
async function loadLintRows(userId: string): Promise<LintRow[]> {
  const result = await connectionPool.query(
    `SELECT
       v.id AS version_row_id,
       v.version_id,
       p.name AS project_name,
       v.lint_error_count AS error_count
     ${LINT_ATTENTION_FROM_WHERE}
     ORDER BY error_count DESC, v.created_at DESC
     LIMIT $2`,
    [userId, ATTENTION_CANDIDATES],
  );

  return result.rows.flatMap((row) => {
    const versionLabel = asText(row.version_id);
    const errorCount = asNumber(row.error_count);
    if (!versionLabel || errorCount <= 0) return [];
    return [
      {
        versionRowId: String(row.version_row_id),
        versionLabel,
        projectName: asText(row.project_name) ?? 'Untitled project',
        errorCount,
      } satisfies LintRow,
    ];
  });
}

/**
 * Which keys the reader may be warned about: live, enabled workspace keys at or near their expiry,
 * in the reader's workspaces. Parameters: `$1` the reader, `$2` the warning window in days.
 */
const EXPIRING_KEYS_FROM_WHERE = `FROM apiome.api_keys ak
     JOIN apiome.tenants t ON t.id = ak.tenant_id
     WHERE ak.tenant_id IN ${MEMBER_TENANTS}
       AND ak.deleted_at IS NULL
       AND ak.enabled = true
       AND ak.kind = 'workspace'
       AND ak.expires_at IS NOT NULL
       AND ak.expires_at <= NOW() + ($2 || ' days')::interval`;

/**
 * The workspaces with an expiring key where the reader holds `api_keys:view` (RCU-35, #7839).
 *
 * The grant is apiome-rest's answer, as for the API keys page, and a workspace REST cannot answer
 * for is left out. Only workspaces that have something to warn about are asked, the most urgent
 * first and at most {@link ATTENTION_CANDIDATES}; the usual Home load asks about none.
 *
 * @param caller The reader, from the session.
 * @returns Workspace ids.
 */
async function loadKeyTenants(caller: ActionCaller): Promise<string[]> {
  const result = await connectionPool.query(
    `SELECT t.id AS tenant_id, t.slug
     ${EXPIRING_KEYS_FROM_WHERE}
     GROUP BY t.id, t.slug
     ORDER BY MIN(ak.expires_at) ASC
     LIMIT $3`,
    [caller.userId, String(KEY_EXPIRY_ATTENTION_DAYS), ATTENTION_CANDIDATES],
  );
  const allowed = await Promise.all(
    result.rows.map(async (row) => {
      const tenantId = String(row.tenant_id);
      const grants = await fetchTenantGrants(caller, tenantId, String(row.slug));
      return grantsAllow(grants, 'api_keys:view') ? [tenantId] : [];
    }),
  );
  return allowed.flat();
}

/**
 * Enabled API keys at or near their expiry, where the reader may see the key list.
 *
 * Disabled keys are excluded: a key nobody can use cannot break a pipeline, so asking the
 * reader to rotate it is noise. So are removed keys, which `deleteApiKey` soft-deletes. Agent
 * keys (`kind = 'agent'`, AGX-3.1 / #4537) are excluded too: they are not listed on the API keys page this item links to.
 *
 * @param caller The reader, from the session.
 * @returns Candidate rows, nearest expiry first.
 */
async function loadKeyRows(caller: ActionCaller): Promise<KeyRow[]> {
  const tenantIds = await loadKeyTenants(caller);
  if (tenantIds.length === 0) return [];
  const result = await connectionPool.query(
    `SELECT
       ak.id AS key_id,
       ak.name AS key_name,
       ak.expires_at,
       t.name AS tenant_name
     ${EXPIRING_KEYS_FROM_WHERE}
       AND ak.tenant_id = ANY($3::uuid[])
     ORDER BY ak.expires_at ASC
     LIMIT $4`,
    [caller.userId, String(KEY_EXPIRY_ATTENTION_DAYS), tenantIds, ATTENTION_CANDIDATES],
  );

  return result.rows.flatMap((row) => {
    const expiresAt = asInstant(row.expires_at);
    const keyName = asText(row.key_name);
    if (!expiresAt || !keyName) return [];
    return [
      {
        keyId: String(row.key_id),
        keyName,
        tenantName: asText(row.tenant_name) ?? '',
        expiresAt,
      } satisfies KeyRow,
    ];
  });
}

/**
 * The name of the workspace the session is in.
 *
 * Membership is re-checked rather than trusted: `current_tenant_id` comes from the session,
 * which the reader's own client can ask to update, so the lookup is joined against
 * the reader's memberships. A stale or forged id therefore yields no name — and a breadcrumb with no
 * workspace step — instead of naming a workspace the reader is not in.
 *
 * @param userId The reader, from the session.
 * @param tenantId The session's current workspace id.
 * @returns The workspace's name, or `null`.
 */
async function loadWorkspaceName(userId: string, tenantId: string): Promise<string | null> {
  const result = await connectionPool.query(
    `SELECT t.name
     FROM apiome.tenants t
     WHERE t.id = $2
       AND t.id IN ${MEMBER_TENANTS}
     LIMIT 1`,
    [userId, tenantId],
  );
  return result.rows.length > 0 ? asText(result.rows[0].name) : null;
}

/**
 * Publishes inside the pulse window, counted per week.
 *
 * The database does the counting (DBP-1.13, #7196): one row per week instead of one per
 * publish. `date_trunc('week', …)` over the UTC wall time is the Monday `weekStartOf` computes —
 * ISO weeks start on Monday, and converting to UTC first keeps the session's time zone out of
 * it. {@link pulseWeeksFromCounts} then lays the counts onto the twelve bars, so the shape (every
 * week present, nothing outside the window) is still decided by the unit-tested model.
 *
 * @param userId The reader, from the session.
 * @returns One bucket per week of the pulse window, oldest first.
 */
async function loadPulse(userId: string): Promise<PulseWeek[]> {
  const result = await connectionPool.query(
    `SELECT to_char(date_trunc('week', v.published_at AT TIME ZONE 'UTC'), 'YYYY-MM-DD') AS week_start,
            COUNT(*)::int AS publish_count
     FROM apiome.versions v
     JOIN apiome.projects p ON p.id = v.project_id
     WHERE p.tenant_id IN ${MEMBER_TENANTS}
       AND p.deleted_at IS NULL
       AND v.deleted_at IS NULL
       AND v.published = true
       AND v.published_at IS NOT NULL
       AND v.published_at >= NOW() - ($2 || ' days')::interval
     GROUP BY 1`,
    [userId, String(PULSE_WINDOW_DAYS)],
  );

  const counts = result.rows.flatMap((row) => {
    const weekStart = asText(row.week_start);
    const count = Number(row.publish_count);
    return weekStart && Number.isFinite(count) ? [{ weekStart, count }] : [];
  });
  return pulseWeeksFromCounts(counts, new Date());
}

/**
 * The open reviews this reader has something to do about (COL-2.4, #4520).
 *
 * Two situations, and only two — the `LEFT JOIN` decides which by matching a **pending row of the
 * current round** for this reader:
 *
 * - they still owe a decision (`rr.id IS NOT NULL`), or
 * - they requested the review and it came back `changes_requested`.
 *
 * The join is restricted to `rr.round = r.round` for the same reason COL-2.3's publish gate
 * counts only that round: an earlier round's pending row is history, not a task. Withdrawn
 * reviews (`closed_at`) are excluded — withdrawing is how you say there is nothing to do.
 *
 * @param userId The reader, from the session.
 * @returns Candidate rows, longest-waiting first.
 */
async function loadReviewRows(userId: string): Promise<ReviewAttentionRow[]> {
  const result = await connectionPool.query(
    `SELECT
       r.id::text AS review_id,
       r.state,
       v.version_id,
       p.name AS project_name,
       (rr.id IS NOT NULL) AS awaiting_me
     FROM apiome.reviews r
     JOIN apiome.projects p ON p.id = r.project_id
     JOIN apiome.versions v ON v.id = r.version_id
     LEFT JOIN apiome.review_reviewers rr
            ON rr.review_id = r.id
           AND rr.round = r.round
           AND rr.user_id = $1::uuid
           AND rr.decision = 'pending'
     WHERE p.tenant_id IN ${MEMBER_TENANTS}
       AND p.deleted_at IS NULL
       AND v.deleted_at IS NULL
       AND r.closed_at IS NULL
       AND (
         (r.state = 'in_review' AND rr.id IS NOT NULL)
         OR (r.state = 'changes_requested' AND r.requested_by = $1::uuid)
       )
     ORDER BY r.updated_at ASC
     LIMIT $2`,
    [userId, ATTENTION_CANDIDATES],
  );

  return result.rows.flatMap((row) => {
    const reviewId = asText(row.review_id);
    const versionLabel = asText(row.version_id);
    if (!reviewId || !versionLabel) return [];
    return [
      {
        reviewId,
        versionLabel,
        projectName: asText(row.project_name) ?? 'Untitled project',
        state: asText(row.state) ?? 'in_review',
        awaitingMe: row.awaiting_me === true,
      } satisfies ReviewAttentionRow,
    ];
  });
}

/* -------------------------------------------------------------------------
   The entry point
   ------------------------------------------------------------------------- */

/**
 * Everything Home shows beyond the stats, the activity list and the checklist.
 *
 * The reader is the signed-in session; a signed-out call resolves to the empty payload without
 * touching the database. The sections load independently — one failing costs its own panel and
 * nothing else — and concurrently, but at most {@link HOME_MAX_CONNECTIONS} at a time, so one Home
 * render never holds more than that many of the pool's clients (DBP-1.15, #7198).
 *
 * @returns The assembled payload, or {@link emptyDashboardHome} when there is no session.
 */
export async function getDashboardHomeForSession(): Promise<DashboardHome> {
  const session = await getAuthSession().catch(() => null);
  const user = session?.user as
    | { user_id?: string; current_tenant_id?: string; email?: string | null; name?: string | null }
    | undefined;
  const userId = user?.user_id;
  if (!userId) return emptyDashboardHome();
  const tenantId = user?.current_tenant_id;
  const caller: ActionCaller = { userId, tenantId: tenantId ?? null, email: user?.email, name: user?.name };
  // At most HOME_MAX_CONNECTIONS sections hold a pooled client at once (DBP-1.15, #7198).
  const limit = createConcurrencyLimit(HOME_MAX_CONNECTIONS);
  const run = <T>(name: string, load: () => Promise<T>, fallback: T) => section<T>(name, () => limit(load), fallback);

  const [
    workspaceName,
    continueProjects,
    pinnedProjects,
    recentlyViewed,
    timeSpent,
    sunsetRows,
    lintRows,
    keyRows,
    reviewRows,
    pulse,
  ] = await Promise.all([
      tenantId
        ? run<string | null>('workspace name', () => loadWorkspaceName(userId, tenantId), null)
        : Promise.resolve(null),
      run<ContinueProject[]>(
        'continue projects',
        () => loadContinueProjects(userId, CONTINUE_PROJECT_LIMIT),
        [],
      ),
      tenantId
        ? run<PinnedProject[]>('pinned projects', () => loadPinnedProjects(userId, tenantId), [])
        : Promise.resolve([]),
      tenantId
        ? run<RecentlyViewedProject[]>(
            'recently viewed',
            () => loadRecentlyViewed(userId, tenantId, RECENTLY_VIEWED_LIMIT),
            [],
          )
        : Promise.resolve([]),
      tenantId
        ? run<TimeSpent>('time spent', () => loadTimeSpent(userId, tenantId), NO_TIME)
        : Promise.resolve(NO_TIME),
      run<SunsetRow[]>('sunset schedule', () => loadSunsetRows(userId), []),
      run<LintRow[]>('lint gate', () => loadLintRows(userId), []),
      run<KeyRow[]>('key expiry', () => loadKeyRows(caller), []),
      run<ReviewAttentionRow[]>('reviews', () => loadReviewRows(userId), []),
      run<PulseWeek[]>('publishing pulse', () => loadPulse(userId), []),
    ]);

  const now = new Date();
  const attention: AttentionItem[] = rankAttention([
    sunsetAttention(sunsetRows, now),
    lintAttention(lintRows),
    keyAttention(keyRows, now),
    reviewAttention(reviewRows),
  ]);

  return {
    workspaceName,
    continueProjects,
    pinnedProjects,
    recentlyViewed,
    timeSpent,
    attention,
    pulse,
  };
}
