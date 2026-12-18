/**
 * Import Done step: a status that could not be read is not a completed import (RCU-70, #7874).
 *
 * The panel used to start in the `completed` state and only log a failed status call, so it showed
 * "Import Complete!" with zero counts whenever the status could not be read.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import { afterEach, beforeEach, describe, expect, it, jest } from '@jest/globals';

const getImportStatus = jest.fn<(jobId: string) => Promise<unknown>>();

jest.mock('next/navigation', () => ({ useRouter: () => ({ push: jest.fn(), refresh: jest.fn() }) }));
jest.mock('@lib/db/import-actions', () => ({
  getImportStatus: (jobId: string) => getImportStatus(jobId),
  rollbackCompletedImport: jest.fn(),
}));
jest.mock('@/app/components/ade/dashboard/SchemaVersionScoringPanel', () => ({
  SchemaVersionScoringPanel: () => null,
}));

import ImportCompletePanel from '@/app/components/ade/dashboard/ImportCompletePanel';

const COMPLETED = {
  state: 'completed',
  projectCreated: true,
  result: { projectId: 'p-1', versionId: 'ver-uuid-1' },
  events: [],
  summary: {
    classesCreated: 3,
    propertiesCreated: 7,
    pathsImported: 2,
    warnings: 0,
    failed: 0,
    classes: [],
    projectName: 'Shop',
    versionId: '1.0.0',
  },
};

let consoleErrorSpy: ReturnType<typeof jest.spyOn>;

beforeEach(() => {
  getImportStatus.mockReset();
  consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation(() => {});
});

afterEach(() => {
  consoleErrorSpy.mockRestore();
});

describe('import Done: the status could not be read (#7874)', () => {
  it('does not claim the import completed', async () => {
    getImportStatus.mockRejectedValue(new Error('Session expired'));
    render(<ImportCompletePanel jobId="job-1" />);

    const unknown = await screen.findByTestId('import-status-unknown');
    expect(unknown).toHaveTextContent('Import status unavailable');
    expect(unknown).toHaveTextContent('Session expired');
    expect(screen.queryByText('Import Complete!')).not.toBeInTheDocument();
    expect(screen.queryByText('Import Summary')).not.toBeInTheDocument();
    expect(screen.queryByText('Classes imported')).not.toBeInTheDocument();
  });

  it('treats an empty status as unread', async () => {
    getImportStatus.mockResolvedValue(null);
    render(<ImportCompletePanel jobId="job-1" />);

    expect(await screen.findByTestId('import-status-unknown')).toBeInTheDocument();
    expect(screen.queryByText('Import Complete!')).not.toBeInTheDocument();
  });

  it('shows the real result after Try again', async () => {
    getImportStatus.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(COMPLETED);
    render(<ImportCompletePanel jobId="job-1" />);

    fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));

    expect(await screen.findByText('Import Complete!')).toBeInTheDocument();
    expect(screen.queryByTestId('import-status-unknown')).not.toBeInTheDocument();
    await waitFor(() => expect(getImportStatus).toHaveBeenCalledTimes(2));
  });

  it('still shows a completed import as completed', async () => {
    getImportStatus.mockResolvedValue(COMPLETED);
    render(<ImportCompletePanel jobId="job-1" />);

    expect(await screen.findByText('Import Complete!')).toBeInTheDocument();
  });
});
