/**
 * Next.js server-startup hook: `register()` runs once when the server boots.
 *
 * In production it reports a missing public address (RCB-9, #7588) and checks the database role (REL-8,
 * #8096). The database check is not awaited, so a slow or absent database does not delay the first request.
 */
export async function register(): Promise<void> {
  // Only the Node.js server has a database pool; `pg` must stay out of the edge bundle.
  if (process.env.NEXT_RUNTIME !== 'nodejs') return;
  if (process.env.NODE_ENV !== 'production') return;
  const { reportPublicUrlProblem } = await import('../lib/publicUrl');
  reportPublicUrlProblem();
  const { warnIfRoleCanWrite } = await import('../lib/db/roleCheck');
  void warnIfRoleCanWrite();
}
