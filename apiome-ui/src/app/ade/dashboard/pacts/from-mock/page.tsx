import { FromMockClient } from '@/app/components/ade/pactFromMock';
import { readFromMockPrefill } from '@lib/pact-from-mock';

/**
 * `/ade/dashboard/pacts/from-mock` — **Generate a pact from a mock** (PFX-9.3, #7321): record a
 * consumer's calls to a hosted mock, see them grouped, choose how strict the pact is, review the
 * change since the last pact, publish. `?project=`, `?version=`, `?consumer=` and
 * `?consumerVersion=` pre-fill the first section; anything else in the address is reported on the
 * page. A thin server wrapper that unwraps the query.
 *
 * @param props - The query.
 * @returns The page.
 */
export default async function PactFromMockPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  return <FromMockClient prefill={readFromMockPrefill(await searchParams)} />;
}
