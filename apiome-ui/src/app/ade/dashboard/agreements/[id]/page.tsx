import { redirect } from 'next/navigation';
import { agreementTabHref } from '@lib/agreements';

/**
 * `/ade/dashboard/agreements/[id]` — an agreement opens on its **Terms** tab (CAG-1.2, #6976).
 *
 * @param props - The agreement's id.
 */
export default async function AgreementPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  redirect(agreementTabHref(id, 'terms'));
}
