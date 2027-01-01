import OperationsDashboard from './operations/OperationsDashboard';

/**
 * The monitor site (OPS-1.26, #8383): what a signed-in reader sees at `/monitor`.
 *
 * The gate is `layout.tsx`. The page is the Operations dashboard (OPS-1.8, #8179): service health,
 * the key figures, Traffic, Jobs, Database, Machines and storage, and Safety net, read from the monitor API. Read-only: its controls
 * change the address and nothing else, but for signing out.
 *
 * @returns The monitor site's page.
 */
export default function MonitorPage() {
  return <OperationsDashboard />;
}
