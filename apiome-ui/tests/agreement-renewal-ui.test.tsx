/**
 * The Renewal tab — CAG-2.3 (#6983), Expiration & Renewal Management:
 * * the tab row with Renewal current; the dates (end, decision deadline, next period); the banner of
 *   a scheduled automatic renewal; the settings form; the renewal history;
 * * **Save settings** checks the form (lead times, the 14-day minimum for automatic) and sends it;
 * * **Opt out** needs a party, sends it and shows the opt-out;
 * * **Renew now** creates the successor draft and opens it;
 * * an ended agreement's settings are locked; axe.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `agreement-renewal`,
 * `agreement-renewal-opt-out` and `agreement-renewal-renew`.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

const push = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace: jest.fn(), push }),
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

import { AgreementFrame, RenewalSettings } from '../src/app/components/ade/agreements';
import type { Renewal, RenewalState } from '../lib/agreement-renewal';
import type { Agreement } from '../lib/agreements';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const ID = '00000000-0000-4000-8000-000000000001';
const NEXT = '00000000-0000-4000-8000-000000000002';

const AGREEMENT: Agreement = {
  id: ID,
  title: 'Acme ↔ Globex Orders API',
  status: 'active',
  parties: [
    { name: 'Acme', role: 'provider' },
    { name: 'Globex', role: 'consumer' },
    { name: 'Initech', role: 'observer' },
  ],
  terms: [],
  version: 4,
};

const SCHEDULED: Renewal = {
  id: '4e4e0000-0000-4000-8000-000000000003',
  agreement_id: ID,
  agreement_title: AGREEMENT.title,
  renewal_type: 'auto',
  status: 'scheduled',
  previous_end: '2027-06-30',
  old_version: 4,
  new_effective_start: '2027-07-01',
  new_effective_end: '2028-06-30',
  opt_out_until: '2027-06-14',
  requested_by: 'Lifecycle engine',
  created_at: '2027-05-31T00:00:00Z',
};

const HISTORY: Renewal[] = [
  SCHEDULED,
  {
    id: '4e4e0000-0000-4000-8000-000000000002',
    agreement_id: ID,
    agreement_title: AGREEMENT.title,
    renewal_type: 'auto',
    status: 'renewed',
    previous_end: '2026-06-30',
    old_version: 3,
    new_effective_start: '2026-07-01',
    new_effective_end: '2027-06-30',
    new_version: 4,
    opt_out_until: '2026-06-14',
    requested_by: 'Lifecycle engine',
    created_at: '2026-05-31T00:00:00Z',
    renewed_at: '2026-06-15T01:00:00Z',
  },
];

const STATE: RenewalState = {
  agreement_id: ID,
  title: AGREEMENT.title,
  status: 'active',
  version: 4,
  mode: 'auto',
  notice_days: [90, 60, 30, 7],
  decision_days: 30,
  custom: true,
  updated_by: 'ada@acme.example',
  updated_at: '2026-07-02T09:00:00Z',
  effective_start: '2026-07-01',
  effective_end: '2027-06-30',
  days_left: 26,
  decision_deadline: '2027-05-31',
  next_period: { start: '2027-07-01', end: '2028-06-30' },
  opt_out_window_days: 14,
  current: SCHEDULED,
  decided: null,
  renewed_from: null,
  opt_out_parties: ['Acme', 'Globex'],
  can_configure: true,
  can_renew: false,
  can_opt_out: true,
};

type Call = { method: string; url: string; body: Record<string, unknown> | null };
let calls: Call[];
let state: RenewalState;
let history: Renewal[];

beforeEach(() => {
  calls = [];
  state = STATE;
  history = HISTORY;
  push.mockReset();
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const url = String(input);
    const body =
      typeof init?.body === 'string' ? (JSON.parse(init.body) as Record<string, unknown>) : null;
    calls.push({ method, url, body });
    const path = url.split('?')[0];
    let answer: { status: number; body: unknown };
    if (method === 'PUT' && path.endsWith('/renewal-config')) {
      state = { ...state, ...(body as Partial<RenewalState>), custom: true };
      answer = { status: 200, body: { success: true, ...state } };
    } else if (method === 'POST' && path.endsWith('/opt-out-renewal')) {
      const optedOut = {
        ...SCHEDULED,
        status: 'opted_out' as const,
        opted_out_party: String(body?.party),
      };
      state = { ...state, current: null, decided: optedOut, can_opt_out: false, can_renew: true };
      history = [optedOut, ...history.slice(1)];
      answer = { status: 200, body: { success: true, ...state } };
    } else if (method === 'POST' && path.endsWith('/renew')) {
      answer = {
        status: 201,
        body: {
          success: true,
          renewal: {
            ...SCHEDULED,
            renewal_type: 'manual',
            status: 'pending',
            new_agreement_id: NEXT,
          },
          agreement: { ...AGREEMENT, id: NEXT, status: 'draft', version: 1 },
        },
      };
    } else if (path.endsWith('/renewal-config'))
      answer = { status: 200, body: { success: true, ...state } };
    else if (path.endsWith('/renewals'))
      answer = { status: 200, body: { success: true, items: history, next_cursor: null } };
    else answer = { status: 200, body: { success: true, ...AGREEMENT } };
    return {
      ok: answer.status < 400,
      status: answer.status,
      json: async () => answer.body,
    } as Response;
  }) as unknown as typeof fetch;
});

/** Render the Renewal tab and wait for its history. */
async function openTab() {
  const view = render(
    <AgreementFrame id={ID} tab="renewal">
      {(api) => <RenewalSettings {...api} />}
    </AgreementFrame>,
  );
  await screen.findByTestId('agr-renewal-dates');
  return view;
}

/** The dialog markup with the page behind it, for the dialog fixtures. */
const bodyMarkup = () => liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, '');

describe('the Renewal tab', () => {
  it('shows the dates, the scheduled renewal, the settings and the history', async () => {
    const { container } = await openTab();
    const tabs = screen.getByRole('navigation', { name: 'Agreement' });
    expect(within(tabs).getByRole('link', { name: 'Renewal' })).toHaveAttribute(
      'aria-current',
      'page',
    );
    expect(screen.getByTestId('agr-renewal-end')).toHaveTextContent('Jun 30, 2027');
    expect(screen.getByTestId('agr-renewal-end')).toHaveTextContent('Ends in 26 days');
    expect(screen.getByTestId('agr-renewal-deadline')).toHaveTextContent('May 31, 2027');
    expect(screen.getByTestId('agr-renewal-next')).toHaveTextContent('Jul 1, 2027 – Jun 30, 2028');
    expect(screen.getByTestId('agr-renewal-banner')).toHaveTextContent(
      'Any provider or consumer can opt out until Jun 14, 2027.',
    );
    expect(screen.getByTestId('agr-renewal-mode-auto')).toBeChecked();
    expect(screen.getByTestId('agr-renewal-notice-3')).toHaveValue(7);
    expect(screen.getByTestId('agr-renewal-save')).toBeDisabled(); // nothing changed yet
    expect(screen.getByTestId('agr-renewal-renew')).toBeDisabled(); // a renewal is in progress
    const table = screen.getByTestId('agr-renewal-history');
    expect(within(table).getAllByRole('row')).toHaveLength(3);
    expect(table).toHaveTextContent('Scheduled');
    expect(table).toHaveTextContent('Version 4 carries the new period');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-renewal', liveMarkup(container.firstElementChild!));
  });

  it('checks and saves the settings', async () => {
    await openTab();
    fireEvent.click(screen.getByTestId('agr-renewal-notice-add'));
    fireEvent.change(screen.getByTestId('agr-renewal-notice-4'), { target: { value: '30' } });
    fireEvent.change(screen.getByTestId('agr-renewal-decision'), { target: { value: '10' } });
    fireEvent.click(screen.getByTestId('agr-renewal-save'));
    expect(await screen.findByTestId('agr-renewal-notices-problem')).toHaveTextContent(
      'Each notice needs a different number of days.',
    );
    expect(screen.getByText(/At least 14 days for automatic renewal/)).toBeInTheDocument();
    expect(calls.some((call) => call.method === 'PUT')).toBe(false);

    fireEvent.change(screen.getByTestId('agr-renewal-notice-4'), { target: { value: '120' } });
    fireEvent.click(screen.getByTestId('agr-renewal-mode-manual'));
    fireEvent.click(screen.getByTestId('agr-renewal-save'));
    await waitFor(() => expect(calls.some((call) => call.method === 'PUT')).toBe(true));
    const put = calls.find((call) => call.method === 'PUT')!;
    expect(put.url).toBe(`/api/agreements/${ID}/renewal-config`);
    expect(put.body).toEqual({
      mode: 'manual',
      notice_days: [120, 90, 60, 30, 7],
      decision_days: 10,
    });
    expect(await screen.findByText('Renewal settings saved.')).toBeInTheDocument();
  });

  it('records an opt-out for a party', async () => {
    await openTab();
    fireEvent.click(screen.getByTestId('agr-renewal-banner-opt-out'));
    const dialog = await screen.findByTestId('agr-opt-out-dialog');
    expect(within(dialog).getByTestId('agr-opt-out-until')).toHaveTextContent('Jun 14, 2027');
    fireEvent.click(within(dialog).getByTestId('agr-opt-out-confirm'));
    expect(await within(dialog).findByText('Choose the party opting out.')).toBeInTheDocument();
    expect(await axe(dialog, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-renewal-opt-out', bodyMarkup());

    fireEvent.keyDown(within(dialog).getByTestId('agr-opt-out-party'), { key: 'ArrowDown' });
    fireEvent.click(await screen.findByRole('option', { name: 'Globex' }));
    fireEvent.change(within(dialog).getByTestId('agr-opt-out-reason'), {
      target: { value: 'Moving to Orders v2.' },
    });
    fireEvent.click(within(dialog).getByTestId('agr-opt-out-confirm'));
    await waitFor(() => expect(screen.queryByTestId('agr-opt-out-dialog')).toBeNull());
    const post = calls.find((call) => call.url.endsWith('/opt-out-renewal'))!;
    expect(post.body).toEqual({ party: 'Globex', reason: 'Moving to Orders v2.' });
    expect(await screen.findByTestId('agr-renewal-banner')).toHaveTextContent(
      'Globex opted out of the renewal. The agreement ends on Jun 30, 2027.',
    );
  });

  it('renews now into a successor draft and opens it', async () => {
    state = { ...STATE, mode: 'manual', current: null, can_renew: true, can_opt_out: false };
    history = [];
    await openTab();
    expect(screen.getByTestId('agr-renewal-history-empty')).toHaveTextContent('No renewals yet');
    fireEvent.click(screen.getByTestId('agr-renewal-renew'));
    const dialog = await screen.findByTestId('agr-renew-dialog');
    expect(dialog).toHaveTextContent(
      'A draft for Jul 1, 2027 – Jun 30, 2028 is created from this agreement',
    );
    expect(await axe(dialog, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('agreement-renewal-renew', bodyMarkup());
    fireEvent.change(within(dialog).getByTestId('agr-renew-reason'), {
      target: { value: 'New year' },
    });
    fireEvent.click(within(dialog).getByTestId('agr-renew-confirm'));
    await waitFor(() =>
      expect(push).toHaveBeenCalledWith(`/ade/dashboard/agreements/${NEXT}/terms`),
    );
    expect(calls.find((call) => call.url.endsWith('/renew'))!.body).toEqual({ reason: 'New year' });
  });

  it('locks the settings of an agreement that has ended', async () => {
    state = {
      ...STATE,
      status: 'expired',
      current: null,
      can_configure: false,
      can_opt_out: false,
      can_renew: true,
      days_left: -4,
    };
    await openTab();
    expect(screen.getByTestId('agr-renewal-locked')).toBeInTheDocument();
    expect(screen.getByTestId('agr-renewal-mode-auto')).toBeDisabled();
    expect(screen.queryByTestId('agr-renewal-save')).toBeNull();
    expect(screen.getByTestId('agr-renewal-end')).toHaveTextContent('Ended 4 days ago');
    expect(screen.getByTestId('agr-renewal-renew')).toBeEnabled();
  });

  it('says when the settings cannot be read', async () => {
    global.fetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      const failing = url.includes('/renewal-config');
      return {
        ok: !failing,
        status: failing ? 500 : 200,
        json: async () =>
          failing
            ? { error: 'Renewal is away.' }
            : url.includes('/renewals')
              ? { items: [] }
              : AGREEMENT,
      } as Response;
    }) as unknown as typeof fetch;
    render(
      <AgreementFrame id={ID} tab="renewal">
        {(api) => <RenewalSettings {...api} />}
      </AgreementFrame>,
    );
    expect(await screen.findByText('The renewal settings could not be read')).toBeInTheDocument();
  });
});
