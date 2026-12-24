/**
 * Pure logic + storage for the dashboard first-run checklist (#3614, redone by REL-21, #8113).
 *
 * The five steps are the ones Apiome is for: import an API, see its score, fix the top finding,
 * publish it, view it in Browse. Completion is DERIVED, never ticked by hand, from two sources:
 *
 * - **The workspace**, through the counts `getDashboardStats` already loads. They are counted over
 *   the reader's own projects only: the sample project (`projects.is_sample`, V508) counts for
 *   nothing, so a new workspace holding only the sample shows 0 of 5.
 * - **The reader**, through {@link PersonalProgress}: which projects' lint and quality report this
 *   person has opened, and whether they opened Browse from the card. These are the reader's own
 *   actions, so they live in the browser's localStorage, beside the dismissal flag, like the
 *   studio canvas preferences.
 */

/** localStorage key for the user's dismissal of the first-run checklist. */
export const FIRST_RUN_DISMISS_KEY = 'ade.dashboard.firstRunChecklist.dismissed';

/** localStorage key for the ids of the projects whose lint and quality report the reader opened. */
export const REPORT_OPENED_KEY = 'ade.dashboard.firstRunChecklist.reportOpened';

/** localStorage key for "the reader opened Browse from the card, after publishing". */
export const BROWSE_OPENED_KEY = 'ade.dashboard.firstRunChecklist.browseOpened';

/** The most project ids kept under {@link REPORT_OPENED_KEY}; the oldest are dropped beyond it. */
const REPORT_OPENED_LIMIT = 200;

/** The workspace counts that drive checklist completion; every one leaves the sample out. */
export interface ChecklistSignal {
  /** Ids of the live projects that are not the sample, in the reader's workspaces. */
  own_project_ids: string[];
  /** How many of those have a published version. */
  own_published_projects: number;
  /** How many of those have a later score higher than their first. */
  own_improved_projects: number;
  /** How many of those are scored and whose newest score has no findings. */
  own_clean_projects: number;
}

/** What only this reader has done; see {@link readPersonalProgress}. */
export interface PersonalProgress {
  /** Ids of the projects whose lint and quality report the reader opened. */
  reportOpenedProjectIds: string[];
  /** True once the reader opened Browse from the card, with a project published. */
  browseOpened: boolean;
}

/** The zero counts (also the value while the stats load). */
export const EMPTY_CHECKLIST_SIGNAL: ChecklistSignal = {
  own_project_ids: [],
  own_published_projects: 0,
  own_improved_projects: 0,
  own_clean_projects: 0,
};

/** Nothing done yet by the reader. */
export const NO_PERSONAL_PROGRESS: PersonalProgress = { reportOpenedProjectIds: [], browseOpened: false };

export type StepId = 'import' | 'score' | 'fix' | 'publish' | 'browse';

/** Total number of checklist steps. */
export const TOTAL_STEPS = 5;

/**
 * Pick the checklist's counts out of a stats payload, tolerating a payload that lacks them.
 *
 * @param stats The parsed `getDashboardStats` row (counts may be strings: `pg` returns bigints so).
 * @returns The signal; zero counts for anything missing or malformed.
 */
export function checklistSignalFrom(stats: Partial<Record<keyof ChecklistSignal, unknown>> | null | undefined): ChecklistSignal {
  const count = (value: unknown) => {
    const n = Number(value);
    return Number.isFinite(n) && n > 0 ? n : 0;
  };
  const ids = stats?.own_project_ids;
  return {
    own_project_ids: Array.isArray(ids) ? ids.filter((id): id is string => typeof id === 'string') : [],
    own_published_projects: count(stats?.own_published_projects),
    own_improved_projects: count(stats?.own_improved_projects),
    own_clean_projects: count(stats?.own_clean_projects),
  };
}

/**
 * Derive per-step completion. Each step is ticked by its own rule and by nothing else.
 *
 * - `import`: the workspace has a project other than the sample.
 * - `score`: the reader opened the lint and quality report of one of those projects.
 * - `fix`: a later score of a project is higher than its first, or a scored project has no
 *   findings (nothing to fix).
 * - `publish`: a version of one of those projects is published.
 * - `browse`: the reader opened Browse from the card, after publishing (so never before `publish`).
 *
 * @param signal The workspace counts.
 * @param personal What the reader has done; none by default.
 * @returns Whether each step is done.
 */
export function deriveCompletion(
  signal: ChecklistSignal,
  personal: PersonalProgress = NO_PERSONAL_PROGRESS,
): Record<StepId, boolean> {
  const own = new Set(signal.own_project_ids);
  const published = signal.own_published_projects > 0;
  return {
    import: own.size > 0,
    score: personal.reportOpenedProjectIds.some((id) => own.has(id)),
    fix: signal.own_improved_projects > 0 || signal.own_clean_projects > 0,
    publish: published,
    browse: published && personal.browseOpened,
  };
}

/** Count of completed steps for a progress label. */
export function completedCount(signal: ChecklistSignal, personal: PersonalProgress = NO_PERSONAL_PROGRESS): number {
  return Object.values(deriveCompletion(signal, personal)).filter(Boolean).length;
}

/** True when every step is complete. */
export function allComplete(signal: ChecklistSignal, personal: PersonalProgress = NO_PERSONAL_PROGRESS): boolean {
  return completedCount(signal, personal) === TOTAL_STEPS;
}

/**
 * Read what this reader has done. Safe if storage is unavailable or holds something else.
 *
 * @param storage Where it lives. Defaults to `localStorage`; a test passes its own.
 */
export function readPersonalProgress(storage: Storage | undefined = safeLocalStorage()): PersonalProgress {
  try {
    const raw = storage?.getItem(REPORT_OPENED_KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    const ids = Array.isArray(parsed) ? parsed.filter((id): id is string => typeof id === 'string') : [];
    return { reportOpenedProjectIds: ids, browseOpened: storage?.getItem(BROWSE_OPENED_KEY) === '1' };
  } catch {
    return NO_PERSONAL_PROGRESS;
  }
}

/**
 * Remember that the reader opened a project's lint and quality report. No-op without storage.
 *
 * @param projectId The project whose report was opened.
 * @param storage Where to keep it; defaults to `localStorage`.
 */
export function recordReportOpened(projectId: string, storage: Storage | undefined = safeLocalStorage()): void {
  if (!projectId) return;
  try {
    const known = readPersonalProgress(storage).reportOpenedProjectIds;
    if (known.includes(projectId)) return;
    const next = [...known, projectId].slice(-REPORT_OPENED_LIMIT);
    storage?.setItem(REPORT_OPENED_KEY, JSON.stringify(next));
  } catch {
    /* ignore quota / unavailable storage */
  }
}

/** Remember that the reader opened Browse from the card. No-op without storage. */
export function recordBrowseOpened(storage: Storage | undefined = safeLocalStorage()): void {
  try {
    storage?.setItem(BROWSE_OPENED_KEY, '1');
  } catch {
    /* ignore quota / unavailable storage */
  }
}

/** Whether the user has dismissed the checklist. Safe if storage is unavailable. */
export function isDismissed(storage: Storage | undefined = safeLocalStorage()): boolean {
  try {
    return storage?.getItem(FIRST_RUN_DISMISS_KEY) === '1';
  } catch {
    return false;
  }
}

/** Persist that the user dismissed the checklist. No-op if storage is unavailable. */
export function setDismissed(storage: Storage | undefined = safeLocalStorage()): void {
  try {
    storage?.setItem(FIRST_RUN_DISMISS_KEY, '1');
  } catch {
    /* ignore quota / unavailable storage */
  }
}

/**
 * Forget that the user dismissed the checklist, so Home draws it again (HIVE-4.9, #5303).
 *
 * The Help & docs page's *Get started* card is the only caller: "reopens the getting-started
 * checklist on Home" is what the card promises, and the checklist reads {@link isDismissed}
 * once, when it mounts — so clearing the flag and then navigating to Home is enough to bring
 * it back. Removing the key rather than writing `'0'` keeps one spelling of "not dismissed",
 * which is what {@link isDismissed} tests for.
 *
 * @param storage Where the flag lives. Defaults to `localStorage`; a test passes its own.
 */
export function clearDismissed(storage: Storage | undefined = safeLocalStorage()): void {
  try {
    storage?.removeItem(FIRST_RUN_DISMISS_KEY);
  } catch {
    /* ignore quota / unavailable storage */
  }
}

/** Return localStorage when present (browser), else undefined (SSR / tests without DOM). */
function safeLocalStorage(): Storage | undefined {
  return typeof window !== 'undefined' ? window.localStorage : undefined;
}
