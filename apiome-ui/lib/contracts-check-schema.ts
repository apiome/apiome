/**
 * **Check a payload against a schema** — SCT-9.5 (#7480): the model of the payload test that the
 * Contracts Check page (**Against → A schema**) and the Test bench tab share.
 *
 * Pure. apiome-rest answers `POST …/schemas/{ref}/validate` with a `report` when the call names a
 * strictness, a reading or ignore rules (SCT-9.3): one entry of a check report with `kind: schema`
 * and a `target` in place of an operation. This file reads that entry, says how a finding's
 * **Spec expects** and **You sent** read, names the required properties a payload leaves out, keeps
 * the picked schema in the page's address, and writes the same check as an `apiome schema test`
 * command, a curl of the REST call and a pipeline step.
 *
 * Authority: `docs/mockups/contract-testing/check.html` (Notes → Against: A schema).
 */

import { shellLines, shellQuote, type CommandSurface } from '@lib/command-block';
import { isObject } from './contracts-check-payload';
import {
  readFinding,
  resultTiles,
  shownValue,
  type Finding,
  type ResultTiles,
  type UncheckedPart,
  type Verdict,
} from './contracts-check-report';
import type { IgnoreRule, Mode, Profile } from './contracts-check';

// --- the report entry -----------------------------------------------------------------------------------

/** One payload checked against a schema, as apiome-rest reports it. */
export interface SchemaEntry {
  verdict: Verdict;
  /** The strictness the payload was judged under, or `null` when the report does not say. */
  profile: string | null;
  /** The reading used (`provider` or `consumer`), or `null`. */
  mode: string | null;
  /** The schema: its name (`null` for one without a name) and where it is in the spec. */
  target: { name: string | null; pointer: string | null };
  findings: Finding[];
  unchecked: UncheckedPart[];
  /** Why the verdict is what it is, when the report says. */
  reason: string | null;
}

const VERDICTS: readonly string[] = ['passed', 'failed', 'unchecked'];
const text = (value: unknown): string | null => (typeof value === 'string' && value ? value : null);

/**
 * Read the `report` of a validate answer.
 *
 * @param raw - The answer's `report`.
 * @returns The entry, or `null` when the answer has no report (a call without strictness, reading or
 *   ignore rules, or an older apiome-rest).
 */
export function readSchemaEntry(raw: unknown): SchemaEntry | null {
  if (!isObject(raw) || !VERDICTS.includes(raw.verdict as string)) return null;
  const target = isObject(raw.target) ? raw.target : {};
  return {
    verdict: raw.verdict as Verdict,
    profile: text(raw.profile),
    mode: text(raw.mode),
    target: { name: text(target.name), pointer: text(target.pointer) },
    findings: Array.isArray(raw.findings) ? raw.findings.flatMap((item) => readFinding(item) ?? []) : [],
    unchecked: Array.isArray(raw.unchecked)
      ? raw.unchecked.flatMap((item) =>
          isObject(item)
            ? [{ part: text(item.part) ?? 'body', exchangePointer: text(item.exchangePointer) ?? '', reason: text(item.reason) ?? '' }]
            : [],
        )
      : [],
    reason: text(raw.reason),
  };
}

/**
 * The entry of a validate answer that asked for a report.
 *
 * Every kind of schema is judged since SCT-9.10 (#7485): a schema of an OpenAPI document, a JSON
 * Schema file, a registry type, an Avro or Protobuf type, a projected one. An `unchecked` entry is a
 * verdict like the others: it says the payload was not checked, or that part of the schema
 * constrained nothing, so the payload never reads as passed because plain validation found nothing.
 *
 * @param answer - The validate answer: its `report`.
 * @returns The entry to show, or `null` when the answer has no report.
 */
export function judgedEntry(answer: { report?: unknown } | null): SchemaEntry | null {
  return answer ? readSchemaEntry(answer.report) : null;
}

/**
 * The verdict of one validate answer, for a list of checked files.
 *
 * @param answer - The validate answer.
 * @returns The judged verdict; for an answer without a report, whether the payload is valid;
 *   `unchecked` for a payload that could not be checked at all.
 */
export function answerVerdict(answer: { report?: unknown; valid?: boolean | null; ok?: boolean }): Verdict {
  const entry = judgedEntry(answer);
  if (entry) return entry.verdict;
  if (answer.ok === false || typeof answer.valid !== 'boolean') return 'unchecked';
  return answer.valid ? 'passed' : 'failed';
}

/**
 * Why a checked payload cannot be kept as a contract case, when the schema is the reason.
 *
 * A saved case runs against the OpenAPI document of each version its contract follows. A registry
 * type belongs to no version, and a type that is checked in another language (Avro, Protobuf) or
 * through a projection is not a schema of that document.
 *
 * @param answer - The validate answer: the reference it was asked for and what that resolved to.
 * @returns The reason, or `null` when the schema can be saved against.
 */
export function schemaSaveBlock(answer: { schema_ref?: string; source?: { kind?: string; projected?: boolean } | null }): string | null {
  if (answer.source?.kind === 'registry' || answer.schema_ref?.startsWith('registry/')) {
    return 'A registry type belongs to no version, so no contract can follow it. It can be checked, not saved as a case.';
  }
  if (answer.source?.projected === true) {
    return 'Only a payload checked against a schema of the version’s OpenAPI document can be saved.';
  }
  return null;
}

/**
 * Count an entry's findings for the tiles.
 *
 * @param entry - The entry.
 * @returns Errors, warnings, unchecked parts and ignored findings.
 */
export function schemaTiles(entry: SchemaEntry): ResultTiles {
  return resultTiles(entry);
}

/**
 * How the entry names its schema.
 *
 * @param entry - The entry.
 * @returns The schema's name, else where it is in the spec, else `the schema`.
 */
export function schemaTargetName(entry: SchemaEntry): string {
  return entry.target.name ?? entry.target.pointer ?? 'the schema';
}

// --- which schema is it? (SCT-9.12) ----------------------------------------------------------------------

/** One schema a payload was tried against, as apiome-rest ranks it. */
export interface SchemaSuggestion {
  name: string;
  /** The reference that names it, or `null` when only its pointer does. */
  ref: string | null;
  pointer: string | null;
  verdict: Verdict;
  errors: number;
  /** How many of the payload's properties it declares, of how many. */
  declared: number;
  properties: number;
  acceptsNearlyAnything: boolean;
  /** Whether it passed and describes most of the payload. */
  confident: boolean;
  /** For `unchecked`: what could not be checked. */
  reason: string | null;
}

/** The answer to **Suggest a schema**. */
export interface SchemaSuggestions {
  /** How many schemas were tried: all the version names. */
  tried: number;
  /** The best of them, in apiome-rest's order. */
  schemas: SchemaSuggestion[];
}

/**
 * Read the `suggestions` of a validate answer that asked to `detect` the schema.
 *
 * @param answer - The validate answer.
 * @returns The suggestions, or `null` when the answer has none (a refusal, or an unreadable payload).
 */
export function readSuggestions(answer: { suggestions?: unknown }): SchemaSuggestions | null {
  const raw = answer.suggestions;
  if (!isObject(raw) || !Array.isArray(raw.schemas)) return null;
  const number = (value: unknown): number => (typeof value === 'number' ? value : 0);
  const schemas = raw.schemas.flatMap((item): SchemaSuggestion[] => {
    if (!isObject(item) || typeof item.name !== 'string' || !VERDICTS.includes(item.verdict as string)) return [];
    return [
      {
        name: item.name,
        ref: text(item.ref),
        pointer: text(item.pointer),
        verdict: item.verdict as Verdict,
        errors: number(item.errors),
        declared: number(item.declared_properties),
        properties: number(item.payload_properties),
        acceptsNearlyAnything: item.accepts_nearly_anything === true,
        confident: item.confident === true,
        reason: text(item.reason),
      },
    ];
  });
  return { tried: Math.max(number(raw.tried), schemas.length), schemas };
}

/**
 * How a suggestion's badge reads.
 *
 * @param item - The suggestion.
 * @returns The label and the badge's tone. Only a confident one is green:
 *   a schema that merely lets the payload through is no match.
 */
export function suggestionOutcome(item: SchemaSuggestion): { label: string; tone: 'ok' | 'danger' | 'neutral' | 'warn' } {
  if (item.confident) return { label: 'Likely', tone: 'ok' };
  if (item.verdict === 'failed') return { label: `${item.errors.toLocaleString('en-US')} error${item.errors === 1 ? '' : 's'}`, tone: 'danger' };
  return item.verdict === 'passed' ? { label: 'No errors', tone: 'neutral' } : { label: 'Unchecked', tone: 'warn' };
}

/**
 * The same question as a command.
 *
 * @param revisionRef - The version's reference.
 * @param profile - The strictness.
 * @param mode - The reading.
 * @returns The `apiome schema test --detect` command.
 */
export function detectCommand(revisionRef: string, profile: Profile, mode: Mode): string {
  return `apiome schema test --schema ${shellQuote(revisionRef)} --payload ${TYPED_FILE} --profile ${profile} --mode ${mode} --detect`;
}

// --- reading a finding ----------------------------------------------------------------------------------

/** What **You sent** says for a required property the payload does not have. */
export const MISSING_TEXT = 'Required, and missing';

/** The last token of a JSON Pointer, unescaped. */
function lastToken(pointer: string): string {
  return pointer.slice(pointer.lastIndexOf('/') + 1).replace(/~1/g, '/').replace(/~0/g, '~');
}

/**
 * The required property a finding says is missing.
 *
 * @param finding - A finding.
 * @returns The property's name, or `null` for any other finding.
 */
export function missingProperty(finding: Finding): string | null {
  if (finding.keyword !== 'required') return null;
  const named = isObject(finding.expected) ? text(finding.expected.required) : null;
  return named ?? (finding.exchangePointer ? lastToken(finding.exchangePointer) : null);
}

/**
 * The required properties a payload leaves out, by name, in the report's order.
 *
 * @param entry - The entry.
 * @returns Each name once; ignored findings are left out.
 */
export function missingRequired(entry: SchemaEntry): string[] {
  const names = entry.findings.flatMap((finding) => (finding.ignored ? [] : (missingProperty(finding) ?? [])));
  return [...new Set(names)];
}

/**
 * What **Spec expects** shows for a finding.
 *
 * A missing required property shows that property's own schema (`"id": { "type": "integer" }`)
 * rather than the whole object that requires it. An undeclared property shows the names the schema
 * does declare. Any other finding shows the fragment apiome-rest
 * sent — named by its property when the finding points at a keyword of one — else what the rule
 * expected.
 *
 * @param finding - The finding.
 * @returns The text, or `null` when the report says nothing about it.
 */
export function schemaExpectation(finding: Finding): string | null {
  // The version has no such schema: there is nothing of it to show, and the names are listed apart.
  if (finding.code === 'payload.target') return null;
  const fragment = finding.specFragment;
  const missing = missingProperty(finding);
  if (missing !== null) {
    const properties = isObject(fragment) && isObject(fragment.properties) ? fragment.properties : null;
    if (properties && missing in properties) return `${JSON.stringify(missing)}: ${shownValue(properties[missing])}`;
    const types = isObject(finding.expected) ? finding.expected.type : null;
    return `${JSON.stringify(missing)}${Array.isArray(types) && types.length ? `: ${types.join(' or ')}` : ''}`;
  }
  // An undeclared property: the names the schema does declare say more than the whole schema.
  if (finding.code.endsWith('undeclared') && Array.isArray(finding.expected) && finding.expected.every((name) => typeof name === 'string')) {
    return finding.expected.length > 0 ? `Declares ${finding.expected.join(', ')}` : 'Declares no properties';
  }
  // A fragment too long to send whole arrives as text already cut: it is shown as it is.
  if (typeof fragment === 'string') return fragment;
  if (fragment !== undefined) {
    const tokens = (finding.specPointer ?? '').split('/');
    // `…/properties/total/type` points at a keyword of the property `total`.
    const owner = tokens.length >= 3 && tokens[tokens.length - 3] === 'properties' ? lastToken(`/${tokens[tokens.length - 2]}`) : null;
    return owner !== null && isObject(fragment) ? `${JSON.stringify(owner)}: ${shownValue(fragment)}` : shownValue(fragment);
  }
  return finding.expected !== undefined ? shownValue(finding.expected) : null;
}

/**
 * What **You sent** shows for a finding.
 *
 * @param finding - The finding.
 * @returns The value the payload has there, {@link MISSING_TEXT} for a required property it does not
 *   have, or `null` when the report does not say.
 */
export function schemaSent(finding: Finding): string | null {
  if (missingProperty(finding) !== null) return MISSING_TEXT;
  return finding.actual !== undefined ? shownValue(finding.actual) : null;
}

/** What each reading means for a payload on its own, for the control's `title`. */
export const PAYLOAD_MODE_HINT: Record<Mode, string> = {
  provider: 'The payload must satisfy the schema',
  consumer: 'The payload lists the fields you rely on; missing optional fields are fine',
};

// --- the address ----------------------------------------------------------------------------------------

/**
 * A picked schema as the page's address keeps it.
 *
 * @param ref - The schema's whole reference (`project/shop/2.0.0/Order`, `registry/std/email`).
 * @param revisionRef - The version's reference (`project/shop/2.0.0`).
 * @returns The schema's key in the version (`Order`), or the whole reference for a schema that is
 *   not the version's own.
 */
export function schemaParam(ref: string, revisionRef: string): string {
  return ref.startsWith(`${revisionRef}/`) ? ref.slice(revisionRef.length + 1) : ref;
}

/**
 * The references an address's `schema` may stand for, in the order they are tried.
 *
 * @param param - The address's `schema`.
 * @param revisionRef - The version's reference.
 * @returns The schema as a key of the version, then as a whole reference.
 */
export function schemaRefCandidates(param: string, revisionRef: string): string[] {
  return [`${revisionRef}/${param}`, param];
}

// --- several files --------------------------------------------------------------------------------------

/** The most payload files one check takes. Each is one call, sent one after the other. */
export const MAX_SCHEMA_FILES = 50;

/** One payload file read into the page. */
export interface SchemaFile {
  name: string;
  text: string;
}

// --- the same, from anywhere ----------------------------------------------------------------------------

/** What the schema command block is built from. Never a payload: only what names the check. */
export interface SchemaCommandState {
  /** The schema's whole reference, or `''` when none is picked. */
  ref: string;
  profile: Profile;
  mode: Mode;
  ignore: readonly IgnoreRule[];
  /** The names of the uploaded files (`[]` for a payload typed in the editor). */
  files: readonly string[];
}

/** The exit codes line under the `apiome schema test` command. */
export const SCHEMA_EXIT_CODES = 'Exit 0 passed · 6 failed · 1 unchecked, or the command could not run.';

/** The file a typed payload stands for in the command. */
const TYPED_FILE = 'payload.json';

/** The most files the command names one by one. */
const MAX_NAMED_FILES = 5;

/**
 * The same schema check on each surface a pipeline uses.
 *
 * @param state - What names the check.
 * @returns The `apiome schema test` command, a curl of the REST call and a pipeline step.
 */
export function schemaCommandSurfaces(state: SchemaCommandState): CommandSurface[] {
  const ref = state.ref || 'project/<project>/<version>/<schema>';
  const usable = state.files.filter((name) => name && !/\s/.test(name));
  const files = usable.length > 0 && usable.length === state.files.length ? usable : [TYPED_FILE];
  const named = files.slice(0, MAX_NAMED_FILES);
  const scoped = state.ignore.filter((rule) => rule.pointer || rule.schema);
  const args = [
    `--schema ${shellQuote(ref)}`,
    ...named.map((name) => `--payload ${shellQuote(name)}`),
    `--profile ${state.profile} --mode ${state.mode}`,
    ...state.ignore.map((rule) => `--ignore ${shellQuote(`${rule.code}:${rule.reason}`)}`),
  ];
  // The payload is named, never printed: the file's contents go where the placeholder is.
  const body =
    [
      `{"instance":<the contents of ${named[0]}>`,
      `"profile":"${state.profile}","mode":"${state.mode}"`,
      ...(state.ignore.length ? [`"ignore":${JSON.stringify(state.ignore)}`] : []),
    ].join(',') + '}';
  const path = ref.split('/').map((segment) => encodeURIComponent(segment)).join('/');
  return [
    {
      id: 'apiome',
      label: 'apiome',
      text: shellLines('apiome schema test', args),
      notes: [
        SCHEMA_EXIT_CODES,
        ...(files.length > named.length ? [`Repeat --payload for each of the ${files.length} files.`] : []),
        ...(scoped.length ? ['--ignore takes a rule code and a reason: here it ignores the rule everywhere, not only where this page does.'] : []),
      ],
    },
    {
      id: 'curl',
      label: 'curl',
      text: shellLines(`curl -X POST "$APIOME_BASE_URL/v1/tenants/$APIOME_TENANT_ID/schemas/${path}/validate"`, [
        '-H "Authorization: Bearer $APIOME_API_KEY"',
        '-H "Content-Type: application/json"',
        '-d @validate.json',
      ]),
      notes: [`validate.json: ${body}`, 'One call checks one payload.'],
    },
    {
      id: 'action',
      label: 'GitHub Action',
      text: [
        '- run: >',
        `    apiome schema test --schema ${ref}`,
        `    ${named.map((name) => `--payload ${name}`).join(' ')}`,
        `    --profile ${state.profile} --mode ${state.mode}`,
        '    --format sarif --out schema-test.sarif',
        '  env:',
        '    APIOME_API_KEY: ${{ secrets.APIOME_SCHEMAS_KEY }}',
        '    APIOME_TENANT_ID: {tenant}',
      ].join('\n'),
      notes: ['Run it in the ghcr.io/apiome/diff-action image, which carries the CLI. The key needs full access: the CI: contract tests preset does not cover this command.'],
    },
  ];
}
