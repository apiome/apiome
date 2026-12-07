/**
 * The Tenants page's membership writes — #7807.
 *
 * The page used to write `tenant_users` and `tenant_administrators` with its own SQL, which
 * skipped every rule apiome-rest keeps for those tables: the licence seat check, the access
 * ledger, clearing a removed member's role, and keeping one administrator. Each write now
 * goes through the same `/api/access/members` endpoints the Members page uses, naming the
 * tenant in {@link ACCESS_TENANT_HEADER} because the drawer can manage any tenant the viewer
 * administers, not only the current one.
 *
 * Every function throws the server's sentence on a refusal (see {@link accessApi}); a seat
 * refusal ends in `[license-seats-exhausted]`, which `describeLicenseError` turns into
 * upgrade guidance.
 */

import { ACCESS_TENANT_HEADER } from '@lib/access-tenant';
import { accessApi, JSON_HEADERS } from '../access/accessApi';

/** What `POST /api/access/members` answers with. */
interface InvitedMember {
  user_id: string;
  email: string;
}

/**
 * Headers that point a call at one tenant.
 *
 * @param tenantId The tenant to act in.
 * @param json Whether the call carries a JSON body.
 * @returns The request headers.
 */
function tenantHeaders(tenantId: string, json = false): Record<string, string> {
  return { ...(json ? JSON_HEADERS : {}), [ACCESS_TENANT_HEADER]: tenantId };
}

/**
 * Add an existing account to a tenant (seat-checked and recorded as `member.invited`).
 *
 * @param tenantId The tenant.
 * @param email The address as typed; apiome-rest matches it case-insensitively.
 * @returns The added member's user id.
 */
export async function addTenantMember(tenantId: string, email: string): Promise<string> {
  const member = await accessApi<InvitedMember>('members', {
    method: 'POST',
    headers: tenantHeaders(tenantId, true),
    body: JSON.stringify({ email: email.trim() }),
  });
  if (!member) throw new Error('The server did not say who was added.');
  return member.user_id;
}

/**
 * Make a member a tenant administrator (recorded as `member.admin_granted`).
 *
 * @param tenantId The tenant.
 * @param userId The member; they must already belong to the tenant.
 */
export async function grantTenantAdministrator(tenantId: string, userId: string): Promise<void> {
  await accessApi(`members/${encodeURIComponent(userId)}/administrator`, {
    method: 'PUT',
    headers: tenantHeaders(tenantId),
  });
}

/**
 * Take the administrator flag away, keeping the membership (recorded as
 * `member.admin_revoked`). Refused for the tenant's only administrator.
 *
 * @param tenantId The tenant.
 * @param userId The administrator.
 */
export async function revokeTenantAdministrator(tenantId: string, userId: string): Promise<void> {
  await accessApi(`members/${encodeURIComponent(userId)}/administrator`, {
    method: 'DELETE',
    headers: tenantHeaders(tenantId),
  });
}

/**
 * Offboard a member: their membership, role and administrator flag go together (recorded as
 * `member.offboarded`). Refused for the tenant's only administrator.
 *
 * @param tenantId The tenant.
 * @param userId The member.
 */
export async function removeTenantMember(tenantId: string, userId: string): Promise<void> {
  await accessApi(`members/${encodeURIComponent(userId)}`, {
    method: 'DELETE',
    headers: tenantHeaders(tenantId),
  });
}
