/**
 * **Serve pacts as a mock** — the dialog's model (PFX-9.7, #7325).
 *
 * The choices offered, the stub's name (the same as REST's and the CLI's), the body sent, the
 * proxy's checks (every refusal names what is wrong), the answer read back, the landing's link, and
 * **The same, from anywhere** (`apiome pact stub` and the REST `PUT`).
 */

import { pactCommandSurfaces } from '../lib/pact-commands';
import {
  NO_SPEC_MOCK,
  defaultStubName,
  pickStubBody,
  readStubAnswer,
  sourceToken,
  stubBody,
  stubChoices,
  stubCommandAction,
  stubDialogRoute,
  stubExample,
  stubHeadline,
  stubPathPreview,
  stubRestPath,
} from '../lib/pact-stub';
import { STUB_ANSWER } from './fixtures/pact-stub-answer';

describe('the choices and the name', () => {
  it('offers main, the page consumer version and each environment, main first', () => {
    const choices = stubChoices({
      consumer: 'Orders UI',
      consumerVersion: '3.4.0',
      environments: ['production'],
    });
    expect(choices.map((choice) => choice.label)).toEqual([
      'All consumers · latest on main',
      'Orders UI · 3.4.0',
      'Whatever is deployed to production',
      'Whatever is deployed anywhere',
    ]);
    expect(
      stubChoices({ consumer: 'Orders UI', consumerVersion: ' ', environments: [] }).map(
        (c) => c.id,
      ),
    ).toEqual(['main', 'deployed']);
  });

  it('names a stub as REST and the CLI do', () => {
    expect(defaultStubName([{ kind: 'main' }])).toBe('main');
    expect(defaultStubName([{ kind: 'main' }, { kind: 'deployed', environment: 'Prod EU' }])).toBe(
      'main-deployed-prod-eu',
    );
    expect(defaultStubName([{ kind: 'version', consumer: 'Orders UI', version: '3.4.0' }])).toBe(
      'orders-ui-3-4-0',
    );
    expect(defaultStubName([{ kind: 'version', consumer: '???', version: '!' }])).toBe('stub');
    expect(
      defaultStubName([{ kind: 'version', consumer: 'a'.repeat(100), version: '1' }]).length,
    ).toBeLessThanOrEqual(63);
    expect(sourceToken({ kind: 'deployed' })).toBe('deployed');
    expect(sourceToken({ kind: 'deployed', environment: 'production' })).toBe(
      'deployed:production',
    );
    expect(sourceToken({ kind: 'version', consumer: 'Orders UI', version: '3.4.0' })).toBe(
      'Orders UI@3.4.0',
    );
    expect(stubPathPreview('Billing Service', 'main')).toBe('…/~pacts/billing-service/main');
    expect(stubPathPreview('', 'main')).toBe('…/~pacts/<provider>/main');
  });
});

describe('the body', () => {
  it('answers from the page mock, or refuses without one', () => {
    expect(
      stubBody({
        source: { kind: 'main' },
        fallback: 'spec',
        project: 'billing-api',
        version: '2.7.0',
      }),
    ).toEqual({
      ok: true,
      value: {
        sources: [{ kind: 'main' }],
        fallback: 'spec',
        fallback_mock: { project: 'billing-api', version: '2.7.0' },
      },
    });
    expect(
      stubBody({ source: { kind: 'main' }, fallback: 'spec', project: '', version: '' }),
    ).toEqual({ ok: false, error: NO_SPEC_MOCK });
    expect(
      stubBody({ source: { kind: 'main' }, fallback: 'not-implemented', project: '', version: '' }),
    ).toEqual({
      ok: true,
      value: { sources: [{ kind: 'main' }], fallback: 'not-implemented' },
    });
  });
});

describe('the proxy checks', () => {
  it('passes a good body through', () => {
    const body = {
      sources: [
        { kind: 'main' },
        { kind: 'deployed', environment: 'production' },
        { kind: 'version', consumer: 'A', version: '1' },
      ],
      fallback: 'spec',
      fallback_mock: { project: 'p', version: '1' },
    };
    expect(pickStubBody(body)).toEqual({ ok: true, value: body });
    expect(
      pickStubBody({
        sources: [{ kind: 'deployed', environment: null }],
        fallback: 'not-implemented',
      }),
    ).toEqual({
      ok: true,
      value: { sources: [{ kind: 'deployed' }], fallback: 'not-implemented' },
    });
  });

  it.each([
    [null, 'The body must be a JSON object.'],
    [{ sources: [{ kind: 'main' }], fallback: 'spec', extra: 1 }, 'Unsupported field extra.'],
    [{ sources: [], fallback: 'spec' }, 'sources must list 1 to 10 sources.'],
    [
      { sources: Array(11).fill({ kind: 'main' }), fallback: 'spec' },
      'sources must list 1 to 10 sources.',
    ],
    [{ sources: ['main'], fallback: 'spec' }, 'Source 1 must be an object.'],
    [
      { sources: [{ kind: 'tag' }], fallback: 'spec' },
      'Source 1: kind must be one of main, deployed, version.',
    ],
    [
      { sources: [{ kind: 'main', environment: 'x' }], fallback: 'spec' },
      'Source 1: a main source does not take environment.',
    ],
    [
      { sources: [{ kind: 'version', consumer: 'A' }], fallback: 'spec' },
      'Source 1: the version is missing.',
    ],
    [
      { sources: [{ kind: 'deployed', environment: 'x'.repeat(201) }], fallback: 'spec' },
      'Source 1: the environment is longer than 200 characters.',
    ],
    [
      { sources: [{ kind: 'main' }], fallback: 'proxy' },
      'fallback must be one of spec, not-implemented.',
    ],
    [
      { sources: [{ kind: 'main' }], fallback: 'spec', fallback_mock: { project: 'p' } },
      'The fallback version is missing.',
    ],
    [
      {
        sources: [{ kind: 'main' }],
        fallback: 'spec',
        fallback_mock: { project: 'p', version: '1', x: 1 },
      },
      'fallback_mock must be { project, version }.',
    ],
  ])('refuses %j by name', (raw, error) => {
    expect(pickStubBody(raw)).toEqual({ ok: false, error });
  });

  it('checks the path', () => {
    expect(stubRestPath('Billing Service', 'main')).toEqual({
      ok: true,
      value: '/pact-stubs/Billing%20Service/main',
    });
    expect(stubRestPath('', 'main')).toEqual({ ok: false, error: 'The provider is missing.' });
    expect(stubRestPath('x', 'Main')).toEqual({
      ok: false,
      error: 'A stub name is 1–63 lowercase letters, digits and dashes.',
    });
    expect(stubRestPath('x', '../a')).toMatchObject({ ok: false });
  });
});

describe('the answer', () => {
  it('reads what is served and what is not', () => {
    const answer = readStubAnswer(STUB_ANSWER)!;
    expect(answer).toMatchObject({
      name: 'main',
      created: true,
      fallback: 'spec',
      fallbackMock: { project: 'billing-api', version: '2.7.0' },
    });
    expect(answer.pacts).toEqual([
      { consumer: 'Orders UI', consumerVersion: '3.4.0', interactions: 2, sources: ['main'] },
    ]);
    expect(answer.skipped).toEqual([
      {
        what: 'Source deployed',
        reason: 'No consumer version with a pact for this provider is deployed anywhere.',
      },
      {
        what: 'Orders UI 3.4.0 — an invoice was paid',
        reason: 'It is a message, which has no HTTP request to answer.',
      },
    ]);
    expect(stubHeadline(answer)).toBe('Serving 2 interactions from 1 pact.');
    expect(stubExample(answer)).toBe(
      `curl -X GET -H "X-Api-Key: $APIOME_API_KEY" -H 'X-Mock-Scenario: invoice 7'\\''s here' 'https://mock.apiome.dev/acme/~pacts/billing-service/main/invoices/7'`,
    );
    const empty = readStubAnswer({ ...STUB_ANSWER, report: {} })!;
    expect(stubHeadline(empty)).toMatch(/no interaction is served yet/);
    expect(stubExample(empty)).toBeNull();
    expect(readStubAnswer({ name: 'x' })).toBeNull();
    expect(readStubAnswer(null)).toBeNull();
  });
});

describe('the landing link and the command', () => {
  it('opens the dialog on the row', () => {
    expect(
      stubDialogRoute({
        provider: 'Billing Service',
        consumer: 'Orders UI',
        consumerVersion: '3.4.0',
      }),
    ).toBe(
      '/ade/dashboard/pacts/from-mock?stub=open&provider=Billing+Service&consumer=Orders+UI&consumerVersion=3.4.0',
    );
    expect(stubDialogRoute({ provider: 'B', consumer: '', consumerVersion: '' })).toBe(
      '/ade/dashboard/pacts/from-mock?stub=open&provider=B',
    );
  });

  it('is apiome pact stub and the REST PUT', () => {
    const action = stubCommandAction({
      provider: 'Billing Service',
      source: { kind: 'deployed', environment: 'production' },
      fallback: 'spec',
      project: 'billing-api',
      version: '2.7.0',
      tenant: 'acme',
    });
    const surfaces = pactCommandSurfaces(action);
    const flat = (text: string | null) => (text ?? '').replace(/\\\n\s*/g, '');
    const cli = surfaces.find((surface) => surface.id === 'apiome')!;
    expect(flat(cli.text)).toContain(
      "apiome pact stub --provider 'Billing Service' --pacts deployed:production --fallback spec --fallback-mock billing-api/2.7.0",
    );
    const rest = surfaces.find((surface) => surface.id === 'rest')!;
    expect(rest.text).toContain('PUT');
    expect(rest.text).toContain(
      '/v1/tenants/acme/pact-stubs/Billing%20Service/deployed-production',
    );
    const noMock = stubCommandAction({
      provider: '',
      source: { kind: 'main' },
      fallback: 'not-implemented',
      project: '',
      version: '',
    });
    expect(
      flat(pactCommandSurfaces(noMock).find((surface) => surface.id === 'apiome')!.text),
    ).not.toContain('--fallback-mock');
    expect(noMock.rest.body).toEqual({ sources: [{ kind: 'main' }], fallback: 'not-implemented' });
  });
});
