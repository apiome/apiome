import { createHash } from "node:crypto";
import { readFile } from "node:fs/promises";

import bcrypt from "bcrypt";
import { describe, expect, it } from "vitest";

import { listSeedFiles } from "../src/seed.js";

const SEED_DIR = new URL("../seed/dev", import.meta.url).pathname;

describe("listSeedFiles", () => {
  it("returns the dev seed files in load order", async () => {
    const files = await listSeedFiles(SEED_DIR);
    expect(files).toEqual([
      "001_user.sql",
      "002_tenant.sql",
      "003_membership.sql",
      "004_license.sql",
      "005_api_key.sql",
      "006_sample_project.sql",
      "007_multitenant.sql",
      "008_credential_accounts.sql",
      "009_entitlements.sql",
      "010_test_stack.sql",
      "011_mcp_api_key.sql",
      "012_ops_events.sql",
      "013_workspace_activity.sql",
    ]);
  });
});

describe("dev seed contents", () => {
  it("inserts the documented sample identifiers idempotently", async () => {
    const user = await readFile(`${SEED_DIR}/001_user.sql`, "utf8");
    expect(user).toContain("ada@example.com");
    expect(user).toContain("INSERT INTO apiome.users");
    expect(user).toContain("ON CONFLICT");

    const tenant = await readFile(`${SEED_DIR}/002_tenant.sql`, "utf8");
    expect(tenant).toContain("acme-corp");

    const apiKey = await readFile(`${SEED_DIR}/005_api_key.sql`, "utf8");
    expect(apiKey).toContain("sk_devseed00...");

    const license = await readFile(`${SEED_DIR}/004_license.sql`, "utf8");
    expect(license).toContain("INSERT INTO apiome.licenses");
  });

  it("seeds the multi-tenant fixture: one user in three tenants with diverging roles/licenses", async () => {
    const fixture = await readFile(`${SEED_DIR}/007_multitenant.sql`, "utf8");

    // One user across three distinct tenants (OLO-6.4, #4221).
    expect(fixture).toContain("grace@example.com");
    expect(fixture).toContain("aurora-labs");
    expect(fixture).toContain("borealis-studio");
    expect(fixture).toContain("cascade-foundation");

    // Built-in roles must be seeded before the granular role assignments resolve.
    expect(fixture).toContain("apiome.seed_builtin_roles");
    expect(fixture).toContain("INSERT INTO apiome.tenant_user_roles");

    // Owner is expressed via the authoritative tenant_administrators signal.
    expect(fixture).toContain("INSERT INTO apiome.tenant_administrators");

    // Distinct license tiers attached per tenant (Free / Paid / Sponsor).
    expect(fixture).toContain("INSERT INTO apiome.tenant_licenses");
    expect(fixture).toMatch(/l\.name = 'Free'/);
    expect(fixture).toMatch(/l\.name = 'Paid'/);
    expect(fixture).toMatch(/l\.name = 'Sponsor'/);

    // Idempotent, like every other dev seed file.
    expect(fixture).toContain("ON CONFLICT");
  });

  it("seeds bcrypt hashes that actually verify against the documented dev password", async () => {
    // Better Auth verifies the seed hash at sign-in (private-suite#2560, DH-1.2); a hash that
    // does not match "apiome-dev" makes every documented dev login fail with
    // INVALID_EMAIL_OR_PASSWORD, so prove it here instead of at first manual login.
    const hashes = new Set<string>();
    for (const file of ["001_user.sql", "007_multitenant.sql"]) {
      const sql = await readFile(`${SEED_DIR}/${file}`, "utf8");
      const found = sql.match(/\$2[aby]\$\d\d\$[./A-Za-z0-9]{53}/g) ?? [];
      expect(found.length, `${file} should contain a bcrypt hash`).toBeGreaterThan(0);
      for (const hash of found) hashes.add(hash);
    }
    for (const hash of hashes) {
      expect(
        await bcrypt.compare("apiome-dev", hash),
        `hash ${hash} must verify against "apiome-dev"`,
      ).toBe(true);
    }
  });

  it("creates Better Auth credential accounts for the seed users (private-suite#2560)", async () => {
    const credential = await readFile(`${SEED_DIR}/008_credential_accounts.sql`, "utf8");

    // One credential row per seed user, in the V200 account shape.
    expect(credential).toContain("INSERT INTO apiome.account");
    expect(credential).toContain("'credential'");
    expect(credential).toContain("00000000-0000-4000-8000-000000000001"); // Ada
    expect(credential).toContain("00000000-0000-4000-8000-000000000010"); // Grace

    // Heals the pre-#2560 hash that never verified against "apiome-dev" — and only that hash.
    const brokenHash = "$2b$10$ubOFS2D0e.u2pYFxsDowfOgqXTOHv6fSF1ZuKi.VVaz301rnaLqVG";
    expect(await bcrypt.compare("apiome-dev", brokenHash)).toBe(false);
    expect(credential).toContain("UPDATE apiome.users");
    expect(credential).toContain(brokenHash);

    // The empty-string "no usable credential" sentinel must never become a login (V200's rule),
    // and re-running must converge instead of erroring.
    expect(credential).toContain("u.password <> ''");
    expect(credential).toContain('ON CONFLICT ("providerId", "accountId")');
  });

  it("seeds the data How to test steps ask for (REL-6, #8088)", async () => {
    const fixture = await readFile(`${SEED_DIR}/010_test_stack.sql`, "utf8");
    const statements = fixture.replace(/--[^\n]*/g, "");

    // A second workspace where Ada is only a Viewer: a viewer role, and no owner row.
    expect(statements).toContain("'globex'");
    expect(statements).toContain("apiome.seed_builtin_roles('00000000-0000-4000-8000-000000000020')");
    expect(statements).toMatch(/r\.slug = 'viewer'/);
    expect(statements).not.toContain("INSERT INTO apiome.tenant_administrators");

    // A project with several versions: two published and public, one draft.
    expect(statements).toContain("'orders-api'");
    for (const version of ["'1.0.0'", "'1.1.0'", "'2.0.0'"]) expect(statements).toContain(version);
    expect(statements.match(/true, true, CURRENT_TIMESTAMP[^,]*, 'public'/g)?.length).toBe(2);

    // One item in a beta format (RAML is FormatMaturity.BETA in apiome-rest).
    expect(statements).toContain("'legacy-billing'");
    expect(statements).toMatch(/'private', 'raml', 'rest'/);

    // Idempotent: fixed ids, ON CONFLICT on the membership rows, and project graphs guarded.
    expect(statements).toContain("ON CONFLICT (tenant_id, user_id) DO NOTHING");
    expect(statements.match(/IF NOT EXISTS \(SELECT 1 FROM apiome\.projects WHERE id = /g)?.length).toBe(3);
  });

  it("seeds an MCP API key that verifies against the documented dev key (REL-13, #8103)", async () => {
    // apiome-mcp stores bcrypt(SHA-256(secret)) under the key's first 12 characters plus "..."
    // (apiome_mcp.mcp_auth); a hash of anything else would refuse the golden path's MCP calls.
    const mcpKey = await readFile(`${SEED_DIR}/011_mcp_api_key.sql`, "utf8");
    const statements = mcpKey.replace(/--[^\n]*/g, "");
    expect(statements).toContain("INSERT INTO apiome.mcp_api_keys");
    expect(statements).toContain("'sk_devseed00...'");
    expect(statements).toContain("'00000000-0000-4000-8000-000000000002'"); // Acme Corp
    expect(statements).toContain("ON CONFLICT (id) DO NOTHING");

    const hash = statements.match(/'(\$2[aby]\$\d{2}\$[./A-Za-z0-9]{53})'/)?.[1];
    expect(hash).toBeDefined();
    const devKey = "sk_devseed00000000000000000000000000000000000000000000000000000000";
    const digest = createHash("sha256").update(devKey, "utf8").digest();
    expect(await bcrypt.compare(digest, hash as string)).toBe(true);
  });

  it("seeds deploys at times relative to now, idempotently (OPS-1.17, #8190)", async () => {
    const deploys = (await readFile(`${SEED_DIR}/012_ops_events.sql`, "utf8")).replace(/--[^\n]*/g, "");
    expect(deploys).toContain("INSERT INTO apiome.ops_event");
    expect(deploys.match(/now\(\) - interval '[^']+', 'deploy'/g)?.length).toBe(5);
    expect(deploys).toContain("ON CONFLICT (id) DO NOTHING");
  });

  it("entitles the seed users to the commercial products (private-suite#2619)", async () => {
    const entitlements = await readFile(`${SEED_DIR}/009_entitlements.sql`, "utf8");
    // The file is deliberately comment-heavy, and the plan it grants is the whole point of it —
    // so the assertions about *which* plan read the statements, not the prose explaining them.
    const statements = entitlements.replace(/--[^\n]*/g, "");

    // Feature gating joins license_feature_flags on user_entitlements.license_id, so the *user*
    // grant is the one that decides whether an Authoring surface renders at all. Without it every
    // seeded user resolves to zero product flags and the whole UXE-1.4 conformance battery skips
    // as a pass (docs/releases/RC1_EVIDENCE.md §4.1).
    expect(entitlements).toContain("INSERT INTO apiome.user_entitlements");
    expect(entitlements).toContain("00000000-0000-4000-8000-000000000001"); // Ada
    expect(entitlements).toContain("00000000-0000-4000-8000-000000000010"); // Grace

    // `Paid` is the lowest catalog tier bundling authoring (V192) and scribe/slate/hosted (V191);
    // `Free` bundles `designer` alone, and the seed's own `Dev` plan bundles nothing at all. Any
    // of those would leave the gate exactly as shut as an absent row.
    expect(statements).toMatch(/name = 'Paid'\s+AND\s+license_type = 'paid'/);
    expect(statements).not.toMatch(/name = '(Free|Dev)'/);

    // The sample tenant holds the same plan, so a future move of feature composition to tenant
    // scope cannot silently un-entitle the dev stack.
    expect(entitlements).toContain("INSERT INTO apiome.tenant_licenses");
    expect(entitlements).toContain("00000000-0000-4000-8000-000000000002"); // acme-corp

    // The raw limit columns mirror the catalog's `seats` JSON and are read by different consumers
    // than the joined catalog is; deriving them is what stops the seed being where those two views
    // of one plan first disagree. Literal quotas here would be that disagreement.
    for (const key of ["max_tenants", "max_projects", "max_versions"]) {
      expect(statements).toContain(`l.seats ->> '${key}'`);
    }

    // Conflict posture, and it differs by table on purpose:
    //   * the user grant leaves an existing row alone, so a plan a developer re-pointed through
    //     the super-admin license manager survives a re-seed;
    //   * the tenant grant upserts, because V183's AFTER INSERT trigger has already auto-issued
    //     Free by the time this file runs — the same reason 007 upserts its fixture tiers.
    expect(statements).toContain("ON CONFLICT (user_id) DO NOTHING");
    expect(statements).toMatch(/ON CONFLICT \(tenant_id\) DO UPDATE/);
  });
});
