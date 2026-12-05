import { AgreementDataSharingClient } from './AgreementDataSharingClient';

/**
 * `/ade/dashboard/agreements/[id]/data-sharing` — Schema-Based Data Sharing (CAG-2.1, #6981): the
 * schema classes the agreement shares, their properties, access and handling requirements. A thin
 * server wrapper that unwraps the id.
 *
 * @param props - The agreement's id.
 * @returns The page.
 */
export default async function AgreementDataSharingPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  return <AgreementDataSharingClient id={id} />;
}
