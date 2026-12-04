'use client';

import { AgreementFrame, TermsPreview } from '@/app/components/ade/agreements';

/**
 * The Preview tab inside the agreement's frame (CAG-1.2, #6976).
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export function AgreementPreviewClient({ id }: { id: string }) {
  return (
    <AgreementFrame id={id} tab="preview">
      {(api) => <TermsPreview {...api} />}
    </AgreementFrame>
  );
}
