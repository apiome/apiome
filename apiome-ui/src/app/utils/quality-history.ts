/**
 * Quality history, read from the server — QOT-1.1 (#7923).
 *
 * apiome-rest records a snapshot every time a version is scored (import, edit, publish,
 * repository import, and later scheduled and CI runs), so everyone in a workspace reads the same
 * history. This module is the browser's side of it:
 *
 * - {@link fetchWorkspaceQualityHistory} / {@link fetchProjectQualityHistory} read it through the
 *   `/api/quality-history` proxy, a bounded number of keyset pages;
 * - {@link captureImportQualitySnapshot} asks the server to score a version when an import
 *   finishes (the server's engine scores it, never the browser);
 * - the pure helpers below turn a history into chart points and the portfolio series.
 *
 * It replaces the per-browser `localStorage` history (#246), which made two people see two
 * different trends for the same API.
 */

/** A letter grade. */
export type QualityLetterGrade = 'A' | 'B' | 'C' | 'D' | 'F';

/** Which tab of the scores dialog to open on. */
export type ProjectQualityReportSection = 'trend' | 'quality' | 'lint';

/** What scored a version. */
export type QualitySnapshotSource =
  | 'import'
  | 'edit'
  | 'publish'
  | 'scheduled'
  | 'ci'
  | 'repository'
  | 'backfill';

/** One axis (category) score of a snapshot. */
export interface QualityAxisScore {
  /** The category id, e.g. `naming`. */
  id: string;
  /** The category as a reader sees it, e.g. `Naming`. */
  label: string;
  /** The 0–100 score. */
  percent: number;
}

/** How much a scored run checked (the server's `coverage`). */
export interface QualityCoverage {
  rules: { applicable: number; ran: number; skipped: number; errored: number };
  objects: Record<string, { total: number; examined: number; share: number | null }> | null;
  errored_rules?: string[];
  complete: boolean;
}

/**
 * One recorded score, as the charts and cards use it.
 *
 * `recordedAt`, `overall` and `grade` are what every view draws; the rest is the server's record
 * of the snapshot and is absent only in hand-built test values.
 */
export interface ProjectQualitySnapshot {
  recordedAt: string;
  overall: number;
  grade: QualityLetterGrade;
  id?: string;
  projectId?: string;
  versionId?: string;
  versionLabel?: string | null;
  source?: QualitySnapshotSource;
  /** Per-axis scores. */
  categories?: QualityAxisScore[];
  /** Finding counts by severity. */
  severityCounts?: Record<string, number>;
  /** Finding counts by rule id. */
  ruleCounts?: Record<string, number>;
  /** How much was checked; `null` when not recorded (backfilled scores). */
  coverage?: QualityCoverage | null;
  /** True when a rule errored: the score is not a complete one. */
  incomplete?: boolean;
  /** False for backfilled scores, whose style-guide and policy versions were not recorded. */
  rulesVersionsKnown?: boolean;
}

/** One snapshot as apiome-rest returns it. */
export interface ServerQualitySnapshot {
  id: string;
  project_id: string;
  version_id: string;
  version_label?: string | null;
  taken_at: string;
  source: string;
  score: number;
  grade: string;
  axis_scores?: Record<string, number>;
  severity_counts?: Record<string, number>;
  rule_counts?: Record<string, number>;
  coverage?: QualityCoverage | null;
  incomplete?: boolean;
  rules_versions_known?: boolean;
}

/** One page of snapshots as apiome-rest returns it. */
interface ServerQualitySnapshotPage {
  items: ServerQualitySnapshot[];
  has_more: boolean;
  next_cursor: string | null;
}

/** The note the trend chart carries in place of the old "recorded in this browser". */
export const QUALITY_HISTORY_NOTE =
  "Scores are shown as recorded. A change to your style guide can move the line even when the API didn't change.";

/** Page size of each history read (the server's maximum). */
export const QUALITY_HISTORY_PAGE_SIZE = 200;

/** Most pages one history read follows, so a long history stays a bounded read. */
export const QUALITY_HISTORY_MAX_PAGES = 5;

const GRADES: readonly QualityLetterGrade[] = ['A', 'B', 'C', 'D', 'F'];

/** Clamp a score to a whole number in 0–100 (non-numbers read as 0). */
function clampOverall(n: number): number {
  const safeValue = Number.isFinite(n) ? n : 0;
  return Math.max(0, Math.min(100, Math.round(safeValue)));
}

/** A category id as a label: `documentation` → `Documentation`. */
function axisLabel(id: string): string {
  return id ? id.charAt(0).toUpperCase() + id.slice(1).replace(/[-_]/g, ' ') : id;
}

/**
 * The view shape of a server snapshot.
 *
 * @param row One snapshot from apiome-rest.
 * @returns The snapshot as the charts and cards use it.
 */
export function toProjectQualitySnapshot(row: ServerQualitySnapshot): ProjectQualitySnapshot {
  const overall = clampOverall(Number(row.score));
  const grade = GRADES.includes(row.grade as QualityLetterGrade)
    ? (row.grade as QualityLetterGrade)
    : letterGrade(overall);
  return {
    id: row.id,
    projectId: row.project_id,
    versionId: row.version_id,
    versionLabel: row.version_label ?? null,
    recordedAt: row.taken_at,
    overall,
    grade,
    source: row.source as QualitySnapshotSource,
    categories: Object.entries(row.axis_scores ?? {})
      .filter(([, score]) => typeof score === 'number')
      .map(([id, score]) => ({ id, label: axisLabel(id), percent: clampOverall(score) }))
      .sort((a, b) => a.id.localeCompare(b.id)),
    severityCounts: { ...(row.severity_counts ?? {}) },
    ruleCounts: { ...(row.rule_counts ?? {}) },
    coverage: row.coverage ?? null,
    incomplete: Boolean(row.incomplete),
    rulesVersionsKnown: row.rules_versions_known !== false,
  };
}

/** The letter grade of a 0–100 score (the server's boundaries). */
function letterGrade(score: number): QualityLetterGrade {
  if (score >= 90) return 'A';
  if (score >= 80) return 'B';
  if (score >= 70) return 'C';
  if (score >= 60) return 'D';
  return 'F';
}

/** The `/api/quality-history` proxy's reply. */
interface ProxyReply<T> {
  success: boolean;
  data?: T;
  error?: string;
}

/**
 * Follow a history list's pages, newest first, up to {@link QUALITY_HISTORY_MAX_PAGES}.
 *
 * @param path The proxy path, `/api/quality-history` or `/api/quality-history/projects/{p}`.
 * @param fetcher `fetch`, replaceable in tests.
 * @returns The snapshots read, newest first.
 * @throws Error when the server refuses the read.
 */
async function readPages(path: string, fetcher: typeof fetch): Promise<ServerQualitySnapshot[]> {
  const rows: ServerQualitySnapshot[] = [];
  let cursor: string | null = null;
  for (let page = 0; page < QUALITY_HISTORY_MAX_PAGES; page += 1) {
    const query = new URLSearchParams({ limit: String(QUALITY_HISTORY_PAGE_SIZE) });
    if (cursor) query.set('cursor', cursor);
    const response = await fetcher(`${path}?${query.toString()}`, { credentials: 'include', cache: 'no-store' });
    const body = (await response.json()) as ProxyReply<ServerQualitySnapshotPage>;
    if (!response.ok || !body.success || !body.data) {
      throw new Error(body.error || `Quality history read failed (${response.status})`);
    }
    rows.push(...body.data.items);
    if (!body.data.has_more || !body.data.next_cursor) break;
    cursor = body.data.next_cursor;
  }
  return rows;
}

/**
 * Group newest-first snapshots by project, each list oldest first (the order the charts draw).
 *
 * @param rows Server snapshots, newest first.
 * @returns Project id → its snapshots, oldest first.
 */
export function groupHistoryByProject(rows: readonly ServerQualitySnapshot[]): Record<string, ProjectQualitySnapshot[]> {
  const out: Record<string, ProjectQualitySnapshot[]> = {};
  for (let index = rows.length - 1; index >= 0; index -= 1) {
    const snapshot = toProjectQualitySnapshot(rows[index]);
    const key = rows[index].project_id;
    (out[key] ??= []).push(snapshot);
  }
  return out;
}

/**
 * The workspace's quality history, grouped by project.
 *
 * @param fetcher `fetch`, replaceable in tests.
 * @returns Project id → its snapshots, oldest first.
 */
export async function fetchWorkspaceQualityHistory(
  fetcher: typeof fetch = fetch
): Promise<Record<string, ProjectQualitySnapshot[]>> {
  return groupHistoryByProject(await readPages('/api/quality-history', fetcher));
}

/**
 * One project's quality history.
 *
 * @param projectId The project id (or slug).
 * @param fetcher `fetch`, replaceable in tests.
 * @returns Its snapshots, oldest first.
 */
export async function fetchProjectQualityHistory(
  projectId: string,
  fetcher: typeof fetch = fetch
): Promise<ProjectQualitySnapshot[]> {
  if (!projectId) return [];
  const rows = await readPages(`/api/quality-history/projects/${encodeURIComponent(projectId)}`, fetcher);
  return rows.reverse().map(toProjectQualitySnapshot);
}

/**
 * Ask the server to score a just-imported version and record the snapshot.
 *
 * @param projectId The project the import wrote.
 * @param versionId The version it wrote (id or label).
 * @param source `import`, or `repository` for a repository file import.
 * @param fetcher `fetch`, replaceable in tests.
 * @returns The recorded snapshot, or `null` when the server could not score it or is still scoring
 *   it (`202`: a worker records the snapshot when it finishes).
 */
export async function captureImportQualitySnapshot(
  projectId: string,
  versionId: string,
  source: 'import' | 'repository' = 'import',
  fetcher: typeof fetch = fetch
): Promise<ProjectQualitySnapshot | null> {
  if (!projectId || !versionId) return null;
  const response = await fetcher(
    `/api/quality-history/projects/${encodeURIComponent(projectId)}/versions/${encodeURIComponent(versionId)}/snapshots`,
    {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source }),
    }
  );
  if (response.status === 202) return null;
  const body = (await response.json()) as ProxyReply<ServerQualitySnapshot>;
  if (!response.ok || !body.success || !body.data) return null;
  return toProjectQualitySnapshot(body.data);
}

/** The newest snapshot of a history (oldest first), or `null`. */
export function latestSnapshot(history: readonly ProjectQualitySnapshot[]): ProjectQualitySnapshot | null {
  return history.length > 0 ? history[history.length - 1] : null;
}

/** Whether a snapshot carries per-axis scores. */
export function snapshotHasQualityReport(snapshot: ProjectQualitySnapshot | null | undefined): boolean {
  return Boolean(snapshot?.categories && snapshot.categories.length > 0);
}

/** Whether a snapshot carries finding counts. */
export function snapshotHasLintReport(snapshot: ProjectQualitySnapshot | null | undefined): boolean {
  return Boolean(snapshot?.severityCounts && Object.keys(snapshot.severityCounts).length > 0);
}

export interface SparklinePoint {
  x: number;
  y: number;
  overall: number;
}

/**
 * Normalized SVG coordinates (0–100 viewBox) for a polyline / area under the curve.
 *
 * @param overallValues Scores, oldest first.
 * @returns One point per score (two for a single score, so it draws as a flat line).
 */
export function buildQualityTrendPoints(overallValues: number[]): SparklinePoint[] {
  const vals = overallValues.map((v) => clampOverall(v));
  if (vals.length === 0) return [];
  if (vals.length === 1) {
    const y = 100 - vals[0];
    return [
      { x: 0, y, overall: vals[0] },
      { x: 100, y, overall: vals[0] },
    ];
  }
  const n = vals.length;
  return vals.map((overall, i) => ({
    x: (i / (n - 1)) * 100,
    y: 100 - overall,
    overall,
  }));
}

/** One point per snapshot across the portfolio (running average of latest score per project). */
export interface PortfolioQualityPoint {
  recordedAt: string;
  avgOverall: number;
}

/**
 * Merges per-project snapshot timelines chronologically. After each event, `avgOverall` is the
 * mean of each project's latest known score among projects that have at least one snapshot so far.
 *
 * @param historiesByProjectId Project id → its snapshots.
 * @returns The portfolio series, oldest first.
 */
export function buildPortfolioQualitySeries(
  historiesByProjectId: Record<string, readonly ProjectQualitySnapshot[]>
): PortfolioQualityPoint[] {
  type Ev = { at: number; projectId: string; overall: number };
  const events: Ev[] = [];
  for (const [projectId, snaps] of Object.entries(historiesByProjectId)) {
    for (const s of snaps) {
      const at = new Date(s.recordedAt).getTime();
      if (!Number.isFinite(at)) continue;
      events.push({ at, projectId, overall: clampOverall(s.overall) });
    }
  }
  events.sort((a, b) => a.at - b.at);
  const latest = new Map<string, number>();
  const out: PortfolioQualityPoint[] = [];
  for (const e of events) {
    latest.set(e.projectId, e.overall);
    let sum = 0;
    for (const v of latest.values()) sum += v;
    const avgOverall = Math.round(sum / latest.size);
    out.push({ recordedAt: new Date(e.at).toISOString(), avgOverall });
  }
  return out;
}
