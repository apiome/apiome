/**
 * RDB-16 (#7785), migration V506: one definition of "publicly listed".
 *
 * Before V506 the database had three: the MCP read model (mcp_v_public_specs, versions.mcp_listed_at,
 * mcp_project_listing, mcp_v_public_endpoints) ignored the workspace's state, and the Browse summary
 * (browse_public_projects) ignored versions.enabled and projects.enabled. The applications restated
 * their own copies.
 *
 * Three layers:
 *   1. Structural promises of the migration: the shared functions, who uses them, the triggers, the
 *      backfill.
 *   2. The applications' copies: apiome-browse's gate fragments, apiome-mcp's listing fragments and
 *      the apiome-mcp / apiome-mock point reads, read from their sources.
 *   3. Agreement, on a migrated database: for every combination of the flags (a version published or
 *      not, public or private, enabled or not, deleted or not; its project and its tenant enabled or
 *      not, deleted or not), apiome.is_listed / apiome.is_publicly_listed, the two MCP views, the two
 *      MCP derived columns, the MCP project rollup, the Browse summary and the applications' copies
 *      say the same thing. Before V506 a disabled tenant's revisions stayed in mcp_v_public_specs and
 *      a disabled project stayed in browse_public_projects, so this layer fails on V505.
 *
 * Layer 3 needs `APIOME_DB_SCHEMA_TEST_URL` pointing at a database migrated to the current head;
 * without it the block is skipped. Each test runs in a transaction that is rolled back. Locally:
 *
 *     createdb apiome_t && node dist/cli.js migrate --database-url postgresql://localhost/apiome_t
 *     APIOME_DB_SCHEMA_TEST_URL=postgresql://localhost/apiome_t yarn vitest run test/public-listing-predicate.test.ts
 */

import fs from "node:fs/promises";
import path from "node:path";

import pg from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";

import { LIVE_OWNER_GATES, PUBLIC_VERSION_ROW_GATES } from "../../apiome-browse/lib/db/gates";
import { listMigrationFiles } from "../src/migrate.js";

const SCRIPTS_DIR = new URL("../scripts", import.meta.url).pathname;
const REPO_ROOT = new URL("../..", import.meta.url).pathname;
const MIGRATION = "V506__public_listing_predicate_7785.sql";
const PREVIOUS = "V505__pact_capture_field_usage_tenant_key_8082.sql";
const SCHEMA_TEST_URL = process.env.APIOME_DB_SCHEMA_TEST_URL?.trim() ?? "";

/** A migration's SQL with `--` comments stripped and whitespace collapsed, lower-cased. */
async function codeOf(file: string): Promise<string> {
  const sql = await fs.readFile(path.join(SCRIPTS_DIR, file), "utf8");
  return sql
    .split("\n")
    .map((line) => line.split("--")[0])
    .join("\n")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

/** A repository file's text. */
function sourceOf(relative: string): Promise<string> {
  return fs.readFile(path.join(REPO_ROOT, relative), "utf8");
}

/**
 * The SQL a Python assignment or `return (...)` builds from adjacent string literals.
 *
 * @param block - The Python text between the parentheses.
 * @returns The concatenated literals, f-string markers dropped (placeholders kept).
 */
function joinPythonLiterals(block: string): string {
  return [...block.matchAll(/f?"((?:[^"\\]|\\.)*)"/g)].map((m) => m[1]).join("");
}

/**
 * apiome-mcp's listing fragments (`spec_listing_sql.py`): the project half and the revision half of
 * the listable predicate, as the tools send them.
 */
async function mcpListingFragments(): Promise<{ listedProject: string; listedVersion: (visibility: string) => string }> {
  const py = await sourceOf("apiome-mcp/src/apiome_mcp/spec_listing_sql.py");
  const project = /\nLISTED_PROJECT = \(\n([\s\S]*?)\n\)/.exec(py);
  const version = /def listed_version[\s\S]*?return \(\n([\s\S]*?)\n {4}\)/.exec(py);
  if (!project?.[1] || !version?.[1]) throw new Error("spec_listing_sql.py changed shape: update this test");
  const versionSql = joinPythonLiterals(version[1]);
  return {
    listedProject: joinPythonLiterals(project[1]),
    listedVersion: (visibility) => versionSql.replace("{visibility}", visibility),
  };
}

describe("V506: one definition of a publicly listed revision", () => {
  let code = "";
  beforeAll(async () => {
    code = await codeOf(MIGRATION);
  });

  it("follows V505 in order", async () => {
    const files = await listMigrationFiles(SCRIPTS_DIR);
    expect(files.indexOf(MIGRATION)).toBe(files.indexOf(PREVIOUS) + 1);
  });

  it("sets its own search path first", () => {
    expect(code.trimStart().startsWith("set search_path to apiome, public;")).toBe(true);
  });

  it("defines the predicate as four inlinable functions over whole rows", () => {
    for (const signature of [
      "create or replace function apiome.is_live_tenant(p_tenant apiome.tenants) returns boolean language sql immutable parallel safe as $$",
      "create or replace function apiome.is_live_owner(p_project apiome.projects, p_tenant apiome.tenants) returns boolean language sql immutable parallel safe as $$",
      "create or replace function apiome.is_listed(p_version apiome.versions, p_project apiome.projects, p_tenant apiome.tenants) returns boolean language sql immutable parallel safe as $$",
      "create or replace function apiome.is_publicly_listed(p_version apiome.versions, p_project apiome.projects, p_tenant apiome.tenants) returns boolean language sql immutable parallel safe as $$",
    ]) {
      expect(code).toContain(signature);
    }
    expect(code).toContain("select p_tenant.enabled is true and p_tenant.deleted_at is null");
    expect(code).toContain(
      "select p_project.tenant_id = p_tenant.id and p_project.enabled is true and p_project.deleted_at is null and apiome.is_live_tenant(p_tenant)",
    );
    expect(code).toContain(
      "select p_version.project_id = p_project.id and p_version.published is true and p_version.enabled is true and p_version.deleted_at is null and apiome.is_live_owner(p_project, p_tenant)",
    );
    expect(code).toContain(
      "select p_version.visibility = 'public'::apiome.visibility_type and apiome.is_listed(p_version, p_project, p_tenant)",
    );
  });

  it("gives the predicate functions no SET clause, which would stop the planner inlining them", () => {
    const predicates = code.slice(
      code.indexOf("create or replace function apiome.is_live_tenant"),
      code.indexOf("create or replace view apiome.mcp_v_public_specs"),
    );
    expect(predicates).not.toContain(" set search_path");
    expect(predicates).not.toContain("security definer");
  });

  it("uses the predicate in both MCP views, with the tenant joined", () => {
    expect(code).toContain(
      "inner join apiome.projects p on p.id = v.project_id inner join apiome.tenants t on t.id = p.tenant_id left join lateral",
    );
    expect(code).toContain(") tg on true where apiome.is_publicly_listed(v, p, t);");
    expect(code).toContain(
      "from apiome.mcp_endpoints e inner join apiome.tenants t on t.id = e.tenant_id left join apiome.mcp_version_scores s on s.version_id = e.current_version_id where e.deleted_at is null and e.enabled is true and e.published is true and e.visibility = 'public'::apiome.visibility_type and apiome.is_live_tenant(t);",
    );
  });

  it("uses the predicate in both MCP compute functions", () => {
    expect(code).toContain("create or replace function apiome.compute_mcp_listed_at_for_version(p_version_id uuid)");
    expect(code).toContain("select case when apiome.is_listed(v, p, t) then greatest(");
    expect(code).toContain("create or replace function apiome.compute_mcp_public_doc_tsv_for_version(p_version_id uuid)");
    expect(code).toContain("select case when apiome.is_publicly_listed(v, p, t) then to_tsvector(");
  });

  it("refreshes the MCP listing when a tenant is deleted, restored, disabled or enabled", () => {
    expect(code).toContain(
      "create trigger trg_tenants_mcp_listing after update of deleted_at, enabled on apiome.tenants for each row when (old.deleted_at is distinct from new.deleted_at or old.enabled is distinct from new.enabled) execute function apiome.trg_tenants_mcp_listing();",
    );
    expect(code).toContain("perform apiome.refresh_mcp_project_listing(p.id) from apiome.projects p where p.tenant_id = new.id");
  });

  it("recomputes a project's MCP listing when it moves to another tenant", () => {
    expect(code).toContain(
      "or new.deleted_at is distinct from old.deleted_at or new.tenant_id is distinct from old.tenant_id then",
    );
  });

  it("uses the predicate in the Browse refresh, for the counts and for the latest version", () => {
    const body = code.slice(
      code.indexOf("create or replace function apiome.refresh_browse_public_projects"),
      code.indexOf("comment on function apiome.refresh_browse_public_projects"),
    );
    expect(body).toContain("where apiome.is_publicly_listed(v, p, t) group by p.id, p.tenant_id");
    expect(body).toContain("and apiome.is_publicly_listed(l, lp, lt) order by l.published_at desc nulls last, l.created_at desc, l.id desc limit 1");
    expect(body).not.toContain("v.visibility = 'public'");
  });

  it("refreshes the Browse summary when a project or a version is enabled or disabled", () => {
    expect(code).toContain(
      "create trigger trg_projects_browse_public after update of deleted_at, enabled, tenant_id on apiome.projects for each row when (old.deleted_at is distinct from new.deleted_at or old.enabled is distinct from new.enabled or old.tenant_id is distinct from new.tenant_id)",
    );
    expect(code).toContain("(o.published, o.visibility, o.deleted_at, o.enabled, o.project_id,");
    expect(code).toContain("(n.published, n.visibility, n.deleted_at, n.enabled, n.project_id,");
  });

  it("backfills both summaries", () => {
    expect(code).toContain("where not apiome.is_live_tenant(t) and (s.mcp_listed_at is not null or s.mcp_public_doc_tsv is not null)");
    expect(code).toContain("select apiome.refresh_mcp_project_listing(l.project_id) from apiome.mcp_project_listing l");
    expect(code).toContain("select apiome.refresh_browse_public_projects(array( select b.project_id from apiome.browse_public_projects b");
    expect(code).toContain("where p.enabled is not true or exists");
  });
});

describe("the applications' copies of the predicate", () => {
  it("apiome-browse gates a version and its owners on enabled as well as deleted_at", () => {
    expect(PUBLIC_VERSION_ROW_GATES).toMatch(/v\.enabled IS TRUE/);
    expect(PUBLIC_VERSION_ROW_GATES).toMatch(/v\.deleted_at IS NULL/);
    expect(LIVE_OWNER_GATES).toMatch(/p\.enabled IS TRUE/);
    expect(LIVE_OWNER_GATES).toMatch(/t\.enabled IS TRUE/);
  });

  it("apiome-mcp's listing fragments name the workspace and every enabled flag", async () => {
    const { listedProject, listedVersion } = await mcpListingFragments();
    expect(listedProject).toContain("p.enabled IS TRUE");
    expect(listedProject).toContain("lt.enabled IS TRUE");
    expect(listedVersion("public")).toContain("v.visibility = 'public'::apiome.visibility_type");
    expect(listedVersion("public")).toContain("v.enabled IS TRUE");
  });

  it("apiome-mcp's private point reads call apiome.is_listed", async () => {
    for (const file of ["spec_describe_tool.py", "spec_get_openapi_tool.py"]) {
      const py = await sourceOf(`apiome-mcp/src/apiome_mcp/${file}`);
      expect(py, file).toContain("AND apiome.is_listed(v, p, tn)");
      expect(py, file).not.toContain("AND tn.enabled IS TRUE");
    }
  });

  it("apiome-mock's access decision calls apiome.is_publicly_listed", async () => {
    const py = await sourceOf("apiome-mock/src/apiome_mock/spec_loader.py");
    expect(py).toContain("apiome.is_publicly_listed(v, p, t) AS is_public_spec");
  });
});

/** The state of one version, its project and its tenant, as stored. */
type Flags = {
  published: boolean;
  visibility: "public" | "private";
  v_enabled: boolean;
  v_deleted: boolean;
  p_enabled: boolean;
  p_deleted: boolean;
  t_enabled: boolean;
  t_deleted: boolean;
};

/** What the one definition says about `f`: listed (any visibility), and publicly listed. */
function expected(f: Flags): { listed: boolean; public: boolean } {
  const listed = f.published && f.v_enabled && !f.v_deleted && f.p_enabled && !f.p_deleted && f.t_enabled && !f.t_deleted;
  return { listed, public: listed && f.visibility === "public" };
}

describe.skipIf(!SCHEMA_TEST_URL)("V506 on a migrated database: every surface agrees for every flag combination", () => {
  let client: pg.Client;
  let userId = "";
  let tag = "";

  beforeAll(async () => {
    client = new pg.Client({ connectionString: SCHEMA_TEST_URL });
    await client.connect();
  });
  afterAll(async () => {
    await client.end();
  });

  beforeEach(async () => {
    await client.query("BEGIN");
    tag = Math.random().toString(36).slice(2, 10);
    userId = (
      await client.query("INSERT INTO apiome.users (name, email, password) VALUES ('Listing', $1, 'x') RETURNING id", [
        `listing-${tag}@apiome.local`,
      ])
    ).rows[0].id;
  });
  afterEach(async () => {
    await client.query("ROLLBACK");
  });

  /**
   * Four tenants (enabled × deleted), four projects in each (the same), sixteen versions in each
   * project (published × visibility × enabled × deleted) and one public endpoint per tenant. Every
   * tenant and project starts live and is then changed with an UPDATE, so the triggers do the work.
   *
   * @returns The tenant and project ids.
   */
  async function buildMatrix(): Promise<{ tenants: string[]; projects: string[] }> {
    const bools = [true, false];
    const tenants: string[] = [];
    const projects: string[] = [];
    const owners: Array<{ id: string; enabled: boolean; deleted: boolean; table: "tenants" | "projects" }> = [];
    let n = 0;
    for (const tEnabled of bools) {
      for (const tDeleted of bools) {
        const tenantId: string = (
          await client.query("INSERT INTO apiome.tenants (name, slug) VALUES ('Listing', $1) RETURNING id", [
            `listing-${tag}-${n++}`,
          ])
        ).rows[0].id;
        tenants.push(tenantId);
        owners.push({ id: tenantId, enabled: tEnabled, deleted: tDeleted, table: "tenants" });
        await client.query(
          `INSERT INTO apiome.mcp_endpoints (tenant_id, creator_id, name, slug, endpoint_url, transport, visibility, published, enabled)
           VALUES ($1, $2, 'Docs', $3, 'https://mcp.example.com/mcp', 'streamable_http', 'public', true, true)`,
          [tenantId, userId, `docs-${tag}-${n}`],
        );
        for (const pEnabled of bools) {
          for (const pDeleted of bools) {
            const projectId: string = (
              await client.query(
                "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, 'Listing', $3) RETURNING id",
                [tenantId, userId, `listing-${tag}-${n++}`],
              )
            ).rows[0].id;
            projects.push(projectId);
            owners.push({ id: projectId, enabled: pEnabled, deleted: pDeleted, table: "projects" });
            let label = 0;
            for (const published of bools) {
              for (const visibility of ["public", "private"]) {
                for (const vEnabled of bools) {
                  for (const vDeleted of bools) {
                    await client.query(
                      `INSERT INTO apiome.versions (project_id, creator_id, version_id, published, visibility, enabled, deleted_at, published_at)
                       VALUES ($1, $2, $3, $4, $5::apiome.visibility_type, $6, CASE WHEN $7 THEN now() END, CASE WHEN $4 THEN now() END)`,
                      [projectId, userId, `1.0.${label++}`, published, visibility, vEnabled, vDeleted],
                    );
                  }
                }
              }
            }
          }
        }
      }
    }
    // Projects first, then tenants: the tenant triggers then see the projects' final state.
    for (const table of ["projects", "tenants"] as const) {
      for (const o of owners.filter((x) => x.table === table)) {
        await client.query(
          `UPDATE apiome.${table} SET enabled = $2, deleted_at = CASE WHEN $3 THEN now() END WHERE id = $1`,
          [o.id, o.enabled, o.deleted],
        );
      }
    }
    return { tenants, projects };
  }

  it("agrees on every revision, project and endpoint", async () => {
    const { tenants, projects } = await buildMatrix();
    const { listedProject, listedVersion } = await mcpListingFragments();

    const rows = (
      await client.query(
        `SELECT v.id, v.project_id,
                v.published, v.visibility::text AS visibility, v.enabled AS v_enabled, v.deleted_at IS NOT NULL AS v_deleted,
                p.enabled AS p_enabled, p.deleted_at IS NOT NULL AS p_deleted,
                t.enabled AS t_enabled, t.deleted_at IS NOT NULL AS t_deleted,
                apiome.is_listed(v, p, t) AS fn_listed,
                apiome.is_publicly_listed(v, p, t) AS fn_public,
                EXISTS (SELECT 1 FROM apiome.mcp_v_public_specs s WHERE s.id = v.id) AS in_view,
                v.mcp_listed_at IS NOT NULL AS has_listed_at,
                v.mcp_public_doc_tsv IS NOT NULL AS has_doc,
                COALESCE((${PUBLIC_VERSION_ROW_GATES} AND ${LIVE_OWNER_GATES}), false) AS browse_public,
                COALESCE(((${listedVersion("public")}) AND (${listedProject})), false) AS mcp_public,
                COALESCE(((${listedVersion("private")}) AND (${listedProject})), false) AS mcp_private
           FROM apiome.versions v
           JOIN apiome.projects p ON p.id = v.project_id
           JOIN apiome.tenants t ON t.id = p.tenant_id
          WHERE p.id = ANY ($1::uuid[])`,
        [projects],
      )
    ).rows;
    expect(rows).toHaveLength(256);

    const publicByProject = new Map<string, number>();
    const listedByProject = new Map<string, number>();
    for (const r of rows) {
      const want = expected(r as Flags);
      const label = JSON.stringify({ ...r, id: undefined, project_id: undefined });
      expect(r.fn_listed, label).toBe(want.listed);
      expect(r.fn_public, label).toBe(want.public);
      expect(r.in_view, label).toBe(want.public);
      expect(r.has_listed_at, label).toBe(want.listed);
      expect(r.has_doc, label).toBe(want.public);
      expect(r.browse_public, label).toBe(want.public);
      expect(r.mcp_public, label).toBe(want.public);
      expect(r.mcp_private, label).toBe(want.listed && r.visibility === "private");
      if (want.public) publicByProject.set(r.project_id, (publicByProject.get(r.project_id) ?? 0) + 1);
      if (want.listed) listedByProject.set(r.project_id, (listedByProject.get(r.project_id) ?? 0) + 1);
    }
    // The matrix has live projects in a live tenant, and they list something.
    expect(publicByProject.size).toBeGreaterThan(0);

    const summaries = (
      await client.query(
        `SELECT p.id,
                b.version_count,
                l.public_listed_at IS NOT NULL AS mcp_public,
                l.listed_at IS NOT NULL AS mcp_listed
           FROM apiome.projects p
           LEFT JOIN apiome.browse_public_projects b ON b.project_id = p.id
           LEFT JOIN apiome.mcp_project_listing l ON l.project_id = p.id
          WHERE p.id = ANY ($1::uuid[])`,
        [projects],
      )
    ).rows;
    for (const s of summaries) {
      expect(s.version_count ?? 0, s.id).toBe(publicByProject.get(s.id) ?? 0);
      expect(s.mcp_public ?? false, s.id).toBe(publicByProject.has(s.id));
      expect(s.mcp_listed ?? false, s.id).toBe(listedByProject.has(s.id));
    }

    const endpoints = (
      await client.query(
        `SELECT t.id, t.enabled AND t.deleted_at IS NULL AS live,
                EXISTS (SELECT 1 FROM apiome.mcp_v_public_endpoints e WHERE e.tenant_id = t.id) AS listed
           FROM apiome.tenants t
          WHERE t.id = ANY ($1::uuid[])`,
        [tenants],
      )
    ).rows;
    for (const e of endpoints) expect(e.listed, e.id).toBe(e.live);
  });

  it("brings a workspace's revisions back when it is enabled again", async () => {
    const tenantId: string = (
      await client.query("INSERT INTO apiome.tenants (name, slug) VALUES ('Listing', $1) RETURNING id", [`listing-${tag}`])
    ).rows[0].id;
    const projectId: string = (
      await client.query(
        "INSERT INTO apiome.projects (tenant_id, creator_id, name, slug) VALUES ($1, $2, 'Listing', $3) RETURNING id",
        [tenantId, userId, `listing-${tag}`],
      )
    ).rows[0].id;
    const versionId: string = (
      await client.query(
        `INSERT INTO apiome.versions (project_id, creator_id, version_id, published, visibility, published_at)
         VALUES ($1, $2, '1.0.0', true, 'public', now()) RETURNING id`,
        [projectId, userId],
      )
    ).rows[0].id;

    const state = async () =>
      (
        await client.query(
          `SELECT EXISTS (SELECT 1 FROM apiome.mcp_v_public_specs s WHERE s.id = $1) AS in_view,
                  (SELECT mcp_listed_at IS NOT NULL FROM apiome.versions WHERE id = $1) AS listed,
                  (SELECT public_listed_at IS NOT NULL FROM apiome.mcp_project_listing WHERE project_id = $2) AS rollup,
                  EXISTS (SELECT 1 FROM apiome.browse_public_projects WHERE project_id = $2) AS browse`,
          [versionId, projectId],
        )
      ).rows[0];

    expect(await state()).toEqual({ in_view: true, listed: true, rollup: true, browse: true });
    await client.query("UPDATE apiome.tenants SET enabled = false WHERE id = $1", [tenantId]);
    expect(await state()).toEqual({ in_view: false, listed: false, rollup: false, browse: false });
    await client.query("UPDATE apiome.tenants SET enabled = true WHERE id = $1", [tenantId]);
    expect(await state()).toEqual({ in_view: true, listed: true, rollup: true, browse: true });

    await client.query("UPDATE apiome.projects SET enabled = false WHERE id = $1", [projectId]);
    expect(await state()).toEqual({ in_view: false, listed: false, rollup: false, browse: false });
    await client.query("UPDATE apiome.projects SET enabled = true WHERE id = $1", [projectId]);
    expect(await state()).toEqual({ in_view: true, listed: true, rollup: true, browse: true });

    await client.query("UPDATE apiome.versions SET enabled = false WHERE id = $1", [versionId]);
    expect(await state()).toEqual({ in_view: false, listed: false, rollup: false, browse: false });
    await client.query("UPDATE apiome.versions SET enabled = true WHERE id = $1", [versionId]);
    expect(await state()).toEqual({ in_view: true, listed: true, rollup: true, browse: true });

    // Moving the project into a disabled workspace takes it out; moving it back restores it.
    const disabledId: string = (
      await client.query("INSERT INTO apiome.tenants (name, slug, enabled) VALUES ('Off', $1, false) RETURNING id", [
        `listing-off-${tag}`,
      ])
    ).rows[0].id;
    await client.query("UPDATE apiome.projects SET tenant_id = $2 WHERE id = $1", [projectId, disabledId]);
    expect(await state()).toEqual({ in_view: false, listed: false, rollup: false, browse: false });
    await client.query("UPDATE apiome.projects SET tenant_id = $2 WHERE id = $1", [projectId, tenantId]);
    expect(await state()).toEqual({ in_view: true, listed: true, rollup: true, browse: true });
  });
});
