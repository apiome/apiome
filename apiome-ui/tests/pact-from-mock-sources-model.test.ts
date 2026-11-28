/**
 * **Generate a pact from a mock — more sources** (PFX-9.5, #7323): the model.
 *
 * * the generate proxy's body takes exactly one of `session`, `traffic`, `scenarios`, and refuses
 *   every malformed source by name;
 * * the traffic and scenarios proxies' queries;
 * * the readers of REST's two answers, the windows, the caller choices, the ticks and their lines;
 * * the report's source and a scenario pair the mock cannot serve, through to the table's rows;
 * * the status line of a source that needs no recording;
 * * **The same, from anywhere** for past traffic and scenarios: the REST request, and why no command.
 */

import fixture from './fixtures/pact-from-mock.json';
import {
  CALLER_NONE,
  capturedCountLine,
  capturedRows,
  pickGenerateBody,
  readGenerateAnswer,
  statusLine,
  type MockVersion,
} from '../lib/pact-from-mock';
import {
  DEFAULT_TRAFFIC_WINDOW,
  NO_SOURCE_COMMAND,
  callerLabel,
  cellOf,
  defaultTicks,
  disabledCount,
  pairKey,
  pickScenariosQuery,
  pickTrafficQuery,
  readScenarioMatrix,
  readTrafficSummary,
  scenarioCountLine,
  sourceCommandAction,
  tickedPairs,
  trafficLine,
  windowSince,
} from '../lib/pact-from-mock-sources';
import { pactCommandSurfaces } from '../lib/pact-commands';

const MOCK = {
  project: 'billing-api',
  version: '2.7.0',
  consumer: 'Orders UI',
  consumer_version: '3.4.0',
};
const KEY = '44444444-4444-4444-8444-444444444444';
const PAIR = { operation: 'GET /invoices/{id}', scenario: 'not-found' };

describe('the generate body', () => {
  it('takes past traffic', () => {
    const picked = pickGenerateBody({
      traffic: { ...MOCK, since: '2026-11-27T09:00:00Z', caller: KEY },
      matching: 'spec',
    });
    expect(picked).toEqual({
      ok: true,
      value: {
        traffic: { ...MOCK, since: '2026-11-27T09:00:00Z', caller: KEY },
        matching: 'spec',
        fields: 'all',
        overrides: [],
        leave_out: [],
      },
    });
    expect(pickGenerateBody({ traffic: { ...MOCK, caller: CALLER_NONE } }).ok).toBe(true);
  });

  it('takes operations × scenarios', () => {
    const picked = pickGenerateBody({ scenarios: { ...MOCK, pairs: [PAIR] } });
    expect(picked.ok && picked.value.scenarios).toEqual({ ...MOCK, pairs: [PAIR] });
  });

  it.each([
    [{}, 'exactly one of session, traffic or scenarios'],
    [
      { session: '8c7b2f4e-1d2a-4c3b-9e8f-0a1b2c3d4e5f', traffic: MOCK },
      'exactly one of session, traffic or scenarios',
    ],
    [{ traffic: 'x' }, 'traffic must be an object'],
    [{ traffic: { ...MOCK, environment: 'production' } }, 'Unsupported field traffic.environment'],
    [{ traffic: { ...MOCK, project: '' } }, 'traffic.project must be a name'],
    [{ traffic: { ...MOCK, consumer: ' Orders UI' } }, 'traffic.consumer:'],
    [{ traffic: { ...MOCK, consumer_version: '' } }, 'traffic.consumer_version:'],
    [{ traffic: { ...MOCK, since: '2026-11-27T09:00:00' } }, 'with a time zone'],
    [{ traffic: { ...MOCK, since: 'yesterday' } }, 'traffic.since must be an ISO-8601 instant'],
    [
      { traffic: { ...MOCK, since: '2026-11-28T00:00:00Z', until: '2026-11-27T00:00:00Z' } },
      'traffic.since must be before traffic.until',
    ],
    [{ traffic: { ...MOCK, caller: 'orders-ui-ci' } }, 'traffic.caller must be an API key id'],
    [{ scenarios: { ...MOCK, pairs: [] } }, 'scenarios.pairs must list 1 to 500 pairs'],
    [
      { scenarios: { ...MOCK, pairs: Array.from({ length: 501 }, () => PAIR) } },
      'scenarios.pairs must list 1 to 500',
    ],
    [{ scenarios: { ...MOCK, pairs: ['x'] } }, 'scenarios.pairs[0] must be an object'],
    [
      { scenarios: { ...MOCK, pairs: [{ ...PAIR, extra: 1 }] } },
      'Unsupported field scenarios.pairs[0].extra',
    ],
    [{ scenarios: { ...MOCK, pairs: [{ ...PAIR, operation: 'G' }] } }, '.operation must be'],
    [{ scenarios: { ...MOCK, pairs: [{ ...PAIR, scenario: '' }] } }, '.scenario must be'],
    [{ scenarios: { ...MOCK, pairs: [PAIR], since: 'x' } }, 'Unsupported field scenarios.since'],
  ])('refuses %j by name', (body, sentence) => {
    const picked = pickGenerateBody(body);
    expect(picked.ok).toBe(false);
    expect(!picked.ok && picked.error).toContain(sentence);
  });
});

describe('the proxies’ queries', () => {
  it('passes a checked traffic query on, and refuses the rest by name', () => {
    const picked = pickTrafficQuery(
      new URLSearchParams({ ...MOCK, since: '2026-11-27T09:00:00.000Z', caller: KEY }),
    );
    expect(picked.ok).toBe(false); // consumer_version is not a traffic read's parameter
    const ok = pickTrafficQuery(
      new URLSearchParams({
        project: 'p',
        version: 'v',
        consumer: 'c',
        since: '2026-11-27T09:00:00.000Z',
        caller: CALLER_NONE,
      }),
    );
    expect(ok.ok && ok.value.toString()).toBe(
      'project=p&version=v&consumer=c&since=2026-11-27T09%3A00%3A00.000Z&caller=none',
    );
    for (const [query, word] of [
      ['project=p&version=v', 'consumer parameter is required'],
      ['project=p&version=v&consumer=c&since=today', 'since parameter must be'],
      ['project=p&version=v&consumer=c&caller=ci', 'caller parameter must be'],
      ['project=p&version=v&consumer=c&consumer=d', 'more than once'],
      ['project=&version=v&consumer=c', 'empty or too long'],
    ] as const) {
      const refused = pickTrafficQuery(new URLSearchParams(query));
      expect(!refused.ok && refused.error).toContain(word);
    }
  });

  it('takes exactly a project and a version for the scenarios', () => {
    expect(pickScenariosQuery(new URLSearchParams('project=p&version=v')).ok).toBe(true);
    const refused = pickScenariosQuery(new URLSearchParams('project=p&version=v&consumer=c'));
    expect(!refused.ok && refused.error).toContain('Unsupported parameter consumer');
    const missing = pickScenariosQuery(new URLSearchParams('project=p'));
    expect(!missing.ok && missing.error).toContain('version parameter is required');
  });
});

describe('past traffic', () => {
  it('starts each window from the clock it is given', () => {
    const now = Date.parse('2026-11-28T12:00:00Z');
    expect(DEFAULT_TRAFFIC_WINDOW).toBe('24h');
    expect(windowSince('1h', now)).toBe('2026-11-28T11:00:00.000Z');
    expect(windowSince('24h', now)).toBe('2026-11-27T12:00:00.000Z');
    expect(windowSince('7d', now)).toBe('2026-11-21T12:00:00.000Z');
    expect(windowSince('all', now)).toBeUndefined();
  });

  it('reads the summary and words the callers and the line', () => {
    const summary = readTrafficSummary(fixture.traffic)!;
    expect(summary).toEqual({
      calls: 1840,
      sessions: 3,
      callers: [
        { id: KEY, name: 'orders-ui-ci', calls: 1796 },
        { id: CALLER_NONE, name: null, calls: 44 },
      ],
      maxCalls: 5000,
      retentionDays: 7,
    });
    expect(summary.callers.map(callerLabel)).toEqual([
      'API key · orders-ui-ci (1,796 calls)',
      'No API key (44 calls)',
    ]);
    expect(callerLabel({ id: KEY, name: null, calls: 1 })).toBe('API key · a deleted key (1 call)');
    expect(trafficLine(summary)).toBe(
      '1,840 calls in range · 3 consumer versions · kept for 7 days',
    );
    expect(trafficLine({ ...summary, calls: 7200 })).toContain('the newest 5,000 are used');
    expect(readTrafficSummary({ callers: [] })).toBeNull();
  });
});

describe('operations × scenarios', () => {
  const matrix = readScenarioMatrix(fixture.scenarioMatrix)!;

  it('reads the matrix: scenarios, operations and a cell for every pair', () => {
    expect(matrix.defaultScenario).toBe('happy-path');
    expect(matrix.scenarios.map((row) => row.name)).toEqual([
      'happy-path',
      'server-error',
      'not-found',
      'slow',
      'validation-error',
      'rate-limited',
    ]);
    expect(matrix.operations).toHaveLength(8);
    expect(matrix.cells.size).toBe(48);
    expect(cellOf(matrix, 'GET /invoices/{id}', 'not-found')).toMatchObject({
      servable: true,
      status: 404,
    });
    expect(cellOf(matrix, 'GET /invoices', 'rate-limited').reason).toContain('by rules');
    expect(cellOf(matrix, 'GET /nowhere', 'x')).toMatchObject({
      servable: false,
      reason: 'Apiome did not say whether the mock serves this pair.',
    });
    expect(readScenarioMatrix({ operations: [] })).toBeNull();
  });

  it('opens with every servable default answer ticked, and sends ticks in matrix order', () => {
    const ticks = defaultTicks(matrix);
    expect(ticks.has(pairKey('GET /invoices', 'happy-path'))).toBe(true);
    expect(ticks.has(pairKey('GET /reports/{name}', 'happy-path'))).toBe(false); // text/plain
    const more = new Set([
      ...ticks,
      pairKey('POST /invoices', 'validation-error'),
      pairKey('GET /invoices', 'not-found'), // not servable: never sent
    ]);
    const pairs = tickedPairs(matrix, more);
    expect(pairs).toContainEqual({ operation: 'POST /invoices', scenario: 'validation-error' });
    expect(pairs).not.toContainEqual({ operation: 'GET /invoices', scenario: 'not-found' });
    expect(pairs[0]).toEqual({ operation: 'GET /invoices', scenario: 'happy-path' });
  });

  it('words the line under the matrix', () => {
    expect(disabledCount(matrix)).toBe(39);
    expect(scenarioCountLine(4, 0)).toBe(
      '4 interactions. Each scenario becomes the interaction’s provider state.',
    );
    expect(scenarioCountLine(1, 1)).toContain('1 interaction.');
    expect(scenarioCountLine(1, 1)).toContain('1 pair the mock cannot serve is marked —');
    expect(scenarioCountLine(2, 39)).toContain('39 pairs the mock cannot serve are marked');
  });
});

describe('the report of another source', () => {
  it('reads the source and lists a pair the mock cannot serve with its scenario', () => {
    const answer = readGenerateAnswer({
      ...fixture.generatedScenarios,
      report: {
        ...fixture.generatedScenarios.report,
        excluded: [
          {
            call_id: null,
            method: 'GET',
            path: '/invoices',
            status: null,
            origin: 'scenario',
            scenario: 'not-found',
            reason: 'The spec declares no 404 response for GET /invoices. Left out.',
          },
        ],
      },
    })!;
    expect(answer.report.source).toEqual({ kind: 'scenarios', truncated: false, reason: null });
    const rows = capturedRows(answer.report);
    expect(rows.map((row) => row.stateTag)).toEqual([
      'scenario: happy-path',
      'scenario: validation-error',
      'scenario: happy-path',
      'scenario: not-found',
      'scenario: not-found',
    ]);
    expect(rows.at(-1)).toMatchObject({ status: 0, canToggle: false, included: false });
    expect(capturedCountLine(answer.report, rows)).toBe('4 pairs → 5 distinct');
  });

  it('reads a truncated traffic source and defaults an unknown one to a session', () => {
    const traffic = readGenerateAnswer({
      pact: null,
      report: { source: { kind: 'traffic', truncated: true, reason: 'newest 5,000' } },
    })!;
    expect(traffic.report.source).toEqual({
      kind: 'traffic',
      truncated: true,
      reason: 'newest 5,000',
    });
    expect(readGenerateAnswer({ pact: null, report: {} })!.report.source.kind).toBe('session');
  });
});

describe('the status line', () => {
  const off = { ...fixture.versions[0], mockEnabled: false } as unknown as MockVersion;
  const base = {
    version: off,
    projectName: 'Billing API',
    phase: 'idle' as const,
    session: null,
    expired: false,
    retentionDays: 7,
    report: null,
    error: null,
  };

  it('asks for the mock only when recording', () => {
    expect(statusLine(base)?.id).toBe('mock-off');
    expect(statusLine({ ...base, source: 'record' })?.id).toBe('mock-off');
    expect(statusLine({ ...base, source: 'traffic' })).toBeNull();
    expect(statusLine({ ...base, source: 'scenarios' })).toBeNull();
  });
});

describe('the same, from anywhere', () => {
  const common = {
    project: 'billing-api',
    version: '2.7.0',
    consumer: 'Orders UI',
    consumerVersion: '3.4.0',
    provider: '',
    matching: 'type' as const,
    overrides: [],
    leaveOut: [],
  };

  it('is the REST request for past traffic, and says why there is no command', () => {
    const action = sourceCommandAction({
      ...common,
      source: 'traffic',
      since: '2026-11-27T12:00:00.000Z',
      caller: KEY,
      tenant: 'acme',
    });
    expect(action.verb).toBeNull();
    expect(action.noCommandReason).toBe(NO_SOURCE_COMMAND.traffic);
    expect(action.rest.path).toBe('/v1/tenants/acme/pact-broker/pacts/generate');
    expect(action.rest.body).toEqual({
      traffic: { ...MOCK, since: '2026-11-27T12:00:00.000Z', caller: KEY },
      matching: 'type',
    });
    const surfaces = pactCommandSurfaces(action);
    expect(
      surfaces.filter((surface) => surface.text !== null).map((surface) => surface.id),
    ).toEqual(['rest']);
    expect(surfaces.find((surface) => surface.id === 'apiome')?.unavailable).toContain(
      'past traffic is the REST request for now',
    );
  });

  it('is the REST request for scenarios, with the ticked pairs and the review’s choices', () => {
    const action = sourceCommandAction({
      ...common,
      source: 'scenarios',
      provider: ' Billing Service ',
      pairs: [PAIR],
      leaveOut: ['GET /invoices/{id} returns 404 given not-found'],
    });
    expect(action.noCommandReason).toBe(NO_SOURCE_COMMAND.scenarios);
    expect(action.rest.body).toEqual({
      scenarios: { ...MOCK, pairs: [PAIR] },
      provider: 'Billing Service',
      matching: 'type',
      leave_out: ['GET /invoices/{id} returns 404 given not-found'],
    });
    const blank = sourceCommandAction({
      ...common,
      source: 'scenarios',
      project: '',
      consumer: '',
    });
    expect(blank.rest.body).toMatchObject({
      scenarios: { project: '<project>', consumer: '<consumer>', pairs: [] },
    });
  });
});
