'use server';

/**
 * Email (credential) sign-up server actions (SGN-1.1, #5650).
 *
 * Three actions, each safe to call from the browser with untrusted input:
 *
 * - {@link startEmailSignup} — the sign-up form. Stores the sign-up with a one-time link and emails
 *   the link; no account exists until it is opened (#7828), so nobody can hold somebody else's
 *   address. An address that already has an account gets an email saying so instead (or that the
 *   account is disabled); the form answers the same way in both cases, so it never reveals whether
 *   an address is registered.
 * - {@link resendSignupVerification} — "Resend email", from the check-your-email screen and from an
 *   expired or used link. Answers the same way whether or not anything was sent.
 * - {@link verifyEmailSignup} — the link, plus the password the person chose. Creates the account
 *   (or marks an existing unverified one verified) and returns a one-time code the page exchanges
 *   for a session (`signIn('credentials', { payload: { oneTimeCode } })`, the path OAuth sign-up already uses).
 *   With no workspace yet, the person then meets the first-tenant onboarding wizard
 *   (`FirstTenantOnboardingGuard`).
 *
 * **Each link is bound to the sign-up that sent it.** The link carries the bcrypt hash of the
 * password submitted with that sign-up, and opening it asks for that password. On a match the hash
 * becomes the account's only credential, other links are deleted and every session is revoked
 * (`redeemVerificationToken`). So someone who signs up first with *your* address cannot keep a
 * password on the account you later confirm — the account pre-hijacking the RC6 security review
 * found, where the first submitter's password survived verification.
 *
 * Safeguards: the SGN-1.4 sign-up policy is checked before the address is looked up, so a refusal
 * never depends on whether an account exists; per-IP and per-address budgets bound the email a
 * stranger can trigger; links carry 256 random bits, are stored hashed, expire after 24 hours and
 * work once.
 *
 * Abuse guards (SGN-1.5, #5654), on the sign-up form only unless noted: the per-IP and per-address
 * budgets (sign-up and resend), the disposable-email blocklist (`disposable-email-domains.ts`) and,
 * when configured, a Cloudflare Turnstile CAPTCHA (`turnstile.ts`). Each refuses with its own code
 * and appends an `auth_events` row (`signup-guard-events.ts`); a budget refusal is recorded once
 * per window. Like the policy, every guard runs before the address is looked up.
 */

import { headers } from 'next/headers';

import { describeSignupError } from './signup-error-log';
import {
  findPendingSignup,
  findSignupAccount,
  issueVerificationToken,
  redeemVerificationToken,
  type PendingSignup,
  type SignupAccount,
  type SignupOwner,
} from '../db/email-verification';
import { insertAuthOneTimeCode } from '../db/oauth-signup';
import { resolveEmailSignupDecision } from './account-resolution';
import { resolveClientIp } from './client-ip';
import {
  EMAIL_SIGNUP_CODES,
  SIGN_IN_PATH,
  SIGNUP_BUDGET_WINDOW_MS,
  SIGNUP_EMAILS_PER_ADDRESS,
  SIGNUP_NAME_MAX_LENGTH,
  SIGNUP_REQUESTS_PER_IP,
  VERIFICATION_TOKEN_TTL_MS,
  buildAccountDisabledEmail,
  buildAccountExistsEmail,
  buildVerificationEmail,
  canonicalSignupEmail,
  generateVerificationToken,
  hashVerificationToken,
  isEmailSignupAvailable,
  isWellFormedVerificationToken,
  publicBaseUrl,
  verificationLink,
  type VerificationTokenState,
} from './email-signup';
import { isDisposableEmail } from './disposable-email-domains';
import { checkRequestBudget } from './login-rate-limit';
import { validatePassword } from './password-policy';
import { sendSignupEmail } from './send-signup-email';
import {
  EMAIL_SIGNUP_PROVIDER,
  recordSignupGuardEvent,
  type SignupGuard,
  type SignupRateLimitScope,
} from './signup-guard-events';
import { resolveSignupPolicy } from './signup-policy-resolver';
import { turnstileConfig, verifyTurnstileToken } from './turnstile';

// eslint-disable-next-line @typescript-eslint/no-require-imports
const bcrypt = require('bcrypt');

/** What the sign-up form and the resend button are told. */
export type EmailSignupResult =
  | { ok: true }
  | {
      ok: false;
      /** An `EMAIL_SIGNUP_CODES` value or an SGN-1.4 policy code (`signup-…`). */
      code: string;
      /** For `email-signup-invalid`: which field and why, as a sentence. */
      message?: string;
    };

/** What the verification page is told. */
export type VerifyEmailSignupResult =
  | { state: 'valid'; oneTimeCode: string }
  | { state: Exclude<VerificationTokenState, 'valid'> }
  /** The sign-up policy no longer admits the address, so no account was created. */
  | { state: 'signup-closed' }
  /** The password is not the one chosen with the sign-up this link belongs to; the link still works. */
  | { state: 'password-mismatch' };

/** bcrypt cost for the pending password, the same as every other password write. */
const PASSWORD_HASH_ROUNDS = 10;

/**
 * Refuse an attempt on behalf of an abuse guard: record it in `auth_events`, then answer the code.
 *
 * @param guard Which guard refused it.
 * @param code The code the person is shown.
 * @param email The canonical address, when one was read.
 * @param scope For a rate limit: what was over budget.
 * @returns The refusal to send back.
 */
async function refuse(
  guard: SignupGuard,
  code: string,
  email: string | null,
  scope?: SignupRateLimitScope
): Promise<EmailSignupResult> {
  await recordSignupGuardEvent({
    guard,
    code,
    scope,
    email,
    provider: EMAIL_SIGNUP_PROVIDER,
    headers: await headers(),
  });
  return { ok: false, code };
}

/**
 * Charge a budget and, when it is spent, build the refusal.
 *
 * Only the first refused request of a window is recorded, so a flood past the budget writes one
 * ledger row, not one per request.
 *
 * @param scope `ip` (the caller's IP, {@link SIGNUP_REQUESTS_PER_IP}) or `address` (the address,
 *   {@link SIGNUP_EMAILS_PER_ADDRESS}).
 * @param email The canonical address — the `address` bucket key, and the event label.
 * @returns Null while within budget; otherwise the refusal to send back.
 */
async function chargeBudget(
  scope: SignupRateLimitScope,
  email: string | null
): Promise<EmailSignupResult | null> {
  const budget =
    scope === 'ip'
      ? checkRequestBudget(
          `signup-ip:${resolveClientIp(await headers())}`,
          SIGNUP_REQUESTS_PER_IP,
          SIGNUP_BUDGET_WINDOW_MS
        )
      : checkRequestBudget(`signup-addr:${email}`, SIGNUP_EMAILS_PER_ADDRESS, SIGNUP_BUDGET_WINDOW_MS);
  if (budget.allowed) return null;
  if (!budget.firstRefusal) return { ok: false, code: EMAIL_SIGNUP_CODES.RATE_LIMITED };
  return refuse('rate_limit', EMAIL_SIGNUP_CODES.RATE_LIMITED, email, scope);
}

/**
 * Check the CAPTCHA, when Turnstile is configured.
 *
 * @param token The widget token the form sent.
 * @returns True when CAPTCHA is off or Cloudflare confirmed the token.
 */
async function passesCaptcha(token: unknown): Promise<boolean> {
  const config = turnstileConfig();
  if (!config) return true;
  return verifyTurnstileToken(token, config.secretKey, resolveClientIp(await headers()));
}

/**
 * Issue a fresh link for a sign-up and email it.
 *
 * @param account The unverified account the link confirms, or `null` when the address has none yet.
 * @param email The canonical address, used when there is no account to take it from.
 * @param baseUrl From `publicBaseUrl`.
 * @param pending The password and name of the sign-up this link confirms; the email greets that name.
 * @returns `true` once the email was accepted for delivery.
 */
async function sendVerification(
  account: SignupAccount | null,
  email: string,
  baseUrl: string,
  pending: PendingSignup | null
): Promise<boolean> {
  const { token, tokenHash } = generateVerificationToken();
  await issueVerificationToken(
    signupOwner(account, email),
    tokenHash,
    new Date(Date.now() + VERIFICATION_TOKEN_TTL_MS),
    pending
  );
  return sendSignupEmail(
    account?.email ?? email,
    buildVerificationEmail({ name: pending?.name || account?.name || '', link: verificationLink(baseUrl, token) })
  );
}

/**
 * Whose links a sign-up for an address uses.
 *
 * @param account The unverified account holding the address, or `null` when there is none.
 * @param email The canonical address.
 * @returns The account's id, else the address itself.
 */
function signupOwner(account: SignupAccount | null, email: string): SignupOwner {
  return account ? { userId: account.id } : { email };
}

/**
 * Tell the owner of an address that it already has an account, or that the account is disabled.
 *
 * @param account The existing account.
 * @param baseUrl From `publicBaseUrl`.
 * @returns `true` once the email was accepted for delivery.
 */
async function sendAccountExists(account: SignupAccount, baseUrl: string): Promise<boolean> {
  const build = account.enabled ? buildAccountExistsEmail : buildAccountDisabledEmail;
  return sendSignupEmail(
    account.email,
    build({ name: account.name, signInUrl: `${baseUrl}${SIGN_IN_PATH}` })
  );
}

/**
 * Sign up with a name, an email address and a password.
 *
 * Order matters for privacy: input and policy are checked first, the address is looked up last,
 * and every branch after the lookup answers `{ ok: true }` (or the same send failure), so the
 * response is identical for a new and a registered address.
 *
 * @param input.name Display name.
 * @param input.email Address (canonicalized here: trimmed and lowercased).
 * @param input.password Password, checked against the credential policy.
 * @param input.captchaToken The Turnstile widget's token; required only while Turnstile is
 *   configured.
 * @returns `{ ok: true }` when the person should check their email; otherwise a code.
 */
export async function startEmailSignup(input: {
  name: unknown;
  email: unknown;
  password: unknown;
  captchaToken?: unknown;
}): Promise<EmailSignupResult> {
  const baseUrl = publicBaseUrl();
  if (!isEmailSignupAvailable() || !baseUrl) {
    return { ok: false, code: EMAIL_SIGNUP_CODES.UNAVAILABLE };
  }
  const ipRefusal = await chargeBudget('ip', canonicalSignupEmail(input?.email));
  if (ipRefusal) return ipRefusal;

  const name = typeof input?.name === 'string' ? input.name.trim() : '';
  if (!name || name.length > SIGNUP_NAME_MAX_LENGTH) {
    return { ok: false, code: EMAIL_SIGNUP_CODES.INVALID, message: 'Enter your name.' };
  }
  const email = canonicalSignupEmail(input?.email);
  if (!email) {
    return { ok: false, code: EMAIL_SIGNUP_CODES.INVALID, message: 'Enter a valid email address.' };
  }
  const passwordError = validatePassword(input?.password);
  if (passwordError) return { ok: false, code: EMAIL_SIGNUP_CODES.INVALID, message: `${passwordError}.` };

  // After the field checks, so a typo does not spend the person's one-use widget token.
  if (!(await passesCaptcha(input?.captchaToken))) {
    return refuse('captcha', EMAIL_SIGNUP_CODES.CAPTCHA_FAILED, email);
  }

  // The policy decision for a *new* address — computed before the lookup, so a refusal (closed,
  // invite-only, domain not allowed) is the same whether or not the address has an account.
  const policy = await resolveSignupPolicy();
  const decision = resolveEmailSignupDecision(email, policy, null);
  if (decision.action === 'reject') return { ok: false, code: decision.code };

  if (isDisposableEmail(email, policy.blockedEmailDomains)) {
    return refuse('disposable_domain', EMAIL_SIGNUP_CODES.DISPOSABLE_DOMAIN, email);
  }

  const addressRefusal = await chargeBudget('address', email);
  if (addressRefusal) return addressRefusal;

  try {
    // This sign-up's password, bound to the link it sends (see the module note).
    const pending: PendingSignup = {
      passwordHash: await bcrypt.hash(input.password as string, PASSWORD_HASH_ROUNDS),
      name,
    };
    // A new address gets only a link: its account is created when the link is opened. A disabled
    // account gets the account-disabled note (#7776), an unconfirmed one a fresh link — bound to
    // *this* sign-up's password, never to the one an earlier sign-up stored — and a confirmed one the
    // account-exists note. The answer is the same in every case.
    const account = await findSignupAccount(email);
    const sent = account && (!account.enabled || account.verified)
      ? await sendAccountExists(account, baseUrl)
      : await sendVerification(account, email, baseUrl, pending);
    return sent ? { ok: true } : { ok: false, code: EMAIL_SIGNUP_CODES.SEND_FAILED };
  } catch (error) {
    console.error('[email-signup] sign-up failed:', describeSignupError(error));
    return { ok: false, code: EMAIL_SIGNUP_CODES.SEND_FAILED };
  }
}

/**
 * Send a new verification link to an address with an unconfirmed sign-up.
 *
 * Answers `{ ok: true }` whether or not anything was sent (unknown, confirmed or disabled
 * addresses get nothing), so it cannot be used to probe for accounts.
 *
 * @param email The address the person signed up with.
 * @returns `{ ok: true }`, or a code for an unavailable feature, bad input or an exhausted budget.
 */
export async function resendSignupVerification(email: unknown): Promise<EmailSignupResult> {
  const baseUrl = publicBaseUrl();
  if (!isEmailSignupAvailable() || !baseUrl) {
    return { ok: false, code: EMAIL_SIGNUP_CODES.UNAVAILABLE };
  }
  const canonical = canonicalSignupEmail(email);
  const ipRefusal = await chargeBudget('ip', canonical);
  if (ipRefusal) return ipRefusal;
  if (!canonical) {
    return { ok: false, code: EMAIL_SIGNUP_CODES.INVALID, message: 'Enter a valid email address.' };
  }
  const addressRefusal = await chargeBudget('address', canonical);
  if (addressRefusal) return addressRefusal;

  try {
    const account = await findSignupAccount(canonical);
    if (!account || (account.enabled && !account.verified)) {
      // The resend form never sees a password, so the new link carries the newest sign-up's. An
      // address with neither an account nor a pending sign-up gets nothing.
      const pending = await findPendingSignup(signupOwner(account, canonical));
      if (account || pending) await sendVerification(account, canonical, baseUrl, pending);
    }
  } catch (error) {
    console.error('[email-signup] resend failed', error instanceof Error ? error.name : 'unknown');
  }
  return { ok: true };
}

/**
 * Redeem a verification link, with the password chosen at sign-up.
 *
 * @param input.token The `token` parameter from the link.
 * @param input.password The password the person chose when they signed up.
 * @returns `valid` with a one-time sign-in code; `password-mismatch` when the password is not the
 *   one this link's sign-up set (the link still works); or why the link was refused.
 */
export async function verifyEmailSignup(input: {
  token: unknown;
  password: unknown;
}): Promise<VerifyEmailSignupResult> {
  const token = input?.token;
  if (!isWellFormedVerificationToken(token)) return { state: 'invalid' };
  const password = input?.password;
  if (typeof password !== 'string' || password.length === 0) return { state: 'password-mismatch' };
  try {
    // The policy admitted the address when it signed up; the account is only created now, so it has
    // the last word here (SGN-1.4), as it does for a provider sign-up.
    const policy = await resolveSignupPolicy();
    const redeemed = await redeemVerificationToken(
      hashVerificationToken(token),
      password,
      (email) => resolveEmailSignupDecision(email, policy).action === 'signup'
    );
    if (redeemed.state === 'password-mismatch') return { state: 'password-mismatch' };
    if (redeemed.state !== 'valid' || !redeemed.userId) {
      return { state: redeemed.state === 'valid' ? 'invalid' : redeemed.state };
    }
    // No tenant yet: the session starts workspace-less and the onboarding wizard takes over.
    const oneTimeCode = await insertAuthOneTimeCode(redeemed.userId, null);
    return { state: 'valid', oneTimeCode };
  } catch (error) {
    console.error('[email-signup] verification failed', error instanceof Error ? error.name : 'unknown');
    return { state: 'invalid' };
  }
}
