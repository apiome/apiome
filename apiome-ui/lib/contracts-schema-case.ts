/**
 * The model of a **schema case** in the workspace — SCT-9.8 (#7483).
 *
 * A schema case is a payload checked against one schema of the version, with no request or response
 * around it (`kind: "schema"`, an `apiome.contract.payload/v1` document, SCT-9.6). This file reads a
 * stored one into the case editor, writes the document back, and reads what a run says of one. The
 * editor, the Check page's **Save as a contract case** and the run page share it.
 *
 * Pure: no React, no network.
 */

import { isObject, type Json } from './contracts-check-payload';
import type { Finding, ReportEntry } from './contracts-check-report';
import type { SchemaEntry } from './contracts-check-schema';

/** The rule code of a case whose schema the version does not have. */
export const MISSING_SCHEMA_CODE = 'payload.target';

// --- the payload document ------------------------------------------------------------------------------

/** A payload as the editor holds it. */
export interface PayloadForm {
  /** The schema: a component schema's name, or a JSON Pointer (it starts with `/`); `''` when none. */
  schema: string;
  /** The payload, as text. */
  payload: string;
}

const text = (value: unknown): string => (typeof value === 'string' ? value : '');

/**
 * A payload document as the editor's form.
 *
 * @param document - The case's `payload`.
 * @returns The form, or `null` when the form cannot hold the payload exactly (a `base64` body).
 */
export function payloadForm(document: Json | null): PayloadForm | null {
  const body = isObject(document?.body) ? document.body : null;
  if (!document || !body) return null;
  if ('json' in body) return { schema: text(document.schema), payload: JSON.stringify(body.json, null, 2) };
  return typeof body.text === 'string' ? { schema: text(document.schema), payload: body.text } : null;
}

/** A payload's body, or why there is none. */
export type PayloadBody = { body: Json; problem: null } | { body: null; problem: string };

/**
 * The body of a payload document.
 *
 * @param payload - The payload as typed.
 * @param before - The stored body being edited: its `contentType` is kept, and so is its form (`text`
 *   stays text). Without one the payload is JSON.
 * @returns The body, or why the payload cannot be one.
 */
export function payloadBody(payload: string, before: Json | null = null): PayloadBody {
  if (payload.trim() === '') return { body: null, problem: 'Type a payload.' };
  const typed = typeof before?.contentType === 'string' ? { contentType: before.contentType } : {};
  if (before && 'text' in before) return { body: { ...typed, text: payload }, problem: null };
  try {
    return { body: { ...typed, json: JSON.parse(payload) as unknown }, problem: null };
  } catch (error) {
    return { body: null, problem: `The payload is not JSON: ${error instanceof Error ? error.message : 'it cannot be read'}` };
  }
}

/**
 * A schema case for `POST …/cases`.
 *
 * @param fields - The schema, the payload's body, the name and whether the schema must accept it.
 * @returns The case.
 */
export function schemaCaseOf(fields: { schema: string; body: Json; name: string; expect: string }): Json {
  return { kind: 'schema', payload: { name: fields.name.trim(), schema: fields.schema, body: fields.body, expect: fields.expect } };
}

/**
 * The schema a stored case names.
 *
 * @param item - The case: its kind, and its payload document.
 * @returns The name or pointer, or `null` for a case of another kind.
 */
export function caseSchema(item: { kind: string; payload?: Json | null }): string | null {
  return item.kind === 'schema' ? text(item.payload?.schema) || null : null;
}

// --- a run's entry -------------------------------------------------------------------------------------

/**
 * How a run names a schema case's schema.
 *
 * @param entry - The case's report entry.
 * @returns Its name, else its pointer; `null` for an entry of another kind.
 */
export function entrySchema(entry: ReportEntry): string | null {
  return entry.schema ? (entry.schema.name ?? entry.schema.pointer ?? 'a schema') : null;
}

/**
 * A run's entry as the payload test's result reads it (`SchemaEntryResult`).
 *
 * @param entry - A schema case's report entry.
 * @param run - The strictness and reading of the run.
 * @returns The entry, or `null` for a case of another kind.
 */
export function schemaEntryOf(entry: ReportEntry, run: { profile: string; mode: string }): SchemaEntry | null {
  if (!entry.schema) return null;
  return {
    verdict: entry.verdict,
    profile: run.profile,
    mode: run.mode,
    target: entry.schema,
    findings: entry.findings,
    unchecked: entry.unchecked,
    reason: entry.reason,
  };
}

/** A schema the checked version does not have. */
export interface MissingSchema {
  /** What the report says, e.g. `this version has no schema 'Ordr'; did you mean 'Order'?`. */
  message: string;
  /** The names the version does have (`[]` when the case names its schema by pointer). */
  names: string[];
}

/**
 * Whether an entry says the version no longer has the case's schema.
 *
 * @param findings - The entry's findings.
 * @returns What the report says, or `null` when the version has the schema.
 */
export function missingSchema(findings: readonly Finding[]): MissingSchema | null {
  const finding = findings.find((item) => item.code === MISSING_SCHEMA_CODE);
  if (!finding) return null;
  const names = Array.isArray(finding.expected) ? finding.expected.filter((name): name is string => typeof name === 'string') : [];
  return { message: finding.message, names };
}
