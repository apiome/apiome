import IncidentsClient from './IncidentsClient';

/**
 * Incidents (`/admin/dashboard/incidents`, OPS-1.17, #8190).
 *
 * Auth gating happens in the shared dashboard layout (`../layout.tsx` redirects to `/admin`
 * without a valid signed session), and every call goes through the super-admin proxy routes
 * (`/api/admin/incidents`), which verify the session again.
 */
export default function AdminIncidentsPage() {
  return <IncidentsClient />;
}
