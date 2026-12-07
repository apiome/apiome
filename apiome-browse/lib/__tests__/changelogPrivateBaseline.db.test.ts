/**
 * RCB-1 (#7580): a public version's stored changelog must not reveal a private baseline, run
 * against a real PostgreSQL. Set `BROWSE_TEST_DATABASE_URL` to a migrated scratch database
 * (`node apiome-db/dist/cli.js migrate --database-url …`); without it the suite is skipped.
 *
 * Seeds, inside one transaction that is rolled back: private v1 (published) → public v2, whose
 * changelog diffs against v1 and names an internal operation v1 had. Every public read must show
 * v2 as pending, with nothing of v1 — its label, its entries or their snapshots.
 */

import { Client } from 'pg';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';

const DATABASE_URL = process.env.BROWSE_TEST_DATABASE_URL;

const { holder } = vi.hoisted(() => ({ holder: { client: null as Client | null } }));

vi.mock('../db/db', () => ({
  default: { query: (text: string, values?: unknown[]) => holder.client!.query(text, values) },
}));

import { getChangelogPage, getChangelogPair, getFeedRows, getPublicVersionChangelog } from '../db/changelogs';
import { getPublicVersionPage } from '../db/versions';

/** A string only the private baseline's changelog carries. */
const SECRET = 'internal-admin-purge';

describe.skipIf(!DATABASE_URL)('changelogs of a public version with a private baseline (real PG)', () => {
  const ids: Record<string, string> = {};
  const slug = `rcb1-${Date.now()}`;

  beforeAll(async () => {
    const client = new Client({ connectionString: DATABASE_URL });
    await client.connect();
    holder.client = client;
    await client.query('BEGIN');
    const one = async (sql: string, values: unknown[]) => (await client.query(sql, values)).rows[0].id as string;
    ids.user = await one(
      `INSERT INTO apiome.users (name, email, password) VALUES ('RCB', $1, 'x') RETURNING id`,
      [`${slug}@example.test`]
    );
    ids.tenant = await one(`INSERT INTO apiome.tenants (name, slug) VALUES ('RCB', $1) RETURNING id`, [slug]);
    ids.project = await one(
      `INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, 'Payments', 'payments') RETURNING id`,
      [ids.tenant, ids.user]
    );
    const version = (label: string, visibility: string, at: string, parent: string | null) =>
      one(
        `INSERT INTO apiome.versions (project_id, creator_id, version_id, visibility, published, published_at,
                                      created_at, parent_version_id)
         VALUES ($1, $2, $3, $4::apiome.visibility_type, true, $5::timestamptz, $5::timestamptz, $6) RETURNING id`,
        [ids.project, ids.user, label, visibility, at, parent]
      );
    ids.v0 = await version('0.9.0-public', 'public', '2026-01-01T00:00:00Z', null);
    ids.v1 = await version('1.0.0-internal', 'private', '2026-02-01T00:00:00Z', ids.v0);
    ids.v2 = await version('2.0.0', 'public', '2026-03-01T00:00:00Z', ids.v1);
    const entry = {
      severity: 'breaking',
      summary: `Removed ${SECRET}`,
      pointer: `/paths/~1${SECRET}`,
      pathGroup: `/${SECRET}`,
      before: { operationId: SECRET },
      after: null,
    };
    await client.query(
      `INSERT INTO apiome.version_changelogs
         (tenant_id, project_id, published_revision_id, baseline_revision_id, changelog_json, max_severity, status)
       VALUES ($1, $2, $3, $4, $5::jsonb, 'breaking', 'ready')`,
      [
        ids.tenant,
        ids.project,
        ids.v2,
        ids.v1,
        JSON.stringify({ fromVersion: '1.0.0-internal', toVersion: '2.0.0', counts: { total: 1 }, entries: [entry] }),
      ]
    );
  });

  afterAll(async () => {
    if (!holder.client) return;
    await holder.client.query('ROLLBACK');
    await holder.client.end();
  });

  /** Assert that nothing of the private baseline is in `value`. */
  function expectNoBaseline(value: unknown): void {
    const text = JSON.stringify(value);
    expect(text).not.toContain(SECRET);
    expect(text).not.toContain('1.0.0-internal');
  }

  it('changes.json reads v2 as pending, with no v1 content', async () => {
    const row = await getPublicVersionChangelog(slug, 'payments', '2.0.0');
    expect(row).toMatchObject({ versionLabel: '2.0.0', status: null, changelog: null, baselineVersionLabel: null });
    expectNoBaseline(row);
  });

  it('the version page, the changelog page and the feed show no v1 content', async () => {
    expectNoBaseline(await getPublicVersionPage(slug, 'payments', '2.0.0', true));
    const page = await getChangelogPage(ids.project);
    expect(page.rows.map((r) => r.versionLabel)).toEqual(['2.0.0', '0.9.0-public']);
    expect(page.pathGroups).toEqual([]);
    expectNoBaseline(page);
    expectNoBaseline(await getFeedRows(ids.project));
  });

  it('compare does not answer for a private base label', async () => {
    expect(await getChangelogPair(ids.project, '1.0.0-internal', '2.0.0')).toBeNull();
  });

  it('shows the changelog once its baseline is public, without the before / after snapshots', async () => {
    await holder.client!.query(`UPDATE apiome.versions SET visibility = 'public' WHERE id = $1`, [ids.v1]);
    const row = await getPublicVersionChangelog(slug, 'payments', '2.0.0');
    expect(row).toMatchObject({ status: 'ready', baselineVersionLabel: '1.0.0-internal' });
    expect(row?.changelog?.entries).toHaveLength(1);
    expect(row?.changelog?.entries[0]).not.toHaveProperty('before');
    expect(row?.changelog?.entries[0]).not.toHaveProperty('after');
    const page = await getPublicVersionPage(slug, 'payments', '2.0.0', true);
    expect(JSON.stringify(page)).not.toContain('"before"');
    await holder.client!.query(`UPDATE apiome.versions SET visibility = 'private' WHERE id = $1`, [ids.v1]);
  });
});
