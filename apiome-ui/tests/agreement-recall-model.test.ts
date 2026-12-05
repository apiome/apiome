/**
 * Consent revocation and data recall, the pure model — CAG-2.5 (#6985): the revocation form, the
 * recall-step form, the deadline words, the open steps and the BFF pickers.
 */

import {
  DEFAULT_DEADLINE_DAYS,
  RECALL_STATUSES,
  checkRecallStep,
  checkRevokeForm,
  consumerParties,
  deadlineFromNow,
  formatRecallDay,
  isRecallNoticeId,
  openSteps,
  pickRecallListQuery,
  pickRecallStep,
  pickRevocation,
  recallDeadlineLine,
  toRecallStepBody,
  type RecallNotice,
} from '../lib/agreement-recall';
import { AGREEMENT_STATUSES, STATUS_LABELS, isInEffect } from '../lib/agreements';

const NOW = Date.parse('2026-12-04T12:00:00Z');
const NOTICE: RecallNotice = {
  id: '70000000-0000-4000-8000-000000000001',
  grant_id: 'c0a50000-0000-4000-8000-000000000001',
  revocation_id: 'c0a50000-0000-4000-8000-000000000002',
  class_schema_id: 'c5000000-0000-4000-8000-000000000001',
  project_slug: 'crm',
  version_label: '2.1.0',
  class_name: 'Customer',
  granting_party: 'Northwind',
  consumer_parties: ['Globex'],
  reason: 'Withdrawn',
  deadline_days: 30,
  deadline_at: '2027-01-03T12:00:00Z',
  sent_at: '2026-12-04T12:00:00Z',
  status: 'pending',
  late: false,
};

describe('the partially active status', () => {
  it('is a status in effect with its own label', () => {
    expect(AGREEMENT_STATUSES).toContain('partially_active');
    expect(STATUS_LABELS.partially_active).toBe('Partially active');
    expect(isInEffect('partially_active')).toBe(true);
    expect(isInEffect('active')).toBe(true);
    expect(isInEffect('violated')).toBe(true);
    expect(isInEffect('terminated')).toBe(false);
    expect(isInEffect('draft')).toBe(false);
  });
});

describe('the revocation form', () => {
  it('needs a reason and a deadline from 1 to 365 days', () => {
    expect(checkRevokeForm({ reason: 'Withdrawn', days: String(DEFAULT_DEADLINE_DAYS) })).toEqual(
      {},
    );
    expect(checkRevokeForm({ reason: '  ', days: '30' })).toEqual({
      reason: 'Say why consent is revoked.',
    });
    expect(checkRevokeForm({ reason: 'x'.repeat(1001), days: '30' }).reason).toMatch(
      /at most 1000/,
    );
    for (const days of ['0', '366', '1.5', '', 'ten', '-3']) {
      expect(checkRevokeForm({ reason: 'x', days }).days).toBe(
        'Enter a whole number of days from 1 to 365.',
      );
    }
    expect(checkRevokeForm({ reason: 'x', days: '365' })).toEqual({});
  });

  it('previews the deadline day', () => {
    expect(deadlineFromNow(30, NOW)).toBe('Jan 3, 2027');
    expect(deadlineFromNow(0, NOW)).toBe('—');
    expect(deadlineFromNow(1.5, NOW)).toBe('—');
  });
});

describe('a notice', () => {
  it('has words and a badge for every status', () => {
    expect(Object.keys(RECALL_STATUSES).sort()).toEqual([
      'acknowledged',
      'completed',
      'overdue',
      'pending',
    ]);
    expect(RECALL_STATUSES.overdue.badge).toBe('failed');
  });

  it('says how its deadline stands', () => {
    expect(recallDeadlineLine(NOTICE, NOW)).toBe('Due Jan 3, 2027 · 30 days left');
    expect(recallDeadlineLine({ ...NOTICE, deadline_at: '2026-12-05T11:00:00Z' }, NOW)).toBe(
      'Due Dec 5, 2026 · 1 day left',
    );
    expect(recallDeadlineLine({ ...NOTICE, deadline_at: '2026-12-04T12:00:00Z' }, NOW)).toBe(
      'Due today',
    );
    expect(
      recallDeadlineLine(
        { ...NOTICE, status: 'overdue', deadline_at: '2026-12-01T00:00:00Z' },
        NOW,
      ),
    ).toBe('Was due Dec 1, 2026');
    expect(
      recallDeadlineLine(
        { ...NOTICE, status: 'completed', deletion_confirmed_at: '2026-12-10T00:00:00Z' },
        NOW,
      ),
    ).toBe('Confirmed Dec 10, 2026');
    expect(
      recallDeadlineLine(
        {
          ...NOTICE,
          status: 'completed',
          late: true,
          deletion_confirmed_at: '2027-02-01T00:00:00Z',
        },
        NOW,
      ),
    ).toBe('Confirmed Feb 1, 2027, after the deadline');
  });

  it('offers only the steps still open', () => {
    expect(openSteps(NOTICE)).toEqual({ acknowledge: true, confirm: true });
    expect(openSteps({ ...NOTICE, acknowledged_at: '2026-12-05T00:00:00Z' })).toEqual({
      acknowledge: false,
      confirm: true,
    });
    expect(
      openSteps({ ...NOTICE, acknowledged_at: 'x', deletion_confirmed_at: '2026-12-06T00:00:00Z' }),
    ).toEqual({ acknowledge: false, confirm: false });
  });

  it('formats a day the same for every reader', () => {
    expect(formatRecallDay('2027-01-03T23:30:00Z')).toBe('Jan 3, 2027');
    expect(formatRecallDay(null)).toBe('—');
    expect(formatRecallDay('nope')).toBe('—');
  });
});

describe('the recall-step form', () => {
  const parties = consumerParties([
    { name: 'Acme', role: 'provider' },
    { name: 'Globex', role: 'consumer' },
    { name: 'Initech', role: 'consumer' },
    { name: 'Audit Co', role: 'observer' },
  ]);

  it('takes only a consumer party', () => {
    expect(parties).toEqual(['Globex', 'Initech']);
    expect(checkRecallStep({ party: '', note: '', evidence: '' }, parties).party).toBe(
      'Choose the consumer party this is for.',
    );
    expect(checkRecallStep({ party: 'Acme', note: '', evidence: '' }, parties).party).toBeDefined();
    expect(checkRecallStep({ party: 'Globex', note: '', evidence: '' }, parties)).toEqual({});
  });

  it('checks the evidence link and the note', () => {
    expect(
      checkRecallStep({ party: 'Globex', note: '', evidence: 'ftp://x' }, parties).evidence,
    ).toBe('“ftp://x” is not an http or https link.');
    expect(
      checkRecallStep({ party: 'Globex', note: 'x'.repeat(1001), evidence: '' }, parties).note,
    ).toMatch(/at most 1000/);
  });

  it('builds the body for each step', () => {
    const form = { party: 'Globex', note: ' Done ', evidence: ' https://t.example/1 ' };
    expect(toRecallStepBody('confirm', form)).toEqual({
      party: 'Globex',
      note: 'Done',
      evidence_url: 'https://t.example/1',
    });
    expect(toRecallStepBody('acknowledge', form)).toEqual({ party: 'Globex', note: 'Done' });
    expect(toRecallStepBody('acknowledge', { party: 'Globex', note: '', evidence: '' })).toEqual({
      party: 'Globex',
    });
  });
});

describe('the BFF pickers', () => {
  it('checks a revocation', () => {
    expect(pickRevocation({ reason: ' gone ' })).toEqual({ ok: true, body: { reason: 'gone' } });
    expect(pickRevocation({ reason: 'gone', recall_deadline_days: 14 })).toEqual({
      ok: true,
      body: { reason: 'gone', recall_deadline_days: 14 },
    });
    expect(pickRevocation({ reason: '' })).toEqual({
      ok: false,
      error: 'Say why consent is revoked.',
    });
    expect(pickRevocation({ reason: 'x', force: true })).toEqual({
      ok: false,
      error: 'force is not a field of a revocation.',
    });
    expect(pickRevocation({ reason: 'x'.repeat(1001) }).ok).toBe(false);
    for (const days of [0, 366, 1.5, '30']) {
      expect(pickRevocation({ reason: 'x', recall_deadline_days: days }).ok).toBe(false);
    }
    expect(pickRevocation(null).ok).toBe(false);
    expect(pickRevocation([]).ok).toBe(false);
  });

  it('checks a step body', () => {
    expect(pickRecallStep('acknowledge', { party: ' Globex ', note: 'ok' })).toEqual({
      ok: true,
      body: { party: 'Globex', note: 'ok' },
    });
    expect(pickRecallStep('acknowledge', { party: 'Globex', evidence_url: 'https://x' })).toEqual({
      ok: false,
      error: 'evidence_url is not a field of this step.',
    });
    expect(
      pickRecallStep('confirm', { party: 'Globex', evidence_url: 'https://x', note: '' }),
    ).toEqual({
      ok: true,
      body: { party: 'Globex', evidence_url: 'https://x' },
    });
    expect(pickRecallStep('confirm', { party: '' })).toEqual({
      ok: false,
      error: 'Name the consumer party.',
    });
    expect(pickRecallStep('confirm', { party: 'Globex', note: 5 })).toEqual({
      ok: false,
      error: 'note must be text.',
    });
  });

  it('checks the list query', () => {
    expect(pickRecallListQuery(new URLSearchParams('state=all&limit=200&cursor=abc&x=1'))).toEqual({
      ok: true,
      query: 'state=all&limit=200&cursor=abc',
    });
    expect(pickRecallListQuery(new URLSearchParams('state=late')).ok).toBe(false);
    expect(pickRecallListQuery(new URLSearchParams('limit=0')).ok).toBe(false);
    expect(pickRecallListQuery(new URLSearchParams(''))).toEqual({ ok: true, query: '' });
  });

  it('knows a notice id', () => {
    expect(isRecallNoticeId(NOTICE.id)).toBe(true);
    expect(isRecallNoticeId('nope')).toBe(false);
  });
});
