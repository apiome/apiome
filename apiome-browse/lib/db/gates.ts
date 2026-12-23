/**
 * The gates every public Browse read applies, as SQL fragments (DBP-1.27, #7210).
 *
 * A version is public when it is published, `visibility = 'public'` and not deleted, in a project
 * and a tenant that are not deleted. `apiome.browse_public_projects` (V431) holds one row per
 * project that has such a version, so a statement that joins it needs no version probe to know the
 * project is public — but it still names the tenant and project gates, which are a column
 * comparison on rows it reads anyway, so a reader never depends on a summary refresh having run.
 */

/** A version aliased `v` is published, public and not deleted. */
export const PUBLIC_VERSION_ROW_GATES = `v.published = true
         AND v.visibility = 'public'
         AND v.deleted_at IS NULL`;

/**
 * {@link PUBLIC_VERSION_ROW_GATES} for a version table under another alias.
 *
 * @param alias - The alias of the `apiome.versions` row (a code constant, never user input).
 * @returns The three version gates, naming `alias`.
 */
export function publicVersionRowGates(alias: string): string {
  return PUBLIC_VERSION_ROW_GATES.replace(/\bv\./g, `${alias}.`);
}

/**
 * A tenant aliased `t` is live: not deleted and not disabled (RCB-2, #7581). apiome-rest treats a
 * disabled workspace (`tenants.enabled = false`: suspension, non-payment, a takedown) as not there,
 * so every Browse statement that names a tenant applies both halves. `projects.enabled` /
 * `versions.enabled` are not gates: REST's public reads do not filter on them either.
 */
export const LIVE_TENANT_GATES = `t.deleted_at IS NULL
         AND t.enabled IS TRUE`;

/** A tenant aliased `t` is live ({@link LIVE_TENANT_GATES}) and a project aliased `p` is not deleted. */
export const LIVE_OWNER_GATES = `${LIVE_TENANT_GATES}
         AND p.deleted_at IS NULL`;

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
