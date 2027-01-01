/**
 * Next.js server-startup hook: `register()` runs once when the server boots.
 *
 * It publishes the request metrics (OPS-1.3, #8174; `lib/metrics/httpMetrics.ts`): every request is counted,
 * and with `APIOME_METRICS_PORT` set they are served on that port, which no proxy routes to.
 *
 * It keeps a request without a client address recognisable for the per-visitor limits (REL-9, #8097).
 *
 * In production the server stops when its public REST address is not set (RCB-29, #7608).
 *
 * In production it also reports a missing public site address (RCB-9, #7588).
 *
 * In production it also checks the database role (REL-8, #8096). The check is not awaited, so a slow or
 * absent database does not delay the first request.
 */
export async function register(): Promise<void> {
  // Only the Node.js server has a database pool; `pg` must stay out of the edge bundle.
  if (process.env.NEXT_RUNTIME !== 'nodejs') return;
  const [{ metricsPort, publishMetrics }, { browseRouteLabeler }, { default: manifest }] = await Promise.all([
    import('../lib/metrics/httpMetrics'),
    import('../lib/metrics/routes'),
    import('../package.json'),
  ]);
  publishMetrics(browseRouteLabeler(), metricsPort(), manifest.version);
  const { watchForMissingAddresses } = await import('../lib/http/callerAddress');
  watchForMissingAddresses();
  if (process.env.NODE_ENV !== 'production') return;
  const { exitWithoutPublicConfig } = await import('../lib/publicConfig');
  exitWithoutPublicConfig();
  const { reportPublicUrlProblem } = await import('../lib/publicUrl');
  reportPublicUrlProblem();
  const { warnIfRoleCanWrite } = await import('../lib/db/roleCheck');
  void warnIfRoleCanWrite();
}
