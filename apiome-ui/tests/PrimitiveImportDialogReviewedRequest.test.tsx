/**
 * The Primitives import wizard commits what was reviewed, and does not close over work in progress
 * (RCU-70, #7874).
 *
 * - The `$ref` rewrites depend on the registry list, which loads on its own. When it arrived
 *   between the review and the commit, the commit sent a differently rewritten document from the
 *   one the review answered.
 * - Escape, an outside click and the corner button closed the wizard while it was busy or held a
 *   source; after a commit they closed it without refreshing the list.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';

jest.mock('@monaco-editor/react', () => ({
  __esModule: true,
  default: (props: { value?: string }) => <textarea readOnly value={props.value ?? ''} />,
}));

import PrimitiveImportDialog from '../src/app/ade/dashboard/primitives/PrimitiveImportDialog';

const REGISTRY_BASE = 'https://api.apiome.dev/types/';
const REGISTRY = [{ schema_id: `${REGISTRY_BASE}std/v0/types/uri`, namespace: 'std/v0/types', name: 'uri' }];

/** A document whose ref walks up one level too far: repaired only once the registry is known. */
const OVER_WALKING_DOC = {
  $defs: {
    position: {
      $id: `${REGISTRY_BASE}tenant/acme/v1/types/position`,
      type: 'object',
      properties: { href: { $ref: '../../../../../std/v0/types/uri' } },
    },
  },
};

const REVIEW = {
  status: 'review',
  source_kind: 'json-schema',
  source_label: 'types.json',
  target_namespace: 'tenant/acme/v1/types',
  warnings: [],
  summary: { new: 1, identical: 0, conflict: 0, invalid: 0, warnings: 0, total: 1 },
  types: [
    {
      name: 'position',
      status: 'new',
      valid: true,
      validation_errors: [],
      warnings: [],
      error: null,
      schema_id: `${REGISTRY_BASE}tenant/acme/v1/types/position`,
      existing_id: null,
      ref_count: 1,
      unresolved_refs: [],
      allowed_resolutions: [],
    },
  ],
};

type Handlers = {
  registry?: () => Promise<unknown>;
  review?: () => Promise<unknown>;
  commit?: () => Promise<unknown>;
};

const json = (body: unknown) => ({ ok: true, json: async () => body });

function mockFetch(handlers: Handlers = {}) {
  global.fetch = jest.fn(async (url: RequestInfo | URL) => {
    const target = String(url);
    if (target === '/api/primitives') {
      return handlers.registry ? handlers.registry() : json({ success: true, primitives: REGISTRY });
    }
    if (target.endsWith('/import/review')) {
      return handlers.review ? handlers.review() : json({ success: true, review: REVIEW });
    }
    if (target.endsWith('/api/primitives/import')) {
      return handlers.commit ? handlers.commit() : json({ success: true, created: 1, results: [] });
    }
    throw new Error(`Unexpected fetch: ${target}`);
  }) as unknown as typeof fetch;
}

/** The parsed body of the first call to `path`. */
function bodyOf(path: string): { schema: typeof OVER_WALKING_DOC } {
  const call = (global.fetch as jest.Mock).mock.calls.find(([url]) => String(url).endsWith(path));
  expect(call).toBeTruthy();
  return JSON.parse(call[1].body as string);
}

function renderWizard() {
  const props = { onClose: jest.fn(), onComplete: jest.fn(), onMessage: jest.fn() };
  render(
    <PrimitiveImportDialog
      {...props}
      initialSource={{ sourceKind: 'json-schema', sourceMethod: 'paste', document: OVER_WALKING_DOC, label: 'types.json' }}
    />,
  );
  return props;
}

const setNamespace = (value: string) =>
  fireEvent.change(screen.getByLabelText(/target namespace/i), { target: { value } });
const escape = () => fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  jest.restoreAllMocks();
});

describe('PrimitiveImportDialog — the commit sends the reviewed document', () => {
  it('does not re-rewrite refs when the registry arrives after the review', async () => {
    let releaseRegistry: () => void = () => {};
    const registryGate = new Promise<void>((resolve) => { releaseRegistry = resolve; });
    mockFetch({
      registry: async () => {
        await registryGate;
        return json({ success: true, primitives: REGISTRY });
      },
    });
    renderWizard();
    setNamespace('tenant/acme/v1/types');

    // Reviewed before the registry is known: the ref goes out as written.
    await userEvent.click(screen.getByRole('button', { name: /continue to review/i }));
    await screen.findByRole('button', { name: /^import 1 selected/i });
    const reviewed = bodyOf('/import/review').schema;
    expect(reviewed.$defs.position.properties.href.$ref).toBe('../../../../../std/v0/types/uri');

    // The registry arrives now, which would repair the ref differently.
    await act(async () => {
      releaseRegistry();
      await registryGate;
    });

    await userEvent.click(screen.getByRole('button', { name: /^import 1 selected/i }));
    await waitFor(() =>
      expect((global.fetch as jest.Mock).mock.calls.some(([url]) => String(url).endsWith('/api/primitives/import'))).toBe(true),
    );
    expect(bodyOf('/api/primitives/import').schema).toEqual(reviewed);
  });
});

describe('PrimitiveImportDialog — dismissal', () => {
  it('asks before discarding a loaded source', async () => {
    mockFetch();
    const props = renderWizard();

    escape();
    expect(await screen.findByTestId('dialog-dismiss-confirm')).toHaveTextContent('Discard this import?');
    expect(props.onClose).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('dialog-dismiss-discard'));
    expect(props.onClose).toHaveBeenCalledTimes(1);
  });

  it('ignores Escape while the import is in flight', async () => {
    let finish: (value: unknown) => void = () => {};
    mockFetch({ commit: () => new Promise((resolve) => { finish = resolve; }) });
    const props = renderWizard();

    await userEvent.click(screen.getByRole('button', { name: /continue to review/i }));
    await userEvent.click(await screen.findByRole('button', { name: /^import 1 selected/i }));
    await screen.findByRole('button', { name: 'Importing…' });

    escape();
    expect(props.onClose).not.toHaveBeenCalled();
    expect(screen.queryByTestId('dialog-dismiss-confirm')).not.toBeInTheDocument();

    await act(async () => {
      finish(json({ success: true, created: 1, results: [] }));
    });
    await screen.findByRole('button', { name: 'Done' });
  });

  it('refreshes the list when the result step is dismissed without pressing Done', async () => {
    mockFetch();
    const props = renderWizard();

    await userEvent.click(screen.getByRole('button', { name: /continue to review/i }));
    await userEvent.click(await screen.findByRole('button', { name: /^import 1 selected/i }));
    await screen.findByRole('button', { name: 'Done' });

    escape();
    expect(props.onComplete).toHaveBeenCalledTimes(1);
    expect(props.onClose).not.toHaveBeenCalled();
    expect(screen.queryByTestId('dialog-dismiss-confirm')).not.toBeInTheDocument();
  });
});
