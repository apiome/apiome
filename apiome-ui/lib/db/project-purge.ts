/**
 * Delete a project and everything under it, irreversibly (#7838).
 *
 * The statements and their order mirror apiome-rest's `Database.permanently_delete_project`
 * (`apiome-rest/src/app/database.py`): change one, change the other. Merge sessions and branches go
 * before the project because their references to versions are `RESTRICT`; the project's own delete
 * then cascades to its versions and what hangs off them.
 *
 * Audit history is never deleted. A row that must be kept makes the database refuse, the
 * transaction rolls back, and the caller gets {@link PROJECT_HISTORY_KEPT_MESSAGE}.
 *
 * Deliberately **not** a `'use server'` module: callers authorize first (`project-access.ts`).
 */

import { PROJECT_NOT_FOUND } from './project-access';
import { rollbackWith, withTransaction } from './with-transaction';

/** Shown when the project is still live. */
export const PROJECT_NOT_DELETED_MESSAGE =
  'This project is not deleted. Delete the project first, then delete it permanently.';

/** Shown when an import into the project is still waiting for Accept or Reject. */
export const PROJECT_IMPORT_PENDING_MESSAGE =
  'An import into this project is awaiting approval. Accept or reject the import first.';

/** Shown when the database refuses because something that outlives the project refers to it. */
export const PROJECT_HISTORY_KEPT_MESSAGE =
  'This project cannot be permanently deleted: audit history or a contract that must be kept still refers to it. Nothing was deleted.';

/** foreign_key_violation, and restrict_violation (also raised by the write-once guards, V504). */
const REFUSED_BY_REFERENCE = new Set(['23503', '23001']);

/** What {@link purgeProject} reports. */
export type PurgeProjectResult = { ok: true } | { ok: false; error: string };

/**
 * Permanently delete one project in one transaction.
 *
 * @param projectId The project.
 * @param tenantId Its workspace; a project of another one reads as not found.
 * @param options `requireDeleted` refuses a project that is live or staged by a pending import.
 * @returns `{ ok: true }` once deleted, or the reason nothing was.
 * @throws Any database error other than a refusal by reference, after the rollback.
 */
export async function purgeProject(
  projectId: string,
  tenantId: string,
  options: { requireDeleted: boolean },
): Promise<PurgeProjectResult> {
  try {
    return await withTransaction<PurgeProjectResult>(async (client) => {
      // Locked, so the project cannot be restored between this check and the delete.
      const found = await client.query(
        `SELECT p.deleted_at IS NOT NULL AS deleted,
                EXISTS (SELECT 1 FROM apiome.versions v
                         WHERE v.project_id = p.id AND v.import_pending_at IS NOT NULL) AS import_pending
           FROM apiome.projects p
          WHERE p.id = $1 AND p.tenant_id = $2
            FOR UPDATE OF p`,
        [projectId, tenantId],
      );
      const project = found.rows[0];
      if (!project) return rollbackWith<PurgeProjectResult>({ ok: false, error: PROJECT_NOT_FOUND });
      if (options.requireDeleted && !project.deleted) {
        return rollbackWith<PurgeProjectResult>({ ok: false, error: PROJECT_NOT_DELETED_MESSAGE });
      }
      if (options.requireDeleted && project.import_pending) {
        return rollbackWith<PurgeProjectResult>({ ok: false, error: PROJECT_IMPORT_PENDING_MESSAGE });
      }

      const classes = await client.query(
        `SELECT c.id FROM apiome.classes c
           JOIN apiome.versions v ON v.id = c.version_id
          WHERE v.project_id = $1`,
        [projectId],
      );
      const classIds = classes.rows.map((row: { id: string }) => row.id);
      if (classIds.length > 0) {
        // Shared responses and request bodies reference classes ON DELETE SET NULL. A row defined
        // only by its class would then violate its "schema defined" check: give it an empty one.
        await client.query(
          `UPDATE apiome.shared_path_response
              SET data = COALESCE(data, '{}'::jsonb)
            WHERE class_id = ANY($1::uuid[]) AND data IS NULL AND inline_schema IS NULL`,
          [classIds],
        );
        await client.query(
          `UPDATE apiome.shared_path_request_body_content
              SET inline_schema = COALESCE(inline_schema, '{"type":"object","properties":[]}'::jsonb)
            WHERE class_id = ANY($1::uuid[]) AND inline_schema IS NULL`,
          [classIds],
        );
        await client.query('DELETE FROM apiome.class_properties WHERE class_id = ANY($1::uuid[])', [classIds]);
        await client.query('DELETE FROM apiome.classes WHERE id = ANY($1::uuid[])', [classIds]);
      }
      await client.query('DELETE FROM apiome.properties WHERE project_id = $1', [projectId]);
      await client.query('DELETE FROM apiome.merge_sessions WHERE project_id = $1', [projectId]);
      await client.query('DELETE FROM apiome.version_branches WHERE project_id = $1', [projectId]);
      await client.query('DELETE FROM apiome.projects WHERE id = $1 AND tenant_id = $2', [projectId, tenantId]);
      return { ok: true };
    });
  } catch (error) {
    const { code, table } = (error ?? {}) as { code?: string; table?: string };
    if (code && REFUSED_BY_REFERENCE.has(code)) {
      console.warn(`[projects] permanent delete of ${projectId} refused: referenced from ${table ?? 'another table'}`);
      return { ok: false, error: PROJECT_HISTORY_KEPT_MESSAGE };
    }
    throw error;
  }
}
