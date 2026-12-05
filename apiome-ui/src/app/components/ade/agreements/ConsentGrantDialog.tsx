'use client';

/**
 * One consent grant — CAG-2.2 (#6982): what it covers, who granted it and how, its evidence links,
 * its log (the grant, and the revocation or expiry that ended it) and, while it is active,
 * **Revoke consent**, which hands the grant to the revocation confirm (`RevokeConsentDialog`,
 * CAG-2.5 #6985: reason, deletion deadline, data recall). Revoking appends an entry; nothing is edited.
 */

import * as React from 'react';
import { ExternalLink, RefreshCw } from 'lucide-react';
import {
  Badge,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  EmptyState,
} from '@/app/components/ui';
import {
  COLLECTION_METHODS,
  CONSENT_STATUSES,
  PARTY_KINDS,
  consentClassLine,
  formatConsentDay,
  type ConsentGrantDetail,
} from '@lib/agreement-consent';
import { fetchConsentGrant } from './agreementsApi';

/** What an entry of the log says happened. */
const ENTRY_WORDS = { active: 'Granted', revoked: 'Revoked', expired: 'Expired' } as const;

/**
 * The dialog.
 *
 * @param props - The agreement's id; the grant to show (`grantId`, `null` when closed);
 *   `onOpenChange`; `onRevoke`, called with an active grant when **Revoke consent** is chosen.
 * @returns The dialog.
 */
export function ConsentGrantDialog({
  agreementId,
  grantId,
  onOpenChange,
  onRevoke,
}: {
  agreementId: string;
  grantId: string | null;
  onOpenChange: (open: boolean) => void;
  onRevoke: (grant: ConsentGrantDetail) => void;
}) {
  const [grant, setGrant] = React.useState<ConsentGrantDetail | null>(null);
  const [failure, setFailure] = React.useState<string | null>(null);

  const load = React.useCallback(async () => {
    if (!grantId) return;
    setFailure(null);
    const answer = await fetchConsentGrant(agreementId, grantId);
    if (answer.ok) setGrant(answer.grant);
    else setFailure(answer.message);
  }, [agreementId, grantId]);

  React.useEffect(() => {
    setGrant(null);
    void load();
  }, [load]);

  const status = grant ? CONSENT_STATUSES[grant.status] : null;
  return (
    <Dialog open={grantId !== null} onOpenChange={onOpenChange}>
      <DialogContent data-testid="agr-consent-grant-dialog">
        <div className="agr-dialog-form">
          <DialogHeader>
            <DialogTitle>{grant ? grant.granting_party : 'Consent grant'}</DialogTitle>
            <DialogDescription>
              {grant ? `Consent to share ${consentClassLine(grant)}` : 'Reading the grant…'}
            </DialogDescription>
          </DialogHeader>
          <DialogBody className="agr-dialog-body">
            {failure ? (
              <EmptyState
                variant="compact"
                surface={false}
                tone="danger"
                title="The grant could not be read"
                description={failure}
                action={
                  <Button type="button" variant="soft" onClick={() => void load()}>
                    <RefreshCw aria-hidden />
                    Try again
                  </Button>
                }
              />
            ) : !grant ? (
              <p className="agr-note">Reading the grant…</p>
            ) : (
              <>
                <div className="agc-grant-status">
                  <Badge status={status!.badge} dot data-testid="agr-consent-grant-status">
                    {status!.label}
                  </Badge>
                  {grant.expiring_soon ? (
                    <span className="agr-note">Expires within 30 days</span>
                  ) : null}
                </div>
                <dl className="agc-facts" data-testid="agr-consent-facts">
                  <div>
                    <dt>Party type</dt>
                    <dd>{PARTY_KINDS[grant.granting_party_kind]}</dd>
                  </div>
                  {grant.granting_party_reference ? (
                    <div>
                      <dt>Reference</dt>
                      <dd>{grant.granting_party_reference}</dd>
                    </div>
                  ) : null}
                  <div>
                    <dt>Collection method</dt>
                    <dd>{COLLECTION_METHODS[grant.collection_method]}</dd>
                  </div>
                  <div>
                    <dt>Granted</dt>
                    <dd>{formatConsentDay(grant.granted_at)}</dd>
                  </div>
                  <div>
                    <dt>Expires</dt>
                    <dd>{grant.expires_at ? formatConsentDay(grant.expires_at) : 'Never'}</dd>
                  </div>
                  {grant.note ? (
                    <div>
                      <dt>Note</dt>
                      <dd>{grant.note}</dd>
                    </div>
                  ) : null}
                </dl>
                <section className="agc-section" aria-labelledby="agc-evidence-title">
                  <h3 id="agc-evidence-title" className="agr-section-title">
                    Evidence
                  </h3>
                  {grant.evidence_urls.length ? (
                    <ul className="agc-links" data-testid="agr-consent-evidence-links">
                      {grant.evidence_urls.map((url) => (
                        <li key={url}>
                          <a
                            className="agc-link"
                            href={url}
                            target="_blank"
                            rel="noreferrer noopener"
                          >
                            <ExternalLink aria-hidden className="agc-link__glyph" />
                            {url}
                          </a>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="agr-note">No evidence was attached.</p>
                  )}
                </section>
                <section className="agc-section" aria-labelledby="agc-log-title">
                  <h3 id="agc-log-title" className="agr-section-title">
                    Log
                  </h3>
                  <ol className="agc-log" data-testid="agr-consent-log">
                    {grant.entries.map((entry) => (
                      <li key={entry.entry_id} className="agc-log__entry">
                        <span className="agc-log__what">
                          {ENTRY_WORDS[entry.status]} {formatConsentDay(entry.recorded_at)}
                          {entry.recorded_by ? ` by ${entry.recorded_by}` : ''}
                        </span>
                        {entry.status !== 'active' && entry.note ? (
                          <span className="agr-note">{entry.note}</span>
                        ) : null}
                      </li>
                    ))}
                  </ol>
                </section>
              </>
            )}
          </DialogBody>
          <DialogFooter>
            {grant?.status === 'active' ? (
              <Button
                type="button"
                variant="outline"
                onClick={() => onRevoke(grant)}
                data-testid="agr-consent-revoke"
              >
                Revoke consent
              </Button>
            ) : null}
            <Button type="button" onClick={() => onOpenChange(false)}>
              Close
            </Button>
          </DialogFooter>
        </div>
      </DialogContent>
    </Dialog>
  );
}
