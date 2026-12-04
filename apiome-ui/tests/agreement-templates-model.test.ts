/**
 * @jest-environment node
 */
/**
 * The Contract Template Library model and BFF — CAG-1.3 (#6977): the helpers the screens use, the
 * checks of a body before REST is called, and what reaches apiome-rest.
 */

import {
  AGREEMENT_TEMPLATES_ROUTE,
  countOf,
  isTemplateId,
  legalParagraphs,
  missingValues,
  pickInstantiateBody,
  pickLegalTextPatch,
  pickTemplateCreateBody,
  requiredPlaceholders,
  templateFacts,
  variablesToSend,
  type AgreementTemplate,
} from '../lib/agreement-templates';
import {
  agreementRefusal,
  createTemplate,
  instantiateTemplate,
  listTemplates,
  saveLegalText,
} from '../lib/agreements-proxy';
import type { RestCall } from '../lib/contracts-proxy';

const TEMPLATE_ID = 'c4a90000-0000-4000-8000-000000000001';
const AGREEMENT_ID = '00000000-0000-4000-8000-000000000001';

const TEMPLATE: AgreementTemplate = {
  id: TEMPLATE_ID,
  builtin: true,
  name: 'Standard API Agreement',
  category: 'api',
  title: '{{provider_name}} ↔ {{consumer_name}}',
  parties: [],
  terms: [],
  placeholders: [
    { name: 'provider_name', label: 'Provider name' },
    { name: 'consumer_name', label: 'Consumer name', default: '' },
    { name: 'api_name', label: 'API name', default: 'the API' },
  ],
};

/** A REST double that records its calls and answers `answer`. */
function rest(answer: { status: number; body: unknown } | null) {
  const calls: { method: string; path: string; body: unknown; headers: unknown }[] = [];
  const call: RestCall = async (method, path, body, headers) => {
    calls.push({ method, path, body, headers });
    return answer;
  };
  return { call, calls };
}

describe('the helpers', () => {
  it('knows the gallery route and template ids', () => {
    expect(AGREEMENT_TEMPLATES_ROUTE).toBe('/ade/dashboard/agreements/templates');
    expect(isTemplateId(TEMPLATE_ID)).toBe(true);
    expect(isTemplateId('../agreements')).toBe(false);
  });

  it('treats a placeholder with a blank default as required', () => {
    expect(requiredPlaceholders(TEMPLATE).map((p) => p.name)).toEqual([
      'provider_name',
      'consumer_name',
    ]);
    expect(missingValues(TEMPLATE, { provider_name: ' Acme ', consumer_name: '  ' })).toEqual([
      'consumer_name',
    ]);
  });

  it('sends trimmed values and leaves blanks to the defaults', () => {
    expect(variablesToSend({ provider_name: ' Acme ', api_name: ' ' })).toEqual({
      provider_name: 'Acme',
    });
  });

  it('counts with the right noun and builds the card facts', () => {
    expect(countOf(1, 'clause')).toBe('1 clause');
    expect(countOf(0, 'template')).toBe('0 templates');
    expect(templateFacts(TEMPLATE)).toBe('0 clauses · 2 fields to fill in');
    expect(templateFacts({ ...TEMPLATE, placeholders: [] })).toBe('0 clauses · nothing to fill in');
  });

  it('splits legal text on blank lines', () => {
    expect(legalParagraphs('1. A\nstill A\n\n  \n2. B  \n\n')).toEqual(['1. A\nstill A', '2. B']);
    expect(legalParagraphs(null)).toEqual([]);
  });
});

describe('pickInstantiateBody', () => {
  it('keeps the variables, a non-blank title and the dates', () => {
    expect(
      pickInstantiateBody({
        variables: { provider_name: 'Acme' },
        title: ' T ',
        effective_start: '2027-01-01',
        effective_end: '',
      }),
    ).toEqual({
      ok: true,
      body: { variables: { provider_name: 'Acme' }, title: 'T', effective_start: '2027-01-01' },
    });
    expect(pickInstantiateBody({})).toEqual({ ok: true, body: {} });
  });

  it.each([
    [null, 'Send a JSON object.'],
    [{ parties: [] }, "parties is not a field of a template's draft."],
    [{ variables: [] }, 'variables must be an object.'],
    [{ variables: { 'Bad-Name': 'x' } }, 'Bad-Name is not a placeholder name.'],
    [{ variables: { a: 1 } }, 'a must be text of at most 500 characters.'],
    [{ variables: { a: 'x'.repeat(501) } }, 'a must be text of at most 500 characters.'],
    [{ title: 'x'.repeat(201) }, 'title must be text of at most 200 characters.'],
    [{ effective_start: '01/01/2027' }, 'effective_start must be a date (YYYY-MM-DD).'],
  ])('refuses %j', (body, error) => {
    expect(pickInstantiateBody(body)).toEqual({ ok: false, error });
  });
});

describe('pickTemplateCreateBody', () => {
  it('keeps what Save as template sends', () => {
    expect(
      pickTemplateCreateBody({
        name: ' Ours ',
        category: 'partner',
        summary: ' ',
        source_agreement_id: AGREEMENT_ID,
        replace_party_names: true,
      }),
    ).toEqual({
      ok: true,
      body: {
        name: 'Ours',
        category: 'partner',
        source_agreement_id: AGREEMENT_ID,
        replace_party_names: true,
      },
    });
  });

  it.each([
    [{ name: 'X', source_agreement_id: AGREEMENT_ID, content: {} }, 'content is not a field of a template.'],
    [{ name: ' ', source_agreement_id: AGREEMENT_ID }, 'name must be 1 to 120 characters.'],
    [{ name: 'X', category: 'legal', source_agreement_id: AGREEMENT_ID }, 'category is not a template category.'],
    [{ name: 'X', summary: 5, source_agreement_id: AGREEMENT_ID }, 'summary must be text of at most 1000 characters.'],
    [{ name: 'X' }, 'source_agreement_id must be an agreement id.'],
    [{ name: 'X', source_agreement_id: AGREEMENT_ID, replace_party_names: 'yes' }, 'replace_party_names must be true or false.'],
  ])('refuses %j', (body, error) => {
    expect(pickTemplateCreateBody(body)).toEqual({ ok: false, error });
  });
});

describe('pickLegalTextPatch', () => {
  it('keeps the text and version; blank text clears it', () => {
    expect(pickLegalTextPatch({ legal_text: '1. A', version: 2 })).toEqual({
      ok: true,
      legalText: '1. A',
      version: 2,
    });
    expect(pickLegalTextPatch({ legal_text: '  ' })).toEqual({
      ok: true,
      legalText: null,
      version: null,
    });
    expect(pickLegalTextPatch({ legal_text: null, version: null })).toMatchObject({
      ok: true,
      legalText: null,
    });
  });

  it.each([
    [{ legal_text: 'x', terms: [] }, 'terms is not a field of a legal text save.'],
    [{ legal_text: 5 }, 'legal_text must be text or null.'],
    [{ legal_text: 'x'.repeat(100_001) }, 'The legal text holds at most 100000 characters.'],
    [{ legal_text: 'x', version: 0 }, 'version must be a positive whole number.'],
  ])('refuses %j', (body, error) => {
    expect(pickLegalTextPatch(body)).toEqual({ ok: false, error });
  });
});

describe('the calls', () => {
  it('lists, saves, instantiates and patches the legal text at the right REST paths', async () => {
    const { call, calls } = rest({ status: 200, body: { items: [] } });
    expect(await listTemplates(call)).toEqual({ status: 200, body: { success: true, items: [] } });
    await createTemplate(call, { name: 'X', source_agreement_id: AGREEMENT_ID });
    await instantiateTemplate(call, TEMPLATE_ID, { variables: { a: 'b' } });
    await saveLegalText(call, AGREEMENT_ID, null, 4);
    expect(calls.map((c) => `${c.method} ${c.path}`)).toEqual([
      'GET agreement-templates',
      'POST agreement-templates',
      `POST agreement-templates/${TEMPLATE_ID}/instantiate`,
      `PATCH agreements/${AGREEMENT_ID}`,
    ]);
    expect(calls[2].body).toEqual({ variables: { a: 'b' } });
    expect(calls[3].body).toEqual({ legal_text: null });
    expect(calls[3].headers).toEqual({ 'If-Match': '"v4"' });
  });

  it('passes the placeholder names of a refused draft through', async () => {
    const { call } = rest({
      status: 422,
      body: {
        detail: { code: 'missing_variables', message: 'Fill in: Consumer name.', names: ['consumer_name'] },
      },
    });
    expect(await instantiateTemplate(call, TEMPLATE_ID, {})).toEqual({
      status: 422,
      body: {
        success: false,
        error: 'Fill in: Consumer name.',
        code: 'missing_variables',
        names: ['consumer_name'],
      },
    });
  });

  it('reads the first message of a validation list', () => {
    expect(
      agreementRefusal(422, {
        detail: [{ msg: 'Value error, party names must be unique within an agreement' }],
      }).body,
    ).toEqual({ success: false, error: 'party names must be unique within an agreement' });
  });

  it('answers 503 when REST cannot be reached', async () => {
    const { call } = rest(null);
    expect((await listTemplates(call)).status).toBe(503);
  });
});
