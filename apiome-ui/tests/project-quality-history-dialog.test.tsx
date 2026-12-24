/**
 * The project scores dialog over the server's history — QOT-1.1 (#7923).
 *
 * The Trend tab carries the "shown as recorded" note in place of "recorded in this browser",
 * names each score's version and source, and flags an incomplete one; the Quality tab shows the
 * per-axis scores and the coverage line; the Lint tab the counts by severity and by rule.
 */

import React from 'react';
import { describe, expect, it, jest } from '@jest/globals';
import { fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';

import { ProjectQualityHistoryDialog } from '@/app/components/ade/dashboard/ProjectQualityHistoryDialog';
import { QUALITY_HISTORY_NOTE, type ProjectQualitySnapshot } from '@/app/utils/quality-history';

const HISTORY: ProjectQualitySnapshot[] = [
  {
    id: 'a',
    recordedAt: '2026-12-01T10:00:00.000Z',
    overall: 70,
    grade: 'C',
    versionLabel: '1.0.0',
    source: 'backfill',
    rulesVersionsKnown: false,
    coverage: null,
  },
  {
    id: 'b',
    recordedAt: '2026-12-20T10:00:00.000Z',
    overall: 84,
    grade: 'B',
    versionLabel: '1.1.0',
    source: 'publish',
    categories: [
      { id: 'documentation', label: 'Documentation', percent: 75 },
      { id: 'naming', label: 'Naming', percent: 95 },
    ],
    severityCounts: { error: 1, warning: 3, info: 0 },
    ruleCounts: { 'naming.property-name': 3, 'documentation.operation-missing-summary': 1 },
    coverage: {
      rules: { applicable: 12, ran: 11, skipped: 2, errored: 1 },
      objects: null,
      complete: false,
    },
    incomplete: true,
    rulesVersionsKnown: true,
  },
];

function renderDialog(history: ProjectQualitySnapshot[] = HISTORY) {
  render(
    <ProjectQualityHistoryDialog
      open
      onOpenChange={jest.fn()}
      projectName="Pets"
      projectId="p1"
      history={history}
    />
  );
  return screen.getByRole('dialog');
}

describe('ProjectQualityHistoryDialog over the server history', () => {
  it('says scores are shown as recorded, not kept in this browser', () => {
    const dialog = renderDialog();
    expect(within(dialog).getByTestId('project-scores-note')).toHaveTextContent(QUALITY_HISTORY_NOTE);
    expect(within(dialog).queryByText(/recorded in this browser/i)).toBeNull();
  });

  it('lists each score with its version and source, newest first, and flags an incomplete one', () => {
    const dialog = renderDialog();
    const rows = within(dialog).getAllByRole('row').slice(1);
    expect(rows).toHaveLength(2);
    expect(within(rows[0]).getByText('1.1.0')).toBeInTheDocument();
    expect(within(rows[0]).getByText('Publish')).toBeInTheDocument();
    expect(within(rows[0]).getByText('Incomplete')).toBeInTheDocument();
    expect(within(rows[1]).getByText('Before history')).toBeInTheDocument();
    expect(within(rows[1]).queryByText('Incomplete')).toBeNull();
  });

  it('shows the per-axis scores, the coverage and the incomplete warning on the Quality tab', () => {
    const dialog = renderDialog();
    fireEvent.click(within(dialog).getByTestId('project-scores-tab-quality'));
    expect(within(dialog).getByText('Grade B')).toBeInTheDocument();
    expect(within(dialog).getByText('Naming')).toBeInTheDocument();
    expect(within(dialog).getByText('95 / 100')).toBeInTheDocument();
    expect(within(dialog).getByTestId('project-scores-coverage')).toHaveTextContent(
      '11 of 12 rules ran · 2 skipped · 1 errored'
    );
    expect(within(dialog).getByTestId('project-scores-incomplete')).toBeInTheDocument();
  });

  it('shows the counts by severity and by rule on the Lint tab', () => {
    const dialog = renderDialog();
    fireEvent.click(within(dialog).getByTestId('project-scores-tab-lint'));
    expect(dialog).toHaveTextContent('1 error, 3 warnings, 0 infos.');
    const rules = within(dialog).getAllByText(/^(naming|documentation)\./).map((node) => node.textContent);
    expect(rules).toEqual(['naming.property-name', 'documentation.operation-missing-summary']);
  });

  it('says what will be recorded when a snapshot only has the overall score', () => {
    const dialog = renderDialog([HISTORY[0]]);
    fireEvent.click(within(dialog).getByTestId('project-scores-tab-quality'));
    expect(within(dialog).getByText('This snapshot only records the overall score (70)')).toBeInTheDocument();
  });

  it('has an empty state when nothing was recorded', () => {
    const dialog = renderDialog([]);
    expect(within(dialog).getByText('No snapshots yet')).toBeInTheDocument();
  });
});
