/**
 * Agreement templates — CAG-1.3 (#6977), the Contract Template Library.
 *
 * A template is a ready-made agreement (title, parties, SLA terms, legal text) whose words may hold
 * placeholder variables written `{{name}}`. Creating a draft from one fills every placeholder.
 * This module is the screens' model, pure and shared by the gallery, the dialogs, the BFF routes
 * and the tests:
 *
 * - the vocabulary: {@link TEMPLATE_CATEGORIES} with the labels the cards show;
 * - {@link requiredPlaceholders} / {@link missingValues}: which fields the **Use template** form
 *   must have before it is sent (REST checks again and names any it misses);
 * - {@link pickInstantiateBody} / {@link pickTemplateCreateBody}: the BFF's check of a body before
 *   it calls REST;
 * - {@link legalParagraphs}: legal text split into the paragraphs the preview draws.
 */

import type { AgreementParty, AgreementTerm } from './agreements';
import { AGREEMENTS_ROUTE } from './agreements';

/** The template gallery. */
export const AGREEMENT_TEMPLATES_ROUTE = `${AGREEMENTS_ROUTE}/templates`;

/** The kinds of agreement a template is for (REST's `category`). */
export const TEMPLATE_CATEGORY_IDS = [
  'api',
  'data_sharing',
  'data_processing',
  'internal',
  'partner',
  'other',
] as const;

/** One category. */
export type TemplateCategory = (typeof TEMPLATE_CATEGORY_IDS)[number];

/** How each category reads on a card and in the filter. */
export const TEMPLATE_CATEGORIES: Readonly<Record<TemplateCategory, string>> = {
  api: 'API',
  data_sharing: 'Data sharing',
  data_processing: 'Data processing',
  internal: 'Internal',
  partner: 'Partner',
  other: 'Other',
};

/** One variable a template's text uses. */
export interface TemplatePlaceholder {
  name: string;
  label: string;
  description?: string | null;
  /** Used when the form leaves it blank; without one, the placeholder must be filled. */
  default?: string | null;
}

/** A template as REST answers it. */
export interface AgreementTemplate {
  id: string;
  builtin: boolean;
  name: string;
  category: TemplateCategory;
  summary?: string | null;
  title: string;
  description?: string | null;
  parties: AgreementParty[];
  terms: AgreementTerm[];
  legal_text?: string | null;
  placeholders: TemplatePlaceholder[];
  source_agreement_id?: string | null;
}

/** The longest value a placeholder takes (REST's limit). */
export const MAX_VALUE = 500;
/** The longest legal text (REST's limit). */
export const MAX_LEGAL_TEXT = 100_000;

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const NAME = /^[a-z][a-z0-9_]{0,49}$/;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Whether a string is a template id (a UUID), before it is put in a REST path.
 *
 * @param value - The id.
 * @returns Whether it is one.
 */
export function isTemplateId(value: string): boolean {
  return UUID.test(value);
}

/**
 * The placeholders the form must fill: those with no default.
 *
 * @param template - The template.
 * @returns The placeholders without a default, in the template's order.
 */
export function requiredPlaceholders(template: AgreementTemplate): TemplatePlaceholder[] {
  return template.placeholders.filter((placeholder) => !placeholder.default?.trim());
}

/**
 * The required placeholders the form has no value for.
 *
 * @param template - The template.
 * @param values - The form's values, by placeholder name.
 * @returns Their names.
 */
export function missingValues(
  template: AgreementTemplate,
  values: Readonly<Record<string, string>>,
): string[] {
  return requiredPlaceholders(template)
    .filter((placeholder) => !values[placeholder.name]?.trim())
    .map((placeholder) => placeholder.name);
}

/**
 * A count with its noun, singular for one.
 *
 * @param count - How many.
 * @param noun - The singular noun.
 * @returns E.g. `4 clauses`, `1 clause`.
 */
export function countOf(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`;
}

/**
 * The facts line of a template's card: clauses pre-populated and fields to fill in.
 *
 * @param template - The template.
 * @returns E.g. `4 clauses · 2 fields to fill in`.
 */
export function templateFacts(template: AgreementTemplate): string {
  const required = requiredPlaceholders(template).length;
  const fields = required ? `${countOf(required, 'field')} to fill in` : 'nothing to fill in';
  return `${countOf(template.terms.length, 'clause')} · ${fields}`;
}

/**
 * The values to send: trimmed, blanks left out so the template's defaults apply.
 *
 * @param values - The form's values.
 * @returns The variables.
 */
export function variablesToSend(values: Readonly<Record<string, string>>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [name, value] of Object.entries(values)) {
    if (value.trim()) out[name] = value.trim();
  }
  return out;
}

/**
 * Legal text as paragraphs: split on blank lines, each trimmed, empty ones dropped.
 *
 * @param text - The legal text, or nothing.
 * @returns The paragraphs.
 */
export function legalParagraphs(text: string | null | undefined): string[] {
  return (text ?? '')
    .split(/\n\s*\n/)
    .map((paragraph) => paragraph.trim())
    .filter(Boolean);
}

/** A checked body, or why it is refused. */
type Picked<T> = { ok: true; body: T } | { ok: false; error: string };

/**
 * Check a **Use template** body before it is sent to REST.
 *
 * @param body - The browser's JSON: `{ variables?, title?, effective_start?, effective_end? }`.
 * @returns The body for REST, or why it is refused.
 */
export function pickInstantiateBody(body: unknown): Picked<Record<string, unknown>> {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const allowed = ['variables', 'title', 'effective_start', 'effective_end', 'renewal_date'];
  const extra = Object.keys(doc).find((key) => !allowed.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a field of a template's draft.` };
  const out: Record<string, unknown> = {};
  if (doc.variables !== undefined) {
    const vars = doc.variables;
    if (!vars || typeof vars !== 'object' || Array.isArray(vars))
      return { ok: false, error: 'variables must be an object.' };
    for (const [name, value] of Object.entries(vars as Record<string, unknown>)) {
      if (!NAME.test(name)) return { ok: false, error: `${name} is not a placeholder name.` };
      if (typeof value !== 'string' || value.length > MAX_VALUE)
        return { ok: false, error: `${name} must be text of at most ${MAX_VALUE} characters.` };
    }
    out.variables = vars;
  }
  if (doc.title !== undefined && doc.title !== null) {
    if (typeof doc.title !== 'string' || doc.title.length > 200)
      return { ok: false, error: 'title must be text of at most 200 characters.' };
    if (doc.title.trim()) out.title = doc.title.trim();
  }
  for (const key of ['effective_start', 'effective_end', 'renewal_date']) {
    const value = doc[key];
    if (value === undefined || value === null || value === '') continue;
    if (typeof value !== 'string' || !DATE.test(value))
      return { ok: false, error: `${key} must be a date (YYYY-MM-DD).` };
    out[key] = value;
  }
  return { ok: true, body: out };
}

/**
 * Check a **Save as template** body before it is sent to REST. The screens save from an agreement
 * only; a template written from scratch goes through the REST API.
 *
 * @param body - `{ name, category?, summary?, source_agreement_id, replace_party_names? }`.
 * @returns The body for REST, or why it is refused.
 */
export function pickTemplateCreateBody(body: unknown): Picked<Record<string, unknown>> {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const allowed = ['name', 'category', 'summary', 'source_agreement_id', 'replace_party_names'];
  const extra = Object.keys(doc).find((key) => !allowed.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a field of a template.` };
  if (typeof doc.name !== 'string' || !doc.name.trim() || doc.name.length > 120)
    return { ok: false, error: 'name must be 1 to 120 characters.' };
  if (
    doc.category !== undefined &&
    !(TEMPLATE_CATEGORY_IDS as readonly unknown[]).includes(doc.category)
  )
    return { ok: false, error: 'category is not a template category.' };
  if (
    doc.summary !== undefined &&
    doc.summary !== null &&
    (typeof doc.summary !== 'string' || doc.summary.length > 1000)
  )
    return { ok: false, error: 'summary must be text of at most 1000 characters.' };
  if (typeof doc.source_agreement_id !== 'string' || !UUID.test(doc.source_agreement_id))
    return { ok: false, error: 'source_agreement_id must be an agreement id.' };
  if (doc.replace_party_names !== undefined && typeof doc.replace_party_names !== 'boolean')
    return { ok: false, error: 'replace_party_names must be true or false.' };
  const out: Record<string, unknown> = {
    name: doc.name.trim(),
    source_agreement_id: doc.source_agreement_id,
  };
  if (doc.category !== undefined) out.category = doc.category;
  if (typeof doc.summary === 'string' && doc.summary.trim()) out.summary = doc.summary.trim();
  if (doc.replace_party_names !== undefined) out.replace_party_names = doc.replace_party_names;
  return { ok: true, body: out };
}

/**
 * Check a legal-text save (`{ legal_text, version }`) before it is sent to REST as a `PATCH`.
 *
 * @param body - The browser's JSON.
 * @returns The text (`null` clears it) and the version read, or why it is refused.
 */
export function pickLegalTextPatch(
  body: unknown,
):
  | { ok: true; legalText: string | null; version: number | null }
  | { ok: false; error: string } {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => key !== 'legal_text' && key !== 'version');
  if (extra) return { ok: false, error: `${extra} is not a field of a legal text save.` };
  if (doc.legal_text !== null && typeof doc.legal_text !== 'string')
    return { ok: false, error: 'legal_text must be text or null.' };
  if (typeof doc.legal_text === 'string' && doc.legal_text.length > MAX_LEGAL_TEXT)
    return { ok: false, error: `The legal text holds at most ${MAX_LEGAL_TEXT} characters.` };
  let version: number | null = null;
  if (doc.version !== undefined && doc.version !== null) {
    if (typeof doc.version !== 'number' || !Number.isInteger(doc.version) || doc.version < 1)
      return { ok: false, error: 'version must be a positive whole number.' };
    version = doc.version;
  }
  const text = typeof doc.legal_text === 'string' && doc.legal_text.trim() ? doc.legal_text : null;
  return { ok: true, legalText: text, version };
}
