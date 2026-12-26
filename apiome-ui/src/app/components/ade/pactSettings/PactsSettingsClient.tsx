'use client';

/**
 * **Pacts settings** — `/ade/dashboard/pacts/settings` (PFX-8.14, #7311; PFX-8.15, #7312), built to
 * `docs/mockups/pacts/settings.html`. The page opens on **Clean-up** (`CleanupTab`); `?tab=secrets`,
 * `?tab=ci` and `?tab=agents` are the PFX-8.15 tabs, `?tab=capture` is RMK-6's (#7730); the **Verification schedule** tab
 * (`?tab=verification`) is PFX-6.2's `VerificationSettingsClient`. No primary action in the header:
 * each tab owns its one primary (mockup Notes, §1.2).
 */

import type * as React from 'react';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { PACTS_ROUTE } from '@lib/pact-overview';
import { SETTINGS_DESCRIPTION, SETTINGS_TITLE } from '@lib/pact-retention';
import { PactsTabs } from '../pactOverview/PactsTabs';
import AgentsTab from './AgentsTab';
import CaptureTab from './CaptureTab';
import CiTab from './CiTab';
import CleanupTab from './CleanupTab';
import SecretsTab from './SecretsTab';
import { SettingsTabs, type SettingsTab } from './SettingsTabs';

/** The tabs this component draws (Verification schedule is its own client). */
export type PactsSettingsTab = Exclude<SettingsTab, 'verification'>;

/** What each tab shows. */
const TAB_CONTENT: Record<PactsSettingsTab, React.ComponentType> = {
  cleanup: CleanupTab,
  secrets: SecretsTab,
  ci: CiTab,
  capture: CaptureTab,
  agents: AgentsTab,
};

/**
 * The page on one of its tabs.
 *
 * @param props - The tab to show (Clean-up when omitted).
 * @returns The page.
 */
export default function PactsSettingsClient({ tab = 'cleanup' }: { tab?: PactsSettingsTab }) {
  const TabContent = TAB_CONTENT[tab];
  return (
    <Page>
      <PageHeader
        tabs={<PactsTabs active="settings" />}
        title={SETTINGS_TITLE}
        breadcrumb={[{ label: 'Home', href: '/ade/dashboard' }, { label: 'Pacts', href: PACTS_ROUTE }, { label: 'Settings' }]}
        description={SETTINGS_DESCRIPTION}
      />
      <PageBody>
        <SettingsTabs active={tab} />
        <TabContent />
      </PageBody>
    </Page>
  );
}
