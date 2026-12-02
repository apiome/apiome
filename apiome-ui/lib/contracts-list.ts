/**
 * The **Contracts** list, **New contract** and **Import contract files** — SCT-6.3 (#7405).
 *
 * The shared, pure model of `/ade/dashboard/contracts/contracts` (and `/new`, `?import=1`) and of
 * the BFF routes it calls:
 *
 * - the list's address (search, project, owner, label, verdict chip, the Deleted view, page cursor,
 *   the dialog open) and the `/api/contracts` query each state reads;
 * - the **New contract** form: handle from the name, the version policy as sentences, the first
 *   cases (start empty, pasted, uploaded — read with the Check page's own readers — or, once the
 *   contract exists, the review of the spec's examples, a HAR or the mock), and the `POST` body;
 * - **Import contract files**: the handle a file name gives, how REST's dry run (`PUT …/file?
 *   dry_run=true`) reads as a row, and what **Import** will write;
 * - the bulk actions' wording and the checks every BFF write runs before anything reaches REST
 *   (an unknown field, a bad handle or an out-of-range value is a 400 naming it).
 *
 * Authority: `docs/mockups/contract-testing/contracts.html`.
 */

import {
  CONTRACTS_ROUTE,
  CONTRACT_FILTERS,
  MAX_CURSOR_LENGTH,
  MAX_SEARCH_LENGTH,
  type ContractFilter,
  type ContractRow,
} from '@lib/contracts-overview';
import { count, readPaste, readUpload, uploadPayload, type Json, type UploadedFile } from '@lib/contracts-check-payload';

// --- routes ------------------------------------------------------------------------------------------

/** The Contracts list. */
export const CONTRACTS_LIST_ROUTE = `${CONTRACTS_ROUTE}/contracts`;

/** The list with **New contract** open (deep link). */
export const NEW_CONTRACT_ROUTE = `${CONTRACTS_LIST_ROUTE}/new`;

/** The list with **Import contract files** open (deep link). */
export const IMPORT_CONTRACTS_ROUTE = `${CONTRACTS_LIST_ROUTE}?import=1`;

/** A contract holds at most this many cases (REST's cap). */
export const MAX_CONTRACT_CASES = 500;

/** The longest contract name REST stores. */
export const MAX_NAME_LENGTH = 200;

/** The longest handle REST accepts. */
export const MAX_SLUG_LENGTH = 128;

/** Handles REST keeps for its own routes. */
export const RESERVED_SLUGS: readonly string[] = ['check', 'check-trace', 'settings'];

/** The longest label REST accepts. */
export const MAX_LABEL_LENGTH = 100;

/** The most labels one contract carries. */
export const MAX_LABELS = 50;

/** The longest revision message REST keeps for an import. */
export const MAX_MESSAGE_LENGTH = 900;

/** The most files one import reads. */
export const MAX_IMPORT_FILES = 50;

/** The largest contract file (or zip) REST reads. */
export const MAX_IMPORT_BYTES = 32 * 1024 * 1024;

// --- the list's address --------------------------------------------------------------------------------

/** Which contracts the table lists: the live ones, or the deleted ones to restore. */
export type ListView = 'live' | 'deleted';

/** A dialog the address opens. */
export type ListDialog = 'new' | 'import' | null;

/** The list's state, as the address carries it. */
export interface ListQuery {
  q: string;
  /** A project handle, or `''` for every project. */
  project: string;
  /** A team handle, or `''` for any owner. */
  owner: string;
  /** A label, or `''` for any. */
  label: string;
  filter: ContractFilter;
  view: ListView;
  cursor: string | null;
  dialog: ListDialog;
  /** What in the address could not be used, worded for a notice (never dropped silently). */
  problems: string[];
}

/** The longest project, owner or label filter the address keeps. */
const MAX_REF = 200;

/**
 * Read the list's address.
 *
 * An unknown filter, view or unusable cursor falls back to its default **and says so**; an over-long
 * value is cut and says so too.
 *
 * @param query - The page's search parameters.
 * @param dialog - The dialog the route opens (`/new` opens **New contract**).
 * @returns The state.
 */
export function readListQuery(query: Record<string, string | string[] | undefined>, dialog: ListDialog = null): ListQuery {
  const problems: string[] = [];
  const one = (key: string): string => {
    const value = query[key];
    if (Array.isArray(value)) {
      problems.push(`The ${key} parameter was given more than once; the first one is used.`);
      return (value[0] ?? '').trim();
    }
    return (value ?? '').trim();
  };
  const bounded = (key: string, max: number, what: string): string => {
    const value = one(key);
    if (value.length <= max) return value;
    problems.push(`The ${what} is longer than ${max} characters, so it was shortened.`);
    return value.slice(0, max);
  };
  const q = bounded('q', MAX_SEARCH_LENGTH, 'search');
  const project = bounded('project', MAX_REF, 'project filter');
  const owner = bounded('owner', MAX_REF, 'owner filter');
  const label = bounded('label', MAX_LABEL_LENGTH, 'label filter');
  const rawFilter = one('filter');
  let filter: ContractFilter = 'all';
  if (rawFilter) {
    if ((CONTRACT_FILTERS as readonly string[]).includes(rawFilter)) filter = rawFilter as ContractFilter;
    else problems.push(`There is no filter called “${rawFilter}”, so every contract is shown.`);
  }
  const rawView = one('view');
  let view: ListView = 'live';
  if (rawView === 'deleted') view = 'deleted';
  else if (rawView && rawView !== 'live') problems.push(`There is no view called “${rawView}”, so the live contracts are shown.`);
  const rawCursor = one('cursor');
  let cursor: string | null = null;
  if (rawCursor) {
    if (rawCursor.length <= MAX_CURSOR_LENGTH) cursor = rawCursor;
    else problems.push('The page in the address cannot be used, so the first page is shown.');
  }
  const opened = dialog ?? (one('import') === '1' ? 'import' : null);
  return { q, project, owner, label, filter, view, cursor, dialog: opened, problems };
}

/**
 * The list's address for a state (defaults left out). An open dialog is part of it: **New contract**
 * is `/new`, **Import contract files** is `?import=1`.
 *
 * @param state - The state.
 * @returns The route.
 */
export function listRoute(state: Partial<Omit<ListQuery, 'problems'>> = {}): string {
  const query = new URLSearchParams();
  if (state.q) query.set('q', state.q);
  if (state.project) query.set('project', state.project);
  if (state.owner) query.set('owner', state.owner);
  if (state.label) query.set('label', state.label);
  if (state.filter && state.filter !== 'all') query.set('filter', state.filter);
  if (state.view === 'deleted') query.set('view', 'deleted');
  if (state.cursor) query.set('cursor', state.cursor);
  if (state.dialog === 'import') query.set('import', '1');
  const base = state.dialog === 'new' ? NEW_CONTRACT_ROUTE : CONTRACTS_LIST_ROUTE;
  const rendered = query.toString();
  return rendered ? `${base}?${rendered}` : base;
}

/** Rows per page of the list. */
export const LIST_PAGE_SIZE = 25;

/**
 * The browser's `/api/contracts` query for one state of the list. The Deleted view lists every
 * deleted contract (REST filters it by search and project only).
 *
 * @param state - The state.
 * @returns The query string (no `?`).
 */
export function listApiQuery(state: Pick<ListQuery, 'q' | 'project' | 'owner' | 'label' | 'filter' | 'view' | 'cursor'>): string {
  const query = new URLSearchParams();
  if (state.q) query.set('q', state.q);
  if (state.project) query.set('project', state.project);
  if (state.view === 'deleted') {
    query.set('state', 'deleted');
  } else {
    if (state.owner) query.set('owner', state.owner);
    if (state.label) query.set('label', state.label);
    if (state.filter !== 'all') query.set('verdict', state.filter);
  }
  query.set('limit', String(LIST_PAGE_SIZE));
  if (state.cursor) query.set('cursor', state.cursor);
  return query.toString();
}

/**
 * Whether any filter narrows the list (the empty state then offers **Clear filters**).
 *
 * @param state - The state.
 * @returns True when a search, project, owner, label or verdict is set.
 */
export function isFiltered(state: Pick<ListQuery, 'q' | 'project' | 'owner' | 'label' | 'filter'>): boolean {
  return Boolean(state.q || state.project || state.owner || state.label || state.filter !== 'all');
}

// --- table wording ---------------------------------------------------------------------------------------

/** A contract row as the list reads it: the landing's row plus what the Deleted view shows. */
export interface ListRow extends ContractRow {
  revision: ContractRow['revision'] & { content_hash?: string | null };
  deleted_at?: string | null;
  deleted_by_label?: string | null;
}

/**
 * When and by whom a contract was deleted: `12 Nov 2026 by Grace Hopper`.
 *
 * UTC on purpose, so the same row reads the same for every viewer and in every screenshot.
 *
 * @param row - The deleted contract.
 * @returns The text, or `—` when REST sent no time.
 */
export function deletedText(row: Pick<ListRow, 'deleted_at' | 'deleted_by_label'>): string {
  if (!row.deleted_at) return '—';
  const date = new Date(row.deleted_at);
  if (Number.isNaN(date.getTime())) return '—';
  const day = date.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' });
  return row.deleted_by_label ? `${day} by ${row.deleted_by_label}` : day;
}

/**
 * The names of chosen contracts as a sentence: `A`, `A and B`, `A, B and 3 more`.
 *
 * @param names - The names, in table order.
 * @returns The sentence fragment.
 */
export function namesSentence(names: readonly string[]): string {
  if (names.length <= 1) return names.join('');
  if (names.length > 3) return `${names.slice(0, 2).join(', ')} and ${names.length - 2} more`;
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
}

// --- commands ------------------------------------------------------------------------------------------------

/**
 * The command that creates the contract a file describes.
 *
 * @param slug - The handle (`''` before a name is typed).
 * @returns `apiome contract push <slug>.contract.yaml`.
 */
export function pushFileCommand(slug: string): string {
  return `apiome contract push ${slug || 'checkout'}.contract.yaml`;
}

/**
 * The command an import runs.
 *
 * @param message - The revision message (left out when empty).
 * @returns `apiome contract push contracts/ [--message "…"] --dry-run`.
 */
export function importCommand(message: string): string {
  const text = message.trim().replace(/(["\\$`])/g, '\\$1');
  return `apiome contract push contracts/${text ? ` --message "${text}"` : ''} --dry-run`;
}

/**
 * The commands of a bulk action, one per line.
 *
 * @param action - The action.
 * @param slugs - The chosen handles.
 * @param version - For a run: the version to run against (`''` for the one each policy names).
 * @returns The command text.
 */
export function bulkCommand(action: 'run' | 'download' | 'delete' | 'restore', slugs: readonly string[], version = ''): string {
  const list = slugs.join(' ');
  if (action === 'run') {
    const contracts = slugs.map((slug) => `--contract ${slug}`).join(' ');
    return `apiome contract test ${contracts}${version.trim() ? ` --version ${version.trim()}` : ''}`;
  }
  if (action === 'download') return `apiome contract pull ${list} --out contracts/`;
  return `apiome contract ${action} ${list}`;
}

// --- New contract ----------------------------------------------------------------------------------------------

/** The three version policies, as the form offers them. */
export type PolicyChoice = 'pinned' | 'latest-published' | 'every-version';

/** Each policy as a sentence, with what it means. */
export const POLICY_CHOICES: readonly { id: PolicyChoice; title: string; description: string }[] = [
  { id: 'pinned', title: 'The version I pick', description: 'Pinned. Runs keep checking this one version.' },
  {
    id: 'latest-published',
    title: 'The latest published version',
    description: 'Moves forward when a new version is published.',
  },
  {
    id: 'every-version',
    title: 'Every version, drafts included',
    description: 'Runs find a break before the version is published.',
  },
];

/** The strictness profiles. */
export const PROFILES = ['balanced', 'strict', 'lenient'] as const;

/** How each profile reads in the form. */
export const PROFILE_LABEL: Record<(typeof PROFILES)[number], string> = {
  balanced: 'Balanced (default)',
  strict: 'Strict',
  lenient: 'Lenient',
};

/** Where the first cases come from. */
export type FirstCases = 'empty' | 'paste' | 'upload' | 'examples' | 'har' | 'capture';

/** The first-case choices, in the order they are drawn. `review` ones open the review dialog. */
export const FIRST_CASES: readonly { id: FirstCases; title: string; description: string; review: boolean }[] = [
  { id: 'empty', title: 'Start empty', description: 'Add cases from the Check page.', review: false },
  { id: 'paste', title: 'Paste', description: 'Raw HTTP, curl or an exchange.', review: false },
  { id: 'upload', title: 'Upload', description: 'A HAR or exchange files, every entry.', review: false },
  { id: 'examples', title: 'The spec’s examples', description: 'Review a case per example first.', review: true },
  { id: 'har', title: 'Review a HAR', description: 'Pick the calls to keep.', review: true },
  { id: 'capture', title: 'The mock', description: 'Calls a capture session recorded.', review: true },
];

/** The **New contract** form. */
export interface NewContractForm {
  name: string;
  /** The handle; follows the name until it is edited. */
  slug: string;
  /** The handle was typed, so the name no longer changes it. */
  slugEdited: boolean;
  /** The project's handle. */
  project: string;
  policy: PolicyChoice;
  /** For `pinned`: the version label. */
  version: string;
  profile: (typeof PROFILES)[number];
  mode: 'provider' | 'consumer';
  /** A team id, or `''` for no owner. */
  owner: string;
  /** A consumer id, or `''` for none. */
  consumer: string;
  firstCases: FirstCases;
  /** The Paste box. */
  pasted: string;
  /** The uploaded files, read as text. */
  files: UploadedFile[];
}

/** A blank form, optionally on a project. */
export function emptyNewContract(project = ''): NewContractForm {
  return {
    name: '',
    slug: '',
    slugEdited: false,
    project,
    policy: 'latest-published',
    version: '',
    profile: 'balanced',
    mode: 'provider',
    owner: '',
    consumer: '',
    firstCases: 'empty',
    pasted: '',
    files: [],
  };
}

/**
 * The handle a name gives: lowercase letters and digits, words joined by hyphens.
 *
 * @param name - The contract's name.
 * @returns E.g. `mobile-checkout` for "Mobile checkout"; `''` when nothing is left.
 */
export function slugify(name: string): string {
  return name
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, MAX_SLUG_LENGTH)
    .replace(/-+$/g, '');
}

/**
 * What is wrong with a handle, or `null`.
 *
 * @param slug - The handle.
 * @returns The sentence to show.
 */
export function slugProblem(slug: string): string | null {
  if (!slug) return 'Name the contract.';
  if (!/^[a-z0-9](?:[a-z0-9-]{0,126}[a-z0-9])?$/.test(slug)) {
    return 'A handle is lowercase letters, digits and inner hyphens.';
  }
  if (RESERVED_SLUGS.includes(slug)) return `“${slug}” is kept for Apiome’s own pages; choose another handle.`;
  return null;
}

/** The first cases of a form, ready to send — or why they cannot be. */
export type FirstCasesPayload =
  | { ok: true; cases?: Json[]; input?: string; source?: string; count: number | null }
  | { ok: false; problem: string };

/**
 * Read the form's first cases: nothing, the pasted text, or every entry of the uploaded files.
 *
 * Exchange JSON is sent as `cases`; curl, raw HTTP and a HAR as `input` (REST reads them with the
 * same readers as the Check page). A review source sends nothing here: its cases are picked in the
 * review dialog once the contract exists.
 *
 * @param form - The form.
 * @returns The payload and its case count (`null` when REST counts them), or the problem.
 */
export function firstCasesPayload(form: Pick<NewContractForm, 'firstCases' | 'pasted' | 'files'>): FirstCasesPayload {
  if (form.firstCases === 'paste') {
    const reading = readPaste(form.pasted);
    if (reading.problem) return { ok: false, problem: reading.problem };
    if (reading.exchanges) return cappedCases(reading.exchanges);
    return { ok: true, input: form.pasted, source: reading.source ?? undefined, count: null };
  }
  if (form.firstCases === 'upload') {
    if (form.files.length === 0) return { ok: false, problem: 'Choose a HAR or exchange files.' };
    const { upload, problem } = readUpload(form.files);
    if (!upload) return { ok: false, problem: problem ?? 'These files cannot be read.' };
    const every = new Set(upload.items.map((_, index) => index));
    const payload = uploadPayload(upload, every, null);
    if ('exchanges' in payload) return cappedCases(payload.exchanges);
    if (upload.items.length > MAX_CONTRACT_CASES) return { ok: false, problem: tooMany(upload.items.length) };
    return { ok: true, input: payload.input, source: payload.source ?? undefined, count: upload.items.length };
  }
  return { ok: true, count: 0 };
}

/** Exchanges as cases, refused past the contract's cap. */
function cappedCases(exchanges: Json[]): FirstCasesPayload {
  if (exchanges.length > MAX_CONTRACT_CASES) return { ok: false, problem: tooMany(exchanges.length) };
  return { ok: true, cases: exchanges, count: exchanges.length };
}

/** The sentence for too many cases. */
function tooMany(found: number): string {
  return `This holds ${count(found, 'exchange')}; a contract holds at most ${MAX_CONTRACT_CASES} cases. Review a HAR to pick some.`;
}

/**
 * Why **Create contract** cannot be pressed yet, or `null`.
 *
 * @param form - The form.
 * @returns The first problem, in the order the form reads.
 */
export function newContractProblem(form: NewContractForm): string | null {
  if (!form.name.trim()) return 'Name the contract.';
  if (form.name.trim().length > MAX_NAME_LENGTH) return `A name is at most ${MAX_NAME_LENGTH} characters.`;
  const slug = slugProblem(form.slug);
  if (slug) return slug;
  if (!form.project) return 'Choose the project it checks.';
  if (form.policy === 'pinned' && !form.version.trim()) return 'Pick the version to pin.';
  const cases = firstCasesPayload(form);
  return cases.ok ? null : cases.problem;
}

/**
 * The `POST /contracts` body of a form (call only when {@link newContractProblem} is `null`).
 *
 * @param form - The form.
 * @returns The body: settings, and the first cases when they are pasted or uploaded.
 */
export function newContractBody(form: NewContractForm): Json {
  const body: Json = {
    slug: form.slug,
    name: form.name.trim(),
    project: form.project,
    version_policy: form.policy === 'pinned' ? `pinned:${form.version.trim()}` : form.policy,
    profile: form.profile,
    mode: form.mode,
  };
  if (form.owner) body.owner_team = form.owner;
  if (form.consumer) body.consumer = form.consumer;
  const cases = firstCasesPayload(form);
  if (cases.ok && cases.cases) body.cases = cases.cases;
  if (cases.ok && cases.input) {
    body.input = cases.input;
    if (cases.source) body.source = cases.source;
  }
  return body;
}

/** What REST answers a create: the contract, its cases, and how they resolved. */
export interface CreatedContract {
  contract: ListRow;
  cases?: unknown[] | null;
  advice?: { unresolved?: number | null } | null;
}

/**
 * The notice after a contract is created.
 *
 * @param created - REST's answer.
 * @returns E.g. `Created Checkout flow with 3 cases. 1 case matches no operation yet.`
 */
export function createdNotice(created: CreatedContract): string {
  const cases = Array.isArray(created.cases) ? created.cases.length : 0;
  const unresolved = created.advice?.unresolved ?? 0;
  const head = `Created ${created.contract.name} with ${count(cases, 'case')}.`;
  if (unresolved <= 0) return head;
  return `${head} ${count(unresolved, 'case')} ${unresolved === 1 ? 'matches' : 'match'} no operation yet.`;
}

// --- Import contract files -------------------------------------------------------------------------------------

/** The file names a contract file may have, and the zip an export writes. */
const FILE_SUFFIXES = ['.contract.yaml', '.contract.yml', '.contract.json', '.contract.zip'] as const;

/**
 * The handle a file stands for: its name without `.contract.yaml` (`.yml`, `.json`, `.zip`), as
 * `apiome contract push` reads it.
 *
 * @param name - The file's name.
 * @returns The handle, or why the name gives none.
 */
export function handleForFile(name: string): { slug: string } | { problem: string } {
  const base = name.split(/[\\/]/).pop() ?? name;
  const suffix = FILE_SUFFIXES.find((candidate) => base.toLowerCase().endsWith(candidate));
  if (!suffix) return { problem: 'Not a contract file: name it like checkout.contract.yaml, or a .contract.zip.' };
  const slug = base.slice(0, -suffix.length);
  const problem = slugProblem(slug);
  if (problem) return { problem: `The file name gives the contract’s handle, and “${slug}” is not one.` };
  return { slug };
}

/** REST's dry run of one file (`ContractFilePlanOut`). */
export interface ImportPlan {
  dry_run: true;
  outcome: 'create' | 'change' | 'no-change';
  contract: ListRow | null;
  settings: { key: string; saved: unknown; file: unknown }[];
  cases: { change: 'added' | 'changed' | 'removed'; name: string }[];
  reordered: boolean;
  case_count: number;
  revision_created: boolean;
  create: Json | null;
}

/** One dropped file, read. */
export interface ImportRow {
  /** The file's name, as dropped. */
  file: string;
  /** The handle its name gives, or `null`. */
  slug: string | null;
  /** The dry run, once it answered. */
  plan: ImportPlan | null;
  /** Why the file is refused (its name, REST's message with the pointer, a permission). */
  refused: string | null;
  /** Saving it: `pending`, `saved` or `failed` (with `refused` set). */
  saved?: 'pending' | 'saved' | 'failed';
}

/** How a row's outcome reads: the badge and the sentence. */
export interface ImportSummary {
  badge: { label: string; status: string };
  detail: string;
  /** Importing writes something for this row. */
  writes: boolean;
}

/**
 * How one row reads in the table.
 *
 * @param row - The row.
 * @returns E.g. `Changes` — `2 cases added, 1 edited — new revision`.
 */
export function importSummary(row: ImportRow): ImportSummary {
  if (row.saved === 'saved') return { badge: { label: 'Imported', status: 'passed' }, detail: 'Saved.', writes: false };
  if (row.refused) return { badge: { label: 'Refused', status: 'failed' }, detail: row.refused, writes: false };
  if (row.saved === 'pending') return { badge: { label: 'Importing…', status: 'unknown' }, detail: 'Saving…', writes: true };
  const plan = row.plan;
  if (!plan) return { badge: { label: 'Reading…', status: 'unknown' }, detail: 'Reading the file…', writes: false };
  if (plan.outcome === 'create') {
    return { badge: { label: 'Creates', status: 'info' }, detail: count(plan.case_count, 'case'), writes: true };
  }
  if (plan.outcome === 'no-change') {
    return { badge: { label: 'No change', status: 'unknown' }, detail: 'The file says what is saved.', writes: false };
  }
  const counts = { added: 0, changed: 0, removed: 0 };
  for (const item of plan.cases) counts[item.change] += 1;
  const parts: string[] = [];
  if (plan.settings.length) parts.push(`${count(plan.settings.length, 'setting')} changed`);
  // The first case clause names its noun ("2 cases added"); the ones after it only count ("1 edited").
  let named = false;
  for (const [change, verb] of [
    ['added', 'added'],
    ['changed', 'edited'],
    ['removed', 'removed'],
  ] as const) {
    if (!counts[change]) continue;
    parts.push(`${named ? counts[change] : count(counts[change], 'case')} ${verb}`);
    named = true;
  }
  if (plan.reordered) parts.push('cases reordered');
  const detail = `${parts.join(', ') || 'Changes'}${plan.revision_created ? ' — new revision' : ''}`;
  return { badge: { label: 'Changes', status: 'warn' }, detail, writes: true };
}

/**
 * The settings a plan changes, one line each: `profile: balanced → strict`.
 *
 * @param plan - The dry run.
 * @returns The lines.
 */
export function settingLines(plan: ImportPlan): string[] {
  const shown = (value: unknown): string => {
    if (value === null || value === undefined || value === '' || (Array.isArray(value) && value.length === 0)) return '(none)';
    return typeof value === 'string' ? value : JSON.stringify(value);
  };
  return plan.settings.map((item) => `${item.key}: ${shown(item.saved)} → ${shown(item.file)}`);
}

/**
 * The rows **Import** writes, and what to say about the rest.
 *
 * @param rows - Every row.
 * @returns The rows that write, the refused count and the footer's sentence (`null` when all is well).
 */
export function importTally(rows: readonly ImportRow[]): { writes: ImportRow[]; refused: number; note: string | null } {
  const writes = rows.filter((row) => importSummary(row).writes);
  const refused = rows.filter((row) => row.refused !== null).length;
  const reading = rows.some((row) => !row.refused && !row.plan);
  let note: string | null = null;
  if (reading) note = 'Reading the files…';
  else if (rows.length > 0 && writes.length === 0) note = 'Nothing to change.';
  else if (refused > 0) note = `${count(refused, 'file')} ${refused === 1 ? 'is' : 'are'} refused and will be skipped.`;
  return { writes, refused, note };
}

/**
 * What REST's refusal of a file says, with the JSON Pointer of the problem in front.
 *
 * @param body - The BFF's error body (`{ error, pointer? }`).
 * @param fallback - What to say when it names nothing.
 * @returns E.g. `/cases/3/expect: `expect` is `valid` or `invalid``.
 */
export function refusedText(body: unknown, fallback: string): string {
  const doc = body && typeof body === 'object' ? (body as Record<string, unknown>) : {};
  const message = typeof doc.error === 'string' && doc.error ? doc.error : fallback;
  return typeof doc.pointer === 'string' && doc.pointer ? `${doc.pointer}: ${message}` : message;
}

// --- bulk labels -----------------------------------------------------------------------------------------------

/**
 * A contract's labels after adding or removing one.
 *
 * @param labels - Its labels now.
 * @param label - The label.
 * @param action - `add` or `remove`.
 * @returns The new list, or `null` when nothing changes.
 */
export function labelsAfter(labels: readonly string[], label: string, action: 'add' | 'remove'): string[] | null {
  const has = labels.includes(label);
  if (action === 'add') return has ? null : [...labels, label];
  return has ? labels.filter((item) => item !== label) : null;
}

/**
 * What is wrong with a label, or `null`.
 *
 * @param label - The label as typed.
 * @returns The sentence.
 */
export function labelProblem(label: string): string | null {
  const text = label.trim();
  if (!text) return 'Type a label.';
  if (text.length > MAX_LABEL_LENGTH) return `A label is at most ${MAX_LABEL_LENGTH} characters.`;
  return null;
}

// --- BFF checks --------------------------------------------------------------------------------------------------

/** The fields `POST /api/contracts` passes to REST. */
const CREATE_FIELDS = [
  'slug',
  'name',
  'project',
  'description',
  'version_policy',
  'profile',
  'mode',
  'owner_team',
  'consumer',
  'labels',
  'ignore',
  'cases',
  'input',
  'source',
  'message',
] as const;

/** A check's answer: the value, or the 400's message. */
export type Picked<T> = { ok: true; value: T } | { ok: false; error: string };

/**
 * Read the body of `POST /api/contracts` (a new contract).
 *
 * Only REST's own fields pass, each with its type; REST validates the values themselves (a policy,
 * a profile) and answers the same refusal the form shows.
 *
 * @param raw - The parsed JSON.
 * @returns The body to send, or the first reason it is refused.
 */
export function pickCreateBody(raw: unknown): Picked<Json> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { ok: false, error: 'The request must be a JSON object.' };
  const doc = raw as Json;
  const extra = Object.keys(doc).find((key) => !(CREATE_FIELDS as readonly string[]).includes(key));
  if (extra) return { ok: false, error: `${extra} is not a field of a new contract.` };
  const slug = typeof doc.slug === 'string' ? doc.slug : '';
  const slugIssue = slugProblem(slug);
  if (slugIssue) return { ok: false, error: `slug: ${slugIssue}` };
  for (const key of ['name', 'project'] as const) {
    if (typeof doc[key] !== 'string' || !(doc[key] as string).trim()) return { ok: false, error: `${key} is required.` };
  }
  for (const key of ['description', 'version_policy', 'profile', 'mode', 'owner_team', 'consumer', 'input', 'source', 'message'] as const) {
    if (doc[key] !== undefined && doc[key] !== null && typeof doc[key] !== 'string') return { ok: false, error: `${key} must be text.` };
  }
  if (doc.labels !== undefined && (!Array.isArray(doc.labels) || !doc.labels.every((item) => typeof item === 'string'))) {
    return { ok: false, error: 'labels must be a list of text.' };
  }
  for (const key of ['cases', 'ignore'] as const) {
    if (doc[key] === undefined) continue;
    const list = doc[key];
    if (!Array.isArray(list) || !list.every((item) => item && typeof item === 'object' && !Array.isArray(item))) {
      return { ok: false, error: `${key} must be a list of objects.` };
    }
  }
  if (Array.isArray(doc.cases) && doc.cases.length > MAX_CONTRACT_CASES) {
    return { ok: false, error: `A contract holds at most ${MAX_CONTRACT_CASES} cases.` };
  }
  return { ok: true, value: doc };
}

/**
 * Read the body of `PATCH /api/contracts/{slug}`: the list only changes labels.
 *
 * @param raw - The parsed JSON (`{ labels }`).
 * @returns The body to send, or why it is refused.
 */
export function pickLabelsBody(raw: unknown): Picked<{ labels: string[] }> {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return { ok: false, error: 'The request must be a JSON object.' };
  const doc = raw as Json;
  const extra = Object.keys(doc).find((key) => key !== 'labels');
  if (extra) return { ok: false, error: `${extra} is not a field this request changes.` };
  const labels = doc.labels;
  if (!Array.isArray(labels) || !labels.every((item) => typeof item === 'string' && item.trim() && item.length <= MAX_LABEL_LENGTH)) {
    return { ok: false, error: `labels must be a list of labels of at most ${MAX_LABEL_LENGTH} characters.` };
  }
  if (labels.length > MAX_LABELS) return { ok: false, error: `A contract carries at most ${MAX_LABELS} labels.` };
  return { ok: true, value: { labels: labels.map((item) => (item as string).trim()) } };
}

/**
 * Read the body of `POST /api/contracts/{slug}/runs`: an optional version.
 *
 * @param raw - The parsed JSON (`{ version? }`), or nothing.
 * @returns The body to send, or why it is refused.
 */
export function pickRunBody(raw: unknown): Picked<{ version?: string }> {
  if (raw === null || raw === undefined) return { ok: true, value: {} };
  if (typeof raw !== 'object' || Array.isArray(raw)) return { ok: false, error: 'The request must be a JSON object.' };
  const doc = raw as Json;
  const extra = Object.keys(doc).find((key) => key !== 'version');
  if (extra) return { ok: false, error: `${extra} is not a field of a run.` };
  if (doc.version === undefined || doc.version === null || doc.version === '') return { ok: true, value: {} };
  if (typeof doc.version !== 'string' || !doc.version.trim() || doc.version.length > 255) {
    return { ok: false, error: 'version must be a version label of at most 255 characters.' };
  }
  return { ok: true, value: { version: doc.version.trim() } };
}

/**
 * Read the query of `PUT /api/contracts/{slug}/file`: `dry_run=1`, `message` and `ifMatch`.
 *
 * @param search - The browser's query.
 * @returns REST's query and `If-Match` header, or why it is refused.
 */
export function pickImportQuery(search: URLSearchParams): Picked<{ query: string; ifMatch: string | null }> {
  const extra = [...search.keys()].find((key) => !['dry_run', 'message', 'ifMatch'].includes(key));
  if (extra) return { ok: false, error: `${extra} is not a parameter of an import.` };
  for (const key of ['dry_run', 'message', 'ifMatch']) {
    if (search.getAll(key).length > 1) return { ok: false, error: `The ${key} parameter is given more than once.` };
  }
  const query = new URLSearchParams();
  const dryRun = search.get('dry_run');
  if (dryRun !== null) {
    if (dryRun !== '1') return { ok: false, error: 'dry_run must be 1.' };
    query.set('dry_run', 'true');
  }
  const message = search.get('message');
  if (message !== null && message.trim()) {
    if (message.length > MAX_MESSAGE_LENGTH) return { ok: false, error: `message is at most ${MAX_MESSAGE_LENGTH} characters.` };
    query.set('message', message.trim());
  }
  const ifMatch = search.get('ifMatch');
  if (ifMatch !== null && !/^[0-9a-f]{64}$/.test(ifMatch)) return { ok: false, error: 'ifMatch must be a revision hash.' };
  return { ok: true, value: { query: query.toString(), ifMatch } };
}
