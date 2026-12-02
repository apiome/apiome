/**
 * **Check a payload** — SCT-6.2 (#7404), `/ade/dashboard/contracts/check`
 * (`docs/mockups/contract-testing/check.html`, Notes → States):
 *
 * * each source: *Request and response* (the form becomes one exchange), *Paste* (detected; raw
 *   text goes to the check as it is) and *Upload* (a HAR capture listed, filtered, chosen);
 * * each result: passed, failed (findings grouped by part, spec beside what was sent, body marks),
 *   unchecked, could not resolve (ambiguous → pick a candidate; no-method → the path's methods),
 *   and a check that could not run (one banner, **Try again**);
 * * a 5,000-entry HAR mounts only the rows on screen;
 * * every disabled action carries its reason;
 * * ignoring a finding and saving a case; a role without `contracts:edit` sees no save;
 * * the address keeps what names the check, never a payload.
 *
 * `A11Y_FIXTURE_DUMP=1` writes the docs-screenshot fixtures `contracts-check`,
 * `contracts-check-result` and `contracts-check-har`.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

const replace = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ replace, push: jest.fn() }) }));
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

/** Monaco as a textarea that still takes markers, so the marks a finding leaves can be read. */
jest.mock('@monaco-editor/react', () => {
  const React = jest.requireActual<typeof import('react')>('react');
  const setModelMarkers = jest.fn();
  function MockMonaco(props: {
    value?: string;
    language?: string;
    options?: { ariaLabel?: string };
    onChange?: (value: string | undefined) => void;
    onMount?: (editor: unknown, monaco: unknown) => void;
  }) {
    const label = props.options?.ariaLabel ?? 'Editor';
    React.useEffect(() => {
      props.onMount?.({ getModel: () => ({ label }) }, { editor: { setModelMarkers } });
      // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);
    return (
      <textarea
        className="ctk-mono ctk-editor__plain"
        aria-label={label}
        data-language={props.language}
        rows={8}
        value={props.value ?? ''}
        onChange={(event) => props.onChange?.(event.target.value)}
      />
    );
  }
  return { __esModule: true, default: MockMonaco, __setModelMarkers: setModelMarkers };
});

import fixture from './fixtures/contracts-check.json';

const loadRevisionDocument = jest.fn();
jest.mock('@/app/utils/revision-document', () => ({
  loadRevisionDocument: (...args: unknown[]) => loadRevisionDocument(...args),
}));

import ContractsCheckClient from '../src/app/components/ade/contractsCheck/ContractsCheckClient';
import { readCheckQuery } from '../lib/contracts-check';
import { countHeaderActions, pageGateViolations } from './helpers/page-gates';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

const { __setModelMarkers: setModelMarkers } = jest.requireMock('@monaco-editor/react') as { __setModelMarkers: jest.Mock };

const AXE_OPTIONS = { rules: { 'color-contrast': { enabled: false }, region: { enabled: false } } };
const EDITOR = { is_admin: false, permissions: ['contracts:view', 'contracts:create', 'contracts:edit'] };
const VIEWER = { is_admin: false, permissions: ['contracts:view'] };
const CHECK = '/api/contracts/check';
const AT = { project: 'payments-api', version: '3.1.0' };

type Answer = { status: number; body: unknown };
let answers: Record<string, () => Answer | Promise<Answer>>;
let calls: { url: string; method: string; body: unknown }[];

/** REST through the proxies: the longest route key the URL starts with answers. */
function installFetch() {
  global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? 'GET', body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined });
    const key = Object.keys(answers)
      .sort((a, b) => b.length - a.length)
      .find((candidate) => url.startsWith(candidate));
    const { status, body } = await (key ? answers[key]() : { status: 404, body: { success: false, error: 'not found' } });
    return { ok: status < 400, status, json: async () => body } as Response;
  }) as unknown as typeof fetch;
}

/** The bodies sent to the check call, oldest first. */
const checks = () => calls.filter((call) => call.url === CHECK).map((call) => call.body as Record<string, unknown>);

/** Answer as a role. */
function as(role: typeof EDITOR) {
  answers['/api/access/permissions/me'] = () => ({ status: 200, body: { success: true, data: role } });
}

/** A HAR capture of `size` entries. */
function har(size: number): string {
  return JSON.stringify({
    log: {
      version: '1.2',
      entries: Array.from({ length: size }, (_, index) => ({
        request: { method: index % 3 === 0 ? 'POST' : 'GET', url: `https://api.acme.dev/v3/payments/${index}` },
        response: { status: index % 5 === 0 ? 404 : 200 },
      })),
    },
  });
}

/** A file whose text reads without a FileReader. */
function file(name: string, text: string): File {
  const made = new File([text], name, { type: 'application/json' });
  Object.defineProperty(made, 'text', { value: async () => text });
  return made;
}

beforeEach(() => {
  replace.mockReset();
  setModelMarkers.mockReset();
  loadRevisionDocument.mockReset();
  loadRevisionDocument.mockResolvedValue({ text: JSON.stringify(fixture.document), sha256: 'x', notModified: false });
  calls = [];
  answers = {
    '/api/projects': () => ({ status: 200, body: { success: true, projects: fixture.projects } }),
    '/api/versions?': () => ({ status: 200, body: { success: true, versions: fixture.versions } }),
    '/api/contracts?': () => ({ status: 200, body: fixture.contracts }),
    '/api/contracts/mobile-checkout/cases': () => ({ status: 200, body: { success: true } }),
    [CHECK]: () => ({ status: 200, body: fixture.failed }),
  };
  as(EDITOR);
  installFetch();
});

const open = (query: Record<string, string> = AT) => render(<ContractsCheckClient query={readCheckQuery(query)} />);

/** Wait for the pickers and the operations of the chosen version. */
async function ready() {
  await waitFor(() => expect(screen.getByTestId('ctk-operation-hint')).toHaveTextContent('3 operations'));
  await screen.findByLabelText('Request body');
}

/** Type the fixture's exchange into the form. */
async function fillForm() {
  await ready();
  fireEvent.change(screen.getByTestId('ctk-method'), { target: { value: 'POST' } });
  fireEvent.change(screen.getByTestId('ctk-url'), { target: { value: fixture.form.url } });
  fireEvent.change(screen.getByTestId('ctk-request-headers'), { target: { value: fixture.form.requestHeaders } });
  fireEvent.change(screen.getByLabelText('Request body'), { target: { value: fixture.form.requestBody } });
  fireEvent.change(screen.getByTestId('ctk-status'), { target: { value: fixture.form.status } });
  fireEvent.change(screen.getByTestId('ctk-response-headers'), { target: { value: fixture.form.responseHeaders } });
  fireEvent.change(screen.getByLabelText('Response body'), { target: { value: fixture.form.responseBody } });
}

/** Press Check and wait for a result (or the error banner). */
async function pressCheck() {
  fireEvent.click(screen.getByTestId('ctk-check'));
  await waitFor(() => expect(screen.queryByTestId('ctk-result-checking')).toBeNull());
}

describe('Check a payload: the page', () => {
  it('opens on the form with the Check tab active, nothing checked, and the reason Check is disabled', async () => {
    const { container } = open();
    await ready();
    const tabs = screen.getByTestId('contracts-tabs');
    expect(within(tabs).getByRole('link', { name: /Check/ })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByTestId('ctk-project')).toHaveValue('payments-api');
    expect(screen.getByTestId('ctk-version')).toHaveValue('3.1.0');
    expect(within(screen.getByTestId('ctk-version')).getByRole('option', { name: '3.1.0 — draft' })).toBeInTheDocument();
    expect(screen.getByTestId('ctk-result-empty')).toHaveTextContent('Paste a request or a response, then Check.');

    // Disabled actions carry their reason: on the control and beside it.
    expect(screen.getByTestId('ctk-check')).toBeDisabled();
    expect(screen.getByTestId('ctk-check')).toHaveAttribute('title', 'Type a request or a response first.');
    expect(screen.getByTestId('ctk-why')).toHaveTextContent('Type a request or a response first.');
    await screen.findByTestId('ctk-save');
    expect(screen.getByTestId('ctk-save')).toBeDisabled();
    expect(screen.getByTestId('ctk-save')).toHaveAttribute('title', 'Check a payload first.');
    expect(screen.getByTestId('ctk-save-why-line')).toHaveTextContent('Check a payload first.');

    const header = container.querySelector('[data-testid="page-header"]')!;
    expect(countHeaderActions(header)).toMatchObject({ primary: 1, secondary: 1 });
    expect(pageGateViolations(container)).toEqual([]);
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('apiome contract check exchange.json');
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('--project payments-api --version 3.1.0');
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    expect(checks()).toEqual([]);
  });

  it('asks for a project and a version before anything else', async () => {
    open({});
    await waitFor(() => expect(within(screen.getByTestId('ctk-project')).getAllByRole('option')).toHaveLength(3));
    expect(screen.getByTestId('ctk-check')).toHaveAttribute('title', 'Choose a project and a version first.');
    expect(screen.getByTestId('ctk-version')).toBeDisabled();
    expect(screen.getByTestId('ctk-version')).toHaveAttribute('title', 'Choose a project first');

    // Choosing a project picks its first version and goes into the address.
    fireEvent.change(screen.getByTestId('ctk-project'), { target: { value: 'payments-api' } });
    await waitFor(() => expect(screen.getByTestId('ctk-version')).toHaveValue('3.1.0'));
    expect(replace).toHaveBeenLastCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0');
  });

  it('starts from the workspace defaults when the address names no strictness or reading (SCT-6.8)', async () => {
    answers['/api/contracts/settings'] = () => ({
      status: 200,
      body: {
        success: true,
        default_profile: 'strict',
        default_mode: 'consumer',
        run_keep_count: 200,
        run_keep_days: 180,
        ignore: [],
        agent_run_start: false,
        gate_policy: 'warn',
        configured: true,
        can_edit: false,
        updated_at: null,
      },
    });
    open({});
    await waitFor(() => expect(screen.getByTestId('ctk-profile-strict')).toHaveAttribute('data-state', 'on'));
    expect(screen.getByTestId('ctk-mode-consumer')).toHaveAttribute('data-state', 'on');
  });

  it('keeps the strictness and reading an address names over the defaults (SCT-6.8)', async () => {
    window.history.pushState({}, '', '/ade/dashboard/contracts/check?profile=lenient&mode=provider');
    try {
      answers['/api/contracts/settings'] = () => {
        throw new Error('the defaults are not needed when the address names both');
      };
      open({ profile: 'lenient', mode: 'provider' });
      await waitFor(() => expect(screen.getByTestId('ctk-profile-lenient')).toHaveAttribute('data-state', 'on'));
      expect(screen.getByTestId('ctk-mode-provider')).toHaveAttribute('data-state', 'on');
    } finally {
      window.history.pushState({}, '', '/');
    }
  });

  it('says what in the address it could not use', async () => {
    open({ project: 'gone', profile: 'harsh' });
    const notices = await screen.findByTestId('ctk-notices');
    await waitFor(() => expect(notices).toHaveTextContent('There is no project called “gone” in this workspace.'));
    expect(notices).toHaveTextContent('There is no strictness called “harsh”');
  });

  it('keeps strictness, reading, operation and tab in the address, and never the payload', async () => {
    open();
    await fillForm();
    fireEvent.click(screen.getByTestId('ctk-profile-strict'));
    fireEvent.click(screen.getByTestId('ctk-mode-consumer'));
    fireEvent.change(screen.getByTestId('ctk-operation'), { target: { value: 'createPayment' } });
    await waitFor(() =>
      expect(replace).toHaveBeenLastCalledWith(
        '/ade/dashboard/contracts/check?project=payments-api&version=3.1.0&operation=createPayment&profile=strict&mode=consumer',
      ),
    );
    for (const [route] of replace.mock.calls) {
      expect(route).not.toContain('acme.dev');
      expect(route).not.toContain('cus_42');
    }
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    expect(screen.getByTestId('ctk-cli')).not.toHaveTextContent('cus_42');
  });

  it('refuses an operation the version does not have, with the reason', async () => {
    open();
    await fillForm();
    fireEvent.change(screen.getByTestId('ctk-operation'), { target: { value: 'nope' } });
    expect(screen.getByTestId('ctk-operation-hint')).toHaveTextContent('This version has no operation called “nope”');
    expect(screen.getByTestId('ctk-check')).toBeDisabled();
    expect(screen.getByTestId('ctk-why')).toHaveTextContent('no operation called “nope”');
  });

  it('says a projects read failed, and reads again', async () => {
    answers['/api/projects'] = () => ({ status: 403, body: { success: false, error: 'Permission denied' } });
    open();
    const banner = await screen.findByTestId('ctk-projects-error');
    expect(banner).toHaveTextContent('Permission denied');
    answers['/api/projects'] = () => ({ status: 200, body: { success: true, projects: fixture.projects } });
    fireEvent.click(within(banner).getByRole('button', { name: 'Try again' }));
    await ready();
    expect(screen.queryByTestId('ctk-projects-error')).toBeNull();
  });
});

describe('Check a payload: Request and response', () => {
  it('lints a JSON body as it is typed, and says why the form cannot be checked', async () => {
    open();
    await ready();
    fireEvent.change(screen.getByTestId('ctk-url'), { target: { value: '/payments' } });
    fireEvent.change(screen.getByTestId('ctk-request-headers'), { target: { value: 'Content-Type: application/json' } });
    fireEvent.change(screen.getByLabelText('Request body'), { target: { value: '{"amount": }' } });
    expect(screen.getByTestId('ctk-request-body-lint')).toHaveTextContent('Not JSON yet: Expected a value (line 1, column 12).');
    expect(screen.getByTestId('ctk-check')).toBeDisabled();
    expect(screen.getByTestId('ctk-why')).toHaveTextContent('The request body is not JSON');
  });

  it('checks the form as one exchange and shows a failed result, findings grouped by part', async () => {
    const { container } = open();
    await fillForm();
    expect(screen.getByTestId('ctk-check')).toBeEnabled();
    expect(screen.queryByTestId('ctk-why')).toBeNull();
    writeA11yFixture('contracts-check', liveMarkup(container.firstElementChild!));
    await pressCheck();

    expect(checks()).toEqual([
      {
        spec: 'project/payments-api/3.1.0',
        exchanges: {
          format: 'apiome.contract.exchange/v1',
          exchanges: [
            expect.objectContaining({
              request: expect.objectContaining({ method: 'POST', url: 'https://api.acme.dev/v3/payments' }),
              response: expect.objectContaining({ status: 201 }),
            }),
          ],
        },
        profile: 'balanced',
        mode: 'provider',
      },
    ]);

    const result = screen.getByTestId('ctk-result');
    expect(within(result).getByTestId('ctk-verdict')).toHaveTextContent('Failed');
    const resolved = within(result).getByTestId('ctk-resolved');
    expect(resolved).toHaveTextContent('/payments');
    expect(resolved).toHaveTextContent('createPayment · matched by path and method');
    expect(within(result).getByTestId('ctk-open-spec')).toHaveAttribute(
      'href',
      '/ade/dashboard/versions?projectId=11111111-1111-4111-8111-111111111111',
    );
    expect(within(result).getByTestId('ctk-tiles')).toHaveTextContent('Errors2Warnings1Unchecked0Ignored0');

    // Grouped by part, the request first; each finding with the spec beside what was sent.
    expect(within(result).getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent)).toEqual([
      'Request · headers',
      'Response · body',
    ]);
    const findings = within(result).getAllByTestId('ctk-finding');
    expect(findings).toHaveLength(3);
    expect(findings[1]).toHaveTextContent('response.body.schema');
    expect(findings[1]).toHaveTextContent('at /response/body/json/amount · spec #/components/schemas/Payment/properties/amount/type');
    expect(findings[1]).toHaveTextContent('Spec expects"amount": { "type": "integer", "minimum": 1 }');
    expect(findings[1]).toHaveTextContent('You sent"1250"');
    expect(within(result).getByTestId('ctk-credentials-note')).toBeInTheDocument();

    // Body findings are marked in the body editor.
    const marked = setModelMarkers.mock.calls.filter(([model, , markers]) => model.label === 'Response body' && markers.length > 0).pop();
    expect(marked?.[1]).toBe('contracts-check');
    expect(marked?.[2]).toEqual([
      expect.objectContaining({ startLineNumber: 4, startColumn: 13, severity: 8 }),
      expect.objectContaining({ startLineNumber: 5, severity: 8 }),
    ]);
    expect(screen.getByTestId('ctk-response-body-marks')).toHaveTextContent('2 findings are marked in this body, on lines 4, 5.');

    // Editing the body drops its marks: they were about the text that was checked.
    expect(await axe(container, AXE_OPTIONS)).toHaveNoViolations();
    writeA11yFixture('contracts-check-result', liveMarkup(container.firstElementChild!));
    fireEvent.change(screen.getByLabelText('Response body'), { target: { value: '{}' } });
    expect(screen.queryByTestId('ctk-response-body-marks')).toBeNull();
  });

  it('shows a passed result', async () => {
    answers[CHECK] = () => ({ status: 200, body: fixture.passed });
    open();
    await ready();
    fireEvent.change(screen.getByTestId('ctk-url'), { target: { value: 'https://api.acme.dev/v3/payments/pay_9f31' } });
    await pressCheck();
    expect(screen.getByTestId('ctk-verdict')).toHaveTextContent('Passed');
    expect(screen.getByTestId('ctk-tiles')).toHaveTextContent('Errors0Warnings0Unchecked0Ignored0');
    expect(screen.getByTestId('ctk-passed')).toHaveTextContent('Every part of the exchange fits getPayment.');
    expect(screen.queryAllByTestId('ctk-finding')).toHaveLength(0);
  });

  it('shows an unchecked result with what was not checked and why', async () => {
    answers[CHECK] = () => ({ status: 200, body: fixture.unchecked });
    open();
    await fillForm();
    await pressCheck();
    expect(screen.getByTestId('ctk-verdict')).toHaveTextContent('Unchecked');
    expect(screen.getByTestId('ctk-tiles')).toHaveTextContent('Unchecked1');
    expect(screen.getByTestId('ctk-unchecked-part')).toHaveTextContent('the request body is application/xml');
    expect(screen.queryByTestId('ctk-passed')).toBeNull();
  });

  it('offers the operations that tie when it could not resolve, and checks again with the one picked', async () => {
    answers[CHECK] = () => ({ status: 200, body: fixture.ambiguous });
    open();
    await ready();
    fireEvent.change(screen.getByTestId('ctk-url'), { target: { value: 'https://api.acme.dev/v3/payments/latest' } });
    await pressCheck();
    const unresolved = screen.getByTestId('ctk-unresolved');
    expect(unresolved).toHaveTextContent('No operation was checked: GET /payments/latest fits more than one operation.');
    expect(screen.queryByTestId('ctk-resolved')).toBeNull();

    answers[CHECK] = () => ({ status: 200, body: fixture.passed });
    fireEvent.click(within(unresolved).getByRole('button', { name: /GET \/payments\/\{paymentId\} · getPayment/ }));
    await screen.findByTestId('ctk-passed');
    expect(screen.getByTestId('ctk-operation')).toHaveValue('getPayment');
    const again = checks()[1].exchanges as { exchanges: Record<string, unknown>[] };
    expect(again.exchanges[0].operation).toEqual({ operationId: 'getPayment' });
  });

  it('names the methods the path has when the method is not one of them', async () => {
    answers[CHECK] = () => ({ status: 200, body: fixture.noMethod });
    open();
    await ready();
    fireEvent.change(screen.getByTestId('ctk-method'), { target: { value: 'DELETE' } });
    fireEvent.change(screen.getByTestId('ctk-url'), { target: { value: 'https://api.acme.dev/v3/payments' } });
    await pressCheck();
    expect(screen.getByTestId('ctk-unresolved')).toHaveTextContent('/payments has no DELETE operation');
    expect(screen.getByTestId('ctk-unresolved')).toHaveTextContent('This path has POST.');
  });

  it('shows a check that could not run as one banner with REST’s sentence, and tries again', async () => {
    answers[CHECK] = () => ({ status: 422, body: { success: false, error: 'Version 3.1.0 has no paths to check against.', code: 'contracts-check-spec-unreadable' } });
    open();
    await fillForm();
    await pressCheck();
    const banner = screen.getByTestId('ctk-result-error');
    expect(banner).toHaveTextContent('The check could not run.');
    expect(banner).toHaveTextContent('Version 3.1.0 has no paths to check against.');
    expect(banner).not.toHaveTextContent('{');
    expect(screen.queryByTestId('ctk-verdict')).toBeNull();

    answers[CHECK] = () => ({ status: 200, body: fixture.passed });
    fireEvent.click(within(banner).getByRole('button', { name: 'Try again' }));
    await screen.findByTestId('ctk-passed');
    expect(checks()).toHaveLength(2);
  });

  it('draws skeleton tiles while the check runs', async () => {
    let finish: (answer: Answer) => void = () => undefined;
    answers[CHECK] = () => new Promise<Answer>((resolve) => (finish = resolve));
    open();
    await fillForm();
    fireEvent.click(screen.getByTestId('ctk-check'));
    const checking = await screen.findByTestId('ctk-result-checking');
    expect(checking).toHaveTextContent('Checking…');
    expect(screen.getByTestId('ctk-check')).toBeDisabled();
    await act(async () => finish({ status: 200, body: fixture.passed }));
    await screen.findByTestId('ctk-passed');
  });
});

describe('Check a payload: Paste', () => {
  it('detects a curl command and sends it to the check as it is', async () => {
    open({ ...AT, source: 'paste' });
    await waitFor(() => expect(screen.getByTestId('ctk-operation-hint')).toHaveTextContent('3 operations'));
    expect(screen.getByTestId('ctk-why')).toHaveTextContent('Paste a request, a response or both.');
    const curl = "curl -X POST https://api.acme.dev/v3/payments -H 'Content-Type: application/json' -d '{\"amount\":1250}'";
    fireEvent.change(screen.getByTestId('ctk-paste-box'), { target: { value: curl } });
    expect(screen.getByTestId('ctk-paste-note')).toHaveTextContent('Detected: curl');
    expect(screen.getByTestId('ctk-paste-note')).toHaveTextContent('Request only.');
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('apiome contract check request.curl');
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('--from curl');

    await pressCheck();
    expect(checks()).toEqual([{ spec: 'project/payments-api/3.1.0', input: curl, source: 'curl', profile: 'balanced', mode: 'provider' }]);
    expect(screen.getByTestId('ctk-verdict')).toHaveTextContent('Failed');
    // Raw text holds no exchange this page could save.
    await screen.findByTestId('ctk-save');
    expect(screen.getByTestId('ctk-save')).toBeDisabled();
    expect(screen.getByTestId('ctk-save')).toHaveAttribute('title', expect.stringContaining('Only a check built on Request and response'));
  });

  it('detects raw HTTP and exchange JSON, and refuses what is neither with the reason', async () => {
    open({ ...AT, source: 'paste' });
    await waitFor(() => expect(screen.getByTestId('ctk-operation-hint')).toHaveTextContent('3 operations'));
    const box = screen.getByTestId('ctk-paste-box');
    fireEvent.change(box, { target: { value: 'POST /v3/payments HTTP/1.1\nHost: api.acme.dev\n\n{}' } });
    expect(screen.getByTestId('ctk-paste-note')).toHaveTextContent('Detected: raw HTTP');
    expect(screen.getByTestId('ctk-check')).toBeEnabled();

    fireEvent.change(box, { target: { value: 'hello there' } });
    expect(screen.getByTestId('ctk-check')).toBeDisabled();
    expect(screen.getByTestId('ctk-why')).toHaveTextContent('This is not exchange JSON, a HAR capture, raw HTTP or a curl command.');

    fireEvent.change(box, { target: { value: '[{"request": {"method": "GET", "url": "https://api.acme.dev/v3/payments/1"}}]' } });
    expect(screen.getByTestId('ctk-paste-note')).toHaveTextContent('Detected: exchange JSON');
    fireEvent.change(screen.getByTestId('ctk-operation'), { target: { value: 'getPayment' } });
    answers[CHECK] = () => ({ status: 200, body: fixture.passed });
    await pressCheck();
    // Exchange JSON is sent as exchanges, with the picked operation on the one that names none.
    expect(checks()[0].exchanges).toEqual({
      format: 'apiome.contract.exchange/v1',
      exchanges: [{ request: { method: 'GET', url: 'https://api.acme.dev/v3/payments/1' }, operation: { operationId: 'getPayment' } }],
    });
  });
});

describe('Check a payload: Upload', () => {
  /** Open the Upload tab and upload files. */
  async function upload(...files: File[]) {
    open({ ...AT, source: 'upload' });
    await waitFor(() => expect(screen.getByTestId('ctk-operation-hint')).toHaveTextContent('3 operations'));
    await act(async () => {
      fireEvent.change(screen.getByTestId('ctk-file'), { target: { files } });
    });
  }

  it('lists a HAR capture, filters it, and checks the entries chosen', async () => {
    answers[CHECK] = () => ({
      status: 200,
      body: {
        ...fixture.passed,
        verdict: 'failed',
        exchanges: [
          { ...fixture.passed.exchanges[0], index: 0 },
          { ...fixture.failed.exchanges[0], index: 1 },
        ],
      },
    });
    expect(screen.queryByTestId('ctk-entries')).toBeNull();
    await upload(file('checkout.har', har(12)));
    expect(screen.getByTestId('ctk-entries')).toHaveTextContent('checkout.har');
    expect(screen.getByTestId('ctk-entries-total')).toHaveTextContent('12 entries');
    expect(screen.getAllByTestId('ctk-entry')).toHaveLength(12);

    // Nothing is chosen yet: the button says why it is disabled.
    expect(screen.getByTestId('ctk-entries-check')).toBeDisabled();
    expect(screen.getByTestId('ctk-entries-check')).toHaveTextContent('Check 0 selected');
    expect(screen.getByTestId('ctk-entries-why')).toHaveTextContent('Pick at least one entry.');
    expect(screen.getByTestId('ctk-check')).toHaveAttribute('title', 'Pick at least one entry.');

    fireEvent.change(screen.getByTestId('ctk-entries-filter'), { target: { value: 'post' } });
    expect(screen.getAllByTestId('ctk-entry')).toHaveLength(4);
    expect(screen.getByTestId('ctk-entries-shown')).toHaveTextContent('4 of 12 shown');
    fireEvent.click(screen.getByTestId('ctk-entries-all'));
    fireEvent.click(within(screen.getAllByTestId('ctk-entry')[0]).getByRole('checkbox'));
    fireEvent.click(within(screen.getAllByTestId('ctk-entry')[1]).getByRole('checkbox'));
    expect(screen.getByTestId('ctk-entries-check')).toHaveTextContent('Check 2 selected');
    expect(screen.queryByTestId('ctk-entries-why')).toBeNull();
    writeA11yFixture('contracts-check-har', liveMarkup(document.body.firstElementChild!.firstElementChild!));

    fireEvent.click(screen.getByTestId('ctk-entries-check'));
    await screen.findByTestId('ctk-batch');
    const sent = checks()[0];
    expect(sent.source).toBe('har');
    expect(JSON.parse(sent.input as string).log.entries.map((entry: { request: { url: string } }) => entry.request.url)).toEqual([
      'https://api.acme.dev/v3/payments/6',
      'https://api.acme.dev/v3/payments/9',
    ]);

    // A batch lists its exchanges, opens on the first failed one, and shows the one picked.
    expect(screen.getByTestId('ctk-batch-summary')).toHaveTextContent('2 exchanges: 1 passed · 1 failed · 0 unchecked');
    const rows = screen.getAllByTestId('ctk-batch-row');
    expect(rows[1]).toHaveAttribute('aria-current', 'true');
    expect(screen.getAllByTestId('ctk-finding')).toHaveLength(3);
    fireEvent.click(within(rows[0]).getByRole('button'));
    expect(screen.getByTestId('ctk-passed')).toBeInTheDocument();
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent('apiome contract check checkout.har');

    fireEvent.change(screen.getByTestId('ctk-entries-filter'), { target: { value: 'zzz' } });
    expect(screen.getByTestId('ctk-entries-none')).toHaveTextContent('No entry matches “zzz”');
  });

  it('keeps a 5,000-entry HAR responsive: only the rows on screen are mounted', async () => {
    const height = jest.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(320);
    try {
      await upload(file('big.har', har(5000)));
      expect(screen.getByTestId('ctk-entries-total')).toHaveTextContent('5,000 entries');
      const mounted = screen.getAllByTestId('ctk-entry');
      expect(mounted.length).toBeLessThan(40);
      expect(screen.getByRole('table')).toHaveAttribute('aria-rowcount', '5001');

      // Scrolling mounts the rows there, and still only those.
      const rows = screen.getByTestId('ctk-entries-rows');
      rows.scrollTop = 36 * 2500;
      fireEvent.scroll(rows);
      const after = screen.getAllByTestId('ctk-entry');
      expect(after.length).toBeLessThan(40);
      expect(after[0]).toHaveTextContent(/payments\/249\d/);

      // Every entry can be chosen at once, and checked: 5,000 is the limit, not over it.
      fireEvent.click(screen.getByTestId('ctk-entries-all'));
      expect(screen.getByTestId('ctk-entries-check')).toHaveTextContent('Check 5,000 selected');
      expect(screen.getByTestId('ctk-entries-check')).toBeEnabled();
    } finally {
      height.mockRestore();
    }
  });

  it('refuses more than 5,000 chosen entries, and files it cannot read, with the reason', async () => {
    await upload(file('huge.har', har(5001)));
    fireEvent.click(screen.getByTestId('ctk-entries-all'));
    expect(screen.getByTestId('ctk-entries-check')).toBeDisabled();
    expect(screen.getByTestId('ctk-entries-why')).toHaveTextContent('A check takes at most 5,000 exchanges; 5,001 are selected.');

    await act(async () => {
      fireEvent.change(screen.getByTestId('ctk-file'), { target: { files: [file('notes.txt', 'hello')] } });
    });
    expect(screen.getByTestId('ctk-upload-problem')).toHaveTextContent('notes.txt is not JSON');
    expect(screen.queryByTestId('ctk-entries')).toBeNull();
    expect(screen.getByTestId('ctk-check')).toHaveAttribute('title', 'Upload a HAR capture or exchange files first.');

    // A file too large for one check is refused by its size, without being read.
    const big = new File(['{}'], 'big.har');
    const text = jest.fn(async () => '{}');
    Object.defineProperty(big, 'size', { value: 21 * 1024 * 1024 });
    Object.defineProperty(big, 'text', { value: text });
    await act(async () => {
      fireEvent.change(screen.getByTestId('ctk-file'), { target: { files: [big] } });
    });
    expect(screen.getByTestId('ctk-upload-problem')).toHaveTextContent('larger than 20 MiB together');
    expect(text).not.toHaveBeenCalled();
  });

  it('checks exchange files as exchanges', async () => {
    answers[CHECK] = () => ({ status: 200, body: fixture.passed });
    await upload(file('a.json', '{"name": "Get one", "request": {"method": "GET", "url": "https://api.acme.dev/v3/payments/1"}}'));
    expect(screen.getByTestId('ctk-entries-total')).toHaveTextContent('1 exchange');
    fireEvent.click(screen.getByTestId('ctk-entries-all'));
    fireEvent.click(screen.getByTestId('ctk-entries-check'));
    await screen.findByTestId('ctk-passed');
    expect(checks()[0].exchanges).toEqual({
      format: 'apiome.contract.exchange/v1',
      exchanges: [{ name: 'Get one', request: { method: 'GET', url: 'https://api.acme.dev/v3/payments/1' } }],
    });
  });
});

describe('Check a payload: ignoring and saving', () => {
  it('ignores a finding for this check only, with a required reason, and checks again', async () => {
    open();
    await fillForm();
    await pressCheck();
    fireEvent.click(within(screen.getAllByTestId('ctk-finding')[2]).getByRole('button', { name: /Ignore with a reason/ }));
    const dialog = await screen.findByTestId('ctk-ignore-dialog');
    expect(dialog).toHaveTextContent('For this check only.');
    expect(within(dialog).getByLabelText('Rule')).toHaveValue('response.body.undeclared-property');
    expect(within(dialog).getByTestId('ctk-ignore-where')).toHaveValue('pointer');
    expect(within(dialog).getByTestId('ctk-ignore-confirm')).toBeDisabled();
    expect(within(dialog).getByTestId('ctk-ignore-why')).toHaveTextContent('A reason is required.');

    fireEvent.change(within(dialog).getByTestId('ctk-ignore-reason'), { target: { value: 'Declared in 3.0.2.' } });
    fireEvent.change(within(dialog).getByTestId('ctk-ignore-where'), { target: { value: 'operation' } });
    const withIgnored = JSON.parse(JSON.stringify(fixture.failed));
    withIgnored.exchanges[0].findings[2].ignored = { reason: 'Declared in 3.0.2.', rule: 0 };
    answers[CHECK] = () => ({ status: 200, body: withIgnored });
    fireEvent.click(within(dialog).getByTestId('ctk-ignore-confirm'));
    await waitFor(() => expect(checks()).toHaveLength(2));
    expect(checks()[1].ignore).toEqual([{ code: 'response.body.undeclared-property', operation: 'createPayment', reason: 'Declared in 3.0.2.' }]);
    await waitFor(() => expect(screen.getByTestId('ctk-tiles')).toHaveTextContent('Errors1Warnings1Unchecked0Ignored1'));
    expect(screen.getByTestId('ctk-cli')).toHaveTextContent("--ignore 'response.body.undeclared-property:Declared in 3.0.2.'");

    // Stop ignoring checks once more, without the rule.
    answers[CHECK] = () => ({ status: 200, body: fixture.failed });
    fireEvent.click(screen.getByRole('button', { name: 'Stop ignoring' }));
    await waitFor(() => expect(checks()).toHaveLength(3));
    expect(checks()[2]).not.toHaveProperty('ignore');
  });

  it('saves the checked exchange as a case of a contract of the project', async () => {
    open();
    await fillForm();
    await pressCheck();
    await waitFor(() => expect(screen.getByTestId('ctk-save')).toBeEnabled());
    fireEvent.click(screen.getByTestId('ctk-save'));
    const dialog = await screen.findByTestId('ctk-save-dialog');
    await waitFor(() => expect(within(dialog).getByTestId('ctk-save-contract')).toHaveValue('mobile-checkout'));
    expect(calls.some((call) => call.url === '/api/contracts?project=payments-api&limit=100')).toBe(true);
    expect(within(dialog).getByTestId('ctk-save-name')).toHaveValue('createPayment');
    expect(dialog).toHaveTextContent('Before it is stored: credential headers and cookies are replaced with a placeholder.');

    // A case needs a name: the button says so.
    fireEvent.change(within(dialog).getByTestId('ctk-save-name'), { target: { value: ' ' } });
    expect(within(dialog).getByTestId('ctk-save-confirm')).toBeDisabled();
    expect(within(dialog).getByTestId('ctk-save-why')).toHaveTextContent('Name the case.');
    fireEvent.change(within(dialog).getByTestId('ctk-save-name'), { target: { value: 'Create a card payment' } });
    fireEvent.click(within(dialog).getByRole('radio', { name: 'Invalid' }));
    fireEvent.click(within(dialog).getByTestId('ctk-save-confirm'));

    const saved = await screen.findByTestId('ctk-saved');
    expect(saved).toHaveTextContent('Saved “Create a card payment” as a case of Mobile checkout.');
    const write = calls.find((call) => call.url === '/api/contracts/mobile-checkout/cases')!;
    expect(write.method).toBe('POST');
    expect(write.body).toEqual({
      cases: [
        expect.objectContaining({
          name: 'Create a card payment',
          expect: 'invalid',
          request: expect.objectContaining({ url: 'https://api.acme.dev/v3/payments' }),
          response: expect.objectContaining({ status: 201 }),
        }),
      ],
      message: 'Saved from Check a payload',
    });
  });

  it('says when the project has no contract, and when the save is refused', async () => {
    answers['/api/contracts?'] = () => ({ status: 200, body: { items: [], next_cursor: null } });
    open();
    await fillForm();
    await pressCheck();
    await waitFor(() => expect(screen.getByTestId('ctk-save')).toBeEnabled());
    fireEvent.click(screen.getByTestId('ctk-save'));
    let dialog = await screen.findByTestId('ctk-save-dialog');
    await waitFor(() => expect(within(dialog).getByTestId('ctk-save-why')).toHaveTextContent('This project has no contract yet.'));
    expect(within(within(dialog).getByTestId('ctk-save-none')).getByRole('link', { name: 'Create a contract' })).toHaveAttribute(
      'href',
      '/ade/dashboard/contracts/contracts/new?project=payments-api',
    );
    expect(within(dialog).getByTestId('ctk-save-confirm')).toBeDisabled();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(screen.queryByTestId('ctk-save-dialog')).toBeNull());

    answers['/api/contracts?'] = () => ({ status: 200, body: fixture.contracts });
    answers['/api/contracts/mobile-checkout/cases'] = () => ({ status: 409, body: { success: false, error: 'A contract holds at most 500 cases.' } });
    fireEvent.click(screen.getByTestId('ctk-save'));
    dialog = await screen.findByTestId('ctk-save-dialog');
    await waitFor(() => expect(within(dialog).getByTestId('ctk-save-confirm')).toBeEnabled());
    fireEvent.click(within(dialog).getByTestId('ctk-save-confirm'));
    expect(await within(dialog).findByTestId('ctk-save-error')).toHaveTextContent('A contract holds at most 500 cases.');
    expect(screen.queryByTestId('ctk-saved')).toBeNull();
  });

  it('hides Save as a contract case from a role that cannot edit contracts; checking stays', async () => {
    as(VIEWER);
    const { container } = open();
    await fillForm();
    await pressCheck();
    await waitFor(() => expect(calls.some((call) => call.url === '/api/access/permissions/me')).toBe(true));
    await act(async () => undefined);
    expect(screen.queryByTestId('ctk-save')).toBeNull();
    expect(screen.queryByTestId('ctk-keep-save')).toBeNull();
    expect(screen.getByTestId('ctk-verdict')).toHaveTextContent('Failed');
    const header = container.querySelector('[data-testid="page-header"]')!;
    expect(countHeaderActions(header)).toMatchObject({ primary: 1, secondary: 0 });
  });
});

describe('opened from elsewhere in the app (SCT-6.7)', () => {
  const FROM = 'a'.repeat(32);
  const KEY = `apiome.contracts.handoff.${FROM}`;
  const open = (query: Record<string, string>) => render(<ContractsCheckClient query={readCheckQuery(query)} />);
  const exchange = { request: { method: 'POST', path: '/payments', headers: [] }, response: { status: 201, headers: [] } };

  beforeEach(() => window.sessionStorage.clear());

  it('fills in the exchange it was handed, once, and drops its key from the address', async () => {
    window.sessionStorage.setItem(KEY, JSON.stringify(exchange));
    render(
      <React.StrictMode>
        <ContractsCheckClient query={readCheckQuery({ ...AT, from: FROM })} />
      </React.StrictMode>,
    );
    expect(await screen.findByDisplayValue('/payments')).toBeInTheDocument();
    expect(screen.getByDisplayValue('201')).toBeInTheDocument();
    expect(window.sessionStorage).toHaveLength(0);
    expect(replace).toHaveBeenCalledWith('/ade/dashboard/contracts/check?project=payments-api&version=3.1.0');
    expect(screen.queryByTestId('ctk-notices')).not.toBeInTheDocument();
  });

  it('shows an exchange the form cannot hold on Paste', async () => {
    window.sessionStorage.setItem(KEY, JSON.stringify({ ...exchange, request: { ...exchange.request, cookies: [{ name: 'a', value: 'b' }] } }));
    open({ ...AT, from: FROM });
    await waitFor(() => expect(screen.getByTestId('ctk-source-paste')).toHaveAttribute('data-state', 'active'));
  });

  it('says so when the exchange is gone', async () => {
    open({ ...AT, from: FROM });
    expect(await screen.findByTestId('ctk-notices')).toHaveTextContent('no longer here');
  });

  it('reads a project and version named by id', async () => {
    const project = fixture.projects.find((item) => item.slug === AT.project)!;
    const version = fixture.versions[0] as { id: string; versionId?: string; version_id?: string };
    open({ project: project.id, version: version.id });
    const label = version.versionId ?? version.version_id;
    await waitFor(() =>
      expect(replace).toHaveBeenLastCalledWith(`/ade/dashboard/contracts/check?project=payments-api&version=${label}`),
    );
    expect(screen.queryByTestId('ctk-notices')).not.toBeInTheDocument();
  });

  it('offers a Catalog item the address names, and checks it as catalog/…', async () => {
    answers['/api/projects?include_catalog=true'] = () => ({
      status: 200,
      body: { success: true, projects: [...fixture.projects, { id: 'c1', slug: 'legacy-api', name: 'Legacy API', publishable: false }] },
    });
    window.sessionStorage.setItem(KEY, JSON.stringify(exchange));
    open({ project: 'legacy-api', version: '3.1.0', from: FROM });
    await waitFor(() => expect(screen.getByTestId('ctk-check')).toBeEnabled());
    fireEvent.click(screen.getByTestId('ctk-check'));
    await waitFor(() => expect(checks()).toHaveLength(1));
    expect(checks()[0].spec).toBe('catalog/legacy-api/3.1.0');
  });
});
