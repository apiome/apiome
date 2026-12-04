import { AgreementSignClient } from './AgreementSignClient';

/**
 * `/ade/dashboard/agreements/[id]/sign` — Contract Signing & Activation (CAG-1.5, #6979): the
 * agreement read-only, then the signature block. Each required party signs the approved version;
 * the last signature activates the agreement and stores its signed PDF. A thin server wrapper that
 * unwraps the id.
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export default async function AgreementSignPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AgreementSignClient id={id} />;
}
