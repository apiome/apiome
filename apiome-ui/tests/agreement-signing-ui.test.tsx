/**
 * The Sign tab — CAG-1.5 (#6979), Contract Signing & Activation:
 * * the tab row with Sign current; the agreement read-only with all its terms; the signing
 *   checklist (who signed the version on screen);
 * * the signature block: the party signed for, the name pre-filled from the profile, the title, the
 *   legal acknowledgment — **Sign agreement** stays off until it is ticked — and the signature sent
 *   with the version read;
 * * the last required signature activates the agreement and offers **Download signed PDF**;
 * * a draft and an agreement still waiting for approvals point at Negotiate and offer no block;
 * * a signature that lost a race (412) or met a refusal says so; the signature record; axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `agreement-sign` and
 * `agreement-sign-active`.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: jest.fn(), push: jest.fn() }),
  usePathname: () => '/ade/dashboard/agreements',
}));
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

import { AgreementFrame, SigningView } from '../src/app/components/ade/agreements';
import type { AgreementSignature, SigningState } from '../lib/agreement-signing';
import type { Agreement } from '../lib/agreements';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = {
  rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
};
const ID = '00000000-0000-4000-8000-000000000001';
const BASE = `/api/agreements/${ID}`;
const ACK =
  'I confirm that I have read this agreement, that I am authorized to sign it on behalf of the party named, and that selecting Sign agreement is my electronic signature, binding that party to its terms.';

const AGREEMENT: Agreement = {
  id: ID,
  title: 'Acme ↔ Globex Data API',
  description: 'Service levels for the Data API.',
  status: 'in_review',
  parties: [
    { name: 'Acme', role: 'provider' },
    { name: 'Globex', role: 'consumer' },
    { name: 'Audit LLP', role: 'observer' },
  ],
  terms: [
    {
      id: 'term-1',
      type: 'uptime',
      title: 'Uptime Guarantee',
      metric: 'uptime_percent',
      target: 99.95,
      window: 'monthly',
      breach_consequence: { type: 'credit', credit_percent: 15 },
    },
    {
      id: 'term-2',
      type: 'latency',
      title: 'Response Latency',
      metric: 'p95',
      target: 200,
      window: 'rolling_24h',
      breach_consequence: { type: 'notification' },
    },
  ],
  effective_start: '2027-01-01',
  effective_end: '2027-12-31',
  legal_text:
    'The parties agree to the service levels above.\n\nThis agreement is governed by the laws of Delaware.',
  version: 3,
};

const GLOBEX_SIGNATURE: AgreementSignature = {
  id: '30000000-0000-4000-8000-000000000001',
  party: 'Globex',
  version: 3,
  signer_name: 'Grace Hopper',
  signer_title: 'CTO',
  signer: 'grace@globex.example',
  signed_at: '2026-12-04T15:10:00Z',
  ip_address: '198.51.100.9',
  acknowledgment_text: ACK,
};

/** In review and approved; Globex has signed, Acme has not. */
const READY: SigningState = {
  status: 'in_review',
  version: 3,
  can_sign: true,
  approvals_missing: [],
  complete: false,
  missing: ['Acme'],
  parties: [
    { party: 'Acme', role: 'provider', required: true, signed: false },
    {
      party: 'Globex',
      role: 'consumer',
      required: true,
      signed: true,
      signer_name: 'Grace Hopper',
      signer_title: 'CTO',
      signed_at: '2026-12-04T15:10:00Z',
    },
    { party: 'Audit LLP', role: 'observer', required: false, signed: false },
  ],
  signatures: [GLOBEX_SIGNATURE],
  acknowledgment_text: ACK,
  signed_document: null,
};

/** Nobody has signed yet. */
const UNSIGNED: SigningState = {
  ...READY,
  missing: ['Acme', 'Globex'],
  parties: READY.parties.map((row) => ({
    party: row.party,
    role: row.role,
    required: row.required,
    signed: false,
  })),
  signatures: [],
};

type Call = { method: string; url: string; body: Record<string, unknown> | null };
type Answer = { status: number; body: unknown };
let calls: Call[];
let current: Agreement;
let signing: SigningState;
/** Overrides for one test: the first that answers a call wins over the defaults. */
let override: (call: Call) => Answer | null;

const ok = (body: object): Answer => ({ status: 200, body: { success: true, ...body } });

beforeEach(() => {
  calls = [];
  current = AGREEMENT;
  signing = READY;
  override = () => null;
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const url = String(input);
    const body =
      typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    const call = { method, url, body };
    calls.push(call);
    const answer = override(call) ?? respond(call);
    return {
      ok: answer.status < 400,
      status: answer.status,
      json: async () => answer.body,
    } as Response;
  }) as unknown as typeof fetch;
});

/** What the BFF double answers by default: a signature is recorded, the last one activates. */
function respond({ method, url, body }: Call): Answer {
  if (method === 'GET' && url === BASE) return ok(current);
  if (method === 'GET' && url === `${BASE}/signatures`) return ok(signing);
  if (method === 'POST' && url === `${BASE}/sign`) {
    const parties = signing.parties.map((row) =>
      row.party === body?.party
        ? {
            ...row,
            signed: true,
            signer_name: String(body?.signer_name),
            signer_title: (body?.signer_title as string | undefined) ?? null,
            signed_at: '2026-12-04T16:30:00Z',
          }
        : row,
    );
    const missing = parties.filter((row) => row.required && !row.signed).map((row) => row.party);
    const complete = missing.length === 0;
    if (complete) current = { ...current, status: 'active' };
    signing = {
      ...signing,
      status: complete ? 'active' : 'in_review',
      can_sign: !complete,
      complete,
      missing,
      parties,
      signatures: [
        {
          id: `30000000-0000-4000-8000-00000000001${signing.signatures.length}`,
          party: String(body?.party),
          version: signing.version,
          signer_name: String(body?.signer_name),
          signer_title: (body?.signer_title as string | undefined) ?? null,
          signer: 'ada@acme.example',
          signed_at: '2026-12-04T16:30:00Z',
          ip_address: '203.0.113.7',
          acknowledgment_text: ACK,
        },
        ...signing.signatures,
      ],
      signed_document: complete
        ? {
            version: signing.version,
            sha256: 'c0ffee'.repeat(10) + 'abcd',
            bytes: 34816,
            created_at: '2026-12-04T16:30:00Z',
          }
        : null,
    };
    return ok(signing);
  }
  return { status: 404, body: { success: false, error: `No double for ${method} ${url}` } };
}

/** Render the Sign tab and wait for its checklist. */
async function openSign(
  agreement: Agreement = AGREEMENT,
  state: SigningState = READY,
  signerName = 'Ada Lovelace',
) {
  current = agreement;
  signing = { ...state, status: agreement.status, version: agreement.version };
  const view = render(
    <AgreementFrame id={ID} tab="sign">
      {(api) => <SigningView {...api} signerName={signerName} />}
    </AgreementFrame>,
  );
  await screen.findByTestId('ags-checklist');
  return view;
}

const posts = () => calls.filter((call) => call.method === 'POST');

describe('the Sign tab', () => {
  it('shows the whole agreement read-only, who has signed, and the signature block', async () => {
    const { container } = await openSign();
    const tabs = screen.getByRole('navigation', { name: 'Agreement' });
    expect(within(tabs).getByRole('link', { name: 'Sign' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(within(tabs).getByRole('link', { name: 'Negotiate' })).toHaveAttribute(
      'href',
      `/ade/dashboard/agreements/${ID}/negotiate`,
    );
    expect(screen.queryByTestId('ags-standing')).not.toBeInTheDocument();

    // The complete agreement, with every term, and nothing to edit it with.
    const document = screen.getByTestId('ags-document');
    expect(
      within(document).getByRole('heading', { name: 'Acme ↔ Globex Data API' }),
    ).toBeInTheDocument();
    expect(document).toHaveTextContent('Provider');
    expect(document).toHaveTextContent(
      'This agreement is in effect from 2027-01-01 to 2027-12-31.',
    );
    expect(
      within(document).getByRole('heading', { name: '1. Uptime Guarantee' }),
    ).toBeInTheDocument();
    expect(document).toHaveTextContent(
      '99.95% uptime measured monthly; breach triggers 15% service credit.',
    );
    expect(
      within(document).getByRole('heading', { name: '2. Response Latency' }),
    ).toBeInTheDocument();
    expect(document).toHaveTextContent('This agreement is governed by the laws of Delaware.');
    expect(within(document).queryByRole('button')).not.toBeInTheDocument();
    expect(within(document).queryByRole('textbox')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agr-preview-edit-legal')).not.toBeInTheDocument();

    // Who has signed version 3.
    expect(screen.getByRole('heading', { name: 'Signatures for version 3' })).toBeInTheDocument();
    expect(screen.getByTestId('ags-summary')).toHaveTextContent(
      '1 of 2 required parties have signed version 3. The last signature activates the agreement.',
    );
    expect(screen.getByTestId('ags-check-0')).toHaveAttribute('data-state', 'waiting');
    expect(screen.getByTestId('ags-check-0')).toHaveTextContent(
      'Version 3 is waiting for this party’s signature.',
    );
    expect(screen.getByTestId('ags-check-1')).toHaveAttribute('data-state', 'approved');
    expect(screen.getByTestId('ags-check-1')).toHaveTextContent(
      'Signed version 3 by Grace Hopper, CTO on Dec 4, 2026, 3:10 PM UTC.',
    );
    expect(screen.getByTestId('ags-check-2')).toHaveTextContent(
      'Observer: follows the agreement and does not sign.',
    );

    // The signature block: the one party left is chosen, the name comes from the profile.
    const block = screen.getByTestId('ags-block');
    expect(within(block).getAllByRole('radio')).toHaveLength(1);
    expect(within(block).getByRole('radio', { name: 'Acme' })).toBeChecked();
    expect(within(block).getByLabelText(/Full name/)).toHaveValue('Ada Lovelace');
    expect(within(block).getByLabelText(/Title/)).toHaveValue('');
    expect(block).toHaveTextContent(ACK);
    expect(block).toHaveTextContent('your IP address are recorded with the signature');

    // The record of what was signed so far.
    const record = screen.getByTestId('ags-record');
    expect(within(record).getAllByRole('row')).toHaveLength(2);
    expect(record).toHaveTextContent('Grace Hopper, CTO');
    expect(record).toHaveTextContent('grace@globex.example');
    expect(record).toHaveTextContent('198.51.100.9');

    fireEvent.change(within(block).getByLabelText(/Title/), {
      target: { value: 'VP Engineering' },
    });
    fireEvent.click(screen.getByTestId('ags-ack'));
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-sign', liveMarkup(container.firstElementChild!));
  });

  it('keeps Sign agreement off until the acknowledgment is ticked', async () => {
    await openSign();
    const sign = screen.getByTestId('ags-sign');
    expect(sign).toBeDisabled();
    expect(sign).toHaveAttribute('title', 'Tick the acknowledgment to sign.');
    fireEvent.submit(screen.getByTestId('ags-block'));
    expect(posts()).toEqual([]);

    fireEvent.click(screen.getByTestId('ags-ack'));
    expect(sign).toBeEnabled();
    expect(sign).not.toHaveAttribute('title');
    fireEvent.click(screen.getByTestId('ags-ack'));
    expect(sign).toBeDisabled();

    // A name is needed too.
    fireEvent.click(screen.getByTestId('ags-ack'));
    fireEvent.change(screen.getByTestId('ags-name'), { target: { value: '  ' } });
    expect(sign).toBeDisabled();
    expect(sign).toHaveAttribute('title', 'Enter your full name.');
    expect(posts()).toEqual([]);
  });

  it('asks which party when more than one can sign, and signs for it with the version read', async () => {
    await openSign(AGREEMENT, UNSIGNED);
    const block = screen.getByTestId('ags-block');
    expect(within(block).getAllByRole('radio')).toHaveLength(2);
    expect(within(block).getByRole('radio', { name: 'Acme' })).not.toBeChecked();
    fireEvent.click(screen.getByTestId('ags-ack'));
    expect(screen.getByTestId('ags-sign')).toHaveAttribute(
      'title',
      'Choose the party you are signing for.',
    );
    expect(screen.queryByTestId('ags-record')).not.toBeInTheDocument();

    fireEvent.click(within(block).getByRole('radio', { name: 'Globex' }));
    fireEvent.change(screen.getByTestId('ags-title'), { target: { value: 'CTO' } });
    fireEvent.click(screen.getByTestId('ags-sign'));
    await waitFor(() =>
      expect(screen.getByTestId('ags-status')).toHaveTextContent('Signed for Globex.'),
    );
    expect(posts()).toEqual([
      {
        method: 'POST',
        url: `${BASE}/sign`,
        body: {
          party: 'Globex',
          version: 3,
          signer_name: 'Ada Lovelace',
          signer_title: 'CTO',
          acknowledged: true,
        },
      },
    ]);
    // Still in review: Acme is the one party left, and the acknowledgment is asked again.
    expect(screen.getByTestId('agr-status')).toHaveTextContent('In review');
    expect(screen.getByTestId('ags-check-1')).toHaveAttribute('data-state', 'approved');
    await waitFor(() => expect(screen.getAllByRole('radio')).toHaveLength(1));
    expect(screen.getByRole('radio', { name: 'Acme' })).toBeChecked();
    expect(screen.getByTestId('ags-ack')).toHaveAttribute('aria-checked', 'false');
    expect(screen.getByTestId('ags-sign')).toBeDisabled();
  });

  it('activates the agreement with the last signature and offers the signed PDF', async () => {
    const { container } = await openSign();
    fireEvent.click(screen.getByTestId('ags-ack'));
    fireEvent.click(screen.getByTestId('ags-sign'));
    await waitFor(() => expect(screen.getByTestId('agr-status')).toHaveTextContent('Active'));
    expect(posts()).toEqual([
      {
        method: 'POST',
        url: `${BASE}/sign`,
        body: { party: 'Acme', version: 3, signer_name: 'Ada Lovelace', acknowledged: true },
      },
    ]);
    expect(screen.getByTestId('ags-status')).toHaveTextContent(
      'Signed for Acme. Every required party has signed: the agreement is active.',
    );
    const standing = screen.getByTestId('ags-standing');
    expect(standing).toHaveTextContent(
      'Every required party signed version 3, which activated this agreement.',
    );
    const download = screen.getByTestId('ags-download');
    expect(download).toHaveAttribute('href', `${BASE}/signed-document`);
    expect(download).toHaveAttribute('download');
    expect(download).toHaveTextContent('Download signed PDF');
    expect(screen.queryByTestId('ags-to-negotiate')).not.toBeInTheDocument();

    // Nothing left to sign; both signatures and the PDF's hash are on record.
    expect(screen.queryByTestId('ags-block')).not.toBeInTheDocument();
    expect(screen.getByTestId('ags-summary')).toHaveTextContent(
      'Every required party has signed version 3.',
    );
    expect(within(screen.getByTestId('ags-record')).getAllByRole('row')).toHaveLength(3);
    expect(screen.getByTestId('ags-document-facts')).toHaveTextContent(
      `Signed PDF of version 3: 34 KB, SHA-256 ${'c0ffee'.repeat(10)}abcd`,
    );
    expect(screen.getByTestId('ags-record')).toHaveTextContent('203.0.113.7');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-sign-active', liveMarkup(container.firstElementChild!));
  });

  it('fills the name in when the profile arrives late, unless the signer typed one', async () => {
    current = AGREEMENT;
    signing = READY;
    const Tab = ({ name }: { name: string }) => (
      <AgreementFrame id={ID} tab="sign">
        {(api) => <SigningView {...api} signerName={name} />}
      </AgreementFrame>
    );
    const { rerender } = render(<Tab name="" />);
    await screen.findByTestId('ags-block');
    expect(screen.getByTestId('ags-name')).toHaveValue('');
    rerender(<Tab name="Ada Lovelace" />);
    expect(screen.getByTestId('ags-name')).toHaveValue('Ada Lovelace');
    fireEvent.change(screen.getByTestId('ags-name'), { target: { value: 'A. Lovelace' } });
    rerender(<Tab name="Someone Else" />);
    expect(screen.getByTestId('ags-name')).toHaveValue('A. Lovelace');
  });
});

describe('when the agreement cannot be signed', () => {
  it('sends a draft to Negotiate and offers no signature block', async () => {
    await openSign({ ...AGREEMENT, status: 'draft' }, { ...UNSIGNED, can_sign: false });
    expect(screen.getByTestId('ags-standing')).toHaveTextContent('This agreement is a draft.');
    expect(screen.getByTestId('ags-to-negotiate')).toHaveAttribute(
      'href',
      `/ade/dashboard/agreements/${ID}/negotiate`,
    );
    expect(screen.queryByTestId('ags-block')).not.toBeInTheDocument();
    expect(screen.queryByTestId('ags-download')).not.toBeInTheDocument();
    // The agreement is still shown in full.
    expect(screen.getByTestId('ags-document')).toHaveTextContent('Uptime Guarantee');
  });

  it('names the approvals an agreement in review is waiting for', async () => {
    await openSign(AGREEMENT, { ...UNSIGNED, can_sign: false, approvals_missing: ['Acme'] });
    expect(screen.getByTestId('ags-standing')).toHaveTextContent(
      'Signing opens when every required party has approved version 3. Waiting for the approval of Acme.',
    );
    expect(screen.getByTestId('ags-to-negotiate')).toBeInTheDocument();
    expect(screen.queryByTestId('ags-block')).not.toBeInTheDocument();
    expect(screen.getByTestId('ags-summary')).toHaveTextContent(
      '0 of 2 required parties have signed version 3.',
    );
  });

  it('says an agreement activated before signing has no signed PDF', async () => {
    await openSign(
      { ...AGREEMENT, status: 'active' },
      { ...UNSIGNED, can_sign: false, signed_document: null },
    );
    expect(screen.getByTestId('ags-standing')).toHaveTextContent('it has no signed PDF');
    expect(screen.queryByTestId('ags-download')).not.toBeInTheDocument();
    expect(screen.queryByTestId('ags-block')).not.toBeInTheDocument();
  });
});

describe('a signature that is refused', () => {
  const refuse = (status: number, code: string, error: string) => {
    override = (call) =>
      call.url.endsWith('/sign') ? { status, body: { success: false, code, error } } : null;
  };

  it('says the page was behind and reloads when a proposal got in first', async () => {
    await openSign();
    refuse(412, 'precondition_failed', 'Reload.');
    const before = calls.length;
    fireEvent.click(screen.getByTestId('ags-ack'));
    fireEvent.click(screen.getByTestId('ags-sign'));
    expect(await screen.findByTestId('ags-notice')).toHaveTextContent(
      'Someone else changed this agreement since you opened it.',
    );
    await waitFor(() => {
      const after = calls.slice(before).filter((call) => call.method === 'GET');
      expect(after.map((call) => call.url)).toEqual(
        expect.arrayContaining([BASE, `${BASE}/signatures`]),
      );
    });
    expect(screen.getByTestId('ags-status')).toHaveTextContent('');
  });

  it('shows why and what is true now when the agreement can no longer be signed', async () => {
    await openSign();
    refuse(
      409,
      'approvals_incomplete',
      'Version 3 is not approved by every required party; waiting for Globex.',
    );
    const before = calls.length;
    fireEvent.click(screen.getByTestId('ags-ack'));
    fireEvent.click(screen.getByTestId('ags-sign'));
    expect(await screen.findByTestId('ags-notice')).toHaveTextContent('waiting for Globex');
    await waitFor(() =>
      expect(calls.slice(before).some((call) => call.url === `${BASE}/signatures`)).toBe(true),
    );
  });

  it('keeps the block and shows any other refusal in it', async () => {
    await openSign();
    refuse(422, 'party_does_not_sign', 'Acme is an observer; only providers and consumers sign.');
    fireEvent.click(screen.getByTestId('ags-ack'));
    fireEvent.click(screen.getByTestId('ags-sign'));
    expect(await screen.findByTestId('ags-failure')).toHaveTextContent(
      'only providers and consumers sign',
    );
    expect(screen.getByTestId('ags-block')).toBeInTheDocument();
    expect(screen.queryByTestId('ags-notice')).not.toBeInTheDocument();
    expect(screen.getByTestId('agr-status')).toHaveTextContent('In review');
  });

  it('shows a failed read with Try again', async () => {
    override = (call) =>
      call.url.endsWith('/signatures')
        ? { status: 503, body: { success: false, error: 'Agreements are unavailable.' } }
        : null;
    current = AGREEMENT;
    render(
      <AgreementFrame id={ID} tab="sign">
        {(api) => <SigningView {...api} />}
      </AgreementFrame>,
    );
    expect(await screen.findByText('The signatures could not be read')).toBeInTheDocument();
    expect(screen.getByText('Agreements are unavailable.')).toBeInTheDocument();
    override = () => null;
    fireEvent.click(screen.getByRole('button', { name: /Try again/ }));
    expect(await screen.findByTestId('ags-checklist')).toBeInTheDocument();
  });
});
