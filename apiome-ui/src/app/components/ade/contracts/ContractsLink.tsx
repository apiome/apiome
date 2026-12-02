'use client';

import Link from 'next/link';
import { Badge } from '@/app/components/ui/Badge';
import { count } from '@lib/contracts-check-payload';
import { listRoute } from '@lib/contracts-list';
import { verdictText, type ContractVerdict } from '@lib/contracts-overview';
import { runsRoute } from '@lib/contracts-runs';

/**
 * A contract count and its latest verdict, as a link into Contracts (SCT-6.7, #7409).
 *
 * Without `version` it opens **All contracts** for the project; with one it opens **Runs** for that
 * version, over every date, because the newest run may be older than the page's 30 days.
 *
 * @param props.project - The project's or Catalog item's handle (or id).
 * @param props.version - The version label, for a version's row.
 * @param props.contracts - How many contracts.
 * @param props.verdict - Their worst latest verdict.
 * @param props.testId - The link's test id.
 * @returns The link, or `null` when there are no contracts.
 */
export function ContractsLink({
  project,
  version,
  contracts,
  verdict,
  testId,
}: {
  project: string;
  version?: string;
  contracts: number;
  verdict: ContractVerdict;
  testId: string;
}) {
  if (contracts < 1) return null;
  const shown = verdictText(verdict);
  return (
    <Link
      href={version ? runsRoute({ project, version, date: 'any' }) : listRoute({ project })}
      className="ctx-link"
      title={version ? 'Contract runs against this version' : 'Contracts of this project'}
      data-testid={testId}
    >
      {count(contracts, 'contract')}
      <Badge status={shown.status} dot>
        {shown.label}
      </Badge>
    </Link>
  );
}
