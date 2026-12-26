import { notFound } from 'next/navigation';

/**
 * Every address under this segment that no other page answers (RCU-16, #7820). Next would send it
 * to the root not-found page, without the navigation; from here it reaches `../not-found.tsx`.
 */
export default function MissingDashboardPage() {
  notFound();
}
