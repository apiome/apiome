/**
 * The Negotiate tab — CAG-1.4 (#6978), the Contract Negotiation Workflow:
 * * the tab row with Negotiate current, the approval checklist (who approved which version) and
 *   **Activate agreement**, which waits for every required party;
 * * **Approve for …**: the dialog records the approval of the version on screen, with a note;
 * * a clause's comment icon opens a popover with its threads; a comment and a reply are sent with
 *   the clause or the thread they belong to; the general discussion comments on the agreement;
 * * **Propose change / removal / a clause**: the diff of current vs. proposed, the summary, and a
 *   proposal sent with the whole list against the version read; afterwards "What changed";
 * * a draft offers **Submit for review**; an agreement that left review is read-only;
 * * a write that lost a race (412) says so and reloads; the history lists events and comments; axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `agreement-negotiate`,
 * `agreement-negotiate-comments` and `agreement-negotiate-propose`.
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

import { AgreementFrame, NegotiationView } from '../src/app/components/ade/agreements';
import type { AgreementComment, AgreementEvent, ApprovalState } from '../lib/agreement-negotiation';
import type { Agreement, AgreementTerm } from '../lib/agreements';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = {
  rules: { 'color-contrast': { enabled: false }, region: { enabled: false } },
};
const ID = '00000000-0000-4000-8000-000000000001';
const BASE = `/api/agreements/${ID}`;

const UPTIME: AgreementTerm = {
  id: 'term-1',
  type: 'uptime',
  title: 'Uptime Guarantee',
  metric: 'uptime_percent',
  target: 99.95,
  window: 'monthly',
  breach_consequence: { type: 'credit', credit_percent: 15 },
};
const LATENCY: AgreementTerm = {
  id: 'term-2',
  type: 'latency',
  title: 'Response Latency',
  metric: 'p95',
  target: 200,
  window: 'rolling_24h',
  breach_consequence: { type: 'notification' },
};
const RATE: AgreementTerm = {
  id: 'term-3',
  type: 'rate_limit',
  title: 'Rate Limits',
  metric: 'requests_per_minute',
  target: 1000,
  window: 'monthly',
  breach_consequence: { type: 'notification' },
};

const AGREEMENT: Agreement = {
  id: ID,
  title: 'Acme ↔ Globex Data API',
  status: 'in_review',
  parties: [
    { name: 'Acme', role: 'provider' },
    { name: 'Globex', role: 'consumer' },
    { name: 'Audit LLP', role: 'observer' },
  ],
  terms: [UPTIME, LATENCY, RATE],
  effective_start: '2027-01-01',
  effective_end: '2027-12-31',
  version: 3,
};

/** Version 2, before Globex's proposal raised the uptime target. */
const VERSION_2 = {
  ...AGREEMENT,
  terms: [{ ...UPTIME, target: 99.9 }, LATENCY, RATE],
};

const APPROVALS: ApprovalState = {
  status: 'in_review',
  version: 3,
  complete: false,
  missing: ['Acme'],
  parties: [
    {
      party: 'Acme',
      role: 'provider',
      required: true,
      approved: false,
      last_approved_version: 2,
    },
    {
      party: 'Globex',
      role: 'consumer',
      required: true,
      approved: true,
      approved_by: 'grace@globex.example',
      approved_at: '2026-12-04T15:10:00Z',
      note: 'Signed off by legal.',
      last_approved_version: 3,
    },
    { party: 'Audit LLP', role: 'observer', required: false, approved: false },
  ],
};

const COMMENTS: AgreementComment[] = [
  {
    id: '10000000-0000-4000-8000-000000000001',
    term_id: 'term-1',
    parent_id: null,
    version: 2,
    body: 'Can we raise the target to 99.95%? Our checkout depends on it.',
    author: 'grace@globex.example',
    created_at: '2026-12-04T13:00:00Z',
  },
  {
    id: '10000000-0000-4000-8000-000000000002',
    term_id: 'term-1',
    parent_id: '10000000-0000-4000-8000-000000000001',
    version: 2,
    body: 'Yes, if the credit stays at 15%.',
    author: 'ada@acme.example',
    created_at: '2026-12-04T13:20:00Z',
  },
  {
    id: '10000000-0000-4000-8000-000000000003',
    term_id: null,
    parent_id: null,
    version: 3,
    body: 'The dates work for both sides.',
    author: 'ada@acme.example',
    created_at: '2026-12-04T15:00:00Z',
  },
];

const EVENTS: AgreementEvent[] = [
  {
    id: 'e5',
    action: 'approve',
    from_status: 'in_review',
    to_status: 'in_review',
    version: 3,
    party: 'Globex',
    reason: 'Signed off by legal.',
    actor: 'grace@globex.example',
    at: '2026-12-04T15:10:00Z',
  },
  {
    id: 'e4',
    action: 'propose',
    from_status: 'in_review',
    to_status: 'in_review',
    version: 3,
    reason: 'Raise the uptime target to 99.95% as discussed.',
    actor: 'grace@globex.example',
    at: '2026-12-04T14:00:00Z',
  },
  {
    id: 'e3',
    action: 'submit',
    from_status: 'draft',
    to_status: 'in_review',
    version: 2,
    actor: 'ada@acme.example',
    at: '2026-12-04T12:00:00Z',
  },
  {
    id: 'e1',
    action: 'create',
    from_status: null,
    to_status: 'draft',
    version: 1,
    actor: 'ada@acme.example',
    at: '2026-12-04T11:00:00Z',
  },
];

type Call = {
  method: string;
  url: string;
  body: Record<string, unknown> | null;
};
type Answer = { status: number; body: unknown };
let calls: Call[];
let current: Agreement;
let approvals: ApprovalState;
let comments: AgreementComment[];
let events: AgreementEvent[];
/** Overrides for one test: the first that answers a call wins over the defaults. */
let override: (call: Call) => Answer | null;

const ok = (body: object): Answer => ({
  status: 200,
  body: { success: true, ...body },
});

beforeAll(() => {
  Element.prototype.scrollIntoView = jest.fn();
  Element.prototype.hasPointerCapture = jest.fn(() => false);
  Element.prototype.releasePointerCapture = jest.fn();
});

beforeEach(() => {
  calls = [];
  current = AGREEMENT;
  approvals = APPROVALS;
  comments = COMMENTS;
  events = EVENTS;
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

/** What the BFF double answers by default: the current state, changed by the writes. */
function respond({ method, url, body }: Call): Answer {
  if (method === 'GET') {
    if (url === BASE) return ok(current);
    if (url === `${BASE}/approvals`) return ok(approvals);
    if (url.startsWith(`${BASE}/comments`)) return ok({ items: comments, next_cursor: null });
    if (url === `${BASE}/events`) return ok({ items: events, next_cursor: null });
    if (url === `${BASE}/versions/${current.version - 1}`) return ok(VERSION_2);
  }
  if (method === 'POST' && url === `${BASE}/comments`) {
    const added: AgreementComment = {
      id: `20000000-0000-4000-8000-00000000000${comments.length}`,
      term_id: (body?.term_id as string | undefined) ?? null,
      parent_id: (body?.parent_id as string | undefined) ?? null,
      version: current.version,
      body: String(body?.body),
      author: 'you@acme.example',
      created_at: '2026-12-04T16:00:00Z',
    };
    if (added.parent_id)
      added.term_id = comments.find((c) => c.id === added.parent_id)?.term_id ?? null;
    comments = [...comments, added];
    return { status: 201, body: { success: true, ...added } };
  }
  if (method === 'POST' && url === `${BASE}/approve`) {
    approvals = {
      ...approvals,
      complete: true,
      missing: [],
      parties: approvals.parties.map((row) =>
        row.party === body?.party
          ? {
              ...row,
              approved: true,
              approved_by: 'you@acme.example',
              approved_at: '2026-12-04T16:30:00Z',
              note: (body?.note as string | undefined) ?? null,
              last_approved_version: approvals.version,
            }
          : row,
      ),
    };
    return ok(approvals);
  }
  if (method === 'POST' && url === `${BASE}/propose`) {
    current = {
      ...current,
      terms: body?.terms as AgreementTerm[],
      version: current.version + 1,
    };
    approvals = {
      ...approvals,
      version: current.version,
      complete: false,
      missing: ['Acme', 'Globex'],
      parties: approvals.parties.map((row) => ({ ...row, approved: false })),
    };
    return ok(current);
  }
  if (method === 'POST' && url === `${BASE}/submit`) {
    current = { ...current, status: 'in_review' };
    approvals = { ...approvals, status: 'in_review' };
    return ok(current);
  }
  if (method === 'POST' && url === `${BASE}/activate`) {
    current = { ...current, status: 'active' };
    approvals = { ...approvals, status: 'active' };
    return ok(current);
  }
  return {
    status: 404,
    body: { success: false, error: `No double for ${method} ${url}` },
  };
}

/** Render the Negotiate tab and wait for its checklist. */
async function openNegotiate(agreement: Agreement = AGREEMENT, state: ApprovalState = APPROVALS) {
  current = agreement;
  approvals = {
    ...state,
    status: agreement.status,
    version: agreement.version,
  };
  const view = render(
    <AgreementFrame id={ID} tab="negotiate">
      {(api) => <NegotiationView {...api} />}
    </AgreementFrame>,
  );
  await screen.findByTestId('agn-checklist');
  return view;
}

/** The writes made so far. */
const posts = () => calls.filter((call) => call.method === 'POST');

/** The page with whatever is open over it (a popover or a dialog), for a fixture. */
const bodyMarkup = () => liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, '');

/**
 * {@link bodyMarkup} with the open popover placed above its clause's comment icon. jsdom has no
 * layout, so Radix leaves the popover at the top-left corner with no room (a negative available
 * height, which collapses it); a browser puts it by the icon. The offsets are the icon's place in
 * the docs screenshot's 1440 × 900 viewport.
 */
const popoverMarkup = () =>
  bodyMarkup().replace(
    /(<div data-radix-popper-content-wrapper="" style=")[^"]*"/,
    '$1position: fixed; right: 353px; bottom: 100px; min-width: max-content;"',
  );

describe('the Negotiate tab', () => {
  it('shows the checklist, what changed, each clause with its comment count, and the history', async () => {
    const { container } = await openNegotiate();
    expect(screen.getByTestId('agr-tab-negotiate')).toHaveAttribute('aria-current', 'page');
    expect(screen.getByTestId('agr-tab-negotiate')).toHaveAttribute(
      'href',
      `/ade/dashboard/agreements/${ID}/negotiate`,
    );
    expect(screen.getByTestId('agr-status')).toHaveTextContent('In review');

    // Who approved which version.
    expect(screen.getByRole('heading', { name: 'Approvals for version 3' })).toBeInTheDocument();
    expect(screen.getByTestId('agn-approvals-summary')).toHaveTextContent(
      '1 of 2 required parties have approved version 3.',
    );
    const acme = screen.getByTestId('agn-check-0');
    expect(acme).toHaveAttribute('data-state', 'waiting');
    expect(acme).toHaveTextContent('Approved version 2; version 3 is waiting for approval.');
    expect(within(acme).getByRole('button', { name: 'Approve for Acme' })).toBeInTheDocument();
    const globex = screen.getByTestId('agn-check-1');
    expect(globex).toHaveAttribute('data-state', 'approved');
    expect(globex).toHaveTextContent(
      'Approved version 3, recorded by grace@globex.example on Dec 4, 2026, 3:10 PM UTC.',
    );
    expect(globex).toHaveTextContent('“Signed off by legal.”');
    expect(within(globex).queryByRole('button')).not.toBeInTheDocument();
    const observer = screen.getByTestId('agn-check-2');
    expect(observer).toHaveTextContent('Observer: follows the agreement and does not approve.');
    expect(within(observer).queryByRole('button')).not.toBeInTheDocument();

    // Activation waits, and says for whom.
    const activate = screen.getByTestId('agn-activate');
    expect(activate).toBeDisabled();
    expect(activate).toHaveAttribute('title', 'Waiting for the approval of Acme.');

    // The current version came from a proposal: version 2 beside version 3.
    expect(screen.getByRole('heading', { name: 'What changed in version 3' })).toBeInTheDocument();
    expect(screen.getByTestId('agn-changed-by')).toHaveTextContent(
      'Proposed by grace@globex.example: Raise the uptime target to 99.95% as discussed.',
    );
    const rows = screen.getAllByTestId('agn-changed-row');
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveAttribute('data-change', 'changed');
    expect(rows[0]).toHaveTextContent('Uptime Guarantee');
    expect(rows[0]).toHaveTextContent('99.9% uptime measured monthly');
    expect(rows[0]).toHaveTextContent('99.95% uptime measured monthly');
    expect(screen.getByTestId('agn-changed')).toHaveTextContent('2 clauses are unchanged.');

    // Each clause: its summary, its comment count and the proposal actions.
    const clause = screen.getByTestId('agn-clause-0');
    expect(clause).toHaveTextContent(
      '99.95% uptime measured monthly; breach triggers 15% service credit',
    );
    expect(
      screen.getByRole('button', { name: 'Comments on Uptime Guarantee: 2' }),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Comments on Response Latency: 0' }),
    ).toBeInTheDocument();
    expect(within(clause).getByRole('button', { name: /Propose change/ })).toBeInTheDocument();
    expect(within(clause).getByRole('button', { name: /Propose removal/ })).toBeInTheDocument();

    // The general discussion and the history.
    expect(screen.getByTestId('agn-general-threads')).toHaveTextContent(
      'The dates work for both sides.',
    );
    const history = screen.getByTestId('agn-history');
    const lines = within(history).getAllByRole('listitem');
    expect(lines).toHaveLength(EVENTS.length + COMMENTS.length);
    expect(lines[0]).toHaveTextContent(
      'grace@globex.example recorded the approval of version 3 for Globex',
    );
    expect(lines[lines.length - 1]).toHaveTextContent('ada@acme.example created the draft');

    expect(calls.map((call) => call.url).sort()).toEqual(
      [
        BASE,
        `${BASE}/approvals`,
        `${BASE}/comments?limit=200`,
        `${BASE}/events`,
        `${BASE}/versions/2`,
      ].sort(),
    );
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-negotiate', liveMarkup(container.firstElementChild!));
  });

  it('records an approval of the version on screen, with a note, then lets the agreement activate', async () => {
    await openNegotiate();
    fireEvent.click(screen.getByTestId('agn-check-0-approve'));
    const dialog = await screen.findByTestId('agn-approve-dialog');
    expect(
      within(dialog).getByRole('heading', {
        name: 'Approve version 3 for Acme',
      }),
    ).toBeInTheDocument();
    expect(dialog).toHaveTextContent('You record this approval on the party’s behalf.');
    fireEvent.change(within(dialog).getByLabelText('Note'), {
      target: { value: 'Agreed on the call.' },
    });
    fireEvent.click(screen.getByTestId('agn-approve-confirm'));
    await waitFor(() => expect(screen.queryByTestId('agn-approve-dialog')).not.toBeInTheDocument());

    expect(posts()).toEqual([
      {
        method: 'POST',
        url: `${BASE}/approve`,
        body: { party: 'Acme', version: 3, note: 'Agreed on the call.' },
      },
    ]);
    expect(screen.getByTestId('agn-check-0')).toHaveAttribute('data-state', 'approved');
    expect(screen.getByTestId('agn-approvals-summary')).toHaveTextContent(
      'Every required party has approved version 3. The agreement can be activated.',
    );
    expect(screen.getByTestId('agn-status')).toHaveTextContent('Approval recorded.');

    const activate = screen.getByTestId('agn-activate');
    expect(activate).toBeEnabled();
    fireEvent.click(activate);
    await waitFor(() => expect(screen.getByTestId('agr-status')).toHaveTextContent('Active'));
    expect(posts()[1]).toEqual({
      method: 'POST',
      url: `${BASE}/activate`,
      body: null,
    });
    expect(await screen.findByTestId('agn-closed')).toHaveTextContent('The negotiation is closed');
    expect(screen.queryByTestId('agn-activate')).not.toBeInTheDocument();
  });

  it('keeps the approval dialog open on a refusal, and reloads when a proposal got in first', async () => {
    await openNegotiate();
    override = (call) =>
      call.url.endsWith('/approve')
        ? {
            status: 409,
            body: {
              success: false,
              code: 'already_approved',
              error: 'Acme has already approved version 3.',
            },
          }
        : null;
    fireEvent.click(screen.getByTestId('agn-check-0-approve'));
    fireEvent.click(await screen.findByTestId('agn-approve-confirm'));
    expect(await screen.findByTestId('agn-approve-failure')).toHaveTextContent(
      'Acme has already approved version 3.',
    );

    override = (call) =>
      call.url.endsWith('/approve')
        ? {
            status: 412,
            body: {
              success: false,
              code: 'precondition_failed',
              error: 'Reload.',
            },
          }
        : null;
    const before = calls.length;
    fireEvent.click(screen.getByTestId('agn-approve-confirm'));
    expect(await screen.findByTestId('agn-notice')).toHaveTextContent(
      'Someone else changed this agreement since you opened it.',
    );
    expect(screen.queryByTestId('agn-approve-dialog')).not.toBeInTheDocument();
    await waitFor(() =>
      expect(calls.slice(before).some((call) => call.method === 'GET' && call.url === BASE)).toBe(
        true,
      ),
    );
  });

  it('says who an activation is waiting for when REST refuses it', async () => {
    await openNegotiate(AGREEMENT, {
      ...APPROVALS,
      complete: true,
      missing: [],
    });
    override = (call) =>
      call.url.endsWith('/activate')
        ? {
            status: 409,
            body: {
              success: false,
              code: 'approvals_incomplete',
              error: 'Version 3 is not approved by every required party; waiting for Acme.',
              missing: ['Acme'],
            },
          }
        : null;
    fireEvent.click(screen.getByTestId('agn-activate'));
    expect(await screen.findByTestId('agn-notice')).toHaveTextContent('waiting for Acme');
    expect(screen.getByTestId('agr-status')).toHaveTextContent('In review');
  });
});

describe('clause comments', () => {
  it('opens a popover with the clause’s thread, and sends a reply and a new comment', async () => {
    await openNegotiate();
    fireEvent.click(screen.getByTestId('agn-clause-0-comments'));
    const popover = await screen.findByTestId('agn-clause-0-popover');
    expect(
      within(popover).getByRole('heading', {
        name: 'Comments on Uptime Guarantee',
      }),
    ).toBeInTheDocument();
    const thread = within(popover).getByTestId('agn-thread');
    const blocks = within(thread).getAllByTestId('agn-comment');
    expect(blocks).toHaveLength(2);
    expect(blocks[0]).toHaveTextContent('grace@globex.example');
    expect(blocks[0]).toHaveTextContent('Dec 4, 2026, 1:00 PM UTC · on version 2');
    expect(blocks[1]).toHaveAttribute('data-reply', 'true');
    expect(await axe(document.body, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-negotiate-comments', popoverMarkup());

    // Reply to the thread.
    fireEvent.click(within(thread).getByTestId('agn-reply'));
    expect(within(popover).getByTestId('agn-clause-0-replying')).toHaveTextContent(
      'Replying to grace@globex.example',
    );
    fireEvent.change(within(popover).getByLabelText('Your reply'), {
      target: { value: 'Agreed. Proposing it now.' },
    });
    fireEvent.click(within(popover).getByTestId('agn-clause-0-send'));
    await waitFor(() => expect(within(thread).getAllByTestId('agn-comment')).toHaveLength(3));
    expect(posts()[0]).toEqual({
      method: 'POST',
      url: `${BASE}/comments`,
      body: { body: 'Agreed. Proposing it now.', parent_id: COMMENTS[0].id },
    });

    // The composer is back on "new thread": a comment on the clause itself.
    expect(within(popover).queryByTestId('agn-clause-0-replying')).not.toBeInTheDocument();
    fireEvent.change(within(popover).getByLabelText('Comment on this clause'), {
      target: { value: 'What counts as downtime?' },
    });
    fireEvent.click(within(popover).getByTestId('agn-clause-0-send'));
    await waitFor(() => expect(within(popover).getAllByTestId('agn-thread')).toHaveLength(2));
    expect(posts()[1].body).toEqual({
      body: 'What counts as downtime?',
      term_id: 'term-1',
    });
    expect(
      screen.getByRole('button', { name: 'Comments on Uptime Guarantee: 4' }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('agn-status')).toHaveTextContent('Comment added.');
  });

  it('refuses an empty comment without sending, and shows REST’s refusal', async () => {
    await openNegotiate();
    const general = screen.getByTestId('agn-general-threads');
    fireEvent.click(within(general).getByTestId('agn-general-send'));
    expect(await within(general).findByRole('alert')).toHaveTextContent('Write a comment first.');
    expect(posts()).toEqual([]);

    override = (call) =>
      call.method === 'POST'
        ? {
            status: 422,
            body: {
              success: false,
              code: 'unknown_term',
              error: 'No such clause.',
            },
          }
        : null;
    fireEvent.change(within(general).getByLabelText('Comment on the agreement'), {
      target: { value: 'Hello' },
    });
    fireEvent.click(within(general).getByTestId('agn-general-send'));
    expect(await within(general).findByRole('alert')).toHaveTextContent('No such clause.');
    expect(within(general).getByLabelText('Comment on the agreement')).toHaveValue('Hello');
  });

  it('comments on the agreement as a whole from the general discussion', async () => {
    await openNegotiate();
    const general = screen.getByTestId('agn-general-threads');
    fireEvent.change(within(general).getByLabelText('Comment on the agreement'), {
      target: { value: 'Who signs for Globex?' },
    });
    fireEvent.click(within(general).getByTestId('agn-general-send'));
    await waitFor(() => expect(within(general).getAllByTestId('agn-thread')).toHaveLength(2));
    expect(posts()[0].body).toEqual({ body: 'Who signs for Globex?' });
  });
});

describe('proposals', () => {
  it('shows current vs. proposed, sends the whole list against the version read, and resets the approvals', async () => {
    await openNegotiate();
    fireEvent.click(screen.getByTestId('agn-clause-1-propose'));
    const term = await screen.findByTestId('agr-term-dialog');
    expect(within(term).getByRole('button', { name: 'Review proposal' })).toBeInTheDocument();
    fireEvent.change(within(term).getByTestId('agr-term-target'), {
      target: { value: '150' },
    });
    fireEvent.click(within(term).getByTestId('agr-term-save'));

    const dialog = await screen.findByTestId('agn-propose-dialog');
    expect(dialog).toHaveTextContent(
      'Sending writes version 4. Approvals of version 3 do not carry over: every party approves again.',
    );
    const rows = within(dialog).getAllByTestId('agn-propose-diff-row');
    expect(rows).toHaveLength(1);
    expect(rows[0]).toHaveTextContent('Response Latency');
    expect(rows[0]).toHaveTextContent('p95 latency under 200 ms');
    expect(rows[0]).toHaveTextContent('p95 latency under 150 ms');
    expect(
      within(dialog).getByRole('columnheader', { name: 'Current (version 3)' }),
    ).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText('Summary'), {
      target: { value: 'Tighten latency to 150 ms.' },
    });
    expect(await axe(document.body, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-negotiate-propose', bodyMarkup());

    fireEvent.click(within(dialog).getByTestId('agn-propose-send'));
    await waitFor(() => expect(screen.queryByTestId('agn-propose-dialog')).not.toBeInTheDocument());
    expect(posts()).toEqual([
      {
        method: 'POST',
        url: `${BASE}/propose`,
        body: {
          terms: [UPTIME, { ...LATENCY, target: 150 }, RATE],
          version: 3,
          summary: 'Tighten latency to 150 ms.',
        },
      },
    ]);
    expect(screen.getByTestId('agn-status')).toHaveTextContent(
      'Proposal sent as version 4. Every party is asked to approve again.',
    );
    // The page now shows version 4, which nobody has approved.
    expect(
      await screen.findByRole('heading', { name: 'Approvals for version 4' }),
    ).toBeInTheDocument();
    expect(screen.getByTestId('agn-check-1')).toHaveAttribute('data-state', 'waiting');
    expect(screen.getByTestId('agn-activate')).toBeDisabled();
  });

  it('proposes a removal and a new clause', async () => {
    await openNegotiate();
    fireEvent.click(screen.getByTestId('agn-clause-2-remove'));
    let dialog = await screen.findByTestId('agn-propose-dialog');
    let row = within(dialog).getByTestId('agn-propose-diff-row');
    expect(row).toHaveAttribute('data-change', 'removed');
    expect(row).toHaveTextContent('Rate Limits');
    fireEvent.click(within(dialog).getByTestId('agn-propose-send'));
    await waitFor(() => expect(screen.queryByTestId('agn-propose-dialog')).not.toBeInTheDocument());
    expect(posts()[0].body).toEqual({ terms: [UPTIME, LATENCY], version: 3 });

    await screen.findByRole('heading', { name: 'Approvals for version 4' });
    fireEvent.click(screen.getByTestId('agn-propose-clause'));
    const term = await screen.findByTestId('agr-term-dialog');
    fireEvent.click(within(term).getByTestId('agr-term-save'));
    dialog = await screen.findByTestId('agn-propose-dialog');
    row = within(dialog).getByTestId('agn-propose-diff-row');
    expect(row).toHaveAttribute('data-change', 'added');
    fireEvent.click(within(dialog).getByTestId('agn-propose-send'));
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect((posts()[1].body?.terms as AgreementTerm[]).length).toBe(3);
    expect(posts()[1].body?.version).toBe(4);
  });

  it('does not send a proposal that changes nothing', async () => {
    await openNegotiate();
    fireEvent.click(screen.getByTestId('agn-clause-0-propose'));
    fireEvent.click(
      within(await screen.findByTestId('agr-term-dialog')).getByTestId('agr-term-save'),
    );
    const dialog = await screen.findByTestId('agn-propose-dialog');
    expect(within(dialog).getByTestId('agn-propose-diff-same')).toHaveTextContent(
      'Nothing differs.',
    );
    const send = within(dialog).getByTestId('agn-propose-send');
    expect(send).toBeDisabled();
    expect(send).toHaveAttribute('title', 'The proposal is the same as the current terms.');
    expect(posts()).toEqual([]);
  });

  it('shows REST’s refusal in the dialog, and reloads when someone else proposed first', async () => {
    await openNegotiate();
    override = (call) =>
      call.url.endsWith('/propose')
        ? {
            status: 422,
            body: { success: false, error: 'target must be greater than 0' },
          }
        : null;
    fireEvent.click(screen.getByTestId('agn-clause-2-remove'));
    fireEvent.click(
      within(await screen.findByTestId('agn-propose-dialog')).getByTestId('agn-propose-send'),
    );
    expect(await screen.findByTestId('agn-propose-failure')).toHaveTextContent(
      'target must be greater than 0',
    );

    override = (call) =>
      call.url.endsWith('/propose')
        ? {
            status: 412,
            body: {
              success: false,
              code: 'precondition_failed',
              error: 'Reload.',
            },
          }
        : null;
    fireEvent.click(screen.getByTestId('agn-propose-send'));
    expect(await screen.findByTestId('agn-notice')).toHaveTextContent(
      'The page now shows their version; check it and try again.',
    );
    expect(screen.queryByTestId('agn-propose-dialog')).not.toBeInTheDocument();
  });
});

describe('outside review', () => {
  const NOBODY: ApprovalState = {
    ...APPROVALS,
    missing: ['Acme', 'Globex'],
    parties: APPROVALS.parties.map((row) => ({
      party: row.party,
      role: row.role,
      required: row.required,
      approved: false,
    })),
  };

  it('offers a draft Submit for review, and nothing else to write', async () => {
    events = EVENTS.slice(-1);
    comments = [];
    await openNegotiate({ ...AGREEMENT, status: 'draft', version: 1 }, NOBODY);
    expect(screen.getByTestId('agn-draft')).toHaveTextContent('This agreement is a draft.');
    expect(screen.queryByTestId('agn-activate')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agn-check-0-approve')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agn-propose-clause')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agn-general-send')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /What changed/ })).not.toBeInTheDocument();

    fireEvent.click(screen.getByTestId('agn-submit'));
    await waitFor(() => expect(screen.getByTestId('agr-status')).toHaveTextContent('In review'));
    expect(posts()).toEqual([{ method: 'POST', url: `${BASE}/submit`, body: null }]);
    expect(screen.getByTestId('agn-status')).toHaveTextContent('Submitted for review.');
    expect(await screen.findByTestId('agn-check-0-approve')).toBeInTheDocument();
    expect(screen.queryByTestId('agn-draft')).not.toBeInTheDocument();
  });

  it('is read-only once the agreement has left review, with its discussion kept', async () => {
    await openNegotiate(
      { ...AGREEMENT, status: 'active' },
      { ...APPROVALS, complete: true, missing: [] },
    );
    expect(screen.getByTestId('agn-closed')).toBeInTheDocument();
    expect(screen.queryByTestId('agn-activate')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agn-clause-0-propose')).not.toBeInTheDocument();
    expect(screen.queryByTestId('agn-general-send')).not.toBeInTheDocument();
    fireEvent.click(screen.getByTestId('agn-clause-0-comments'));
    const popover = await screen.findByTestId('agn-clause-0-popover');
    expect(within(popover).getAllByTestId('agn-comment')).toHaveLength(2);
    expect(within(popover).queryByTestId('agn-reply')).not.toBeInTheDocument();
    expect(within(popover).queryByRole('textbox')).not.toBeInTheDocument();
  });

  it('shows a failed read with Try again', async () => {
    override = (call) =>
      call.url.endsWith('/approvals')
        ? {
            status: 503,
            body: { success: false, error: 'Agreements are unavailable.' },
          }
        : null;
    current = AGREEMENT;
    render(
      <AgreementFrame id={ID} tab="negotiate">
        {(api) => <NegotiationView {...api} />}
      </AgreementFrame>,
    );
    expect(await screen.findByText('The negotiation could not be read')).toBeInTheDocument();
    expect(screen.getByText('Agreements are unavailable.')).toBeInTheDocument();
    override = () => null;
    fireEvent.click(screen.getByRole('button', { name: /Try again/ }));
    expect(await screen.findByTestId('agn-checklist')).toBeInTheDocument();
  });
});
