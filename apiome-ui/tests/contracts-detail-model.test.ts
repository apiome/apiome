/**
 * The model and the BFF side of one contract's page — SCT-6.4 (#7406).
 *
 * `lib/contracts-detail.ts` and `lib/contracts-detail-proxy.ts`, against REST answers **recorded
 * from the real routes** (`tests/fixtures/contracts-detail-answers.json`, see
 * `apiome-rest/tests/test_contract_detail_ui_answers_db.py`): the address, the facts and verdict
 * tiles, the Cases rows read from the newest run's report, the editor's form (a stored exchange in
 * and only the changed fields out), the conflict wording, the revision diff, the Settings form with
 * ignore rules and their expiry, the command block, and each check a BFF route makes.
 */

import answers from './fixtures/contracts-detail-answers.json';
import {
  CASES_PAGE_SIZE,
  CONFLICT_CODE,
  EMPTY_RULE,
  boundVersion,
  caseChanges,
  caseEditing,
  caseRows,
  conflictText,
  contractFacts,
  contractRoute,
  dayText,
  detailCommandSurfaces,
  duplicateOf,
  exchangeForm,
  filterCases,
  hintText,
  isCaseId,
  isSequenceNumber,
  movedOrder,
  newCaseBody,
  pickCaseDelete,
  pickCaseUpdate,
  pickPageQuery,
  pickReorderBody,
  pickSettingsBody,
  readDetailQuery,
  readRunCases,
  revisionChange,
  revisionDiff,
  revisionName,
  ruleOf,
  ruleProblem,
  ruleText,
  runBlocker,
  runTally,
  runTrigger,
  runVerdict,
  settingsChanges,
  settingsForm,
  settingsProblem,
  staleRunNote,
  statusTiles,
  tagsOf,
  today,
  verdictHeading,
  type CaseAdvice,
  type ContractCase,
  type ContractDetail,
  type ContractStatus,
  type Revision,
  type RevisionRow,
  type RunRow,
} from '../lib/contracts-detail';
import { deleteCase, readContractPart, reorderCases, updateCase, updateSettings } from '../lib/contracts-detail-proxy';
import type { Json } from '../lib/contracts-check-payload';
import type { RestCall } from '../lib/contracts-proxy';

type Recorded = { status: number; body: unknown };
const recorded = answers as unknown as Record<string, Recorded>;
const CONTRACT = recorded.contract.body as ContractDetail;
const CASES = (recorded.cases.body as { items: ContractCase[] }).items;
const HEAD = (recorded.cases.body as { revision: { content_hash: string } }).revision.content_hash;
const STATUS = recorded.status.body as ContractStatus;
const RUNS = (recorded.runs.body as { items: RunRow[] }).items;
const RUN = readRunCases(recorded['run-report'].body);
const [READ, , REJECT, WALLET, REMOVE] = CASES;
const NO_ADVICE = new Map<string, CaseAdvice>();

/** A REST call that answers one recorded answer and remembers what it was asked. */
function replay(answer: Recorded | null) {
  const asked: { method: string; path: string; body: unknown; headers: unknown }[] = [];
  const call: RestCall = async (method, path, body, headers) => {
    asked.push({ method, path, body, headers });
    return answer;
  };
  return { call, asked };
}

describe('the page’s address', () => {
  it('reads the tab, and says when it cannot be used', () => {
    expect(readDetailQuery({})).toEqual({ tab: 'cases', problems: [] });
    expect(readDetailQuery({ tab: 'settings' })).toEqual({ tab: 'settings', problems: [] });
    expect(readDetailQuery({ tab: 'history' })).toEqual({ tab: 'cases', problems: ['There is no tab called “history”, so Cases is shown.'] });
    expect(readDetailQuery({ tab: ['runs', 'cases'] })).toEqual({
      tab: 'runs',
      problems: ['The tab parameter was given more than once; the first one is used.'],
    });
  });

  it('builds the contract’s route, Cases left out', () => {
    expect(contractRoute('mobile-checkout')).toBe('/ade/dashboard/contracts/contracts/mobile-checkout');
    expect(contractRoute('mobile-checkout', 'revisions')).toBe('/ade/dashboard/contracts/contracts/mobile-checkout?tab=revisions');
  });
});

describe('the header', () => {
  it('reads the facts line from the contract', () => {
    expect(contractFacts(CONTRACT).map((fact) => [fact.id, fact.label, fact.value])).toEqual([
      ['project', 'Pets', undefined],
      ['policy', 'Every version, drafts included', undefined],
      ['reading', 'Balanced · provider reading', undefined],
      ['owner', 'Owner', 'Mobile team'],
      ['revision', 'Revision', 'r3, 2026-12-01 10:00 UTC'],
    ]);
    const gone = { ...CONTRACT, binding: 'project-deleted' };
    expect(contractFacts(gone)[0].label).toBe('Project deleted');
    expect(revisionName(null)).toBe('—');
  });

  it('draws one verdict tile per version the policy covers', () => {
    expect(statusTiles(null)).toEqual([]);
    expect(statusTiles(STATUS).map((tile) => [tile.title, tile.badge.label, tile.badge.status, tile.detail])).toEqual([
      ['2.0.0', 'Failed 1 / 4', 'failed', '2 of 4 passed · 2026-12-01 10:00 UTC'],
      ['1.0.0', 'Failed 1 / 4', 'failed', '2 of 4 passed · 2026-12-01 10:00 UTC'],
    ]);
    const pending: ContractStatus = { verdict: 'never-run', targets: [{ version_id: null, version_label: '3.0.2', verdict: 'never-run', run: null }] };
    expect(statusTiles(pending)[0]).toMatchObject({ title: '3.0.2', badge: { label: 'Not run' }, detail: 'No run against this version yet.' });
  });

  it('words a run by its state and counts', () => {
    const run = RUNS[0];
    expect(runVerdict(run)).toEqual({ label: 'Failed 1 / 4', status: 'failed' });
    expect(runVerdict({ ...run, verdict: 'passed', counts: { passed: 4 } })).toEqual({ label: 'Passed', status: 'passed' });
    expect(runVerdict({ ...run, verdict: 'passed', counts: { passed: 3, unchecked: 1 } }).label).toBe('Passed, 1 unchecked');
    expect(runVerdict({ ...run, verdict: 'unchecked', counts: { unchecked: 4 } })).toEqual({ label: 'Unchecked 4 / 4', status: 'warn' });
    expect(runVerdict({ ...run, state: 'running', verdict: null, cases_done: 6, case_count: 14 }).label).toBe('Running… 6 / 14');
    expect(runVerdict({ ...run, state: 'error', verdict: null })).toEqual({ label: 'Could not run', status: 'failed' });
    expect(runTally({ ...run, state: 'error', error: 'The spec could not be read.' })).toBe('The spec could not be read.');
    expect(runTrigger(run)).toBe('Manual · ada@example.com');
    expect(runTrigger({ trigger: 'draft-change', actor_label: null })).toBe('Draft change');
  });

  it('says why Run now cannot be pressed', () => {
    expect(runBlocker(CONTRACT, CASES)).toBeNull();
    expect(runBlocker(CONTRACT, null)).toBe('The cases are still loading.');
    expect(runBlocker(CONTRACT, [])).toBe('Add a case first.');
    expect(runBlocker(CONTRACT, [REMOVE])).toBe('Every case is disabled. Enable one first.');
    expect(runBlocker({ ...CONTRACT, binding: 'project-deleted' }, CASES)).toBe('Pets was deleted. This contract is kept but cannot run.');
  });
});

describe('the Cases table', () => {
  it('reads each case’s last verdict from the newest run’s report', () => {
    expect(RUN).not.toBeNull();
    expect(verdictHeading(RUN)).toBe('Last verdict · 2.0.0');
    expect(verdictHeading(null)).toBe('Last verdict');
    const rows = caseRows(CASES, RUN, NO_ADVICE);
    expect(rows.map((row) => [row.item.name, row.verdict.label, row.verdict.status])).toEqual([
      ['Read a pet', 'Failed · 1 error', 'failed'],
      ['Read a pet with a text id', 'Passed', 'passed'],
      ['Reject an id that is not a number', 'Passed · rejected as expected', 'passed'],
      ['Wallet top-up', 'Unchecked', 'warn'],
      ['Remove a pet', 'Disabled', 'disabled'],
    ]);
    // A resolved case shows the operation's template; an unresolved one its own path and the reason.
    expect(rows[0].operation).toEqual({ method: 'GET', path: '/pets/{id}', operationId: 'getPet' });
    expect(rows[3].operation).toEqual({ method: 'POST', path: '/wallet/top-ups', operationId: null });
    expect(rows.map((row) => row.unresolved)).toEqual([null, null, null, 'no path template fits /wallet/top-ups', null]);
  });

  it('shows every case as not run before the first run', () => {
    const rows = caseRows(CASES, null, NO_ADVICE);
    expect(rows.map((row) => row.verdict.label)).toEqual(['Not run yet', 'Not run yet', 'Not run yet', 'Not run yet', 'Disabled']);
    expect(rows.every((row) => row.unresolved === null)).toBe(true);
    expect(rows[0].operation).toEqual({ method: 'GET', path: '/pets/1', operationId: null });
  });

  it('lets a write’s advice decide whether a case resolves', () => {
    const advice = new Map<string, CaseAdvice>([
      [WALLET.id, { id: WALLET.id, resolved: true, outcome: 'matched', reason: '', operation: { method: 'POST', path: '/wallet/top-ups', operationId: 'topUp' } }],
      [READ.id, { id: READ.id, resolved: false, outcome: 'no-method', reason: '/pets/{id} has no PUT', operation: null }],
    ]);
    const rows = caseRows(CASES, RUN, advice);
    expect(rows[3].unresolved).toBeNull();
    expect(rows[3].operation?.operationId).toBe('topUp');
    expect(rows[0].unresolved).toBe('/pets/{id} has no PUT');
    expect(rows[0].verdict).toEqual({ label: 'Unchecked', status: 'warn' });
  });

  it('filters by chip and by search', () => {
    const rows = caseRows(CASES, RUN, NO_ADVICE);
    const names = (filter: Parameters<typeof filterCases>[1], search = '') => filterCases(rows, filter, search).map((row) => row.item.name);
    expect(names('all')).toHaveLength(5);
    expect(names('failing')).toEqual(['Read a pet']);
    expect(names('unchecked')).toEqual(['Wallet top-up']);
    expect(names('disabled')).toEqual(['Remove a pet']);
    expect(names('all', 'happy')).toEqual(['Read a pet']);
    expect(names('all', 'getpet')).toEqual(['Read a pet', 'Read a pet with a text id', 'Reject an id that is not a number']);
    expect(names('failing', 'wallet')).toEqual([]);
    expect(CASES_PAGE_SIZE).toBe(25);
  });

  it('notes a run of an older revision, and moves a case', () => {
    expect(staleRunNote(RUN, 3)).toBeNull();
    expect(staleRunNote(RUN, 4)).toBe('Run #2 checked revision r3. The cases changed since (r4): run again for their verdicts.');
    expect(staleRunNote(null, 4)).toBeNull();
    expect(movedOrder(['a', 'b', 'c'], 'c', 0)).toEqual(['c', 'a', 'b']);
    expect(movedOrder(['a', 'b', 'c'], 'a', 1)).toEqual(['b', 'a', 'c']);
    expect(movedOrder(['a', 'b', 'c'], 'a', 0)).toBeNull();
    expect(movedOrder(['a', 'b', 'c'], 'c', 3)).toBeNull();
    expect(movedOrder(['a', 'b', 'c'], 'x', 1)).toBeNull();
  });

  it('finds the version a policy names among the project’s versions', () => {
    const versions = [
      { id: 'v3', label: '3.1.0', published: false },
      { id: 'v2', label: '3.0.2', published: true },
      { id: 'v1', label: '3.0.1', published: true },
    ];
    expect(boundVersion('every-version', versions)?.id).toBe('v3');
    expect(boundVersion('latest-published', versions)?.id).toBe('v2');
    expect(boundVersion('pinned:3.0.1', versions)?.id).toBe('v1');
    expect(boundVersion('pinned:9.9.9', versions)).toBeNull();
    expect(boundVersion('latest-published', [versions[0]])).toBeNull();
  });
});

describe('the case editor', () => {
  it('opens a stored exchange as the Check page’s form', () => {
    expect(exchangeForm(READ.exchange)).toEqual({
      method: 'GET',
      url: '/pets/1',
      requestHeaders: 'Authorization: Bearer redacted-token',
      requestBody: '',
      status: '200',
      responseHeaders: '',
      responseBody: '{\n  "id": 1,\n  "name": "Rex"\n}',
    });
    expect(caseEditing(READ)).toMatchObject({ formed: true, form: { name: 'Read a pet', operation: '', expect: 'valid', tags: 'pets, happy-path' } });
    expect(caseEditing(REJECT).form.expect).toBe('invalid');
    expect(caseEditing(null)).toMatchObject({ formed: true, form: { name: '', expect: 'valid' } });
  });

  it('keeps an exchange the form cannot hold exactly out of the form', () => {
    expect(exchangeForm({ protocol: 'grpc', request: { method: 'GET', path: '/x' } })).toBeNull();
    expect(exchangeForm({ request: { method: 'POST', path: '/x', body: { base64: 'AAEC' } } })).toBeNull();
    expect(exchangeForm({ request: { method: 'GET', path: '/x', cookies: [{ name: 'sid', value: '1' }] } })).toBeNull();
    // A JSON body under a media type its headers do not state would be rewritten by the form.
    expect(exchangeForm({ response: { status: 404, body: { contentType: 'application/problem+json', json: {} } } })).toBeNull();
    const trace = { ...READ, kind: 'trace' as const, exchange: null, trace: { format: 'apiome.contract.trace/v1' } };
    expect(caseEditing(trace).formed).toBe(false);
    expect(hintText({ method: 'get', path: '/pets/{id}' })).toBe('GET /pets/{id}');
    expect(hintText({ operationId: 'getPet' })).toBe('getPet');
    expect(hintText(null)).toBe('');
  });

  it('sends only what changed', () => {
    const { form } = caseEditing(READ);
    expect(caseChanges(READ, form, true)).toEqual({ ok: true, body: null });
    expect(caseChanges(READ, { ...form, name: ' Read one pet ', tags: 'pets' }, true)).toEqual({ ok: true, body: { name: 'Read one pet', tags: ['pets'] } });
    expect(caseChanges(READ, { ...form, expect: 'invalid', operation: 'getPet' }, true)).toEqual({
      ok: true,
      body: { expect: 'invalid', operation: { operationId: 'getPet' } },
    });
    // An edited exchange sends both sides; a cleared response is removed with null.
    const edited = caseChanges(READ, { ...form, exchange: { ...form.exchange, status: '', responseBody: '' } }, true);
    expect(edited).toEqual({
      ok: true,
      body: { request: { method: 'GET', path: '/pets/1', headers: [{ name: 'Authorization', value: 'Bearer redacted-token' }] }, response: null },
    });
    // Without the form (a read-only exchange) the exchange is never sent.
    expect(caseChanges(READ, { ...form, name: 'Renamed', exchange: { ...form.exchange, url: '/elsewhere' } }, false)).toEqual({
      ok: true,
      body: { name: 'Renamed' },
    });
    const hinted = { ...READ, operation: { operationId: 'getPet' } };
    expect(caseChanges(hinted, { ...caseEditing(hinted).form, operation: '' }, true)).toEqual({ ok: true, body: { operation: null } });
  });

  it('says every reason a case cannot be saved', () => {
    const { form } = caseEditing(READ);
    expect(caseChanges(READ, { ...form, name: ' ' }, true)).toEqual({ ok: false, problems: ['Name the case.'] });
    // A body under a JSON content type must parse (as on the Check page).
    const broken = { ...form.exchange, responseHeaders: 'Content-Type: application/json', responseBody: '{' };
    expect(caseChanges(READ, { ...form, exchange: broken }, true)).toMatchObject({ ok: false, problems: [expect.stringMatching(/^The response body is not JSON/)] });
    expect(caseChanges(READ, { ...form, tags: Array.from({ length: 51 }, (_, i) => `t${i}`).join(',') }, true)).toEqual({
      ok: false,
      problems: ['A case carries at most 50 tags.'],
    });
    expect(newCaseBody(caseEditing(null).form)).toEqual({ ok: false, problems: ['Name the case.', 'Type a request or a response first.'] });
  });

  it('builds a new case and a copy', () => {
    const blank = caseEditing(null).form;
    expect(
      newCaseBody({ ...blank, name: 'Remove a pet', tags: 'pets, pets, cleanup', exchange: { ...blank.exchange, method: 'DELETE', url: '/pets/1', status: '204' } }),
    ).toEqual({
      ok: true,
      body: { request: { method: 'DELETE', path: '/pets/1' }, response: { status: 204 }, name: 'Remove a pet', expect: 'valid', tags: ['pets', 'cleanup'] },
    });
    expect(tagsOf(' a, b ,, a ')).toEqual(['a', 'b']);
    const copy = duplicateOf(REJECT, CASES.map((item) => item.name));
    expect(copy).toMatchObject({ name: 'Reject an id that is not a number (copy)', expect: 'invalid', tags: ['negative'], enabled: true, request: { path: '/pets/rex' } });
    expect(duplicateOf(REJECT, [REJECT.name, copy.name as string]).name).toBe('Reject an id that is not a number (copy 2)');
    expect(duplicateOf(REMOVE, []).enabled).toBe(false);
  });
});

describe('a conflict', () => {
  it('names who saved and what was not saved', () => {
    expect(conflictText({ what: 'Your change to “Refund a payment”', by: 'Grace Hopper', revision: 8 })).toEqual({
      title: 'Grace Hopper saved revision r8 of this contract while you were editing.',
      body: 'Your change to “Refund a payment” was not saved, and nothing of theirs was overwritten. Reload to see their cases, then apply yours again.',
    });
    expect(conflictText({ what: 'Your move', by: null, revision: null }).title).toBe('Someone else saved this contract while you were editing.');
    expect((recorded.conflict.body as { detail: { code: string } }).detail.code).toBe(CONFLICT_CODE);
  });
});

describe('Revisions', () => {
  const r2 = recorded['revision-2'].body as Revision;
  const r3 = recorded['revision-3'].body as Revision;

  it('shows a disabled case as one changed line', () => {
    expect(revisionDiff(r2.cases, r3.cases)).toEqual({
      summary: '1 edited',
      lines: [
        { kind: 'context', text: 'cases:' },
        { kind: 'context', text: '  - name: Remove a pet' },
        { kind: 'del', text: '    enabled: true' },
        { kind: 'add', text: '    enabled: false' },
      ],
    });
    expect(revisionDiff(r3.cases, r3.cases)).toEqual({ summary: 'No case changed', lines: [] });
  });

  it('shows added, removed, renamed and reordered cases', () => {
    const [a, b, c] = r3.cases as Json[];
    const added = revisionDiff([a], [a, b]);
    expect(added.summary).toBe('1 added');
    expect(added.lines.slice(0, 3)).toEqual([
      { kind: 'context', text: 'cases:' },
      { kind: 'add', text: '  - name: Read a pet with a text id' },
      { kind: 'add', text: '    expect: valid' },
    ]);
    expect(added.lines.map((line) => line.text)).toContain('    response.body.json.id: two');
    expect(revisionDiff([a, b], [a]).summary).toBe('1 removed');
    expect(revisionDiff([], r3.cases).summary).toBe('5 added');

    const renamed = revisionDiff([a, b], [{ ...a, name: 'Read one pet', tags: ['pets'] }, b]);
    expect(renamed.summary).toBe('1 added, 1 removed');
    const sameContent = revisionDiff([a, b], [{ ...a, name: 'Read one pet' }, b]);
    expect(sameContent.summary).toBe('1 edited');
    expect(sameContent.lines).toEqual([
      { kind: 'context', text: 'cases:' },
      { kind: 'context', text: '  - name: Read one pet' },
      { kind: 'del', text: '    name: Read a pet' },
      { kind: 'add', text: '    name: Read one pet' },
    ]);

    const moved = revisionDiff([a, b, c], [b, a, c]);
    expect(moved.summary).toBe('reordered');
    expect(moved.lines[1]).toEqual({ kind: 'del', text: '  order: Read a pet, Read a pet with a text id, Reject an id that is not a number' });
    expect(moved.lines[2].kind).toBe('add');
  });

  it('reads a header by its name, and counts the lines it leaves out', () => {
    const [a] = r3.cases as Json[];
    const exchange = a.exchange as Json;
    const swapped = { ...a, exchange: { ...exchange, request: { ...(exchange.request as Json), headers: [{ name: 'Authorization', value: 'Bearer other' }] } } };
    expect(revisionDiff([a], [swapped]).lines.slice(2)).toEqual([
      { kind: 'del', text: '    request.headers.Authorization: Bearer redacted-token' },
      { kind: 'add', text: '    request.headers.Authorization: Bearer other' },
    ]);
    // expect, enabled, tags, the method and the path, then forty body fields: 45 lines, 24 shown.
    const wide = { ...a, name: 'Wide', exchange: { request: { method: 'POST', path: '/x', body: { json: Object.fromEntries(Array.from({ length: 40 }, (_, i) => [`k${i}`, i])) } } } };
    const lines = revisionDiff([], [wide]).lines;
    expect(lines[lines.length - 1]).toEqual({ kind: 'context', text: '      … 21 more lines' });
  });

  it('says what a revision changed', () => {
    const rows = (recorded.revisions.body as { items: RevisionRow[] }).items;
    expect(rows.map(revisionChange)).toEqual(['Disabled “Remove a pet”', 'Added “Remove a pet”', 'First cases']);
    expect(revisionChange({ ...rows[0], message: null, case_count: 1 })).toBe('Saved 1 case');
  });
});

describe('Settings', () => {
  it('opens the form on the contract and sends only what changed', () => {
    const form = settingsForm(CONTRACT);
    expect(form).toMatchObject({
      name: 'Mobile checkout',
      policy: 'every-version',
      version: '',
      profile: 'balanced',
      mode: 'provider',
      owner: CONTRACT.owner_team?.id,
      consumer: '',
      labels: 'mobile',
    });
    expect(form.ignore).toHaveLength(2);
    expect(settingsChanges(CONTRACT, form)).toBeNull();
    expect(settingsChanges(CONTRACT, { ...form, name: 'Mobile checkout v2', profile: 'strict' })).toEqual({ name: 'Mobile checkout v2', profile: 'strict' });
    expect(settingsChanges(CONTRACT, { ...form, policy: 'pinned', version: '1.0.0', owner: '', labels: 'mobile, partner', description: '' })).toEqual({
      description: null,
      version_policy: 'pinned:1.0.0',
      owner_team: null,
      labels: ['mobile', 'partner'],
    });
    expect(settingsChanges(CONTRACT, { ...form, ignore: form.ignore.slice(0, 1) })).toEqual({ ignore: [CONTRACT.ignore[0]] });
    expect(settingsForm({ ...CONTRACT, version_policy: 'pinned:3.0.2' })).toMatchObject({ policy: 'pinned', version: '3.0.2' });
  });

  it('says why the settings cannot be saved', () => {
    const form = settingsForm(CONTRACT);
    expect(settingsProblem(form)).toBeNull();
    expect(settingsProblem({ ...form, name: '' })).toBe('Name the contract.');
    expect(settingsProblem({ ...form, policy: 'pinned', version: '' })).toBe('Pick the version to pin.');
    expect(settingsProblem({ ...form, labels: 'x'.repeat(101) })).toBe('A label is at most 100 characters.');
  });

  it('reads an ignore rule, and turns an expired one', () => {
    const [live, expired] = CONTRACT.ignore;
    expect(ruleText(live, '2026-12-01')).toEqual({
      code: 'response.body.undeclared',
      where: 'on GET /pets/{id}',
      reason: 'The gateway wraps the body',
      expiry: 'until 31 Dec 2099',
      expired: false,
    });
    expect(ruleText(expired, '2026-12-01')).toEqual({
      code: 'request.query.undeclared',
      where: 'everywhere',
      reason: 'analytics param',
      expiry: 'expired 20 Nov 2026, findings count again',
      expired: true,
    });
    // A rule ignores through its last day.
    expect(ruleText(expired, '2026-11-20').expired).toBe(false);
    expect(ruleText({ pointer: '/response/headers/*', reason: 'noise' }, '2026-12-01')).toMatchObject({
      code: 'Every finding',
      where: 'at /response/headers/*',
      expiry: 'never expires',
    });
    expect(dayText('2026-01-05')).toBe('5 Jan 2026');
    expect(dayText('soon')).toBe('soon');
    expect(today(new Date('2026-12-01T23:30:00Z'))).toBe('2026-12-01');
  });

  it('checks a new rule before it is added', () => {
    const day = '2026-12-01';
    expect(ruleProblem(EMPTY_RULE, day)).toBe('Give the rule code to ignore, or an operation or a place to ignore in.');
    const coded = { ...EMPTY_RULE, code: 'response.header.undeclared' };
    expect(ruleProblem(coded, day)).toBe('Every rule needs a reason.');
    expect(ruleProblem({ ...coded, scope: 'operation', reason: 'x' }, day)).toMatch(/^Name the operation/);
    expect(ruleProblem({ ...coded, scope: 'pointer', where: 'response', reason: 'x' }, day)).toMatch(/starts with “\/”/);
    expect(ruleProblem({ ...coded, reason: 'CDN adds X-Cache', expires: '2026-11-30' }, day)).toBe('That day has passed: the rule would ignore nothing.');
    expect(ruleProblem({ ...coded, reason: 'CDN adds X-Cache', expires: '31/12/2026' }, day)).toBe('The last day is a date written YYYY-MM-DD.');
    const ok = { ...coded, scope: 'operation' as const, where: ' GET /pets/{id} ', reason: ' CDN adds X-Cache ', expires: '2026-12-31' };
    expect(ruleProblem(ok, day)).toBeNull();
    expect(ruleOf(ok)).toEqual({ code: 'response.header.undeclared', operation: 'GET /pets/{id}', reason: 'CDN adds X-Cache', expires: '2026-12-31' });
    expect(ruleOf({ ...EMPTY_RULE, scope: 'pointer', where: '/request/query/utm_source', reason: 'analytics' })).toEqual({
      pointer: '/request/query/utm_source',
      reason: 'analytics',
    });
  });
});

describe('the same, from anywhere', () => {
  it('names the page’s actions as commands and REST calls', () => {
    const [apiome, rest] = detailCommandSurfaces('mobile-checkout', '2.0.0');
    expect(apiome.text.split('\n').map((line) => line.replace(/\s+#.*$/, ''))).toEqual([
      'apiome contract show mobile-checkout',
      'apiome contract test --contract mobile-checkout --version 2.0.0',
      'apiome contract pull mobile-checkout --out contracts/',
      'apiome contract push contracts/mobile-checkout.contract.yaml',
    ]);
    expect(rest.text).toContain('PATCH /v1/tenants/{tenant}/contracts/mobile-checkout/cases/{case}   If-Match: "{revision hash}"');
    expect(detailCommandSurfaces('checkout')[0].text).toContain('apiome contract test --contract checkout ');
    expect(detailCommandSurfaces('checkout')[0].text).not.toContain('--version');
  });
});

describe('what the BFF routes accept', () => {
  it('passes only a contract’s own settings', () => {
    expect(pickSettingsBody({ name: 'Mobile checkout v2', profile: 'strict' })).toEqual({ ok: true, value: { name: 'Mobile checkout v2', profile: 'strict' } });
    expect(pickSettingsBody({ owner_team: null, consumer: null, description: null })).toMatchObject({ ok: true });
    expect(pickSettingsBody({ ignore: CONTRACT.ignore })).toMatchObject({ ok: true });
    expect(pickSettingsBody({})).toEqual({ ok: false, error: 'Name at least one setting to change.' });
    expect(pickSettingsBody([])).toEqual({ ok: false, error: 'The request must be a JSON object.' });
    expect(pickSettingsBody({ slug: 'other' })).toEqual({ ok: false, error: 'slug is not a setting of a contract.' });
    expect(pickSettingsBody({ project: 'other' })).toEqual({ ok: false, error: 'project is not a setting of a contract.' });
    expect(pickSettingsBody({ name: '' })).toEqual({ ok: false, error: 'name must be text.' });
    expect(pickSettingsBody({ owner_team: 7 })).toEqual({ ok: false, error: 'owner_team must be text, or null to clear it.' });
    expect(pickSettingsBody({ ignore: ['x'] })).toEqual({ ok: false, error: 'ignore must be a list of rules.' });
  });

  it('checks a case edit and keeps the revision hash apart from REST’s body', () => {
    expect(pickCaseUpdate({ enabled: false, message: ' Disabled “Remove a pet” ', ifMatch: HEAD })).toEqual({
      ok: true,
      value: { body: { enabled: false, message: 'Disabled “Remove a pet”' }, ifMatch: HEAD },
    });
    expect(pickCaseUpdate({ operation: null, response: null })).toEqual({ ok: true, value: { body: { operation: null, response: null }, ifMatch: null } });
    expect(pickCaseUpdate({ message: 'nothing' })).toEqual({ ok: false, error: 'Name at least one field to change.' });
    expect(pickCaseUpdate({ position: 2 })).toEqual({ ok: false, error: 'position is not a field of a case.' });
    expect(pickCaseUpdate({ expect: 'ok' })).toEqual({ ok: false, error: 'expect is valid or invalid.' });
    expect(pickCaseUpdate({ enabled: 'no' })).toEqual({ ok: false, error: 'enabled is true or false.' });
    expect(pickCaseUpdate({ request: 'GET /x' })).toEqual({ ok: false, error: 'request must be an object, or null to remove it.' });
    expect(pickCaseUpdate({ name: 'x', ifMatch: 'r7' })).toEqual({ ok: false, error: 'ifMatch must be a revision hash.' });
    expect(pickCaseUpdate({ name: 'x', message: 'm'.repeat(901) })).toMatchObject({ ok: false });
  });

  it('checks a reorder, a delete and a page', () => {
    const ids = CASES.map((item) => item.id);
    expect(pickReorderBody({ order: ids, ifMatch: HEAD })).toEqual({ ok: true, value: { body: { order: ids }, ifMatch: HEAD } });
    expect(pickReorderBody({ order: [ids[0], ids[0]] })).toEqual({ ok: false, error: 'order names a case more than once.' });
    expect(pickReorderBody({ order: ['first'] })).toEqual({ ok: false, error: 'order must name every case id of the contract.' });
    expect(pickReorderBody({ order: ids, cases: [] })).toEqual({ ok: false, error: 'cases is not a field of a reorder.' });

    expect(pickCaseDelete(new URLSearchParams({ message: 'Deleted “Remove a pet”', ifMatch: HEAD }))).toEqual({
      ok: true,
      value: { query: 'message=Deleted+%E2%80%9CRemove+a+pet%E2%80%9D', ifMatch: HEAD },
    });
    expect(pickCaseDelete(new URLSearchParams())).toEqual({ ok: true, value: { query: '', ifMatch: null } });
    expect(pickCaseDelete(new URLSearchParams({ force: '1' }))).toEqual({ ok: false, error: 'force is not a parameter of this request.' });

    expect(pickPageQuery(new URLSearchParams({ limit: '10' }), 100)).toEqual({ ok: true, value: 'limit=10' });
    expect(pickPageQuery(new URLSearchParams({ limit: '50', before: '12' }), 200)).toEqual({ ok: true, value: 'limit=50&before=12' });
    expect(pickPageQuery(new URLSearchParams({ limit: '101' }), 100)).toEqual({ ok: false, error: 'limit must be a number from 1 to 100.' });
    expect(pickPageQuery(new URLSearchParams({ before: '0' }), 100)).toEqual({ ok: false, error: 'before must be a positive number.' });
    expect(pickPageQuery(new URLSearchParams({ verdict: 'failed' }), 100)).toEqual({ ok: false, error: 'verdict is not a parameter of this request.' });

    expect(isCaseId(ids[0])).toBe(true);
    expect(isCaseId('reorder')).toBe(false);
    expect(isSequenceNumber('12')).toBe(true);
    expect(['0', '-1', '1.5', 'latest', ''].map(isSequenceNumber)).toEqual([false, false, false, false, false]);
  });
});

describe('the BFF’s calls to apiome-rest', () => {
  it('reads each part of a contract on its own path', async () => {
    const replayed = replay(recorded.contract);
    expect((await readContractPart(replayed.call, 'mobile-checkout')).body).toMatchObject({ success: true, slug: 'mobile-checkout' });
    await readContractPart(replayed.call, 'mobile-checkout', '/runs?limit=10');
    expect(replayed.asked.map((item) => [item.method, item.path])).toEqual([
      ['GET', 'contracts/mobile-checkout'],
      ['GET', 'contracts/mobile-checkout/runs?limit=10'],
    ]);
    const missing = await readContractPart(replay(recorded['not-found']).call, 'no-such-contract');
    expect(missing).toEqual({
      status: 404,
      body: { success: false, error: "No contract 'no-such-contract' in this workspace.", code: 'contracts-contract-not-found' },
    });
    expect((await readContractPart(replay(null).call, 'mobile-checkout')).status).toBe(503);
  });

  it('sends a case write with If-Match, and passes a lost race through as 412', async () => {
    let replayed = replay(recorded['case-update']);
    const saved = await updateCase(replayed.call, 'mobile-checkout', READ.id, { body: { name: 'Read one pet' }, ifMatch: HEAD });
    expect(saved.body).toMatchObject({ success: true, revision_created: true, contract: { revision: { number: 4 } } });
    expect(replayed.asked[0]).toEqual({
      method: 'PATCH',
      path: `contracts/mobile-checkout/cases/${READ.id}`,
      body: { name: 'Read one pet' },
      headers: { 'If-Match': `"${HEAD}"` },
    });

    replayed = replay(recorded.conflict);
    expect(await updateCase(replayed.call, 'mobile-checkout', READ.id, { body: { expect: 'invalid' }, ifMatch: HEAD })).toEqual({
      status: 412,
      body: {
        success: false,
        error: "The contract's cases changed since they were read; read them again and retry.",
        code: CONFLICT_CODE,
      },
    });

    replayed = replay(recorded['case-update']);
    await updateCase(replayed.call, 'mobile-checkout', READ.id, { body: { enabled: false }, ifMatch: null });
    expect(replayed.asked[0].headers).toBeUndefined();
  });

  it('reorders, deletes and saves settings', async () => {
    const ids = CASES.map((item) => item.id);
    let replayed = replay(recorded.reorder);
    const reordered = await reorderCases(replayed.call, 'mobile-checkout', { body: { order: ids }, ifMatch: HEAD });
    expect((reordered.body.cases as ContractCase[]).map((item) => item.name).slice(0, 2)).toEqual(['Read a pet with a text id', 'Read one pet']);
    expect(replayed.asked[0]).toMatchObject({ method: 'POST', path: 'contracts/mobile-checkout/cases/reorder', body: { order: ids } });

    replayed = replay(recorded['case-delete']);
    const removed = await deleteCase(replayed.call, 'mobile-checkout', REMOVE.id, { query: 'message=Deleted', ifMatch: HEAD });
    expect(removed.body.cases).toHaveLength(4);
    expect(replayed.asked[0]).toEqual({
      method: 'DELETE',
      path: `contracts/mobile-checkout/cases/${REMOVE.id}?message=Deleted`,
      body: undefined,
      headers: { 'If-Match': `"${HEAD}"` },
    });

    replayed = replay(recorded['settings-name']);
    expect((await updateSettings(replayed.call, 'mobile-checkout', { name: 'Mobile checkout v2', profile: 'strict' })).body).toMatchObject({
      success: true,
      contract: { name: 'Mobile checkout v2', profile: 'strict' },
    });
    const refused = await updateSettings(replay(recorded['settings-refused']).call, 'mobile-checkout', { ignore: [{ code: 'response.body.undeclared' }] });
    expect(refused).toEqual({
      status: 422,
      body: { success: false, error: 'ignore[0].reason is required: say why these findings are accepted', code: 'contracts-contract-invalid' },
    });
  });
});

describe('a schema case (SCT-9.6), until the workspace edits one (SCT-9.8)', () => {
  // What `GET …/cases` answers for `kind: schema`: a payload document, and no exchange.
  const SCHEMA_CASE = {
    ...READ,
    id: '7f0c2b0e-3a51-4c1d-9a55-0d2c5a8e4b11',
    kind: 'schema',
    name: 'One order',
    exchange: null,
    trace: null,
    payload: { format: 'apiome.contract.payload/v1', name: 'One order', schema: 'Order', body: { json: { id: 1 } }, expect: 'valid' },
    operation: null,
    redactions: [],
  } as unknown as ContractCase;

  it('is listed with the other cases and names no operation', () => {
    const rows = caseRows([READ, SCHEMA_CASE], null, NO_ADVICE);
    expect(rows.map((row) => row.item.name)).toEqual([READ.name, 'One order']);
    expect(rows[1].operation).toBeNull();
    expect(filterCases(rows, 'all', 'one order').map((row) => row.item.id)).toEqual([SCHEMA_CASE.id]);
  });

  it('opens as stored: its name, expectation and tags can change, its payload cannot be formed', () => {
    const editing = caseEditing(SCHEMA_CASE);
    expect(editing.formed).toBe(false);
    expect(editing.form.name).toBe('One order');
    // A rename sends the name only, which the route takes for a schema case.
    const save = caseChanges(SCHEMA_CASE, { ...editing.form, name: 'One order, renamed' }, editing.formed);
    expect(save).toEqual({ ok: true, body: { name: 'One order, renamed' } });
  });
});
