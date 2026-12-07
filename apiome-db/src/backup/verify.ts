/**
 * Drill verification: compare what a restore produced against what the backup's manifest recorded
 * when the backup was taken (RDB-3 / #7772).
 *
 * A drill used to count the rows it had just inserted and call that verification. Every check here
 * compares two independent sources instead: the manifest written at backup time, and the restored
 * data read back afterwards. The functions are pure so the comparison rules are tested without a
 * database.
 */

import { sha256, type SchemaHistorySummary, type TableCounts } from "./manifest.js";

/** One line of a drill's verification report. */
export type VerificationCheck = {
  /** What was compared, e.g. `table counts`, `table apiome.projects`, `schema history`. */
  name: string;
  /** What the manifest recorded at backup time. */
  expected: string | number;
  /** What the restore produced. */
  actual: string | number;
  /** True when `actual` agrees with `expected`. */
  ok: boolean;
};

/** One `flyway_schema_history` row, narrowed to the fields the summary digests. */
export type SchemaHistoryRow = {
  installedRank: number;
  version: string | null;
  checksum: number | null;
  success: boolean;
};

/**
 * Summarize migration history rows (in any order) into the manifest's `SchemaHistorySummary`.
 *
 * @param rows - every row of `flyway_schema_history`.
 * @returns the row count, the newest successful versioned migration, and a digest over all rows.
 */
export function summarizeSchemaHistory(rows: SchemaHistoryRow[]): SchemaHistorySummary {
  const ordered = [...rows].sort((a, b) => a.installedRank - b.installedRank);
  let latestVersion: string | null = null;
  for (const row of ordered) {
    if (row.success && row.version !== null) latestVersion = row.version;
  }
  const canonical = ordered
    .map(
      (r) =>
        `${r.installedRank}|${r.version ?? ""}|${r.checksum === null ? "" : r.checksum}|${r.success ? 1 : 0}\n`,
    )
    .join("");
  return { rows: ordered.length, latestVersion, digest: sha256(Buffer.from(canonical, "utf8")) };
}

/** Sum of every count in a `TableCounts` map. */
export function totalRows(counts: TableCounts): number {
  return Object.values(counts).reduce((sum, n) => sum + n, 0);
}

/**
 * Compare restored row counts against the manifest's.
 *
 * Returns one summary check (`table counts`) followed by one check per table whose count differs,
 * including tables missing from the restore and tables the manifest never recorded. A manifest with
 * no counts at all fails: there is nothing to verify against, and a drill that cannot verify must
 * not pass.
 *
 * @param expected - `manifest.tableCounts`.
 * @param actual - counts read from the restored data.
 */
export function compareTableCounts(expected: TableCounts, actual: TableCounts): VerificationCheck[] {
  const expectedTables = Object.keys(expected);
  if (expectedTables.length === 0) {
    return [
      {
        name: "table counts",
        expected: "recorded in the manifest",
        actual: "none recorded; take a new backup",
        ok: false,
      },
    ];
  }
  const mismatches: VerificationCheck[] = [];
  const tables = [...new Set([...expectedTables, ...Object.keys(actual)])].sort();
  for (const table of tables) {
    const want = expected[table];
    const got = actual[table];
    if (want === got) continue;
    mismatches.push({
      name: `table ${table}`,
      expected: want === undefined ? "absent" : want,
      actual: got === undefined ? "missing" : got,
      ok: false,
    });
  }
  const summary: VerificationCheck = {
    name: "table counts",
    expected: `${expectedTables.length} tables, ${totalRows(expected)} rows`,
    actual: `${tables.length - mismatches.length} of ${tables.length} tables match, ${totalRows(actual)} rows`,
    ok: mismatches.length === 0,
  };
  return [summary, ...mismatches];
}

/**
 * Compare the restored migration history against the manifest's.
 *
 * @param expected - `manifest.schemaHistory` (null when the backup did not record it: fails).
 * @param actual - the summary read from the restored database.
 */
export function compareSchemaHistory(
  expected: SchemaHistorySummary | null,
  actual: SchemaHistorySummary,
): VerificationCheck {
  const describe = (h: SchemaHistorySummary) =>
    `${h.rows} rows, latest ${h.latestVersion ?? "none"}`;
  if (expected === null) {
    return {
      name: "schema history",
      expected: "recorded in the manifest",
      actual: `none recorded (restored ${describe(actual)}); take a new backup`,
      ok: false,
    };
  }
  return {
    name: "schema history",
    expected: describe(expected),
    actual: describe(actual),
    ok: expected.digest === actual.digest,
  };
}
