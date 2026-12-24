/**
 * Render tests for the dashboard first-run checklist component (#3614; redrawn by HIVE-4.6,
 * #5300).
 *
 * The redesign is a re-skin with one behavioural change, so this suite is split in two. The
 * first block is the *contract* the mockup's "Keeps (1:1)" list fixes and the ticket's second
 * acceptance criterion repeats — same five steps, same completion derivation, same
 * `ade.dashboard.firstRunChecklist.dismissed` key — asserted through the new markup so a future
 * re-skin cannot quietly drop one. The second block covers what HIVE-4.6 added: exactly one step
 * marked "Next" and carrying the only button, and the finished card offering Browse.
 */

import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

// next/link → plain anchor so the component renders without app-router context.
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a href={typeof href === 'string' ? href : '#'} {...rest}>
      {children}
    </a>
  ),
}));

import { FirstRunChecklist } from '@/app/components/ade/dashboard/FirstRunChecklist';
import {
  BROWSE_OPENED_KEY,
  FIRST_RUN_DISMISS_KEY,
  REPORT_OPENED_KEY,
  TOTAL_STEPS,
  type ChecklistSignal,
} from '@/app/components/ade/dashboard/firstRunChecklist';

/** A workspace holding only the sample: the stats leave the sample out. */
const EMPTY: ChecklistSignal = { own_project_ids: [], own_published_projects: 0, own_improved_projects: 0, own_clean_projects: 0 };
/** Imported and published, score improved; the reader has opened nothing yet. */
const PUBLISHED: ChecklistSignal = { own_project_ids: ['p1'], own_published_projects: 1, own_improved_projects: 1, own_clean_projects: 0 };
/** Imported, scored better, not published: "Publish it" is the next step once the report was seen. */
const UNPUBLISHED: ChecklistSignal = { own_project_ids: ['p1'], own_published_projects: 0, own_improved_projects: 1, own_clean_projects: 0 };

/** The heading the unfinished card shows — the handle the dismissal assertions use. */
const OPEN_HEADING = 'Get to your first published spec';

const step = (id: string) => document.querySelector(`[data-step="${id}"]`);

beforeEach(() => {
  window.localStorage.clear();
});

describe('FirstRunChecklist — the five steps', () => {
  it('shows the same five steps, in order', () => {
    render(<FirstRunChecklist stats={EMPTY} />);
    const ids = Array.from(document.querySelectorAll('[data-step]')).map((el) => el.getAttribute('data-step'));
    expect(ids).toEqual(['import', 'score', 'fix', 'publish', 'browse']);
    expect(screen.getByText('Import an API')).toBeInTheDocument();
    expect(screen.getByText('See its score')).toBeInTheDocument();
    expect(screen.getByText('Fix the top finding')).toBeInTheDocument();
    expect(screen.getByText('Publish it')).toBeInTheDocument();
    expect(screen.getByText('View it in Browse')).toBeInTheDocument();
    expect(screen.queryByText(/Cut a version/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Create your first project/)).not.toBeInTheDocument();
  });

  it('shows 0 of 5 done, with "Import an API" next, for a workspace holding only the sample', () => {
    render(<FirstRunChecklist stats={EMPTY} />);
    expect(screen.getByText(`0 / ${TOTAL_STEPS} done`)).toBeInTheDocument();
    expect(screen.getByText(OPEN_HEADING)).toBeInTheDocument();
    expect(screen.queryByText("You're all set")).not.toBeInTheDocument();
    const next = document.querySelectorAll('.home-step--next');
    expect(next).toHaveLength(1);
    expect(next[0]).toHaveAttribute('data-step', 'import');
  });

  it('opens the import wizard from "Import an API", as Import a spec on Home does', () => {
    render(<FirstRunChecklist stats={EMPTY} />);
    const link = screen.getByRole('link', { name: /Import a spec/ });
    expect(link.getAttribute('href')).toMatch(/^\/ade\/dashboard\/projects\?/);
    expect(link.getAttribute('href')).toContain('import');
  });

  it('ticks "See its score" once the reader has opened the report of their project', () => {
    window.localStorage.setItem(REPORT_OPENED_KEY, JSON.stringify(['p1']));
    render(<FirstRunChecklist stats={UNPUBLISHED} />);
    expect(step('import')).toHaveClass('home-step--done');
    expect(step('score')).toHaveClass('home-step--done');
    expect(step('fix')).toHaveClass('home-step--done');
    expect(step('publish')).not.toHaveClass('home-step--done');
    expect(step('browse')).not.toHaveClass('home-step--done');
  });

  it('does not tick "See its score" for a report opened on another project', () => {
    window.localStorage.setItem(REPORT_OPENED_KEY, JSON.stringify(['the-sample']));
    render(<FirstRunChecklist stats={UNPUBLISHED} />);
    expect(step('score')).not.toHaveClass('home-step--done');
  });

  it('records Browse as opened only when the card is used after publishing', () => {
    window.localStorage.setItem(REPORT_OPENED_KEY, JSON.stringify(['p1']));
    render(<FirstRunChecklist stats={PUBLISHED} />);
    expect(step('browse')).not.toHaveClass('home-step--done');
    fireEvent.click(screen.getByRole('link', { name: /Open Browse/ }));
    expect(window.localStorage.getItem(BROWSE_OPENED_KEY)).toBe('1');
    expect(screen.getByText("You're all set")).toBeInTheDocument();
  });

  it('dismisses and persists the dismissal under the documented key', async () => {
    render(<FirstRunChecklist stats={EMPTY} />);
    fireEvent.click(screen.getByLabelText('Dismiss getting-started checklist'));
    await waitFor(() => {
      expect(screen.queryByText(OPEN_HEADING)).not.toBeInTheDocument();
    });
    expect(window.localStorage.getItem(FIRST_RUN_DISMISS_KEY)).toBe('1');
  });

  it('stays hidden when already dismissed', async () => {
    window.localStorage.setItem(FIRST_RUN_DISMISS_KEY, '1');
    render(<FirstRunChecklist stats={EMPTY} />);
    await waitFor(() => {
      expect(screen.queryByText(OPEN_HEADING)).not.toBeInTheDocument();
    });
  });
});

describe('FirstRunChecklist — what HIVE-4.6 added', () => {
  it('marks exactly one step Next, and gives only that step a button', () => {
    window.localStorage.setItem(REPORT_OPENED_KEY, JSON.stringify(['p1']));
    render(<FirstRunChecklist stats={UNPUBLISHED} />);

    const next = document.querySelectorAll('.home-step--next');
    expect(next).toHaveLength(1);
    expect(next[0]).toHaveAttribute('data-step', 'publish');
    expect(screen.getByText('Next')).toBeInTheDocument();

    // One link inside the step grid, on the Next step, pointing at the route that step is about.
    const stepLinks = document.querySelectorAll('.home-steps a');
    expect(stepLinks).toHaveLength(1);
    expect(stepLinks[0]).toHaveAttribute('href', '/ade/dashboard/versions');
  });

  it('marks no step Next once every step is done', () => {
    window.localStorage.setItem(REPORT_OPENED_KEY, JSON.stringify(['p1']));
    window.localStorage.setItem(BROWSE_OPENED_KEY, '1');
    render(<FirstRunChecklist stats={PUBLISHED} />);
    expect(document.querySelectorAll('.home-step--next')).toHaveLength(0);
    expect(screen.queryByText('Next')).not.toBeInTheDocument();
  });

  it('offers Browse in a new tab once the path is finished', () => {
    window.localStorage.setItem(REPORT_OPENED_KEY, JSON.stringify(['p1']));
    window.localStorage.setItem(BROWSE_OPENED_KEY, '1');
    render(<FirstRunChecklist stats={PUBLISHED} />);
    const browse = screen.getByRole('link', { name: /Open Browse/ });
    expect(browse).toHaveAttribute('target', '_blank');
    expect(browse).toHaveAttribute('rel', expect.stringContaining('noopener'));
  });

  it('does not offer Browse while steps remain', () => {
    render(<FirstRunChecklist stats={UNPUBLISHED} />);
    expect(screen.queryByRole('link', { name: /Open Browse/ })).not.toBeInTheDocument();
  });

  it('draws one hex cell per step, filled up to the completed count', () => {
    window.localStorage.setItem(REPORT_OPENED_KEY, JSON.stringify(['p1']));
    render(<FirstRunChecklist stats={UNPUBLISHED} />);
    const cells = document.querySelectorAll('.home-hex__cell');
    expect(cells).toHaveLength(TOTAL_STEPS);
    expect(document.querySelectorAll('.home-hex__cell[data-on="true"]')).toHaveLength(3);
  });

  it('hides the hex progress from assistive tech, which reads the badge instead', () => {
    window.localStorage.setItem(REPORT_OPENED_KEY, JSON.stringify(['p1']));
    render(<FirstRunChecklist stats={UNPUBLISHED} />);
    const hex = document.querySelector('.home-hex');
    expect(hex).toHaveAttribute('aria-hidden', 'true');
    expect(screen.getByText(`3 / ${TOTAL_STEPS} done`)).toBeInTheDocument();
  });
});
