'use client';

/**
 * An agreement's **Consent** tab — CAG-2.2 (#6982), Consent Tracking Engine.
 *
 * * **Summary** — the agreement's consent status (`All consented`, `Partial`, `Missing`, `No data
 *   shared`), how many shared classes have active consent and how many grants expire within 30 days.
 * * **Shared classes** — per class the agreement's Data sharing tab names: consented or missing, the
 *   active grants and the soonest expiry.
 * * **Consent log** — every grant, newest first, filtered by status, with its party, class,
 *   collection method, grant day and status (an active grant past its expiry already reads
 *   **Expired**). **View** opens the grant: its evidence, its log and **Revoke consent**.
 * * **Record consent** adds a grant (only while the agreement is in review or in effect);
 *   **Export CSV** / **Export JSON** download the whole log for compliance reporting.
 * * **Data recall** — CAG-2.5 (#6985): **Revoke consent** (from a grant, or the
 *   `/consent/revoke?grant=<id>` link) asks for a reason and a deletion deadline, then sends the
 *   consumer parties a recall notice; the section tracks each notice's acknowledgement and deletion
 *   confirmation. A class whose last consent was revoked reads **Suspended**, and the agreement
 *   **Partially active**.
 */

import * as React from 'react';
import Link from 'next/link';
import { Download, Plus, RefreshCw } from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  EmptyState,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/app/components/ui';
import { Stat, StatGrid } from '@/app/components/ui/metrics';
import {
  AGGREGATE_CONSENT,
  COLLECTION_METHODS,
  CONSENT_STATUSES,
  CONSENT_STATUS_IDS,
  PARTY_KINDS,
  consentClassLine,
  formatConsentDay,
  grantTimeline,
  type ConsentGrant,
  type ConsentStatus,
  type ConsentSummary,
} from '@lib/agreement-consent';
import {
  REVOCATION_MOVES,
  consumerParties,
  formatRecallDay,
  type ConsentRevocation,
} from '@lib/agreement-recall';
import { agreementTabHref } from '@lib/agreements';
import type { AgreementFrameApi } from './AgreementFrame';
import {
  consentExportUrl,
  fetchConsentGrant,
  fetchConsentGrants,
  fetchConsentSummary,
} from './agreementsApi';
import { ConsentGrantDialog } from './ConsentGrantDialog';
import { RecallNotices } from './RecallNotices';
import { RecordConsentDialog } from './RecordConsentDialog';
import { RevokeConsentDialog, type RevokeTarget } from './RevokeConsentDialog';

/** The status filter's value: one status, or every grant. */
type Filter = ConsentStatus | 'all';

/** What the tab has read. */
type Loaded =
  | { phase: 'loading' }
  | { phase: 'failed'; message: string }
  | { phase: 'ready'; summary: ConsentSummary; grants: ConsentGrant[]; more: boolean };

/**
 * The shared classes and how consent stands for each.
 *
 * @param props - The summary.
 * @returns A table, or a note sending the reader to the Data sharing tab when nothing is shared.
 */
function SharedClasses({ summary, agreementId }: { summary: ConsentSummary; agreementId: string }) {
  if (!summary.classes.length) {
    return (
      <EmptyState
        variant="compact"
        title="This agreement shares no schema class"
        description="Consent covers the classes an agreement shares. Name them on the Data sharing tab."
        action={
          <Button asChild variant="soft">
            <Link href={agreementTabHref(agreementId, 'data-sharing')}>Open Data sharing</Link>
          </Button>
        }
        data-testid="agr-consent-no-classes"
      />
    );
  }
  return (
    <div className="agr-table-wrap">
      <table className="agr-table" data-testid="agr-consent-classes">
        <caption className="sr-only">Consent for each shared class</caption>
        <thead>
          <tr>
            <th scope="col">Shared class</th>
            <th scope="col">Consent</th>
            <th scope="col">Active grants</th>
            <th scope="col">Next expiry</th>
          </tr>
        </thead>
        <tbody>
          {summary.classes.map((row) => (
            <tr
              key={`${row.class_schema_id}-${row.class_name}`}
              data-testid={`agr-consent-class-${row.class_name}`}
            >
              <td>{consentClassLine(row)}</td>
              <td>
                {row.suspended ? (
                  <Badge status="revoked" dot title="Consent was revoked: sharing is suspended">
                    Suspended
                  </Badge>
                ) : (
                  <Badge status={row.consented ? 'active' : 'failed'} dot>
                    {row.consented ? 'Consented' : 'Missing'}
                  </Badge>
                )}
              </td>
              <td className="agr-num">
                {row.active_grants}
                {row.expiring_soon ? (
                  <span className="agr-note"> · {row.expiring_soon} expiring soon</span>
                ) : null}
              </td>
              <td className="agr-num">
                {row.consented
                  ? row.next_expiry
                    ? formatConsentDay(row.next_expiry)
                    : 'Never'
                  : '—'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/**
 * The consent log's table.
 *
 * @param props - The grants and `onView`, called with the grant to open.
 * @returns The table.
 */
function GrantTable({ grants, onView }: { grants: ConsentGrant[]; onView: (id: string) => void }) {
  return (
    <div className="agr-table-wrap">
      <table className="agr-table" data-testid="agr-consent-grants">
        <caption className="sr-only">Consent grants, newest first</caption>
        <thead>
          <tr>
            <th scope="col">Granting party</th>
            <th scope="col">Shared class</th>
            <th scope="col">Method</th>
            <th scope="col">Granted</th>
            <th scope="col">Status</th>
            <th scope="col">Evidence</th>
            <th scope="col">
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {grants.map((grant) => {
            const status = CONSENT_STATUSES[grant.status];
            return (
              <tr key={grant.id} data-testid={`agr-consent-row-${grant.id}`}>
                <td>
                  <span className="agc-party">
                    <span className="agc-party__name">{grant.granting_party}</span>
                    <span className="agr-note">
                      {PARTY_KINDS[grant.granting_party_kind]}
                      {grant.granting_party_reference ? ` · ${grant.granting_party_reference}` : ''}
                    </span>
                  </span>
                </td>
                <td>{consentClassLine(grant)}</td>
                <td>{COLLECTION_METHODS[grant.collection_method]}</td>
                <td className="agr-num">{formatConsentDay(grant.granted_at)}</td>
                <td>
                  <span className="agc-status">
                    <Badge status={status.badge} dot>
                      {status.label}
                    </Badge>
                    <span className={grant.expiring_soon ? 'agc-status__soon' : 'agr-note'}>
                      {grantTimeline(grant)}
                    </span>
                  </span>
                </td>
                <td className="agr-num">
                  {grant.evidence_urls.length
                    ? `${grant.evidence_urls.length} ${grant.evidence_urls.length === 1 ? 'link' : 'links'}`
                    : '—'}
                </td>
                <td className="agd-actions">
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => onView(grant.id)}
                    aria-label={`View consent from ${grant.granting_party} for ${grant.class_name}`}
                    data-testid={`agr-consent-view-${grant.id}`}
                  >
                    View
                  </Button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/**
 * What to say after a revocation: the recall sent, its deadline, and the status move it made.
 *
 * @param revocation - REST's answer.
 * @returns One or two sentences.
 */
function revocationMessage(revocation: ConsentRevocation): string {
  const notice = revocation.recall_notice;
  const parties = notice.consumer_parties.length ? notice.consumer_parties.join(', ') : 'The consumer parties';
  const lead = `Consent revoked. ${parties} must confirm the ${notice.class_name} data is deleted by ${formatRecallDay(notice.deadline_at)}.`;
  const moved = revocation.moved ? REVOCATION_MOVES[revocation.moved] : undefined;
  return moved ? `${lead} ${moved}` : lead;
}

/**
 * The tab.
 *
 * @param props - The agreement and `update` from the frame; `revokeGrantId` opens **Revoke consent**
 *   for that grant at once (the `/consent/revoke?grant=<id>` route, CAG-2.5).
 * @returns The tab's content.
 */
export function ConsentTracker({
  agreement,
  update,
  revokeGrantId,
}: AgreementFrameApi & { revokeGrantId?: string | null }) {
  const [filter, setFilter] = React.useState<Filter>('all');
  const [loaded, setLoaded] = React.useState<Loaded>({ phase: 'loading' });
  const [recording, setRecording] = React.useState(false);
  const [viewing, setViewing] = React.useState<string | null>(null);
  const [revoking, setRevoking] = React.useState<RevokeTarget | null>(null);
  const [revokeLinkFailure, setRevokeLinkFailure] = React.useState<string | null>(null);
  const [revoked, setRevoked] = React.useState<string | null>(null);
  const [recallKey, setRecallKey] = React.useState(0);
  const consumers = React.useMemo(() => consumerParties(agreement.parties), [agreement.parties]);

  // The `/consent/revoke?grant=<id>` route: read the grant, then open the confirm for it.
  React.useEffect(() => {
    if (!revokeGrantId) return;
    let live = true;
    void fetchConsentGrant(agreement.id, revokeGrantId).then((answer) => {
      if (!live) return;
      if (!answer.ok) setRevokeLinkFailure(answer.message);
      else if (answer.grant.status !== 'active')
        setRevokeLinkFailure(`This consent grant is already ${answer.grant.status}.`);
      else setRevoking(answer.grant);
    });
    return () => {
      live = false;
    };
  }, [agreement.id, revokeGrantId]);

  const load = React.useCallback(async () => {
    const [summary, grants] = await Promise.all([
      fetchConsentSummary(agreement.id),
      fetchConsentGrants(agreement.id, filter === 'all' ? undefined : filter),
    ]);
    if (!summary.ok) setLoaded({ phase: 'failed', message: summary.message });
    else if (!grants.ok) setLoaded({ phase: 'failed', message: grants.message });
    else
      setLoaded({
        phase: 'ready',
        summary: summary.summary,
        grants: grants.grants,
        more: grants.more,
      });
  }, [agreement.id, filter]);

  React.useEffect(() => {
    void load();
  }, [load]);

  if (loaded.phase === 'loading') {
    return (
      <p className="agr-note" data-testid="agr-consent-loading">
        Reading the consent log…
      </p>
    );
  }
  if (loaded.phase === 'failed') {
    return (
      <EmptyState
        variant="compact"
        surface={false}
        tone="danger"
        title="The consent log could not be read"
        description={loaded.message}
        action={
          <Button variant="soft" onClick={() => void load()}>
            <RefreshCw aria-hidden />
            Try again
          </Button>
        }
      />
    );
  }

  const { summary, grants, more } = loaded;

  const onRevoked = (revocation: ConsentRevocation) => {
    setRevoking(null);
    setViewing(null);
    setRevoked(revocationMessage(revocation));
    setRecallKey((key) => key + 1);
    void load();
    if (revocation.moved) update();
  };
  const aggregate = AGGREGATE_CONSENT[summary.status];
  const canRecord = summary.accepts_consent && summary.classes.some((row) => row.class_schema_id);
  const recordHint = !summary.accepts_consent
    ? 'Consent is recorded while the agreement is in review or in effect.'
    : !canRecord
      ? 'Share a schema class on the Data sharing tab first.'
      : undefined;

  return (
    <div className="agc-page" data-testid="agr-consent">
      <div className="agc-head">
        <div className="agc-head__text">
          <h2 className="agr-section-title">Consent</h2>
          <p className="agr-note">
            Who agreed to share each class, how and until when. Grants are never edited: a
            revocation or an expiry is added to the log.
          </p>
        </div>
        <div className="agc-head__actions">
          <Button asChild variant="outline">
            <a
              href={consentExportUrl(agreement.id, 'csv')}
              download
              data-testid="agr-consent-export-csv"
            >
              <Download aria-hidden />
              Export CSV
            </a>
          </Button>
          <Button asChild variant="outline">
            <a
              href={consentExportUrl(agreement.id, 'json')}
              download
              data-testid="agr-consent-export-json"
            >
              <Download aria-hidden />
              Export JSON
            </a>
          </Button>
          <Button
            onClick={() => setRecording(true)}
            disabled={!canRecord}
            title={recordHint}
            data-testid="agr-consent-record"
          >
            <Plus aria-hidden />
            Record consent
          </Button>
        </div>
      </div>
      {recordHint ? (
        <p className="agr-note" data-testid="agr-consent-record-hint">
          {recordHint}
        </p>
      ) : null}
      {revoked ? (
        <Alert variant="ok" onClose={() => setRevoked(null)} data-testid="agr-consent-revoked">
          {revoked}
        </Alert>
      ) : null}
      {revokeLinkFailure ? (
        <Alert variant="warn" onClose={() => setRevokeLinkFailure(null)} data-testid="agr-revoke-link-failure">
          {revokeLinkFailure}
        </Alert>
      ) : null}

      <StatGrid
        columns={3}
        role="group"
        aria-label="Consent summary"
        data-testid="agr-consent-summary"
      >
        <Stat
          label="Consent status"
          value={aggregate.label}
          footnote={aggregate.hint}
          data-testid="agr-consent-aggregate"
          data-status={summary.status}
        />
        <Stat
          label="Classes consented"
          value={`${summary.classes_consented} of ${summary.classes_total}`}
          footnote={
            summary.classes_suspended
              ? `${summary.classes_suspended} suspended by a revocation`
              : `${summary.active_grants} active ${summary.active_grants === 1 ? 'grant' : 'grants'}`
          }
          data-testid="agr-consent-classes-count"
        />
        <Stat
          label="Expiring within 30 days"
          value={String(summary.expiring_soon)}
          footnote="The people on this agreement are emailed 30 days before and on expiry."
          data-testid="agr-consent-expiring"
        />
      </StatGrid>

      <section className="agc-section" aria-labelledby="agc-classes-title">
        <h3 id="agc-classes-title" className="agr-section-title">
          Shared classes
        </h3>
        <SharedClasses summary={summary} agreementId={agreement.id} />
      </section>

      <RecallNotices
        agreementId={agreement.id}
        consumers={consumers}
        reloadKey={recallKey}
        onChanged={() => void load()}
      />

      <section className="agc-section" aria-labelledby="agc-grants-title">
        <div className="agc-section__head">
          <h3 id="agc-grants-title" className="agr-section-title">
            Consent log
          </h3>
          <div className="agc-filter">
            <label htmlFor="agr-consent-filter" className="agr-note">
              Show
            </label>
            <Select value={filter} onValueChange={(value) => setFilter(value as Filter)}>
              <SelectTrigger
                id="agr-consent-filter"
                className="agc-filter__trigger"
                data-testid="agr-consent-filter"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All grants</SelectItem>
                {CONSENT_STATUS_IDS.map((id) => (
                  <SelectItem key={id} value={id}>
                    {CONSENT_STATUSES[id].label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        </div>
        {grants.length ? (
          <GrantTable grants={grants} onView={setViewing} />
        ) : (
          <EmptyState
            variant="compact"
            title={
              filter === 'all'
                ? 'No consent recorded yet'
                : `No ${CONSENT_STATUSES[filter].label.toLowerCase()} grants`
            }
            description={
              filter === 'all'
                ? 'Record the consent each party gave for the classes this agreement shares.'
                : 'Choose All grants to see the whole log.'
            }
            data-testid="agr-consent-empty"
          />
        )}
        {more ? (
          <p className="agr-note" data-testid="agr-consent-more">
            Showing the newest 200 grants. Export the log to see every entry.
          </p>
        ) : null}
      </section>

      <RecordConsentDialog
        open={recording}
        onOpenChange={setRecording}
        agreementId={agreement.id}
        classes={summary.classes}
        onRecorded={() => void load()}
      />
      <ConsentGrantDialog
        agreementId={agreement.id}
        grantId={viewing}
        onOpenChange={(open) => {
          if (!open) setViewing(null);
        }}
        onRevoke={(grant) => {
          setViewing(null);
          setRevoking(grant);
        }}
      />
      <RevokeConsentDialog
        agreementId={agreement.id}
        consumers={consumers}
        grant={revoking}
        onOpenChange={(open) => {
          if (!open) setRevoking(null);
        }}
        onRevoked={onRevoked}
      />
    </div>
  );
}
