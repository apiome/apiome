/**
 * **Check a payload against a schema** — SCT-9.5 (#7480): the model the Contracts Check page
 * (**Against → A schema**) and the Test bench tab share (`lib/contracts-check-schema.ts`), the
 * address that names a schema check (`lib/contracts-check.ts`) and the picker's options
 * (`schemaTargetOptions`).
 *
 * The answers are the ones apiome-rest gave the CLI for the same payload
 * (`tests/fixtures/contracts-check-schema.json`).
 */

import fixture from './fixtures/contracts-check-schema.json';
import { CHECK_ROUTE, checkRoute, ignoreRule, readCheckQuery } from '../lib/contracts-check';
import {
  MAX_SCHEMA_FILES,
  MISSING_TEXT,
  answerVerdict,
  detectCommand,
  judgedEntry,
  missingProperty,
  missingRequired,
  readSchemaEntry,
  readSuggestions,
  schemaCommandSurfaces,
  schemaExpectation,
  schemaParam,
  schemaRefCandidates,
  schemaSent,
  schemaTargetName,
  schemaSaveBlock,
  schemaTiles,
  suggestionOutcome,
} from '../lib/contracts-check-schema';
import { buildSchemaRef, schemaTargetOptions, selectionForRef } from '../src/app/utils/schema-test-bench';

const failed = readSchemaEntry(fixture.failed.report)!;
const [missing, undeclared, wrongType] = failed.findings;

describe('the address of a schema check', () => {
  it('reads against and schema, and leaves against empty when the address does not say', () => {
    expect(readCheckQuery({})).toMatchObject({ against: '', schema: '' });
    expect(readCheckQuery({ against: 'schema', schema: 'shop.Order', profile: 'strict', mode: 'consumer' })).toMatchObject({
      against: 'schema',
      schema: 'shop.Order',
      profile: 'strict',
      mode: 'consumer',
      problems: [],
    });
    expect(readCheckQuery({ against: 'operation' })).toMatchObject({ against: 'operation' });
  });

  it('says what it could not check against, and falls back to the page’s choice', () => {
    const query = readCheckQuery({ against: 'table' });
    expect(query.against).toBe('');
    expect(query.problems).toEqual(['A payload is checked against an operation or a schema, not “table”.']);
  });

  it('writes against, schema, profile and mode — and no operation or tab for a schema', () => {
    expect(
      checkRoute({ project: 'shop', version: '2.0.0', against: 'schema', schema: 'Order', operation: 'createOrder', profile: 'strict', mode: 'consumer', source: 'paste' }),
    ).toBe('/ade/dashboard/contracts/check?project=shop&version=2.0.0&against=schema&schema=Order&profile=strict&mode=consumer');
    expect(checkRoute({ project: 'shop', version: '2.0.0', against: 'operation', schema: 'Order' })).toBe(
      '/ade/dashboard/contracts/check?project=shop&version=2.0.0&against=operation',
    );
  });

  it('opens an address written before the choice existed as it always did', () => {
    const before = '/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&operation=POST+%2Fpayments&profile=lenient&mode=consumer&source=paste';
    const query = readCheckQuery(Object.fromEntries(new URL(before, 'https://x').searchParams));
    expect(query).toMatchObject({ against: '', schema: '', operation: 'POST /payments', source: 'paste', problems: [] });
    expect(checkRoute(query)).toBe(before);
    expect(checkRoute()).toBe(CHECK_ROUTE);
  });

  it('keeps a schema of the version by its key, and any other by its whole reference', () => {
    expect(schemaParam('project/shop/2.0.0/Order', 'project/shop/2.0.0')).toBe('Order');
    expect(schemaParam('registry/std/v0/primitives/email', 'project/shop/2.0.0')).toBe('registry/std/v0/primitives/email');
    expect(schemaRefCandidates('Order', 'project/shop/2.0.0')).toEqual(['project/shop/2.0.0/Order', 'Order']);
  });
});

describe('the picker’s options', () => {
  const options = schemaTargetOptions({
    refForType: (key) => buildSchemaRef('project', 'payments-api', '3.1.0', key),
    operationBodies: fixture.targets.operation_bodies,
    types: fixture.targets.types,
    registryTypes: [{ ref: 'registry/std/v0/primitives/email', label: 'std/v0/primitives/email' }],
    xmlDocumentRef: 'project/payments-api/3.1.0',
  });

  it('lists operation bodies, component schemas, registry types and the XML document, in that order', () => {
    expect([...options.keys()].map((key) => key.split(':')[0])).toEqual(['op', 'type', 'type', 'registry', 'document']);
    expect(options.get(`type:${fixture.ref}`)).toEqual({ ref: fixture.ref, label: 'Order (record)', source: 'type', name: 'Order' });
  });

  it('finds a reference’s selection, the schema itself before an operation body of it', () => {
    expect(selectionForRef(options, fixture.ref)).toMatchObject({ source: 'type', name: 'Order' });
    expect(selectionForRef(options, 'registry/std/v0/primitives/email')).toMatchObject({ source: 'registry' });
    expect(selectionForRef(options, 'project/payments-api/3.1.0/Nope')).toBeNull();
  });
});

describe('reading the report of a validate answer', () => {
  it('reads the verdict, the schema, how it was judged and the findings', () => {
    expect(failed).toMatchObject({ verdict: 'failed', profile: 'strict', mode: 'provider', target: { name: 'Order', pointer: '/components/schemas/Order' } });
    expect(failed.findings.map((finding) => [finding.code, finding.exchangePointer, finding.keyword])).toEqual([
      ['payload.schema', '/id', 'required'],
      ['payload.undeclared', '/note', undefined],
      ['payload.schema', '/total', 'type'],
    ]);
    expect(schemaTiles(failed)).toEqual({ errors: 3, warnings: 0, unchecked: 0, ignored: 0 });
    expect(schemaTargetName(failed)).toBe('Order');
  });

  it('reads no entry from an answer without a report', () => {
    expect(readSchemaEntry(undefined)).toBeNull();
    expect(readSchemaEntry({ verdict: 'maybe' })).toBeNull();
    expect(judgedEntry(null)).toBeNull();
    expect(judgedEntry({ validated: true })).toBeNull();
  });

  it('reads an unchecked payload with its reason', () => {
    const entry = judgedEntry(fixture.unchecked)!;
    expect(entry.verdict).toBe('unchecked');
    expect(entry.unchecked[0].reason).toMatch(/not valid JSON/);
    expect(schemaTargetName({ ...entry, target: { name: null, pointer: '/a' } })).toBe('/a');
    expect(schemaTargetName({ ...entry, target: { name: null, pointer: null } })).toBe('the schema');
  });

  it('judges every kind of schema: a registry type, and one whose projection constrains nothing', () => {
    expect(judgedEntry(fixture.registry)).toMatchObject({ verdict: 'failed', target: { name: 'email' } });
    // Plain validation found nothing, and still the payload is not passed.
    expect(fixture.heldBack.valid).toBe(true);
    const held = judgedEntry(fixture.heldBack)!;
    expect(held.verdict).toBe('unchecked');
    expect(held.reason).toMatch(/^GraphQL: These source scalar types have no JSON Schema equivalent/);
  });

  it('gives each answer one verdict, for a list of files', () => {
    expect(answerVerdict(fixture.failed)).toBe('failed');
    expect(answerVerdict(fixture.passed)).toBe('passed');
    expect(answerVerdict(fixture.unchecked)).toBe('unchecked');
    expect(answerVerdict(fixture.registry)).toBe('failed');
    expect(answerVerdict(fixture.heldBack)).toBe('unchecked');
    // Without a report, the validation answers.
    expect(answerVerdict({ ok: true, valid: true })).toBe('passed');
    expect(answerVerdict({ ok: true, valid: false })).toBe('failed');
    expect(answerVerdict({ ok: false })).toBe('unchecked');
    expect(answerVerdict({ ok: true, valid: null })).toBe('unchecked');
  });

  it('says which schemas a case cannot be saved against', () => {
    expect(schemaSaveBlock(fixture.registry)).toMatch(/^A registry type belongs to no version/);
    expect(schemaSaveBlock({ schema_ref: 'registry/std/v0/primitives/email' })).toMatch(/^A registry type/);
    expect(schemaSaveBlock(fixture.heldBack)).toMatch(/^Only a payload checked against a schema of the version/);
    expect(schemaSaveBlock(fixture.failed)).toBeNull();
    expect(schemaSaveBlock({})).toBeNull();
  });
});

describe('Spec expects beside You sent', () => {
  it('names the required properties a payload leaves out', () => {
    expect(missingProperty(missing)).toBe('id');
    expect(missingProperty(wrongType)).toBeNull();
    expect(missingRequired(failed)).toEqual(['id']);
    // The pointer names the property when the rule does not.
    expect(missingProperty({ ...missing, expected: undefined, exchangePointer: '/lines/0/a~1b' })).toBe('a/b');
    // An ignored finding is not listed.
    expect(missingRequired({ ...failed, findings: [{ ...missing, ignored: { reason: 'r', rule: 0 } }] })).toEqual([]);
  });

  it('shows a missing property’s own schema, and says it is missing', () => {
    expect(schemaExpectation(missing)).toBe('"id": {\n  "type": "integer"\n}');
    expect(schemaSent(missing)).toBe(MISSING_TEXT);
    // Without the fragment, the types the rule expected.
    expect(schemaExpectation({ ...missing, specFragment: undefined })).toBe('"id": integer');
    expect(schemaExpectation({ ...missing, specFragment: undefined, expected: undefined })).toBe('"id"');
  });

  it('shows a keyword with the property it belongs to, beside the value that was sent', () => {
    expect(schemaExpectation(wrongType)).toBe('"total": {\n  "type": "number",\n  "minimum": 0\n}');
    expect(schemaSent(wrongType)).toBe('"12.50"');
  });

  it('shows the names a schema declares beside an undeclared property, and nothing sent when the report has none', () => {
    expect(schemaExpectation(undeclared)).toBe('Declares id, total');
    expect(schemaExpectation({ ...undeclared, expected: [] })).toBe('Declares no properties');
    expect(schemaSent(undeclared)).toBeNull();
    // Without the names, the schema itself; with neither, nothing. Another rule's list is shown as it is.
    expect(schemaExpectation({ ...undeclared, expected: undefined })).toContain('"properties"');
    expect(schemaExpectation({ ...undeclared, specFragment: undefined, expected: undefined })).toBeNull();
    expect(schemaExpectation({ ...wrongType, specFragment: undefined, expected: ['a', 'b'] })).toBe('[\n  "a",\n  "b"\n]');
    // A fragment apiome-rest cut to text is shown as it is.
    expect(schemaExpectation({ ...wrongType, specFragment: '{"type": "numb…' })).toBe('{"type": "numb…');
  });

  it('builds an ignore rule for this payload, this schema or everywhere', () => {
    expect(ignoreRule(undeclared, 'pointer', null, ' Old clients send it. ', 'Order')).toEqual({ code: 'payload.undeclared', pointer: '/note', reason: 'Old clients send it.' });
    expect(ignoreRule(undeclared, 'schema', null, 'r', 'Order')).toEqual({ code: 'payload.undeclared', schema: 'Order', reason: 'r' });
    expect(ignoreRule(undeclared, 'schema', null, 'r')).toEqual({ code: 'payload.undeclared', reason: 'r' });
    expect(ignoreRule(undeclared, 'everywhere', null, 'r', 'Order')).toEqual({ code: 'payload.undeclared', reason: 'r' });
  });
});

describe('which schema is it? (SCT-9.12)', () => {
  it('reads the suggestions in the order they came', () => {
    const found = readSuggestions(fixture.detected)!;
    expect(found.tried).toBe(4);
    expect(found.schemas.map((item) => item.name)).toEqual(['Order', 'OrderPatch', 'OrderLine', 'Metadata']);
    expect(found.schemas[0]).toEqual({
      name: 'Order',
      ref: 'project/payments-api/3.1.0/shop.Order',
      pointer: '/components/schemas/Order',
      verdict: 'passed',
      errors: 0,
      declared: 2,
      properties: 3,
      acceptsNearlyAnything: false,
      confident: true,
      reason: null,
    });
  });

  it('has none for a check against a schema, and leaves out what it cannot read', () => {
    expect(readSuggestions(fixture.failed)).toBeNull();
    expect(readSuggestions({ suggestions: 'Order' })).toBeNull();
    expect(readSuggestions({ suggestions: { tried: 2, schemas: [null, { name: 'A' }] } })).toEqual({ tried: 2, schemas: [] });
  });

  it('calls only a confident one likely', () => {
    const [order] = readSuggestions(fixture.detected)!.schemas;
    const outcome = (patch: Partial<typeof order>) => suggestionOutcome({ ...order, confident: false, ...patch });
    expect(suggestionOutcome(order)).toEqual({ label: 'Likely', tone: 'ok' });
    expect(outcome({})).toEqual({ label: 'No errors', tone: 'neutral' });
    expect(outcome({ verdict: 'failed', errors: 1 })).toEqual({ label: '1 error', tone: 'danger' });
    expect(outcome({ verdict: 'unchecked' })).toEqual({ label: 'Unchecked', tone: 'warn' });
  });

  it('prints the question as a command', () => {
    expect(detectCommand('project/shop/2.0.0', 'strict', 'consumer')).toBe(
      'apiome schema test --schema project/shop/2.0.0 --payload payload.json --profile strict --mode consumer --detect',
    );
  });
});

describe('the same, from anywhere', () => {
  const state = { ref: 'project/shop/2.0.0/Order', profile: 'strict' as const, mode: 'provider' as const, ignore: [], files: [] };

  it('prints the check as an apiome schema test command, a curl and a pipeline step — never the payload', () => {
    const [apiome, curl, action] = schemaCommandSurfaces(state);
    expect(apiome.text).toBe(
      ['apiome schema test \\', '  --schema project/shop/2.0.0/Order \\', '  --payload payload.json \\', '  --profile strict --mode provider'].join('\n'),
    );
    expect(apiome.notes).toEqual(['Exit 0 passed · 6 failed · 1 unchecked, or the command could not run.']);
    expect(curl.text).toContain('"$APIOME_BASE_URL/v1/tenants/$APIOME_TENANT_ID/schemas/project/shop/2.0.0/Order/validate"');
    expect(curl.text).toContain('-H "Authorization: Bearer $APIOME_API_KEY"');
    expect(curl.notes?.[0]).toBe('validate.json: {"instance":<the contents of payload.json>,"profile":"strict","mode":"provider"}');
    expect(action.text).toContain('apiome schema test --schema project/shop/2.0.0/Order');
    expect(action.text).toContain('--payload payload.json');
    expect(action.text).toContain('--format sarif --out schema-test.sarif');
  });

  it('names the uploaded files, the ignore rules, and what --ignore cannot scope', () => {
    const [apiome, curl] = schemaCommandSurfaces({
      ...state,
      mode: 'consumer',
      files: ['order-1.json', 'order-2.json'],
      ignore: [{ code: 'payload.undeclared', schema: 'Order', reason: "it's fine" }],
    });
    expect(apiome.text).toContain('--payload order-1.json \\\n  --payload order-2.json');
    expect(apiome.text).toContain('--profile strict --mode consumer');
    expect(apiome.text).toContain(`--ignore 'payload.undeclared:it'\\''s fine'`);
    expect(apiome.notes?.join(' ')).toContain('here it ignores the rule everywhere');
    expect(curl.notes?.[0]).toContain('"ignore":[{"code":"payload.undeclared","schema":"Order","reason":"it\'s fine"}]');
  });

  it('names at most five files, falls back for a name a shell would split, and shows a placeholder with no schema', () => {
    const many = schemaCommandSurfaces({ ...state, files: Array.from({ length: 7 }, (_, index) => `p${index}.json`) })[0];
    expect(many.text.match(/--payload/g)).toHaveLength(5);
    expect(many.notes).toContain('Repeat --payload for each of the 7 files.');
    expect(schemaCommandSurfaces({ ...state, files: ['my order.json'] })[0].text).toContain('--payload payload.json');
    expect(schemaCommandSurfaces({ ...state, ref: '' })[0].text).toContain("--schema 'project/<project>/<version>/<schema>'");
    expect(MAX_SCHEMA_FILES).toBe(50);
  });
});
