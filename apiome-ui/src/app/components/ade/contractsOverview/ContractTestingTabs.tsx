'use client';

/**
 * The **Contracts** tab row (SCT-6.1, #7403) — drawn in the header of every Contracts page.
 *
 * Authority: `docs/mockups/contract-testing/overview.html` (`nav.tabs` under the title): Overview ·
 * Check · Contracts · Runs · Workflows · Settings. Only screens that exist are drawn
 * ({@link shippedTabs}); each SCT-EPIC-6 issue turns its tab on in `lib/contracts-overview.ts`, so
 * the row never holds a link to a page that is not there (DESIGN.md §10).
 *
 * Each tab is a route, so the strip is `<nav>` + `<Link>` wearing the shared tab classes
 * (`ui/tabStyles`), with `aria-current="page"` on the page's own tab. The page says which tab it
 * belongs to (`active`), because a page can nest under another tab's route and fixture renders have
 * no router.
 */

import * as React from 'react';
import Link from 'next/link';
import { ClipboardList, History, LayoutDashboard, ScanSearch, Settings2, Workflow } from 'lucide-react';
import { TAB_LIST_CLASS, tabTriggerClass } from '@/app/components/ui/tabStyles';
import { shippedTabs, type ContractTestingTab, type ContractTestingTabId } from '@lib/contracts-overview';

/** The glyph each tab draws, matching the mockup's lucide names. */
const TAB_ICON: Readonly<
  Record<ContractTestingTabId, React.ComponentType<{ className?: string; 'aria-hidden'?: boolean }>>
> = {
  overview: LayoutDashboard,
  check: ScanSearch,
  contracts: ClipboardList,
  runs: History,
  workflows: Workflow,
  settings: Settings2,
};

/** Props for {@link ContractTestingTabs}. */
export interface ContractTestingTabsProps {
  /** The tab the page belongs to. */
  active: ContractTestingTabId;
  /** The tabs to draw; defaults to the shipped ones. Tests pass the full list. */
  tabs?: readonly ContractTestingTab[];
}

/**
 * The tab row.
 *
 * @param props - The page's tab.
 * @returns A navigation landmark holding one link per shipped Contracts page.
 */
export function ContractTestingTabs({ active, tabs = shippedTabs() }: ContractTestingTabsProps) {
  return (
    <nav aria-label="Contracts" className={TAB_LIST_CLASS} data-testid="contracts-tabs">
      {tabs.map((tab) => {
        const Icon = TAB_ICON[tab.id];
        const isActive = tab.id === active;
        return (
          <Link
            key={tab.id}
            href={tab.href}
            title={tab.description}
            aria-current={isActive ? 'page' : undefined}
            data-testid={`contracts-tab-${tab.id}`}
            className={tabTriggerClass({ active: isActive })}
          >
            <Icon className="ctx-tab__glyph" aria-hidden />
            {tab.label}
          </Link>
        );
      })}
    </nav>
  );
}

export default ContractTestingTabs;
