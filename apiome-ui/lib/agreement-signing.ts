/**
 * The pure half of the **Sign** tab of an agreement — CAG-1.5 (#6979): the shapes REST answers, the
 * sentences the tab shows, the checks of a signature block, and what the BFF lets through.
 *
 * Signing follows approval: once every required party (each provider and consumer) has approved the
 * current version of an agreement in review, each of them signs it. A signed-in workspace member
 * signs on a party's behalf with their name and title and a ticked legal acknowledgment —
 * click-to-sign consent, not a cryptographic signature. The last required signature activates the
 * agreement, and REST stores a signed PDF.
 */

import type { AgreementParty, AgreementStatus } from '@lib/agreements';

/** The longest signer name and title REST accepts. */
export const MAX_SIGNER_NAME = 200;
export const MAX_SIGNER_TITLE = 200;

/** One party's row of the signing checklist (`AgreementPartySignatureOut`). */
export interface PartySignature {
  party: string;
  role: AgreementParty['role'];
  required: boolean;
  signed: boolean;
  signer_name?: string | null;
  signer_title?: string | null;
  signed_at?: string | null;
}

/** One recorded signature (`AgreementSignatureOut`). */
export interface AgreementSignature {
  id: string;
  party: string;
  version: number;
  signer_name: string;
  signer_title?: string | null;
  /** The signer's account (email). */
  signer?: string | null;
  signed_at: string;
  ip_address?: string | null;
  acknowledgment_text: string;
}

/** The stored signed PDF (`AgreementSignedDocumentOut`). */
export interface SignedDocument {
  version: number;
  sha256: string;
  bytes: number;
  created_at: string;
}

/** An agreement's signing state (`AgreementSignaturesOut`). */
export interface SigningState {
  status: AgreementStatus;
  version: number;
  /** In review and approved: a party can sign now. */
  can_sign: boolean;
  /** For an agreement in review, the required parties that have not approved the current version. */
  approvals_missing: string[];
  complete: boolean;
  missing: string[];
  parties: PartySignature[];
  signatures: AgreementSignature[];
  acknowledgment_text: string;
  signed_document?: SignedDocument | null;
}

/** What a signer fills in. */
export interface SignatureBlock {
  party: string;
  signerName: string;
  signerTitle: string;
  acknowledged: boolean;
}

/** The address of the signed PDF's download, through the BFF. */
export function signedDocumentHref(id: string): string {
  return `/api/agreements/${encodeURIComponent(id)}/signed-document`;
}

/**
 * A list of names as a phrase: `Acme`, `Acme and Globex`, `Acme, Globex and Initech`.
 *
 * @param names - The names.
 * @returns The phrase.
 */
export function nameList(names: readonly string[]): string {
  if (names.length <= 1) return names.join('');
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

/** Why the tab does not offer the signature block, with the tone to say it in. */
export interface SigningNotice {
  tone: 'info' | 'warn' | 'ok';
  text: string;
  /** Whether to point at the Negotiate tab, where the missing step is taken. */
  negotiate: boolean;
}

/**
 * What the top of the Sign tab says about where the agreement stands.
 *
 * @param state - The signing state.
 * @returns The notice, or `null` while the agreement can be signed.
 */
export function signingNotice(state: SigningState): SigningNotice | null {
  if (state.status === 'draft')
    return {
      tone: 'info',
      text: 'This agreement is a draft. Submit it for review on the Negotiate tab; it is signed once every required party has approved it.',
      negotiate: true,
    };
  if (state.status === 'in_review') {
    if (state.can_sign) return null;
    const waiting = state.approvals_missing;
    return {
      tone: 'warn',
      text: waiting.length
        ? `Signing opens when every required party has approved version ${state.version}. Waiting for the approval of ${nameList(waiting)}.`
        : `Signing opens when every required party has approved version ${state.version}.`,
      negotiate: true,
    };
  }
  if (state.signed_document)
    return {
      tone: 'ok',
      text: `Every required party signed version ${state.signed_document.version}, which activated this agreement. The signed PDF is stored with it.`,
      negotiate: false,
    };
  return {
    tone: 'info',
    text: 'This agreement left review before signatures were recorded, so it has no signed PDF.',
    negotiate: false,
  };
}

/**
 * The line above the signing checklist.
 *
 * @param state - The signing state.
 * @returns E.g. `1 of 2 required parties have signed version 3.`
 */
export function signingSummary(state: SigningState): string {
  const required = state.parties.filter((party) => party.required);
  const done = required.filter((party) => party.signed).length;
  if (state.complete) return `Every required party has signed version ${state.version}.`;
  const tail = state.can_sign ? ' The last signature activates the agreement.' : '';
  return `${done} of ${required.length} required ${required.length === 1 ? 'party has' : 'parties have'} signed version ${state.version}.${tail}`;
}

/**
 * What a checklist row says under the party's name.
 *
 * @param row - The party's row.
 * @param version - The agreement's current version.
 * @param when - Formats a timestamp for display.
 * @returns The line.
 */
export function partySignatureLine(
  row: PartySignature,
  version: number,
  when: (iso: string) => string,
): string {
  if (!row.required) return 'Observer: follows the agreement and does not sign.';
  if (!row.signed) return `Version ${version} is waiting for this party’s signature.`;
  const who = [row.signer_name, row.signer_title].filter(Boolean).join(', ');
  const at = row.signed_at ? ` on ${when(row.signed_at)}` : '';
  return `Signed version ${version}${who ? ` by ${who}` : ''}${at}.`;
}

/**
 * The required parties that can still sign the current version.
 *
 * @param state - The signing state.
 * @returns Their names, in the agreement's order; empty when nobody can sign now.
 */
export function unsignedParties(state: SigningState): string[] {
  if (!state.can_sign) return [];
  return state.parties.filter((row) => row.required && !row.signed).map((row) => row.party);
}

/**
 * Why a signature block cannot be sent yet.
 *
 * @param block - What the signer filled in.
 * @returns The reason, or `null` when it can be sent.
 */
export function signatureBlockProblem(block: SignatureBlock): string | null {
  if (!block.party) return 'Choose the party you are signing for.';
  if (!block.signerName.trim()) return 'Enter your full name.';
  if (block.signerName.length > MAX_SIGNER_NAME)
    return `Your name can be at most ${MAX_SIGNER_NAME} characters.`;
  if (block.signerTitle.length > MAX_SIGNER_TITLE)
    return `Your title can be at most ${MAX_SIGNER_TITLE} characters.`;
  if (!block.acknowledged) return 'Tick the acknowledgment to sign.';
  return null;
}

/**
 * A file size for display.
 *
 * @param bytes - The size.
 * @returns E.g. `34 KB`.
 */
export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

// ----------------------------------------------------------------------------------- BFF checks
type Picked<T> = { ok: true; body: T } | { ok: false; error: string };

const SIGN_FIELDS = ['party', 'version', 'signer_name', 'signer_title', 'acknowledged'];

/**
 * Check a signature before it is sent to REST (`POST /api/agreements/{id}/sign`).
 *
 * Only the fields of a signature block pass: the address a signature came from is REST's to
 * establish, never the browser's to send.
 *
 * @param body - `{ party, version, signer_name, signer_title?, acknowledged }`.
 * @returns The body for REST, or why it is refused.
 */
export function pickSignBody(body: unknown): Picked<Record<string, unknown>> {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => !SIGN_FIELDS.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a field of a signature.` };
  if (typeof doc.party !== 'string' || !doc.party.trim() || doc.party.length > 200)
    return { ok: false, error: 'party must name a party of the agreement.' };
  if (typeof doc.version !== 'number' || !Number.isInteger(doc.version) || doc.version < 1)
    return { ok: false, error: 'version must be the version you are signing.' };
  if (
    typeof doc.signer_name !== 'string' ||
    !doc.signer_name.trim() ||
    doc.signer_name.length > MAX_SIGNER_NAME
  )
    return { ok: false, error: `signer_name must be 1 to ${MAX_SIGNER_NAME} characters.` };
  const out: Record<string, unknown> = {
    party: doc.party.trim(),
    version: doc.version,
    signer_name: doc.signer_name.trim(),
  };
  if (doc.signer_title !== undefined && doc.signer_title !== null) {
    if (typeof doc.signer_title !== 'string' || doc.signer_title.length > MAX_SIGNER_TITLE)
      return { ok: false, error: `signer_title must be at most ${MAX_SIGNER_TITLE} characters.` };
    if (doc.signer_title.trim()) out.signer_title = doc.signer_title.trim();
  }
  if (doc.acknowledged !== true) return { ok: false, error: 'Tick the acknowledgment to sign.' };
  out.acknowledged = true;
  return { ok: true, body: out };
}

/**
 * The `X-Forwarded-For` header the BFF sends REST with a signature, so the signer's address — not
 * this server's — is the one recorded. REST reads the last entry (its
 * `APIOME_AGREEMENT_SIGNATURE_TRUSTED_PROXY_HOPS`, default 1).
 *
 * @param clientIp - What `resolveClientIp` made of the browser's request (`unknown` for none).
 * @returns The header to add, or nothing when the address is unknown or not address-shaped.
 */
export function signerAddressHeader(clientIp: string): Record<string, string> | undefined {
  const ip = clientIp.trim();
  // Digits, hex, dots and colons only: nothing that could add a second entry or another header.
  if (!ip || ip === 'unknown' || ip.length > 45 || !/^[0-9a-fA-F:.]+$/.test(ip)) return undefined;
  return { 'X-Forwarded-For': ip };
}
