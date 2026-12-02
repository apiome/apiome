import { ContractsSettingsClient } from '@/app/components/ade/contractsSettings';

/**
 * `/ade/dashboard/contracts/settings` — the Contracts settings (SCT-6.8, #7410): the defaults a new
 * contract and the Check page start with, run retention, workspace-wide ignore rules, the agents
 * switch and the publish-gate policy. Read-only without `contracts:delete`.
 *
 * @returns The page.
 */
export default function ContractsSettingsPage() {
  return <ContractsSettingsClient />;
}
