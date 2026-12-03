import { ContractsCheckClient } from '@/app/components/ade/contractsCheck';
import { readCheckQuery } from '@lib/contracts-check';

/**
 * `/ade/dashboard/contracts/check` — **Check a payload** (SCT-6.2, #7404): check a request, a
 * response or both against an operation of a project version — or, since SCT-9.5 (#7480), a payload
 * on its own against one schema — without saving anything. `?project=`, `?version=`, `?against=`
 * (`operation`, `schema`), `?operation=` or `?schema=`, `?profile=` (`strict`, `balanced`,
 * `lenient`), `?mode=` (`provider`, `consumer`) and `?source=` (`form`, `paste`, `upload`) are kept
 * in the address; a payload never is. A thin server wrapper that unwraps the query.
 *
 * @param props - The query.
 * @returns The page.
 */
export default async function ContractsCheckPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  return <ContractsCheckClient query={readCheckQuery(await searchParams)} />;
}
