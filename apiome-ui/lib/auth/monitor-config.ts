/**
 * Settings of the monitor site (`/monitor`, OPS-1.26, #8383).
 *
 * The monitor site shows the Operations and Adoption dashboards behind a password of its own. It
 * shares nothing with the admin console (`/admin`):
 *
 * - `MONITOR_PASSWORD` is its password. Unset (or blank), the site is **off**: `/monitor` and its
 *   API answer 404. It never falls back to `ADMIN_PASSWORD`.
 * - `MONITOR_SESSION_SECRET` signs its `monitor_session` cookie. Unset, a key is derived from
 *   `MONITOR_PASSWORD`, so changing the password signs every monitor session out.
 * - The two passwords (and the two session secrets) may not be the same value: the server refuses
 *   to start ({@link assertMonitorSettings}, called from `src/instrumentation.ts`).
 */

/**
 * The configured monitor password.
 *
 * @returns `MONITOR_PASSWORD` as set, or `null` when it is unset or blank (the site is off).
 */
export function monitorPassword(): string | null {
  const value = process.env.MONITOR_PASSWORD;
  return value && value.trim() ? value : null;
}

/**
 * Whether the monitor site is on.
 *
 * @returns `true` only when `MONITOR_PASSWORD` is set.
 */
export function isMonitorSiteEnabled(): boolean {
  return monitorPassword() !== null;
}

/**
 * The key that signs and verifies `monitor_session` cookies.
 *
 * `MONITOR_SESSION_SECRET` wins; otherwise the key is derived from `MONITOR_PASSWORD`, namespaced
 * so it can never equal the admin console's derived key (`apiome-admin-session:…`). apiome-rest
 * resolves it the same way (`app/monitor_session.py`).
 *
 * @returns The key, or `null` when the site is off (no session can be minted or verified).
 */
export function resolveMonitorSigningKey(): string | null {
  const password = monitorPassword();
  if (!password) {
    return null;
  }
  const dedicated = process.env.MONITOR_SESSION_SECRET?.trim();
  return dedicated || `apiome-monitor-session:${password.trim()}`;
}

/**
 * What is wrong with the monitor settings, if anything.
 *
 * @returns A message naming the setting to change, or `null` when they are fine (or the site is off).
 */
export function monitorSettingsProblem(): string | null {
  const password = monitorPassword();
  if (!password) {
    return null;
  }
  const adminPassword = process.env.ADMIN_PASSWORD;
  if (adminPassword && adminPassword.trim() && adminPassword.trim() === password.trim()) {
    return 'MONITOR_PASSWORD is the same as ADMIN_PASSWORD. Give the monitor site a password of its own.';
  }
  const secret = process.env.MONITOR_SESSION_SECRET?.trim();
  const adminSecret = process.env.ADMIN_SESSION_SECRET?.trim();
  if (secret && adminSecret && secret === adminSecret) {
    return 'MONITOR_SESSION_SECRET is the same as ADMIN_SESSION_SECRET. Give the monitor site a secret of its own.';
  }
  return null;
}

/**
 * Refuse to start when the monitor settings would let one password or key open both sites.
 *
 * @throws Error naming the setting to change.
 */
export function assertMonitorSettings(): void {
  const problem = monitorSettingsProblem();
  if (problem) {
    throw new Error(`Refusing to start: ${problem}`);
  }
}
