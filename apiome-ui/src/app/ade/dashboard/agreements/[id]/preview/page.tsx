import { AgreementPreviewClient } from './AgreementPreviewClient';

/**
 * `/ade/dashboard/agreements/[id]/preview` — an agreement's terms as a legal-style document
 * (CAG-1.2, #6976). A thin server wrapper that unwraps the id.
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export default async function AgreementPreviewPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <AgreementPreviewClient id={id} />;
}
