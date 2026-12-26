/**
 * The model of **Generate a pact from a mock** — PFX-9.3 (#7321), `lib/pact-from-mock.ts`.
 *
 * * the capture tag and its rules are the mock's own, so a tag it would refuse is caught first;
 * * the proxies' inputs: an unknown, missing, mistyped or oversized field is refused by name;
 * * the answers are read defensively — a shape the page cannot read is `null`, never a crash;
 * * every row of **Captured calls** has a reason, and what the pact cannot use cannot be ticked;
 * * the presets, the status line for each state, the changes since the previous pact and the
 *   command block.
 */

import fixture from './fixtures/pact-from-mock.json';
import {
  FROM_MOCK_ROUTE,
  MAX_NAME_CHARS,
  PRESETS,
  STRICTNESS_PRESETS,
  captureTag,
  capturedCountLine,
  capturedRows,
  changeLines,
  elapsedLabel,
  findSession,
  fromMockCommandAction,
  isSessionId,
  looserNote,
  mockIsOn,
  mockedSpecLine,
  nameProblem,
  overrideProblem,
  pactFileName,
  pickGenerateBody,
  pickLinkBody,
  pickSessionsQuery,
  presetOf,
  readFromMockPrefill,
  readGenerateAnswer,
  readMockVersions,
  readSessions,
  redactionRows,
  refusedSentence,
  setupSnippet,
  statusLine,
  statusTone,
  usageSummary,
  type GenerateReport,
  type MockVersion,
  type StatusInput,
} from '../lib/pact-from-mock';
import {
  FIELD_USAGE_NO_CONSUMER,
  FIELD_USAGE_UNAVAILABLE as FIELD_USAGE_MISSING,
  fieldUsageProblem,
  readSessions as readSessionList,
} from '../lib/pact-from-mock';
import { pactCommandSurfaces, unsupportedLines } from '../lib/pact-commands';
import { FIRST_PACT_CARDS } from '../lib/pact-setup';
import { WAYS_IN } from '../lib/pact-overview';

const SESSION = fixture.sessions.sessions[0];
const REPORT = readGenerateAnswer(fixture.generated)!.report;
const LIVE: MockVersion = {
  id: 'v1',
  label: '2.7.0',
  mockEnabled: true,
  mockBaseUrl: 'https://mock.apiome.dev/acme/billing-api/2.7.0',
  mockPrivate: false,
};
const OFF: MockVersion = {
  id: 'v2',
  label: '2.8.0-rc1',
  mockEnabled: false,
  mockBaseUrl: null,
  mockPrivate: false,
};

describe('the capture tag', () => {
  it('joins the consumer and version, keeping a scoped name whole', () => {
    expect(captureTag('Orders UI', '3.4.0')).toBe('Orders UI@3.4.0');
    expect(captureTag('@acme/web', '1.2.0')).toBe('@acme/web@1.2.0');
  });

  it('refuses what the mock would refuse', () => {
    expect(nameProblem('Orders UI', 'consumer')).toBeNull();
    expect(nameProblem('  ', 'consumer')).toBe('Give the consumer.');
    expect(nameProblem('3.4.0 ', 'consumer version')).toContain('space at its start or end');
    expect(nameProblem('a'.repeat(MAX_NAME_CHARS + 1), 'consumer')).toContain(
      `longer than ${MAX_NAME_CHARS}`,
    );
    expect(nameProblem('a\u0007b', 'consumer')).toContain('control character');
  });

  it('writes the three lines a consumer needs', () => {
    expect(setupSnippet(LIVE.mockBaseUrl as string, 'Orders UI', '3.4.0').split('\n')).toEqual([
      'API_BASE_URL=https://mock.apiome.dev/acme/billing-api/2.7.0',
      'X-Mock-Capture: Orders UI@3.4.0     # on every request, or once in your HTTP client',
      'X-Api-Key: <an API key of this workspace>',
    ]);
  });
});

describe('reading the mock versions', () => {
  it('reads either spelling and drops a row without an id or a label', () => {
    const versions = readMockVersions({
      versions: [
        fixture.versions[0],
        {
          id: 'x',
          version_id: '1.0.0',
          mock_enabled: true,
          mock_base_url: 'http://m/a/b/1.0.0',
          mock_private: true,
        },
        { id: 'y' },
        'nonsense',
      ],
    })!;
    expect(versions.map((version) => version.label)).toEqual(['2.7.0', '1.0.0']);
    expect(versions[1]).toMatchObject({
      mockEnabled: true,
      mockPrivate: true,
      mockBaseUrl: 'http://m/a/b/1.0.0',
    });
    expect(readMockVersions({ success: false })).toBeNull();
    expect(readMockVersions(null)).toBeNull();
  });

  it('counts a mock as on only when it is enabled and has an address', () => {
    expect(mockIsOn(LIVE)).toBe(true);
    expect(mockIsOn(OFF)).toBe(false);
    expect(mockIsOn({ ...LIVE, mockBaseUrl: null })).toBe(false);
    expect(mockIsOn(null)).toBe(false);
  });
});

describe('reading the sessions', () => {
  it('reads the list and finds the consumer version’s session', () => {
    const list = readSessions(fixture.sessions)!;
    expect(list.retentionDays).toBe(7);
    expect(findSession(list.sessions, '3.4.0')).toMatchObject({
      id: SESSION.id,
      callCount: 23,
      consumerVersion: '3.4.0',
    });
    expect(findSession(list.sessions, '3.5.0')).toBeNull();
    expect(readSessions({ sessions: 'no' })).toBeNull();
    expect(readSessions({ sessions: [{ consumer: 'no id' }, null] })!.sessions).toEqual([]);
  });

  it('says how many calls were served but not recorded, and why', () => {
    const [session] = readSessions({
      sessions: [
        {
          ...SESSION,
          refused_count: 3,
          refused: { 'session-full': 2, 'credential-residual': 1, odd: 0 },
        },
      ],
    })!.sessions;
    expect(refusedSentence(session)).toBe(
      '3 calls were served but not recorded: 2 because the session is full (5,000 calls), 1 because a credential was still in the call after redaction.',
    );
    expect(refusedSentence(readSessions(fixture.sessions)!.sessions[0])).toBeNull();
  });
});

describe('the proxies’ input', () => {
  it('takes exactly the three session filters', () => {
    const ok = pickSessionsQuery(
      new URLSearchParams('project=billing-api&version=2.7.0&consumer=Orders+UI'),
    );
    expect(ok.ok && ok.value.toString()).toBe(
      'project=billing-api&version=2.7.0&consumer=Orders+UI',
    );
    for (const [query, word] of [
      ['project=a&version=b', 'consumer parameter is required'],
      ['project=a&version=b&consumer=c&tenant=other', 'Unsupported parameter tenant'],
      ['project=a&project=b&version=b&consumer=c', 'more than once'],
      ['project=&version=b&consumer=c', 'empty or too long'],
      [`project=${'a'.repeat(201)}&version=b&consumer=c`, 'empty or too long'],
    ]) {
      const picked = pickSessionsQuery(new URLSearchParams(query));
      expect(picked.ok ? '' : picked.error).toContain(word);
    }
  });

  it('knows a session id from anything else', () => {
    expect(isSessionId(SESSION.id)).toBe(true);
    expect(isSessionId('../settings')).toBe(false);
    expect(isSessionId('')).toBe(false);
  });

  it('checks the generation body and fills its defaults', () => {
    const ok = pickGenerateBody({ session: SESSION.id });
    expect(ok.ok && ok.value).toEqual({
      session: SESSION.id,
      matching: 'type',
      fields: 'all',
      overrides: [],
      leave_out: [],
    });
    const full = pickGenerateBody({
      session: SESSION.id,
      provider: ' Billing Service ',
      matching: 'spec',
      fields: 'read',
      overrides: [
        { interaction: 'POST /invoices', path: '$.id', match: 'uuid' },
        { interaction: 'GET /invoices/{id}', path: '$.ref', match: 'regex', regex: '^INV-' },
      ],
      leave_out: ['GET /health returns 200'],
    });
    expect(full.ok && full.value).toEqual({
      session: SESSION.id,
      provider: 'Billing Service',
      matching: 'spec',
      fields: 'read',
      overrides: [
        { interaction: 'POST /invoices', path: '$.id', match: 'uuid' },
        { interaction: 'GET /invoices/{id}', path: '$.ref', match: 'regex', regex: '^INV-' },
      ],
      leave_out: ['GET /health returns 200'],
    });
  });

  it.each([
    [null, 'must be a JSON object'],
    [{ session: SESSION.id, tenant: 'other' }, 'Unsupported field tenant'],
    [{ session: 'nope' }, 'session must be a capture session id'],
    [{ session: SESSION.id, provider: '' }, 'provider must be a name'],
    [{ session: SESSION.id, matching: 'loose' }, 'matching must be one of'],
    [{ session: SESSION.id, fields: 'some' }, 'fields must be one of'],
    [{ session: SESSION.id, overrides: {} }, 'overrides must be a list'],
    [{ session: SESSION.id, overrides: ['x'] }, 'overrides[0] must be an object'],
    [
      {
        session: SESSION.id,
        overrides: [{ interaction: 'GET /a', path: '$.a', match: 'type', extra: 1 }],
      },
      'Unsupported field overrides[0].extra',
    ],
    [
      { session: SESSION.id, overrides: [{ interaction: 'G', path: '$.a', match: 'type' }] },
      'overrides[0].interaction',
    ],
    [
      { session: SESSION.id, overrides: [{ interaction: 'GET /a', path: '', match: 'type' }] },
      'overrides[0].path',
    ],
    [
      { session: SESSION.id, overrides: [{ interaction: 'GET /a', path: '$.a', match: 'fancy' }] },
      'overrides[0].match',
    ],
    [
      {
        session: SESSION.id,
        overrides: [{ interaction: 'GET /a', path: '$.a', match: 'regex', regex: 7 }],
      },
      'overrides[0].regex',
    ],
    [{ session: SESSION.id, leave_out: 'GET /a returns 200' }, 'leave_out must be a list'],
    [{ session: SESSION.id, leave_out: [''] }, 'leave_out must be a list'],
  ])('refuses a generation body %#', (body, word) => {
    const picked = pickGenerateBody(body);
    expect(picked.ok ? '' : picked.error).toContain(word);
  });

  it('checks the capture URL body', () => {
    const body = {
      project: 'billing-api',
      version: '2.7.0',
      consumer: 'Orders UI',
      consumer_version: '3.4.0',
    };
    const ok = pickLinkBody(body);
    expect(ok.ok && ok.value).toEqual(body);
    for (const [raw, word] of [
      [[], 'must be a JSON object'],
      [{ ...body, expires_in_days: 90 }, 'Unsupported field expires_in_days'],
      [{ ...body, consumer: '' }, 'consumer must be text'],
      [{ ...body, version: 7 }, 'version must be text'],
    ] as const) {
      const picked = pickLinkBody(raw);
      expect(picked.ok ? '' : picked.error).toContain(word);
    }
  });

  it('refuses an override before anything is sent', () => {
    const existing = [{ interaction: 'POST /invoices', path: '$.id', match: 'uuid' as const }];
    expect(
      overrideProblem(
        { interaction: 'POST /invoices', path: '$.amount', match: 'integer' },
        existing,
      ),
    ).toBeNull();
    expect(overrideProblem({ interaction: '', path: '$.a', match: 'type' }, [])).toBe(
      'Choose the operation.',
    );
    expect(overrideProblem({ interaction: 'GET /a', path: ' ', match: 'type' }, [])).toContain(
      'Give the field',
    );
    expect(overrideProblem({ interaction: 'GET /a', path: 'a', match: 'type' }, [])).toContain(
      'starts with $',
    );
    expect(overrideProblem({ interaction: 'GET /a', path: '$.a', match: 'regex' }, [])).toContain(
      'Give the expression',
    );
    expect(
      overrideProblem({ interaction: 'GET /a', path: '$.a', match: 'regex', regex: '(' }, []),
    ).toBe('The expression does not compile.');
    expect(
      overrideProblem({ interaction: 'POST /invoices', path: '$.id', match: 'type' }, existing),
    ).toContain('already has an override');
    const full = Array.from({ length: 200 }, (_, i) => ({
      interaction: 'GET /a',
      path: `$.f${i}`,
      match: 'type' as const,
    }));
    expect(
      overrideProblem({ interaction: 'GET /a', path: '$.new', match: 'type' }, full),
    ).toContain('at most 200');
  });
});

describe('strictness', () => {
  it('names the preset the two axes amount to', () => {
    expect(STRICTNESS_PRESETS.map((id) => PRESETS[id].label)).toEqual([
      'Loose',
      'Balanced',
      'Strict',
    ]);
    expect(presetOf('type', 'all')).toBe('balanced');
    expect(presetOf('spec', 'all')).toBe('strict');
    expect(presetOf('type', 'read')).toBe('loose');
    expect(presetOf('exact', 'all')).toBeNull();
  });
});

describe('reading a generation', () => {
  it('reads the report and survives what it cannot read', () => {
    expect(REPORT).toMatchObject({
      consumer: 'Orders UI',
      consumerVersion: '3.4.0',
      provider: 'Billing Service',
      calls: 23,
      bytes: 2140,
    });
    expect(REPORT.interactions).toHaveLength(4);
    expect(REPORT.specUsage).toEqual({
      operationsUsed: 3,
      operationsTotal: 12,
      fieldsUsed: 9,
      fieldsTotal: 31,
    });
    expect(REPORT.previous).toMatchObject({
      compared: true,
      looser: true,
      unchanged: 2,
      consumerVersion: '3.3.0',
    });
    expect(readGenerateAnswer({ pact: {} })).toBeNull();
    expect(readGenerateAnswer('nope')).toBeNull();
    const bare = readGenerateAnswer({
      pact: 7,
      report: {
        interactions: [null, { description: '' }],
        overrides: [{ not_applied: [{ reason: 'no' }] }],
      },
    })!;
    expect(bare.pact).toBeNull();
    expect(bare.report.interactions).toEqual([]);
    expect(bare.report.overrides[0]).toMatchObject({ appliedTo: [], notApplied: ['no'] });
    expect(bare.report).toMatchObject({
      specUsage: null,
      specCheck: null,
      previous: null,
      publishProblem: null,
      calls: 0,
    });
  });
});

describe('the captured-calls rows', () => {
  const rows = capturedRows(REPORT);

  it('lists what is in the pact, then what it cannot use, each with a reason', () => {
    expect(
      rows.map((row) => [row.method, row.path, row.status, row.included, row.canToggle, row.calls]),
    ).toEqual([
      ['GET', '/invoices/{id}', 200, true, true, 9],
      ['GET', '/invoices/{id}', 404, true, true, 2],
      ['POST', '/invoices', 201, true, true, 5],
      ['GET', '/customers/{id}', 200, true, true, 4],
      ['GET', '/invoices/42', 503, false, false, 2],
      ['GET', '/health', 200, false, false, 1],
    ]);
    expect(rows.every((row) => row.reason.length > 0)).toBe(true);
    expect(rows[0].reason).toBe(
      '3 paths merged into one interaction · Answered from the spec · 1 field left out',
    );
    expect(rows[1]).toMatchObject({
      stateTag: 'scenario: not-found',
      stateName: null,
      reason: 'State from X-Mock-Scenario',
    });
    expect(rows[3]).toMatchObject({
      stateTag: 'session',
      stateName: 'a resource exists at /customers/{id}',
    });
    expect(rows[4]).toMatchObject({ stateTag: 'chaos', interaction: null });
    expect(new Set(rows.map((row) => row.key)).size).toBe(rows.length);
    expect(capturedCountLine(REPORT, rows)).toBe('23 calls → 6 distinct');
    expect(capturedCountLine({ ...REPORT, calls: 1 }, rows.slice(0, 1))).toBe(
      '1 call → 1 distinct',
    );
  });

  it('keeps an interaction left out by request as a row that can be ticked again', () => {
    const [first, ...rest] = REPORT.interactions;
    const report: GenerateReport = {
      ...REPORT,
      interactions: rest,
      leftOutInteractions: [
        { ...first, reason: 'Left out by request.' },
        {
          ...first,
          description: 'GET /nowhere returns 200',
          calls: 0,
          reason: 'No interaction by this name in the session; ignored.',
        },
      ],
    };
    const out = capturedRows(report).filter((row) => row.interaction && !row.included);
    expect(out).toHaveLength(1);
    expect(out[0]).toMatchObject({
      interaction: first.description,
      canToggle: true,
      reason: 'Left out by request.',
    });
  });

  it('gives a status its tone', () => {
    expect([200, 201, 404, 422, 500, 503].map(statusTone)).toEqual([
      'passed',
      'passed',
      'warn',
      'warn',
      'failed',
      'failed',
    ]);
  });

  it('lists the sensitive values and what stands in for each', () => {
    expect(redactionRows(REPORT)).toEqual([
      { where: 'GET /customers/{id}', field: '$.email', handling: 'Example' },
      { where: 'GET /customers/{id}', field: '$.card.number', handling: 'Removed' },
    ]);
  });
});

describe('the aside', () => {
  it('says how much of the spec the consumer uses', () => {
    expect(usageSummary(REPORT)).toEqual({
      percent: 25,
      label: '3 of 12 operations used',
      line: '3 of 12 operations · 9 of 31 response fields of those operations. The provider can change the rest without breaking Orders UI.',
    });
    expect(usageSummary({ ...REPORT, specUsage: null })).toBeNull();
    expect(
      usageSummary({
        ...REPORT,
        specUsage: { operationsUsed: 2, operationsTotal: 2, fieldsUsed: 0, fieldsTotal: 0 },
      })!.line,
    ).toBe('2 of 2 operations. The provider can change the rest without breaking Orders UI.');
  });

  it('says how the pact stands against the mocked spec', () => {
    expect(mockedSpecLine(REPORT, '2.7.0')).toEqual({
      tone: 'ok',
      text: '2.7.0 — the mocked spec',
    });
    const failing = {
      ...REPORT,
      specCheck: {
        success: false,
        failures: [{ interaction: 'x', message: 'currency is not in the response' }],
        reason: null,
      },
    };
    expect(mockedSpecLine(failing, '2.7.0')).toEqual({
      tone: 'warn',
      text: '2.7.0 — 1 difference from the mocked spec: currency is not in the response',
    });
    const unread = {
      ...REPORT,
      specCheck: null,
      specReason: 'The mocked spec revision could not be rendered.',
    };
    expect(mockedSpecLine(unread, '2.7.0').text).toBe(
      '2.7.0 — not compared: The mocked spec revision could not be rendered.',
    );
  });
});

describe('the review', () => {
  it('puts new and dropped expectations first and counts what is unchanged', () => {
    expect(changeLines(REPORT.previous)).toEqual([
      { kind: 'new', lead: 'New', text: 'GET /invoices/{id} returns 404 given not-found' },
      {
        kind: 'gone',
        lead: 'No longer needed',
        text: '$.phone on GET /customers/{id} returns 200 given a resource exists at /customers/{id}',
      },
      { kind: 'same', lead: '', text: '2 interactions unchanged' },
    ]);
    expect(looserNote(REPORT.previous)).toContain('Looser than before in one place');
  });

  it('says so when there is nothing to compare with, or nothing changed', () => {
    expect(changeLines(null)).toEqual([
      { kind: 'note', lead: 'First pact', text: 'There is no previous pact to compare with.' },
    ]);
    const none = {
      ...REPORT.previous!,
      compared: false,
      reason: 'No previous pact to compare with: no pact between consumer and provider.',
    };
    expect(changeLines(none)[0].text).toContain('No previous pact to compare with');
    expect(changeLines({ ...REPORT.previous!, same: true })).toEqual([
      { kind: 'same', lead: 'Unchanged', text: 'The same pact as 3.3.0 published.' },
    ]);
    expect(looserNote(none)).toBeNull();
    expect(looserNote(null)).toBeNull();
  });

  it('lists fields now expected, removed interactions, and counts the looser places', () => {
    const previous = {
      ...REPORT.previous!,
      added: [],
      removed: ['DELETE /invoices/{id} returns 204'],
      changed: [
        {
          interaction: 'POST /invoices returns 201',
          fieldsAdded: ['$.currency'],
          fieldsRemoved: ['$.memo'],
        },
      ],
      unchanged: 1,
    };
    expect(changeLines(previous).map((line) => `${line.lead}|${line.text}`)).toEqual([
      'No longer expected|DELETE /invoices/{id} returns 204',
      'Now expected|$.currency on POST /invoices returns 201',
      'No longer needed|$.memo on POST /invoices returns 201',
      '|1 interaction unchanged',
    ]);
    expect(looserNote(previous)).toContain('in 2 places');
  });

  it('names the downloaded file after the pair', () => {
    expect(pactFileName('Orders UI', 'Billing Service')).toBe('orders-ui-billing-service.json');
    expect(pactFileName('@acme/web', '§')).toBe('acme-web-pact.json');
  });
});

describe('the status line', () => {
  const base: StatusInput = {
    version: LIVE,
    projectName: 'Billing API',
    phase: 'idle',
    session: null,
    expired: false,
    retentionDays: 7,
    report: null,
    error: null,
  };
  const session = readSessions(fixture.sessions)!.sessions[0];

  it('is quiet when there is nothing to say', () => {
    expect(statusLine(base)).toBeNull();
    expect(statusLine({ ...base, phase: 'recording', session, report: REPORT })).toBeNull();
  });

  it('carries each state of the mockup, one at a time, the most pressing first', () => {
    expect(statusLine({ ...base, version: OFF })).toMatchObject({
      id: 'mock-off',
      text: 'Turn on the hosted mock for Billing API 2.8.0-rc1 to record against it.',
    });
    expect(statusLine({ ...base, phase: 'recording' })).toMatchObject({
      id: 'waiting',
      text: 'Waiting for the first call. Check the URL, the X-Mock-Capture header and the API key.',
    });
    expect(statusLine({ ...base, phase: 'stopped', expired: true })).toMatchObject({
      id: 'expired',
      text: 'This session’s calls are gone (kept 7 days). Record again to capture new ones.',
    });
    expect(statusLine({ ...base, expired: true, retentionDays: 1 })!.text).toContain('kept 1 day)');
    expect(statusLine({ ...base, expired: true, retentionDays: null })!.text).toContain(
      'past their retention',
    );
    const empty = {
      ...REPORT,
      interactions: [],
      emptyReason: 'Nothing here matches the spec, so there is nothing to put in a pact.',
    };
    expect(statusLine({ ...base, phase: 'recording', session, report: empty })).toMatchObject({
      id: 'off-spec',
      text: empty.emptyReason,
    });
    expect(statusLine({ ...base, version: { ...LIVE, mockPrivate: true } })).toMatchObject({
      id: 'private',
    });
    // An error outranks every state; mock off outranks an expired session.
    expect(
      statusLine({ ...base, version: OFF, error: 'Apiome could not be reached.' }),
    ).toMatchObject({ id: 'error', tone: 'danger' });
    expect(statusLine({ ...base, version: OFF, expired: true })!.id).toBe('mock-off');
  });

  it('says what in the address it could not use only while nothing else is pressing', () => {
    const address = 'The address has tenant, which this page does not read.';
    expect(statusLine({ ...base, address })).toEqual({
      id: 'address',
      tone: 'warn',
      text: address,
    });
    expect(statusLine({ ...base, address, version: OFF })!.id).toBe('mock-off');
    expect(statusLine({ ...base, address, phase: 'recording' })!.id).toBe('waiting');
  });

  it('does not blame the spec when the reader left every interaction out', () => {
    const allOut = {
      ...REPORT,
      interactions: [],
      leftOutInteractions: REPORT.interactions,
      emptyReason: 'Every interaction was left out, so there is nothing to put in a pact.',
    };
    expect(statusLine({ ...base, phase: 'stopped', session, report: allOut })).toBeNull();
  });

  it('writes a duration as minutes and seconds', () => {
    expect([0, 999, 134_000, 3_723_000, -5].map(elapsedLabel)).toEqual([
      '00:00',
      '00:00',
      '02:14',
      '62:03',
      '00:00',
    ]);
  });
});

describe('the address', () => {
  it('reads the seven parameters and reports the rest', () => {
    expect(
      readFromMockPrefill({
        project: 'billing-api',
        version: '2.7.0',
        consumer: 'Orders UI',
        consumerVersion: '3.4.0',
      }),
    ).toEqual({
      project: 'billing-api',
      version: '2.7.0',
      consumer: 'Orders UI',
      consumerVersion: '3.4.0',
      source: '',
      provider: '',
      stub: '',
      problems: [],
    });
    expect(readFromMockPrefill({ stub: 'open', provider: 'Billing Service' })).toMatchObject({
      stub: 'open',
      provider: 'Billing Service',
      problems: [],
    });
    expect(readFromMockPrefill({ stub: 'yes' }).problems).toEqual([
      'The stub in the address must be open; it was not used.',
    ]);
    const odd = readFromMockPrefill({
      session: 'x',
      consumer: ['a', 'b'],
      version: 'v'.repeat(201),
      project: undefined,
    });
    expect(odd).toMatchObject({ project: '', version: '', consumer: '' });
    expect(odd.problems).toEqual([
      'The address has session, which this page does not read.',
      'The address gives consumer more than once; none was used.',
      'The version in the address is longer than 200 characters; it was not used.',
    ]);
  });
});

describe('the same, from anywhere', () => {
  const INPUT = {
    project: 'billing-api',
    version: '2.7.0',
    consumer: 'Orders UI',
    consumerVersion: '3.4.0',
    session: SESSION.id,
    provider: ' Billing Service ',
    matching: 'spec' as const,
    overrides: [{ interaction: 'POST /invoices', path: '$.id', match: 'uuid' as const }],
    leaveOut: ['GET /health returns 200'],
    tenant: 'acme',
  };

  it('is apiome pact record, wrapping the tests', () => {
    const action = fromMockCommandAction(INPUT);
    expect(action.verb).toBe('record');
    expect(action.noCommandReason).toBeUndefined();
    const apiome = pactCommandSurfaces(action).find((surface) => surface.id === 'apiome')!;
    expect(apiome.text).toBe(
      [
        'apiome pact record \\',
        '  --mock billing-api/2.7.0 \\',
        "  --consumer 'Orders UI' \\",
        '  --consumer-app-version 3.4.0 \\',
        "  --provider 'Billing Service' \\",
        '  --matching spec \\',
        '  --publish \\',
        '  -- npm test',
      ].join('\n'),
    );
  });

  it('is the GitHub Action record command', () => {
    const action = pactCommandSurfaces(fromMockCommandAction(INPUT)).find((surface) => surface.id === 'github-action')!;
    expect(action.text).toContain('command: record');
    expect(action.text).toContain('mock: billing-api/2.7.0');
    expect(action.text).toContain('pacticipant: Orders UI');
    expect(action.text).toContain('version: "3.4.0"');
    expect(action.text).toContain('run: npm test');
    expect(action.notes).toEqual([]);
    const pactCli = pactCommandSurfaces(fromMockCommandAction(INPUT)).find((surface) => surface.id === 'pact-cli')!;
    expect(pactCli.text).toBeNull();
    expect(pactCli.unavailable).toContain("Pact CLI has no command for apiome pact record");
  });

  it('keeps the REST request, and names what the command does not carry', () => {
    const action = fromMockCommandAction(INPUT);
    expect(action.rest).toEqual({
      method: 'POST',
      path: '/v1/tenants/acme/pact-broker/pacts/generate',
      body: {
        session: SESSION.id,
        provider: 'Billing Service',
        matching: 'spec',
        overrides: [{ interaction: 'POST /invoices', path: '$.id', match: 'uuid' }],
        leave_out: ['GET /health returns 200'],
      },
    });
    expect(unsupportedLines(action)).toEqual([
      expect.stringMatching(/^Per-field overrides \(1\) is not carried by the command \(REST carries it\)/),
      expect.stringMatching(/^Interactions left out \(1\) is not carried by the command \(REST carries it\)/),
    ]);
  });

  it('shows placeholders before anything is chosen', () => {
    const action = fromMockCommandAction({
      project: '',
      version: '',
      consumer: '',
      consumerVersion: '',
      session: null,
      provider: '',
      matching: 'type',
      overrides: [],
      leaveOut: [],
    });
    const surfaces = pactCommandSurfaces(action);
    const apiome = surfaces.find((surface) => surface.id === 'apiome')!.text!;
    expect(apiome).toContain("--mock '<project>/<version>'");
    expect(apiome).toContain("--consumer '<consumer>'");
    expect(apiome).not.toContain('--consumer-app-version');
    expect(apiome).not.toContain('--provider');
    expect(action.unsupported).toBeUndefined();
    const rest = surfaces.find((surface) => surface.id === 'rest')!;
    expect(rest.text).toContain('/v1/tenants/{tenant}/pact-broker/pacts/generate');
    expect(rest.text).toContain('<capture session id>');
  });
});

describe('the ways here', () => {
  it('is the first start card of the landing page and the default first-pact path', () => {
    expect(WAYS_IN[0].ways[0]).toMatchObject({ id: 'pact-from-mock', route: FROM_MOCK_ROUTE });
    expect(FIRST_PACT_CARDS.mock.route).toBe(FROM_MOCK_ROUTE);
  });
});


describe('field usage (PFX-9.8)', () => {
  const session = (operations: number) => ({ fieldUsage: { operations, reports: operations * 2 } });
  const report = (available: boolean) => ({
    fieldUsage: { available, operations: available ? 1 : 0, reports: 0, unmatched: [] },
  });

  it('is available for a recorded session only once it has a report', () => {
    expect(fieldUsageProblem('record', session(0), null)).toBe(FIELD_USAGE_MISSING);
    expect(fieldUsageProblem('record', null, null)).toBe(FIELD_USAGE_MISSING);
    expect(fieldUsageProblem('record', session(2), null)).toBeNull();
  });

  it('is available for past traffic when the last report says a session in range has one', () => {
    expect(fieldUsageProblem('traffic', null, report(false))).toBe(FIELD_USAGE_MISSING);
    expect(fieldUsageProblem('traffic', null, report(true))).toBeNull();
  });

  it('is never available for operations × scenarios or standing CI recording, and says why', () => {
    expect(fieldUsageProblem('scenarios', session(3), report(true))).toBe(FIELD_USAGE_NO_CONSUMER);
    expect(fieldUsageProblem('ci', session(3), report(true))).toBe(FIELD_USAGE_MISSING);
  });

  it('reads a session’s field usage, and none when REST has not sent it', () => {
    const [withUsage, without] = readSessionList({
      sessions: [
        { id: 'a', call_count: 1, field_usage: { operations: 2, reports: 5 } },
        { id: 'b', call_count: 1 },
      ],
    })!.sessions;
    expect(withUsage.fieldUsage).toEqual({ operations: 2, reports: 5 });
    expect(without.fieldUsage).toEqual({ operations: 0, reports: 0 });
  });

  it('reads the report’s fields mode, field usage and each interaction’s protocol', () => {
    const answer = readGenerateAnswer({
      pact: null,
      report: {
        fields: 'read',
        field_usage: { available: true, operations: 1, reports: 3, unmatched: ['GET /gone'] },
        interactions: [
          { description: 'grpc /a.B/C returns OK', operation: 'grpc /a.B/C', protocol: 'grpc', fields: 'read' },
          { description: 'GET /x returns 200', operation: 'GET /x' },
        ],
      },
    })!;
    expect(answer.report.fields).toBe('read');
    expect(answer.report.fieldUsage).toEqual({ available: true, operations: 1, reports: 3, unmatched: ['GET /gone'] });
    expect(answer.report.interactions.map((row) => [row.protocol, row.fields])).toEqual([
      ['grpc', 'read'],
      ['http', 'all'],
    ]);
  });

  it('puts --fields read on the record command and fields on the REST body only when read', () => {
    const base = {
      project: 'billing-api',
      version: '2.7.0',
      consumer: 'Orders UI',
      consumerVersion: '3.4.0',
      session: 's1',
      provider: '',
      matching: 'type' as const,
      overrides: [],
      leaveOut: [],
    };
    const read = fromMockCommandAction({ ...base, fields: 'read' });
    expect(read.options.find((option) => option.flag === '--fields')?.value).toBe('read');
    expect((read.rest?.body as Record<string, unknown>).fields).toBe('read');
    const all = fromMockCommandAction(base);
    expect(all.options.some((option) => option.flag === '--fields')).toBe(false);
    expect((all.rest?.body as Record<string, unknown>).fields).toBeUndefined();
    const apiome = pactCommandSurfaces(read).find((surface) => surface.id === 'apiome')!;
    expect(apiome.text).toContain('--fields read');
    const action = pactCommandSurfaces(read).find((surface) => surface.id === 'github-action')!;
    expect(action.text).toContain('fields: read');
  });
});
