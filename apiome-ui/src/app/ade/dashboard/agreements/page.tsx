import { AgreementsDashboard } from '@/app/components/ade/agreements';

/**
 * Ship → Agreements — `/ade/dashboard/agreements` (CAG-1.6, #6980): the agreements dashboard —
 * summary, views and the list. A thin server wrapper; the dashboard is client-side.
 *
 * @returns The page.
 */
export default function AgreementsPage() {
  return <AgreementsDashboard />;
}
