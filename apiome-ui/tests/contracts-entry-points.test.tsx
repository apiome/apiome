/**
 * Entry points into **Contracts** from the rest of the app — SCT-6.7 (#7409).
 *
 * Each one is a link: these tests assert its address and its parameters, and that the Check page
 * reads what they carry (the reader's own behaviour is in `contracts-check-ui.test.tsx`).
 */

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

import { CheckAgainstSpecLink } from '../src/app/components/ade/contracts/CheckAgainstSpecLink';
import { ContractsLink } from '../src/app/components/ade/contracts/ContractsLink';
import { useProjectContracts } from '../src/app/components/ade/contracts/useProjectContracts';
import { MockPreviewPanel } from '../src/app/components/ade/dashboard/mock/MockPreviewPanel';
import { previewCall } from '../src/app/components/ade/dashboard/mock/mockAuthoringModel';
import ProjectFactsCard from '../src/app/components/ade/versions/ProjectFactsCard';
import SpecCheckPicker from '../src/app/components/ade/versions/SpecCheckPicker';
import { VersionCell } from '../src/app/components/ade/versions/VersionsTable';
import type { Project, Version } from '../src/app/components/ade/versions/versionsModel';
import { checkBody, checkCommandSurfaces, checkRoute, readCheckQuery } from '../lib/contracts-check';
import { exchangeForm } from '../lib/contracts-detail';
import { tryItExchange } from '../lib/contracts-from-source';
import { HANDOFF_CLEANUP_MS, isHandoffKey, newHandoffKey, stashExchange, takeExchange } from '../lib/contracts-handoff';
import { pickVerdictsQuery, readVerdicts } from '../lib/contracts-verdicts';

/** A link's path and parameters. */
function addressOf(element: HTMLElement): { path: string; params: Record<string, string> } {
  const url = new URL(element.getAttribute('href') ?? '', 'https://app.test');
  return { path: url.pathname, params: Object.fromEntries(url.searchParams) };
}

const CALL = {
  method: 'GET',
  url: '/pets/1?limit=2',
  requestHeaders: { Accept: 'application/json' },
  status: 200,
  responseHeaders: { 'content-type': 'application/json' },
  responseBody: '{"id": 1}',
};

beforeEach(() => window.sessionStorage.clear());
afterEach(() => jest.useRealTimers());

describe('the spec viewer', () => {
  const spec = JSON.stringify({
    paths: { '/pets/{id}': { get: { operationId: 'getPet' }, delete: {} } },
  });

  it('opens the Check page with the project, version and operation', () => {
    render(<SpecCheckPicker spec={spec} project="pet-store" version="1.0.0" />);
    const link = screen.getByTestId('spec-check-link');
    expect(link).toHaveTextContent('Check a payload');
    expect(addressOf(link)).toEqual({ path: '/ade/dashboard/contracts/check', params: { project: 'pet-store', version: '1.0.0' } });
    fireEvent.change(screen.getByLabelText('Check against'), { target: { value: 'getPet' } });
    expect(addressOf(link).params.operation).toBe('getPet');
    fireEvent.change(screen.getByLabelText('Check against'), { target: { value: 'DELETE /pets/{id}' } });
    expect(addressOf(link).params.operation).toBe('DELETE /pets/{id}');
  });

  it('opens the Check page on a schema (SCT-9.9)', () => {
    const withSchemas = JSON.stringify({ ...JSON.parse(spec), components: { schemas: { Pet: {}, getPet: {} } } });
    const { rerender } = render(<SpecCheckPicker spec={withSchemas} project="pet-store" version="1.0.0" />);
    const box = screen.getByLabelText('Check against');
    // A schema may be called what an operation is called: each is its own choice.
    fireEvent.change(box, { target: { value: (screen.getAllByRole('option', { name: 'getPet' }).pop() as HTMLOptionElement).value } });
    expect(addressOf(screen.getByTestId('spec-check-link')).params).toEqual({ project: 'pet-store', version: '1.0.0', against: 'schema', schema: 'getPet' });
    // The pick is not a schema of the next version viewed.
    rerender(<SpecCheckPicker spec={spec} project="pet-store" version="2.0.0" />);
    expect(addressOf(screen.getByTestId('spec-check-link')).params).toEqual({ project: 'pet-store', version: '2.0.0' });
  });

  it('opens on A schema for a document with schemas and no operations', () => {
    render(<SpecCheckPicker spec={JSON.stringify({ swagger: '2.0', definitions: { Pet: {} } })} project="p" version="1" />);
    expect(screen.queryByRole('group', { name: 'Operations' })).toBeNull();
    expect(addressOf(screen.getByTestId('spec-check-link')).params).toEqual({ project: 'p', version: '1', against: 'schema' });
    fireEvent.change(screen.getByLabelText('Check against'), { target: { value: (screen.getByRole('option', { name: 'Pet' }) as HTMLOptionElement).value } });
    expect(addressOf(screen.getByTestId('spec-check-link')).params.schema).toBe('Pet');
  });

  it('draws nothing for a document without operations and schemas', () => {
    const { container, rerender } = render(<SpecCheckPicker spec="{}" project="p" version="1" />);
    expect(container).toBeEmptyDOMElement();
    rerender(<SpecCheckPicker spec="not json" project="p" version="1" />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('Check against the spec', () => {
  it('names the check in the address and leaves the exchange in the session storage', () => {
    render(<CheckAgainstSpecLink project="p1" version="v1" operation="GET /pets/{id}" call={CALL} testId="check" />);
    const link = screen.getByTestId('check');
    const { path, params } = addressOf(link);
    expect(path).toBe('/ade/dashboard/contracts/check');
    expect(params).toEqual({ project: 'p1', version: 'v1', operation: 'GET /pets/{id}', from: expect.stringMatching(/^[0-9a-f]{32}$/) });
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'opener');
    expect(window.sessionStorage).toHaveLength(0);
    fireEvent.click(link);
    expect(JSON.parse(takeExchange(params.from) ?? '')).toEqual({
      request: {
        method: 'GET',
        path: '/pets/1',
        query: [{ name: 'limit', value: '2' }],
        headers: [{ name: 'Accept', value: 'application/json' }],
      },
      response: {
        status: 200,
        headers: [{ name: 'content-type', value: 'application/json' }],
        body: { contentType: 'application/json', json: { id: 1 } },
      },
    });
  });

  it('is disabled with the reason when the exchange cannot be checked', () => {
    render(<CheckAgainstSpecLink project="p1" call={CALL} blocked="The body was clipped" testId="check" />);
    expect(screen.getByTestId('check')).toBeDisabled();
    expect(screen.getByTestId('check')).toHaveAttribute('title', 'The body was clipped');
  });

  it('does not open the page when the exchange cannot be kept', () => {
    const full = jest.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });
    render(<CheckAgainstSpecLink project="p1" call={CALL} testId="check" />);
    expect(fireEvent.click(screen.getByTestId('check'))).toBe(false);
    full.mockRestore();
  });

  it('is taken once, and the first tab forgets it', () => {
    jest.useFakeTimers();
    const key = newHandoffKey();
    expect(isHandoffKey(key)).toBe(true);
    stashExchange(key, '{}');
    expect(takeExchange(key)).toBe('{}');
    expect(takeExchange(key)).toBeNull();
    stashExchange(key, '{}');
    jest.advanceTimersByTime(HANDOFF_CLEANUP_MS);
    expect(window.sessionStorage).toHaveLength(0);
  });

  it('sits on a rendered mock response, with the matched operation', async () => {
    global.fetch = jest.fn(async () => ({
      ok: true,
      json: async () => ({
        success: true,
        preview: {
          operation: 'GET /pets/{id}',
          status: 200,
          headers: { 'X-Mock-Scenario': 'none', 'content-type': 'application/json' },
          mediaType: 'application/json',
          body: { id: 1 },
          bodyEncoding: 'json',
          trace: { layer: 'example', detail: 'An example.' },
        },
      }),
    })) as unknown as typeof fetch;
    const operations: [] = [];
    render(
      <MockPreviewPanel versionRecordId="v1" projectId="p1" operations={operations} operation={null} buildSettings={() => ({ settings: null })} />,
    );
    fireEvent.change(screen.getByLabelText('Preview request path'), { target: { value: '/pets/1' } });
    fireEvent.click(screen.getByTestId('mock-preview-panel-render'));
    const link = await screen.findByTestId('mock-preview-panel-check');
    expect(addressOf(link).params).toMatchObject({ project: 'p1', version: 'v1', operation: 'GET /pets/{id}' });
  });

  it('turns a preview into a call the form holds, without the mock’s own headers', () => {
    const call = previewCall(
      { method: 'POST', path: '/pets', headers: {}, query: { dry: '1' }, body: { name: 'Rex' } },
      {
        status: 201,
        headers: { 'X-Mock-Scenario': 'none' },
        mediaType: 'application/json',
        body: { id: 1 },
        bodyEncoding: 'json',
        trace: { layer: 'example', detail: '' },
      },
    );
    expect(exchangeForm(JSON.parse(tryItExchange(call)))).toEqual({
      method: 'POST',
      url: '/pets?dry=1',
      requestHeaders: 'Content-Type: application/json',
      requestBody: '{\n  "name": "Rex"\n}',
      status: '201',
      responseHeaders: 'Content-Type: application/json',
      responseBody: '{\n  "id": 1\n}',
    });
  });
});

describe('the contract count and latest verdict', () => {
  it('opens the project’s contracts, or a version’s runs over every date', () => {
    render(
      <>
        <ContractsLink project="pet-store" contracts={2} verdict="failed" testId="project" />
        <ContractsLink project="pet-store" version="1.0.0" contracts={1} verdict="passed" testId="version" />
        <ContractsLink project="pet-store" contracts={0} verdict="never-run" testId="none" />
      </>,
    );
    expect(screen.getByTestId('project')).toHaveTextContent('2 contractsFailed');
    expect(addressOf(screen.getByTestId('project'))).toEqual({ path: '/ade/dashboard/contracts/contracts', params: { project: 'pet-store' } });
    expect(screen.getByTestId('version')).toHaveTextContent('1 contractPassed');
    expect(addressOf(screen.getByTestId('version'))).toEqual({
      path: '/ade/dashboard/contracts/runs',
      params: { project: 'pet-store', version: '1.0.0', date: 'any' },
    });
    expect(screen.queryByTestId('none')).not.toBeInTheDocument();
  });

  it('is on the project’s facts and a version’s row', () => {
    const project = { id: 'p1', name: 'Pet Store', slug: 'pet-store' } as Project;
    const facts = (contracts: React.ComponentProps<typeof ProjectFactsCard>['contracts']) => (
      <ProjectFactsCard
        project={project}
        headLine={{ head: null, lastPublished: null } as React.ComponentProps<typeof ProjectFactsCard>['headLine']}
        headRevisionId={null}
        lastPublishedAt={null}
        publishable
        contracts={contracts}
      />
    );
    const { rerender } = render(facts(null));
    expect(screen.queryByText('Contracts')).not.toBeInTheDocument();
    rerender(facts({ contracts: 0, verdict: 'never-run', versions: [] }));
    expect(screen.getByText('None')).toBeInTheDocument();
    rerender(facts({ contracts: 3, verdict: 'unchecked', versions: [] }));
    expect(addressOf(screen.getByTestId('versions-facts-contracts')).params).toEqual({ project: 'pet-store' });

    render(
      <VersionCell
        version={{ id: 'v1', version_id: '1.0.0' } as Version}
        projectId=""
        project="pet-store"
        contracts={{ version_id: 'v1', version_label: '1.0.0', contracts: 1, verdict: 'failed' }}
        isHead={false}
        tags={[]}
        onView={() => undefined}
      />,
    );
    expect(addressOf(screen.getByTestId('versions-contracts-v1')).params).toMatchObject({ project: 'pet-store', version: '1.0.0' });
  });

  it('is read once per project, and a refusal shows nothing', async () => {
    const answers: Record<string, { ok: boolean; body: unknown }> = {
      p1: { ok: true, body: { success: true, contracts: 2, verdict: 'passed', versions: [] } },
      p2: { ok: false, body: { success: false, error: 'Permission denied' } },
    };
    global.fetch = jest.fn(async (url: string) => {
      const answer = answers[new URL(url, 'https://app.test').searchParams.get('project') ?? ''];
      return { ok: answer.ok, json: async () => answer.body };
    }) as unknown as typeof fetch;
    const Probe = ({ project }: { project: string | null }) => <p>{useProjectContracts(project)?.contracts ?? 'nothing'}</p>;
    const { rerender } = render(<Probe project="p1" />);
    expect(await screen.findByText('2')).toBeInTheDocument();
    rerender(<Probe project="p2" />);
    expect(screen.getByText('nothing')).toBeInTheDocument();
    await waitFor(() => expect(global.fetch).toHaveBeenCalledTimes(2));
    expect(screen.getByText('nothing')).toBeInTheDocument();
    rerender(<Probe project={null} />);
    expect(global.fetch).toHaveBeenCalledTimes(2);
  });

  it('asks REST for one project and refuses anything else', async () => {
    const pick = (query: string) => pickVerdictsQuery(new URLSearchParams(query));
    expect(pick('project=pet%20store')).toEqual({ ok: true, value: 'project=pet+store' });
    expect(pick('')).toEqual({ ok: false, error: 'Give the project parameter.' });
    expect(pick('project=a&project=b').ok).toBe(false);
    expect(pick('project=a&limit=1').ok).toBe(false);
    expect(pick(`project=${'a'.repeat(201)}`).ok).toBe(false);
    const call = jest.fn(async () => ({ status: 200, body: { contracts: 1, verdict: 'passed', versions: [] } }));
    expect(await readVerdicts(call, 'project=a')).toEqual({ status: 200, body: { success: true, contracts: 1, verdict: 'passed', versions: [] } });
    expect(call).toHaveBeenCalledWith('GET', 'contracts/runs/by-version?project=a');
    expect((await readVerdicts(async () => null, 'project=a')).status).toBe(503);
    expect((await readVerdicts(async () => ({ status: 404, body: { detail: { message: 'No' } } }), 'project=a')).status).toBe(404);
  });
});

describe('the Check page’s address', () => {
  it('carries the key of an exchange, and says so when it is not one', () => {
    const from = newHandoffKey();
    expect(readCheckQuery({ project: 'p', from })).toMatchObject({ project: 'p', from, problems: [] });
    expect(checkRoute({ project: 'p', from })).toBe(`/ade/dashboard/contracts/check?project=p&from=${from}`);
    const bad = readCheckQuery({ from: '<script>' });
    expect(bad.from).toBeUndefined();
    expect(bad.problems).toHaveLength(1);
  });

  it('checks a Catalog item as catalog/…, in the call and the commands', () => {
    const state = { project: 'legacy', version: '1.0', catalog: true, profile: 'balanced', mode: 'provider', ignore: [] } as const;
    expect(checkBody(state, { exchanges: [] }).spec).toBe('catalog/legacy/1.0');
    const surfaces = checkCommandSurfaces({ ...state, operation: '', file: 'exchange.json', from: null });
    expect(surfaces[0].text).toContain('--catalog legacy --version 1.0');
    expect(JSON.stringify(surfaces[1].notes)).toContain('catalog/legacy/1.0');
  });
});
