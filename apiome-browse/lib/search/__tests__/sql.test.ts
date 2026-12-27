import { describe, expect, it } from 'vitest';
import { SEARCH_SORTS, resolveSearchRequest } from '../params';
import { Params, SEARCH_KIND_CAP, applicableKinds, buildCatalogSearchSql, escapeLikePattern, orderBySql } from '../sql';
import { HIT_KINDS } from '../kinds';
import { publicChangelogBaselineGate } from '../../db/gates';

function build(state: Parameters<typeof resolveSearchRequest>[0]) {
  const statement = buildCatalogSearchSql(resolveSearchRequest(state));
  if (!statement) throw new Error('expected a statement');
  return statement;
}

describe('escapeLikePattern', () => {
  it('escapes LIKE metacharacters', () => {
    expect(escapeLikePattern('a%b_c\\d')).toBe('a\\%b\\_c\\\\d');
  });
});

describe('applicableKinds', () => {
  it('runs every member by default', () => {
    expect(applicableKinds(resolveSearchRequest({ q: 'x' }))).toEqual([...HIT_KINDS]);
  });

  it('narrows to operations for a method filter and to path kinds for a path filter', () => {
    expect(applicableKinds(resolveSearchRequest({ q: 'x method:GET' }))).toEqual(['operation']);
    expect(applicableKinds(resolveSearchRequest({ q: 'x path:/pets' }))).toEqual([
      'operation',
      'parameter',
      'request_body',
      'response',
    ]);
  });
});

describe('Params', () => {
  it('reuses the slot of a repeated value, but never across two SQL types (RCB-22, #7601)', () => {
    const params = new Params();
    expect(params.add('2026-01-01')).toBe('$1');
    expect(params.add('2026-01-01')).toBe('$1');
    expect(params.add('2026-01-01', 'date')).toBe('$2');
    expect(params.add('2026-01-01', 'date')).toBe('$2');
    expect(params.values).toEqual(['2026-01-01', '2026-01-01']);
  });
});

describe('buildCatalogSearchSql', () => {
  it.each([
    { q: '2026-01-01', after: '2026-01-01' },
    { q: '2026-01-01', before: '2026-01-01' },
    { q: '2026-01-01 after:2026-01-01' },
  ])('binds a date filter apart from the same text in the query: %o (RCB-22, #7601)', (state) => {
    const { text } = build(state);
    const dateSlots = new Set([...text.matchAll(/(\$\d+)::date/g)].map((m) => m[1]));
    const textSlots = new Set([...text.matchAll(/LOWER\([^\n]*?\) = (\$\d+) THEN/g)].map((m) => m[1]));
    expect(dateSlots.size).toBe(1);
    expect(textSlots.size).toBe(1);
    expect([...textSlots].filter((slot) => dateSlots.has(slot))).toEqual([]);
  });

  it('returns null when the scope and the filters leave nothing to run', () => {
    expect(buildCatalogSearchSql(resolveSearchRequest({ q: 'x method:GET', scope: 'schemas' }))).toBeNull();
  });

  it('binds every word as its own ILIKE pattern and negations as NOT', () => {
    const { text, values } = build({ q: 'create order -draft' });
    expect(values).toContain('%create%');
    expect(values).toContain('%order%');
    expect(values).toContain('%draft%');
    const draftSlot = `$${values.indexOf('%draft%') + 1}`;
    expect(text).toContain(`NOT (concat_ws(' ', COALESCE(sv.project_name::text, '')`);
    expect(text).toContain(`ILIKE ${draftSlot} ESCAPE '\\')`);
  });

  it("scopes to each project's latest version through the summary table, without a window", () => {
    const { text } = build({ q: 'x' });
    const scope = text.slice(text.indexOf('WITH scope AS'), text.indexOf('sv AS ('));
    expect(scope).toContain('FROM apiome.browse_public_projects b');
    expect(scope).toContain('JOIN apiome.versions v ON v.id = b.latest_version_id');
    // A stale summary row must not expose a version since made private, unpublished or deleted (#7587).
    const join = scope.slice(scope.indexOf('JOIN apiome.versions v'), scope.indexOf('WHERE'));
    expect(join).toContain('v.published = true');
    expect(join).toContain("v.visibility = 'public'");
    expect(join).toContain('v.deleted_at IS NULL');
    expect(text).not.toContain('ROW_NUMBER() OVER (PARTITION BY');
    expect(text).not.toContain('version_rank');
  });

  it('scopes to every public version of the projects in range when all versions are asked for', () => {
    const { text } = build({ q: 'x', all: '1' });
    const scope = text.slice(text.indexOf('WITH scope AS'), text.indexOf('sv AS ('));
    expect(scope).toContain('JOIN apiome.versions v ON v.project_id = b.project_id');
    expect(scope).toContain("AND v.visibility = 'public'");
    expect(scope).toContain('AND v.published = true');
    expect(scope).toContain('AND v.deleted_at IS NULL');
    expect(scope).not.toContain('b.latest_version_id');
  });

  it('resolves org: and project: inside the scope, before any version is read (DBP-1.27)', () => {
    const { text, values } = build({ q: 'x org:acme project:payments format:openapi' });
    const scope = text.slice(text.indexOf('WITH scope AS'), text.indexOf('sv AS ('));
    const sv = text.slice(text.indexOf('sv AS ('), text.indexOf('hits AS ('));
    expect(values).toContainEqual(['acme']);
    expect(values).toContainEqual(['payments']);
    // The owner filters sit on the tenant and project rows of the scope itself…
    expect(scope).toContain('(t.slug = ANY(');
    expect(scope).toContain('OR LOWER(t.name) = ANY(');
    expect(scope).toContain('(p.slug = ANY(');
    // …and only the filters that depend on the version are applied afterwards.
    expect(sv).not.toContain('tenant_slug = ANY(');
    expect(sv).not.toContain('project_slug = ANY(');
    expect(sv).toContain('sc.source_format = ANY(');
  });

  it('applies the scope filters with array parameters', () => {
    const { text, values } = build({
      q: 'x org:acme project:payments version:2. format:openapi paradigm:rest tag:stable after:2026-01 before:2026-07',
    });
    expect(values).toContainEqual(['acme']);
    expect(values).toContainEqual(['payments']);
    expect(values).toContainEqual(['openapi']);
    expect(values).toContainEqual(['openapi-%']);
    expect(values).toContainEqual(['rest']);
    expect(values).toContainEqual(['stable']);
    expect(values).toContain('2026-01-01');
    expect(values).toContain('2026-07-01');
    expect(text).toContain('t.slug = ANY(');
    expect(text).toContain('sc.source_format LIKE ANY(');
    expect(text).toContain('FROM apiome.version_tags vt');
    expect(text).toContain('sc.published_at >= ');
    expect(text).toContain('sc.published_at < ');
    expect(text).toContain("sc.version_slug ILIKE");
  });

  it('applies method and path filters inside the operation member', () => {
    const { text, values } = build({ q: 'x method:GET path:/pets' });
    expect(values).toContainEqual(['GET']);
    expect(values).toContain('%/pets%');
    expect(text).toContain('UPPER(po.operation) = ANY(');
    expect(text).toContain('vp.pathname ILIKE');
    // Only the operation member runs, so no schema member is in the union.
    expect(text).not.toContain("'schema' AS hit_type");
  });

  /** The members that produce rows: the body of the `hits` CTE. */
  const rowsPart = (text: string) => text.slice(text.indexOf('hits AS ('), text.indexOf('kind_counts AS ('));
  /** The members that are only counted: the rest of the `kind_counts` CTE. */
  const countsPart = (text: string) => text.slice(text.indexOf('kind_counts AS ('), text.indexOf('page AS ('));

  it('produces rows for the requested kinds only, and only counts the others (DBP-1.27)', () => {
    const { text } = build({ q: 'x', scope: 'schemas' });
    // Schema and property hits are the rows…
    expect(rowsPart(text)).toContain("'schema' AS hit_type");
    expect(rowsPart(text)).toContain("'property' AS hit_type");
    expect(rowsPart(text)).not.toContain("'operation' AS hit_type");
    expect(rowsPart(text)).not.toContain('FROM apiome.path_operation');
    // …and the other kinds are run for their count alone, for the scope tabs.
    expect(countsPart(text)).toContain("SELECT 'operation'::text AS hit_type, COUNT(*)::int AS c FROM (");
    expect(countsPart(text)).toContain("SELECT 'organization'::text AS hit_type, COUNT(*)::int AS c FROM (");
    expect(text).not.toContain('hits_all');
    expect(text).toContain('FROM kind_counts kc), \'[]\'::json) AS kind_facets');
    expect(text).toContain('(SELECT COALESCE(SUM(kc.c), 0)::int FROM kind_counts kc) AS total_all_kinds');
  });

  it('runs only the requested kinds when the caller already has the other counts', () => {
    const request = resolveSearchRequest({ q: 'x', scope: 'schemas', page: '2' });
    const all = buildCatalogSearchSql(request)!;
    const lean = buildCatalogSearchSql(request, { facets: false, otherKindCounts: false })!;
    expect(countsPart(lean.text)).not.toContain("'operation'::text AS hit_type");
    expect(lean.text).not.toContain('FROM apiome.path_operation');
    expect(lean.text).not.toContain('FROM apiome.version_changelogs');
    expect(lean.text.length).toBeLessThan(all.text.length);
    // The page's own kinds still run and are still counted.
    expect(rowsPart(lean.text)).toContain("'schema' AS hit_type");
    expect(countsPart(lean.text)).toContain('SELECT hit_type, COUNT(*)::int AS c FROM hits GROUP BY 1');
  });

  it('caps every kind on its own, so a broad term cannot drop a kind (DBP-1.27)', () => {
    const { text, values } = build({ q: 'x' });
    const cap = `$${values.indexOf(SEARCH_KIND_CAP) + 1}`;
    expect(values.filter((v) => v === SEARCH_KIND_CAP)).toHaveLength(1);
    // One capped sub-select per kind — twelve of them — and no cap on their union.
    // Each cap is ordered, so it keeps the best matches and the same ones on every page (#7600).
    const members = rowsPart(text).split(`) member ORDER BY rank DESC, hit_id ASC LIMIT ${cap})`);
    expect(members).toHaveLength(HIT_KINDS.length + 1);
    for (const kind of HIT_KINDS) expect(rowsPart(text)).toContain(`'${kind}' AS hit_type`);
    expect(rowsPart(text)).not.toMatch(/\) members\s+LIMIT/);
    // A kind that is only counted is capped the same way.
    const counted = build({ q: 'x', scope: 'schemas' });
    const countedCap = `$${counted.values.indexOf(SEARCH_KIND_CAP) + 1}`;
    expect(countsPart(counted.text).split(`LIMIT ${countedCap}) other`).length).toBeGreaterThan(5);
  });

  it('pages with the request\'s page size and offset', () => {
    const { values } = build({ q: 'x', page: '3' });
    expect(values).toContain(25);
    expect(values).toContain(50);
  });

  it('ranks with exact / prefix / contains tiers plus the kind weight', () => {
    const { text, values } = build({ q: 'Pet Store' });
    expect(values).toContain('pet store');
    expect(values).toContain('pet store%');
    expect(values).toContain('%pet store%');
    expect(text).toMatch(/THEN 100\s+WHEN LOWER\(sv\.project_name\) LIKE/);
    expect(text).toContain('GREATEST(10,');
  });

  it('uses the kind weight alone when there is nothing to rank by', () => {
    const { text } = build({ method: 'DELETE' });
    expect(text).toContain('8 AS rank');
    expect(text).not.toContain('GREATEST(10,');
  });

  it('orders per sort mode', () => {
    expect(orderBySql('relevance')).toBe('rank DESC, published_at DESC NULLS LAST, title ASC, hit_id ASC');
    expect(orderBySql('newest')).toBe('published_at DESC NULLS LAST, rank DESC, title ASC, hit_id ASC');
    expect(orderBySql('oldest')).toBe('published_at ASC NULLS LAST, rank DESC, title ASC, hit_id ASC');
    expect(orderBySql('name')).toBe('LOWER(name_key) ASC, rank DESC, published_at DESC NULLS LAST, hit_id ASC');
    expect(build({ q: 'x', sort: 'name' }).text).toContain('ORDER BY LOWER(name_key) ASC');
  });

  it.each(SEARCH_SORTS)('breaks every tie of the %s sort by hit_id, so pages never overlap (RCB-21, #7600)', (sort) => {
    const { text } = build({ q: 'id', sort, page: '2' });
    const page = text.slice(text.indexOf('page AS ('), text.indexOf('page_facts AS ('));
    expect(page).toMatch(/, hit_id ASC\) AS ord/);
    expect(page).toMatch(/, hit_id ASC\s+LIMIT/);
  });

  it('reuses a parameter slot for a repeated value', () => {
    const { values } = build({ q: 'pet' });
    expect(values.filter((v) => v === '%pet%')).toHaveLength(1);
  });

  it('never interpolates user text into the statement', () => {
    const { text } = build({ q: `pet'); DROP TABLE apiome.versions; --` });
    expect(text).not.toContain('DROP TABLE');
  });
});

describe('change member (BDX-1.4)', () => {
  it('joins the classified changelog through the scope and unnests its entries', () => {
    const { text } = build({ q: 'status' });
    expect(text).toContain("'change' AS hit_type");
    expect(text).toContain('ON vc.published_revision_id = sv.version_pk AND ' + publicChangelogBaselineGate('vc'));
    expect(text).toContain('jsonb_array_elements(');
    expect(text).toContain('WITH ORDINALITY AS e(entry, ord)');
  });

  it('leaves out changes whose baseline is not a public version (RCB-1, #7580)', () => {
    const { text } = build({ q: 'status' });
    expect(text).toContain("blg.visibility = 'public'");
    expect(text).toContain('vc.baseline_revision_id IS NULL');
  });

  it('contributes nothing (and does not fail) for a payload without an entries array', () => {
    const { text } = build({ q: 'status' });
    // The inner join drops versions with no row; the typeof guard turns a missing or non-array
    // `entries` (initial publication, failed run) into an empty set instead of an error.
    expect(text).toContain("CASE WHEN jsonb_typeof(vc.changelog_json -> 'entries') = 'array'");
    expect(text).toContain("ELSE '[]'::jsonb END");
  });

  it('folds unknown severities into docs-only and projects a severity column on every member', () => {
    const { text } = build({ q: 'x' });
    expect(text).toContain("IN ('breaking', 'non-breaking')");
    expect(text).toContain("ELSE 'docs-only' END AS severity");
    expect(text.match(/NULL::text AS severity/g)?.length).toBe(HIT_KINDS.length - 1);
    expect(text).toContain('AS severity_facets');
  });

  it('matches the summary, pointer (escaped and not), path group, rule and change kind', () => {
    const { text } = build({ q: 'status' });
    expect(text).toContain(
      "concat_ws(' ', COALESCE(ch.summary::text, ''), COALESCE(ch.pointer::text, ''), COALESCE(ch.pointer_text::text, ''), COALESCE(ch.path_group_text::text, ''), COALESCE(ch.rule_id::text, ''), COALESCE(ch.change_kind::text, ''))"
    );
    expect(text).toContain("replace(replace(COALESCE(e.entry ->> 'pointer', ''), '~1', '/'), '~0', '~') AS pointer_text");
    // The hit shows the stored pointer, the same string the Changes tab prints.
    expect(text).toContain("NULLIF(ch.pointer, '') AS subtitle");
  });

  it('ranks severity first and text second', () => {
    const { text } = build({ q: 'status' });
    expect(text).toContain("CASE ch.severity WHEN 'breaking' THEN 60");
    expect(text).toContain("WHEN 'non-breaking' THEN 30");
    expect(text).toMatch(/\+ \(GREATEST\(10, [\s\S]*?\)\) \/ 4\) AS rank/);
    // Without words, the severity bonus plus the kind weight alone orders.
    expect(build({ q: 'type:change' }).text).toMatch(/ELSE 0 END \+ 1\) AS rank/);
  });

  it('applies a severity filter and narrows the run to change hits', () => {
    const query = 'severity:breaking status after:2026';
    expect(applicableKinds(resolveSearchRequest({ q: query }))).toEqual(['change']);
    const { text, values } = build({ q: query });
    expect(values).toContainEqual(['breaking']);
    expect(values).toContain('2026-01-01');
    expect(values).toContain('%status%');
    const slot = `$${values.findIndex((v) => JSON.stringify(v) === '["breaking"]') + 1}`;
    expect(text).toContain(`ch.severity = ANY(${slot}::text[])`);
    expect(text).toContain('sc.published_at >= ');
    expect(text).not.toContain("'operation' AS hit_type");
  });

  it('does not run when a severity filter meets a kind that carries none', () => {
    expect(buildCatalogSearchSql(resolveSearchRequest({ q: 'severity:breaking method:GET' }))).toBeNull();
    expect(buildCatalogSearchSql(resolveSearchRequest({ q: 'severity:breaking', scope: 'schemas' }))).toBeNull();
  });

  it('selects the kind with type:change and its aliases', () => {
    expect(resolveSearchRequest({ q: 'type:change' }).kinds).toEqual(['change']);
    expect(resolveSearchRequest({ q: 'type:changelog' }).kinds).toEqual(['change']);
  });
});

describe('project hit facts (BDX-2.2)', () => {
  it('joins the card facts to the page rows only, keyed to the project hit\'s version', () => {
    const { text } = build({ q: 'payments' });
    const pageFacts = text.slice(text.indexOf('page_facts AS ('));
    expect(pageFacts).toContain('FROM page pg');
    expect(pageFacts).toContain("pg.hit_type = 'project'");
    expect(pageFacts).toContain("pg.hit_id = 'project:' || sv.project_id::text");
    expect(pageFacts).toContain('WHERE f_v.id = fv.version_pk');
    expect(pageFacts).toContain('to_jsonb(cf) AS facts');
    expect(text).toContain("json_agg(to_jsonb(pf) - 'ord' ORDER BY pf.ord) FROM page_facts pf");
  });
});

describe('API product hits (APX-1.3)', () => {
  it('searches portal products by name, slug and summary, never private ones', () => {
    const { text } = build({ q: 'payments' });
    expect(text).toContain("'product' AS hit_type");
    expect(text).toContain('FROM apiome.api_products ap');
    expect(text).toContain("ap.visibility = 'portal'");
    expect(text).toContain("ap.state IN ('published', 'deprecated')");
    expect(text).toContain('ap.deleted_at IS NULL');
    expect(text).not.toContain('billing_ref');
  });

  it('only finds products in tenants that are in scope, so the org filter applies', () => {
    const { text } = build({ q: 'payments org:acme' });
    expect(text).toContain('SELECT DISTINCT tenant_pk, tenant_slug, tenant_name FROM sv');
  });

  it('drops products when a filter only a version can honour is set', () => {
    for (const q of ['x project:pay', 'x version:2', 'x format:openapi', 'x tag:beta', 'x after:2026-01-01']) {
      expect(applicableKinds(resolveSearchRequest({ q }))).not.toContain('product');
    }
    expect(applicableKinds(resolveSearchRequest({ q: 'x org:acme' }))).toContain('product');
  });

  it('lists products in the Projects & orgs tab', () => {
    expect(resolveSearchRequest({ q: 'x', scope: 'catalog' }).kinds).toContain('product');
    expect(resolveSearchRequest({ q: 'type:product x' }).kinds).toEqual(['product']);
    expect(resolveSearchRequest({ q: 'type:products x' }).kinds).toEqual(['product']);
  });
});

describe('interim limits until the full-text index exists (DBP-1.16)', () => {
  it('never casts a stored JSON document to text to search it', () => {
    const { text } = build({ q: 'order' });
    // Every haystack is a concat_ws(...) of COALESCE(<column>::text, '') pieces.
    const haystacks = text.match(/concat_ws\(' ', [^\n]*/g) ?? [];
    expect(haystacks.length).toBeGreaterThan(0);
    for (const haystack of haystacks) {
      for (const column of [
        'c.schema',
        'cp.data',
        'spp.data',
        'spr.data',
        'spr.inline_schema',
        'sprc.inline_schema',
        'sprc.examples',
        'sprbc.inline_schema',
        'sprbc.examples',
        'pod.metadata',
        'po.metadata',
      ]) {
        expect(haystack).not.toContain(`COALESCE(${column}::text`);
      }
    }
  });

  it('still searches names, summaries and descriptions', () => {
    const { text } = build({ q: 'order' });
    expect(text).toContain("COALESCE(c.name::text, ''), COALESCE(c.description::text, '')");
    expect(text).toContain("COALESCE(pod.summary::text, ''), COALESCE(pod.description::text, ''), COALESCE(pod.operation_id::text, '')");
    expect(text).toContain("COALESCE(cp.name::text, ''), COALESCE(cp.description::text, '')");
  });

  it('computes the filter facets by default', () => {
    const { text } = build({ q: 'order' });
    expect(text).toContain('FROM hits GROUP BY 1, 2) x), \'[]\'::json) AS org_facets');
    expect(text).toContain('AS project_facets');
  });

  it('skips the filter facet aggregates when asked, and keeps the totals, kind counts and rows', () => {
    const request = resolveSearchRequest({ q: 'order', page: '2' });
    const withFacets = buildCatalogSearchSql(request);
    const without = buildCatalogSearchSql(request, { facets: false });
    if (!withFacets || !without) throw new Error('expected statements');
    for (const column of ['org_facets', 'method_facets', 'format_facets', 'paradigm_facets', 'severity_facets', 'project_facets']) {
      expect(without.text).toContain(`'[]'::json AS ${column}`);
    }
    expect(without.text).not.toContain('FROM hits GROUP BY 1, 2');
    expect(without.text).toContain('AS total,');
    expect(without.text).toContain('AS total_all_kinds,');
    expect(without.text).toContain('AS kind_facets');
    expect(without.text).toContain('AS rows');
    // The same parameters either way: skipping facets changes no bound value.
    expect(without.values).toEqual(withFacets.values);
  });
});
