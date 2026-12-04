'use client';

/**
 * The **Sign** tab of an agreement — CAG-1.5 (#6979): each party's click-to-sign consent, and the
 * activation it leads to.
 *
 * - A notice says where the agreement stands: a draft or an agreement still waiting for approvals
 *   points at **Negotiate**; an agreement its signatures activated offers **Download signed PDF**.
 * - **Signatures** — one row per party saying whether it has signed the version on screen, and who
 *   signed.
 * - **Agreement** — the whole agreement, read-only ({@link AgreementDocument}, the Preview tab's
 *   document), so what a party signs is in front of the signer.
 * - **Signature block** ({@link SignatureBlockForm}) — once every required party has approved the
 *   current version: the party signed for, the signer's name (pre-filled from their profile) and
 *   title, the legal acknowledgment and **Sign agreement**, which stays off until the
 *   acknowledgment is ticked. The last required signature activates the agreement.
 * - **Signature record** — every signature with its signer, time, address and version.
 *
 * A signature that lost a race with someone else's proposal (`412`) says so and reloads.
 */

import * as React from 'react';
import Link from 'next/link';
import { CheckCircle2, Circle, Download, Eye, PenLine, RefreshCw } from 'lucide-react';
import {
  Alert,
  Button,
  Checkbox,
  EmptyState,
  FormField,
  Input,
  RadioGroup,
  RadioGroupItem,
} from '@/app/components/ui';
import { formatWhen } from '@lib/agreement-negotiation';
import {
  MAX_SIGNER_NAME,
  MAX_SIGNER_TITLE,
  formatSize,
  partySignatureLine,
  signatureBlockProblem,
  signedDocumentHref,
  signingNotice,
  signingSummary,
  unsignedParties,
  type PartySignature,
  type SignatureBlock,
  type SigningState,
} from '@lib/agreement-signing';
import { agreementTabHref } from '@lib/agreements';
import type { AgreementFrameApi } from './AgreementFrame';
import { fetchSignatures, signForParty } from './agreementsApi';
import { AgreementDocument } from './TermsPreview';

const ROLE_LABELS: Readonly<Record<PartySignature['role'], string>> = {
  provider: 'Provider',
  consumer: 'Consumer',
  observer: 'Observer',
};

const STALE =
  'Someone else changed this agreement since you opened it. The page now shows their version; read it and sign again.';

/**
 * The signature block: who signs for which party, and the acknowledgment.
 *
 * @param props - The parties that can still sign; the `acknowledgment` text; the signer's
 *   `defaultName`; `busy` while a signature is being recorded; `failure` to show; `onSign` with the
 *   filled-in block.
 * @returns The form.
 */
function SignatureBlockForm({
  parties,
  acknowledgment,
  defaultName,
  busy,
  failure,
  onSign,
}: {
  parties: readonly string[];
  acknowledgment: string;
  defaultName: string;
  busy: boolean;
  failure: string | null;
  onSign: (block: SignatureBlock) => void;
}) {
  const [party, setParty] = React.useState(parties.length === 1 ? parties[0] : '');
  const [signerName, setSignerName] = React.useState(defaultName);
  const [signerTitle, setSignerTitle] = React.useState('');
  const [acknowledged, setAcknowledged] = React.useState(false);
  const nameTouched = React.useRef(false);

  // The profile's name can arrive after the form: fill it in unless the signer already typed.
  React.useEffect(() => {
    if (!nameTouched.current) setSignerName(defaultName);
  }, [defaultName]);

  // A party that has just signed leaves the list: move on to the one left, and ask again.
  React.useEffect(() => {
    if (!parties.includes(party)) {
      setParty(parties.length === 1 ? parties[0] : '');
      setAcknowledged(false);
    }
  }, [parties, party]);

  const block: SignatureBlock = { party, signerName, signerTitle, acknowledged };
  const problem = signatureBlockProblem(block);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    if (!problem && !busy) onSign(block);
  };

  return (
    <form className="ags-block" onSubmit={submit} noValidate data-testid="ags-block">
      {failure ? (
        <Alert variant="danger" data-testid="ags-failure">
          {failure}
        </Alert>
      ) : null}
      <fieldset className="agr-fieldset">
        <legend className="agr-legend">Signing for</legend>
        <RadioGroup aria-label="Signing for" value={party} onValueChange={setParty}>
          {parties.map((name, index) => (
            <RadioGroupItem
              key={name}
              name="ags-party"
              value={name}
              label={name}
              data-testid={`ags-party-${index}`}
            />
          ))}
        </RadioGroup>
      </fieldset>
      <div className="agr-dialog-grid">
        <FormField label="Full name" htmlFor="ags-name" required>
          <Input
            id="ags-name"
            value={signerName}
            maxLength={MAX_SIGNER_NAME}
            autoComplete="name"
            onChange={(event) => {
              nameTouched.current = true;
              setSignerName(event.target.value);
            }}
            data-testid="ags-name"
          />
        </FormField>
        <FormField
          label="Title"
          htmlFor="ags-title"
          helperText="Optional. Your role at the party, for example VP Engineering."
        >
          <Input
            id="ags-title"
            value={signerTitle}
            maxLength={MAX_SIGNER_TITLE}
            autoComplete="organization-title"
            onChange={(event) => setSignerTitle(event.target.value)}
            data-testid="ags-title"
          />
        </FormField>
      </div>
      <label className="ags-ack">
        <Checkbox
          checked={acknowledged}
          onCheckedChange={(checked) => setAcknowledged(checked === true)}
          data-testid="ags-ack"
        />
        <span>{acknowledgment}</span>
      </label>
      <div className="ags-block__actions">
        <p className="agr-note">
          Your name, your account, the time and your IP address are recorded with the signature. A
          signature cannot be changed or withdrawn.
        </p>
        <Button
          type="submit"
          disabled={busy || problem !== null}
          title={busy ? 'Recording the signature…' : (problem ?? undefined)}
          data-testid="ags-sign"
        >
          <PenLine aria-hidden />
          Sign agreement
        </Button>
      </div>
    </form>
  );
}

/**
 * The Sign tab.
 *
 * @param props - The agreement and the frame's `update`; `signerName`: the signed-in member's
 *   profile name, the signature block's starting name.
 * @returns The tab's content.
 */
export function SigningView({
  agreement,
  update,
  signerName = '',
}: AgreementFrameApi & { signerName?: string }) {
  const [state, setState] = React.useState<SigningState | null>(null);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [notice, setNotice] = React.useState<string | null>(null);
  const [signFailure, setSignFailure] = React.useState<string | null>(null);
  const [status, setStatus] = React.useState('');
  const [busy, setBusy] = React.useState(false);

  const { id, version } = agreement;

  const load = React.useCallback(async () => {
    setFailure(null);
    const answer = await fetchSignatures(id);
    if (answer.ok) setState(answer.signing);
    else setFailure(answer.message);
  }, [id]);

  // Read on arrival, and again whenever the agreement moves to another version or status.
  React.useEffect(() => {
    void load();
  }, [load, version, agreement.status]);

  /** Record the signature; the last required one activates the agreement. */
  const sign = async (block: SignatureBlock) => {
    setBusy(true);
    setNotice(null);
    setSignFailure(null);
    const answer = await signForParty(id, version, block);
    setBusy(false);
    if (answer.ok) {
      setState(answer.signing);
      if (answer.signing.status === 'active') {
        setStatus(
          `Signed for ${block.party}. Every required party has signed: the agreement is active.`,
        );
        update();
      } else {
        setStatus(`Signed for ${block.party}.`);
      }
      return;
    }
    if (answer.status === 412) {
      setNotice(STALE);
      update();
      void load();
    } else if (answer.status === 409) {
      // No longer in review, no longer approved, or the party signed meanwhile: show what is true now.
      setNotice(answer.message);
      update();
      void load();
    } else {
      setSignFailure(answer.message);
    }
  };

  if (failure) {
    return (
      <EmptyState
        variant="compact"
        surface={false}
        tone="danger"
        title="The signatures could not be read"
        description={failure}
        action={
          <Button variant="soft" onClick={() => void load()}>
            <RefreshCw aria-hidden />
            Try again
          </Button>
        }
      />
    );
  }
  if (!state) {
    return (
      <p className="agr-note" data-testid="ags-loading">
        Reading the signatures…
      </p>
    );
  }

  const standing = signingNotice(state);
  const canSignFor = unsignedParties(state);
  const document = state.signed_document;
  return (
    <div className="ags" data-testid="ags">
      {standing ? (
        <Alert variant={standing.tone} data-testid="ags-standing">
          <div className="agr-problem">
            <span>{standing.text}</span>
            {standing.negotiate ? (
              <Button asChild variant="soft" size="sm">
                <Link href={agreementTabHref(id, 'negotiate')} data-testid="ags-to-negotiate">
                  Open Negotiate
                </Link>
              </Button>
            ) : null}
            {document ? (
              <Button asChild size="sm">
                <a href={signedDocumentHref(id)} download data-testid="ags-download">
                  <Download aria-hidden />
                  Download signed PDF
                </a>
              </Button>
            ) : null}
          </div>
        </Alert>
      ) : null}
      {notice ? (
        <Alert variant="warn" data-testid="ags-notice">
          {notice}
        </Alert>
      ) : null}
      <p className="agr-note" role="status" data-testid="ags-status">
        {status}
      </p>

      <section className="agn-section" aria-labelledby="ags-signatures-title">
        <h2 id="ags-signatures-title" className="agr-section-title">
          Signatures for version {state.version}
        </h2>
        <p className="agr-note" data-testid="ags-summary">
          {signingSummary(state)}
        </p>
        <ul className="agn-checklist" data-testid="ags-checklist">
          {state.parties.map((row, index) => {
            const Icon = !row.required ? Eye : row.signed ? CheckCircle2 : Circle;
            return (
              <li
                key={row.party}
                className="agn-check"
                data-state={!row.required ? 'observer' : row.signed ? 'approved' : 'waiting'}
                data-testid={`ags-check-${index}`}
              >
                <Icon className="agn-check__icon" aria-hidden />
                <div className="agn-check__text">
                  <p className="agn-check__party">
                    {row.party} <span className="agn-check__role">{ROLE_LABELS[row.role]}</span>
                  </p>
                  <p className="agr-note">{partySignatureLine(row, state.version, formatWhen)}</p>
                </div>
              </li>
            );
          })}
        </ul>
      </section>

      <section className="agn-section" aria-labelledby="ags-document-title">
        <h2 id="ags-document-title" className="agr-section-title">
          Agreement
        </h2>
        <p className="agr-note">Version {version}, as it is signed. It cannot be edited here.</p>
        <AgreementDocument agreement={agreement} testId="ags-document" />
      </section>

      {canSignFor.length ? (
        <section className="agn-section" aria-labelledby="ags-block-title">
          <h2 id="ags-block-title" className="agr-section-title">
            Signature block
          </h2>
          <p className="agr-note">
            Sign version {state.version} on a party’s behalf. Each provider and consumer signs once.
          </p>
          <SignatureBlockForm
            parties={canSignFor}
            acknowledgment={state.acknowledgment_text}
            defaultName={signerName}
            busy={busy}
            failure={signFailure}
            onSign={(block) => void sign(block)}
          />
        </section>
      ) : null}

      {state.signatures.length ? (
        <section className="agn-section" aria-labelledby="ags-record-title">
          <h2 id="ags-record-title" className="agr-section-title">
            Signature record
          </h2>
          {document ? (
            <p className="agr-note" data-testid="ags-document-facts">
              Signed PDF of version {document.version}: {formatSize(document.bytes)}, SHA-256{' '}
              <code className="ags-hash">{document.sha256}</code>
            </p>
          ) : null}
          <div className="agr-table-wrap">
            <table className="agr-table" data-testid="ags-record">
              <caption className="sr-only">Every signature recorded for this agreement</caption>
              <thead>
                <tr>
                  <th scope="col">Party</th>
                  <th scope="col">Signed by</th>
                  <th scope="col">Account</th>
                  <th scope="col">Signed</th>
                  <th scope="col">IP address</th>
                  <th scope="col">Version</th>
                </tr>
              </thead>
              <tbody>
                {state.signatures.map((signature) => (
                  <tr key={signature.id}>
                    <td>{signature.party}</td>
                    <td>
                      {[signature.signer_name, signature.signer_title].filter(Boolean).join(', ')}
                    </td>
                    <td>{signature.signer || '—'}</td>
                    <td>{formatWhen(signature.signed_at)}</td>
                    <td className="agr-num">{signature.ip_address || 'Not recorded'}</td>
                    <td className="agr-num">v{signature.version}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      ) : null}
    </div>
  );
}
