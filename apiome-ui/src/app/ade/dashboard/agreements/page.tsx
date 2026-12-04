import { AgreementsListClient } from '@/app/components/ade/agreements';

/**
 * Ship → Agreements — `/ade/dashboard/agreements` (CAG-1.2, #6976): the workspace's SLA
 * agreements. A thin server wrapper; the list is client-side.
 *
 * @returns The page.
 */
export default function AgreementsPage() {
  return <AgreementsListClient />;
}
