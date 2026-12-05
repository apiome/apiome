/**
 * The model of an agreement's **Data sharing** tab — CAG-2.1 (#6981), Schema-Based Data Sharing.
 *
 * A data-sharing agreement names the Apiome schema classes it shares instead of describing the data
 * in prose. Each **element** is one frozen class schema (a class of a published or frozen project
 * version) with the properties included, the access the receiving party gets (`read`, `write`,
 * `aggregate_only`) and how the data must be handled (encryption at rest, no export, a retention
 * limit in days). REST keeps the definition and writes the agreement's next version on every change.
 *
 * Pure: the types the screens and the BFF share, the labels, the checks the tab runs before a save,
 * the property tree's checkbox state, and the BFF's pickers of the browser's query and body.
 */

/** What the receiving party may do with the shared data. */
export const ACCESS_LEVEL_IDS = ['read', 'write', 'aggregate_only'] as const;

/** An access level. */
export type AccessLevel = (typeof ACCESS_LEVEL_IDS)[number];

/** How each access level reads, with a one-line explanation. */
export const ACCESS_LEVELS: Readonly<Record<AccessLevel, { label: string; hint: string }>> = {
  read: { label: 'Read', hint: 'Read single records.' },
  write: { label: 'Write', hint: 'Read and write single records.' },
  aggregate_only: {
    label: 'Aggregate only',
    hint: 'Only aggregates over the data (counts, sums, averages), never single records.',
  },
};

/** The most schema classes one agreement shares (REST's `MAX_ELEMENTS`). */
export const MAX_ELEMENTS = 50;
/** The longest retention limit, in days (REST's `MAX_RETENTION_DAYS`). */
export const MAX_RETENTION_DAYS = 36500;

/** The largest daily usage limit (REST's `MAX_USAGE_LIMIT`) — CAG-2.4 (#6984). */
export const MAX_USAGE_LIMIT = 1_000_000_000;

/** One property a class schema declares. */
export interface SchemaProperty {
  name: string;
  /** The JSON Schema type (`string`, `integer`, `object`…); `any` when unset. */
  type: string;
  description?: string | null;
  required: boolean;
}

/** A frozen class schema the picker lists (`GET …/agreements/shareable-schemas`). */
export interface ShareableSchema {
  class_schema_id: string;
  project_slug: string;
  project_name: string;
  version_label: string;
  /** `false`: the version is frozen, not published. */
  published: boolean;
  published_at?: string | null;
  class_name: string;
  class_description?: string | null;
  properties: SchemaProperty[];
}

/** How the receiving party must handle one element's data. */
export interface HandlingRequirements {
  encryption_at_rest: boolean;
  no_export: boolean;
  /** Days the data may be kept; `null` sets no limit. */
  retention_days: number | null;
}

/**
 * How much of one shared class the receiving party may use a day — CAG-2.4 (#6984). Each limit
 * counts reported records or calls per UTC day; `null` sets no limit. Usage monitoring (the
 * **Usage** tab) compares the access log against them.
 */
export interface UsageLimits {
  reads_per_day: number | null;
  writes_per_day: number | null;
  exports_per_day: number | null;
}

/** No usage limit. */
export const NO_USAGE_LIMITS: UsageLimits = Object.freeze({
  reads_per_day: null,
  writes_per_day: null,
  exports_per_day: null,
});

/** The limit fields in the order the editor shows them, with their labels. */
export const USAGE_LIMIT_FIELDS: ReadonlyArray<{ key: keyof UsageLimits; label: string }> = [
  { key: 'reads_per_day', label: 'Reads a day' },
  { key: 'writes_per_day', label: 'Writes a day' },
  { key: 'exports_per_day', label: 'Exports a day' },
];

/** One shared schema class, as REST answers it. */
export interface DataSharingElement {
  /** `null` once the class's project version was deleted. */
  class_schema_id: string | null;
  project_slug: string;
  version_label: string;
  class_name: string;
  included_properties: string[];
  access_level: AccessLevel;
  handling_requirements: HandlingRequirements;
  /** The daily usage limits (CAG-2.4); REST answers them on every element. */
  usage_limits?: UsageLimits;
  /** Whether the class schema is still there. */
  available: boolean;
  /** A consent revocation took the class's last consent: its sharing is suspended (CAG-2.5, #6985). */
  suspended?: boolean;
  /** The class schema's JSON Schema `$id`. */
  schema_id?: string | null;
  /** Every property the class schema declares (empty when it is no longer available). */
  properties: SchemaProperty[];
  /** Included properties the class schema no longer declares. */
  unknown_properties: string[];
}

/** An agreement's data-sharing definition, as REST answers it. */
export interface DataSharingDefinition {
  agreement_id: string;
  version: number;
  status: string;
  /** Whether the definition can be changed (the agreement is a draft). */
  editable: boolean;
  /** Whether the sharing is in force: only while the agreement is in effect (CAG-2.3, #6983). */
  enabled?: boolean;
  /** Why the sharing is not in force. */
  disabled_reason?: SharingDisabledReason | null;
  elements: DataSharingElement[];
  /** After a save: `false` when the definition sent was already the agreement's. */
  changed?: boolean;
}

/** Why an agreement's data sharing is not in force (CAG-2.3, #6983). */
export type SharingDisabledReason = 'not_in_effect' | 'expired' | 'terminated';

/**
 * The notice the Data sharing tab shows once an agreement has ended — CAG-2.3 (#6983). An expired or
 * terminated agreement's data sharing is disabled: the definition is kept for the record, and the
 * exported spec says `enabled: false`. A draft or an agreement in review shows no notice.
 *
 * @param definition - The definition as REST answers it.
 * @returns The sentence to show, or `null`.
 */
export function sharingEndedNotice(
  definition: Pick<DataSharingDefinition, 'disabled_reason'>,
): string | null {
  if (definition.disabled_reason === 'expired') {
    return 'Data sharing is disabled: the agreement has expired. The definition is kept for the record, and the exported spec says it is not in force.';
  }
  if (definition.disabled_reason === 'terminated') {
    return 'Data sharing is disabled: the agreement was terminated. The definition is kept for the record, and the exported spec says it is not in force.';
  }
  return null;
}

/** One element of a save body. */
export interface DataSharingElementBody {
  class_schema_id: string;
  included_properties: string[];
  access_level: AccessLevel;
  handling_requirements: HandlingRequirements;
  usage_limits: UsageLimits;
}

/** No handling requirement. */
export const NO_HANDLING: HandlingRequirements = Object.freeze({
  encryption_at_rest: false,
  no_export: false,
  retention_days: null,
});

/**
 * A new element for a class the picker chose: every property included, read access, no handling
 * requirement.
 *
 * @param schema - The chosen class schema.
 * @returns The element.
 */
export function elementFromSchema(schema: ShareableSchema): DataSharingElement {
  return {
    class_schema_id: schema.class_schema_id,
    project_slug: schema.project_slug,
    version_label: schema.version_label,
    class_name: schema.class_name,
    included_properties: schema.properties.map((property) => property.name),
    access_level: 'read',
    handling_requirements: { ...NO_HANDLING },
    usage_limits: { ...NO_USAGE_LIMITS },
    available: true,
    schema_id: null,
    properties: schema.properties,
    unknown_properties: [],
  };
}

/**
 * The address of an element's class, as the tab shows it (`crm · 1.2.0 · Customer`).
 *
 * @param element - The element or picker row.
 * @returns The address.
 */
export function classAddress(element: {
  project_slug: string;
  version_label: string;
  class_name: string;
}): string {
  return `${element.project_slug} · ${element.version_label} · ${element.class_name}`;
}

/**
 * The state of a class's "all properties" checkbox.
 *
 * @param element - The element.
 * @returns `true` when every declared property is included, `'indeterminate'` for some, `false` for none.
 */
export function classCheckState(element: DataSharingElement): boolean | 'indeterminate' {
  const declared = element.properties.map((property) => property.name);
  const included = declared.filter((name) => element.included_properties.includes(name));
  if (declared.length > 0 && included.length === declared.length) return true;
  return included.length > 0 ? 'indeterminate' : false;
}

/**
 * Include or leave out one property, keeping the schema's order.
 *
 * @param element - The element.
 * @param name - The property.
 * @param include - Whether it is included.
 * @returns The element with its new `included_properties`.
 */
export function toggleProperty(
  element: DataSharingElement,
  name: string,
  include: boolean,
): DataSharingElement {
  const wanted = new Set(element.included_properties);
  if (include) wanted.add(name);
  else wanted.delete(name);
  const declared = element.properties.map((property) => property.name);
  const ordered = declared.filter((property) => wanted.has(property));
  const rest = element.included_properties.filter(
    (property) => wanted.has(property) && !declared.includes(property),
  );
  return { ...element, included_properties: [...ordered, ...rest] };
}

/**
 * Include every declared property, or none.
 *
 * @param element - The element.
 * @param include - Whether to include them all.
 * @returns The element with its new `included_properties`.
 */
export function toggleAllProperties(
  element: DataSharingElement,
  include: boolean,
): DataSharingElement {
  return {
    ...element,
    included_properties: include ? element.properties.map((property) => property.name) : [],
  };
}

/** What is wrong with one element before a save. */
export interface ElementProblems {
  properties?: string;
  retention?: string;
  /** A daily usage limit that is not a whole number from 1 to {@link MAX_USAGE_LIMIT} (CAG-2.4). */
  limits?: string;
  schema?: string;
}

/**
 * Check one element the way REST will.
 *
 * @param element - The element.
 * @returns The problems; empty when it can be saved.
 */
export function checkElement(element: DataSharingElement): ElementProblems {
  const problems: ElementProblems = {};
  if (!element.available || !element.class_schema_id) {
    problems.schema =
      'This class’s project version was deleted. Remove it or pick its current version.';
  }
  if (element.included_properties.length === 0)
    problems.properties = 'Include at least one property.';
  else if (element.unknown_properties.some((name) => element.included_properties.includes(name))) {
    problems.properties = `The schema no longer has ${element.unknown_properties.join(', ')}. Leave them out.`;
  }
  const days = element.handling_requirements.retention_days;
  if (days !== null && (!Number.isInteger(days) || days < 1 || days > MAX_RETENTION_DAYS)) {
    problems.retention = `A retention limit is 1 to ${MAX_RETENTION_DAYS} days.`;
  }
  const limits = element.usage_limits ?? NO_USAGE_LIMITS;
  const badLimit = USAGE_LIMIT_FIELDS.some(({ key }) => {
    const value = limits[key];
    return value !== null && (!Number.isInteger(value) || value < 1 || value > MAX_USAGE_LIMIT);
  });
  if (badLimit) {
    problems.limits = `A daily limit is a whole number from 1 to ${MAX_USAGE_LIMIT.toLocaleString('en-US')}.`;
  }
  return problems;
}

/**
 * Whether every element can be saved.
 *
 * @param elements - The definition.
 * @returns True when none has a problem.
 */
export function canSave(elements: readonly DataSharingElement[]): boolean {
  return elements.every((element) => Object.keys(checkElement(element)).length === 0);
}

/**
 * The save body's elements, in order.
 *
 * @param elements - The definition as the tab holds it.
 * @returns What REST takes.
 */
export function toElementBodies(elements: readonly DataSharingElement[]): DataSharingElementBody[] {
  return elements.map((element) => ({
    class_schema_id: element.class_schema_id ?? '',
    included_properties: [...element.included_properties],
    access_level: element.access_level,
    handling_requirements: { ...element.handling_requirements },
    usage_limits: { ...NO_USAGE_LIMITS, ...(element.usage_limits ?? {}) },
  }));
}

/**
 * Whether two definitions say the same (the tab's unsaved-changes check).
 *
 * @param a - One definition.
 * @param b - The other.
 * @returns True when their save bodies are equal.
 */
export function sameDefinition(
  a: readonly DataSharingElement[],
  b: readonly DataSharingElement[],
): boolean {
  return JSON.stringify(toElementBodies(a)) === JSON.stringify(toElementBodies(b));
}

/**
 * The handling requirements in words (`Encrypted at rest · No export · Kept 90 days`).
 *
 * @param handling - The requirements.
 * @returns The line, or `No handling requirements`.
 */
export function handlingSummary(handling: HandlingRequirements): string {
  const parts: string[] = [];
  if (handling.encryption_at_rest) parts.push('Encrypted at rest');
  if (handling.no_export) parts.push('No export');
  if (handling.retention_days !== null)
    parts.push(`Kept ${handling.retention_days} day${handling.retention_days === 1 ? '' : 's'}`);
  return parts.length ? parts.join(' · ') : 'No handling requirements';
}

/** A group of the picker: one project version and its classes. */
export interface ShareableGroup {
  key: string;
  project_slug: string;
  project_name: string;
  version_label: string;
  published: boolean;
  schemas: ShareableSchema[];
}

/**
 * Group the picker's rows by project version, keeping REST's order.
 *
 * @param rows - The rows, ordered by project, version and class.
 * @returns One group per project version.
 */
export function groupShareable(rows: readonly ShareableSchema[]): ShareableGroup[] {
  const groups: ShareableGroup[] = [];
  for (const row of rows) {
    const key = `${row.project_slug}@${row.version_label}`;
    let group = groups[groups.length - 1];
    if (!group || group.key !== key) {
      group = {
        key,
        project_slug: row.project_slug,
        project_name: row.project_name,
        version_label: row.version_label,
        published: row.published,
        schemas: [],
      };
      groups.push(group);
    }
    group.schemas.push(row);
  }
  return groups;
}

// ---------------------------------------------------------------------------------------- BFF

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SHAREABLE_PARAMS = ['q', 'project', 'cursor', 'limit'] as const;

/**
 * Read the picker's query, keeping only what the picker sends.
 *
 * @param search - The browser's query.
 * @returns The query for REST, or why it is refused.
 */
export function pickShareableQuery(
  search: URLSearchParams,
): { ok: true; query: string } | { ok: false; error: string } {
  const extra = [...search.keys()].find(
    (key) => !(SHAREABLE_PARAMS as readonly string[]).includes(key),
  );
  if (extra) return { ok: false, error: `${extra} is not a parameter of this list.` };
  const query = new URLSearchParams();
  const q = search.get('q');
  if (q !== null && q.trim()) {
    if (q.length > 200) return { ok: false, error: 'q is at most 200 characters.' };
    query.set('q', q.trim());
  }
  const project = search.get('project');
  if (project !== null && project) {
    if (project.length > 255) return { ok: false, error: 'project is at most 255 characters.' };
    query.set('project', project);
  }
  const cursor = search.get('cursor');
  if (cursor !== null) {
    if (!cursor || cursor.length > 500) return { ok: false, error: 'cursor is empty or too long.' };
    query.set('cursor', cursor);
  }
  const limit = search.get('limit');
  if (limit !== null) {
    const value = Number(limit);
    if (!Number.isInteger(value) || value < 1 || value > 200)
      return { ok: false, error: 'limit is 1 to 200.' };
    query.set('limit', String(value));
  }
  return { ok: true, query: query.toString() };
}

/**
 * Read an element's `usage_limits` from a save body (CAG-2.4, #6984): an object of the three daily
 * limits, each a whole number from 1 to {@link MAX_USAGE_LIMIT} or `null`; missing means none.
 *
 * @param raw - The body's `usage_limits`.
 * @returns The limits, or why they are refused.
 */
export function pickUsageLimits(
  raw: unknown,
): { ok: true; limits: UsageLimits } | { ok: false; error: string } {
  if (raw === undefined || raw === null) return { ok: true, limits: { ...NO_USAGE_LIMITS } };
  if (typeof raw !== 'object' || Array.isArray(raw))
    return { ok: false, error: 'usage_limits must be an object.' };
  const doc = raw as Record<string, unknown>;
  const keys = USAGE_LIMIT_FIELDS.map(({ key }) => key as string);
  const extra = Object.keys(doc).find((key) => !keys.includes(key));
  if (extra) return { ok: false, error: `${extra} is not a usage limit.` };
  const limits: UsageLimits = { ...NO_USAGE_LIMITS };
  for (const { key } of USAGE_LIMIT_FIELDS) {
    const value = doc[key];
    if (value === undefined || value === null) continue;
    if (typeof value !== 'number' || !Number.isInteger(value) || value < 1 || value > MAX_USAGE_LIMIT)
      return { ok: false, error: `${key} is a whole number from 1 to ${MAX_USAGE_LIMIT}.` };
    limits[key] = value;
  }
  return { ok: true, limits };
}

/**
 * The daily usage limits in words (`4,000 reads · 10 exports a day`) — CAG-2.4.
 *
 * @param limits - The limits (none when left out).
 * @returns The line, or `No usage limits`.
 */
export function usageLimitsSummary(limits: UsageLimits | undefined): string {
  const value = limits ?? NO_USAGE_LIMITS;
  const parts: string[] = [];
  const word = { reads_per_day: 'reads', writes_per_day: 'writes', exports_per_day: 'exports' };
  for (const { key } of USAGE_LIMIT_FIELDS) {
    const limit = value[key];
    if (limit !== null) parts.push(`${limit.toLocaleString('en-US')} ${word[key]}`);
  }
  return parts.length ? `${parts.join(' · ')} a day` : 'No usage limits';
}

/**
 * Read a save of the tab: `{ elements, version }` — the whole definition in order and the version
 * the tab read (sent to REST as `If-Match`). The shape is checked here; what each element names is
 * REST's to check.
 *
 * @param body - The parsed request body.
 * @returns The elements and the version, or why the body is refused.
 */
export function pickDataSharingSave(
  body: unknown,
):
  | { ok: true; elements: DataSharingElementBody[]; version: number | null }
  | { ok: false; error: string } {
  if (!body || typeof body !== 'object' || Array.isArray(body))
    return { ok: false, error: 'Send a JSON object.' };
  const doc = body as Record<string, unknown>;
  const extra = Object.keys(doc).find((key) => key !== 'elements' && key !== 'version');
  if (extra) return { ok: false, error: `${extra} is not a field of a data-sharing save.` };
  if (!Array.isArray(doc.elements)) return { ok: false, error: 'elements must be a list.' };
  if (doc.elements.length > MAX_ELEMENTS)
    return { ok: false, error: `An agreement shares at most ${MAX_ELEMENTS} schema classes.` };
  const elements: DataSharingElementBody[] = [];
  for (const raw of doc.elements) {
    if (!raw || typeof raw !== 'object' || Array.isArray(raw))
      return { ok: false, error: 'Each element must be an object.' };
    const element = raw as Record<string, unknown>;
    if (typeof element.class_schema_id !== 'string' || !UUID.test(element.class_schema_id))
      return { ok: false, error: 'class_schema_id must be a class schema id.' };
    const names = element.included_properties;
    if (!Array.isArray(names) || !names.length || !names.every((name) => typeof name === 'string'))
      return { ok: false, error: 'included_properties must be a list of property names.' };
    if (!(ACCESS_LEVEL_IDS as readonly unknown[]).includes(element.access_level))
      return { ok: false, error: 'access_level is read, write or aggregate_only.' };
    const handling = element.handling_requirements;
    if (
      handling !== undefined &&
      (!handling || typeof handling !== 'object' || Array.isArray(handling))
    )
      return { ok: false, error: 'handling_requirements must be an object.' };
    const limits = pickUsageLimits(element.usage_limits);
    if (!limits.ok) return limits;
    elements.push({
      class_schema_id: element.class_schema_id,
      included_properties: names as string[],
      access_level: element.access_level as AccessLevel,
      handling_requirements: {
        ...NO_HANDLING,
        ...((handling as Partial<HandlingRequirements>) ?? {}),
      },
      usage_limits: limits.limits,
    });
  }
  let version: number | null = null;
  if (doc.version !== undefined && doc.version !== null) {
    if (typeof doc.version !== 'number' || !Number.isInteger(doc.version) || doc.version < 1)
      return { ok: false, error: 'version must be a positive whole number.' };
    version = doc.version;
  }
  return { ok: true, elements, version };
}
