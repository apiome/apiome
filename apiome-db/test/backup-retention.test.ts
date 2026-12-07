import { describe, expect, it } from "vitest";

import {
  DEFAULT_RETENTION,
  describeRetention,
  hasGuards,
  parseCount,
  retentionGroup,
  selectExpired,
  type Retainable,
} from "../src/backup/retention.js";
import { CliError } from "../src/errors.js";

const now = new Date("2026-06-23T00:00:00.000Z");

/** Build a backup id `d<n>` created `n` days before `now`. */
function dayOld(n: number): Retainable {
  return { id: `d${n}`, createdAt: new Date(now.getTime() - n * 86400_000).toISOString() };
}

describe("selectExpired", () => {
  it("prunes nothing when no guards are set", () => {
    expect(selectExpired([dayOld(100)], {}, now)).toEqual([]);
  });

  it("prunes by age beyond keepDays", () => {
    const backups = [dayOld(1), dayOld(10), dayOld(40), dayOld(90)];
    const expired = selectExpired(backups, { keepDays: 30 }, now).map((b) => b.id);
    expect(expired.sort()).toEqual(["d40", "d90"]);
  });

  it("never prunes the keepLast most-recent copies even when aged out", () => {
    const backups = [dayOld(40), dayOld(50), dayOld(60)]; // all older than 30d
    const expired = selectExpired(backups, { keepDays: 30, keepLast: 2 }, now).map((b) => b.id);
    expect(expired).toEqual(["d60"]); // d40 + d50 protected by keepLast=2
  });

  it("with only keepLast set, prunes nothing (count guard alone never deletes)", () => {
    const backups = [dayOld(1), dayOld(2), dayOld(3)];
    expect(selectExpired(backups, { keepLast: 1 }, now)).toEqual([]);
  });

  it("keeps a sole aged backup when keepLast protects it", () => {
    expect(selectExpired([dayOld(365)], { keepDays: 30, keepLast: 7 }, now)).toEqual([]);
  });

  it("never prunes entries with an unparseable timestamp", () => {
    const backups: Retainable[] = [{ id: "bad", createdAt: "not-a-date" }, dayOld(90)];
    const expired = selectExpired(backups, { keepDays: 30, keepLast: 0 }, now).map((b) => b.id);
    expect(expired).toEqual(["d90"]);
  });
});

describe("parseCount", () => {
  it("parses non-negative integers", () => {
    expect(parseCount("0", "--keep-last")).toBe(0);
    expect(parseCount("7", "--keep-last")).toBe(7);
    expect(parseCount(undefined, "--keep-last")).toBeUndefined();
  });
  it("rejects negatives and non-integers", () => {
    expect(() => parseCount("-1", "--keep-days")).toThrow(CliError);
    expect(() => parseCount("3.5", "--keep-days")).toThrow(CliError);
    expect(() => parseCount("x", "--keep-days")).toThrow(CliError);
  });
});

describe("describeRetention", () => {
  it("renders both guards and the forever default", () => {
    expect(describeRetention(DEFAULT_RETENTION)).toBe("keep 30d · keep last 7");
    expect(describeRetention({})).toBe("retain forever");
  });
});

// ───────────────────────── per kind and scope (#7773) ─────────────────────────

/** A backup of `kind` (and scope) created `hours` before `now`. */
function backup(id: string, hours: number, kind: string, tenant?: string, project?: string): Retainable {
  return {
    id,
    createdAt: new Date(now.getTime() - hours * 3600_000).toISOString(),
    kind,
    tenant: tenant ?? null,
    project: project ?? null,
  };
}

describe("selectExpired groups by kind and scope", () => {
  it("does not let frequent tenant backups push out the last full", () => {
    // The full job stopped 40 days ago; the hourly tenant job kept running.
    const backups = [
      backup("full-old", 40 * 24, "full"),
      ...Array.from({ length: 24 }, (_, h) => backup(`tenant-${h}`, h, "tenant", "acme")),
    ];
    const expired = selectExpired(backups, { keepDays: 30, keepLast: 7 }, now).map((b) => b.id);
    expect(expired).not.toContain("full-old"); // on main this was pruned: it was 25th newest overall
    expect(expired).toEqual([]);
  });

  it("applies keepLast to each tenant and project on its own", () => {
    const backups = [
      backup("acme-1", 24 * 40, "tenant", "acme"),
      backup("acme-2", 24 * 50, "tenant", "acme"),
      backup("globex-1", 24 * 60, "tenant", "globex"),
      backup("acme-pets-1", 24 * 70, "project", "acme", "pets"),
      backup("acme-pets-2", 24 * 80, "project", "acme", "pets"),
    ];
    const expired = selectExpired(backups, { keepDays: 30, keepLast: 1 }, now).map((b) => b.id);
    expect(expired).toEqual(["acme-2", "acme-pets-2"]);
  });

  it("never prunes a protected id", () => {
    const backups = [backup("f1", 24 * 40, "full"), backup("f2", 24 * 50, "full")];
    const policy = { keepDays: 30, keepLast: 0 };
    expect(selectExpired(backups, policy, now).map((b) => b.id)).toEqual(["f1", "f2"]);
    expect(selectExpired(backups, policy, now, new Set(["f2"])).map((b) => b.id)).toEqual(["f1"]);
  });

  it("keeps scopes with similar labels apart", () => {
    expect(retentionGroup(backup("a", 0, "tenant", "a", "b"))).not.toBe(
      retentionGroup(backup("b", 0, "tenant", "a|b")),
    );
  });
});

describe("hasGuards", () => {
  it("is false only for an empty policy", () => {
    expect(hasGuards({})).toBe(false);
    expect(hasGuards({ keepDays: 0 })).toBe(true);
    expect(hasGuards({ keepLast: 3 })).toBe(true);
  });
});
