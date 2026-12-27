'use client';

/**
 * The reader's sign-in state on a portal (tenant) page — PCX-1.1 (#5889).
 *
 * Signed in to *this* tenant, it shows the reader's address and a **Sign out** button; otherwise a
 * **Sign in** link that returns here afterwards. A session for another tenant counts as signed out here.
 * The page is cached, so it arrives signed out and the reader comes from the surrounding
 * `ReaderProvider` (RCB-30, #7609).
 */

import Link from 'next/link';

import { withBasePath } from '../../../lib/basePath';
import { portalPath } from '../../../lib/portal/session';
import { useReader } from './ReaderProvider';

interface ReaderStatusProps {
  /** The portal the page belongs to. */
  tenantSlug: string;
  /** The page to return to after signing in. */
  returnTo: string;
}

export function ReaderStatus({ tenantSlug, returnTo }: ReaderStatusProps) {
  const email = useReader();

  if (!email) {
    return (
      <Link
        className="reader-chip"
        href={portalPath('/portal/sign-in', { tenant: tenantSlug, return_to: returnTo })}
        data-testid="reader-sign-in-link"
      >
        <span>Reader access</span>
        <span className="reader-chip-action">Sign in</span>
      </Link>
    );
  }

  return (
    <form method="post" action={withBasePath('/portal/sign-out')} className="reader-chip" data-testid="reader-chip">
      <span>
        Signed in as <strong>{email}</strong>
      </span>
      <button type="submit" className="reader-chip-action">
        Sign out
      </button>
    </form>
  );
}
