/**
 * The model of **Keep it current from CI** — PFX-9.6 (#7324): `lib/pact-recording.ts`, plus the
 * fourth source card, `?source=` and the status line in the page's other models.
 */

import {
  CI_SOURCE_ROUTE,
  IF_LOOSER,
  IF_LOOSER_LABEL,
  NO_SETTING_COMMAND,
  PUBLISH_WHEN,
  PUBLISH_WHEN_LABEL,
  ciCommandAction,
  droppedLines,
  heldPrevious,
  heldStatus,
  heldSummary,
  lastRunLine,
  pipelineLine,
  readHeldDetail,
  readHeldList,
  readRecordingSetting,
  type HeldPact,
  type LastRun,
} from '@lib/pact-recording';
import { changeLines, looserNote, readFromMockPrefill, statusLine } from '@lib/pact-from-mock';
import { FROM_MOCK_SOURCES, SOURCE_CHOICES, isFromMockSource } from '@lib/pact-from-mock-sources';
import { pactCommandSurfaces } from '@lib/pact-commands';

const HELD_ROW = {
  id: '33333333-3333-4333-8333-333333333333',
  project: 'billing-api',
  version: '2.7.0',
  consumer: 'Orders UI',
  provider: 'Billing API',
  consumer_version: '3.4.1',
  branch: 'main',
  tags: ['ci'],
  build_url: null,
  sha: 'a'.repeat(64),
  interaction_count: 3,
  changes: {
    added: [],
    removed: ['GET /invoices/{id} returns 404'],
    changed: [
      {
        interaction: 'GET /customers/{id} returns 200',
        fields_added: [],
        fields_removed: ['$.phone', '$.fax'],
      },
    ],
    unchanged: 1,
    looser: true,
  },
  previous_consumer_version: '3.4.0',
  status: 'held',
  held_by_label: 'orders-ui-ci',
  held_at: '2026-11-28T12:00:00Z',
  decided_by_label: null,
  decided_at: null,
  decision_note: null,
};

function held(): HeldPact {
  return readHeldList({ held: [HELD_ROW], held_count: 1 })!.held[0];
}

function run(overrides: Partial<LastRun> = {}): LastRun {
  return {
    outcome: 'published',
    reason: 'Published.',
    consumerVersion: '3.4.0+a1c9e02',
    branch: 'main',
    interactions: 6,
    change: 'unchanged',
    testsPassed: true,
    heldId: null,
    at: null,
    ...overrides,
  };
}

describe('the choices', () => {
  it('words both selects as the mockup does', () => {
    expect(PUBLISH_WHEN.map((value) => PUBLISH_WHEN_LABEL[value])).toEqual(['The tests pass', 'Always']);
    expect(IF_LOOSER.map((value) => IF_LOOSER_LABEL[value])).toEqual([
      'Publish and tell me',
      'Hold for review',
    ]);
  });

  it('adds the fourth source card with its tag', () => {
    expect(FROM_MOCK_SOURCES).toEqual(['record', 'traffic', 'scenarios', 'ci']);
    expect(SOURCE_CHOICES.ci).toEqual({
      title: 'Keep it current from CI',
      description: 'Every CI run against the mock publishes that build’s pact.',
      badge: 'Set once',
    });
    expect(isFromMockSource('ci')).toBe(true);
    expect(isFromMockSource('cron')).toBe(false);
  });
});

describe('reading REST', () => {
  it('reads a setting with its last run', () => {
    const setting = readRecordingSetting({
      publish_when: 'always',
      if_looser: 'hold',
      saved: true,
      updated_by_label: 'ada@example.com',
      can_edit: true,
      last_run: {
        outcome: 'held',
        reason: 'Held for review.',
        consumer_version: '3.4.1',
        branch: 'main',
        interactions: 3,
        change: 'looser',
        tests_passed: true,
        held_id: HELD_ROW.id,
      },
      last_run_at: '2026-11-28T12:00:00Z',
    });
    expect(setting).toMatchObject({
      publishWhen: 'always',
      ifLooser: 'hold',
      saved: true,
      canEdit: true,
      lastRun: { outcome: 'held', heldId: HELD_ROW.id, interactions: 3, at: '2026-11-28T12:00:00Z' },
    });
  });

  it('reads the defaults with no run, and refuses an unknown value', () => {
    expect(
      readRecordingSetting({ publish_when: 'tests-pass', if_looser: 'publish-notify', saved: false }),
    ).toMatchObject({ saved: false, canEdit: false, lastRun: null });
    expect(readRecordingSetting({ publish_when: 'sometimes', if_looser: 'hold' })).toBeNull();
    expect(readRecordingSetting(null)).toBeNull();
  });

  it('reads held pacts and drops rows it cannot read', () => {
    const list = readHeldList({ held: [HELD_ROW, { id: 'x' }, { ...HELD_ROW, status: 'lost' }], held_count: 4 });
    expect(list?.heldCount).toBe(4);
    expect(list?.held).toHaveLength(1);
    expect(list?.held[0]).toMatchObject({
      consumerVersion: '3.4.1',
      interactions: 3,
      previousConsumerVersion: '3.4.0',
      changes: { removed: ['GET /invoices/{id} returns 404'], looser: true },
    });
    expect(readHeldList({ held: 'no' })).toBeNull();
  });

  it('reads the detail only with its document', () => {
    expect(readHeldDetail({ ...HELD_ROW, pact: { consumer: { name: 'Orders UI' } } })?.pact).toEqual({
      consumer: { name: 'Orders UI' },
    });
    expect(readHeldDetail(HELD_ROW)).toBeNull();
  });
});

describe('sentences', () => {
  it.each([
    [null, 'No run yet. The first CI run with --publish shows here.'],
    [run(), 'Last run: main · 3.4.0+a1c9e02 · 6 interactions · unchanged.'],
    [run({ change: 'first', branch: null, interactions: 1 }), 'Last run: 3.4.0+a1c9e02 · 1 interaction · first pact.'],
    [run({ outcome: 'held', change: 'looser' }), 'Last run: main · 3.4.0+a1c9e02 · 6 interactions · looser, held for review.'],
    [
      run({ outcome: 'skipped', testsPassed: false }),
      'Last run: main · 3.4.0+a1c9e02 · 6 interactions · not published: the tests failed.',
    ],
  ])('words the last run %#', (value, line) => {
    expect(lastRunLine(value)).toBe(line);
  });

  it('says what a held pact no longer expects', () => {
    expect(heldSummary(held())).toBe('1 interaction and 2 fields no longer expected since 3.4.0.');
    expect(droppedLines(held().changes)).toEqual([
      'No longer needed: GET /invoices/{id} returns 404',
      'No longer expected: $.phone, $.fax on GET /customers/{id} returns 200',
    ]);
  });

  it('reviews a held pact with the generation review’s own lines', () => {
    const previous = heldPrevious(held());
    expect(changeLines(previous).map((line) => line.lead)).toContain('No longer expected');
    expect(looserNote(previous)).toContain('Looser than before in 2 places');
  });

  it('quotes the consumer in the pipeline line only when it must', () => {
    expect(pipelineLine({ project: 'billing-api', version: '2.7.0', consumer: 'Orders UI' })).toBe(
      'apiome pact record --mock billing-api/2.7.0 --consumer "Orders UI" --publish -- npm test',
    );
    expect(pipelineLine({ project: '', version: '', consumer: 'orders-ui' })).toBe(
      'apiome pact record --mock <project>/<version> --consumer orders-ui --publish -- npm test',
    );
    expect(pipelineLine({ project: 'p', version: '1', consumer: 'say "hi" $X' })).toContain(
      '--consumer "say \\"hi\\" \\$X"',
    );
  });
});

describe('the same, from anywhere', () => {
  it('is the settings request, with why there is no command', () => {
    const action = ciCommandAction({
      project: 'billing-api',
      version: '2.7.0',
      consumer: 'Orders UI',
      publishWhen: 'always',
      ifLooser: 'hold',
      tenant: 'acme',
    });
    expect(action.verb).toBeNull();
    expect(action.noCommandReason).toBe(NO_SETTING_COMMAND);
    expect(action.rest).toEqual({
      method: 'PUT',
      path: '/v1/tenants/acme/pact-recording/settings',
      body: {
        project: 'billing-api',
        version: '2.7.0',
        consumer: 'Orders UI',
        publish_when: 'always',
        if_looser: 'hold',
      },
    });
    expect(pactCommandSurfaces(action).map((surface) => surface.id)).toContain('rest');
  });
});

describe('the landing', () => {
  it('names the first held pair and links to the CI source', () => {
    const status = heldStatus(readHeldList({ held: [HELD_ROW], held_count: 2 }));
    expect(status).toEqual({
      label: '2 held for review',
      title: '2 recorded pacts got looser and are held for review.',
      body: 'Orders UI → Billing API (3.4.1) no longer expects something its last pact did. Approve to publish it as recorded, or discard it.',
      href: CI_SOURCE_ROUTE,
    });
    expect(heldStatus({ held: [], heldCount: 0 })).toBeNull();
    expect(heldStatus(null)).toBeNull();
  });
});

describe('the page’s address and status line', () => {
  it('reads ?source= and reports a source it does not know', () => {
    expect(readFromMockPrefill({ source: 'ci' })).toMatchObject({ source: 'ci', problems: [] });
    const bad = readFromMockPrefill({ source: 'cron' });
    expect(bad.source).toBe('');
    expect(bad.problems[0]).toContain('must be one of record, traffic, scenarios, ci');
  });

  it('says the mock is off for CI runs too', () => {
    const version = {
      id: 'v',
      label: '2.7.0',
      mockEnabled: false,
      mockBaseUrl: null,
      mockPrivate: false,
    } as unknown as Parameters<typeof statusLine>[0]['version'];
    const line = statusLine({
      version,
      projectName: 'Billing API',
      phase: 'idle',
      session: null,
      expired: false,
      retentionDays: null,
      report: null,
      error: null,
      address: null,
      source: 'ci',
    });
    expect(line?.id).toBe('mock-off');
  });
});
