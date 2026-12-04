/**
 * The agreements dashboard's counts — CAG-1.6 (#6980).
 *
 * `GET` answers how many agreements are active, end this month, end within 90 days and are in
 * violation. Runs as the signed-in user: tenancy and `agreements:view` are REST's.
 */

import { readDashboard } from '@lib/agreements-proxy';
import { answerWithContractsCall } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function GET() {
  return answerWithContractsCall((call) => readDashboard(call));
}
