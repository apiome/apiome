/**
 * RCU-55 (#7859): the Versions page's wrong-revision saves and stale lists — the parts that can
 * be pinned without mounting the page. The page itself is covered in
 * `versions-hive-redesign.test.tsx` ("RCU-55"), and the POST route in
 * `api/has-class-schema-route.test.ts`.
 *
 *   1. `buildVersionEditMetadata` clears a deprecation field under every spelling the API has
 *      used, so a row carrying a legacy key can be cleared, and sets it under the current one only.
 *   2. `appendToChangelog` and `filterVersionsByLifecycle`.
 *   3. `useLatestRequest`: only the newest request of a loader is current.
 *   4. The merge conflict list, read-only: no resolution control the server would ignore.
 *   5. The relationship graph says a failed read failed, with a retry.
 *   6. The change-report panel drops a response for a revision the reader has left.
 */

import React from 'react';
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

jest.mock('@xyflow/react', () => ({
  ReactFlow: () => <div data-testid="react-flow" />,
  ReactFlowProvider: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  Background: () => null,
  Controls: () => null,
  MiniMap: () => null,
  BackgroundVariant: { Dots: 'dots' },
  useNodesState: (initial: unknown[]) => [initial, jest.fn(), jest.fn()],
  useEdgesState: (initial: unknown[]) => [initial, jest.fn(), jest.fn()],
}));
jest.mock('@xyflow/react/dist/style.css', () => ({}), { virtual: true });

import {
  appendToChangelog,
  buildVersionEditMetadata,
  filterVersionsByLifecycle,
} from '../src/app/components/ade/versions/versionsModel';
import { useLatestRequest } from '../src/app/hooks/useLatestRequest';
import { VersionMergeConflictList } from '../src/app/components/ade/dashboard/VersionMergeConflictList';
import RelationshipGraphDialog from '../src/app/ade/dashboard/versions/RelationshipGraphDialog';
import { VersionChangeReportPanel } from '../src/app/ade/dashboard/versions/VersionChangeReportPanel';

beforeAll(() => {
  global.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver;
});

describe('buildVersionEditMetadata', () => {
  const FORM = { lifecycle: 'stable', deprecationMessage: '', sunsetAtIso: null, successorRevisionId: '' };

  it('clears a legacy row: every spelling of each cleared field is sent as null', () => {
    const stored = {
      lifecycle: 'deprecated',
      sunset_date: '2026-09-30',
      successor_revision_id: 'rev-2',
      message: 'Use v2',
      custom: 'kept',
    };
    expect(buildVersionEditMetadata(stored, FORM)).toEqual({
      lifecycle: 'stable',
      custom: 'kept',
      deprecationMessage: null,
      message: null,
      sunsetAt: null,
      sunsetDate: null,
      sunset_date: null,
      successorRevisionId: null,
      successor_revision_id: null,
    });
  });

  it('sets a field under its current spelling and leaves the older ones out of the patch', () => {
    const stored = { sunsetDate: '2026-01-01T00:00:00.000Z', sunset_date: '2026-01-01', message: 'old', successor_revision_id: 'rev-1' };
    const metadata = buildVersionEditMetadata(stored, {
      lifecycle: 'deprecated',
      deprecationMessage: '  Migrate before sunset  ',
      sunsetAtIso: '2026-09-30T00:00:00.000Z',
      successorRevisionId: ' rev-2 ',
    });
    expect(metadata).toEqual({
      lifecycle: 'deprecated',
      deprecationMessage: 'Migrate before sunset',
      sunsetAt: '2026-09-30T00:00:00.000Z',
      successorRevisionId: 'rev-2',
    });
    // A null beside the new value would make apiome-rest clear the whole group.
    for (const key of ['sunsetDate', 'sunset_date', 'message', 'successor_revision_id']) {
      expect(metadata).not.toHaveProperty(key);
    }
  });

  it('takes missing stored metadata as empty and does not change what it was given', () => {
    const stored = { sunsetAt: '2026-09-30T00:00:00.000Z' };
    expect(buildVersionEditMetadata(null, FORM).lifecycle).toBe('stable');
    buildVersionEditMetadata(stored, FORM);
    expect(stored).toEqual({ sunsetAt: '2026-09-30T00:00:00.000Z' });
  });
});

describe('appendToChangelog', () => {
  it('appends under a rule, or returns the addition alone', () => {
    expect(appendToChangelog(' - added: A \n', '\n# Breaking\n')).toBe('- added: A\n\n---\n\n# Breaking');
    expect(appendToChangelog(null, '# Breaking')).toBe('# Breaking');
    expect(appendToChangelog('   ', '# Breaking')).toBe('# Breaking');
    expect(appendToChangelog('- added: A', '  ')).toBe('- added: A');
  });
});

describe('filterVersionsByLifecycle', () => {
  const versions = [
    { id: 'a' },
    { id: 'b', lifecycle: 'deprecated' },
    { id: 'c', lifecycle: 'Beta' },
    { id: 'd', lifecycle: 'stable' },
  ];

  it('returns the same list with no filter', () => {
    expect(filterVersionsByLifecycle(versions, '')).toBe(versions);
  });

  it('keeps the revisions in the lifecycle, reading a missing one as stable', () => {
    expect(filterVersionsByLifecycle(versions, 'stable').map((v) => v.id)).toEqual(['a', 'd']);
    expect(filterVersionsByLifecycle(versions, 'deprecated').map((v) => v.id)).toEqual(['b']);
    expect(filterVersionsByLifecycle(versions, 'beta').map((v) => v.id)).toEqual(['c']);
    expect(filterVersionsByLifecycle(versions, 'archived')).toEqual([]);
  });
});

describe('useLatestRequest', () => {
  it('keeps only the newest request current, and invalidate leaves none', () => {
    const { result, rerender } = renderHook(() => useLatestRequest());
    const first = result.current.begin();
    expect(first()).toBe(true);
    const second = result.current.begin();
    expect(first()).toBe(false);
    expect(second()).toBe(true);
    result.current.invalidate();
    expect(second()).toBe(false);
    // Stable across renders, so it is safe in a dependency list.
    const before = result.current;
    rerender();
    expect(result.current).toBe(before);
  });
});

describe('the merge conflict list, read-only', () => {
  const CONFLICTS = [
    { path: 'components.schemas.Refund', kinds: ['modified'] },
    { path: 'components.schemas.Payout', kinds: ['removed'] },
  ];

  it('lists the paths without a resolution control, and says the merge cannot be applied', () => {
    render(<VersionMergeConflictList conflicts={CONFLICTS} targetBranchName="main" sourceBranchName="feature" readOnly />);
    expect(screen.getByText('components.schemas.Refund')).toBeInTheDocument();
    expect(screen.getByText('components.schemas.Payout')).toBeInTheDocument();
    expect(screen.getByTestId('merge-conflicts-lede')).toHaveTextContent('This merge cannot be applied here');
    expect(screen.queryByRole('button', { name: 'Mine' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Theirs' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Manual' })).toBeNull();
    expect(screen.queryByRole('columnheader', { name: 'Resolution' })).toBeNull();
    expect(screen.queryByText(/Bulk/)).toBeNull();
  });

  it('narrows the rows with the path filter', () => {
    render(<VersionMergeConflictList conflicts={CONFLICTS} targetBranchName="main" sourceBranchName="feature" readOnly />);
    fireEvent.change(screen.getByLabelText('Filter paths'), { target: { value: 'Payout' } });
    expect(screen.queryByText('components.schemas.Refund')).toBeNull();
    expect(screen.getByText('components.schemas.Payout')).toBeInTheDocument();
  });

  it('still offers the resolution controls when it is not read-only', () => {
    const onResolve = jest.fn();
    render(
      <VersionMergeConflictList
        conflicts={CONFLICTS.slice(0, 1)}
        targetBranchName="main"
        sourceBranchName="feature"
        resolutions={{}}
        onResolve={onResolve}
        onBulkResolve={jest.fn()}
      />
    );
    fireEvent.click(screen.getByTitle('Keep target (main) at this path'));
    expect(onResolve).toHaveBeenCalledWith('components.schemas.Refund', 'mine');
  });
});

describe('the relationship graph dialog', () => {
  const VERSION = { id: 'v1', version_id: '1.1.0' };

  it('says a failed read failed, with a retry — not "no classes yet"', () => {
    const onRetry = jest.fn();
    render(
      <RelationshipGraphDialog
        open
        onOpenChange={jest.fn()}
        version={VERSION}
        projectName="Payments API"
        classesWithProperties={null}
        error="Classes unavailable"
        onRetry={onRetry}
      />
    );
    const error = screen.getByTestId('relationship-graph-error');
    expect(error).toHaveTextContent("Couldn't load this version's classes");
    expect(error).toHaveTextContent('Classes unavailable');
    expect(screen.queryByText('This version has no classes yet.')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    expect(onRetry).toHaveBeenCalled();
  });

  it('still says a revision with no classes has none', () => {
    render(
      <RelationshipGraphDialog open onOpenChange={jest.fn()} version={VERSION} projectName="Payments API" classesWithProperties={[]} />
    );
    expect(screen.getByText('This version has no classes yet.')).toBeInTheDocument();
    expect(screen.queryByTestId('relationship-graph-error')).toBeNull();
  });
});

describe('the Change report panel, when a response arrives late', () => {
  const revision = (id: string, label: string) => ({
    id,
    project_id: 'p1',
    creator_id: 'user-a',
    version_id: label,
    published: true,
    shortMessage: label,
  });
  const report = (text: string) => ({
    effectiveHeaderSnapshot: `# ${text}`,
    effectiveRenderedBody: `Body of ${text}`,
    effectiveFootnoteSnapshot: '',
  });

  it('drops the report of a revision the reader has left, so its text is never saved to another', async () => {
    let releaseA: () => void = () => {};
    const patches: Array<{ url: string; body: { editedRenderedBody?: string } }> = [];
    global.fetch = jest.fn((url: string, init?: RequestInit) => {
      const reply = (body: unknown) => ({ ok: true, json: async () => body });
      if (url.startsWith('/api/change-report-template-versions')) {
        return Promise.resolve(reply({ success: true, templates: [] }));
      }
      if (init?.method === 'PATCH') {
        patches.push({ url, body: JSON.parse(String(init.body)) });
        return Promise.resolve(reply({ success: true, report: report('B') }));
      }
      if (url.startsWith('/api/versions/rev-a/change-report')) {
        // Revision A's read is slow: it answers only when the test lets it.
        return new Promise((resolve) => {
          releaseA = () => resolve(reply({ success: true, report: report('A') }));
        });
      }
      return Promise.resolve(reply({ success: true, report: report('B') }));
    }) as unknown as typeof fetch;

    const { rerender } = render(
      <VersionChangeReportPanel projectId="p1" versions={[revision('rev-a', '1.0.0')]} currentUserId="user-a" effectiveIsAdmin />
    );
    await waitFor(() =>
      expect((global.fetch as jest.Mock).mock.calls.some(([url]) => String(url).startsWith('/api/versions/rev-a/'))).toBe(true)
    );
    // The reader moves to revision B before A has answered.
    rerender(
      <VersionChangeReportPanel projectId="p1" versions={[revision('rev-b', '2.0.0')]} currentUserId="user-a" effectiveIsAdmin />
    );
    expect(await screen.findByText('Body of B')).toBeInTheDocument();

    await act(async () => {
      releaseA();
    });
    expect(screen.getByText('Body of B')).toBeInTheDocument();
    expect(screen.queryByText('Body of A')).toBeNull();
  });
});
