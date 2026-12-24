/**
 * Import Done step: the next actions (REL-22, #8114).
 *
 * After a successful import the first button opens the project's findings, the second its
 * versions; "View in Designer" shows only when a Designer is configured; no switched-off
 * button, "Coming soon" or "Canvas" is left; the error report shows only with something to report.
 */

import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import { beforeEach, describe, expect, it, jest } from '@jest/globals';

const getImportStatus = jest.fn<(jobId: string) => Promise<unknown>>();
const push = jest.fn();
const designerHref = jest.fn<() => string | null>();

jest.mock('next/navigation', () => ({ useRouter: () => ({ push, refresh: jest.fn() }) }));
jest.mock('@lib/db/import-actions', () => ({
  getImportStatus: (jobId: string) => getImportStatus(jobId),
  rollbackCompletedImport: jest.fn(),
}));
jest.mock('@lib/external-links', () => ({ buildDesignerEditorHref: () => designerHref() }));
jest.mock('@/app/components/ade/dashboard/SchemaVersionScoringPanel', () => ({
  SchemaVersionScoringPanel: () => null,
}));

import ImportCompletePanel from '@/app/components/ade/dashboard/ImportCompletePanel';

/** A completed import's status; `summary` overrides summary fields. */
function completed(summary: Record<string, unknown> = {}, extra: Record<string, unknown> = {}) {
  return {
    state: 'completed',
    projectCreated: true,
    result: { projectId: 'p 1', versionId: 'ver-1' },
    events: [],
    summary: { classesCreated: 1, warnings: 0, failed: 0, classes: [], projectName: 'Shop', versionId: '1.0.0', ...summary },
    ...extra,
  };
}

beforeEach(() => {
  getImportStatus.mockReset();
  push.mockReset();
  designerHref.mockReset();
  designerHref.mockReturnValue(null);
});

describe('import Done: next actions (#8114)', () => {
  it('opens the findings first, then the versions, and leaves nothing switched off', async () => {
    getImportStatus.mockResolvedValue(completed());
    render(<ImportCompletePanel jobId="job-1" />);

    const fix = await screen.findByRole('button', { name: /see what to fix/i });
    const open = screen.getByRole('button', { name: /open project/i });
    expect(fix.compareDocumentPosition(open) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    fireEvent.click(fix);
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/lint-workspace?projectId=p%201&sort=severity');
    fireEvent.click(open);
    expect(push).toHaveBeenLastCalledWith('/ade/dashboard/versions?projectId=p%201');

    for (const button of screen.getAllByRole('button')) expect(button).toBeEnabled();
    expect(document.body).not.toHaveTextContent(/coming soon|canvas|designer|generate docs|import another|schedule re-import/i);
  });

  it('shows View in Designer after the two, only when a Designer is configured', async () => {
    designerHref.mockReturnValue('/designer?projectId=p-1');
    getImportStatus.mockResolvedValue(completed());
    render(<ImportCompletePanel jobId="job-1" />);

    const designer = await screen.findByRole('button', { name: /view in designer/i });
    const open = screen.getByRole('button', { name: /open project/i });
    expect(open.compareDocumentPosition(designer) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.click(designer);
    expect(push).toHaveBeenLastCalledWith('/designer?projectId=p-1');
    expect(document.body).not.toHaveTextContent(/canvas/i);
  });

  it('offers the error report only when there is a warning or an error to report', async () => {
    getImportStatus.mockResolvedValue(completed());
    const { unmount } = render(<ImportCompletePanel jobId="job-1" />);
    await screen.findByRole('button', { name: /see what to fix/i });
    expect(screen.queryByRole('button', { name: /download error report/i })).not.toBeInTheDocument();
    unmount();

    getImportStatus.mockResolvedValue(completed({ warnings: 2 }));
    render(<ImportCompletePanel jobId="job-1" />);
    expect(await screen.findByRole('button', { name: /download error report/i })).toBeEnabled();
  });

  it('a preview offers nothing to open', async () => {
    getImportStatus.mockResolvedValue(completed({ dryRun: true }));
    render(<ImportCompletePanel jobId="job-1" />);
    await screen.findByText(/this was a preview only/i);
    expect(screen.queryByRole('button', { name: /see what to fix|open project/i })).not.toBeInTheDocument();
  });
});
