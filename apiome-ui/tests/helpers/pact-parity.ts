/**
 * The CLI ↔ UI parity gate (Pact: PFX-8.2, #7299; Contracts: SCT-6.9, #7411): the readers and the check.
 * Each command group is a {@link ParityGroup}; Pact is the default, so its gate reads as it always did.
 *
 * Ten `apiome pact` commands once shipped with no screen because nothing compared the two. The
 * ledger (`docs/pact-parity-ledger.json`) names, for every `apiome pact` command, the page that does
 * the same, and for every Pacts write route, the command that does the same. Either side may be
 * missing only with a written reason.
 *
 * Sources:
 *   • the commands — `apiome-cli/pact-commands.json`, which apiome-cli renders from its Typer tree
 *     (and checks fresh in `tests/test_pact_command_list.py`);
 *   • the pages — every `page.tsx` under `src/app`, as its App Router route;
 *   • the write routes — every `POST` / `PUT` / `PATCH` / `DELETE` handler exported by a `route.ts`
 *     under `src/app/api/pact`.
 *
 * {@link checkParity} is pure so each failure path is tested on its own; the readers touch the disk.
 */

import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

/** The package root (`apiome-ui/`). */
export const PACKAGE_ROOT = join(__dirname, '..', '..');

/** The monorepo root. */
export const MONOREPO_ROOT = join(PACKAGE_ROOT, '..');

/**
 * One command group the gate holds to a ledger: `apiome pact` (PFX-8.2) and `apiome contract`
 * (SCT-6.9, #7411) are two of them. Everything the check says, and every file it reads, comes from here.
 */
export interface ParityGroup {
  /** The CLI group, e.g. `pact`. */
  name: string;
  /** What the area is called in the app, e.g. `Pacts` (used in messages). */
  noun: string;
  /** The ledger, relative to the monorepo root. */
  ledgerFile: string;
  /** The command list apiome-cli exports, relative to the monorepo root. */
  commandsFile: string;
  /** The BFF folder whose write handlers the ledger covers, relative to `src/app/api`. */
  apiFolder: string;
}

/** The Pact group (PFX-8.2). */
export const PACT_GROUP: ParityGroup = {
  name: 'pact',
  noun: 'Pacts',
  ledgerFile: join('docs', 'pact-parity-ledger.json'),
  commandsFile: join('apiome-cli', 'pact-commands.json'),
  apiFolder: 'pact',
};

/** The Contracts group (SCT-6.9, #7411). */
export const CONTRACT_GROUP: ParityGroup = {
  name: 'contract',
  noun: 'Contracts',
  ledgerFile: join('docs', 'contract-parity-ledger.json'),
  commandsFile: join('apiome-cli', 'contract-commands.json'),
  apiFolder: 'contracts',
};

/** The ledger, relative to the monorepo root. */
export const LEDGER_FILE = PACT_GROUP.ledgerFile;

/** The command list apiome-cli exports, relative to the monorepo root. */
export const COMMANDS_FILE = PACT_GROUP.commandsFile;

/** The App Router root. */
const APP_DIR = join(PACKAGE_ROOT, 'src', 'app');

/** The HTTP methods that change something. */
export const WRITE_METHODS = ['POST', 'PUT', 'PATCH', 'DELETE'] as const;

/** A reason shorter than this is not a reason ("n/a", "later"). */
export const MIN_REASON_LENGTH = 30;

/** One `apiome pact` command, as `pact-commands.json` lists it. */
export interface CliCommand {
  name: string;
  summary: string;
  arguments: string[];
  options: string[];
}

/** A ledger row for one command. */
export interface CommandRow {
  cli: string;
  ui: string | null;
  rest: string;
  reason?: string;
  /**
   * Every argument and flag of the command, and the field on `ui` that sets it (PFX-8.3, #7300).
   * Optional; when present it must name exactly the command's arguments and options.
   */
  fields?: Record<string, string>;
}

/** A ledger row for one write route. */
export interface WriteRouteRow {
  method: string;
  bff: string;
  rest: string;
  ui: string;
  cli: string | null;
  reason?: string;
}

/** The ledger file. */
export interface ParityLedger {
  commands: CommandRow[];
  writeRoutes: WriteRouteRow[];
}

/** One write handler found on disk: `POST /api/pact/publish`. */
export interface WriteHandler {
  method: string;
  bff: string;
}

/** Everything {@link checkParity} compares. */
export interface ParityInputs {
  ledger: ParityLedger;
  commands: CliCommand[];
  /** Every page route, e.g. `/ade/dashboard/pacts/webhooks/[webhookId]`. */
  pages: string[];
  writeHandlers: WriteHandler[];
}

/**
 * Read a JSON file under the monorepo root.
 *
 * @param path - Relative to {@link MONOREPO_ROOT}.
 * @returns The parsed document.
 */
function readJson<T>(path: string): T {
  return JSON.parse(readFileSync(join(MONOREPO_ROOT, path), 'utf8')) as T;
}

/**
 * @param group - Which ledger; Pact by default.
 * @returns The committed ledger.
 */
export function readLedger(group: ParityGroup = PACT_GROUP): ParityLedger {
  return readJson<ParityLedger>(group.ledgerFile);
}

/**
 * @param group - Which command list; Pact by default.
 * @returns The commands apiome-cli exported.
 */
export function readCliCommands(group: ParityGroup = PACT_GROUP): CliCommand[] {
  return readJson<{ commands: CliCommand[] }>(group.commandsFile).commands;
}

/**
 * Every file named `name` under `directory`, recursively.
 *
 * @param directory - Where to start.
 * @param name - The file name to find.
 * @returns Absolute paths.
 */
function filesNamed(directory: string, name: string): string[] {
  const found: string[] = [];
  for (const entry of readdirSync(directory)) {
    const path = join(directory, entry);
    if (statSync(path).isDirectory()) found.push(...filesNamed(path, name));
    else if (entry === name) found.push(path);
  }
  return found;
}

/**
 * The route a file under `src/app` serves: its folders, route groups `(name)` left out.
 *
 * @param file - An absolute `page.tsx` / `route.ts` path.
 * @returns E.g. `/ade/dashboard/pacts/webhooks`; `/` for the root page.
 */
export function routeOf(file: string): string {
  const folders = relative(APP_DIR, file).split(sep).slice(0, -1);
  const segments = folders.filter((segment) => !/^\(.+\)$/.test(segment));
  return `/${segments.join('/')}`;
}

/** @returns Every page route of the app. */
export function readPageRoutes(): string[] {
  return filesNamed(APP_DIR, 'page.tsx').map(routeOf).sort();
}

/**
 * The write methods a route module exports.
 *
 * @param source - The `route.ts` source.
 * @returns E.g. `['PUT', 'DELETE']`, in {@link WRITE_METHODS} order.
 */
export function exportedWriteMethods(source: string): string[] {
  return WRITE_METHODS.filter((method) =>
    new RegExp(`export\\s+(?:async\\s+)?(?:function\\s+${method}\\b|const\\s+${method}\\b)|export\\s*\\{[^}]*\\bas\\s+${method}\\b`).test(source),
  );
}

/**
 * @param group - Which BFF folder; Pact by default.
 * @returns Every write handler under the group's `src/app/api/<folder>`.
 */
export function readWriteHandlers(group: ParityGroup = PACT_GROUP): WriteHandler[] {
  return filesNamed(join(APP_DIR, 'api', group.apiFolder), 'route.ts')
    .flatMap((file) => exportedWriteMethods(readFileSync(file, 'utf8')).map((method) => ({ method, bff: routeOf(file) })))
    .sort((a, b) => `${a.bff} ${a.method}`.localeCompare(`${b.bff} ${b.method}`));
}

/**
 * @param group - Which group; Pact by default.
 * @returns What the real gate compares.
 */
export function readParityInputs(group: ParityGroup = PACT_GROUP): ParityInputs {
  return {
    ledger: readLedger(group),
    commands: readCliCommands(group),
    pages: readPageRoutes(),
    writeHandlers: readWriteHandlers(group),
  };
}

/**
 * Whether a reason explains itself.
 *
 * @param reason - The ledger's `reason`.
 * @returns `true` for a sentence of at least {@link MIN_REASON_LENGTH} characters.
 */
function isReason(reason: string | undefined): boolean {
  return typeof reason === 'string' && reason.trim().length >= MIN_REASON_LENGTH;
}

/**
 * Names that appear more than once.
 *
 * @param names - The names.
 * @returns The repeated ones, once each.
 */
function repeated(names: string[]): string[] {
  return [...new Set(names.filter((name, index) => names.indexOf(name) !== index))];
}

/**
 * Check a row's flag → field map against the command.
 *
 * @param row - The ledger row (with `fields`).
 * @param command - The CLI's command, when it has one.
 * @param g - The group the command belongs to.
 * @returns One sentence per flag missing from the map, per entry the command does not have, and
 *   per entry with no field.
 */
function fieldProblems(row: CommandRow, command: CliCommand | undefined, g: ParityGroup): string[] {
  if (!command || !row.fields) return [];
  const flags = [...command.arguments, ...command.options];
  const problems: string[] = [];
  for (const flag of flags) {
    if (!(flag in row.fields)) problems.push(`\`apiome ${g.name} ${row.cli} ${flag}\` has no field in the ledger row's fields: name the control that sets it.`);
  }
  for (const [flag, field] of Object.entries(row.fields)) {
    if (!flags.includes(flag)) problems.push(`The ledger maps \`${flag}\` for \`apiome ${g.name} ${row.cli}\`, which the command does not take: remove it.`);
    else if (typeof field !== 'string' || !field.trim()) problems.push(`\`apiome ${g.name} ${row.cli} ${flag}\` maps to an empty field.`);
  }
  return problems;
}

/**
 * Compare the ledger with the CLI, the pages and the write routes.
 *
 * @param inputs - The ledger and what it describes.
 * @param group - Whose commands and routes these are; Pact by default.
 * @returns One sentence per problem, saying how to fix it; empty when the two sides agree.
 */
export function checkParity({ ledger, commands, pages, writeHandlers }: ParityInputs, group: ParityGroup = PACT_GROUP): string[] {
  const problems: string[] = [];
  const pageSet = new Set(pages);
  const commandNames = new Set(commands.map((command) => command.name));

  // --- every command has a row, and every row a command -------------------------------------------
  const rowNames = ledger.commands.map((row) => row.cli);
  for (const name of repeated(rowNames)) problems.push(`\`apiome ${group.name} ${name}\` has more than one ledger row.`);
  for (const name of commandNames) {
    if (!rowNames.includes(name)) {
      problems.push(`\`apiome ${group.name} ${name}\` has no ledger row: add it to commands with its screen, or ui: null and a reason.`);
    }
  }
  for (const row of ledger.commands) {
    if (!commandNames.has(row.cli)) {
      problems.push(`The ledger row for \`apiome ${group.name} ${row.cli}\` names a command the CLI does not have: remove it or regenerate ${group.commandsFile}.`);
    }
    if (!/^(GET|POST|PUT|PATCH|DELETE) \/v1\//.test(row.rest ?? '')) {
      problems.push(`The ledger row for \`apiome ${group.name} ${row.cli}\` needs its REST route as "METHOD /v1/…".`);
    }
    if (row.ui === null) {
      if (!isReason(row.reason)) {
        problems.push(`\`apiome ${group.name} ${row.cli}\` has no screen and no reason: name the page that does the same, or say why there is none.`);
      }
    } else {
      if (!pageSet.has(row.ui)) problems.push(`The ledger says \`apiome ${group.name} ${row.cli}\` is done on ${row.ui}, which is not a page.`);
      if (row.reason !== undefined) problems.push(`\`apiome ${group.name} ${row.cli}\` has a screen, so its reason is stale: remove it.`);
    }
    if (row.fields !== undefined) problems.push(...fieldProblems(row, commands.find((command) => command.name === row.cli), group));
  }

  // --- every write route has a row, and every row a write route -----------------------------------
  const key = (route: { method: string; bff: string }) => `${route.method} ${route.bff}`;
  const handlerKeys = new Set(writeHandlers.map(key));
  const writeKeys = ledger.writeRoutes.map(key);
  for (const name of repeated(writeKeys)) problems.push(`${name} has more than one ledger row.`);
  for (const handler of writeHandlers) {
    if (!writeKeys.includes(key(handler))) {
      problems.push(`${key(handler)} is a ${group.noun} write route with no ledger row: add it to writeRoutes with its page and \`apiome ${group.name}\` command, or cli: null and a reason.`);
    }
  }
  for (const row of ledger.writeRoutes) {
    if (!handlerKeys.has(key(row))) {
      problems.push(`The ledger row for ${key(row)} names a write route the UI does not have: remove it.`);
    }
    if (!pageSet.has(row.ui)) problems.push(`The ledger says ${key(row)} is sent from ${row.ui}, which is not a page.`);
    if (!/^(POST|PUT|PATCH|DELETE) \/v1\//.test(row.rest ?? '')) {
      problems.push(`The ledger row for ${key(row)} needs its REST route as "METHOD /v1/…".`);
    }
    if (row.cli === null) {
      if (!isReason(row.reason)) {
        problems.push(`${key(row)} has no \`apiome ${group.name}\` command and no reason: name the command, or say why there is none.`);
      }
    } else {
      if (!commandNames.has(row.cli)) problems.push(`The ledger says ${key(row)} is \`apiome ${group.name} ${row.cli}\`, which the CLI does not have.`);
      if (row.reason !== undefined) problems.push(`${key(row)} has a command, so its reason is stale: remove it.`);
    }
  }

  return problems;
}
