/**
 * The Contracts list's model and BFF — SCT-6.3 (#7405).
 *
 * `lib/contracts-list.ts` (address, New contract form, import rows, bulk wording, the BFF checks) and
 * `lib/contracts-list-proxy.ts` (the writes), against REST answers **recorded from the real routes**
 * (`tests/fixtures/contracts-list-answers.json`, written by
 * `apiome-rest/tests/test_contract_ui_answers_db.py` with `RECORD_CONTRACT_UI_ANSWERS=1`).
 */

import answers from './fixtures/contracts-list-answers.json';
import {
  CONTRACTS_LIST_ROUTE,
  NEW_CONTRACT_ROUTE,
  bulkCommand,
  createdNotice,
  deletedText,
  emptyNewContract,
  firstCasesPayload,
  handleForFile,
  importCommand,
  importSummary,
  importTally,
  isFiltered,
  labelProblem,
  labelsAfter,
  listApiQuery,
  listRoute,
  namesSentence,
  newContractBody,
  newContractProblem,
  pickCreateBody,
  pickImportQuery,
  pickRunBody,
  pushFileCommand,
  readListQuery,
  refusedText,
  settingLines,
  slugProblem,
  slugify,
  type CreatedContract,
  type ImportPlan,
  type ImportRow,
  type ListRow,
  type NewContractForm,
} from '../lib/contracts-list';
import { createContract, deleteContract, restoreContract, startRun } from '../lib/contracts-list-proxy';
import { pickSettingsBody } from '../lib/contracts-detail';
import { updateSettings } from '../lib/contracts-detail-proxy';
import { listQueryProblem } from '../lib/contracts-overview';
import { refusal, type RestCall } from '../lib/contracts-proxy';

type Recorded = { status: number; body: unknown };
const recorded = answers as Record<string, Recorded>;
const plan = (name: string) => recorded[name].body as ImportPlan;
const row = (patch: Partial<ImportRow> = {}): ImportRow => ({ file: 'checkout.contract.yaml', slug: 'checkout', plan: null, refused: null, ...patch });

/** A REST call that answers one recorded answer and remembers what it was asked. */
function replay(answer: Recorded | null) {
  const asked: { method: string; path: string; body: unknown }[] = [];
  const call: RestCall = async (method, path, body) => {
    asked.push({ method, path, body });
    return answer;
  };
  return { call, asked };
}

describe('the list’s address', () => {
  it('reads every filter, the Deleted view, the page and the dialog', () => {
    const query = readListQuery({
      q: ' checkout ',
      project: 'payments-api',
      owner: 'mobile',
      label: 'partner',
      filter: 'failed',
      view: 'deleted',
      cursor: 'abc',
      import: '1',
    });
    expect(query).toEqual({
      q: 'checkout',
      project: 'payments-api',
      owner: 'mobile',
      label: 'partner',
      filter: 'failed',
      view: 'deleted',
      cursor: 'abc',
      dialog: 'import',
      problems: [],
    });
    expect(readListQuery({}, 'new').dialog).toBe('new');
  });

  it('says what in the address it could not use, never dropping it silently', () => {
    const query = readListQuery({ filter: 'broken', view: 'archive', cursor: 'x'.repeat(1001), q: ['a', 'b'], label: 'l'.repeat(101) });
    expect(query.filter).toBe('all');
    expect(query.view).toBe('live');
    expect(query.cursor).toBeNull();
    expect(query.q).toBe('a');
    expect(query.label).toHaveLength(100);
    expect(query.problems).toEqual([
      'The q parameter was given more than once; the first one is used.',
      'The label filter is longer than 100 characters, so it was shortened.',
      'There is no filter called “broken”, so every contract is shown.',
      'There is no view called “archive”, so the live contracts are shown.',
      'The page in the address cannot be used, so the first page is shown.',
    ]);
  });

  it('writes the address back with defaults left out, the dialog included', () => {
    expect(listRoute()).toBe(CONTRACTS_LIST_ROUTE);
    expect(listRoute({ q: 'pay', filter: 'all', view: 'live' })).toBe(`${CONTRACTS_LIST_ROUTE}?q=pay`);
    expect(listRoute({ project: 'payments-api', view: 'deleted', dialog: 'import' })).toBe(
      `${CONTRACTS_LIST_ROUTE}?project=payments-api&view=deleted&import=1`,
    );
    expect(listRoute({ dialog: 'new', project: 'payments-api' })).toBe(`${NEW_CONTRACT_ROUTE}?project=payments-api`);
  });

  it('asks the BFF for the live list with every filter, and the Deleted view by search and project only', () => {
    const state = { q: 'pay', project: 'payments-api', owner: 'mobile', label: 'web', filter: 'failed' as const, cursor: 'c1' };
    expect(listApiQuery({ ...state, view: 'live' })).toBe('q=pay&project=payments-api&owner=mobile&label=web&verdict=failed&limit=25&cursor=c1');
    expect(listApiQuery({ ...state, view: 'deleted' })).toBe('q=pay&project=payments-api&state=deleted&limit=25&cursor=c1');
    expect(listQueryProblem(new URLSearchParams(listApiQuery({ ...state, view: 'deleted' })))).toBeNull();
    expect(listQueryProblem(new URLSearchParams('state=archived'))).toBe('The state parameter must be live or deleted.');
    expect(isFiltered({ q: '', project: '', owner: '', label: '', filter: 'all' })).toBe(false);
    expect(isFiltered({ q: '', project: '', owner: '', label: 'web', filter: 'all' })).toBe(true);
  });
});

describe('table wording', () => {
  it('says when and by whom a contract was deleted, from the recorded Deleted view', () => {
    const deleted = (recorded['list-deleted'].body as { items: ListRow[] }).items[0];
    expect(deletedText(deleted)).toBe('1 Dec 2026 by ada@example.com');
    expect(deletedText({ deleted_at: null })).toBe('—');
    expect(deletedText({ deleted_at: '2026-11-12T08:00:00Z', deleted_by_label: null })).toBe('12 Nov 2026');
  });

  it('names chosen contracts as a sentence', () => {
    expect(namesSentence(['A'])).toBe('A');
    expect(namesSentence(['A', 'B'])).toBe('A and B');
    expect(namesSentence(['A', 'B', 'C'])).toBe('A, B and C');
    expect(namesSentence(['A', 'B', 'C', 'D', 'E'])).toBe('A, B and 3 more');
  });

  it('gives each action its command', () => {
    expect(bulkCommand('run', ['a', 'b'], '3.1.0')).toBe('apiome contract test --contract a --contract b --version 3.1.0');
    expect(bulkCommand('run', ['a'])).toBe('apiome contract test --contract a');
    expect(bulkCommand('download', ['a', 'b'])).toBe('apiome contract pull a b --out contracts/');
    expect(bulkCommand('delete', ['a'])).toBe('apiome contract delete a');
    expect(pushFileCommand('mobile-checkout')).toBe('apiome contract push mobile-checkout.contract.yaml');
    expect(importCommand('Sync from "app"')).toBe('apiome contract push contracts/ --message "Sync from \\"app\\"" --dry-run');
    expect(importCommand(' ')).toBe('apiome contract push contracts/ --dry-run');
  });
});

describe('New contract', () => {
  const filled = (patch: Partial<NewContractForm> = {}): NewContractForm => ({
    ...emptyNewContract('petstore'),
    name: 'Checkout flow',
    slug: 'checkout-flow',
    ...patch,
  });

  it('makes a handle from the name', () => {
    expect(slugify('Mobile checkout')).toBe('mobile-checkout');
    expect(slugify('  Café – Orders v2!  ')).toBe('cafe-orders-v2');
    expect(slugify('***')).toBe('');
    expect(slugify('a'.repeat(200))).toHaveLength(128);
  });

  it('refuses a handle REST refuses', () => {
    expect(slugProblem('')).toBe('Name the contract.');
    expect(slugProblem('Bad Handle')).toBe('A handle is lowercase letters, digits and inner hyphens.');
    expect(slugProblem('-x')).toBe('A handle is lowercase letters, digits and inner hyphens.');
    expect(slugProblem('settings')).toContain('kept for Apiome’s own pages');
    expect(slugProblem('checkout')).toBeNull();
  });

  it('says why Create contract waits, in the order the form reads', () => {
    expect(newContractProblem(emptyNewContract())).toBe('Name the contract.');
    expect(newContractProblem(filled({ project: '' }))).toBe('Choose the project it checks.');
    expect(newContractProblem(filled({ policy: 'pinned' }))).toBe('Pick the version to pin.');
    expect(newContractProblem(filled({ firstCases: 'paste', pasted: 'hello' }))).toBe(
      'This is not exchange JSON, a HAR capture, raw HTTP or a curl command.',
    );
    expect(newContractProblem(filled({ firstCases: 'upload' }))).toBe('Choose a HAR or exchange files.');
    expect(newContractProblem(filled())).toBeNull();
  });

  it('sends pasted curl as input, exchange JSON as cases, and every uploaded entry', () => {
    expect(firstCasesPayload({ firstCases: 'paste', pasted: 'curl https://api.example.com/pets/1', files: [] })).toEqual({
      ok: true,
      input: 'curl https://api.example.com/pets/1',
      source: 'curl',
      count: null,
    });
    const exchange = { request: { method: 'GET', url: 'https://api.example.com/pets/1' }, response: { status: 200 } };
    expect(firstCasesPayload({ firstCases: 'paste', pasted: JSON.stringify(exchange), files: [] })).toEqual({
      ok: true,
      cases: [exchange],
      count: 1,
    });
    const har = { log: { entries: [{ request: { method: 'GET', url: 'https://a/1' }, response: { status: 200 } }] } };
    const uploaded = firstCasesPayload({ firstCases: 'upload', pasted: '', files: [{ name: 'a.har', text: JSON.stringify(har) }] });
    expect(uploaded).toMatchObject({ ok: true, source: 'har', count: 1 });
    expect(JSON.parse((uploaded as { input: string }).input).log.entries).toHaveLength(1);
    const many = { exchanges: Array.from({ length: 501 }, () => exchange) };
    expect(firstCasesPayload({ firstCases: 'upload', pasted: '', files: [{ name: 'x.json', text: JSON.stringify(many) }] })).toEqual({
      ok: false,
      problem: 'This holds 501 exchanges; a contract holds at most 500 cases. Review a HAR to pick some.',
    });
    expect(firstCasesPayload({ firstCases: 'examples', pasted: '', files: [] })).toEqual({ ok: true, count: 0 });
  });

  it('builds the POST body REST takes, with the policy as REST names it', () => {
    expect(
      newContractBody(
        filled({ policy: 'pinned', version: '3.0.2', profile: 'strict', mode: 'consumer', owner: 'team-1', consumer: 'c-1' }),
      ),
    ).toEqual({
      slug: 'checkout-flow',
      name: 'Checkout flow',
      project: 'petstore',
      version_policy: 'pinned:3.0.2',
      profile: 'strict',
      mode: 'consumer',
      owner_team: 'team-1',
      consumer: 'c-1',
    });
    expect(newContractBody(filled({ firstCases: 'paste', pasted: 'curl https://api.example.com/pets/1' }))).toMatchObject({
      version_policy: 'latest-published',
      input: 'curl https://api.example.com/pets/1',
      source: 'curl',
    });
  });

  it('reads the recorded create answer as the notice', () => {
    const created = recorded.create.body as CreatedContract;
    expect(createdNotice(created)).toBe('Created Checkout flow with 1 case.');
    expect(createdNotice({ ...created, advice: { unresolved: 2 } })).toBe('Created Checkout flow with 1 case. 2 cases match no operation yet.');
  });
});

describe('Import contract files', () => {
  it('takes the handle from the file name, as apiome contract push does', () => {
    expect(handleForFile('checkout.contract.yaml')).toEqual({ slug: 'checkout' });
    expect(handleForFile('contracts/fraud-checks.contract.yml')).toEqual({ slug: 'fraud-checks' });
    expect(handleForFile('ledger.contract.json')).toEqual({ slug: 'ledger' });
    expect(handleForFile('mobile-checkout.contract.zip')).toEqual({ slug: 'mobile-checkout' });
    expect(handleForFile('notes.yaml')).toEqual({ problem: 'Not a contract file: name it like checkout.contract.yaml, or a .contract.zip.' });
    expect(handleForFile('Bad Name.contract.yaml')).toEqual({
      problem: 'The file name gives the contract’s handle, and “Bad Name” is not one.',
    });
  });

  it('reads each recorded dry-run outcome as a row', () => {
    expect(importSummary(row({ plan: plan('plan-create') }))).toEqual({
      badge: { label: 'Creates', status: 'info' },
      detail: '1 case',
      writes: true,
    });
    expect(importSummary(row({ plan: plan('plan-change') }))).toEqual({
      badge: { label: 'Changes', status: 'warn' },
      detail: '1 setting changed, 1 case added, 1 edited — new revision',
      writes: true,
    });
    expect(importSummary(row({ plan: plan('plan-no-change') }))).toEqual({
      badge: { label: 'No change', status: 'unknown' },
      detail: 'The file says what is saved.',
      writes: false,
    });
    expect(importSummary(row())).toMatchObject({ badge: { label: 'Reading…' }, writes: false });
    expect(importSummary(row({ plan: plan('plan-change'), saved: 'saved' }))).toMatchObject({ badge: { label: 'Imported' }, writes: false });
    expect(settingLines(plan('plan-change'))).toEqual(['profile: balanced → strict']);
  });

  it('names the pointer of a refused file, from REST’s recorded refusal through the BFF', () => {
    const refused = refusal(recorded['plan-refused'].status, recorded['plan-refused'].body);
    expect(refused).toEqual({
      status: 422,
      body: { success: false, error: '`expect` is `valid` or `invalid`', code: 'contracts-file-invalid', pointer: '/cases/0/expect' },
    });
    expect(refusedText(refused.body, 'x')).toBe('/cases/0/expect: `expect` is `valid` or `invalid`');
    expect(refusedText({}, 'The file could not be read')).toBe('The file could not be read');
  });

  it('counts what Import writes and says what is skipped', () => {
    const rows = [
      row({ plan: plan('plan-change') }),
      row({ file: 'fraud-checks.contract.yaml', plan: plan('plan-create') }),
      row({ file: 'same.contract.yaml', plan: plan('plan-no-change') }),
      row({ file: 'broken.contract.yaml', refused: '/cases/0/expect: bad' }),
    ];
    expect(importTally(rows)).toMatchObject({ refused: 1, note: '1 file is refused and will be skipped.' });
    expect(importTally(rows).writes).toHaveLength(2);
    expect(importTally([row({ plan: plan('plan-no-change') })]).note).toBe('Nothing to change.');
    expect(importTally([row()]).note).toBe('Reading the files…');
    expect(importTally([]).note).toBeNull();
  });
});

describe('labels', () => {
  it('adds or removes one label, or says nothing changes', () => {
    expect(labelsAfter(['web'], 'partner', 'add')).toEqual(['web', 'partner']);
    expect(labelsAfter(['web'], 'web', 'add')).toBeNull();
    expect(labelsAfter(['web', 'partner'], 'web', 'remove')).toEqual(['partner']);
    expect(labelsAfter(['web'], 'partner', 'remove')).toBeNull();
    expect(labelProblem(' ')).toBe('Type a label.');
    expect(labelProblem('x'.repeat(101))).toBe('A label is at most 100 characters.');
    expect(labelProblem('partner')).toBeNull();
  });
});

describe('the BFF checks', () => {
  it('passes a new contract’s own fields and refuses anything else, naming it', () => {
    const body = { slug: 'checkout', name: 'Checkout', project: 'petstore', version_policy: 'every-version', labels: ['web'], input: 'curl x' };
    expect(pickCreateBody(body)).toEqual({ ok: true, value: body });
    expect(pickCreateBody({ ...body, tenant: 'other' })).toEqual({ ok: false, error: 'tenant is not a field of a new contract.' });
    expect(pickCreateBody({ ...body, slug: 'check' })).toMatchObject({ ok: false, error: expect.stringContaining('slug:') });
    expect(pickCreateBody({ ...body, name: ' ' })).toEqual({ ok: false, error: 'name is required.' });
    expect(pickCreateBody({ ...body, labels: [1] })).toEqual({ ok: false, error: 'labels must be a list of text.' });
    expect(pickCreateBody({ ...body, cases: ['x'] })).toEqual({ ok: false, error: 'cases must be a list of objects.' });
    expect(pickCreateBody({ ...body, cases: Array.from({ length: 501 }, () => ({})) })).toEqual({
      ok: false,
      error: 'A contract holds at most 500 cases.',
    });
    expect(pickCreateBody([])).toEqual({ ok: false, error: 'The request must be a JSON object.' });
    // REST's own create body (from the recorded dry run) passes as it is.
    expect(pickCreateBody(plan('plan-create').create)).toMatchObject({ ok: true });
  });

  it('lets the list change labels, and run with an optional version', () => {
    // The Label action sends `labels` alone, through the contract's settings check (SCT-6.4).
    expect(pickSettingsBody({ labels: ['web', 'partner'] })).toEqual({ ok: true, value: { labels: ['web', 'partner'] } });
    expect(pickSettingsBody({ labels: ['web'], slug: 'x' })).toEqual({ ok: false, error: 'slug is not a setting of a contract.' });
    expect(pickSettingsBody({ labels: [''] })).toMatchObject({ ok: false });
    expect(pickSettingsBody({ labels: Array.from({ length: 51 }, (_, i) => `l${i}`) })).toEqual({
      ok: false,
      error: 'A contract carries at most 50 labels.',
    });
    expect(pickRunBody(null)).toEqual({ ok: true, value: {} });
    expect(pickRunBody({ version: ' 3.1.0 ' })).toEqual({ ok: true, value: { version: '3.1.0' } });
    expect(pickRunBody({ version: '' })).toEqual({ ok: true, value: {} });
    expect(pickRunBody({ profile: 'strict' })).toEqual({ ok: true, value: { profile: 'strict' } });
    expect(pickRunBody({ version: '1.0.0', profile: '' })).toEqual({ ok: true, value: { version: '1.0.0' } });
    expect(pickRunBody({ profile: 'loose' })).toEqual({ ok: false, error: 'profile must be strict, balanced or lenient.' });
    expect(pickRunBody({ cases: [] })).toEqual({ ok: false, error: 'cases is not a field of a run.' });
  });

  it('reads an import’s query: dry run, message and the revision hash', () => {
    const hash = 'a'.repeat(64);
    expect(pickImportQuery(new URLSearchParams(`dry_run=1&message=Sync&ifMatch=${hash}`))).toEqual({
      ok: true,
      value: { query: 'dry_run=true&message=Sync', ifMatch: hash },
    });
    expect(pickImportQuery(new URLSearchParams(''))).toEqual({ ok: true, value: { query: '', ifMatch: null } });
    expect(pickImportQuery(new URLSearchParams('dry_run=yes'))).toEqual({ ok: false, error: 'dry_run must be 1.' });
    expect(pickImportQuery(new URLSearchParams('commit=abc'))).toEqual({ ok: false, error: 'commit is not a parameter of an import.' });
    expect(pickImportQuery(new URLSearchParams('ifMatch=nope'))).toEqual({ ok: false, error: 'ifMatch must be a revision hash.' });
    expect(pickImportQuery(new URLSearchParams(`message=${'m'.repeat(901)}`))).toEqual({
      ok: false,
      error: 'message is at most 900 characters.',
    });
  });
});

describe('the BFF writes, replaying recorded answers', () => {
  it('creates a contract and passes the answer through', async () => {
    const { call, asked } = replay(recorded.create);
    const answer = await createContract(call, { slug: 'checkout', name: 'Checkout flow', project: 'petstore' });
    expect(asked).toEqual([{ method: 'POST', path: 'contracts', body: { slug: 'checkout', name: 'Checkout flow', project: 'petstore' } }]);
    expect(answer.status).toBe(201);
    expect(answer.body).toMatchObject({ success: true, contract: { slug: 'checkout' }, revision_created: true });
  });

  it('runs, labels, deletes and restores on the contract’s own path', async () => {
    let replayed = replay(recorded.run);
    expect((await startRun(replayed.call, 'checkout', { version: '1.0.0' })).status).toBe(201);
    expect(replayed.asked[0]).toEqual({ method: 'POST', path: 'contracts/checkout/runs', body: { version: '1.0.0' } });

    replayed = replay(recorded.label);
    expect((await updateSettings(replayed.call, 'fraud-checks', { labels: ['partner'] })).body).toMatchObject({
      success: true,
      contract: { labels: ['partner'] },
    });
    expect(replayed.asked[0]).toEqual({ method: 'PATCH', path: 'contracts/fraud-checks', body: { labels: ['partner'] } });

    replayed = replay(recorded.delete);
    expect((await deleteContract(replayed.call, 'fraud-checks')).body).toMatchObject({ success: true, deleted_by_label: 'ada@example.com' });
    expect(replayed.asked[0]).toMatchObject({ method: 'DELETE', path: 'contracts/fraud-checks' });

    replayed = replay(recorded.restore);
    const id = (recorded.delete.body as { id: string }).id;
    expect((await restoreContract(replayed.call, id)).body).toMatchObject({ success: true, deleted_at: null });
    expect(replayed.asked[0]).toMatchObject({ method: 'POST', path: `contracts/${id}/restore` });
  });

  it('answers 503 when REST cannot be reached, and REST’s refusal otherwise', async () => {
    expect(await createContract(replay(null).call, {})).toEqual({
      status: 503,
      body: { success: false, error: expect.stringContaining('apiome-rest not reachable') },
    });
    const refused = await deleteContract(
      replay({ status: 404, body: { detail: { code: 'contracts-contract-not-found', message: 'No contract' } } }).call,
      'x',
    );
    expect(refused).toEqual({ status: 404, body: { success: false, error: 'No contract', code: 'contracts-contract-not-found' } });
  });
});
