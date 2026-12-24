/**
 * Unit tests for the first-run checklist pure logic + storage (#3614; steps redone by #8113).
 */

import {
  BROWSE_OPENED_KEY,
  EMPTY_CHECKLIST_SIGNAL,
  FIRST_RUN_DISMISS_KEY,
  REPORT_OPENED_KEY,
  TOTAL_STEPS,
  allComplete,
  checklistSignalFrom,
  clearDismissed,
  completedCount,
  deriveCompletion,
  isDismissed,
  readPersonalProgress,
  recordBrowseOpened,
  recordReportOpened,
  setDismissed,
  type ChecklistSignal,
  type PersonalProgress,
} from '@/app/components/ade/dashboard/firstRunChecklist';

const empty: ChecklistSignal = EMPTY_CHECKLIST_SIGNAL;
const none: PersonalProgress = { reportOpenedProjectIds: [], browseOpened: false };

/** Minimal in-memory Storage stand-in. */
function fakeStorage(): Storage {
  const map = new Map<string, string>();
  return {
    get length() {
      return map.size;
    },
    clear: () => map.clear(),
    getItem: (k: string) => (map.has(k) ? (map.get(k) as string) : null),
    key: (i: number) => Array.from(map.keys())[i] ?? null,
    removeItem: (k: string) => map.delete(k),
    setItem: (k: string, v: string) => map.set(k, v),
  } as Storage;
}

describe('deriveCompletion', () => {
  it('marks nothing done for a workspace holding only the sample (it is not counted)', () => {
    // The stats leave the sample out, so a workspace with only the sample looks like this.
    expect(deriveCompletion(empty, none)).toEqual({
      import: false,
      score: false,
      fix: false,
      publish: false,
      browse: false,
    });
    expect(completedCount(empty)).toBe(0);
    expect(allComplete(empty)).toBe(false);
  });

  it('ticks "import" only for a project other than the sample', () => {
    expect(deriveCompletion({ ...empty, own_project_ids: ['p1'] }).import).toBe(true);
  });

  it('ticks "score" only when the reader opened the report of one of their own projects', () => {
    const signal = { ...empty, own_project_ids: ['p1'] };
    expect(deriveCompletion(signal, none).score).toBe(false);
    expect(deriveCompletion(signal, { ...none, reportOpenedProjectIds: ['sample-id'] }).score).toBe(false);
    expect(deriveCompletion(signal, { ...none, reportOpenedProjectIds: ['sample-id', 'p1'] }).score).toBe(true);
  });

  it('ticks "fix" when a later score is higher than the first', () => {
    expect(deriveCompletion({ ...empty, own_improved_projects: 1 }).fix).toBe(true);
  });

  it('ticks "fix" for a scored project with no findings: nothing to fix', () => {
    expect(deriveCompletion({ ...empty, own_clean_projects: 1 }).fix).toBe(true);
  });

  it('ticks "fix" for nothing else', () => {
    const everythingElse: ChecklistSignal = { own_project_ids: ['p1'], own_published_projects: 1, own_improved_projects: 0, own_clean_projects: 0 };
    expect(deriveCompletion(everythingElse, { reportOpenedProjectIds: ['p1'], browseOpened: true }).fix).toBe(false);
  });

  it('ticks "publish" when a version of one of their projects is published', () => {
    expect(deriveCompletion({ ...empty, own_published_projects: 1 }).publish).toBe(true);
    expect(deriveCompletion(empty).publish).toBe(false);
  });

  it('ticks "browse" only after publishing and opening Browse', () => {
    expect(deriveCompletion({ ...empty, own_published_projects: 1 }, none).browse).toBe(false);
    expect(deriveCompletion(empty, { ...none, browseOpened: true }).browse).toBe(false);
    expect(deriveCompletion({ ...empty, own_published_projects: 1 }, { ...none, browseOpened: true }).browse).toBe(true);
  });

  it('is complete when every rule holds', () => {
    const signal: ChecklistSignal = { own_project_ids: ['p1'], own_published_projects: 1, own_improved_projects: 1, own_clean_projects: 0 };
    const personal = { reportOpenedProjectIds: ['p1'], browseOpened: true };
    expect(completedCount(signal, personal)).toBe(TOTAL_STEPS);
    expect(allComplete(signal, personal)).toBe(true);
  });
});

describe('checklistSignalFrom', () => {
  it('reads counts that pg returns as strings', () => {
    expect(
      checklistSignalFrom({ own_project_ids: ['a'], own_published_projects: '2', own_improved_projects: '1', own_clean_projects: '0' }),
    ).toEqual({ own_project_ids: ['a'], own_published_projects: 2, own_improved_projects: 1, own_clean_projects: 0 });
  });

  it('falls back to zero for a payload without the counts', () => {
    expect(checklistSignalFrom({})).toEqual(empty);
    expect(checklistSignalFrom(null)).toEqual(empty);
    expect(checklistSignalFrom({ own_project_ids: 'x', own_published_projects: 'nope' })).toEqual(empty);
  });
});

describe('personal progress storage', () => {
  it('records each opened report once and reads it back', () => {
    const storage = fakeStorage();
    recordReportOpened('p1', storage);
    recordReportOpened('p1', storage);
    recordReportOpened('p2', storage);
    expect(readPersonalProgress(storage).reportOpenedProjectIds).toEqual(['p1', 'p2']);
    expect(storage.getItem(REPORT_OPENED_KEY)).toBe('["p1","p2"]');
  });

  it('records that Browse was opened', () => {
    const storage = fakeStorage();
    expect(readPersonalProgress(storage).browseOpened).toBe(false);
    recordBrowseOpened(storage);
    expect(storage.getItem(BROWSE_OPENED_KEY)).toBe('1');
    expect(readPersonalProgress(storage).browseOpened).toBe(true);
  });

  it('ignores stored junk and throwing storage', () => {
    const storage = fakeStorage();
    storage.setItem(REPORT_OPENED_KEY, '{not json');
    expect(readPersonalProgress(storage)).toEqual(none);
    const throwing = {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('blocked');
      },
    } as unknown as Storage;
    expect(readPersonalProgress(throwing)).toEqual(none);
    expect(() => recordReportOpened('p1', throwing)).not.toThrow();
    expect(() => recordBrowseOpened(throwing)).not.toThrow();
  });
});

describe('dismissal storage', () => {
  it('round-trips the dismissed flag', () => {
    const storage = fakeStorage();
    expect(isDismissed(storage)).toBe(false);
    setDismissed(storage);
    expect(storage.getItem(FIRST_RUN_DISMISS_KEY)).toBe('1');
    expect(isDismissed(storage)).toBe(true);
  });

  it('is safe when storage throws', () => {
    const throwing = {
      getItem: () => {
        throw new Error('blocked');
      },
      setItem: () => {
        throw new Error('blocked');
      },
    } as unknown as Storage;
    expect(isDismissed(throwing)).toBe(false);
    expect(() => setDismissed(throwing)).not.toThrow();
  });
});

describe('reopening from Help', () => {
  it('clears the dismissed flag', () => {
    const storage = fakeStorage();
    setDismissed(storage);
    clearDismissed(storage);
    expect(isDismissed(storage)).toBe(false);
  });
});
