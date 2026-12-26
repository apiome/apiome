import { PageNotFound } from '@/app/components/errors/PageNotFound';

/** An unknown address outside the dashboards (RCU-16, #7820). */
export default function RootNotFound() {
  return <PageNotFound homeHref="/ade" homeLabel="Go to Apiome home" />;
}
