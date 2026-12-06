/**
 * Import Done step: "Undo import" (RCU-28, #7832).
 *
 * An import into a project that already existed must never offer to delete that project: the
 * button reads **Remove imported version**, and its confirmation names the version and says the
 * project is kept. An import that created its project keeps **Undo import**, and its confirmation
 * names the project it deletes. Nothing is undone until the confirmation is accepted.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { beforeEach, describe, expect, it, jest } from '@jest/globals';

const getImportStatus = jest.fn<(jobId: string) => Promise<unknown>>();
const rollbackCompletedImport = jest.fn<(jobId: string) => Promise<{ success: boolean; error?: string }>>();

jest.mock('next/navigation', () => ({ useRouter: () => ({ push: jest.fn(), refresh: jest.fn() }) }));
jest.mock('@lib/db/import-actions', () => ({
  getImportStatus: (jobId: string) => getImportStatus(jobId),
  rollbackCompletedImport: (jobId: string) => rollbackCompletedImport(jobId),
}));
jest.mock('@/app/components/ade/dashboard/SchemaVersionScoringPanel', () => ({
  SchemaVersionScoringPanel: () => null,
}));

import ImportCompletePanel from '@/app/components/ade/dashboard/ImportCompletePanel';

/**
 * A completed import's status.
 *
 * @param projectCreated Whether the import created its project.
 * @param summary Extra summary fields.
 * @returns The status `getImportStatus` resolves to.
 */
function completed(projectCreated: boolean, summary: Record<string, unknown> = {}) {
  return {
    state: 'completed',
    projectCreated,
    result: { projectId: 'p-1', versionId: 'ver-uuid-1' },
    events: [],
    summary: {
      classesCreated: 1,
      propertiesCreated: 1,
      pathsImported: 0,
      warnings: 0,
      failed: 0,
      classes: [],
      projectName: 'Shop',
      versionId: '2.0.0',
      ...summary,
    },
  };
}

beforeEach(() => {
  getImportStatus.mockReset();
  rollbackCompletedImport.mockReset();
  rollbackCompletedImport.mockResolvedValue({ success: true });
});

describe('import Done: undo into an existing project (#7832)', () => {
  it('offers to remove only the imported version, and names it before removing it', async () => {
    getImportStatus.mockResolvedValue(completed(false));
    render(<ImportCompletePanel jobId="job-1" />);

    const button = await screen.findByRole('button', { name: /remove imported version/i });
    expect(screen.queryByRole('button', { name: /^undo import$/i })).not.toBeInTheDocument();

    fireEvent.click(button);
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Remove version "2.0.0" from "Shop"?');
    expect(dialog).toHaveTextContent('The project and its other versions are kept.');
    expect(dialog).not.toHaveTextContent(/delete project/i);
    expect(rollbackCompletedImport).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Remove version' }));
    await waitFor(() => expect(rollbackCompletedImport).toHaveBeenCalledWith('job-1'));
    expect(await screen.findByText(/the project and its other versions were kept/i)).toBeInTheDocument();
  });

  it('cancelling the confirmation undoes nothing', async () => {
    getImportStatus.mockResolvedValue(completed(false));
    render(<ImportCompletePanel jobId="job-1" />);

    fireEvent.click(await screen.findByRole('button', { name: /remove imported version/i }));
    await screen.findByRole('alertdialog');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument());
    expect(rollbackCompletedImport).not.toHaveBeenCalled();
  });

  it('keeps the dialog open with the reason when the version cannot be removed', async () => {
    getImportStatus.mockResolvedValue(completed(false));
    rollbackCompletedImport.mockResolvedValue({ success: false, error: 'Another version was created from it' });
    render(<ImportCompletePanel jobId="job-1" />);

    fireEvent.click(await screen.findByRole('button', { name: /remove imported version/i }));
    fireEvent.click(await screen.findByRole('button', { name: 'Remove version' }));

    const dialog = await screen.findByRole('alertdialog');
    await waitFor(() => expect(dialog).toHaveTextContent('Another version was created from it'));
  });

  it('offers no undo when the import was skipped as a duplicate version', async () => {
    getImportStatus.mockResolvedValue(completed(false, { skippedDuplicateVersion: true }));
    render(<ImportCompletePanel jobId="job-1" />);

    await screen.findByRole('button', { name: /download error report/i });
    expect(screen.queryByRole('button', { name: /remove imported version|undo import/i })).not.toBeInTheDocument();
  });
});

describe('import Done: undo of a created project', () => {
  it('names the project it deletes', async () => {
    getImportStatus.mockResolvedValue(completed(true));
    render(<ImportCompletePanel jobId="job-1" />);

    fireEvent.click(await screen.findByRole('button', { name: 'Undo import' }));
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Delete project "Shop"?');

    fireEvent.click(screen.getByRole('button', { name: 'Delete project' }));
    await waitFor(() => expect(rollbackCompletedImport).toHaveBeenCalledWith('job-1'));
    expect(await screen.findByText(/the created project and all imported data have been removed/i)).toBeInTheDocument();
  });
});
