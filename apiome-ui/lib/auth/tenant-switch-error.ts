/**
 * The failure of a workspace switch, and the words the UI shows for it (RCU-60, #7864).
 *
 * `setActiveTenant` answers `null` when the server refuses a switch — the membership was
 * removed or suspended after the list loaded, or the id is not one the caller belongs to.
 * `useAuthSession().update()` turns that answer into a {@link TenantSwitchRefusedError}, so a
 * caller cannot mistake a refused switch for a successful one.
 *
 * Kept free of React and of server actions so both the session layer and the screens that
 * report the failure can import it.
 */

/** Shown when the server refused the switch. */
export const TENANT_SWITCH_REFUSED_MESSAGE =
  'You can no longer open that workspace. Ask one of its owners to restore your access.';

/** Shown when the switch failed for any other reason (network, session). */
export const TENANT_SWITCH_FAILED_MESSAGE = 'Could not switch workspace';

/** Thrown by `update()` when the server refuses to make a workspace the active one. */
export class TenantSwitchRefusedError extends Error {
  /** The workspace the caller asked for. */
  readonly tenantId: string;

  /**
   * @param tenantId The workspace the server refused to activate.
   */
  constructor(tenantId: string) {
    super(TENANT_SWITCH_REFUSED_MESSAGE);
    this.name = 'TenantSwitchRefusedError';
    this.tenantId = tenantId;
  }
}

/**
 * The message to show for a failed workspace switch.
 *
 * @param error Whatever the switch threw.
 * @returns {@link TENANT_SWITCH_REFUSED_MESSAGE} for a refusal, otherwise
 *   {@link TENANT_SWITCH_FAILED_MESSAGE} (an unexpected error's own text is not shown).
 */
export function describeTenantSwitchFailure(error: unknown): string {
  return error instanceof TenantSwitchRefusedError
    ? TENANT_SWITCH_REFUSED_MESSAGE
    : TENANT_SWITCH_FAILED_MESSAGE;
}
