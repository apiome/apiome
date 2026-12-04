'use client';

/**
 * Ship → Agreements — `/ade/dashboard/agreements` (CAG-1.2, #6976).
 *
 * The workspace's SLA agreements, newest first: title (opening its **Terms**), parties, status,
 * how many clauses, and when it last changed. A plain list until the agreements dashboard
 * (CAG-1.6) replaces it. **Templates** (CAG-1.3, #6977) opens the template gallery, where a draft is
 * started from a template; the REST API creates one from scratch.
 */

import * as React from 'react';
import Link from 'next/link';
import { LayoutTemplate, RefreshCw } from 'lucide-react';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { Badge, Button, EmptyState } from '@/app/components/ui';
import { AGREEMENT_TEMPLATES_ROUTE } from '@lib/agreement-templates';
import { STATUS_LABELS, agreementTabHref, partiesLine, type Agreement } from '@lib/agreements';
import { fetchAgreements } from './agreementsApi';
import { AGREEMENT_STATUS_BADGE } from './statusBadge';

/**
 * The agreements list.
 *
 * @returns The page.
 */
export function AgreementsListClient() {
  const [agreements, setAgreements] = React.useState<Agreement[] | null>(null);
  const [failure, setFailure] = React.useState<string | null>(null);

  const load = React.useCallback(async () => {
    setFailure(null);
    const answer = await fetchAgreements();
    if (answer.ok) setAgreements(answer.agreements);
    else {
      setAgreements(null);
      setFailure(answer.message);
    }
  }, []);

  React.useEffect(() => {
    void load();
  }, [load]);

  return (
    <Page>
      <PageHeader
        breadcrumb={[
          { label: 'Home', href: '/ade/dashboard' },
          { label: 'Ship' },
          { label: 'Agreements' },
        ]}
        title="Agreements"
        description="SLA agreements between organizations: their terms, parties and status."
        actions={
          <Button asChild variant="primary" data-testid="agr-open-templates">
            <Link href={AGREEMENT_TEMPLATES_ROUTE}>
              <LayoutTemplate aria-hidden />
              Templates
            </Link>
          </Button>
        }
      />
      <PageBody>
        {failure ? (
          <EmptyState
            variant="compact"
            surface={false}
            tone="danger"
            title="The agreements could not be read"
            description={failure}
            action={
              <Button variant="soft" onClick={() => void load()}>
                <RefreshCw aria-hidden />
                Try again
              </Button>
            }
          />
        ) : agreements === null ? (
          <p className="agr-note" data-testid="agr-list-loading">
            Reading your agreements…
          </p>
        ) : agreements.length === 0 ? (
          <EmptyState
            variant="compact"
            surface={false}
            title="No agreements yet"
            description="Start one from a template, or create one with the REST API."
            action={
              <Button asChild variant="soft">
                <Link href={AGREEMENT_TEMPLATES_ROUTE}>
                  <LayoutTemplate aria-hidden />
                  Browse templates
                </Link>
              </Button>
            }
            data-testid="agr-list-empty"
          />
        ) : (
          <div className="agr-table-wrap">
            <table className="agr-table" data-testid="agr-list">
              <caption className="sr-only">Agreements in this workspace</caption>
              <thead>
                <tr>
                  <th scope="col">Agreement</th>
                  <th scope="col">Parties</th>
                  <th scope="col">Status</th>
                  <th scope="col">Clauses</th>
                  <th scope="col">Version</th>
                </tr>
              </thead>
              <tbody>
                {agreements.map((agreement) => (
                  <tr key={agreement.id}>
                    <td>
                      <Link className="agr-name" href={agreementTabHref(agreement.id, 'terms')}>
                        {agreement.title}
                      </Link>
                    </td>
                    <td>{partiesLine(agreement.parties)}</td>
                    <td>
                      <Badge status={AGREEMENT_STATUS_BADGE[agreement.status]}>
                        {STATUS_LABELS[agreement.status]}
                      </Badge>
                    </td>
                    <td className="agr-num">{agreement.terms.length}</td>
                    <td className="agr-num">v{agreement.version}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </PageBody>
    </Page>
  );
}
