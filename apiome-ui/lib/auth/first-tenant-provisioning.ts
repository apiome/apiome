/**
 * Shared client for the atomic first-tenant provisioning endpoint
 * `POST /v1/onboarding/first-tenant` (OLO-4.3, #4207).
 *
 * This is the codebase's single tenant-provisioning path: the onboarding
 * wizard (`first-tenant-actions.ts`) calls {@link provisionFirstTenantViaRest},
 * and OAuth self-signup (`oauth-signup-actions.ts`) calls
 * {@link completeOAuthSignupViaRest}, which creates the account and its provider
 * identity in the same transaction (`POST /v1/onboarding/oauth-signup`, #7828).
 * Each endpoint is all-or-nothing — tenant, active membership, Owner role,
 * legacy administrator entry, free-tier entitlements — and best-effort seeds
 * the sample project, so callers need no compensation logic.
 *
 * Misuse safeguards:
 * - Runs server-side only; the JWT is minted from `BETTER_AUTH_SECRET` and no
 *   REST topology or credentials reach the browser.
 * - Name/slug are validated here before the request, and the endpoint
 *   re-validates and enforces slug uniqueness plus the caller's
 *   `max_tenants` entitlement inside the transaction.
 */

import { createRestAuthHeaders, REST_API_BASE_URL } from '../rest-auth';
import { generateTenantSlug, validateTenantSlug } from './tenant-slug';

/** Identity used to mint the REST JWT for the provisioning call. */
export interface ProvisioningUser {
  user_id: string;
  email?: string | null;
  name?: string | null;
}

/** What a provider sign-up says when its session is unknown, used, expired or another browser's. */
export const SIGNUP_SESSION_EXPIRED_MESSAGE =
  'Signup session expired or invalid. Please start again from the login page.';

/** Stable machine-readable conflict codes emitted by the REST endpoint. */
export type ProvisioningConflictCode =
  | 'tenant-cap-reached'
  | 'tenant-slug-taken'
  | 'signup-session-expired'
  | 'signup-account-exists';

/** What a provider sign-up sends besides the names; the rest is read from the pending sign-up. */
export interface OAuthSignupDetails {
  /** The `oauth_signup_pending` id. */
  pendingId: string;
  /** The person's username at the provider. */
  username: string | null;
  /** Whether the provider proved the address. */
  emailVerified: boolean;
  /** When the provider's access token expires. */
  tokenExpiresAt: Date | null;
  /** Provider profile fields kept with the identity. */
  profileData: Record<string, unknown>;
}

/** Outcome of {@link provisionFirstTenantViaRest} and {@link completeOAuthSignupViaRest}. */
export type FirstTenantProvisioningResult =
  | {
      success: true;
      /** The newly created tenant, ready to be activated in the session. */
      tenant: { id: string; name: string; slug: string };
    }
  | {
      success: false;
      /** Human-readable error safe to surface to the user. */
      error: string;
      /** Structured conflict code when the endpoint returned one. */
      code?: ProvisioningConflictCode;
    };

/**
 * Provision a tenant for `user` through the atomic REST endpoint.
 *
 * @param user Authenticated identity (from the session, or the just-created
 *   user during OAuth signup) — never from client input.
 * @param orgNameInput Organization display name.
 * @param slugInput Optional slug; when blank one is derived from the name.
 * @returns The created tenant, or a human-readable error with an optional
 *   structured conflict code. Never throws.
 */
export async function provisionFirstTenantViaRest(
  user: ProvisioningUser,
  orgNameInput: string,
  slugInput: string
): Promise<FirstTenantProvisioningResult> {
  const name = orgNameInput?.trim();
  if (!name) {
    return { success: false, error: 'Organization name is required' };
  }

  const slug = slugInput?.trim() ? slugInput.trim().toLowerCase() : generateTenantSlug(name);
  const slugError = validateTenantSlug(slug);
  if (slugError) {
    return { success: false, error: slugError };
  }

  return postProvisioning('first-tenant', user, name, { name, slug, provision_sample_project: true });
}

/**
 * Complete a provider sign-up: create the account, bind the provider identity and provision the
 * tenant, all or nothing (#7828).
 *
 * @param user The new account: a fresh UUID that no account has yet, the address and the name.
 * @param orgName Organization display name, validated by the caller.
 * @param slug Tenant slug, validated by the caller.
 * @param details See {@link OAuthSignupDetails}.
 * @returns The created tenant, or a human-readable error with an optional structured code. When it
 *   fails nothing was created and the pending sign-up can be submitted again. Never throws.
 */
export async function completeOAuthSignupViaRest(
  user: ProvisioningUser,
  orgName: string,
  slug: string,
  details: OAuthSignupDetails
): Promise<FirstTenantProvisioningResult> {
  return postProvisioning('oauth-signup', user, orgName, {
    pending_id: details.pendingId,
    name: user.name,
    organization_name: orgName,
    slug,
    username: details.username,
    email_verified: details.emailVerified,
    token_expires_at: details.tokenExpiresAt?.toISOString() ?? null,
    profile_data: details.profileData,
  });
}

/**
 * Post to a provisioning endpoint and map its answer.
 *
 * @param endpoint The endpoint under `/v1/onboarding`.
 * @param user The identity the REST JWT is minted for.
 * @param orgName Organization name, used when the response carries none.
 * @param payload The request body.
 * @returns See {@link FirstTenantProvisioningResult}. Never throws.
 */
async function postProvisioning(
  endpoint: 'first-tenant' | 'oauth-signup',
  user: ProvisioningUser,
  orgName: string,
  payload: Record<string, unknown>
): Promise<FirstTenantProvisioningResult> {
  let response: Response;
  try {
    response = await fetch(`${REST_API_BASE_URL}/onboarding/${endpoint}`, {
      method: 'POST',
      headers: createRestAuthHeaders(user),
      body: JSON.stringify(payload),
      cache: 'no-store',
    });
  } catch (error) {
    console.error(`[first-tenant-provisioning] ${endpoint} request failed:`, error);
    return {
      success: false,
      error: 'Could not reach the provisioning service. Please try again.',
    };
  }

  const body = await response.json().catch(() => null);

  if (response.status === 201) {
    const tenant = body?.tenant;
    if (tenant?.id && tenant?.slug) {
      return {
        success: true,
        tenant: {
          id: String(tenant.id),
          name: String(tenant.name ?? orgName),
          slug: String(tenant.slug),
        },
      };
    }
    return { success: false, error: 'Provisioning returned an unexpected response.' };
  }

  const detail = body?.detail;
  const code = typeof detail === 'object' && detail !== null ? detail.code : undefined;
  if (code === 'tenant-slug-taken') {
    return { success: false, error: 'A tenant with this slug already exists', code };
  }
  if (code === 'signup-session-expired') {
    return { success: false, error: SIGNUP_SESSION_EXPIRED_MESSAGE, code };
  }
  if (code === 'tenant-cap-reached') {
    return {
      success: false,
      error: 'Your account has reached its tenant limit.',
      code,
    };
  }

  const message =
    typeof detail === 'string'
      ? detail
      : typeof detail?.message === 'string'
        ? detail.message
        : null;
  return {
    success: false,
    error: message || 'Could not create organization',
    ...(code === 'signup-account-exists' ? { code } : {}),
  };
}
