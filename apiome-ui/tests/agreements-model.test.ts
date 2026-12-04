/**
 * @jest-environment node
 */
/**
 * The SLA terms model — CAG-1.2 (#6976): the consistency rules (the same as apiome-rest's
 * `app.agreement_model`), the human-readable summaries and facts, reordering, cleaning a clause
 * before it is sent, and the BFF's check of a terms save.
 */

import {
  TERM_TYPES,
  TERM_TYPE_IDS,
  breachText,
  checkTerm,
  cleanTerm,
  isAgreementId,
  moveTerm,
  newTerm,
  partiesLine,
  pickTermsPatch,
  summarizeTerm,
  targetText,
  termFacts,
  termHeading,
  type AgreementTerm,
} from '../lib/agreements';

/** A valid clause of `type` with `fields` applied. */
function term(type: AgreementTerm['type'], fields: Partial<AgreementTerm> = {}): AgreementTerm {
  return { ...newTerm(type), ...fields };
}

describe('the vocabulary', () => {
  it('has the five clause types, each with metrics and an example target that passes its own rules', () => {
    expect(TERM_TYPE_IDS).toEqual([
      'uptime',
      'latency',
      'error_rate',
      'rate_limit',
      'data_retention',
    ]);
    for (const type of TERM_TYPE_IDS) {
      expect(TERM_TYPES[type].metrics.length).toBeGreaterThan(0);
      expect(checkTerm(newTerm(type))).toEqual({});
    }
  });

  it('starts a new clause monthly with a notification, and data retention deleted on termination', () => {
    expect(newTerm('latency')).toEqual({
      type: 'latency',
      metric: 'p50',
      target: 200,
      window: 'monthly',
      breach_consequence: { type: 'notification' },
    });
    expect(newTerm('data_retention').delete_on_termination).toBe(true);
  });
});

describe('checkTerm — logical consistency', () => {
  it.each([
    ['uptime above 100%', term('uptime', { target: 100.1 }), 'target'],
    ['uptime of 0%', term('uptime', { target: 0 }), 'target'],
    ['an error rate of 100%', term('error_rate', { target: 100 }), 'target'],
    ['a negative error rate', term('error_rate', { target: -1 }), 'target'],
    ['a latency of 0 ms', term('latency', { target: 0 }), 'target'],
    ['a fractional latency', term('latency', { target: 1.5 }), 'target'],
    ['a fractional rate limit', term('rate_limit', { target: 10.5 }), 'target'],
    ['negative retention', term('data_retention', { target: -1 }), 'target'],
    ['a blank target', term('uptime', { target: Number.NaN }), 'target'],
    ['a metric of another type', term('uptime', { metric: 'p95' }), 'metric'],
    [
      'an unknown window',
      term('uptime', { window: 'weekly' as AgreementTerm['window'] }),
      'window',
    ],
    [
      'a credit of 0%',
      term('uptime', { breach_consequence: { type: 'credit', credit_percent: 0 } }),
      'breach',
    ],
    [
      'a credit over 100%',
      term('uptime', { breach_consequence: { type: 'credit', credit_percent: 101 } }),
      'breach',
    ],
    [
      'a credit with no number',
      term('uptime', { breach_consequence: { type: 'credit', credit_percent: Number.NaN } }),
      'breach',
    ],
    ['a long heading', term('uptime', { title: 'x'.repeat(201) }), 'title'],
    ['long exclusions', term('uptime', { exclusions: 'x'.repeat(1001) }), 'exclusions'],
  ])('refuses %s', (_name, clause, field) => {
    expect(Object.keys(checkTerm(clause))).toEqual([field]);
  });

  it('accepts the edges the rules allow', () => {
    expect(checkTerm(term('uptime', { target: 100 }))).toEqual({});
    expect(checkTerm(term('error_rate', { target: 0 }))).toEqual({});
    expect(checkTerm(term('data_retention', { target: 0 }))).toEqual({});
    expect(
      checkTerm(term('uptime', { breach_consequence: { type: 'credit', credit_percent: 100 } })),
    ).toEqual({});
  });

  it('names the type first when it is not one', () => {
    expect(
      checkTerm({ ...newTerm('uptime'), type: 'throughput' as AgreementTerm['type'] }),
    ).toEqual({
      type: 'Choose what the clause measures.',
    });
  });

  it('explains a percentage range in words', () => {
    expect(checkTerm(term('uptime', { target: 120 })).target).toBe('A percentage at most 100.');
    expect(checkTerm(term('error_rate', { target: 100 })).target).toBe('A percentage below 100.');
    expect(checkTerm(term('rate_limit', { target: 2.5 })).target).toBe(
      'Enter a whole number of requests.',
    );
  });
});

describe('summaries', () => {
  it('reads like the issue’s example', () => {
    const uptime = term('uptime', {
      target: 99.9,
      breach_consequence: { type: 'credit', credit_percent: 10 },
    });
    expect(summarizeTerm(uptime)).toBe(
      '99.9% uptime measured monthly; breach triggers 10% service credit',
    );
  });

  it.each([
    [
      term('latency', { metric: 'p95', target: 200, window: 'rolling_24h' }),
      'p95 latency under 200 ms measured over a rolling 24 hours; breach triggers a notification',
    ],
    [
      term('error_rate', {
        metric: 'server_error_percent',
        target: 0.5,
        window: 'quarterly',
        breach_consequence: { type: 'termination' },
      }),
      'server error rate (5xx) at most 0.5% measured quarterly; breach triggers a right to terminate',
    ],
    [
      term('error_rate', { metric: 'error_percent', target: 1 }),
      'error rate (4xx and 5xx) at most 1% measured monthly; breach triggers a notification',
    ],
    [
      term('rate_limit', { metric: 'requests_per_minute', target: 1000 }),
      'up to 1,000 requests per minute measured monthly; breach triggers a notification',
    ],
    [
      term('data_retention', { target: 30 }),
      'data kept at most 30 days measured monthly, deleted when the agreement ends; breach triggers a notification',
    ],
    [
      term('data_retention', { target: 1, delete_on_termination: false }),
      'data kept at most 1 day measured monthly; breach triggers a notification',
    ],
    [
      term('data_retention', { target: 0 }),
      'data not stored measured monthly; breach triggers a notification',
    ],
  ])('summarizes %j', (clause, text) => {
    expect(summarizeTerm(clause)).toBe(text);
  });

  it('heads a card with its title, or its type', () => {
    expect(termHeading(term('uptime', { title: '  Uptime Guarantee ' }))).toBe('Uptime Guarantee');
    expect(termHeading(term('latency'))).toBe('Response latency');
  });

  it('lists the card’s facts, the optional ones only when set', () => {
    const clause = term('uptime', {
      target: 99.95,
      breach_consequence: { type: 'credit', credit_percent: 15 },
      exclusions: 'Scheduled maintenance (up to 4h/month)',
    });
    expect(termFacts(clause)).toEqual([
      { label: 'Metric', value: 'Uptime %' },
      { label: 'Target', value: '99.95%' },
      { label: 'Window', value: 'Monthly' },
      { label: 'Breach', value: '15% service credit' },
      { label: 'Exclusions', value: 'Scheduled maintenance (up to 4h/month)' },
    ]);
    const latency = term('latency', {
      metric: 'p95',
      target: 200,
      window: 'rolling_24h',
      scope: 'GET endpoints only',
    });
    expect(termFacts(latency).map((fact) => `${fact.label}: ${fact.value}`)).toEqual([
      'Metric: p95 latency',
      'Target: < 200 ms',
      'Window: Rolling 24h',
      'Breach: Notification only',
      'Measurement: GET endpoints only',
    ]);
    expect(
      termFacts(term('data_retention')).find((fact) => fact.label === 'On termination')?.value,
    ).toBe('Data deleted');
  });

  it('writes targets and breaches with their units', () => {
    expect(targetText(term('error_rate', { target: 0.1 }))).toBe('≤ 0.1%');
    expect(targetText(term('rate_limit', { metric: 'requests_per_day', target: 50000 }))).toBe(
      '50,000 requests per day',
    );
    expect(targetText(term('data_retention', { target: 1 }))).toBe('1 day');
    expect(breachText({ type: 'termination' })).toBe('Termination right');
  });
});

describe('moveTerm', () => {
  it('moves one clause, keeping the others in order', () => {
    expect(moveTerm(['a', 'b', 'c', 'd'], 0, 2)).toEqual(['b', 'c', 'a', 'd']);
    expect(moveTerm(['a', 'b', 'c', 'd'], 3, 0)).toEqual(['d', 'a', 'b', 'c']);
  });

  it('returns a copy unchanged for the same place or an index out of range', () => {
    const list = ['a', 'b'];
    expect(moveTerm(list, 1, 1)).toEqual(list);
    expect(moveTerm(list, 0, 5)).toEqual(list);
    expect(moveTerm(list, -1, 0)).toEqual(list);
    expect(moveTerm(list, 0, 1)).not.toBe(list);
  });
});

describe('cleanTerm', () => {
  it('trims the wording, drops what is blank, and keeps only the credit’s own field', () => {
    const dirty = {
      ...term('uptime', { title: '  Uptime  ', exclusions: '   ', scope: '' }),
      breach_consequence: {
        type: 'notification',
        credit_percent: 5,
      } as unknown as AgreementTerm['breach_consequence'],
      delete_on_termination: true,
    };
    expect(cleanTerm(dirty)).toEqual({
      type: 'uptime',
      metric: 'uptime_percent',
      target: 99.9,
      window: 'monthly',
      breach_consequence: { type: 'notification' },
      title: 'Uptime',
    });
  });

  it('always says whether retained data is deleted', () => {
    expect(
      cleanTerm({ ...term('data_retention'), delete_on_termination: undefined })
        .delete_on_termination,
    ).toBe(true);
  });
});

describe('pickTermsPatch', () => {
  it('passes the list and the version', () => {
    expect(pickTermsPatch({ terms: [{ type: 'uptime' }], version: 3 })).toEqual({
      ok: true,
      terms: [{ type: 'uptime' }],
      version: 3,
    });
    expect(pickTermsPatch({ terms: [] })).toEqual({ ok: true, terms: [], version: null });
  });

  it.each([
    [null, 'Send a JSON object.'],
    [[], 'Send a JSON object.'],
    [{ terms: [], status: 'active' }, 'status is not a field of a terms save.'],
    [{ terms: 'x' }, 'terms must be a list.'],
    [{ terms: [1] }, 'Each term must be an object.'],
    [{ terms: Array.from({ length: 201 }, () => ({})) }, 'An agreement holds at most 200 terms.'],
    [{ terms: [], version: 0 }, 'version must be a positive whole number.'],
    [{ terms: [], version: '3' }, 'version must be a positive whole number.'],
  ])('refuses %j', (body, error) => {
    expect(pickTermsPatch(body)).toEqual({ ok: false, error });
  });
});

describe('ids and parties', () => {
  it('accepts only a UUID as an agreement id', () => {
    expect(isAgreementId('00000000-0000-4000-8000-000000000001')).toBe(true);
    expect(isAgreementId('../tenants')).toBe(false);
    expect(isAgreementId('')).toBe(false);
  });

  it('writes providers ↔ consumers, leaving observers out', () => {
    expect(
      partiesLine([
        { name: 'Acme', role: 'provider' },
        { name: 'Globex', role: 'consumer' },
        { name: 'Initech', role: 'consumer' },
        { name: 'Audit LLP', role: 'observer' },
      ]),
    ).toBe('Acme ↔ Globex, Initech');
  });
});
