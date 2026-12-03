import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { CheckPayloadPanel } from '../../../src/app/components/contracts/CheckPayloadPanel';
import { PayloadFindings } from '../../../src/app/components/contracts/PayloadFindings';
import { readReport, type ReportEntry } from '../report';

/** The first render of the panel: what a reader is offered (SCT-9.11, #7486). */
const panel = (props: { operation?: { method: string; path: string }; schemas: string[] }) =>
  renderToStaticMarkup(
    createElement(CheckPayloadPanel, {
      coords: { tenantSlug: 'acme', projectSlug: 'pets', versionSlug: '1.0.0' },
      restApiBaseUrl: 'https://rest.example/v1',
      spec: {},
      ...props,
    })
  );

/** One report entry as the panel reads it. */
const entry = (raw: object): ReportEntry => readReport({ verdict: 'failed', exchanges: [raw] })!.entries[0];
const findings = (raw: object) => renderToStaticMarkup(createElement(PayloadFindings, { entry: entry(raw), spec: null }));

describe('what the panel checks against', () => {
  it('offers an operation’s panel both, starting with the operation', () => {
    const html = panel({ operation: { method: 'get', path: '/pets' }, schemas: ['Pet'] });
    expect(html).toContain('This operation');
    expect(html).toContain('A schema');
    expect(html).toContain('Response body');
    expect(html).not.toContain('Choose a schema');
  });

  it('offers the operation only when the version has no schema', () => {
    expect(panel({ operation: { method: 'get', path: '/pets' }, schemas: [] })).not.toContain('A schema');
  });

  it('offers the schemas only without an operation', () => {
    const html = panel({ schemas: ['Order', 'Pet'] });
    expect(html).toContain('aria-label="Check a payload against a schema"');
    expect(html).toContain('<option value="Order">Order</option>');
    expect(html).toContain('Payload (JSON)');
    expect(html).not.toContain('Response body');
    expect(html).not.toContain('This operation');
  });
});

describe('the result of a payload checked against a schema', () => {
  const schema = { index: 0, kind: 'schema', target: { name: 'Pet', pointer: '/components/schemas/Pet' }, unchecked: [] };
  const finding = {
    code: 'payload.schema',
    severity: 'error',
    part: 'body',
    exchangePointer: '/id',
    specPointer: '/components/schemas/Pet/properties/id/type',
    specFragment: { type: 'integer' },
    message: 'expected an integer',
    actual: 'one',
  };

  it('names the schema, groups the findings as the payload and shows the spec it was sent', () => {
    const html = findings({ ...schema, verdict: 'failed', findings: [finding] });
    expect(html).toContain('schema Pet');
    expect(html).toContain('aria-label="Payload"');
    expect(html).toContain('integer');
    expect(html).not.toContain('No operation was checked');
    expect(html).not.toContain('Request · body');
  });

  it('says a payload fits, or why it was not checked', () => {
    expect(findings({ ...schema, verdict: 'passed', findings: [] })).toContain('fits the published spec');
    const unchecked = { ...schema, verdict: 'unchecked', findings: [], reason: 'The payload is not JSON.' };
    expect(findings(unchecked)).toContain('The payload is not JSON.');
  });

  it('still says when an exchange reached no operation', () => {
    expect(findings({ index: 0, verdict: 'unchecked', findings: [], unchecked: [], resolution: {} })).toContain('No operation was checked');
  });
});
