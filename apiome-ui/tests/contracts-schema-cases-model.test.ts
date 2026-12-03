/**
 * The model of schema cases in the workspace — SCT-9.8 (#7483).
 *
 * `lib/contracts-schema-case.ts` and what `contracts-detail.ts` / `contracts-runs.ts` do with a case of
 * `kind: schema`, over REST answers recorded from the real routes
 * (`tests/fixtures/contracts-schema-answers.json`, see
 * `apiome-rest/tests/test_contract_schema_ui_answers_db.py`).
 */

import recorded from './fixtures/contracts-schema-answers.json';
import type { CheckReport } from '../lib/contracts-check';
import {
  addedCaseName,
  caseChanges,
  caseEditing,
  caseRows,
  duplicateOf,
  filterCases,
  newCaseBody,
  pickCaseUpdate,
  readRunCases,
  revisionDiff,
  type CaseAdvice,
  type CaseForm,
  type ContractCase,
} from '../lib/contracts-detail';
import { groupRunCases, readRunDetail, runCaseRows } from '../lib/contracts-runs';
import { caseSchema, entrySchema, missingSchema, payloadBody, payloadForm, schemaEntryOf } from '../lib/contracts-schema-case';

const CASES = recorded.cases.body.items as unknown as ContractCase[];
const [READ, ORDER, TEXT_TOTAL, NO_ID] = CASES;
const NO_ADVICE = new Map<string, CaseAdvice>();
const report = (name: 'run-failed' | 'run-missing' | 'run-unchecked'): CheckReport => readRunDetail(recorded[name].body)!.report!;

describe('the payload document', () => {
  it('reads a stored payload into the form, and a body of bytes into none', () => {
    expect(payloadForm(ORDER.payload!)).toEqual({ schema: 'Order', payload: '{\n  "id": 1,\n  "total": 12.5\n}' });
    expect(payloadForm({ schema: 'Order', body: { text: 'id=1' } })).toEqual({ schema: 'Order', payload: 'id=1' });
    expect(payloadForm({ schema: 'Order', body: { json: null } })).toEqual({ schema: 'Order', payload: 'null' });
    for (const none of [null, {}, { schema: 'Order', body: { base64: 'AA==' } }]) expect(payloadForm(none)).toBeNull();
  });

  it('writes JSON as a value, keeps a text body as text, and keeps the content type', () => {
    expect(payloadBody('{"id": 1}')).toEqual({ body: { json: { id: 1 } }, problem: null });
    expect(payloadBody('id=2', { text: 'id=1' })).toEqual({ body: { text: 'id=2' }, problem: null });
    expect(payloadBody('2', { contentType: 'application/json', json: 1 }).body).toEqual({ contentType: 'application/json', json: 2 });
    expect(payloadBody('  ').problem).toBe('Type a payload.');
    expect(payloadBody('{nope').problem).toMatch(/^The payload is not JSON: /);
  });

  it('names the schema of a schema case only', () => {
    expect(caseSchema(ORDER)).toBe('Order');
    expect(caseSchema(READ)).toBeNull();
  });
});

describe('the case editor', () => {
  const NEW: CaseForm = { ...caseEditing(null).form, kind: 'schema', name: ' Two lines ', schema: 'Order', payload: '{"id": 1}', tags: 'order' };

  it('starts a new case on a request or response', () => {
    expect(caseEditing(null)).toMatchObject({ formed: true, form: { kind: 'exchange', schema: '', payload: '' } });
  });

  it('builds a new schema case, with its name and expectation in the payload document', () => {
    expect(newCaseBody({ ...NEW, expect: 'invalid' })).toEqual({
      ok: true,
      body: { kind: 'schema', payload: { name: 'Two lines', schema: 'Order', body: { json: { id: 1 } }, expect: 'invalid' }, tags: ['order'] },
    });
    expect(newCaseBody({ ...NEW, name: '', schema: '', payload: '' })).toEqual({
      ok: false,
      problems: ['Name the case.', 'Choose a schema.', 'Type a payload.'],
    });
  });

  it('opens a stored one as its form and sends only what changed', () => {
    const { form, formed } = caseEditing(ORDER);
    expect(formed).toBe(true);
    expect(form).toMatchObject({ kind: 'schema', name: 'One order', schema: 'Order', expect: 'valid', tags: 'order' });
    expect(caseChanges(ORDER, form, formed)).toEqual({ ok: true, body: null });
    expect(caseChanges(ORDER, { ...form, name: 'Renamed', expect: 'invalid' }, formed)).toEqual({ ok: true, body: { name: 'Renamed', expect: 'invalid' } });
    expect(caseChanges(ORDER, { ...form, payload: '{"id": 2}' }, formed)).toEqual({
      ok: true,
      body: { payload: { schema: 'Order', body: { json: { id: 2 } } } },
    });
    expect(caseChanges(ORDER, { ...form, schema: '', payload: '{' }, formed)).toMatchObject({ ok: false });
    expect(caseChanges(ORDER, { ...form, schema: 'Orders' }, formed)).toMatchObject({ body: { payload: { schema: 'Orders' } } });
  });

  it('renames a payload kept as bytes without sending it', () => {
    const bytes: ContractCase = { ...ORDER, payload: { ...ORDER.payload, body: { base64: 'AA==' } } };
    const { form, formed } = caseEditing(bytes);
    expect(formed).toBe(false);
    expect(form.schema).toBe('Order');
    expect(caseChanges(bytes, { ...form, name: 'Bytes' }, formed)).toEqual({ ok: true, body: { name: 'Bytes' } });
  });

  it('duplicates one under a new name, and reads the name where it is kept', () => {
    const copy = duplicateOf(NO_ID, []);
    expect(copy).toEqual({
      kind: 'schema',
      payload: { ...NO_ID.payload, name: 'An order without an id (copy)' },
      tags: [],
      enabled: true,
    });
    expect(addedCaseName(copy)).toBe('An order without an id (copy)');
    expect(addedCaseName(duplicateOf(READ, []))).toBe('Read an order (copy)');
  });

  it('lets the BFF pass a payload object, and nothing else under that name', () => {
    expect(pickCaseUpdate({ payload: { schema: 'Order', body: { json: 1 } } })).toMatchObject({ ok: true });
    for (const payload of ['x', null, []]) expect(pickCaseUpdate({ payload })).toEqual({ ok: false, error: 'payload must be an object.' });
  });

  it('shows a changed payload in a revision’s diff, without the document’s format', () => {
    const stored = (json: unknown) => ({ name: 'One order', kind: 'schema', expect: 'valid', exchange: { format: 'f', schema: 'Order', body: { json } } });
    const text = revisionDiff([stored({ id: 1 })], [stored({ id: 2 })]).lines.map((line) => line.text).join('\n');
    expect(text).toContain('body.json.id: 1');
    expect(text).toContain('body.json.id: 2');
    expect(text).not.toContain('format');
  });
});

describe('the Cases table', () => {
  it('shows the schema where the others show their operation, and filters by kind', () => {
    const rows = caseRows(CASES, readRunCases(recorded['run-failed'].body), NO_ADVICE);
    expect(rows.map((row) => row.schema)).toEqual([null, 'Order', 'Order', 'Order']);
    expect(rows.map((row) => row.unresolved)).toEqual([null, null, null, null]);
    expect(rows.map((row) => row.verdict.label)).toEqual(['Passed', 'Passed', 'Failed · 1 error', 'Passed · rejected as expected']);
    expect(rows[0].operation?.operationId).toBe('getOrder');
    const names = (kind: Parameters<typeof filterCases>[3], search = '') => filterCases(rows, 'all', search, kind).map((row) => row.item.name);
    expect(names('schema')).toEqual(['One order', 'A total as text', 'An order without an id']);
    expect(names('exchange')).toEqual(['Read an order']);
    expect(names('trace')).toEqual([]);
    expect(names('schema', 'text')).toEqual(['A total as text']);
    // The search box finds a schema by its name.
    expect(filterCases([{ ...rows[1], schema: 'Invoice' }], 'all', 'invoice')).toHaveLength(1);
  });

  it('says a schema the version does not have — from a run, and from a newer write', () => {
    const run = readRunCases(recorded['run-missing'].body);
    const rows = caseRows(CASES, run, NO_ADVICE);
    expect(rows[1].unresolved).toBe("this version has no schema 'Order'; did you mean 'Orders', 'OrderLine'?");
    // A negative case is not "accepted": there was no schema to reject it.
    expect(rows.slice(1).map((row) => row.verdict.label)).toEqual(Array(3).fill('Failed · schema missing'));
    const advice = new Map((recorded['case-absent'].body.advice.cases as unknown as CaseAdvice[]).map((entry) => [entry.id!, entry]));
    const advised = caseRows(CASES, null, advice);
    expect(advised[1].unresolved).toBeNull();
    expect(advised[2]).toMatchObject({ unresolved: expect.stringContaining("no schema 'Ordr'"), verdict: { label: 'Not run yet' } });
  });
});

describe('a run', () => {
  it('groups schema cases by schema, the group with the worst case first', () => {
    const groups = groupRunCases(runCaseRows(report('run-failed')));
    expect(groups.map((group) => [group.title, group.tally, group.missing])).toEqual([
      ['Schema Order', '1 of 3 failed', false],
      ['Requests, responses and traces', '1 passed', false],
    ]);
    expect(groups[0].rows.map((row) => row.name)).toEqual(['A total as text', 'One order', 'An order without an id']);
    expect(groups[0].rows.map((row) => row.findings)).toEqual(['1 error', '—', 'rejected as expected']);
  });

  it('leaves a run without schema cases in one group, in its order', () => {
    const rows = runCaseRows(report('run-failed')).filter((row) => row.schema === null);
    expect(groupRunCases(rows)).toMatchObject([{ schema: null, rows }]);
    expect(groupRunCases([])).toEqual([]);
  });

  it('marks a schema the version lost, with the names it has', () => {
    const missing = report('run-missing');
    expect(groupRunCases(runCaseRows(missing))[0]).toMatchObject({ title: 'Schema Order', tally: '3 of 3 failed', missing: true });
    expect(runCaseRows(missing)[0].findings).toBe('schema not in this version');
    expect(missingSchema(missing.entries[1].findings)?.names).toEqual(['OrderLine', 'Orders']);
    expect(missingSchema(missing.entries[0].findings)).toBeNull();
    // A case that names its schema by pointer gets no names.
    expect(missingSchema([{ ...missing.entries[1].findings[0], expected: undefined }])?.names).toEqual([]);
  });

  it('reads an entry as the payload test does, and a payload that could not be checked', () => {
    const { entries } = report('run-unchecked');
    expect(runCaseRows(report('run-unchecked'))[0]).toMatchObject({ schema: 'Order', findings: '1 part unchecked' });
    expect(schemaEntryOf(entries[0], { profile: 'strict', mode: 'consumer' })).toMatchObject({
      verdict: 'unchecked',
      profile: 'strict',
      mode: 'consumer',
      target: { name: 'Order' },
    });
    expect(schemaEntryOf(report('run-failed').entries[0], { profile: 'strict', mode: 'provider' })).toBeNull();
    expect(entrySchema({ ...entries[0], schema: { name: null, pointer: '/paths/x' } })).toBe('/paths/x');
  });
});

it('every recorded schema case keeps the fields the editor reads', () => {
  for (const item of [ORDER, TEXT_TOTAL, NO_ID]) expect(caseEditing(item).formed).toBe(true);
});
