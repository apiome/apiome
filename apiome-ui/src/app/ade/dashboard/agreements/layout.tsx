import * as React from 'react';

import UnreleasedFeatureGate from '@/app/components/shell/UnreleasedFeatureGate';

/**
 * Contract Agreements are held back for 1.0 (SCP-7, #8042; `lib/feature-release.ts`): REST's
 * switch `FEATURE_AGREEMENTS` is off, so every page under this route (the list, the template
 * gallery and each agreement's tabs) answers with the "not available yet" state until the
 * feature id leaves the unreleased set, when the Contract Agreements roadmap is finished.
 */
export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <UnreleasedFeatureGate feature="agreements">{children}</UnreleasedFeatureGate>;
}
