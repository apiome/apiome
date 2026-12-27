/**
 * The catalog search SQL, built from a {@link SearchRequest}.
 *
 * One statement, one round trip. A `scope` CTE picks the published public versions in play (each
 * project's latest unless the visitor asked for every version, then narrowed by the organization,
 * project, format, paradigm, tag and date filters). One union member per *kind* joins that scope to
 * the normalized model — operations, schemas, properties, parameters, bodies, responses, version
 * notes, tags, projects, organizations, classified changelog entries — and projects it onto one common row shape with a text
 * match predicate and a relevance rank. The tail of the statement counts, facets and pages those
 * rows in SQL, and returns everything as one row of JSON columns.
 *
 * Why not Postgres full-text search: the tsvector/GIN index over the normalized model is BDX-1.1
 * (#6285), which has not landed. Until it does this is substring matching (`ILIKE`) on a bounded
 * public corpus, the same contract the previous search had — but ranked, filtered, faceted and
 * paged. The builder is pure so the shape of the statement is unit-tested without a database;
 * `lib/db/search.ts` runs it.
 *
 * Interim limits until that index exists (DBP-1.16, #7199):
 *
 * - **Words match names, summaries and descriptions — not stored JSON.** The haystacks used to cast
 *   JSONB columns (`schema`, `data`, `metadata`, inline schemas, examples) to text for every row in
 *   scope, which detoasted and re-serialized each document per search. They are no longer searched;
 *   a snippet may still *show* a schema when a row has no description.
 * - **Facets are computed when asked for** ({@link CatalogSearchSqlOptions.facets}). The runner
 *   asks on the first page and reuses those counts for the following pages of the same search.
 * - **The palette's suggestions use a different statement** (`./suggestSql.ts`): names only,
 *   index-driven, capped per kind.
 */

import { cardFactsJoinSql } from '../cardFacts';
import { LIVE_TENANT_GATES, PUBLIC_VERSION_ROW_GATES, publicChangelogBaselineGate } from '../db/gates';
import { PORTAL_PRODUCT_ROW_GATES } from '../products/sql';
import { HIT_KIND_WEIGHT, type HitKind } from './kinds';
import type { SearchRequest } from './params';
import { SEVERITY_RANK_BONUS } from './severity';

/** A parameterized statement for `pg`. */
export interface SqlStatement {
  text: string;
  values: unknown[];
}

/**
 * Hits of one kind past this many are not counted or paged; the UI says "more than N" and asks for
 * a narrower query.
 *
 * The cap is per kind (DBP-1.27, #7210). It used to be one cap of 5,000 on the union of all twelve
 * kinds, taken before ranking, so a broad term could fill it with properties and drop every
 * organization, project and operation that matched. Each kind now keeps up to its own cap.
 */
export const SEARCH_KIND_CAP = 1000;

/** The public gate, for a version `v` of a project `p` of a tenant `t`. */
export const PUBLIC_VERSION_GATES = `v.published = true
      AND v.visibility = 'public'
      AND ${LIVE_TENANT_GATES}
      AND p.deleted_at IS NULL AND p.enabled IS TRUE
      AND v.enabled IS TRUE
      AND v.deleted_at IS NULL`;

/** Escape `%`, `_` and `\` so a value is matched literally inside an ILIKE pattern. */
export function escapeLikePattern(raw: string): string {
  return raw.replace(/\\/g, '\\\\').replace(/%/g, '\\%').replace(/_/g, '\\_');
}

/** Kinds whose rows hang off a path, and so can honour a `path:` filter. */
const PATH_KINDS: readonly HitKind[] = ['operation', 'parameter', 'request_body', 'response'];

/** Kinds that carry an HTTP method, and so can honour a `method:` filter. */
const METHOD_KINDS: readonly HitKind[] = ['operation'];

/** Kinds that carry a changelog severity, and so can honour a `severity:` filter. */
const SEVERITY_KINDS: readonly HitKind[] = ['change'];

/**
 * Kinds that are not versions of a project (API products, APX-1.3), and so cannot honour a filter
 * that narrows by project, version, format, paradigm, tag or publish date.
 */
const UNVERSIONED_KINDS: readonly HitKind[] = ['product'];

/** Whether a request narrows by something only a project version carries. */
export function hasVersionFilters(request: SearchRequest): boolean {
  return (
    request.projects.length > 0 ||
    request.versions.length > 0 ||
    request.formats.length > 0 ||
    request.paradigms.length > 0 ||
    request.tags.length > 0 ||
    Boolean(request.after) ||
    Boolean(request.before)
  );
}

/**
 * A small parameter registry: every value becomes `$n`, and repeated values reuse their slot so
 * the ten union members do not bind the same pattern ten times.
 *
 * PostgreSQL gives each `$n` one type, so a slot is reused only for the same value *and* type: the
 * text `2026-01-01` and the date `2026-01-01` are two parameters (RCB-22, #7601).
 */
export class Params {
  readonly values: unknown[] = [];
  private readonly index = new Map<string, string>();

  /**
   * Bind a value.
   *
   * @param value - The value.
   * @param sqlType - The SQL type the statement casts the slot to; leave it out for text patterns,
   *   text arrays and limits, whose slots never meet.
   * @returns The value's `$n`.
   */
  add(value: unknown, sqlType: 'date' | '' = ''): string {
    const key = typeof value === 'string' ? `s:${sqlType}:${value}` : `j:${sqlType}:${JSON.stringify(value)}`;
    const hit = this.index.get(key);
    if (hit) return hit;
    this.values.push(value);
    const slot = `$${this.values.length}`;
    this.index.set(key, slot);
    return slot;
  }
}

/**
 * The text-match predicate for one haystack expression: every term and phrase must appear, no
 * negated token may. Returns `TRUE` when the query has no text.
 */
function textPredicate(haystack: string, request: SearchRequest, params: Params): string {
  const clauses: string[] = [];
  for (const needle of [...request.parsed.terms, ...request.parsed.phrases]) {
    clauses.push(`${haystack} ILIKE ${params.add(`%${escapeLikePattern(needle)}%`)} ESCAPE '\\'`);
  }
  for (const needle of request.parsed.negated) {
    clauses.push(`NOT (${haystack} ILIKE ${params.add(`%${escapeLikePattern(needle)}%`)} ESCAPE '\\')`);
  }
  return clauses.length > 0 ? `(${clauses.join('\n          AND ')})` : 'TRUE';
}

/**
 * The text score of a row: the best of an exact (100) / prefix (70) / contains (45) match of the
 * whole query on each of the given expressions, floored at 10.
 *
 * @returns The SQL expression, or null when the query has no words or phrases to score by.
 */
export function textScoreExpr(exprs: string[], request: SearchRequest, params: Params): string | null {
  const needles = [...request.parsed.phrases, ...request.parsed.terms];
  if (needles.length === 0) return null;
  const full = needles.join(' ').toLowerCase();
  const exact = params.add(full);
  const prefix = params.add(`${escapeLikePattern(full)}%`);
  const contains = params.add(`%${escapeLikePattern(full)}%`);
  const cases = exprs.map(
    (e) =>
      `CASE WHEN LOWER(${e}) = ${exact} THEN 100
            WHEN LOWER(${e}) LIKE ${prefix} ESCAPE '\\' THEN 70
            WHEN ${e} ILIKE ${contains} ESCAPE '\\' THEN 45
            ELSE 0 END`
  );
  // Several words that each appear but never as one string still matched every word (the text
  // predicate guarantees that), so the floor is 10, not 0.
  return `GREATEST(10, ${cases.join(', ')})`;
}

/**
 * The relevance rank for a member: its text score (see {@link textScoreExpr}) plus the kind's
 * weight. With no text to rank by, the weight alone orders.
 */
export function rankExpr(kind: HitKind, exprs: string[], request: SearchRequest, params: Params): string {
  const weight = HIT_KIND_WEIGHT[kind];
  const score = textScoreExpr(exprs, request, params);
  return score ? `(${score} + ${weight})` : `${weight}`;
}

/** `concat_ws(' ', a, b, c)` with NULL-safe pieces. */
function haystack(...columns: string[]): string {
  return `concat_ws(' ', ${columns.map((c) => `COALESCE(${c}::text, '')`).join(', ')})`;
}

/** The common SELECT list every member must produce, in this order. */
export const HIT_COLUMNS = [
  'hit_id',
  'hit_type',
  'tenant_slug',
  'tenant_name',
  'project_slug',
  'project_name',
  'version_slug',
  'published_at',
  'title',
  'snippet',
  'subtitle',
  'method',
  'path',
  'anchor_key',
  'source_format',
  'paradigm',
  'rank',
  'name_key',
  'severity',
] as const;

interface MemberArgs {
  request: SearchRequest;
  params: Params;
}

type MemberBuilder = (args: MemberArgs) => string;

const organizationMember: MemberBuilder = ({ request, params }) => `
      SELECT 'org:' || sv.tenant_pk::text AS hit_id,
             'organization' AS hit_type,
             sv.tenant_slug, sv.tenant_name,
             NULL::text AS project_slug, NULL::text AS project_name, NULL::text AS version_slug,
             MAX(sv.published_at) AS published_at,
             sv.tenant_name AS title,
             LEFT(COALESCE(NULLIF(TRIM(sv.tenant_description), ''),
                  'Publishes ' || COUNT(DISTINCT sv.project_id) || ' public project' ||
                  CASE WHEN COUNT(DISTINCT sv.project_id) = 1 THEN '' ELSE 's' END), 400) AS snippet,
             '/' || sv.tenant_slug AS subtitle,
             NULL::text AS method, NULL::text AS path, NULL::text AS anchor_key,
             NULL::text AS source_format, NULL::text AS paradigm,
             ${rankExpr('organization', ['sv.tenant_name', 'sv.tenant_slug'], request, params)} AS rank,
             sv.tenant_name AS name_key,
             NULL::text AS severity
      FROM sv
      WHERE ${textPredicate(haystack('sv.tenant_name', 'sv.tenant_slug', 'sv.tenant_description'), request, params)}
      GROUP BY sv.tenant_pk, sv.tenant_slug, sv.tenant_name, sv.tenant_description`;

/**
 * API products on the portal (APX-1.3, #6100): one hit per `portal` product that is published or
 * deprecated, in a tenant that has a version in scope (so the organization filter applies). The
 * product slug rides in `anchor_key`, which `hitHref` turns into the product page link.
 */
const productMember: MemberBuilder = ({ request, params }) => `
      SELECT 'product:' || ap.id::text AS hit_id,
             'product' AS hit_type,
             st.tenant_slug, st.tenant_name,
             NULL::text AS project_slug, NULL::text AS project_name, NULL::text AS version_slug,
             ap.updated_at AS published_at,
             ap.name AS title,
             LEFT(COALESCE(NULLIF(TRIM(ap.summary), ''), 'API product of ' || st.tenant_name), 400) AS snippet,
             st.tenant_name || ' · API product' AS subtitle,
             NULL::text AS method, NULL::text AS path, ap.slug AS anchor_key,
             NULL::text AS source_format, NULL::text AS paradigm,
             ${rankExpr('product', ['ap.name', 'ap.slug'], request, params)} AS rank,
             ap.name AS name_key,
             NULL::text AS severity
      FROM apiome.api_products ap
      JOIN (SELECT DISTINCT tenant_pk, tenant_slug, tenant_name FROM sv) st ON st.tenant_pk = ap.tenant_id
      WHERE ${PORTAL_PRODUCT_ROW_GATES}
        AND ${textPredicate(haystack('ap.name', 'ap.slug', 'ap.summary'), request, params)}`;

const projectMember: MemberBuilder = ({ request, params }) => `
      SELECT 'project:' || sv.project_id::text AS hit_id,
             'project' AS hit_type,
             sv.tenant_slug, sv.tenant_name,
             sv.project_slug, sv.project_name,
             (array_agg(sv.version_slug ORDER BY sv.published_at DESC NULLS LAST))[1] AS version_slug,
             MAX(sv.published_at) AS published_at,
             sv.project_name AS title,
             LEFT(COALESCE(NULLIF(TRIM(sv.project_description), ''), 'Project in ' || sv.tenant_name), 400) AS snippet,
             sv.tenant_name || ' · ' || COUNT(*) || CASE WHEN COUNT(*) = 1 THEN ' version' ELSE ' versions' END AS subtitle,
             NULL::text AS method, NULL::text AS path, NULL::text AS anchor_key,
             MAX(NULLIF(sv.source_format, '')) AS source_format,
             MAX(NULLIF(sv.paradigm, '')) AS paradigm,
             ${rankExpr('project', ['sv.project_name', 'sv.project_slug'], request, params)} AS rank,
             sv.project_name AS name_key,
             NULL::text AS severity
      FROM sv
      WHERE ${textPredicate(haystack('sv.project_name', 'sv.project_slug', 'sv.project_description', 'sv.tenant_name'), request, params)}
      GROUP BY sv.project_id, sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.project_description`;

const versionMember: MemberBuilder = ({ request, params }) => `
      SELECT 'version:' || sv.version_pk::text AS hit_id,
             'version' AS hit_type,
             sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
             sv.published_at,
             sv.project_name || ' v' || sv.version_slug AS title,
             LEFT(COALESCE(NULLIF(TRIM(v.description), ''), NULLIF(TRIM(v.change_log), ''),
                  NULLIF(TRIM(v.commit_message), ''), 'Published version'), 400) AS snippet,
             'Version notes' AS subtitle,
             NULL::text AS method, NULL::text AS path, NULL::text AS anchor_key,
             NULLIF(sv.source_format, '') AS source_format, NULLIF(sv.paradigm, '') AS paradigm,
             ${rankExpr('version', ['sv.version_slug', 'sv.project_name'], request, params)} AS rank,
             sv.project_name || ' ' || sv.version_slug AS name_key,
             NULL::text AS severity
      FROM sv
      JOIN apiome.versions v ON v.id = sv.version_pk
      WHERE ${textPredicate(haystack('sv.version_slug', 'v.description', 'v.change_log', 'v.commit_message'), request, params)}`;

const tagMember: MemberBuilder = ({ request, params }) => `
      SELECT 'tag:' || vt.id::text AS hit_id,
             'tag' AS hit_type,
             sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
             sv.published_at,
             vt.name AS title,
             LEFT(COALESCE(NULLIF(TRIM(vt.message), ''), 'Tag on ' || sv.project_name || ' v' || sv.version_slug), 400) AS snippet,
             'Tag · v' || sv.version_slug AS subtitle,
             NULL::text AS method, NULL::text AS path, NULL::text AS anchor_key,
             NULLIF(sv.source_format, '') AS source_format, NULLIF(sv.paradigm, '') AS paradigm,
             ${rankExpr('tag', ['vt.name'], request, params)} AS rank,
             vt.name AS name_key,
             NULL::text AS severity
      FROM sv
      JOIN apiome.version_tags vt ON vt.version_id = sv.version_pk
      WHERE ${textPredicate(haystack('vt.name', 'vt.message'), request, params)}`;

/** The method / path filters an operation-ish member applies, or `TRUE`. */
export function pathFilters(request: SearchRequest, params: Params, withMethod: boolean): string {
  const clauses: string[] = [];
  if (withMethod && request.methods.length > 0) {
    clauses.push(`UPPER(po.operation) = ANY(${params.add(request.methods)}::text[])`);
  }
  for (const fragment of request.paths) {
    clauses.push(`vp.pathname ILIKE ${params.add(`%${escapeLikePattern(fragment)}%`)} ESCAPE '\\'`);
  }
  return clauses.length > 0 ? clauses.join('\n        AND ') : 'TRUE';
}

const operationMember: MemberBuilder = ({ request, params }) => `
      SELECT 'op:' || po.id::text AS hit_id,
             'operation' AS hit_type,
             sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
             sv.published_at,
             COALESCE(NULLIF(TRIM(pod.summary), ''), UPPER(po.operation) || ' ' || vp.pathname) AS title,
             LEFT(COALESCE(NULLIF(TRIM(pod.description), ''), NULLIF(TRIM(pod.operation_id), ''), ''), 400) AS snippet,
             UPPER(po.operation) || ' ' || vp.pathname AS subtitle,
             UPPER(po.operation) AS method, vp.pathname AS path, NULL::text AS anchor_key,
             NULLIF(sv.source_format, '') AS source_format, NULLIF(sv.paradigm, '') AS paradigm,
             ${rankExpr('operation', ['vp.pathname', 'pod.summary', 'pod.operation_id', "UPPER(po.operation) || ' ' || vp.pathname"], request, params)} AS rank,
             vp.pathname AS name_key,
             NULL::text AS severity
      FROM sv
      JOIN apiome.version_path vp ON vp.version_id = sv.version_pk
      JOIN apiome.path_operation po ON po.version_path_id = vp.id
      LEFT JOIN apiome.path_operation_description pod ON pod.path_operation_id = po.id
      WHERE ${pathFilters(request, params, true)}
        AND ${textPredicate(haystack('vp.pathname', 'po.operation', 'pod.summary', 'pod.description', 'pod.operation_id'), request, params)}`;

const parameterMember: MemberBuilder = ({ request, params }) => `
      SELECT 'param:' || spp.id::text AS hit_id,
             'parameter' AS hit_type,
             sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
             sv.published_at,
             spp.name AS title,
             LEFT(COALESCE(NULLIF(TRIM(spp.summary), ''), NULLIF(TRIM(spp.description), ''), spp.data::text, ''), 400) AS snippet,
             spp.in_location || ' parameter · ' || vp.pathname AS subtitle,
             NULL::text AS method, vp.pathname AS path, NULL::text AS anchor_key,
             NULLIF(sv.source_format, '') AS source_format, NULLIF(sv.paradigm, '') AS paradigm,
             ${rankExpr('parameter', ['spp.name'], request, params)} AS rank,
             spp.name AS name_key,
             NULL::text AS severity
      FROM sv
      JOIN apiome.version_path vp ON vp.version_id = sv.version_pk
      JOIN apiome.shared_path_parameter spp ON spp.version_path_id = vp.id
      WHERE ${pathFilters(request, params, false)}
        AND ${textPredicate(haystack('spp.name', 'spp.summary', 'spp.description'), request, params)}`;

const requestBodyMember: MemberBuilder = ({ request, params }) => `
      SELECT 'body:' || sprb.id::text AS hit_id,
             'request_body' AS hit_type,
             sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
             sv.published_at,
             sprb.name AS title,
             LEFT(COALESCE(NULLIF(TRIM(sprb.description), ''), string_agg(DISTINCT sprbc.media_type, ', '), ''), 400) AS snippet,
             'Request body · ' || vp.pathname AS subtitle,
             NULL::text AS method, vp.pathname AS path, NULL::text AS anchor_key,
             NULLIF(sv.source_format, '') AS source_format, NULLIF(sv.paradigm, '') AS paradigm,
             ${rankExpr('request_body', ['sprb.name'], request, params)} AS rank,
             sprb.name AS name_key,
             NULL::text AS severity
      FROM sv
      JOIN apiome.version_path vp ON vp.version_id = sv.version_pk
      JOIN apiome.shared_path_request_body sprb ON sprb.version_path_id = vp.id
      LEFT JOIN apiome.shared_path_request_body_content sprbc ON sprbc.shared_path_request_body_id = sprb.id
      WHERE ${pathFilters(request, params, false)}
        AND ${textPredicate(haystack('sprb.name', 'sprb.description', 'sprbc.media_type'), request, params)}
      GROUP BY sprb.id, sprb.name, sprb.description, vp.pathname,
               sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
               sv.published_at, sv.source_format, sv.paradigm`;

const responseMember: MemberBuilder = ({ request, params }) => `
      SELECT 'resp:' || spr.id::text AS hit_id,
             'response' AS hit_type,
             sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
             sv.published_at,
             'HTTP ' || spr.status_code AS title,
             LEFT(COALESCE(NULLIF(TRIM(spr.description), ''), string_agg(DISTINCT sprc.media_type, ', '), ''), 400) AS snippet,
             'Response · ' || vp.pathname AS subtitle,
             NULL::text AS method, vp.pathname AS path, NULL::text AS anchor_key,
             NULLIF(sv.source_format, '') AS source_format, NULLIF(sv.paradigm, '') AS paradigm,
             ${rankExpr('response', ['spr.status_code::text', 'spr.description'], request, params)} AS rank,
             vp.pathname || ' ' || spr.status_code AS name_key,
             NULL::text AS severity
      FROM sv
      JOIN apiome.version_path vp ON vp.version_id = sv.version_pk
      JOIN apiome.shared_path_response spr ON spr.version_path_id = vp.id
      LEFT JOIN apiome.shared_path_response_content sprc ON sprc.shared_path_response_id = spr.id
      WHERE ${pathFilters(request, params, false)}
        AND ${textPredicate(haystack('spr.status_code', 'spr.description', 'sprc.media_type'), request, params)}
      GROUP BY spr.id, spr.status_code, spr.description, vp.pathname,
               sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
               sv.published_at, sv.source_format, sv.paradigm`;

const schemaMember: MemberBuilder = ({ request, params }) => `
      SELECT 'schema:' || c.id::text AS hit_id,
             'schema' AS hit_type,
             sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
             sv.published_at,
             c.name AS title,
             LEFT(COALESCE(NULLIF(TRIM(c.description), ''), c.schema::text, ''), 400) AS snippet,
             'Schema · v' || sv.version_slug AS subtitle,
             NULL::text AS method, NULL::text AS path, c.name AS anchor_key,
             NULLIF(sv.source_format, '') AS source_format, NULLIF(sv.paradigm, '') AS paradigm,
             ${rankExpr('schema', ['c.name'], request, params)} AS rank,
             c.name AS name_key,
             NULL::text AS severity
      FROM sv
      JOIN apiome.classes c ON c.version_id = sv.version_pk AND c.deleted_at IS NULL
      WHERE ${textPredicate(haystack('c.name', 'c.description'), request, params)}`;

const propertyMember: MemberBuilder = ({ request, params }) => `
      SELECT 'prop:' || cp.id::text AS hit_id,
             'property' AS hit_type,
             sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
             sv.published_at,
             c.name || '.' || cp.name AS title,
             LEFT(COALESCE(NULLIF(TRIM(cp.description), ''), cp.data::text, ''), 400) AS snippet,
             'Property of ' || c.name AS subtitle,
             NULL::text AS method, NULL::text AS path, c.name AS anchor_key,
             NULLIF(sv.source_format, '') AS source_format, NULLIF(sv.paradigm, '') AS paradigm,
             ${rankExpr('property', ['cp.name', "c.name || '.' || cp.name"], request, params)} AS rank,
             c.name || '.' || cp.name AS name_key,
             NULL::text AS severity
      FROM sv
      JOIN apiome.classes c ON c.version_id = sv.version_pk AND c.deleted_at IS NULL
      JOIN apiome.class_properties cp ON cp.class_id = c.id
      WHERE ${textPredicate(haystack('cp.name', 'cp.description'), request, params)}`;

/**
 * A JSON Pointer with its `~1` / `~0` escapes undone, so `path`-style words (`/orders`) match
 * `/paths/~1orders`. Matching only: hits display the stored pointer, as the *Changes* tab does.
 */
function unescapedPointer(expr: string): string {
  return `replace(replace(COALESCE(${expr}, ''), '~1', '/'), '~0', '~')`;
}

/**
 * Classified changelog entries (CTG-3.2): one hit per entry of `version_changelogs.changelog_json`
 * for every version in scope. A version with no classification row (or a row whose payload has no
 * `entries` array — initial publications, failed runs), or whose baseline is not public (#7580),
 * joins to nothing and contributes no hits.
 *
 * Unknown stored severities fold into `docs-only`, as the Changes tab does. Words match the summary,
 * the pointer and path group (escaped and unescaped), the rule id and the change kind. The rank puts severity
 * first and text second: a tier bonus ({@link SEVERITY_RANK_BONUS}, 30 apart) plus a quarter of the
 * text score (at most 25), so a weak match on a breaking entry still outranks an exact match on a
 * non-breaking one.
 */
const changeMember: MemberBuilder = ({ request, params }) => {
  const score = textScoreExpr(['ch.summary', 'ch.pointer_text', 'ch.path_group_text'], request, params);
  const bonus = `CASE ch.severity WHEN 'breaking' THEN ${SEVERITY_RANK_BONUS.breaking}
                  WHEN 'non-breaking' THEN ${SEVERITY_RANK_BONUS['non-breaking']}
                  ELSE ${SEVERITY_RANK_BONUS['docs-only']} END`;
  const rank = `(${bonus} + ${HIT_KIND_WEIGHT.change}${score ? ` + (${score}) / 4` : ''})`;
  const severityFilter =
    request.severities.length > 0 ? `ch.severity = ANY(${params.add(request.severities)}::text[])` : 'TRUE';
  return `
      SELECT 'change:' || vc.id::text || ':' || e.ord::text AS hit_id,
             'change' AS hit_type,
             sv.tenant_slug, sv.tenant_name, sv.project_slug, sv.project_name, sv.version_slug,
             sv.published_at,
             COALESCE(NULLIF(TRIM(ch.summary), ''), NULLIF(ch.change_kind, ''), 'Change') AS title,
             LEFT(concat_ws(' · ', NULLIF(ch.change_kind, ''), NULLIF(ch.rule_id, '')), 400) AS snippet,
             NULLIF(ch.pointer, '') AS subtitle,
             NULL::text AS method, NULLIF(ch.pointer, '') AS path, NULL::text AS anchor_key,
             NULLIF(sv.source_format, '') AS source_format, NULLIF(sv.paradigm, '') AS paradigm,
             ${rank} AS rank,
             COALESCE(NULLIF(TRIM(ch.summary), ''), ch.pointer) AS name_key,
             ch.severity
      FROM sv
      JOIN apiome.version_changelogs vc
        ON vc.published_revision_id = sv.version_pk AND ${publicChangelogBaselineGate('vc')}
      CROSS JOIN LATERAL jsonb_array_elements(
        CASE WHEN jsonb_typeof(vc.changelog_json -> 'entries') = 'array'
             THEN vc.changelog_json -> 'entries' ELSE '[]'::jsonb END
      ) WITH ORDINALITY AS e(entry, ord)
      CROSS JOIN LATERAL (
        SELECT CASE WHEN e.entry ->> 'severity' IN ('breaking', 'non-breaking')
                    THEN e.entry ->> 'severity' ELSE 'docs-only' END AS severity,
               e.entry ->> 'summary' AS summary,
               e.entry ->> 'pointer' AS pointer,
               ${unescapedPointer("e.entry ->> 'pointer'")} AS pointer_text,
               ${unescapedPointer("e.entry ->> 'pathGroup'")} AS path_group_text,
               e.entry ->> 'ruleId' AS rule_id,
               e.entry ->> 'changeKind' AS change_kind
      ) ch
      WHERE ${severityFilter}
        AND ${textPredicate(haystack('ch.summary', 'ch.pointer', 'ch.pointer_text', 'ch.path_group_text', 'ch.rule_id', 'ch.change_kind'), request, params)}`;
};

const MEMBERS: Readonly<Record<HitKind, MemberBuilder>> = {
  organization: organizationMember,
  product: productMember,
  project: projectMember,
  version: versionMember,
  tag: tagMember,
  operation: operationMember,
  parameter: parameterMember,
  request_body: requestBodyMember,
  response: responseMember,
  schema: schemaMember,
  property: propertyMember,
  change: changeMember,
};

/**
 * The kinds a request can produce at all, regardless of the tab: a `method:` filter only means
 * something for operations, a `path:` filter only for path-attached rows, a `severity:` filter only
 * for changelog entries, and a project / version / format / paradigm / tag / date filter rules out
 * API products. Members outside this
 * set are not even run, so their facet counts are an honest zero.
 */
export function applicableKinds(request: SearchRequest): HitKind[] {
  let kinds: readonly HitKind[] = Object.keys(MEMBERS) as HitKind[];
  if (request.methods.length > 0) kinds = kinds.filter((k) => METHOD_KINDS.includes(k));
  if (request.paths.length > 0) kinds = kinds.filter((k) => PATH_KINDS.includes(k));
  if (request.severities.length > 0) kinds = kinds.filter((k) => SEVERITY_KINDS.includes(k));
  if (hasVersionFilters(request)) kinds = kinds.filter((k) => !UNVERSIONED_KINDS.includes(k));
  return [...kinds];
}

/** The SQL expressions {@link scopeFilters} filters on, so one filter list serves two statements. */
export interface ScopeColumns {
  /** The version's primary key. */
  versionPk: string;
  /** The version label (`1.2.0`). */
  versionSlug: string;
  publishedAt: string;
  tenantSlug: string;
  tenantName: string;
  projectSlug: string;
  projectName: string;
  /** The source format, lower-cased and trimmed (`''` when unknown). */
  sourceFormat: string;
  /** The paradigm, lower-cased and trimmed (`''` when unknown). */
  paradigm: string;
}

/** The columns of the `scope` CTE row aliased `sc`. */
const SCOPE_CTE_COLUMNS: ScopeColumns = {
  versionPk: 'sc.version_pk',
  versionSlug: 'sc.version_slug',
  publishedAt: 'sc.published_at',
  tenantSlug: 'sc.tenant_slug',
  tenantName: 'sc.tenant_name',
  projectSlug: 'sc.project_slug',
  projectName: 'sc.project_name',
  sourceFormat: 'sc.source_format',
  paradigm: 'sc.paradigm',
};

/**
 * The version-scope filters (everything that narrows which versions are searched), as a list of
 * predicates over the given columns. "Latest version only" is not in the list: each statement has
 * its own way to say it.
 *
 * @param request - The resolved request.
 * @param params - The statement's parameter registry.
 * @param cols - The expressions to filter on.
 * @returns The predicates, to be joined with `AND`; empty when the request narrows nothing.
 */
export function scopeFilterClauses(request: SearchRequest, params: Params, cols: ScopeColumns): string[] {
  return [...ownerFilterClauses(request, params, cols), ...versionFilterClauses(request, params, cols)];
}

/**
 * The scope filters that name an owner — `org:` and `project:` — as predicates over tenant and
 * project columns. They hold for every version of a project, so a statement can apply them before
 * it looks at any version.
 *
 * @param request - The resolved request.
 * @param params - The statement's parameter registry.
 * @param cols - The expressions to filter on (only the tenant and project ones are read).
 * @returns The predicates, to be joined with `AND`.
 */
export function ownerFilterClauses(
  request: SearchRequest,
  params: Params,
  cols: Pick<ScopeColumns, 'tenantSlug' | 'tenantName' | 'projectSlug' | 'projectName'>
): string[] {
  const clauses: string[] = [];
  if (request.orgs.length > 0) {
    const slot = params.add(request.orgs);
    clauses.push(`(${cols.tenantSlug} = ANY(${slot}::text[]) OR LOWER(${cols.tenantName}) = ANY(${slot}::text[]))`);
  }
  if (request.projects.length > 0) {
    const slot = params.add(request.projects);
    clauses.push(`(${cols.projectSlug} = ANY(${slot}::text[]) OR LOWER(${cols.projectName}) = ANY(${slot}::text[]))`);
  }
  return clauses;
}

/**
 * The scope filters that depend on the version itself: its label, format, paradigm, tags and
 * publish date.
 *
 * @param request - The resolved request.
 * @param params - The statement's parameter registry.
 * @param cols - The expressions to filter on (only the version ones are read).
 * @returns The predicates, to be joined with `AND`.
 */
export function versionFilterClauses(
  request: SearchRequest,
  params: Params,
  cols: Pick<ScopeColumns, 'versionPk' | 'versionSlug' | 'publishedAt' | 'sourceFormat' | 'paradigm'>
): string[] {
  const clauses: string[] = [];
  for (const fragment of request.versions) {
    clauses.push(`${cols.versionSlug} ILIKE ${params.add(`%${escapeLikePattern(fragment)}%`)} ESCAPE '\\'`);
  }
  if (request.formats.length > 0) {
    const exact = params.add(request.formats);
    const family = params.add(request.formats.map((f) => `${escapeLikePattern(f)}-%`));
    clauses.push(`(${cols.sourceFormat} = ANY(${exact}::text[]) OR ${cols.sourceFormat} LIKE ANY(${family}::text[]))`);
  }
  if (request.paradigms.length > 0) {
    clauses.push(`${cols.paradigm} = ANY(${params.add(request.paradigms)}::text[])`);
  }
  if (request.tags.length > 0) {
    clauses.push(`EXISTS (SELECT 1 FROM apiome.version_tags vt
                    WHERE vt.version_id = ${cols.versionPk} AND LOWER(vt.name) = ANY(${params.add(request.tags)}::text[]))`);
  }
  if (request.after) clauses.push(`${cols.publishedAt} >= ${params.add(request.after, 'date')}::date`);
  if (request.before) clauses.push(`${cols.publishedAt} < ${params.add(request.before, 'date')}::date`);
  return clauses;
}

/** The tenant and project columns of the `scope` CTE's own FROM clause (tenant `t`, project `p`). */
const SCOPE_OWNER_COLUMNS = {
  tenantSlug: 't.slug',
  tenantName: 't.name',
  projectSlug: 'p.slug',
  projectName: 'p.name',
};

/**
 * The `scope` CTE: the versions a search runs over.
 *
 * It starts from `apiome.browse_public_projects` (V431) — one row per public project — and applies
 * the `org:` / `project:` filters there, before any version is read (DBP-1.27). By default each
 * project contributes its latest version, which the summary row names, so the scope is one
 * primary-key lookup per project in range. It used to number every public version of the catalog
 * with `ROW_NUMBER()` on every search and filter afterwards. With `all=1` every public version of
 * the projects in range is in scope.
 *
 * @param request - The resolved request.
 * @param params - The statement's parameter registry.
 * @returns The CTE body.
 */
function scopeSql(request: SearchRequest, params: Params): string {
  const owner = ownerFilterClauses(request, params, SCOPE_OWNER_COLUMNS);
  const versionJoin = request.allVersions
    ? `JOIN apiome.versions v ON v.project_id = b.project_id
                             AND v.published = true
                             AND v.visibility = 'public'
                             AND v.enabled IS TRUE
                             AND v.deleted_at IS NULL`
    : `JOIN apiome.versions v ON v.id = b.latest_version_id
                             AND ${PUBLIC_VERSION_ROW_GATES}`;
  return `SELECT v.id AS version_pk,
             v.version_id AS version_slug,
             v.published_at,
             v.project_id,
             p.slug AS project_slug,
             p.name AS project_name,
             p.description AS project_description,
             t.id AS tenant_pk,
             t.slug AS tenant_slug,
             t.name AS tenant_name,
             t.description AS tenant_description,
             LOWER(TRIM(COALESCE(v.source_format, ''))) AS source_format,
             LOWER(TRIM(COALESCE(v.protocol, ''))) AS paradigm
      FROM apiome.browse_public_projects b
      JOIN apiome.tenants t ON t.id = b.tenant_id
      JOIN apiome.projects p ON p.id = b.project_id
      ${versionJoin}
      WHERE ${LIVE_TENANT_GATES}
        AND p.deleted_at IS NULL AND p.enabled IS TRUE${owner.map((clause) => `\n        AND ${clause}`).join('')}`;
}

/** The `sv` filter of the search statement: the scope filters that depend on the version. */
function scopeFilters(request: SearchRequest, params: Params): string {
  const clauses = versionFilterClauses(request, params, SCOPE_CTE_COLUMNS);
  return clauses.length > 0 ? clauses.join('\n      AND ') : 'TRUE';
}

/**
 * The ORDER BY for the page, per sort mode. Every page runs the statement again, so each mode ends in
 * the unique `hit_id`: without it PostgreSQL may order equal hits differently each time, and a page
 * would repeat or skip some (RCB-21, #7600).
 */
export function orderBySql(sort: SearchRequest['sort']): string {
  switch (sort) {
    case 'newest':
      return 'published_at DESC NULLS LAST, rank DESC, title ASC, hit_id ASC';
    case 'oldest':
      return 'published_at ASC NULLS LAST, rank DESC, title ASC, hit_id ASC';
    case 'name':
      return 'LOWER(name_key) ASC, rank DESC, published_at DESC NULLS LAST, hit_id ASC';
    case 'relevance':
    default:
      return 'rank DESC, published_at DESC NULLS LAST, title ASC, hit_id ASC';
  }
}

/** An empty JSON array, for a facet column that was not asked for. */
const NO_FACET = `'[]'::json`;

/** The filter-facet columns of the search statement, aggregated over the `hits` CTE. */
const FILTER_FACETS_SQL = `      COALESCE((SELECT json_agg(json_build_object('value', x.tenant_slug, 'label', x.tenant_name, 'count', x.c) ORDER BY x.c DESC, x.tenant_name)
                FROM (SELECT tenant_slug, tenant_name, COUNT(*)::int AS c FROM hits GROUP BY 1, 2) x), '[]'::json) AS org_facets,
      COALESCE((SELECT json_agg(json_build_object('value', x.method, 'count', x.c) ORDER BY x.c DESC, x.method)
                FROM (SELECT method, COUNT(*)::int AS c FROM hits WHERE method IS NOT NULL GROUP BY 1) x), '[]'::json) AS method_facets,
      COALESCE((SELECT json_agg(json_build_object('value', x.source_format, 'count', x.c) ORDER BY x.c DESC, x.source_format)
                FROM (SELECT source_format, COUNT(*)::int AS c FROM hits WHERE source_format IS NOT NULL GROUP BY 1) x), '[]'::json) AS format_facets,
      COALESCE((SELECT json_agg(json_build_object('value', x.paradigm, 'count', x.c) ORDER BY x.c DESC, x.paradigm)
                FROM (SELECT paradigm, COUNT(*)::int AS c FROM hits WHERE paradigm IS NOT NULL GROUP BY 1) x), '[]'::json) AS paradigm_facets,
      COALESCE((SELECT json_agg(json_build_object('value', x.severity, 'count', x.c) ORDER BY x.c DESC, x.severity)
                FROM (SELECT severity, COUNT(*)::int AS c FROM hits WHERE severity IS NOT NULL GROUP BY 1) x), '[]'::json) AS severity_facets,
      COALESCE((SELECT json_agg(json_build_object('tenant_slug', x.tenant_slug, 'tenant_name', x.tenant_name,
                                                  'project_slug', x.project_slug, 'project_name', x.project_name, 'count', x.c)
                                ORDER BY x.c DESC, x.project_name)
                FROM (SELECT tenant_slug, tenant_name, project_slug, project_name, COUNT(*)::int AS c
                      FROM hits WHERE project_slug IS NOT NULL
                      GROUP BY 1, 2, 3, 4 ORDER BY c DESC, project_name LIMIT 8) x), '[]'::json) AS project_facets,`;

/** The same columns, empty: what the statement returns when the facets were not asked for. */
const NO_FILTER_FACETS_SQL = `      ${NO_FACET} AS org_facets,
      ${NO_FACET} AS method_facets,
      ${NO_FACET} AS format_facets,
      ${NO_FACET} AS paradigm_facets,
      ${NO_FACET} AS severity_facets,
      ${NO_FACET} AS project_facets,`;

/** Options for {@link buildCatalogSearchSql}. */
export interface CatalogSearchSqlOptions {
  /**
   * Whether to compute the filter facets (organizations, methods, formats, paradigms, severities,
   * top projects). Default true. With false those columns come back as empty arrays; the totals,
   * the per-kind counts and the rows are unaffected.
   */
  facets?: boolean;
  /**
   * Whether to count the hits of the kinds the request did *not* ask for (the scope tabs show a
   * count per kind). Default true. With false only the requested kinds run at all, `kind_facets`
   * lists those kinds only and `total_all_kinds` equals `total`: the caller already has the other
   * counts (they are the same on every page of a search).
   */
  otherKindCounts?: boolean;
}

/**
 * Build the statement.
 *
 * @param request The resolved request (see `resolveSearchRequest`).
 * @param options See {@link CatalogSearchSqlOptions}.
 * @returns The statement, or `null` when no member can run (e.g. `scope=schemas method:GET`).
 */
export function buildCatalogSearchSql(request: SearchRequest, options: CatalogSearchSqlOptions = {}): SqlStatement | null {
  const withFacets = options.facets !== false;
  const params = new Params();
  const runnable = applicableKinds(request);
  if (runnable.length === 0 || !request.kinds.some((kind) => runnable.includes(kind))) return null;

  // DBP-1.27: only the kinds the request asks for produce rows. The others are run only to be
  // counted (for the scope tabs), and not at all when the caller already has those counts. Every
  // kind is capped on its own, so no kind can crowd another out. The cap is ordered (RCB-21, #7600):
  // it keeps the kind's best matches, and the same ones on every page.
  const scope = scopeSql(request, params);
  const svFilter = scopeFilters(request, params);
  const capSlot = params.add(SEARCH_KIND_CAP);
  const capped = (kind: HitKind) =>
    `      (SELECT ${HIT_COLUMNS.join(', ')} FROM (\n${MEMBERS[kind]({ request, params })}\n      ) member ORDER BY rank DESC, hit_id ASC LIMIT ${capSlot})`;
  const wanted = runnable.filter((kind) => request.kinds.includes(kind));
  const others = options.otherKindCounts === false ? [] : runnable.filter((kind) => !request.kinds.includes(kind));
  const members = wanted.map(capped);
  const otherCounts = others.map(
    (kind) =>
      `      SELECT '${kind}'::text AS hit_type, COUNT(*)::int AS c FROM (\n${MEMBERS[kind]({ request, params })}\n      LIMIT ${capSlot}) other`
  );
  const perSlot = params.add(request.perPage);
  const offsetSlot = params.add((request.page - 1) * request.perPage);

  const text = `
    WITH scope AS (
      ${scope}
    ),
    sv AS (
      SELECT sc.* FROM scope sc
      WHERE ${svFilter}
    ),
    hits AS (
${members.join('\n      UNION ALL\n')}
    ),
    kind_counts AS (
      SELECT k.hit_type, k.c FROM (
      SELECT hit_type, COUNT(*)::int AS c FROM hits GROUP BY 1${otherCounts.map((sql) => `\n      UNION ALL\n${sql}`).join('')}
      ) k WHERE k.c > 0
    ),
    page AS (
      SELECT h.*, ROW_NUMBER() OVER (ORDER BY ${orderBySql(request.sort)}) AS ord
      FROM hits h
      ORDER BY ${orderBySql(request.sort)}
      LIMIT ${perSlot} OFFSET ${offsetSlot}
    ),
    page_facts AS (
      -- BDX-2.2: a project hit carries the card facts of the version it links to. Only the page's
      -- rows (at most perPage) are looked up, so the counts never run over the whole hit set.
      SELECT pg.*, to_jsonb(cf) AS facts
      FROM page pg
      LEFT JOIN LATERAL (
        SELECT sv.version_pk FROM sv
        WHERE pg.hit_type = 'project'
          AND pg.hit_id = 'project:' || sv.project_id::text
          AND sv.version_slug = pg.version_slug
        LIMIT 1
      ) fv ON TRUE
      ${cardFactsJoinSql('fv.version_pk', 'cf')}
    )
    SELECT
      (SELECT COUNT(*)::int FROM hits) AS total,
      (SELECT COALESCE(SUM(kc.c), 0)::int FROM kind_counts kc) AS total_all_kinds,
      COALESCE((SELECT json_agg(json_build_object('value', kc.hit_type, 'count', kc.c) ORDER BY kc.c DESC, kc.hit_type)
                FROM kind_counts kc), '[]'::json) AS kind_facets,
${withFacets ? FILTER_FACETS_SQL : NO_FILTER_FACETS_SQL}
      COALESCE((SELECT json_agg(to_jsonb(pf) - 'ord' ORDER BY pf.ord) FROM page_facts pf), '[]'::json) AS rows
  `;

  return { text, values: params.values };
}
