'use client';

/**
 * The frame of one agreement's pages — CAG-1.2 (#6976): the header (title, status, parties) and the
 * **Terms** / **Data sharing** / **Consent** / **Usage** / **Preview** / **Negotiate** / **Sign** /
 * **Renewal** tab row (Data sharing from CAG-2.1, #6981; Consent from CAG-2.2, #6982; Usage from
 * CAG-2.4, #6984; Negotiate from CAG-1.4, #6978; Sign from CAG-1.5, #6979; Renewal from CAG-2.3,
 * #6983), around the tab's content. The header's **Save as template**
 * (CAG-1.3, #6977) saves the agreement as a custom template of the workspace.
 *
 * It reads the agreement once and hands it to the tab, with a setter so a save updates the header
 * too. Each tab is a route (`/ade/dashboard/agreements/[id]/terms`, `…/data-sharing`, `…/consent`,
 * `…/usage`, `…/preview`, `…/negotiate`, `…/sign`, `…/renewal`), so the row is a
 * `<nav>` of links wearing the shared tab classes, `aria-current="page"` on the open one.
 */

import * as React from 'react';
import Link from 'next/link';
import {
  Activity,
  BookmarkPlus,
  CalendarClock,
  Database,
  FileText,
  ListChecks,
  MessagesSquare,
  PenLine,
  RefreshCw,
  ShieldCheck,
} from 'lucide-react';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { Badge, Button, EmptyState } from '@/app/components/ui';
import { TAB_LIST_CLASS, tabTriggerClass } from '@/app/components/ui/tabStyles';
import {
  AGREEMENTS_ROUTE,
  STATUS_LABELS,
  agreementTabHref,
  partiesLine,
  type Agreement,
} from '@lib/agreements';
import { fetchAgreement } from './agreementsApi';
import { SaveAsTemplateDialog } from './SaveAsTemplateDialog';
import { AGREEMENT_STATUS_BADGE } from './statusBadge';

/** One tab of an agreement. */
export type AgreementTab =
  | 'terms'
  | 'data-sharing'
  | 'consent'
  | 'usage'
  | 'preview'
  | 'negotiate'
  | 'sign'
  | 'renewal';

/** The tabs in order, with the name each shows (also the last crumb of the breadcrumb). */
const TABS = [
  { id: 'terms' as const, label: 'Terms', Icon: ListChecks },
  { id: 'data-sharing' as const, label: 'Data sharing', Icon: Database },
  { id: 'consent' as const, label: 'Consent', Icon: ShieldCheck },
  { id: 'usage' as const, label: 'Usage', Icon: Activity },
  { id: 'preview' as const, label: 'Preview', Icon: FileText },
  { id: 'negotiate' as const, label: 'Negotiate', Icon: MessagesSquare },
  { id: 'sign' as const, label: 'Sign', Icon: PenLine },
  { id: 'renewal' as const, label: 'Renewal', Icon: CalendarClock },
];

/** What the frame hands its tab. */
export interface AgreementFrameApi {
  agreement: Agreement;
  /** Replace the agreement after a save, or reload it from REST when called with nothing. */
  update: (next?: Agreement) => void;
}

/**
 * The tab row.
 *
 * @param props - The agreement's id and the open tab.
 * @returns A navigation landmark with one link per tab.
 */
function AgreementTabs({ id, active }: { id: string; active: AgreementTab }) {
  return (
    <nav aria-label="Agreement" className={TAB_LIST_CLASS} data-testid="agr-tabs">
      {TABS.map(({ id: tab, label, Icon }) => (
        <Link
          key={tab}
          href={agreementTabHref(id, tab)}
          aria-current={tab === active ? 'page' : undefined}
          className={tabTriggerClass({ active: tab === active })}
          data-testid={`agr-tab-${tab}`}
        >
          <Icon className="ctx-tab__glyph" aria-hidden />
          {label}
        </Link>
      ))}
    </nav>
  );
}

/**
 * One agreement's page.
 *
 * @param props - The agreement's id, the open tab, and the tab's content as a render function.
 * @returns The page.
 */
export function AgreementFrame({
  id,
  tab,
  children,
}: {
  id: string;
  tab: AgreementTab;
  children: (api: AgreementFrameApi) => React.ReactNode;
}) {
  const [agreement, setAgreement] = React.useState<Agreement | null>(null);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [saving, setSaving] = React.useState(false);

  const load = React.useCallback(async () => {
    setFailure(null);
    const answer = await fetchAgreement(id);
    if (answer.ok) setAgreement(answer.agreement);
    else setFailure(answer.message);
  }, [id]);

  React.useEffect(() => {
    void load();
  }, [load]);

  const update = React.useCallback(
    (next?: Agreement) => {
      if (next) setAgreement(next);
      else void load();
    },
    [load],
  );

  const tabLabel = TABS.find((entry) => entry.id === tab)?.label ?? 'Terms';
  return (
    <Page>
      <PageHeader
        breadcrumb={[
          { label: 'Home', href: '/ade/dashboard' },
          { label: 'Ship' },
          { label: 'Agreements', href: AGREEMENTS_ROUTE },
          { label: tabLabel },
        ]}
        title={agreement ? agreement.title : 'Agreement'}
        badge={
          agreement ? (
            <Badge status={AGREEMENT_STATUS_BADGE[agreement.status]} data-testid="agr-status">
              {STATUS_LABELS[agreement.status]}
            </Badge>
          ) : null
        }
        description={agreement ? partiesLine(agreement.parties) : undefined}
        tabs={<AgreementTabs id={id} active={tab} />}
        actions={
          agreement ? (
            <Button
              variant="outline"
              onClick={() => setSaving(true)}
              data-testid="agr-save-template"
            >
              <BookmarkPlus aria-hidden />
              Save as template
            </Button>
          ) : null
        }
      />
      <PageBody>
        {failure ? (
          <EmptyState
            variant="compact"
            surface={false}
            tone="danger"
            title="The agreement could not be read"
            description={failure}
            action={
              <Button variant="soft" onClick={() => void load()}>
                <RefreshCw aria-hidden />
                Try again
              </Button>
            }
          />
        ) : !agreement ? (
          <p className="agr-note" data-testid="agr-loading">
            Reading the agreement…
          </p>
        ) : (
          children({ agreement, update })
        )}
      </PageBody>
      {agreement ? (
        <SaveAsTemplateDialog open={saving} onOpenChange={setSaving} agreement={agreement} />
      ) : null}
    </Page>
  );
}
