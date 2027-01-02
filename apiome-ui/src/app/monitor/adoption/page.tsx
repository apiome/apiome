import AdoptionDashboard from './AdoptionDashboard';

/**
 * The monitor site's second page (OPS-1.25, #8200): the Adoption dashboard, at `/monitor/adoption`.
 *
 * The gate is `../layout.tsx`, as for Operations: anyone with the monitor site's password, and
 * nobody else. Read-only: its controls change the address and nothing else, but for signing out.
 *
 * @returns The Adoption dashboard.
 */
export default function MonitorAdoptionPage() {
  return <AdoptionDashboard />;
}
