/**
 * Quality history read from the server — QOT-1.1 (#7923).
 *
 * The browser no longer keeps a history of its own: it reads the one apiome-rest records each
 * time an API is scored, and asks the server to score an import. These tests pin the client
 * module (mapping, grouping, paging, capture), the proxy's path map, and that the old browser
 * store and its storage key are gone.
 */

import fs from 'node:fs';
import path from 'node:path';

import { describe, expect, it, jest } from '@jest/globals';

import { forwardedQuery, qualityHistoryRestPath } from '@lib/quality-history-proxy';
import {
  buildPortfolioQualitySeries,
  buildQualityTrendPoints,
  captureImportQualitySnapshot,
  fetchProjectQualityHistory,
  fetchWorkspaceQualityHistory,
  groupHistoryByProject,
  latestSnapshot,
  QUALITY_HISTORY_MAX_PAGES,
  QUALITY_HISTORY_NOTE,
  snapshotHasLintReport,
  snapshotHasQualityReport,
  toProjectQualitySnapshot,
  type ServerQualitySnapshot,
} from '@/app/utils/quality-history';

/** A server snapshot. */
function row(overrides: Partial<ServerQualitySnapshot> = {}): ServerQualitySnapshot {
  return {
    id: 's1',
    project_id: 'p1',
    version_id: 'v1',
    version_label: '1.0.0',
    taken_at: '2026-12-20T12:00:00+00:00',
    source: 'import',
    score: 82,
    grade: 'B',
    axis_scores: { naming: 90, documentation: 70 },
    severity_counts: { warning: 2 },
    rule_counts: { 'naming.property-name': 2 },
    coverage: { rules: { applicable: 10, ran: 9, skipped: 1, errored: 1 }, objects: null, complete: false },
    incomplete: true,
    rules_versions_known: true,
    ...overrides,
  };
}

/** A `fetch` answering each call with the next reply. */
function fetchReplying(...replies: Array<{ ok?: boolean; status?: number; body: unknown }>) {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const fetcher = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({ url: String(input), init });
    const reply = replies.shift() ?? { body: { success: false } };
    return {
      ok: reply.ok ?? true,
      status: reply.status ?? 200,
      json: async () => reply.body,
    } as Response;
  }) as unknown as typeof fetch;
  return { fetcher, calls };
}

describe('the server snapshot as the views use it', () => {
  it('maps score, grade, axes, counts, coverage and flags', () => {
    const snap = toProjectQualitySnapshot(row());
    expect(snap).toMatchObject({
      id: 's1',
      projectId: 'p1',
      versionId: 'v1',
      versionLabel: '1.0.0',
      recordedAt: '2026-12-20T12:00:00+00:00',
      overall: 82,
      grade: 'B',
      source: 'import',
      severityCounts: { warning: 2 },
      ruleCounts: { 'naming.property-name': 2 },
      incomplete: true,
      rulesVersionsKnown: true,
    });
    expect(snap.categories).toEqual([
      { id: 'documentation', label: 'Documentation', percent: 70 },
      { id: 'naming', label: 'Naming', percent: 90 },
    ]);
    expect(snap.coverage?.rules.errored).toBe(1);
    expect(snapshotHasQualityReport(snap)).toBe(true);
    expect(snapshotHasLintReport(snap)).toBe(true);
  });

  it('clamps the score, derives a missing grade and reads a backfilled snapshot', () => {
    const snap = toProjectQualitySnapshot(
      row({ score: 140, grade: 'Z', axis_scores: {}, severity_counts: {}, coverage: null, rules_versions_known: false })
    );
    expect([snap.overall, snap.grade]).toEqual([100, 'A']);
    expect(snap.coverage).toBeNull();
    expect(snap.rulesVersionsKnown).toBe(false);
    expect(snapshotHasQualityReport(snap)).toBe(false);
    expect(snapshotHasLintReport(snap)).toBe(false);
  });

  it('groups a newest-first page by project, each oldest first', () => {
    const grouped = groupHistoryByProject([
      row({ id: 'c', taken_at: '2026-12-03T00:00:00Z', score: 90 }),
      row({ id: 'x', project_id: 'p2', taken_at: '2026-12-02T00:00:00Z', score: 50 }),
      row({ id: 'a', taken_at: '2026-12-01T00:00:00Z', score: 70 }),
    ]);
    expect(grouped.p1.map((s) => s.id)).toEqual(['a', 'c']);
    expect(grouped.p2.map((s) => s.overall)).toEqual([50]);
    expect(latestSnapshot(grouped.p1)?.overall).toBe(90);
    expect(latestSnapshot([])).toBeNull();
  });
});

describe('reading the history', () => {
  it('reads the workspace through the proxy, following the cursor', async () => {
    const { fetcher, calls } = fetchReplying(
      { body: { success: true, data: { items: [row({ id: 'b' })], has_more: true, next_cursor: 'cur-1' } } },
      { body: { success: true, data: { items: [row({ id: 'a' })], has_more: false, next_cursor: null } } }
    );
    const history = await fetchWorkspaceQualityHistory(fetcher);
    expect(calls.map((c) => c.url)).toEqual([
      '/api/quality-history?limit=200',
      '/api/quality-history?limit=200&cursor=cur-1',
    ]);
    expect(history.p1.map((s) => s.id)).toEqual(['a', 'b']);
  });

  it('stops after a bounded number of pages', async () => {
    const page = { body: { success: true, data: { items: [row()], has_more: true, next_cursor: 'more' } } };
    const { fetcher, calls } = fetchReplying(...Array.from({ length: QUALITY_HISTORY_MAX_PAGES + 3 }, () => page));
    await fetchWorkspaceQualityHistory(fetcher);
    expect(calls).toHaveLength(QUALITY_HISTORY_MAX_PAGES);
  });

  it('reads one project, oldest first, and throws on a refusal', async () => {
    const { fetcher, calls } = fetchReplying({
      body: {
        success: true,
        data: { items: [row({ id: 'new' }), row({ id: 'old' })], has_more: false, next_cursor: null },
      },
    });
    const history = await fetchProjectQualityHistory('pets api', fetcher);
    expect(calls[0].url).toBe('/api/quality-history/projects/pets%20api?limit=200');
    expect(history.map((s) => s.id)).toEqual(['old', 'new']);

    const refused = fetchReplying({ ok: false, status: 403, body: { success: false, error: 'Forbidden' } });
    await expect(fetchProjectQualityHistory('p1', refused.fetcher)).rejects.toThrow('Forbidden');
    expect(await fetchProjectQualityHistory('', refused.fetcher)).toEqual([]);
  });
});

describe('scoring an import on the server', () => {
  it('posts the version and source, and returns the recorded snapshot', async () => {
    const { fetcher, calls } = fetchReplying({ body: { success: true, data: row({ source: 'repository' }) } });
    const snap = await captureImportQualitySnapshot('p1', 'v1', 'repository', fetcher);
    expect(calls[0].url).toBe('/api/quality-history/projects/p1/versions/v1/snapshots');
    expect(calls[0].init?.method).toBe('POST');
    expect(JSON.parse(String(calls[0].init?.body))).toEqual({ source: 'repository' });
    expect(snap?.source).toBe('repository');
  });

  it('returns null when the server could not score it or nothing names the version', async () => {
    const { fetcher } = fetchReplying({ ok: false, status: 422, body: { success: false, error: 'no' } });
    expect(await captureImportQualitySnapshot('p1', 'v1', 'import', fetcher)).toBeNull();
    expect(await captureImportQualitySnapshot('p1', '', 'import', fetcher)).toBeNull();
  });

  it('returns null while a worker is still scoring it', async () => {
    const { fetcher } = fetchReplying({ status: 202, body: { success: true, data: { job_id: 'j1', state: 'queued' } } });
    expect(await captureImportQualitySnapshot('p1', 'v1', 'import', fetcher)).toBeNull();
  });
});

describe('the chart helpers', () => {
  it('maps a single value to a flat line and several across x', () => {
    expect(buildQualityTrendPoints([72]).map((p) => p.y)).toEqual([28, 28]);
    const pts = buildQualityTrendPoints([0, 50, 100]);
    expect([pts[0].x, pts[2].x, pts[2].y]).toEqual([0, 100, 0]);
  });

  it('tracks running averages across projects in timestamp order', () => {
    const series = buildPortfolioQualitySeries({
      p1: [
        { recordedAt: '2025-01-01T00:00:00.000Z', overall: 80, grade: 'B' },
        { recordedAt: '2025-01-03T00:00:00.000Z', overall: 90, grade: 'A' },
      ],
      p2: [{ recordedAt: '2025-01-02T00:00:00.000Z', overall: 60, grade: 'C' }],
    });
    expect(series.map((p) => p.avgOverall)).toEqual([80, 70, 75]);
  });

  it('carries the note the ticket asks for', () => {
    expect(QUALITY_HISTORY_NOTE).toBe(
      "Scores are shown as recorded. A change to your style guide can move the line even when the API didn't change."
    );
  });
});

describe('the proxy path map', () => {
  const search = new URLSearchParams('limit=50&cursor=abc&since=2026-12-01&evil=1');

  it('maps the reads and keeps only the history parameters', () => {
    expect(forwardedQuery(search)).toBe('?limit=50&cursor=abc&since=2026-12-01');
    expect(qualityHistoryRestPath('GET', [], 'acme', search)).toBe(
      '/tenants/acme/quality/history?limit=50&cursor=abc&since=2026-12-01'
    );
    expect(qualityHistoryRestPath('GET', ['as-of'], 'acme', new URLSearchParams('at=2026-12-01'))).toBe(
      '/tenants/acme/quality/as-of?at=2026-12-01'
    );
    expect(qualityHistoryRestPath('GET', ['projects', 'pets api'], 'acme', new URLSearchParams())).toBe(
      '/tenants/acme/projects/pets%20api/quality/history'
    );
  });

  it('maps the capture and refuses anything else', () => {
    expect(qualityHistoryRestPath('POST', ['projects', 'p1', 'versions', 'v1', 'snapshots'], 'acme', search)).toBe(
      '/tenants/acme/projects/p1/versions/v1/quality/snapshots'
    );
    expect(qualityHistoryRestPath('GET', ['projects'], 'acme', search)).toBeNull();
    expect(qualityHistoryRestPath('GET', ['other'], 'acme', search)).toBeNull();
    expect(qualityHistoryRestPath('POST', [], 'acme', search)).toBeNull();
    expect(qualityHistoryRestPath('POST', ['projects', 'p1', 'versions', 'v1'], 'acme', search)).toBeNull();
  });
});

describe('the browser-side history is gone', () => {
  it('leaves no browser store module and no storage key in the app', () => {
    const root = path.resolve(__dirname, '../../src');
    expect(fs.existsSync(path.join(root, 'app/utils/project-quality-score-history.ts'))).toBe(false);
    const hits: string[] = [];
    const walk = (dir: string) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) walk(full);
        else if (/\.(ts|tsx)$/.test(entry.name) && fs.readFileSync(full, 'utf8').includes('project-quality-history:v1')) {
          hits.push(full);
        }
      }
    };
    walk(root);
    expect(hits).toEqual([]);
  });
});
