import { PageNotFound } from '@/app/components/errors/PageNotFound';

/** An unknown dashboard address; the rail stays (RCU-16, #7820). */
export default function DashboardNotFound() {
  return <PageNotFound inShell homeHref="/ade/dashboard" homeLabel="Go to Home" />;
}
