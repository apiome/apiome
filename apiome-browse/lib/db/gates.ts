/**
 * The gates every public Browse read applies, as SQL fragments (DBP-1.27, #7210).
 *
 * A version is public when it is published, `visibility = 'public'`, enabled and not deleted, in a
 * project and a tenant that are enabled and not deleted: `apiome.is_publicly_listed(v, p, t)` in the
 * database (V507, RDB-16 #7785), written out here as plain columns so the planner keeps its
 * indexes. apiome-db's `public-listing-predicate` test checks the fragments below agree with that
 * function for every combination of the flags. `apiome.browse_public_projects` (V431) holds one row per
 * project that has such a version, so a statement that joins it needs no version probe to know the
 * project is public — but it still names the tenant and project gates, which are a column
 * comparison on rows it reads anyway, so a reader never depends on a summary refresh having run.
 *
 * The one module here without `import 'server-only'` (RCB-12, #7591): it is SQL text and imports nothing,
 * and `lib/cardFacts.ts` and `lib/search/compare.ts`, which client components import, use it.
 */

/** A version aliased `v` is published, public, enabled and not deleted (RDB-16, #7785). */
export const PUBLIC_VERSION_ROW_GATES = `v.published = true
         AND v.visibility = 'public'
         AND v.enabled IS TRUE
         AND v.deleted_at IS NULL`;

/**
 * {@link PUBLIC_VERSION_ROW_GATES} for a version table under another alias.
 *
 * @param alias - The alias of the `apiome.versions` row (a code constant, never user input).
 * @returns The version gates, naming `alias`.
 */
export function publicVersionRowGates(alias: string): string {
  return PUBLIC_VERSION_ROW_GATES.replace(/\bv\./g, `${alias}.`);
}

/**
 * A tenant aliased `t` is live: not deleted and not disabled (RCB-2, #7581). apiome-rest treats a
 * disabled workspace (`tenants.enabled = false`: suspension, non-payment, a takedown) as not there,
 * so every Browse statement that names a tenant applies both halves. A disabled project or version
 * is not there either (RDB-16, #7785): see {@link LIVE_PROJECT_GATES} and
 * {@link PUBLIC_VERSION_ROW_GATES}.
 */
export const LIVE_TENANT_GATES = `t.deleted_at IS NULL
         AND t.enabled IS TRUE`;

/** A project aliased `p` is live: not deleted and not disabled (RDB-16, #7785). */
export const LIVE_PROJECT_GATES = `p.deleted_at IS NULL
         AND p.enabled IS TRUE`;

/** A tenant aliased `t` is live ({@link LIVE_TENANT_GATES}) and so is a project aliased `p` ({@link LIVE_PROJECT_GATES}). */
export const LIVE_OWNER_GATES = `${LIVE_TENANT_GATES}
         AND ${LIVE_PROJECT_GATES}`;

/**
 * The public versions of one project, newest first: the order every Browse surface uses for
 * "latest" (`id` only breaks a tie, as in the summary table).
 */
export const NEWEST_VERSION_ORDER = 'v.published_at DESC NULLS LAST, v.created_at DESC, v.id DESC';

/**
 * The stored changelog aliased `vc` may be shown with its version (RCB-1, #7580): it is an initial
 * publication (no baseline), or its baseline is itself a published, public, live version. A public
 * version whose changelog diffs against a private (or since deleted / unpublished) baseline would
 * otherwise reveal that baseline's label and contents, so such a row is treated as not classified
 * yet ("pending"). Put it in the `ON` clause of the `version_changelogs` join.
 *
 * @param vc - The alias of the `version_changelogs` row.
 * @returns A boolean SQL expression.
 */
export function publicChangelogBaselineGate(vc = 'vc'): string {
  return `(${vc}.baseline_revision_id IS NULL
            OR EXISTS (SELECT 1 FROM apiome.versions blg
                        WHERE blg.id = ${vc}.baseline_revision_id
                          AND blg.published = true
                          AND blg.visibility = 'public'
                          AND blg.enabled IS TRUE
                          AND blg.deleted_at IS NULL))`;
}

/**
 * A changelog payload with every entry's `before` / `after` snapshots removed (RCB-1, #7580). No
 * Browse screen prints them, and they can carry a whole removed operation or schema.
 *
 * @param payload - A `jsonb` changelog payload expression (e.g. `vc.changelog_json`).
 * @returns A `jsonb` expression: the payload, its `entries` stripped when they are an array.
 */
export function changelogWithoutSnapshotsSql(payload: string): string {
  return `CASE WHEN jsonb_typeof(${payload} -> 'entries') = 'array'
               THEN jsonb_set(${payload}, '{entries}', COALESCE((
                      SELECT jsonb_agg(se.entry - 'before' - 'after' ORDER BY se.ord)
                        FROM jsonb_array_elements(${payload} -> 'entries') WITH ORDINALITY AS se(entry, ord)
                    ), '[]'::jsonb))
               ELSE ${payload} END`;
}
