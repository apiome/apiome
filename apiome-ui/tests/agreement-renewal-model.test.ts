/**
 * The Renewal tab's model — CAG-2.3 (#6983): wording, the banner, the settings form checks and the
 * BFF body pickers of `lib/agreement-renewal.ts`.
 */

import {
  checkRenewalForm,
  daysLeftText,
  formFromState,
  noticeDaysText,
  periodText,
  pickOptOutBody,
  pickRenewBody,
  pickRenewalConfig,
  pickRenewalListQuery,
  renewalBanner,
  renewalDetail,
  sameSettings,
  toRenewalBody,
  type Renewal,
  type RenewalState,
} from '../lib/agreement-renewal';
import { sharingEndedNotice } from '../lib/agreement-data-sharing';
import { historyEntries } from '../lib/agreement-negotiation';

const ID = '00000000-0000-4000-8000-000000000001';
const NEXT = '00000000-0000-4000-8000-000000000002';
const href = (id: string) => `/a/${id}/renewal`;

const RENEWAL: Renewal = {
  id: 'r1',
  agreement_id: ID,
  agreement_title: 'Orders API SLA',
  renewal_type: 'auto',
  status: 'scheduled',
  previous_end: '2027-06-30',
  old_version: 4,
  new_effective_start: '2027-07-01',
  new_effective_end: '2028-06-30',
  opt_out_until: '2027-06-14',
  created_at: '2027-05-31T00:00:00Z',
};

const STATE: RenewalState = {
  agreement_id: ID,
  title: 'Orders API SLA',
  status: 'active',
  version: 4,
  mode: 'auto',
  notice_days: [90, 60, 30, 7],
  decision_days: 30,
  custom: true,
  effective_start: '2026-07-01',
  effective_end: '2027-06-30',
  days_left: 30,
  decision_deadline: '2027-05-31',
  next_period: { start: '2027-07-01', end: '2028-06-30' },
  opt_out_window_days: 14,
  opt_out_parties: ['Acme', 'Globex'],
  can_configure: true,
  can_renew: false,
  can_opt_out: true,
};

describe('wording', () => {
  it('says the period, the days left and the lead times', () => {
    expect(periodText('2027-07-01', '2028-06-30')).toBe('Jul 1, 2027 – Jun 30, 2028');
    expect(periodText(null, '2028-06-30')).toBe('—');
    expect(daysLeftText(45)).toBe('Ends in 45 days');
    expect(daysLeftText(1)).toBe('Ends in 1 day');
    expect(daysLeftText(0)).toBe('Ends today');
    expect(daysLeftText(-3)).toBe('Ended 3 days ago');
    expect(daysLeftText(null)).toBe('No end date');
    expect(noticeDaysText([7, 90, 30, 60])).toBe('90, 60, 30 and 7 days before the end');
    expect(noticeDaysText([14])).toBe('14 days before the end');
    expect(noticeDaysText([1])).toBe('1 day before the end');
  });
});

describe('the banner', () => {
  it('offers Opt out while an automatic renewal is scheduled', () => {
    const banner = renewalBanner({ ...STATE, current: RENEWAL }, href)!;
    expect(banner.tone).toBe('warn');
    expect(banner.text).toBe(
      'Renews automatically with the same terms for Jul 1, 2027 – Jun 30, 2028. Any provider or consumer can opt out until Jun 14, 2027.',
    );
    expect(banner.optOut).toBe(true);
  });

  it('links a renewal draft being negotiated', () => {
    const pending = {
      ...RENEWAL,
      renewal_type: 'manual' as const,
      status: 'pending' as const,
      new_agreement_id: NEXT,
    };
    const banner = renewalBanner({ ...STATE, current: pending }, href)!;
    expect(banner.link).toEqual({ href: `/a/${NEXT}/renewal`, label: 'Open the renewal draft' });
  });

  it('says who opted out, what renewed it, and what this agreement renews', () => {
    const optedOut = { ...RENEWAL, status: 'opted_out' as const, opted_out_party: 'Globex' };
    expect(renewalBanner({ ...STATE, decided: optedOut }, href)!.text).toBe(
      'Globex opted out of the renewal. The agreement ends on Jun 30, 2027.',
    );
    const renewed = {
      ...RENEWAL,
      renewal_type: 'manual' as const,
      status: 'renewed' as const,
      new_agreement_id: NEXT,
    };
    expect(renewalBanner({ ...STATE, decided: renewed }, href)!.link!.label).toBe(
      'Open the renewed agreement',
    );
    const from = renewalBanner({ ...STATE, renewed_from: { ...renewed } }, href)!;
    expect(from.text).toBe('This agreement renews Orders API SLA (version 4).');
    expect(from.link!.href).toBe(`/a/${ID}/renewal`);
    expect(renewalBanner(STATE, href)).toBeNull();
  });
});

describe('history details', () => {
  it('names the opt-out, the version and the successor', () => {
    expect(
      renewalDetail(
        { ...RENEWAL, status: 'opted_out', opted_out_party: 'Globex', reason: 'v2' },
        ID,
      ),
    ).toBe('Globex opted out: v2');
    expect(renewalDetail({ ...RENEWAL, status: 'renewed', new_version: 5 }, ID)).toBe(
      'Version 5 carries the new period',
    );
    const manual = {
      ...RENEWAL,
      renewal_type: 'manual' as const,
      new_agreement_id: NEXT,
      new_agreement_title: 'Orders API SLA',
    };
    expect(renewalDetail(manual, ID)).toBe('Draft: Orders API SLA');
    expect(renewalDetail(manual, NEXT)).toBe('Renewal of Orders API SLA (version 4)');
  });
});

describe('the settings form', () => {
  it('starts from the saved settings and knows when nothing changed', () => {
    const form = formFromState(STATE);
    expect(form).toEqual({ mode: 'auto', noticeDays: ['90', '60', '30', '7'], decisionDays: '30' });
    expect(sameSettings(form, STATE)).toBe(true);
    expect(sameSettings({ ...form, noticeDays: ['7', '30', '60', '90'] }, STATE)).toBe(true);
    expect(sameSettings({ ...form, mode: 'manual' }, STATE)).toBe(false);
  });

  it('checks the lead times and the deadline as REST does', () => {
    const ok = { mode: 'manual' as const, noticeDays: ['30', '7'], decisionDays: '10' };
    expect(checkRenewalForm(ok)).toEqual({});
    expect(checkRenewalForm({ ...ok, noticeDays: [] }).noticeDays).toBe(
      'Keep at least one notice.',
    );
    expect(
      checkRenewalForm({ ...ok, noticeDays: ['1', '2', '3', '4', '5', '6', '7'] }).noticeDays,
    ).toBe('At most 6 notices.');
    expect(checkRenewalForm({ ...ok, noticeDays: ['0'] }).noticeDays).toMatch(/from 1 to 365/);
    expect(checkRenewalForm({ ...ok, noticeDays: ['2.5'] }).noticeDays).toMatch(/whole number/);
    expect(checkRenewalForm({ ...ok, noticeDays: ['30', '30'] }).noticeDays).toBe(
      'Each notice needs a different number of days.',
    );
    expect(checkRenewalForm({ ...ok, decisionDays: '' }).decisionDays).toMatch(/whole number/);
    expect(checkRenewalForm({ ...ok, mode: 'auto' }).decisionDays).toMatch(/At least 14 days/);
    expect(toRenewalBody({ ...ok, noticeDays: ['7', '30'] })).toEqual({
      mode: 'manual',
      notice_days: [30, 7],
      decision_days: 10,
    });
  });
});

describe('the BFF pickers', () => {
  it('checks the settings body', () => {
    expect(
      pickRenewalConfig({ mode: 'auto', notice_days: [30], decision_days: 14, extra: 1 }),
    ).toEqual({
      ok: true,
      body: { mode: 'auto', notice_days: [30], decision_days: 14 },
    });
    expect(pickRenewalConfig(null).ok).toBe(false);
    expect(pickRenewalConfig({ mode: 'weekly', notice_days: [30], decision_days: 14 }).ok).toBe(
      false,
    );
    expect(pickRenewalConfig({ mode: 'auto', notice_days: [], decision_days: 14 }).ok).toBe(false);
    expect(pickRenewalConfig({ mode: 'auto', notice_days: [400], decision_days: 14 }).ok).toBe(
      false,
    );
    expect(pickRenewalConfig({ mode: 'auto', notice_days: [30], decision_days: 1.5 }).ok).toBe(
      false,
    );
  });

  it('checks the renew and opt-out bodies', () => {
    expect(pickRenewBody(null)).toEqual({ ok: true, body: {} });
    expect(pickRenewBody({ reason: '  New year ' })).toEqual({
      ok: true,
      body: { reason: 'New year' },
    });
    expect(pickRenewBody({ reason: 3 }).ok).toBe(false);
    expect(pickRenewBody({ reason: 'x'.repeat(1001) }).ok).toBe(false);
    expect(pickOptOutBody({ party: ' Globex ', reason: '' })).toEqual({
      ok: true,
      body: { party: 'Globex' },
    });
    expect(pickOptOutBody({ party: '' }).ok).toBe(false);
    expect(pickOptOutBody([]).ok).toBe(false);
  });

  it('keeps only the known history query', () => {
    const picked = pickRenewalListQuery(new URLSearchParams('limit=20&cursor=abc&evil=1'));
    expect(picked).toEqual({ ok: true, query: 'limit=20&cursor=abc' });
    expect(pickRenewalListQuery(new URLSearchParams('limit=0')).ok).toBe(false);
  });
});

describe('around the Renewal tab', () => {
  it('tells the Data sharing tab when an ended agreement disabled its sharing', () => {
    expect(sharingEndedNotice({ disabled_reason: 'expired' })).toMatch(
      /^Data sharing is disabled: the agreement has expired\./,
    );
    expect(sharingEndedNotice({ disabled_reason: 'terminated' })).toMatch(/was terminated/);
    expect(sharingEndedNotice({ disabled_reason: 'not_in_effect' })).toBeNull();
    expect(sharingEndedNotice({ disabled_reason: null })).toBeNull();
  });

  it('words the renew and opt-out events in the history', () => {
    const base = {
      from_status: 'active' as const,
      to_status: 'active' as const,
      at: '2027-06-15T00:00:00Z',
    };
    const entries = historyEntries(
      [
        { ...base, id: 'e1', action: 'renew', version: 5, actor: 'Lifecycle engine' },
        {
          ...base,
          id: 'e2',
          action: 'opt_out',
          version: 4,
          party: 'Globex',
          actor: 'ada@acme.example',
        },
      ],
      [],
      [],
    );
    const texts = entries.map((entry) => entry.text);
    expect(texts).toContain('renewed the agreement for the next period (version 5)');
    expect(texts).toContain('recorded that Globex opted out of the renewal');
  });
});
