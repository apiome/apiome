/**
 * Next.js server-startup hook: `register()` runs once when the server boots.
 *
 * In production it checks the database role (REL-8, #8096). The check is not awaited, so a slow or
 * absent database does not delay the first request.
 */
export async function register(): Promise<void> {
  // Only the Node.js server has a database pool; `pg` must stay out of the edge bundle.
  if (process.env.NEXT_RUNTIME !== 'nodejs') return;
  if (process.env.NODE_ENV !== 'production') return;
  const { warnIfRoleCanWrite } = await import('../lib/db/roleCheck');
  void warnIfRoleCanWrite();
}
