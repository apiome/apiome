/**
 * Home's data layer (HIVE-4.6, #5300).
 *
 * `lib/db/dashboard-home.ts` adds no data of its own: it assembles Home's added panels out of
 * columns other screens already read — `versions.quality_score` (V124 / MFI-4.2, the same stored
 * score the Versions list shows since #5259), `versions.metadata.sunsetAt` (the same key the
 * sunset timeline reads), `versions.published_at` and `api_keys.expires_at`.
 *
 * Three properties are worth guarding, and all three are about failure and about scope rather
 * than about SQL:
 *
 * 1. **The reader comes from the session.** The function takes no arguments, so a client cannot
 *    ask for another user's workspaces. Every query is parameterised on that session user.
 * 2. **Every section fails soft, on its own.** Home's job is to be the way into work; a page that
 *    cannot count publishes must still list projects. So one query throwing costs its panel and
 *    nothing else.
 * 3. **Nothing crosses a workspace boundary.** Every statement scopes through `memberTenantsSql`,
 *    including the breadcrumb's workspace lookup — `current_tenant_id` arrives from a session the
 *    reader's own client can ask to update, so it is re-checked rather than trusted.
 *
 * The pool is mocked per statement, keyed on a fragment of the SQL, which is what lets a single
 * test fail exactly one section.
 */

import { getAuthSession } from './__mocks__/server-session';

// The session this suite scripts (RCU-67, #7871: server tests no longer get it implicitly).
jest.mock('../lib/auth/server-session', () => jest.requireActual('./__mocks__/server-session'));
jest.mock('../lib/rest-auth', () => ({
  REST_API_BASE_URL: 'http://rest.test/v1',
  createRestAuthHeaders: jest.fn(() => ({ Authorization: 'Bearer test' })),
}));
import {
  ATTENTION_HREF,
  PROJECT_PIN_LIMIT,
  PULSE_WEEKS,
  RECENTLY_VIEWED_LIMIT,
  TIME_SPENT_CANDIDATES,
  weekStartOf,
} from '@lib/db/dashboard-home-model';

/** Every `connectionPool.query` call the module makes, in order. */
const queries: { sql: string; params: unknown[] }[] = [];

/** Per-section responses, keyed on a fragment of the statement that section runs. */
type Responder = () => Promise<{ rows: unknown[] }>;
const responders = new Map<string, Responder>();

jest.mock('../lib/db/db', () => ({
  query: (sql: string, params: unknown[]) => {
    queries.push({ sql, params });
    for (const [fragment, responder] of responders) {
      if (sql.includes(fragment)) return responder();
    }
    return Promise.resolve({ rows: [] });
  },
}));

import { getDashboardHomeForSession } from '../lib/db/dashboard-home';
import { memberTenantsSql } from '../lib/db/member-tenants';

/** Statement fragments, one per section, unique to that section's SQL. */
const SECTION = {
  workspace: 'FROM apiome.tenants t',
  continueProjects: 'WITH latest AS',
  recentlyViewed: 'FROM apiome.project_views pv',
  pinned: 'FROM apiome.project_pins pp',
  timeSpent: 'FROM apiome.project_time pt',
  sunset: 'v.sunset_at IS NOT NULL',
  lint: 'v.lint_error_count',
  keys: 'FROM apiome.api_keys ak',
  pulse: "date_trunc('week', v.published_at AT TIME ZONE 'UTC')",
} as const;

/** A session for a signed-in reader with a current workspace. */
const SESSION = { user: { user_id: 'user-1', current_tenant_id: 'tenant-1' } };

/** Answer one section with rows. */
function answer(fragment: string, rows: unknown[]): void {
  responders.set(fragment, () => Promise.resolve({ rows }));
}

/** Make one section throw, as an unreachable database would. */
function fail(fragment: string, message = 'connection terminated'): void {
  responders.set(fragment, () => Promise.reject(new Error(message)));
}

/** The reader's grants per workspace slug, as apiome-rest answers them; an absent slug is refused. */
const grants = new Map<string, { is_admin?: boolean; permissions?: string[] }>();
const fetchMock: jest.Mock<Promise<{ ok: boolean; json: () => Promise<unknown> }>, [string, RequestInit?]> = jest.fn(async (url) => {
  const answered = grants.get(/\/access\/([^/]+)\/permissions\/me$/.exec(url)?.[1] ?? '');
  return { ok: answered !== undefined, json: async () => answered };
});
const originalFetch = global.fetch;

/** One expiring key; the same row answers the workspace lookup and the key read. */
const KEY_ROW = {
  tenant_id: 'tenant-1',
  slug: 'acme-corp',
  key_id: 'k-1',
  key_name: 'ci-deploy',
  tenant_name: 'Acme Corp',
  expires_at: new Date(Date.now() - 2 * 86_400_000),
};

/** Now, as a fixed instant the fixtures are stated relative to. */
const DAY_MS = 86_400_000;

/** One row of the continue-projects query, as `pg` hands it back. */
function projectRow(overrides: Record<string, unknown> = {}) {
  return {
    project_id: 'p-1',
    project_name: 'Payments API',
    tenant_name: 'Acme Corp',
    version_id: 'v2.4.0',
    published: false,
    published_at: null,
    updated_at: new Date(Date.now() - 2 * 3_600_000),
    created_at: new Date(Date.now() - 5 * DAY_MS),
    metadata: {},
    quality_score: 88,
    quality_grade: 'B',
    // `COUNT(*)` is `bigint`, which `pg` returns as a string.
    class_count: '18',
    property_count: '42',
    ...overrides,
  };
}

beforeEach(() => {
  queries.length = 0;
  responders.clear();
  grants.clear();
  grants.set('acme-corp', { permissions: ['api_keys:view'] });
  fetchMock.mockClear();
  global.fetch = fetchMock as unknown as typeof fetch;
  (getAuthSession as jest.Mock).mockReset();
  (getAuthSession as jest.Mock).mockResolvedValue(SESSION);
  jest.spyOn(console, 'error').mockImplementation(() => undefined);
});

afterEach(() => {
  global.fetch = originalFetch;
  jest.restoreAllMocks();
});

/* -------------------------------------------------------------------------
   1. The reader is the session
   ------------------------------------------------------------------------- */

describe('getDashboardHomeForSession — who it reads for', () => {
  it('touches no database at all when there is no session', async () => {
    (getAuthSession as jest.Mock).mockResolvedValue(null);
    const home = await getDashboardHomeForSession();

    expect(queries).toHaveLength(0);
    expect(home).toEqual({
      workspaceName: null,
      continueProjects: [],
      pinnedProjects: [],
      recentlyViewed: [],
      timeSpent: { projects: [], total7: 0, total30: 0 },
      attention: [],
      pulse: [],
    });
  });

  it('touches no database when the session has no user id', async () => {
    (getAuthSession as jest.Mock).mockResolvedValue({ user: { email: 'ada@example.test' } });
    await getDashboardHomeForSession();
    expect(queries).toHaveLength(0);
  });

  it('survives a session lookup that throws', async () => {
    (getAuthSession as jest.Mock).mockRejectedValue(new Error('cookie jar is on fire'));
    const home = await getDashboardHomeForSession();
    expect(home.continueProjects).toEqual([]);
    expect(queries).toHaveLength(0);
  });

  it('parameterises every statement on the session user, and never interpolates an id', async () => {
    await getDashboardHomeForSession();

    expect(queries.length).toBeGreaterThan(0);
    for (const { sql, params } of queries) {
      expect(params[0]).toBe('user-1');
      expect(sql).not.toContain('user-1');
    }
  });

  it('scopes every statement to active memberships of live workspaces (RCU-35)', async () => {
    answer(SECTION.keys, [KEY_ROW]);
    await getDashboardHomeForSession();
    expect(queries).toHaveLength(11);
    for (const { sql } of queries) {
      expect(sql).toContain(memberTenantsSql());
    }
  });

  it('re-checks membership before naming the workspace from the session', async () => {
    // `current_tenant_id` comes from a session the reader's own client can ask to update, so a
    // stale or forged id must yield no name rather than name a workspace they are not in.
    answer(SECTION.workspace, []);
    const home = await getDashboardHomeForSession();

    const workspace = queries.find((entry) => entry.sql.includes(SECTION.workspace));
    expect(workspace?.sql).toContain(memberTenantsSql());
    expect(workspace?.params).toEqual(['user-1', 'tenant-1']);
    expect(home.workspaceName).toBeNull();
  });

  it('skips the workspace lookup entirely when the session has no current workspace', async () => {
    (getAuthSession as jest.Mock).mockResolvedValue({ user: { user_id: 'user-1' } });
    const home = await getDashboardHomeForSession();

    expect(queries.some((entry) => entry.sql.includes(SECTION.workspace))).toBe(false);
    expect(home.workspaceName).toBeNull();
  });

  it('names the workspace when membership checks out', async () => {
    answer(SECTION.workspace, [{ name: 'Acme Corp' }]);
    const home = await getDashboardHomeForSession();
    expect(home.workspaceName).toBe('Acme Corp');
  });
});

/* -------------------------------------------------------------------------
   2. Pick up where you left off
   ------------------------------------------------------------------------- */

describe('the continue-projects section', () => {
  it('maps a row to a card, coercing the bigint counts pg returns as strings', async () => {
    answer(SECTION.continueProjects, [projectRow()]);
    const home = await getDashboardHomeForSession();

    expect(home.continueProjects).toHaveLength(1);
    expect(home.continueProjects[0]).toMatchObject({
      projectId: 'p-1',
      projectName: 'Payments API',
      tenantName: 'Acme Corp',
      versionLabel: 'v2.4.0',
      status: 'draft',
      qualityScore: 88,
      qualityGrade: 'B',
      classCount: 18,
      propertyCount: 42,
      touchedKind: 'edited',
    });
    expect(Number.isNaN(home.continueProjects[0].classCount)).toBe(false);
  });

  it('serialises timestamps as ISO strings, whichever form the column arrived in', async () => {
    answer(SECTION.continueProjects, [projectRow()]);
    const home = await getDashboardHomeForSession();
    expect(home.continueProjects[0].touchedAt).toMatch(/^\d{4}-\d{2}-\d{2}T.*Z$/);
  });

  it('says "published" only when the publish is the newest thing that happened', async () => {
    const publishedAt = new Date(Date.now() - 3 * DAY_MS);
    answer(SECTION.continueProjects, [
      projectRow({
        published: true,
        published_at: publishedAt,
        updated_at: publishedAt,
        metadata: {},
      }),
    ]);
    let home = await getDashboardHomeForSession();
    expect(home.continueProjects[0].touchedKind).toBe('published');
    expect(home.continueProjects[0].status).toBe('published');

    // Edited after publishing: the card must not hide that behind "Published 3 days ago".
    queries.length = 0;
    answer(SECTION.continueProjects, [
      projectRow({
        published: true,
        published_at: publishedAt,
        updated_at: new Date(Date.now() - 3_600_000),
      }),
    ]);
    home = await getDashboardHomeForSession();
    expect(home.continueProjects[0].touchedKind).toBe('edited');
  });

  it('reads the lifecycle out of metadata rather than out of the published flag alone', async () => {
    answer(SECTION.continueProjects, [
      projectRow({ published: true, metadata: { lifecycle: 'deprecated' } }),
    ]);
    const home = await getDashboardHomeForSession();
    expect(home.continueProjects[0].status).toBe('deprecated');
  });

  it('keeps an unscored revision unscored rather than calling it zero', async () => {
    answer(SECTION.continueProjects, [projectRow({ quality_score: null, quality_grade: null })]);
    const home = await getDashboardHomeForSession();
    expect(home.continueProjects[0].qualityScore).toBeNull();
    expect(home.continueProjects[0].qualityGrade).toBeNull();
  });

  it('names an untitled project rather than rendering an empty heading', async () => {
    answer(SECTION.continueProjects, [projectRow({ project_name: '   ' })]);
    const home = await getDashboardHomeForSession();
    expect(home.continueProjects[0].projectName).toBe('Untitled project');
  });

  it('caps the query in SQL rather than in the page', async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.continueProjects));
    expect(entry?.sql).toContain('LIMIT $2');
    expect(entry?.params[1]).toBe(3);
  });

  it('excludes deleted projects and revisions', async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.continueProjects));
    expect(entry?.sql).toContain('p.deleted_at IS NULL');
    expect(entry?.sql).toContain('v.deleted_at IS NULL');
  });
});

/* -------------------------------------------------------------------------
   3. Needs attention
   ------------------------------------------------------------------------- */

describe('the recently-viewed section (#510)', () => {
  /** One row of the recently-viewed query, as `pg` hands it back. */
  function viewRow(overrides: Record<string, unknown> = {}) {
    return {
      project_id: 'p-7',
      project_name: 'Orders API',
      last_viewed_at: new Date('2026-10-21T14:30:00.000Z'),
      view_count: '4',
      version_id: 'v1.2.0',
      ...overrides,
    };
  }

  it('maps a row, coercing the count and serialising the instant', async () => {
    answer(SECTION.recentlyViewed, [viewRow()]);
    const home = await getDashboardHomeForSession();

    expect(home.recentlyViewed).toEqual([
      {
        projectId: 'p-7',
        projectName: 'Orders API',
        versionLabel: 'v1.2.0',
        lastViewedAt: '2026-10-21T14:30:00.000Z',
        viewCount: 4,
      },
    ]);
  });

  it('keeps a project with no revisions, and names an untitled one', async () => {
    answer(SECTION.recentlyViewed, [viewRow({ version_id: null, project_name: ' ' })]);
    const home = await getDashboardHomeForSession();
    expect(home.recentlyViewed[0]).toMatchObject({
      versionLabel: null,
      projectName: 'Untitled project',
    });
  });

  it('drops a row with no usable instant', async () => {
    answer(SECTION.recentlyViewed, [viewRow({ last_viewed_at: null })]);
    const home = await getDashboardHomeForSession();
    expect(home.recentlyViewed).toEqual([]);
  });

  it("reads only the reader's own history in the current workspace, capped in SQL", async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.recentlyViewed));

    expect(entry?.params).toEqual(['user-1', 'tenant-1', RECENTLY_VIEWED_LIMIT]);
    expect(entry?.sql).toContain('pv.user_id = $1');
    expect(entry?.sql).toContain('pv.tenant_id = $2');
    expect(entry?.sql).toContain('p.deleted_at IS NULL');
    expect(entry?.sql).toContain('ORDER BY pv.last_viewed_at DESC');
    expect(entry?.sql).toContain('LIMIT $3');
  });

  it('skips the query when the session has no current workspace', async () => {
    (getAuthSession as jest.Mock).mockResolvedValue({ user: { user_id: 'user-1' } });
    const home = await getDashboardHomeForSession();

    expect(queries.some((entry) => entry.sql.includes(SECTION.recentlyViewed))).toBe(false);
    expect(home.recentlyViewed).toEqual([]);
  });

  it('fails soft: the other panels still load', async () => {
    fail(SECTION.recentlyViewed);
    answer(SECTION.continueProjects, [projectRow()]);
    const home = await getDashboardHomeForSession();

    expect(home.recentlyViewed).toEqual([]);
    expect(home.continueProjects).toHaveLength(1);
  });
});

describe('the pinned-projects section (#513)', () => {
  /** One row of the pinned query, as `pg` hands it back. */
  function pinRow(overrides: Record<string, unknown> = {}) {
    return {
      project_id: 'p-9',
      project_name: 'Billing API',
      pinned_at: new Date('2026-10-20T09:00:00.000Z'),
      version_id: 'v3.0.0',
      ...overrides,
    };
  }

  it('maps a row and serialises the instant', async () => {
    answer(SECTION.pinned, [pinRow()]);
    const home = await getDashboardHomeForSession();
    expect(home.pinnedProjects).toEqual([
      {
        projectId: 'p-9',
        projectName: 'Billing API',
        versionLabel: 'v3.0.0',
        pinnedAt: '2026-10-20T09:00:00.000Z',
      },
    ]);
  });

  it('keeps a project with no revisions, names an untitled one, drops a row with no instant', async () => {
    answer(SECTION.pinned, [
      pinRow({ version_id: null, project_name: '' }),
      pinRow({ project_id: 'p-10', pinned_at: null }),
    ]);
    const home = await getDashboardHomeForSession();
    expect(home.pinnedProjects).toHaveLength(1);
    expect(home.pinnedProjects[0]).toMatchObject({ versionLabel: null, projectName: 'Untitled project' });
  });

  it("reads only the reader's own pins in the current workspace, capped at the pin limit", async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.pinned));

    expect(entry?.params).toEqual(['user-1', 'tenant-1', PROJECT_PIN_LIMIT]);
    expect(entry?.sql).toContain('pp.user_id = $1');
    expect(entry?.sql).toContain('pp.tenant_id = $2');
    expect(entry?.sql).toContain('p.deleted_at IS NULL');
    expect(entry?.sql).toContain('ORDER BY pp.pinned_at DESC');
  });

  it('skips the query when the session has no current workspace', async () => {
    (getAuthSession as jest.Mock).mockResolvedValue({ user: { user_id: 'user-1' } });
    const home = await getDashboardHomeForSession();
    expect(queries.some((entry) => entry.sql.includes(SECTION.pinned))).toBe(false);
    expect(home.pinnedProjects).toEqual([]);
  });

  it('fails soft: the other panels still load', async () => {
    fail(SECTION.pinned);
    answer(SECTION.continueProjects, [projectRow()]);
    const home = await getDashboardHomeForSession();
    expect(home.pinnedProjects).toEqual([]);
    expect(home.continueProjects).toHaveLength(1);
  });
});

describe('the time-spent section (#544)', () => {
  it('maps both windows and both totals, coercing the bigints pg returns as strings', async () => {
    answer(SECTION.timeSpent, [
      { project_id: 'p-1', project_name: 'Payments', seconds_7: '3600', seconds_30: '7200', total_7: '3600', total_30: '9000' },
      { project_id: 'p-2', project_name: ' ', seconds_7: '0', seconds_30: '1800', total_7: '3600', total_30: '9000' },
    ]);
    const home = await getDashboardHomeForSession();
    expect(home.timeSpent).toEqual({
      projects: [
        { projectId: 'p-1', projectName: 'Payments', seconds7: 3600, seconds30: 7200 },
        { projectId: 'p-2', projectName: 'Untitled project', seconds7: 0, seconds30: 1800 },
      ],
      total7: 3600,
      total30: 9000,
    });
  });

  it("reads only the reader's own time in the current workspace, over 30 days, capped", async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.timeSpent));

    expect(entry?.params).toEqual(['user-1', 'tenant-1', TIME_SPENT_CANDIDATES]);
    expect(entry?.sql).toContain('pt.user_id = $1');
    expect(entry?.sql).toContain('pt.tenant_id = $2');
    expect(entry?.sql).toContain('p.deleted_at IS NULL');
    expect(entry?.sql).toContain("pt.day > (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')::date - 30");
    expect(entry?.sql).toContain('OVER ()');
  });

  it('is empty with no time, with no workspace, and when the read fails', async () => {
    let home = await getDashboardHomeForSession();
    expect(home.timeSpent).toEqual({ projects: [], total7: 0, total30: 0 });

    (getAuthSession as jest.Mock).mockResolvedValue({ user: { user_id: 'user-1' } });
    queries.length = 0;
    home = await getDashboardHomeForSession();
    expect(queries.some((entry) => entry.sql.includes(SECTION.timeSpent))).toBe(false);

    (getAuthSession as jest.Mock).mockResolvedValue(SESSION);
    fail(SECTION.timeSpent);
    answer(SECTION.continueProjects, [projectRow()]);
    home = await getDashboardHomeForSession();
    expect(home.timeSpent.projects).toEqual([]);
    expect(home.continueProjects).toHaveLength(1);
  });
});

describe('the needs-attention sections', () => {
  it('ranks the three sources together, most urgent first', async () => {
    answer(SECTION.sunset, [
      {
        version_row_id: 'v-1',
        version_id: 'v1.4.0',
        published: true,
        project_name: 'Orders Service',
        sunset_at: new Date(Date.now() + 20 * DAY_MS).toISOString(),
      },
    ]);
    answer(SECTION.lint, [
      { version_row_id: 'v-9', version_id: 'v2.4.0', project_name: 'Payments API', error_count: 4 },
    ]);
    answer(SECTION.keys, [KEY_ROW]);

    const home = await getDashboardHomeForSession();
    expect(home.attention.map((item) => item.kind)).toEqual(['key', 'lint', 'sunset']);
    expect(home.attention.map((item) => item.href)).toEqual([
      ATTENTION_HREF.key,
      ATTENTION_HREF.lint,
      ATTENTION_HREF.sunset,
    ]);
  });

  it('reads the stored sunset column, not the metadata document (DBP-1.15)', async () => {
    // V422's generated `sunset_at` covers the three spellings (apiome-db home-dashboard-columns test).
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.sunset));
    expect(entry?.sql).toContain('ORDER BY v.sunset_at ASC');
    expect(entry?.sql).not.toContain('metadata');
  });

  it('asks the lint gate only about revisions the gate can still stop', async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.lint));
    expect(entry?.sql).toContain('v.published = false');
  });

  it('filters on the stored lint count, which is NULL for a malformed report (DBP-1.15)', async () => {
    // V422's generated `lint_error_count` guards the cast (apiome-db home-dashboard-columns test).
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.lint));
    expect(entry?.sql).toContain('v.lint_error_count > 0');
    expect(entry?.sql).not.toContain('quality_report');
  });

  it('asks about enabled keys only, since a disabled key cannot break a pipeline', async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.keys));
    expect(entry?.sql).toContain('ak.enabled = true');
    expect(entry?.sql).toContain('ak.expires_at IS NOT NULL');
  });

  it('asks about workspace keys only, since AGX-3.1 agent keys are not on the API keys page', async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.keys));
    expect(entry?.sql).toContain("ak.kind = 'workspace'");
  });

  it('never reads a removed key (RCU-35)', async () => {
    answer(SECTION.keys, [KEY_ROW]);
    await getDashboardHomeForSession();
    const keyReads = queries.filter((entry) => entry.sql.includes(SECTION.keys));
    expect(keyReads).toHaveLength(2);
    for (const { sql } of keyReads) expect(sql).toContain('ak.deleted_at IS NULL');
  });

  it('reads key names only for the workspaces where the reader holds api_keys:view (RCU-35)', async () => {
    grants.set('globex', { permissions: ['projects:view'] });
    grants.set('initech', { is_admin: true });
    answer(SECTION.keys, [
      KEY_ROW,
      { ...KEY_ROW, tenant_id: 'tenant-2', slug: 'globex' },
      { ...KEY_ROW, tenant_id: 'tenant-3', slug: 'initech' },
      { ...KEY_ROW, tenant_id: 'tenant-4', slug: 'refused-by-rest' },
    ]);
    await getDashboardHomeForSession();

    const [tenants, keys] = queries.filter((entry) => entry.sql.includes(SECTION.keys));
    expect(tenants.sql).not.toContain('ak.name');
    expect(keys.sql).toContain('ak.tenant_id = ANY($3::uuid[])');
    expect(keys.params[2]).toEqual(['tenant-1', 'tenant-3']);
  });

  it.each([
    ['the role lacks the grant', () => grants.set('acme-corp', { permissions: ['projects:view'] })],
    ['apiome-rest refuses', () => grants.clear()],
    ['apiome-rest cannot be reached', () => fetchMock.mockRejectedValueOnce(new Error('ECONNREFUSED'))],
  ])('names no key, and never reads one, when %s (RCU-35)', async (_when, arrange) => {
    arrange();
    answer(SECTION.keys, [KEY_ROW]);
    const home = await getDashboardHomeForSession();
    expect(home.attention).toEqual([]);
    expect(queries.filter((entry) => entry.sql.includes(SECTION.keys))).toHaveLength(1);
  });

  it('still answers, naming no key, when apiome-rest never does (RCU-35)', async () => {
    const deadline = new AbortController();
    jest.spyOn(AbortSignal, 'timeout').mockReturnValue(deadline.signal);
    // Hangs until the request's own signal aborts it, as a real fetch does.
    fetchMock.mockImplementationOnce(
      (_url: string, init?: RequestInit) =>
        new Promise((_resolve, reject) => {
          init?.signal?.addEventListener('abort', () => reject(new Error('TimeoutError')));
          deadline.abort();
        }),
    );
    answer(SECTION.keys, [KEY_ROW]);
    const home = await getDashboardHomeForSession();
    expect(home.attention).toEqual([]);
    expect(queries.filter((entry) => entry.sql.includes(SECTION.keys))).toHaveLength(1);
  });

  it('asks apiome-rest nothing when no key is about to expire', async () => {
    await getDashboardHomeForSession();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('drops a row whose own identifying columns are missing', async () => {
    answer(SECTION.sunset, [
      { version_row_id: 'v-1', version_id: null, project_name: 'X', sunset_at: '2026-08-20' },
      { version_row_id: 'v-2', version_id: 'v1.0.0', project_name: 'X', sunset_at: null },
    ]);
    answer(SECTION.keys, [{ ...KEY_ROW, key_name: null }]);
    answer(SECTION.lint, [
      { version_row_id: 'v-3', version_id: 'v1.0.0', project_name: 'X', error_count: 0 },
    ]);

    const home = await getDashboardHomeForSession();
    expect(home.attention).toEqual([]);
  });
});

/* -------------------------------------------------------------------------
   4. The pulse
   ------------------------------------------------------------------------- */

describe('the publishing pulse section', () => {
  it('returns a full window of buckets even with nothing published', async () => {
    answer(SECTION.pulse, []);
    const home = await getDashboardHomeForSession();
    expect(home.pulse).toHaveLength(PULSE_WEEKS);
    expect(home.pulse.every((week) => week.count === 0)).toBe(true);
  });

  it('counts a publish into this week', async () => {
    answer(SECTION.pulse, [{ week_start: weekStartOf(new Date()), publish_count: 1 }]);
    const home = await getDashboardHomeForSession();
    expect(home.pulse[home.pulse.length - 1].count).toBe(1);
  });

  it('counts in SQL: one row per UTC week, never one per publish (DBP-1.13)', async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.pulse));
    expect(entry?.sql).toContain(
      "to_char(date_trunc('week', v.published_at AT TIME ZONE 'UTC'), 'YYYY-MM-DD') AS week_start",
    );
    expect(entry?.sql).toContain('COUNT(*)::int AS publish_count');
    expect(entry?.sql).toContain('GROUP BY 1');
    expect(entry?.sql).not.toMatch(/SELECT\s+v\.published_at/);
  });

  it('lays the weekly counts onto the window, dropping a week outside it', async () => {
    const thisWeek = weekStartOf(new Date());
    const lastWeek = weekStartOf(new Date(Date.now() - 7 * 86_400_000));
    answer(SECTION.pulse, [
      { week_start: lastWeek, publish_count: 4 },
      { week_start: thisWeek, publish_count: '2' },
      { week_start: '1999-01-04', publish_count: 9 },
      { week_start: null, publish_count: 3 },
    ]);
    const home = await getDashboardHomeForSession();
    expect(home.pulse).toHaveLength(PULSE_WEEKS);
    expect(home.pulse[home.pulse.length - 1]).toEqual({ weekStart: thisWeek, count: 2 });
    expect(home.pulse[home.pulse.length - 2]).toEqual({ weekStart: lastWeek, count: 4 });
    expect(home.pulse.reduce((total, week) => total + week.count, 0)).toBe(6);
  });

  it('bounds the window in SQL as well as in the model', async () => {
    await getDashboardHomeForSession();
    const entry = queries.find((candidate) => candidate.sql.includes(SECTION.pulse));
    expect(entry?.sql).toContain("($2 || ' days')::interval");
    expect(entry?.params[1]).toBe('84');
  });
});

/* -------------------------------------------------------------------------
   5. Failing soft, one section at a time
   ------------------------------------------------------------------------- */

describe('failing soft', () => {
  it('costs a failed section its own panel and nothing else', async () => {
    answer(SECTION.workspace, [{ name: 'Acme Corp' }]);
    answer(SECTION.continueProjects, [projectRow()]);
    answer(SECTION.pulse, [{ week_start: weekStartOf(new Date()), publish_count: 1 }]);
    fail(SECTION.sunset);
    fail(SECTION.lint);
    fail(SECTION.keys);

    const home = await getDashboardHomeForSession();
    expect(home.workspaceName).toBe('Acme Corp');
    expect(home.continueProjects).toHaveLength(1);
    expect(home.pulse[home.pulse.length - 1].count).toBe(1);
    expect(home.attention).toEqual([]);
  });

  it('still lists projects when the pulse query fails', async () => {
    answer(SECTION.continueProjects, [projectRow()]);
    fail(SECTION.pulse);

    const home = await getDashboardHomeForSession();
    expect(home.continueProjects).toHaveLength(1);
    expect(home.pulse).toEqual([]);
  });

  it('still draws the pulse when the projects query fails', async () => {
    fail(SECTION.continueProjects);
    answer(SECTION.pulse, []);

    const home = await getDashboardHomeForSession();
    expect(home.continueProjects).toEqual([]);
    expect(home.pulse).toHaveLength(PULSE_WEEKS);
  });

  it('returns the empty payload, not a rejection, when every section fails', async () => {
    for (const fragment of Object.values(SECTION)) fail(fragment);

    await expect(getDashboardHomeForSession()).resolves.toEqual({
      workspaceName: null,
      continueProjects: [],
      pinnedProjects: [],
      recentlyViewed: [],
      timeSpent: { projects: [], total7: 0, total30: 0 },
      attention: [],
      pulse: [],
    });
  });

  it('logs which section degraded, so an outage is diagnosable', async () => {
    const errors = console.error as jest.Mock;
    fail(SECTION.keys, 'relation "api_keys" does not exist');
    await getDashboardHomeForSession();

    expect(errors).toHaveBeenCalledWith(
      expect.stringContaining('key expiry'),
      expect.any(Error),
    );
  });
});
