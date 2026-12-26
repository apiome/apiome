import { PageNotFound } from '@/app/components/errors/PageNotFound';

/** An unknown admin address; the admin sidebar stays (RCU-16, #7820). */
export default function AdminDashboardNotFound() {
  return <PageNotFound inShell homeHref="/admin/dashboard" homeLabel="Go to Overview" />;
}
