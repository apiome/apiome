/**
 * Live runs of a contract — the model (SCT-8.4, #7421).
 *
 * The targets **Run live…** offers and why one cannot be picked, the BFF's `live` body, and how a
 * live run and its cases read on the pages — over the answers REST recorded for a live run
 * (`tests/fixtures/contracts-runs-answers.json`, written by apiome-rest's
 * `tests/test_contract_runs_ui_answers_db.py`).
 */

import recordedAnswers from './fixtures/contracts-runs-answers.json';
import { runVerdict, type RunRow } from '../lib/contracts-detail';
import { pickRunBody } from '../lib/contracts-list';
import {
  couldNotConnect,
  liveCommand,
  liveTargetBlocker,
  liveTargetLabel,
  liveTargetText,
  mutatingBlocker,
  pickLive,
  readCaseLive,
  readLiveTargets,
  readRunLive,
  runLiveMark,
} from '../lib/contracts-live';
import { historyVerdict, readRunDetail, runBanner, runCommandSurfaces, runStamps, type RunFull } from '../lib/contracts-runs';

const recorded = recordedAnswers as unknown as Record<string, { status: number; body: Record<string, unknown> }>;
const live = readRunDetail(recorded['run-live'].body)!;
const down = readRunDetail(recorded['run-live-down'].body)!;
const plain = readRunDetail(recorded['run-failed'].body)!;

const TARGETS = {
  targets: [
    { slug: 'prod', name: 'Production', base_url: 'https://api.acme.dev', environment: 'production', protocol: 'http', enabled: true, policy: { allow_mutating_methods: true } },
    { slug: 'rpc', name: 'Orders RPC', base_url: 'https://rpc.acme.dev', environment: 'staging', protocol: 'grpc', enabled: true, policy: {} },
    { slug: 'old', name: 'Old staging', base_url: 'https://old.acme.dev', environment: 'staging', protocol: 'http', enabled: false, policy: {} },
    { slug: 'staging', name: 'Staging', base_url: 'https://staging.acme.dev', environment: 'staging', protocol: 'http', enabled: true, policy: { allow_mutating_methods: true } },
    { slug: 'mock', name: 'Hosted mock', base_url: 'https://mock.acme.dev/pets', environment: 'mock', protocol: 'http', enabled: true, policy: { allow_mutating_methods: false } },
    { name: 'No handle' },
  ],
};

describe('the targets of Run live…', () => {
  const targets = readLiveTargets(TARGETS);

  it('lists the usable ones first, by name, and leaves out a row without a handle', () => {
    expect(targets.map((target) => target.slug)).toEqual(['mock', 'prod', 'staging', 'old', 'rpc']);
    expect(readLiveTargets(null)).toEqual([]);
    expect(readLiveTargets({ targets: 'none' })).toEqual([]);
  });

  it('says why a target cannot be chosen', () => {
    const by = Object.fromEntries(targets.map((target) => [target.slug, target]));
    expect(liveTargetBlocker(by.staging)).toBeNull();
    expect(liveTargetBlocker(by.old)).toBe('This target is turned off.');
    expect(liveTargetBlocker(by.rpc)).toBe('Live runs send HTTP and GraphQL cases; this target speaks grpc.');
    expect(liveTargetLabel(by.staging)).toBe('Staging — https://staging.acme.dev');
    expect(liveTargetLabel(by.prod)).toBe('Production (production) — https://api.acme.dev');
    expect(liveTargetLabel(by.mock)).toBe('Hosted mock (mock) — https://mock.acme.dev/pets');
    expect(liveTargetLabel(by.old)).toBe('Old staging — https://old.acme.dev — turned off');
    expect(liveTargetLabel(by.rpc)).toBe('Orders RPC — https://rpc.acme.dev — grpc');
  });

  it('never lets requests that change data go to production, or past the target’s policy', () => {
    const by = Object.fromEntries(targets.map((target) => [target.slug, target]));
    expect(mutatingBlocker(null)).toBe('Choose a target first.');
    expect(mutatingBlocker(by.staging)).toBeNull();
    expect(mutatingBlocker(by.prod)).toBe('Requests that change data are never sent to a production target.');
    expect(mutatingBlocker(by.mock)).toBe('This target’s policy does not allow requests that change data.');
  });

  it('writes the command that does the same', () => {
    expect(liveCommand('pets', '', false)).toBe('apiome contract test --contract pets --live <target>');
    expect(liveCommand('pets', 'staging', true)).toBe('apiome contract test --contract pets --live staging --allow-mutating');
  });
});

describe('the live field of a run body', () => {
  it('takes a target and the opt-in', () => {
    expect(pickLive({ target: ' staging ' })).toEqual({ ok: true, value: { target: 'staging', allow_mutating: false } });
    expect(pickRunBody({ live: { target: 'staging', allow_mutating: true } })).toEqual({
      ok: true,
      value: { live: { target: 'staging', allow_mutating: true } },
    });
    expect(pickRunBody({ version: '1.0.0' })).toEqual({ ok: true, value: { version: '1.0.0' } });
  });

  it.each([
    ['staging', 'live must be an object naming a target.'],
    [{}, 'live.target must name a verification target (at most 200 characters).'],
    [{ target: ' ' }, 'live.target must name a verification target (at most 200 characters).'],
    [{ target: 'x'.repeat(201) }, 'live.target must name a verification target (at most 200 characters).'],
    [{ target: 'staging', allow_mutating: 'yes' }, 'live.allow_mutating must be true or false.'],
    [{ target: 'staging', url: 'https://evil.example' }, 'url is not a field of live.'],
  ])('refuses %j', (raw, error) => {
    expect(pickRunBody({ live: raw })).toEqual({ ok: false, error });
  });
});

describe('a live run, as REST answers it', () => {
  it('names its target', () => {
    const read = readRunLive(live.run.live)!;
    expect(read).toEqual({
      target: { slug: 'staging', name: 'Staging', environment: 'staging', protocol: 'http', baseUrl: 'https://staging.acme.dev' },
      allowMutating: false,
      outcome: null,
    });
    expect(liveTargetText(read)).toBe('Staging');
    expect(liveTargetText({ ...read, target: { ...read.target, name: 'EU cluster' } })).toBe('EU cluster (staging)');
    expect(runLiveMark(live.run)).toBe('Live · Staging');
    expect(runLiveMark(plain.run)).toBeNull();
    expect(readRunLive(null)).toBeNull();
    expect(readRunLive({ allow_mutating: true })).toBeNull();
  });

  it('puts the target first on the facts line and in the command to run again', () => {
    expect(runStamps(live.run)[0]).toEqual({ id: 'live', label: 'Live against', value: 'Staging' });
    expect(runStamps({ ...live.run, live: { ...(live.run.live as object), allow_mutating: true } } as RunFull)[0].value).toBe(
      'Staging · requests that change data allowed',
    );
    expect(runStamps(plain.run).map((stamp) => stamp.id)).not.toContain('live');
    expect(runCommandSurfaces('mobile-checkout', 4, '1.0.0', 'staging')[0].text).toContain(
      'apiome contract test --contract mobile-checkout --version 1.0.0 --live staging',
    );
    expect(runCommandSurfaces('mobile-checkout', 2, '2.0.0')[0].text).not.toContain('--live');
  });

  it('says what the target answered, and that the contract’s status is untouched', () => {
    const banner = runBanner(live.run, live.report);
    expect(banner.tone).toBe('danger');
    expect(banner.title).toBe('Failed — for 1 of 4 cases, what Staging answers does not fit 1.0.0 or the stored response.');
    expect(banner.body).toContain('A live run does not change the contract’s status.');
    const passed = { ...live.run, verdict: 'passed' as const, counts: { passed: 4, failed: 0, unchecked: 0 } };
    expect(runBanner(passed, live.report)).toEqual({
      tone: 'ok',
      title: 'Passed — what Staging answers fits 1.0.0 and the stored responses.',
      body: 'A live run does not change the contract’s status.',
    });
    const unsent = { ...live.run, verdict: 'passed' as const, counts: { passed: 3, failed: 0, unchecked: 1 } };
    expect(runBanner(unsent, live.report).title).toBe('1 of 4 cases were not sent to Staging, or not answered.');
    expect(runBanner({ ...live.run, state: 'running', cases_done: 1 }, null).title).toBe('Sending 1 of 4 cases to Staging…');
  });

  it('reads each case: both responses of an answered one, the reason of an unsent one', () => {
    expect(live.live.map((item) => item?.outcome)).toEqual(['answered', 'answered', 'answered', 'not-sent']);
    const [read, , , wallet] = live.live;
    expect(read).toMatchObject({ sent: true, label: 'Answered', durationMs: 12, reason: null, omitted: null });
    expect(read!.response).toEqual({ status: '200', body: '{\n  "id": 1,\n  "name": "Rex"\n}', note: null });
    expect(read!.stored).toEqual({ status: '200', body: '{\n  "id": 1\n}', note: null });
    expect(wallet).toMatchObject({ sent: false, label: 'Not sent', reason: 'Not sent: no path template fits /wallet/top-ups', response: null });
    expect(plain.live.every((item) => item === null)).toBe(true);
  });

  it('reads a body that was left out, one that is not text, and an answer that could not be kept', () => {
    const entry = (live: Record<string, unknown>) => readCaseLive({ live: { sent: true, outcome: 'answered', ...live } })!;
    expect(entry({ response: { status: 200, body: { omitted: true, bytes: 300000 } } }).response).toEqual({
      status: '200',
      body: null,
      note: 'The body (293.0 KiB) is too large to keep with the run.',
    });
    expect(entry({ response: { status: 200, body: { base64: 'AAEC' } } }).response?.note).toBe('The body is not text.');
    expect(entry({ response: { status: 204 } }).response).toEqual({ status: '204', body: null, note: null });
    expect(entry({ response: { status: 200, body: { text: 'ok' } }, storedResponse: null }).stored).toBeNull();
    expect(entry({ responseOmitted: 'It looks like a credential.' }).omitted).toBe('It looks like a credential.');
    expect(readCaseLive({ live: { sent: false, outcome: 'mutating-refused', reason: 'Refused.' } })).toMatchObject({
      label: 'Refused: changes data',
      reason: 'Refused.',
    });
    expect(readCaseLive({ live: { sent: true, outcome: 'something-new' } })!.label).toBe('something-new');
    expect(readCaseLive({ verdict: 'passed' })).toBeNull();
  });
});

describe('a target that never answered', () => {
  it('reads Could not connect — never Failed, and not Could not run', () => {
    expect(couldNotConnect(down.run)).toBe(true);
    expect(couldNotConnect(live.run)).toBe(false);
    expect(couldNotConnect({ ...(plain.run as RunRow), state: 'error' })).toBe(false);
    expect(historyVerdict(down.run)).toEqual({ label: 'Could not connect', status: 'warn' });
    expect(runVerdict(down.run)).toEqual({ label: 'Could not connect', status: 'warn' });
    expect(historyVerdict({ ...plain.run, state: 'error', verdict: null })).toEqual({ label: 'Could not run', status: 'failed' });
    const banner = runBanner(down.run, null);
    expect(banner.tone).toBe('warn');
    expect(banner.title).toBe('Could not connect to Down.');
    expect(banner.body).toContain("Could not connect to target 'down' (https://down.acme.dev)");
    expect(banner.body).toContain('No case was checked, so this run says nothing about the contract.');
  });
});
