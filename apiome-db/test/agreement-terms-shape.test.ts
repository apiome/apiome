/**
 * Structural assertions over the agreement terms rewrite (CAG-1.2, #6976).
 *
 * V481 rewrites live `agreement.terms` from the CAG-1.1 per-type fields to the one shape the terms
 * editor reads and writes (`metric`, `target`, `window`, `breach_consequence`). It must leave the
 * write-once `agreement_version` rows and terms already in the new shape alone. The rewrite itself
 * is exercised against a real database when the migration is applied.
 */

import fs from "node:fs/promises";
import path from "node:path";

import { beforeAll, describe, expect, it } from "vitest";

import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const MIGRATION = "V481__agreement_terms_shape_6976.sql";

let lower = "";

beforeAll(async () => {
  lower = (await fs.readFile(path.join(SCRIPTS_DIR, MIGRATION), "utf8")).toLowerCase();
});

describe("V481 agreement terms shape", () => {
  it("is the migration after V480", async () => {
    const names = await listMigrationFiles(SCRIPTS_DIR);
    const index = names.findIndex((name: string) => name.endsWith(MIGRATION));
    expect(index).toBeGreaterThan(0);
    expect(names[index - 1]).toMatch(/V480__agreements_6975\.sql$/);
  });

  it("sets its own search path", () => {
    expect(lower).toContain("set search_path to apiome, public;");
  });

  it("rewrites only live agreements still holding an old-shape term", () => {
    expect(lower).toContain("update agreement as a");
    expect(lower).toContain("where exists (select 1 from jsonb_array_elements(a.terms) as t(term) where not (t.term ? 'metric'))");
    expect(lower).toContain("when t.term ? 'metric' then t.term");
    expect(lower).not.toMatch(/update\s+(apiome\.)?agreement_version/);
    expect(lower).not.toMatch(/update\s+(apiome\.)?agreement_event/);
  });

  it("maps every CAG-1.1 field to metric and target, and keeps the order", () => {
    for (const field of ["target_percent", "percentile", "threshold_ms", "requests", "'per'", "max_days"]) {
      expect(lower).toContain(field);
    }
    expect(lower).toContain("'requests_per_' ||");
    expect(lower).toContain("'retention_days'");
    expect(lower).toContain("order by t.position");
    expect(lower).toContain("with ordinality");
  });

  it("gives every rewritten term a notification breach consequence", () => {
    expect(lower).toContain("'breach_consequence', jsonb_build_object('type', 'notification')");
  });
});
