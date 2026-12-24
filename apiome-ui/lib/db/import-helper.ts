import {
  PoolClient,
  getTransactionClient,
  beginTransaction,
  commitTransaction,
  rollbackTransaction,
  releaseClient,
  createProjectTx,
  mergeProjectImportOpenApiFieldsTx,
  createVersionTx,
  createPropertiesBatchTx,
  PropertyInsert,
  createClassTx,
  addPropertiesToClassBatchTx,
  ClassPropertyInsert,
  ClassInsert,
  createClassesWithPropertiesBulkTx,
  verifyImportCountsTx,
  getClassesWithPropertiesAndTagsTx,
  getLatestVersionUuidForProjectTx,
  isProjectInTenantTx,
  getProjectIdBySlugTx,
  getVersionUuidForCatalogVersionLineTx,
  listProjectLibraryPropertiesTx,
  listVersionLabelsForProjectTx,
} from './import-transaction';
import { nextFreeVersionLabel } from '../../src/app/utils/import-version-label';
import { ImportSourceKind, getImporter, NormalizedClass, NormalizedProperty } from '../importers';
import type { ArazzoResolution } from '../importers/arazzo-sources';
import {
  normalizationEvents,
  normalizeOpenApiDocument,
  type DocumentNormalizationWarning,
} from '../importers/openapi-document-normalization';
import {
  buildSchemaClassNames,
  describeUnresolvedRefs,
  findUnresolvedClassRefs,
  findUnresolvedPathRefs,
  renamePathRefs,
  type UnresolvedSchemaRef,
} from '../importers/schema-ref-names';
import { randomUUID } from 'crypto';
import { withRetry } from '../retry';
import { permanentDeleteProject } from './helper';
import { extractPaths, extractSecuritySchemes, type ParsedPath } from '../../src/app/utils/openapi-import';
import { importOpenAPIPathsAndSecurity } from './import-openapi-paths-security';
import { recordTenantRepositoryImport, upsertRepositoryImportSpec } from './repository-import-metrics';
import {
  applyRepositoryMerge,
  copyClassesTx,
  copySecuritySchemesTx,
  loadCarriedPaths,
  loadIncomingSource,
  loadParentEntities,
  loadProjectFederation,
  type Queryable,
} from './repository-merge';
import { getTenantById } from './helper';
import {
  buildFederationReport,
  federationStatusFor,
  postFederationMerge,
  type FederationMergeStatus,
} from '../federation-merge-report';
import {
  RepositoryMergeConflictError,
  describeMergePlan,
  formatMergeSource,
  planRepositoryMerge,
  type MergeSource,
  type RepositoryMergePlan,
} from '../repository-merge';
import { mergeOpenApiDocumentIntoCatalogTargets } from '../rest-spec-import-merge';
import {
  planMergeClasses,
  planMergePaths,
  type ArrayMergeStrategy,
  type ImportMergeStats,
  type ImportMergeStrategy,
} from '../import-merge';
import { dbClassToNormalized } from './db-class-normalize';
import {
  acceptStagedImportTx,
  discardStagedImport,
  listRepositorySourcesTx,
  removeImportedVersion,
  writeStagedManifestTx,
  type StagedImportManifest,
  type TouchedRepositorySource,
} from './import-staging';

export type ImportJobState = 'queued' | 'running' | 'pending-approval' | 'committing' | 'completed' | 'failed' | 'canceled' | 'rolled-back';

export type ImportLogLevel = 'info' | 'warn' | 'error';

export interface ImportEvent {
  id: string;
  ts: number;
  level: ImportLogLevel;
  code: string;
  message: string;
  context?: any;
}

export interface ProgressEvent {
  phase:
    | 'initializing'
    | 'creating-project'
    | 'creating-version'
    | 'creating-properties'
    | 'creating-classes'
    | 'linking-properties'
    | 'verifying'
    | 'finalizing';
  total: number;
  completed: number;
  currentItem?: string;
}

export interface ImportStatus {
  jobId: string;
  state: ImportJobState;
  percent: number;
  events: ImportEvent[];
  progress?: ProgressEvent;
  summary?: any;
}

export interface ImportJobInput {
  tenantId: string;
  userId: string;
  sourceKind: ImportSourceKind;
  document: any;
  /**
   * Documents supplied with the import, keyed by member path (Arazzo AZ2, #3505): an Arazzo
   * import resolves its sourceDescriptions against them. No caller passes them yet.
   */
  sourceDocuments?: Record<string, unknown>;
  /** The document's own member path inside that bundle (AZ2). */
  documentPath?: string;
  project: { name: string; slug: string; description?: string | null };
  version: { versionId: string; description?: string | null };
  /** JSON merged into apiome.projects.metadata when creating a new project (REST import: OpenAPI info.contact, etc.). */
  projectMetadata?: Record<string, unknown> | null;
  options: {
    selectedSchemas: string[];
    autoLayout?: boolean;
    createRelationships?: boolean;
    /** When true, apply naming convention to class and property names (#581) */
    applyNamingConvention?: boolean;
    /** Convention for class names (default: PascalCase) */
    classNamingConvention?: 'PascalCase' | 'camelCase' | 'snake_case' | 'kebab-case' | 'none';
    /** Convention for property names (default: camelCase) */
    propertyNamingConvention?: 'PascalCase' | 'camelCase' | 'snake_case' | 'kebab-case' | 'none';
    /** Optional map: schema key → class name (#753) */
    classNameMap?: Record<string, string>;
    /** Optional prefix applied to every class name after naming convention (#755) */
    classPrefix?: string;
    /** Optional suffix applied to every class name after naming convention (#755) */
    classSuffix?: string;
    /** Optional type mapping: external type key → internal JSON Schema (#757) */
    typeMapping?: Record<string, any>;
    /** Optional default values per type during import (#758). Key = external type key (e.g. "string", "integer"). */
    defaultValues?: Record<string, any>;
    /** Optional required field overrides per schema/property during import (#759). schema key -> { property name -> boolean }. */
    requiredOverrides?: Record<string, Record<string, boolean>>;
    /** Optional property description overrides per schema/property during import (#760). schema key -> { property name -> description }. */
    descriptionOverrides?: Record<string, Record<string, string>>;
    /** When true, auto-generate example values for properties that do not have an example (#761). */
    generateExamples?: boolean;
    dryRun?: boolean;
    /** When true, commit each class separately and skip failures (no single transaction). */
    incrementalMode?: boolean;
    /**
     * When true, if the catalog version line already exists for the project, finish successfully
     * without importing classes again (REST/CLI idempotency).
     */
    skipDuplicateVersions?: boolean;
    /**
     * What to do when the import lands in an existing project at a version label it already has
     * (#590). `create-version` imports as the next free sub-version (`1.0.0b`, `1.0.0c` …) instead;
     * omitted, the import fails on the duplicate as before.
     */
    onVersionConflict?: 'create-version';
    /**
     * How an import into an existing project combines with the project's latest version. Both keep
     * what the latest version has and the spec leaves out, and add what the spec newly defines
     * (schemas, properties, paths, operations, security schemes). Where both define something,
     * `additive` (#591) keeps the existing definition and `override` (#592) takes the spec's; see
     * `lib/import-merge.ts`.
     * Omitted, the new version holds only what the spec defines. Ignored for a first import and for
     * a registered-repository import, whose federation decides what is carried.
     */
    mergeStrategy?: ImportMergeStrategy;
    /**
     * How a merge combines an array both sides define on a property or schema (#595): `replace`
     * (default) keeps the winning side's, `append` adds the other side's items after it,
     * `deduplicate` does the same without repeats. Applies only with a `mergeStrategy`.
     */
    arrayMergeStrategy?: ArrayMergeStrategy;
  };
  /** When set, project creation is skipped and a new version is imported into this catalog project. */
  existingProjectId?: string;
  /** When set, a metric row is recorded after a successful import (repository file browser). */
  repositorySource?: {
    repositoryId: string;
    branch: string;
    path: string;
    blobSha?: string | null;
    /** Explicit importer format override used for this file, when forced (source descriptor, RAR-1.3). */
    formatOverride?: string | null;
    /** MIME type used to read the file, when known (source descriptor, RAR-1.3). */
    contentType?: string | null;
  };
}

function isDuplicateCatalogVersionLineError(message: string | undefined): boolean {
  // Matches the duplicate-version errors from createVersionTx, which now embed the version id and
  // project slug (e.g. `A version with ID "37" already exists in project "adyen-checkout-api"`) as
  // well as the legacy phrasing.
  return Boolean(message && /^A version with .+ already exists/i.test(message));
}

/**
 * The version label an import into an existing project creates (#590).
 *
 * With `onVersionConflict: 'create-version'`, a label the project already has is replaced by the
 * next free sub-version (`1.0.0` → `1.0.0b`), recorded on the job log and summary. Resolved before
 * the INSERT: a duplicate inside the import transaction would abort the whole transaction.
 *
 * @param client The import's database client.
 * @param job The running job.
 * @param input The job input.
 * @param existingProjectId The existing project the import lands in, or `null` for a new project.
 * @returns The label to create.
 */
async function resolveImportVersionLabel(
  client: PoolClient,
  job: JobState,
  input: ImportJobInput,
  existingProjectId: string | null,
): Promise<string> {
  const requested = input.version.versionId.trim();
  if (!existingProjectId || input.options.onVersionConflict !== 'create-version') return requested;
  const label = nextFreeVersionLabel(requested, await listVersionLabelsForProjectTx(client, existingProjectId));
  if (label !== requested) {
    emit(
      job,
      'info',
      'VERSION_LABEL_ADJUSTED',
      `Version "${requested}" already exists in this project; importing as sub-version "${label}".`,
      { requested, used: label }
    );
    if (job.summary) {
      job.summary.versionLabelAdjusted = { requested, used: label };
      job.summary.versionId = label;
    }
  }
  return label;
}

/** Merge OpenAPI/Swagger `document.info` into project description + projects.metadata (all import entry points). */
function enrichImportInputWithOpenApiInfo(input: ImportJobInput): ImportJobInput {
  if (input.sourceKind !== 'openapi') return input;
  const merged = mergeOpenApiDocumentIntoCatalogTargets(
    {
      project: input.project,
      version: {
        versionId: input.version.versionId,
        description: input.version.description ?? null,
      },
    },
    input.document,
    'openapi',
  );
  const combinedMeta =
    merged.projectMetadata || input.projectMetadata
      ? { ...(merged.projectMetadata ?? {}), ...(input.projectMetadata ?? {}) }
      : undefined;
  const projectMetadata =
    combinedMeta && Object.keys(combinedMeta).length > 0 ? combinedMeta : undefined;
  return {
    ...input,
    project: merged.project,
    version: merged.version,
    projectMetadata,
  };
}

interface JobState {
  input: ImportJobInput;
  state: ImportJobState;
  events: ImportEvent[];
  progress?: ProgressEvent;
  percent: number;
  result?: { projectId?: string; versionId?: string };
  canceled?: boolean;
  /**
   * True from the start of a transaction-mode import until it is accepted or rejected: while the
   * import is being written and, once staged, while it awaits approval. The review dialog shows
   * Accept and Reject on it. No database client is held while a staged import waits (DBP-1.9, #7192).
   */
  transactionPending?: boolean;
  /** The version a transaction-mode import staged (committed, hidden until accepted). */
  stagedVersionId?: string;
  /**
   * Whether the import created its project or added a version to an existing one. Set in both
   * import modes once the project is resolved; "Undo import" deletes the project only when it is
   * `true` (#7832).
   */
  projectCreated?: boolean;
  /**
   * What the import changed outside its version (the staged manifest, kept after Accept clears it
   * from the database): undoing a committed import into an existing project reverses exactly this.
   */
  undoManifest?: StagedImportManifest;
  /** The existing project whose description and metadata the spec's info is merged into on Accept. */
  projectInfoMergeTarget?: string;
  /** Project properties this import added to the library; a rejected import removes them. */
  createdPropertyIds?: string[];
  // Per-phase / per-DB-op timing accumulator (see finalizeBenchmark).
  bench?: Bench;
  /** The normalized classes, kept for a merge conflict's per-source diff (V2-REPO-8.2). */
  normalizedClasses?: NormalizedClass[];
  /** Multi-repository merge state (REPO-5.7), set for a repository-file import into a project. */
  merge?: JobRepositoryMerge;
  /** Merge state (#591, #592), set when `options.mergeStrategy` is set and it applies. */
  importMerge?: JobImportMerge;
  summary?: {
    classesCreated: number;
    propertiesCreated: number;
    pathsImported: number;
    warnings: number;
    failed: number;
    /** Multi-repository merge (REPO-5.7): classes / paths carried forward from other files. */
    repositoryMerge?: { sources: number; classesCarried: number; pathsCarried: number };
    /** Arazzo imports: sourceDescriptions and step references resolved against the bundle (AZ2, #3505). */
    arazzoResolution?: ArazzoResolution;
    totalTime?: number;
    sourceName?: string;
    projectName?: string;
    versionId?: string;
    dryRun?: boolean;
    /** True when import was run in incremental mode (skip failures, commit as we go). */
    incrementalMode?: boolean;
    /** True when import exited early because the catalog version line already existed (`skipDuplicateVersions`). */
    skippedDuplicateVersion?: boolean;
    /** Set when the requested version label was taken and a sub-version was created instead (#590). */
    versionLabelAdjusted?: { requested: string; used: string };
    /** Set when the import was merged into the project's latest version (#591 additive, #592 override). */
    importMerge?: ImportMergeStats;
    /** Per-phase / per-DB-op timing breakdown for diagnosing slow imports (see finalizeBenchmark). */
    benchmark?: {
      totalMs: number;
      spans: Array<{ name: string; ms: number; count: number; avgMs: number; pct: number }>;
    };
    classes: Array<{ name: string; status: 'success' | 'warning' | 'failed' }>;
    verification?: {
      passed: boolean;
      classesVerified: number;
      propertiesVerified: number;
      mismatches: Array<{
        type: 'missing_class' | 'missing_property' | 'property_mismatch' | 'schema_mismatch';
        className: string;
        propertyName?: string;
        expected?: any;
        actual?: any;
        message: string;
      }>;
    };
  };
}

/** What a repository-file import carries between planning and writing its merge (REPO-5.7). */
interface JobRepositoryMerge {
  incoming: MergeSource;
  plan: RepositoryMergePlan;
  parentVersionId: string | null;
  incomingClasses: string[];
  incomingPaths: string[];
  /** The parent's carried paths, parsed; imported with the incoming paths. */
  carriedPaths: ParsedPath[];
  /** The project the merge targets (V2-REPO-8.2: the merge is reported against it). */
  projectId: string | null;
}

/** What a merge strategy (#591 additive, #592 override) carries between planning and writing. */
interface JobImportMerge {
  /** The strategy that runs. */
  strategy: ImportMergeStrategy;
  /** The project's latest version, which the import merges into. */
  parentVersionId: string;
  /** The latest version's classes the import does not define; copied into the new version as stored. */
  carriedClassNames: string[];
  /** The paths to write: the latest version's (merged with the spec's) and the spec's new ones. */
  paths: ParsedPath[];
  /** Security schemes the latest version defines (an additive merge keeps them over the spec's). */
  parentSchemeNames: Set<string>;
}

const jobs = new Map<string, JobState>();

/** The log's name for each strategy. */
const MERGE_STRATEGY_NAME: Readonly<Record<ImportMergeStrategy, string>> = {
  additive: 'Additive merge',
  override: 'Override merge',
};

/**
 * The paths of the importing document, with their schema references pointing at the classes the
 * import creates: a class may be named after a `title`, the class-name map or a naming rule rather
 * than its schema key (#7836).
 *
 * @param job - The job, after its classes were normalized.
 * @returns The parsed paths; none for a document that is not OpenAPI.
 */
function importedPaths(job: JobState): ParsedPath[] {
  const { sourceKind, document } = job.input;
  if (sourceKind !== 'openapi' || !document) return [];
  return renamePathRefs(extractPaths(document), buildSchemaClassNames(job.normalizedClasses ?? []));
}

/**
 * Report schema references that name no class (#7836). A no-op when there are none.
 *
 * @param job - The job.
 * @param refs - The unresolved references.
 */
function warnUnresolvedRefs(job: JobState, refs: UnresolvedSchemaRef[]): void {
  const message = describeUnresolvedRefs(refs);
  if (message) emit(job, 'warn', 'UNRESOLVED_SCHEMA_REF', message, { refs });
}

/**
 * The names of every class the new version will have: the import's, and those a merge (#591, #592)
 * or the repository federation (REPO-5.7) carries forward.
 *
 * @param job - The job, after its merges were planned.
 * @param classes - The classes the import writes.
 * @returns The class names.
 */
function versionClassNames(job: JobState, classes: NormalizedClass[]): Set<string> {
  const federated = job.merge?.plan.carried.filter((e) => e.kind === 'class').map((e) => e.key) ?? [];
  return new Set([...classes.map((c) => c.name), ...(job.importMerge?.carriedClassNames ?? []), ...federated]);
}

/**
 * Plan a merge (#591 additive, #592 override) of the import into the project's latest version,
 * before anything is written.
 *
 * No-op unless `options.mergeStrategy` is set. Ignored, with a warning, when there is no latest
 * version (a first import) or for a registered-repository import, whose federation (REPO-5.7)
 * decides what is carried. Otherwise reads the latest version's classes, paths and security-scheme
 * names, replaces each same-named class in `norm.classes` with its merge (see `lib/import-merge.ts`),
 * and stores what to carry on `job.importMerge`.
 *
 * @param client - Query client (the import's, or a read client for a dry run).
 * @param job - The job; `job.importMerge` and `job.summary.importMerge` are set when the merge applies.
 * @param parentVersionId - The project's latest version, or null.
 * @param norm - The normalized model; its `classes` are replaced by the merged list.
 * @throws Error when the latest version's paths cannot be read — a merge never silently drops paths.
 */
async function prepareImportMerge(
  client: PoolClient,
  job: JobState,
  parentVersionId: string | null,
  norm: { classes: NormalizedClass[] },
): Promise<void> {
  const input = job.input;
  const strategy = input.options.mergeStrategy;
  if (strategy !== 'additive' && strategy !== 'override') return;
  const name = MERGE_STRATEGY_NAME[strategy];
  if (input.repositorySource?.repositoryId?.trim()) {
    emit(
      job,
      'warn',
      'IMPORT_MERGE_IGNORED',
      `${name} does not apply to a repository file import: the repository federation decides what is carried forward.`,
    );
    return;
  }
  if (!parentVersionId) {
    emit(job, 'warn', 'IMPORT_MERGE_IGNORED', `${name} needs an existing version to merge into; importing as a new project.`);
    return;
  }

  const parentClasses = (JSON.parse(await getClassesWithPropertiesAndTagsTx(client, parentVersionId)) as unknown[]).map(
    dbClassToNormalized,
  );
  const arrays: ArrayMergeStrategy = input.options.arrayMergeStrategy ?? 'replace';
  const classPlan = planMergeClasses(parentClasses, norm.classes, strategy, arrays);
  norm.classes = classPlan.classes;
  job.normalizedClasses = classPlan.classes;

  const incomingPaths = importedPaths(job);
  const parentPathnames = (
    await client.query('SELECT pathname FROM apiome.version_path WHERE version_id = $1', [parentVersionId])
  ).rows.map((r: { pathname: string }) => String(r.pathname));
  const parentPaths = await loadCarriedPaths(parentVersionId, parentPathnames, client);
  const pathPlan = planMergePaths(parentPaths, incomingPaths, strategy);
  const parentSchemeNames = new Set<string>(
    (
      await client.query('SELECT scheme_name FROM apiome.version_security_scheme WHERE version_id = $1', [
        parentVersionId,
      ])
    ).rows.map((r: { scheme_name: string }) => String(r.scheme_name)),
  );

  job.importMerge = {
    strategy,
    parentVersionId,
    carriedClassNames: classPlan.carriedClassNames,
    paths: pathPlan.paths,
    parentSchemeNames,
  };
  const stats: ImportMergeStats = {
    strategy,
    schemasMerged: classPlan.schemasMerged,
    propertiesAdded: classPlan.propertiesAdded,
    propertiesUpdated: classPlan.propertiesUpdated,
    schemasCarried: classPlan.carriedClassNames.length,
    pathsCarried: pathPlan.pathsCarried,
    operationsAdded: pathPlan.operationsAdded,
    operationsUpdated: pathPlan.operationsUpdated,
    arrayStrategy: arrays,
    arraysCombined: classPlan.arraysCombined,
  };
  if (job.summary) job.summary.importMerge = stats;
  emit(
    job,
    'info',
    'IMPORT_MERGE',
    `${name}: ${stats.schemasMerged} schema(s) merged (${stats.propertiesAdded} property(ies) added, ` +
      `${stats.propertiesUpdated} updated), ${stats.schemasCarried} schema(s) and ${stats.pathsCarried} path(s) ` +
      `kept from the latest version, ${stats.operationsAdded} operation(s) added and ${stats.operationsUpdated} ` +
      `updated on existing paths; arrays: ${arrays} (${stats.arraysCombined} combined).`,
    { ...stats },
  );
}

/**
 * Copy what a merge (#591, #592) carries into the new version: the latest version's classes the
 * import does not define, and its security schemes. Runs in the caller's transaction; a no-op
 * without a merge.
 *
 * @param client - The import's transaction client.
 * @param job - The job, with `job.importMerge` from {@link prepareImportMerge}.
 * @param versionId - The new version.
 */
async function applyImportMergeForJob(client: PoolClient, job: JobState, versionId: string): Promise<void> {
  const merge = job.importMerge;
  if (!merge) return;
  const queryable = client as unknown as Queryable;
  const copied = await copyClassesTx(queryable, merge.parentVersionId, versionId, merge.carriedClassNames);
  await copySecuritySchemesTx(queryable, merge.parentVersionId, versionId);
  emit(job, 'info', 'IMPORT_MERGE_CARRIED', `Kept ${copied} schema(s) from the latest version.`, { classesCarried: copied });
}

/**
 * Who started an import job, for the action layer's ownership check (`lib/db/import-actions.ts`).
 *
 * @param jobId The job id.
 * @returns The starting user and workspace, or `null` for an unknown job.
 */
export function getImportJobOwner(jobId: string): { userId: string; tenantId: string } | null {
  const job = jobs.get(jobId);
  return job ? { userId: job.input.userId, tenantId: job.input.tenantId } : null;
}

/**
 * Plan the multi-repository merge of a repository-file import (REPO-5.7) before anything is written.
 *
 * No-op for an import that is not from a registered repository file. Otherwise reads the parent
 * version's classes and paths with their provenance, plans the merge, and stores the plan on the
 * job. A class or path another contributing file already defines fails the import here — in a
 * dry run as much as in a real one — with a message naming both files.
 *
 * @param q - Query target (the import's client, or a read client for a dry run).
 * @param job - The job; `job.merge` is set when the import is repository-sourced.
 * @param projectId - The target project, or null when the import creates it.
 * @param parentVersionId - The version the new one follows, or null.
 * @param classNames - Class names the importing file produces.
 * @throws RepositoryMergeConflictError when two files define the same class or path.
 */
async function prepareRepositoryMerge(
  q: Queryable,
  job: JobState,
  projectId: string | null,
  parentVersionId: string | null,
  classNames: string[],
): Promise<void> {
  const input = job.input;
  const src = input.repositorySource;
  if (!src?.repositoryId?.trim()) return;
  const incoming = await loadIncomingSource(q, input.tenantId, projectId, {
    repositoryId: src.repositoryId.trim(),
    branch: src.branch,
    path: src.path,
    blobSha: src.blobSha ?? null,
  });
  if (!incoming) return;

  const incomingPaths =
    input.sourceKind === 'openapi' && input.document ? extractPaths(input.document).map((p) => p.path) : [];
  const parentEntities =
    projectId && parentVersionId ? await loadParentEntities(q, input.tenantId, projectId, parentVersionId) : [];
  const federation = await loadProjectFederation(q, projectId, input.tenantId);
  const plan = planRepositoryMerge({ incoming, incomingClasses: classNames, incomingPaths, parentEntities, federation });

  if (plan.conflicts.length > 0) {
    const error = new RepositoryMergeConflictError(plan.conflicts, input.project.name);
    emit(job, 'error', 'REPOSITORY_MERGE_CONFLICT', error.message, {
      conflicts: plan.conflicts.map((c) => ({
        kind: c.kind,
        key: c.key,
        existing: formatMergeSource(c.existing),
        incoming: formatMergeSource(c.incoming),
      })),
    });
    // V2-REPO-8.2: a real import's conflict is recorded in the project's merge history (a dry run's is not).
    if (projectId && input.options?.dryRun !== true) {
      await reportFederationMerge(job, 'conflicted', { plan, incoming, projectId, parentVersionId, pathsCarried: 0 });
    }
    throw error;
  }

  if (plan.dropped.length > 0) {
    const classes = plan.dropped.filter((e) => e.kind === 'class').length;
    const paths = plan.dropped.length - classes;
    emit(
      job,
      'warn',
      'REPOSITORY_FEDERATION_OFF',
      `Federation is off for this project: ${formatMergeSource(incoming)} replaces its surface, so ` +
        `${classes} class(es) and ${paths} path(s) from other files are not carried forward.`,
    );
  }

  let carriedPaths: ParsedPath[] = [];
  if (plan.mode === 'multi-source' && parentVersionId) {
    emit(job, 'info', 'REPOSITORY_MERGE', describeMergePlan(plan), {
      sources: plan.sources.map(formatMergeSource),
    });
    for (const entity of plan.superseded) {
      emit(
        job,
        'warn',
        'REPOSITORY_MERGE_SUPERSEDED',
        `${entity.kind} "${entity.key}" was not defined by a repository; ${formatMergeSource(incoming)} now defines it and replaces it.`,
      );
    }
    carriedPaths = await loadCarriedPaths(
      parentVersionId,
      plan.carried.filter((e) => e.kind === 'path').map((e) => e.key),
      q,
    );
  }

  job.merge = { incoming, plan, parentVersionId, incomingClasses: classNames, incomingPaths, carriedPaths, projectId };
  if (job.summary && plan.mode === 'multi-source') {
    job.summary.repositoryMerge = {
      sources: plan.sources.length,
      classesCarried: plan.carried.filter((e) => e.kind === 'class').length,
      pathsCarried: carriedPaths.length,
    };
  }
}

/**
 * The importing file's own definition of a class or path, for a conflict's per-source diff
 * (V2-REPO-8.2): the path item or the `components.schemas` entry of the imported document, or the
 * normalized class when the document has no such schema.
 *
 * @param job - The import job.
 * @param kind - `class` or `path`.
 * @param key - The class name or pathname.
 * @returns The definition, or null when the import does not hold one.
 */
function incomingDefinition(job: JobState, kind: 'class' | 'path', key: string): unknown {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any -- an imported document is untyped JSON
  const document = job.input.document as any;
  if (kind === 'path') return document?.paths?.[key] ?? null;
  const cls = job.normalizedClasses?.find((c) => c.name === key);
  const schemaKey = cls?.originalSchemaKey ?? key;
  const schema = cls?.schema ?? document?.components?.schemas?.[schemaKey] ?? document?.definitions?.[schemaKey];
  if (schema) return schema;
  return cls ? { description: cls.description ?? null, properties: cls.properties ?? [] } : null;
}

/**
 * Record what federation did to this import in the project's merge history (V2-REPO-8.2, #2806).
 *
 * apiome-rest writes the history row and its audit row together. Best-effort: a report that cannot
 * be delivered is a warning in the import log, never a failed import.
 *
 * @param job - The import job.
 * @param status - What happened.
 * @param merge - The plan, the importing file, the project, the versions and the carried paths.
 */
async function reportFederationMerge(
  job: JobState,
  status: FederationMergeStatus,
  merge: {
    plan: RepositoryMergePlan;
    incoming: MergeSource;
    projectId: string;
    parentVersionId: string | null;
    versionId?: string | null;
    pathsCarried: number;
  },
): Promise<void> {
  const report = buildFederationReport({
    status,
    plan: merge.plan,
    incoming: merge.incoming,
    versionId: merge.versionId,
    parentVersionId: merge.parentVersionId,
    pathsCarried: merge.pathsCarried,
    incomingDefinition: (kind, key) => incomingDefinition(job, kind, key),
  });
  let problem: string | null;
  try {
    const tenant = await getTenantById(job.input.tenantId);
    problem = tenant?.slug
      ? await postFederationMerge(
          { userId: job.input.userId, tenantId: job.input.tenantId, tenantSlug: tenant.slug },
          merge.projectId,
          report,
        )
      : 'the tenant has no slug';
  } catch (error) {
    problem = error instanceof Error ? error.message : 'unknown error';
  }
  if (problem) {
    emit(
      job,
      'warn',
      'REPOSITORY_FEDERATION_HISTORY_FAILED',
      `The ${status} merge could not be added to the project's merge history (${problem}).`,
    );
  } else {
    emit(job, 'info', 'REPOSITORY_FEDERATION_RECORDED', `Recorded this ${status} merge in the project's merge history.`);
  }
}

/**
 * After the import committed, record a multi-file merge or a federation-off replacement
 * (V2-REPO-8.2). A no-op for an import federation did nothing to.
 *
 * @param job - The committed import job.
 */
async function reportCommittedFederationMerge(job: JobState): Promise<void> {
  const merge = job.merge;
  const versionId = job.result?.versionId as string | undefined;
  if (!merge?.projectId || !versionId) return;
  const status = federationStatusFor(merge.plan, { committed: true });
  if (!status) return;
  await reportFederationMerge(job, status, {
    plan: merge.plan,
    incoming: merge.incoming,
    projectId: merge.projectId,
    parentVersionId: merge.parentVersionId,
    versionId,
    pathsCarried: merge.carriedPaths.length,
  });
}

/**
 * Write the planned merge into the version the import created (REPO-5.7): the contributing-file
 * rows, the carried classes, and the provenance of every class and path. Runs in the import's
 * transaction; a no-op when the job has no merge plan.
 *
 * @param client - The import's transaction client.
 * @param job - The job, with `job.merge` from {@link prepareRepositoryMerge}.
 * @param projectId - The target project.
 * @param versionId - The new version.
 */
async function applyRepositoryMergeForJob(
  client: PoolClient,
  job: JobState,
  projectId: string,
  versionId: string,
): Promise<void> {
  const merge = job.merge;
  if (!merge) return;
  // Only classes that were actually written are attributed (a failed class has no row to describe).
  const written = new Set(
    (job.summary?.classes ?? []).filter((c) => c.status !== 'failed').map((c) => c.name),
  );
  const result = await applyRepositoryMerge(client as unknown as Queryable, {
    tenantId: job.input.tenantId,
    projectId,
    userId: job.input.userId,
    versionId,
    parentVersionId: merge.parentVersionId,
    incoming: merge.incoming,
    plan: merge.plan,
    incomingClasses: merge.incomingClasses.filter((name) => written.has(name)),
    incomingPaths: merge.incomingPaths,
  });
  emit(
    job,
    'info',
    'REPOSITORY_SOURCES_RECORDED',
    `Recorded ${formatMergeSource(merge.incoming)} as a source of this project (${result.provenanceRows} provenance row(s)).`,
    { sourceId: result.sourceId, classesCarried: result.classesCarried },
  );
}

/**
 * Import a job's paths and security schemes into its version: the importing document's (OpenAPI
 * only) plus any paths carried forward by a multi-repository merge (REPO-5.7).
 *
 * @param job - The job.
 * @param versionId - The version to write into.
 * @param client - The job's client, outside a transaction: the paths are written on it, so an
 *   import uses one client from start to finish (DBP-1.9, #7192).
 */
async function importJobPaths(job: JobState, versionId: string, client: PoolClient): Promise<void> {
  const input = job.input;
  const isOpenApi = input.sourceKind === 'openapi' && Boolean(input.document);
  const incoming = importedPaths(job);
  const merge = job.importMerge;
  // Additive merge (#591): the latest version's security schemes were copied and are kept. An
  // override merge (#592) writes the spec's, which replace the copied same-named ones.
  const securitySchemes = (isOpenApi ? extractSecuritySchemes(input.document) : []).filter(
    (scheme) => merge?.strategy !== 'additive' || !merge.parentSchemeNames.has(scheme.scheme_name),
  );
  const carried = job.merge?.carriedPaths ?? [];
  // A merge (#591, #592): the merged list already holds the spec's paths and the kept ones.
  const paths = merge ? merge.paths : [...incoming, ...carried];
  if (paths.length === 0 && securitySchemes.length === 0) return;
  const carriedNote = carried.length > 0 ? ` (${carried.length} carried forward from other repository files)` : '';
  emit(
    job,
    'info',
    'IMPORTING_PATHS',
    `Importing ${paths.length} path(s)${carriedNote} and ${securitySchemes.length} security scheme(s)...`,
  );
  const pathResult = await importOpenAPIPathsAndSecurity(versionId, paths, securitySchemes, client);
  if (pathResult.success) {
    if (job.summary) job.summary.pathsImported = incoming.length;
    warnUnresolvedRefs(job, pathResult.unresolvedRefs ?? []);
    emit(job, 'info', 'PATHS_IMPORTED', 'Paths and security schemes imported.');
  } else {
    emit(job, 'warn', 'PATHS_IMPORT_WARN', `Paths/security import had issues: ${pathResult.error}`);
  }
}

async function recordRepositoryImportMetricIfApplicable(job: JobState): Promise<void> {
  const src = job.input.repositorySource;
  if (!src?.repositoryId?.trim()) return;
  const projectId = job.result?.projectId;
  const versionUuid = job.result?.versionId;
  if (!projectId || !versionUuid) return;
  const repositorySource = {
    repositoryId: src.repositoryId.trim(),
    branch: src.branch,
    path: src.path,
    blobSha: src.blobSha ?? null,
  };
  try {
    await recordTenantRepositoryImport({
      tenantId: job.input.tenantId,
      repositorySource,
      projectId,
      versionUuid,
      importedByUserId: job.input.userId,
    });
  } catch (err) {
    console.error('[import-helper] recordTenantRepositoryImport failed:', err);
  }
  // Persist the exact import spec alongside the audit row (RAR-1.2) so a future
  // auto-refresh replays the user's original options instead of importer
  // defaults. Keyed on (repository_id, branch, path): re-importing the same file
  // updates the row rather than duplicating it. Best-effort, like the audit row —
  // a capture failure must not fail an otherwise-successful import.
  try {
    await upsertRepositoryImportSpec({
      tenantId: job.input.tenantId,
      repositorySource,
      projectId,
      sourceKind: job.input.sourceKind,
      options: job.input.options as unknown as Record<string, unknown>,
      formatOverride: src.formatOverride ?? null,
      contentType: src.contentType ?? null,
      createdByUserId: job.input.userId,
    });
  } catch (err) {
    console.error('[import-helper] upsertRepositoryImportSpec failed:', err);
  }
}

const rndId = () => Math.random().toString(36).slice(2);
const now = () => Date.now();

function emit(job: JobState, level: ImportLogLevel, code: string, message: string, context?: any) {
  job.events.push({ id: rndId(), ts: now(), level, code, message, context });
  // Track warnings in summary
  if (level === 'warn' && job.summary) {
    job.summary.warnings++;
  }
}

function setProgress(job: JobState, phase: ProgressEvent['phase'], total: number, completed: number, currentItem?: string) {
  job.progress = { phase, total, completed, currentItem };
  job.percent = total > 0 ? Math.floor((completed / total) * 100) : 0;
}

// ---------------------------------------------------------------------------
// Import benchmarking (#perf): accumulate wall-clock time + call counts per named
// span so a slow import can be attributed to a phase (parse vs DB writes) and to
// the specific DB op (e.g. addPropertyToClass) driving the cost. Spans are summed
// across the whole job; `db:*` spans count round-trips and surface N+1 patterns.
// ---------------------------------------------------------------------------

interface BenchMark {
  ms: number;
  count: number;
}

type Bench = Record<string, BenchMark>;

/** Add an elapsed measurement to a named span (creating it on first use). */
function benchAdd(bench: Bench | undefined, name: string, ms: number): void {
  if (!bench) return;
  const m = bench[name] || (bench[name] = { ms: 0, count: 0 });
  m.ms += ms;
  m.count += 1;
}

/** Time an async operation into a named span and return its result. */
async function benchTime<T>(bench: Bench | undefined, name: string, fn: () => Promise<T>): Promise<T> {
  const t = Date.now();
  try {
    return await fn();
  } finally {
    benchAdd(bench, name, Date.now() - t);
  }
}

/** Record a completed phase: accumulate its time AND emit a streaming PHASE_TIMING event so
 * the phase timing is visible (e.g. in apiome-rest logs) while the import is still running,
 * not only in the final BENCHMARK summary. */
function recordPhase(job: JobState, name: string, ms: number): void {
  benchAdd(job.bench, name, ms);
  emit(job, 'info', 'PHASE_TIMING', `Phase ${name} completed in ${ms}ms`, { phase: name, ms });
}

/** Time an async phase, accumulate it, and emit a streaming PHASE_TIMING event when it finishes. */
async function benchPhase<T>(job: JobState, name: string, fn: () => Promise<T>): Promise<T> {
  const t = Date.now();
  try {
    return await fn();
  } finally {
    recordPhase(job, name, Date.now() - t);
  }
}

/** Build the benchmark report (spans sorted slowest-first, with % of total job time). */
function buildBenchmarkReport(bench: Bench, totalMs: number): {
  totalMs: number;
  spans: Array<{ name: string; ms: number; count: number; avgMs: number; pct: number }>;
} {
  const spans = Object.entries(bench)
    .map(([name, m]) => ({
      name,
      ms: m.ms,
      count: m.count,
      avgMs: m.count > 0 ? Math.round((m.ms / m.count) * 100) / 100 : 0,
      pct: totalMs > 0 ? Math.round((m.ms / totalMs) * 1000) / 10 : 0,
    }))
    .sort((a, b) => b.ms - a.ms);
  return { totalMs, spans };
}

/** Attach the benchmark to the job summary and emit it as a single log event. Runs on every
 * terminal path (success, skip, failure) so timings are always available for diagnosis. */
function finalizeBenchmark(job: JobState, startTime: number): void {
  if (!job.bench) return;
  const totalMs = Date.now() - startTime;
  const report = buildBenchmarkReport(job.bench, totalMs);
  if (job.summary) job.summary.benchmark = report;
  const top = report.spans
    .slice(0, 12)
    .map((s) => `${s.name}=${s.ms}ms (${s.count}x, avg ${s.avgMs}ms, ${s.pct}%)`)
    .join(', ');
  emit(
    job,
    'info',
    'BENCHMARK',
    `Import timing — total ${totalMs}ms. Slowest spans: ${top || '(none recorded)'}`,
    { totalMs, spans: report.spans },
  );
  // Also log to stderr so it lands in the REST worker / server logs. NOTE: stdout is
  // reserved for the worker's NDJSON status protocol — only ever use console.error here.
  console.error(`[import-benchmark] total=${totalMs}ms ${top}`);
}

/**
 * The existing project an import explicitly targets, checked against the importing workspace
 * (RCU-29, #7833).
 *
 * @param client Query target (a transaction or read client).
 * @param input The job input.
 * @returns The trimmed `existingProjectId`, or `null` when the input names none.
 * @throws Error "Project not found" when the id is not a live project of `input.tenantId`.
 */
async function resolveExistingProjectIdTx(client: PoolClient, input: ImportJobInput): Promise<string | null> {
  const id = input.existingProjectId?.trim();
  if (!id) return null;
  if (!(await isProjectInTenantTx(client, id, input.tenantId))) throw new Error('Project not found');
  return id;
}

/** REST/CLI imports into an existing project skip createProjectTx — persist enriched OpenAPI info here. */
async function mergeOpenApiIntoExistingProjectIfNeeded(
  client: PoolClient,
  job: JobState,
  input: ImportJobInput,
  existingProjectId: string | undefined,
): Promise<void> {
  const existing = existingProjectId?.trim();
  if (!existing || input.sourceKind !== 'openapi') return;

  const patch = input.projectMetadata;
  const patchKeys = patch ? Object.keys(patch) : [];
  const specDesc = (input.project.description ?? '').trim();
  if (patchKeys.length === 0 && specDesc === '') return;

  // Multi-repository merge (REPO-5.7): only the highest-precedence file sets the project's info;
  // any other contributing file fills in what is missing.
  const merge = job.merge;
  const metadataFillOnly = Boolean(
    merge && merge.plan.mode === 'multi-source' && merge.plan.sources[0] !== merge.incoming,
  );
  const resRaw = await withRetry(
    () =>
      mergeProjectImportOpenApiFieldsTx(client, existing, input.tenantId, {
        descriptionFromSpec: specDesc || null,
        metadataPatch: patch ?? undefined,
        metadataFillOnly,
      }),
    { maxAttempts: 3, initialDelayMs: 500, label: 'mergeProjectImportOpenApiFields' },
  );
  const res = JSON.parse(resRaw) as { success: boolean; error?: string };
  if (!res.success) {
    throw new Error(res.error || 'Failed to merge OpenAPI info into existing project');
  }
  emit(job, 'info', 'PROJECT_CATALOG_MERGED', 'Merged OpenAPI info.description and info metadata into existing API Library project.', {
    projectId: existing,
  });
}

// Stable JSON stringify that sorts object keys to ensure consistent signatures
function stableStringify(obj: any): string {
  if (obj === null || obj === undefined) return JSON.stringify(obj);
  if (typeof obj !== 'object') return JSON.stringify(obj);
  if (Array.isArray(obj)) {
    return '[' + obj.map(item => stableStringify(item)).join(',') + ']';
  }
  const sortedKeys = Object.keys(obj).sort();
  const pairs = sortedKeys.map(key => JSON.stringify(key) + ':' + stableStringify(obj[key]));
  return '{' + pairs.join(',') + '}';
}

type NormalizedModel = { classes: NormalizedClass[] };

async function buildPropertyIdMapForImport(
  client: PoolClient,
  projectId: string,
  norm: NormalizedModel,
  job: JobState,
  reuseLibraryFromProject: boolean
): Promise<Map<string, string>> {
  const propertyMap = new Map<string, { data: any; description?: string; names: Set<string> }>();

  const collectProperties = (props: any[]) => {
    for (const p of props || []) {
      const isReference = p.data.$ref || (p.data.type === 'array' && p.data.items?.$ref);
      if (!isReference) {
        const sig = stableStringify(p.data);
        if (!propertyMap.has(sig)) {
          propertyMap.set(sig, { data: p.data, description: p.description, names: new Set<string>() });
        }
        propertyMap.get(sig)!.names.add(p.name);
      }
      if (p.children) collectProperties(p.children);
    }
  };

  for (const cls of norm.classes) {
    collectProperties(cls.properties || []);
  }

  const propertyIdMap = new Map<string, string>();
  const usedNames = new Set<string>();
  const sigToLibraryId = new Map<string, string>();

  if (reuseLibraryFromProject) {
    const rows = await benchTime(job.bench, 'db:listLibraryProperties', () =>
      listProjectLibraryPropertiesTx(client, projectId)
    );
    for (const row of rows) {
      // A soft-deleted property still holds its name (the unique constraint covers it), but it
      // is not a definition to reuse.
      usedNames.add(row.name);
      if (row.deleted) continue;
      const sig = stableStringify(row.data);
      if (!sigToLibraryId.has(sig)) sigToLibraryId.set(sig, row.id);
    }
    emit(job, 'info', 'LIBRARY_REUSE', `Loaded ${rows.length} property library row(s) for cross-revision reuse`, {
      projectId,
    });
  }

  emit(
    job,
    'info',
    'CREATING_PROPERTIES',
    `Ensuring ${propertyMap.size} unique property shape(s) in project library` +
      (reuseLibraryFromProject ? ` (${sigToLibraryId.size} existing shape(s) indexed)` : '')
  );

  // #perf: resolve reuses inline, then create every brand-new shape in a single batched
  // INSERT instead of one round-trip per shape. UUIDs are assigned here so the new ids
  // populate propertyIdMap directly (no RETURNING round-trip needed). A per-shape unique
  // name is derived up front so the batch can't self-collide.
  const toCreate: Array<{ sig: string; row: PropertyInsert }> = [];
  for (const [sig, payload] of propertyMap.entries()) {
    if (job.canceled) throw new Error('Import canceled');

    const reusedId = sigToLibraryId.get(sig);
    if (reusedId) {
      propertyIdMap.set(sig, reusedId);
      continue;
    }

    const baseName = Array.from(payload.names)[0];
    let propName = baseName;
    let suffix = 1;
    while (usedNames.has(propName)) {
      propName = `${baseName}_${suffix}`;
      suffix++;
    }
    usedNames.add(propName);

    const id = randomUUID();
    toCreate.push({
      sig,
      row: { id, projectId, name: propName, description: payload.description || null, data: payload.data },
    });
    // Optimistically register the id; failures (rare) are unwound after the batch.
    propertyIdMap.set(sig, id);
    sigToLibraryId.set(sig, id);
    if (job.summary) job.summary.propertiesCreated++;
  }

  if (toCreate.length > 0) {
    const batchRes = JSON.parse(
      await benchTime(job.bench, 'db:createPropertiesBatch', () =>
        createPropertiesBatchTx(client, toCreate.map((t) => t.row))
      )
    );
    if (!batchRes.success) {
      throw new Error(batchRes.error || 'Failed to create project library properties');
    }
    // Unwind any rows the per-row fallback couldn't insert so class linking won't point at
    // a non-existent library id.
    const failedNames = new Set<string>((batchRes.failed || []).map((f: { name: string }) => f.name));
    if (failedNames.size > 0) {
      for (const { sig, row } of toCreate) {
        if (!failedNames.has(row.name)) continue;
        const err = (batchRes.failed as Array<{ name: string; error: string }>).find((f) => f.name === row.name);
        emit(job, 'warn', 'PROPERTY_CREATE_WARN', `Could not create property "${row.name}": ${err?.error || 'insert failed'}`);
        propertyIdMap.delete(sig);
        sigToLibraryId.delete(sig);
        if (job.summary) job.summary.propertiesCreated--;
      }
    }
    job.createdPropertyIds = toCreate.filter((t) => !failedNames.has(t.row.name)).map((t) => t.row.id);
  }

  emit(job, 'info', 'PROPERTIES_READY', `Resolved ${propertyIdMap.size} property library id(s) for class linking`);
  return propertyIdMap;
}

// Normalize property data for comparison - removes volatile fields and normalizes structure
function normalizePropertyData(data: any): any {
  if (!data || typeof data !== 'object') return data;

  const normalized: any = {};
  const keysToSkip = ['description']; // Description is stored separately

  for (const key of Object.keys(data).sort()) {
    if (keysToSkip.includes(key)) continue;
    const value = data[key];
    if (value === null || value === undefined) continue;
    if (typeof value === 'object') {
      normalized[key] = normalizePropertyData(value);
    } else {
      normalized[key] = value;
    }
  }

  return normalized;
}

// Compare two property data objects for equivalence
function comparePropertyData(expected: any, actual: any): { match: boolean; diff?: string } {
  const expectedNorm = normalizePropertyData(expected);
  const actualNorm = normalizePropertyData(actual);

  const expectedStr = stableStringify(expectedNorm);
  const actualStr = stableStringify(actualNorm);

  if (expectedStr === actualStr) {
    return { match: true };
  }

  return {
    match: false,
    diff: `Expected: ${expectedStr.substring(0, 200)}... Actual: ${actualStr.substring(0, 200)}...`
  };
}

// Build a property tree from flat database properties
function buildPropertyTree(properties: any[]): Map<string, any> {
  const byId = new Map<string, any>();
  const roots = new Map<string, any>();

  // First pass: index by id
  for (const p of properties) {
    byId.set(p.id, { ...p, children: [] });
  }

  // Second pass: build tree
  for (const p of properties) {
    const node = byId.get(p.id)!;
    if (p.parent_id && byId.has(p.parent_id)) {
      byId.get(p.parent_id)!.children.push(node);
    } else {
      roots.set(p.name, node);
    }
  }

  return roots;
}

// Verify a single class against its expected normalized form
function verifyClass(
  expectedClass: NormalizedClass,
  dbClass: any,
  mismatches: Array<any>
): { propertiesVerified: number } {
  let propertiesVerified = 0;

  // Build property tree from database
  const dbPropertyTree = buildPropertyTree(dbClass.properties || []);

  // Verify each expected property exists in database
  const verifyProperties = (expectedProps: NormalizedProperty[], dbProps: Map<string, any>, path: string = '') => {
    for (const expectedProp of expectedProps) {
      const fullPath = path ? `${path}.${expectedProp.name}` : expectedProp.name;
      const dbProp = dbProps.get(expectedProp.name);

      if (!dbProp) {
        // Check if this property might have been skipped (no library entry)
        // This is a warning case, not a failure
        mismatches.push({
          type: 'missing_property',
          className: expectedClass.name,
          propertyName: fullPath,
          expected: expectedProp.data,
          message: `Property "${fullPath}" not found in database for class "${expectedClass.name}"`
        });
        continue;
      }

      propertiesVerified++;

      // Compare property data
      const comparison = comparePropertyData(expectedProp.data, dbProp.data);
      if (!comparison.match) {
        mismatches.push({
          type: 'property_mismatch',
          className: expectedClass.name,
          propertyName: fullPath,
          expected: expectedProp.data,
          actual: dbProp.data,
          message: `Property data mismatch for "${fullPath}" in class "${expectedClass.name}": ${comparison.diff}`
        });
      }

      // Recursively verify children
      if (expectedProp.children && expectedProp.children.length > 0) {
        const childMap = new Map<string, any>();
        for (const child of dbProp.children || []) {
          childMap.set(child.name, child);
        }
        verifyProperties(expectedProp.children, childMap, fullPath);
      }
    }
  };

  verifyProperties(expectedClass.properties || [], dbPropertyTree);

  return { propertiesVerified };
}

/** How many properties a class has, at every depth. */
function countProperties(props: NormalizedProperty[] | undefined): number {
  let n = 0;
  for (const p of props || []) n += 1 + countProperties(p.children);
  return n;
}

/**
 * Verify an import in the database (DBP-1.9, #7192): one statement compares each imported class's
 * property count and discriminator with what the version holds and returns only the differences.
 *
 * @param client The import's client.
 * @param versionId The version just written.
 * @param normalizedClasses The classes the import wrote.
 * @param job The job (for the log).
 * @returns The verification result when nothing differs; `null` when something does, or the
 *   comparison could not run — the caller then reads the rows back to explain it.
 */
async function verifyImportByCounts(
  client: PoolClient,
  versionId: string,
  normalizedClasses: NormalizedClass[],
  job: JobState,
): Promise<{ passed: true; classesVerified: number; propertiesVerified: number; mismatches: Array<any> } | null> {
  let differences: { mismatched: string[]; extra: string[] };
  const expected = normalizedClasses.map((cls) => ({
    name: cls.name,
    properties: countProperties(cls.properties),
    discriminator: Boolean(cls.schema?.discriminator),
  }));
  try {
    differences = await verifyImportCountsTx(client, versionId, expected);
  } catch {
    return null;
  }
  if (differences.mismatched.length > 0) return null;
  // A merge (#591, #592): classes kept from the latest version are expected extras.
  const carriedNames = new Set(job.importMerge?.carriedClassNames ?? []);
  for (const name of differences.extra) {
    if (!carriedNames.has(name)) {
      emit(job, 'warn', 'VERIFY_EXTRA_CLASS', `Database contains class "${name}" that was not in import`);
    }
  }
  const propertiesVerified = expected.reduce((sum, cls) => sum + cls.properties, 0);
  emit(job, 'info', 'VERIFY_PASS', `Verification passed: ${expected.length} classes, ${propertiesVerified} properties verified`);
  return { passed: true, classesVerified: expected.length, propertiesVerified, mismatches: [] };
}

// Main verification function - verifies imported data matches the original schema.
// The database compares counts first; the rows are read back only to explain a difference.
async function verifyImport(
  client: PoolClient,
  versionId: string,
  normalizedClasses: NormalizedClass[],
  job: JobState
): Promise<{
  passed: boolean;
  classesVerified: number;
  propertiesVerified: number;
  mismatches: Array<any>;
}> {
  const mismatches: Array<any> = [];
  let classesVerified = 0;
  let totalPropertiesVerified = 0;

  emit(job, 'info', 'VERIFY_START', `Starting import verification for ${normalizedClasses.length} classes`);

  const counted = await verifyImportByCounts(client, versionId, normalizedClasses, job);
  if (counted) return counted;

  // Fetch all classes with properties from database using transaction client
  const dbClassesJson = await getClassesWithPropertiesAndTagsTx(client, versionId);
  const dbClasses = JSON.parse(dbClassesJson);

  // Build a map of database classes by name
  const dbClassMap = new Map<string, any>();
  for (const dbClass of dbClasses) {
    dbClassMap.set(dbClass.name, dbClass);
  }

  // Verify each expected class
  for (const expectedClass of normalizedClasses) {
    const dbClass = dbClassMap.get(expectedClass.name);

    if (!dbClass) {
      mismatches.push({
        type: 'missing_class',
        className: expectedClass.name,
        message: `Class "${expectedClass.name}" not found in database after import`
      });
      continue;
    }

    classesVerified++;

    // Verify class schema matches (basic check on discriminator and type)
    if (expectedClass.schema) {
      const expectedHasDiscriminator = !!expectedClass.schema.discriminator;
      const dbSchema = dbClass.schema || {};
      const dbHasDiscriminator = !!dbSchema.discriminator;

      if (expectedHasDiscriminator !== dbHasDiscriminator) {
        mismatches.push({
          type: 'schema_mismatch',
          className: expectedClass.name,
          expected: { hasDiscriminator: expectedHasDiscriminator },
          actual: { hasDiscriminator: dbHasDiscriminator },
          message: `Schema discriminator mismatch for class "${expectedClass.name}"`
        });
      }
    }

    // Verify properties
    const result = verifyClass(expectedClass, dbClass, mismatches);
    totalPropertiesVerified += result.propertiesVerified;
  }

  // Check for extra classes in database that weren't expected
  // A merge (#591, #592): classes kept from the latest version are expected extras.
  const carriedNames = new Set(job.importMerge?.carriedClassNames ?? []);
  for (const dbClass of dbClasses) {
    const wasExpected = normalizedClasses.some(nc => nc.name === dbClass.name) || carriedNames.has(dbClass.name);
    if (!wasExpected) {
      emit(job, 'warn', 'VERIFY_EXTRA_CLASS', `Database contains class "${dbClass.name}" that was not in import`);
    }
  }

  const passed = mismatches.length === 0;

  if (passed) {
    emit(job, 'info', 'VERIFY_PASS', `Verification passed: ${classesVerified} classes, ${totalPropertiesVerified} properties verified`);
  } else {
    // Non-critical: log as warning so import can continue (graceful degradation)
    emit(job, 'warn', 'VERIFY_MISMATCHES', `Verification found ${mismatches.length} mismatch(es)`, {
      mismatches: mismatches.slice(0, 10) // Limit to first 10 for logging
    });
  }

  return {
    passed,
    classesVerified,
    propertiesVerified: totalPropertiesVerified,
    mismatches
  };
}

/** A warning raised while flattening a class's properties, emitted once the class is written. */
type DeferredWarning = { code: string; message: string; context?: any };

/**
 * Flatten a class's property tree into insert rows. Each row's id is assigned here, so a nested
 * property names its parent and the whole class — or the whole import — goes to the database in
 * one statement. A parent is listed before its children.
 *
 * A property that is not a reference needs a project-library entry (the database requires
 * `property_id` or a `$ref`); one without is left out with its subtree, and reported.
 *
 * @param cls The class.
 * @param classId The class row's id.
 * @param propertyIdMap Library property ids by definition signature.
 * @returns The rows, and the warnings for properties left out.
 */
function collectClassPropertyRows(
  cls: NormalizedClass,
  classId: string,
  propertyIdMap: Map<string, string>,
): { rows: ClassPropertyInsert[]; warnings: DeferredWarning[] } {
  const rows: ClassPropertyInsert[] = [];
  const warnings: DeferredWarning[] = [];

  const collect = (props: any[], parentId: string | null) => {
    for (const p of props || []) {
      let propertyId: string | null = null;
      const isReference = p.data.$ref || (p.data.type === 'array' && p.data.items?.$ref);
      if (!isReference) {
        const sig = stableStringify(p.data);
        propertyId = propertyIdMap.get(sig) || null;

        // Database constraint requires: property_id IS NOT NULL OR data contains $ref
        // If this is not a reference and we don't have a propertyId, skip with warning
        if (propertyId === null) {
          warnings.push({
            code: 'SKIP_PROPERTY',
            message: `Skipping property "${p.name}" in class "${cls.name}" - no library entry found`,
            context: {
              className: cls.name,
              propertyName: p.name,
              dataType: p.data.type,
              signature: sig.substring(0, 200),
            },
          });
          // A skipped parent drops its subtree (children can't reference a missing parent)
          if (p.children && p.children.length) {
            warnings.push({
              code: 'SKIP_CHILDREN',
              message: `Also skipping ${p.children.length} child properties of "${p.name}"`,
            });
          }
          continue;
        }
      }
      const id = randomUUID();
      rows.push({ id, classId, propertyId, name: p.name, description: p.description || null, data: p.data, parentId });
      if (p.children && p.children.length) collect(p.children, id);
    }
  };

  collect(cls.properties || [], null);
  return { rows, warnings };
}

/**
 * Write one class and its properties: the class-by-class path, used when the whole import could
 * not be written at once (see {@link writeClassesForJob}).
 */
async function writeClassWithProperties(
  client: PoolClient,
  projectId: string,
  versionId: string,
  cls: NormalizedClass,
  job: JobState,
  propertyIdMap: Map<string, string>
) {
  const resClass = JSON.parse(await benchTime(job.bench, 'db:createClass', () =>
    createClassTx(client, versionId, cls.name, cls.description || null, cls.schema || { type: 'object' })
  ));
  if (!resClass.success) throw new Error(resClass.error || 'Failed to create class');
  const classId = resClass.class.id as string;

  const { rows, warnings } = collectClassPropertyRows(cls, classId, propertyIdMap);
  for (const w of warnings) emit(job, 'warn', w.code, w.message, w.context);

  if (job.canceled || rows.length === 0) return;

  const addRes = JSON.parse(
    await benchTime(job.bench, 'db:addPropertiesToClassBatch', () =>
      addPropertiesToClassBatchTx(client, rows)
    )
  );
  if (!addRes.success) {
    // Catastrophic batch failure (couldn't even recover the transaction) — surface it so
    // the caller rolls back and marks the class failed.
    throw new Error(addRes.error || `Failed to add properties to class "${cls.name}"`);
  }
  // Graceful degradation (#733): any individual rows the per-row fallback couldn't insert
  // are reported (and warned on) without failing the whole class.
  for (const f of (addRes.failed || []) as Array<{ name: string; error: string }>) {
    emit(job, 'warn', 'PROPERTY_LINK_FAILED', `Could not add property "${f.name}" to class "${cls.name}": ${f.error}`, {
      className: cls.name,
      propertyName: f.name,
    });
  }
}

/**
 * Write every class of an import (DBP-1.9, #7192).
 *
 * First all at once: one statement for the classes and one per 5,000 properties, whatever the
 * specification's size. If the database rejects that (a duplicate class name, a duplicate nested
 * property name), the attempt is undone and the classes are written one at a time, so a class that
 * cannot be written is skipped and reported while the rest import (#733).
 *
 * @param client The import's client.
 * @param projectId The project.
 * @param versionId The version being written.
 * @param classes The normalized classes.
 * @param job The job; its log and summary record each class.
 * @param propertyIdMap Library property ids by definition signature.
 * @param isolation How an attempt is undone: `savepoint` inside the import's transaction, or
 *   `transaction` when the client is not in one (incremental mode commits as it goes).
 */
async function writeClassesForJob(
  client: PoolClient,
  projectId: string,
  versionId: string,
  classes: NormalizedClass[],
  job: JobState,
  propertyIdMap: Map<string, string>,
  isolation: 'savepoint' | 'transaction',
): Promise<void> {
  const total = 2 + classes.length;
  setProgress(job, 'creating-classes', total, 2);
  if (classes.length === 0) return;
  if (job.input.sourceKind === 'openapi') {
    warnUnresolvedRefs(job, findUnresolvedClassRefs(classes, versionClassNames(job, classes)));
  }

  const SP = 'imp_classes';
  const begin = () =>
    isolation === 'savepoint'
      ? client.query(`SAVEPOINT ${SP}`)
      : benchTime(job.bench, 'db:beginTransaction', () => beginTransaction(client));
  const commit = () =>
    isolation === 'savepoint'
      ? client.query(`RELEASE SAVEPOINT ${SP}`)
      : benchTime(job.bench, 'db:commitTransaction', () => commitTransaction(client));
  const undo = async () => {
    try {
      if (isolation === 'savepoint') await client.query(`ROLLBACK TO SAVEPOINT ${SP}`);
      else await rollbackTransaction(client);
    } catch {
      /* nothing to undo */
    }
  };
  const created = (cls: NormalizedClass) => {
    emit(job, 'info', 'CLASS_CREATED', `Imported class: ${cls.name}`);
    if (job.summary) {
      job.summary.classesCreated++;
      job.summary.classes.push({ name: cls.name, status: 'success' });
    }
  };

  // All classes at once.
  const classRows: ClassInsert[] = [];
  const propertyRows: ClassPropertyInsert[] = [];
  const warningsByClass: DeferredWarning[][] = [];
  for (const cls of classes) {
    const id = randomUUID();
    classRows.push({
      id,
      versionId,
      name: cls.name,
      description: cls.description || null,
      schema: cls.schema || { type: 'object' },
    });
    const collected = collectClassPropertyRows(cls, id, propertyIdMap);
    propertyRows.push(...collected.rows);
    warningsByClass.push(collected.warnings);
  }
  if (job.canceled) throw new Error('Import canceled');
  let bulkError: unknown = null;
  try {
    await begin();
    await benchTime(job.bench, 'db:createClassesBulk', () =>
      createClassesWithPropertiesBulkTx(client, classRows, propertyRows)
    );
    await commit();
  } catch (error) {
    bulkError = error ?? new Error('bulk class write failed');
    await undo();
  }
  if (!bulkError) {
    classes.forEach((cls, index) => {
      setProgress(job, 'creating-classes', total, 2 + index, cls.name);
      for (const w of warningsByClass[index]) emit(job, 'warn', w.code, w.message, w.context);
      created(cls);
    });
    return;
  }

  // One class at a time, skipping the ones that fail.
  emit(
    job,
    'info',
    'CLASS_BULK_FALLBACK',
    'The classes could not be written in one statement; writing them one at a time.',
    { reason: bulkError instanceof Error ? bulkError.message : String(bulkError) }
  );
  let classCount = 0;
  for (const cls of classes) {
    if (job.canceled) throw new Error('Import canceled');
    setProgress(job, 'creating-classes', total, 2 + classCount, cls.name);
    try {
      await begin();
      await writeClassWithProperties(client, projectId, versionId, cls, job, propertyIdMap);
      await commit();
      created(cls);
    } catch (classErr: any) {
      await undo();
      emit(job, 'error', 'CLASS_FAILED', `Failed to create class ${cls.name}: ${classErr?.message}`);
      if (job.summary) {
        job.summary.failed++;
        job.summary.classes.push({ name: cls.name, status: 'failed' });
      }
    }
    classCount++;
  }
}

export async function startImport(input: ImportJobInput) {
  const jobId = rndId();
  const startTime = Date.now();

  // Validate required IDs early
  if (!input.tenantId) {
    throw new Error('Tenant ID is required for import. Please ensure you have selected a tenant.');
  }
  if (!input.userId) {
    throw new Error('User ID is required for import. Please ensure you are logged in.');
  }

  // One set of document normalisations for every intake path (wizard, REST job, CLI, repository,
  // bulk, URL): #7685. The submitted document itself is kept as the version's original.
  let documentWarnings: DocumentNormalizationWarning[] = [];
  let normalizedInput = input;
  if (input.sourceKind === 'openapi' && input.document) {
    const normalized = normalizeOpenApiDocument(input.document);
    documentWarnings = normalized.warnings;
    if (normalized.document !== input.document) normalizedInput = { ...input, document: normalized.document };
  }
  const jobInput = enrichImportInputWithOpenApiInfo(normalizedInput);

  const job: JobState = {
    input: jobInput,
    state: 'queued',
    events: [],
    percent: 0,
    transactionPending: false,
    bench: {},
    summary: {
      classesCreated: 0,
      propertiesCreated: 0,
      pathsImported: 0,
      warnings: 0,
      failed: 0,
      sourceName: jobInput.project.name,
      projectName: jobInput.project.name,
      versionId: jobInput.version.versionId,
      classes: []
    }
  };
  jobs.set(jobId, job);

  (async () => {
    const input = job.input;
    let client: PoolClient | null = null;
    /** True while `client` is inside the transaction-mode import's transaction. */
    let inTransaction = false;
    const isDryRun = input.options.dryRun === true;

    try {
      job.state = 'running';
      emit(job, 'info', 'INIT', isDryRun ? 'Initializing dry run (preview only - no changes will be saved)' : 'Initializing import job');
      setProgress(job, 'initializing', 1, 0);
      for (const event of normalizationEvents(documentWarnings)) {
        emit(job, 'warn', event.code, event.message, event.context);
      }

      const importer = getImporter(input.sourceKind);
      if (!importer) throw new Error(`No importer registered for ${input.sourceKind}`);
      const _normalizeStart = Date.now();
      const norm = importer.normalize({
        document: input.document,
        options: {
          selectedSchemas: input.options.selectedSchemas,
          applyNamingConvention: input.options.applyNamingConvention,
          classNamingConvention: input.options.classNamingConvention,
          propertyNamingConvention: input.options.propertyNamingConvention,
          classNameMap: input.options.classNameMap,
          classPrefix: input.options.classPrefix,
          classSuffix: input.options.classSuffix,
          typeMapping: input.options.typeMapping,
          defaultValues: input.options.defaultValues,
          requiredOverrides: input.options.requiredOverrides,
          descriptionOverrides: input.options.descriptionOverrides,
          generateExamples: input.options.generateExamples,
          sourceDocuments: input.sourceDocuments,
          documentPath: input.documentPath,
        },
      });
      job.normalizedClasses = norm.classes;
      // Arazzo source / step resolution map, returned on the job for #2773 (AZ2, #3505).
      if (norm.arazzoResolution && job.summary) job.summary.arazzoResolution = norm.arazzoResolution;
      recordPhase(job, 'parse:normalize', Date.now() - _normalizeStart);
      if (norm.warnings.length) emit(job, 'warn', 'NORMALIZE_WARN', norm.warnings.join('\n'));

      // Log normalized class info for debugging
      for (const cls of norm.classes) {
        emit(job, 'info', 'DEBUG_NORMALIZED_CLASS', `Normalized class: ${cls.name}`, {
          propertyCount: cls.properties?.length || 0,
          properties: cls.properties?.map(p => p.name).join(', ') || 'none',
          hasDiscriminator: !!cls.schema?.discriminator
        });
      }

      if (job.canceled) throw new Error('Import canceled');

      if (isDryRun) {
        // Dry run: no DB transaction, just compute what would be created and emit summary
        setProgress(job, 'creating-project', 1, 0, input.project.name);
        const existingDry = input.existingProjectId?.trim();
        emit(
          job,
          'info',
          'DRY_RUN',
          existingDry
            ? `Dry run mode - simulating import into existing project "${input.project.name}" (no database changes)`
            : 'Dry run mode - simulating import (no database changes)'
        );
        // A dry run reports a multi-repository conflict exactly as the real import would (REPO-5.7).
        if (input.repositorySource?.repositoryId?.trim()) {
          const readClient = await getTransactionClient();
          try {
            const dryProjectId =
              (await resolveExistingProjectIdTx(readClient, input)) ||
              (await getProjectIdBySlugTx(readClient, input.tenantId, input.project.slug)) ||
              null;
            const dryParent = dryProjectId ? await getLatestVersionUuidForProjectTx(readClient, dryProjectId) : null;
            await prepareRepositoryMerge(
              readClient as unknown as Queryable,
              job,
              dryProjectId,
              dryParent,
              norm.classes.map((c) => c.name),
            );
          } finally {
            await releaseClient(readClient);
          }
        }
        // A dry run previews a merge (#591, #592) with the classes and paths it would write.
        if (input.options.mergeStrategy) {
          const readClient = await getTransactionClient();
          try {
            const dryProjectId =
              (await resolveExistingProjectIdTx(readClient, input)) ||
              (await getProjectIdBySlugTx(readClient, input.tenantId, input.project.slug)) ||
              null;
            const dryParent = dryProjectId ? await getLatestVersionUuidForProjectTx(readClient, dryProjectId) : null;
            await prepareImportMerge(readClient, job, dryParent, norm);
          } finally {
            await releaseClient(readClient);
          }
        }
        setProgress(job, 'creating-version', 2, 1, input.version.versionId);

        const propertyMap = new Map<string, { data: any; description?: string; names: Set<string> }>();
        const collectProperties = (props: any[]) => {
          for (const p of props || []) {
            const isReference = p.data?.$ref || (p.data?.type === 'array' && p.data?.items?.$ref);
            if (!isReference) {
              const sig = stableStringify(p.data);
              if (!propertyMap.has(sig)) {
                propertyMap.set(sig, { data: p.data, description: p.description, names: new Set<string>() });
              }
              propertyMap.get(sig)!.names.add(p.name);
            }
            if (p.children) collectProperties(p.children);
          }
        };
        for (const cls of norm.classes) {
          collectProperties(cls.properties || []);
        }

        emit(job, 'info', 'CREATING_PROPERTIES', `Would create ${propertyMap.size} unique properties in library`);
        if (job.summary) {
          job.summary.propertiesCreated = propertyMap.size;
          if (input.sourceKind === 'openapi' && input.document) {
            job.summary.pathsImported = extractPaths(input.document).length;
          }
        }
        if (input.sourceKind === 'openapi') {
          const names = versionClassNames(job, norm.classes);
          warnUnresolvedRefs(job, findUnresolvedClassRefs(norm.classes, names));
          warnUnresolvedRefs(job, findUnresolvedPathRefs(job.importMerge?.paths ?? importedPaths(job), names));
        }

        setProgress(job, 'creating-classes', 2 + norm.classes.length, 2);
        for (let i = 0; i < norm.classes.length; i++) {
          if (job.canceled) throw new Error('Import canceled');
          const cls = norm.classes[i];
          setProgress(job, 'creating-classes', 2 + norm.classes.length, 2 + i, cls.name);
          emit(job, 'info', 'CLASS_CREATED', `Would import class: ${cls.name}`);
          if (job.summary) {
            job.summary.classesCreated++;
            job.summary.classes.push({ name: cls.name, status: 'success' });
          }
        }

        setProgress(job, 'finalizing', 3 + norm.classes.length, 3 + norm.classes.length);
        job.state = 'completed';
        if (job.summary) {
          job.summary.dryRun = true;
          job.summary.totalTime = Date.now() - startTime;
        }
        job.percent = 100;
        emit(job, 'info', 'DRY_RUN_COMPLETE', 'Dry run complete. No changes were saved. Run without "Dry run" to import for real.');
        return;
      }

      const incrementalMode = input.options.incrementalMode === true;

      // Get a transaction client (with retry for transient connection errors)
      client = await withRetry(() => getTransactionClient(), {
        maxAttempts: 3,
        initialDelayMs: 500,
        label: 'getTransactionClient'
      });

      if (incrementalMode) {
        // Incremental mode: no single transaction; commit as we go and skip failures
        emit(job, 'info', 'INCREMENTAL_MODE', 'Importing in incremental mode — each class is committed separately; failed classes are skipped.');
        // Project and version run in autocommit (no BEGIN)
        if (job.canceled) throw new Error('Import canceled');
        setProgress(job, 'creating-project', 1, 0, input.project.name);
        let projectId: string;
        // Reuse an existing project when one is explicitly targeted, or when a project with the same
        // slug already exists in the tenant (a new version of an existing API). Only a duplicate
        // project *and* version is rejected — caught at version creation below.
        const existingInc =
          (await resolveExistingProjectIdTx(client!, input)) ||
          (await getProjectIdBySlugTx(client!, input.tenantId, input.project.slug)) ||
          null;
        if (existingInc) {
          projectId = existingInc;
          emit(job, 'info', 'EXISTING_PROJECT', `Using existing project: ${input.project.name}`, { projectId });
        } else {
          const resProj = JSON.parse(
            await withRetry(
              () =>
                createProjectTx(
                  client!,
                  input.tenantId,
                  input.userId,
                  input.project.name,
                  input.project.description || '',
                  input.project.slug,
                  input.projectMetadata ?? undefined,
                ),
              { maxAttempts: 3, initialDelayMs: 500, label: 'createProject' }
            )
          );
          if (!resProj.success) throw new Error(resProj.error || 'Failed to create project');
          projectId = resProj.project.id as string;
          emit(job, 'info', 'PROJECT_CREATED', `Created project: ${input.project.name}`, { projectId });
        }
        job.projectCreated = !existingInc;
        if (job.canceled) throw new Error('Import canceled');
        const versionLabelInc = await resolveImportVersionLabel(client!, job, input, existingInc);
        setProgress(job, 'creating-version', 2, 1, versionLabelInc);
        const reuseLibraryInc = Boolean(existingInc);
        const parentVersionUuidInc = reuseLibraryInc
          ? await getLatestVersionUuidForProjectTx(client!, projectId)
          : null;
        await prepareRepositoryMerge(
          client! as unknown as Queryable,
          job,
          projectId,
          parentVersionUuidInc,
          norm.classes.map((c) => c.name),
        );
        await prepareImportMerge(client!, job, parentVersionUuidInc, norm);
        if (existingInc) await mergeOpenApiIntoExistingProjectIfNeeded(client!, job, input, existingInc);
        const resVer = JSON.parse(
          await withRetry(
            () =>
              createVersionTx(
                client!,
                projectId,
                input.userId,
                versionLabelInc,
                input.version.description || '',
                parentVersionUuidInc
                  ? 'Imported from specification (follow-on revision in same project)'
                  : 'Imported from specification',
                {
                  tenantId: input.tenantId,
                  parentVersionUuid: parentVersionUuidInc ?? undefined,
                  projectSlug: input.project.slug,
                }
              ),
            { maxAttempts: 3, initialDelayMs: 500, label: 'createVersion' }
          )
        );
        if (!resVer.success) {
          const verErr = resVer.error || 'Failed to create version';
          if (input.options.skipDuplicateVersions === true && isDuplicateCatalogVersionLineError(verErr)) {
            const existingUuid = await getVersionUuidForCatalogVersionLineTx(
              client!,
              projectId,
              versionLabelInc
            );
            if (!existingUuid) throw new Error(verErr);
            emit(
              job,
              'info',
              'DUPLICATE_VERSION_SKIPPED',
              `API Library version "${versionLabelInc}" already exists for this project; skipping import.`,
              { projectId, versionRecordId: existingUuid }
            );
            job.result = { projectId, versionId: existingUuid };
            setProgress(job, 'finalizing', 3, 3, 'Skipped — version already exists');
            job.state = 'completed';
            job.percent = 100;
            if (job.summary) {
              job.summary.totalTime = Date.now() - startTime;
              job.summary.incrementalMode = true;
              job.summary.skippedDuplicateVersion = true;
            }
            emit(job, 'info', 'IMPORT_SKIPPED_NOOP', 'Import finished without changes (duplicate API Library version line).', job.result);
            await releaseClient(client!);
            return;
          }
          throw new Error(verErr);
        }
        const versionId = resVer.version.id as string;
        emit(job, 'info', 'VERSION_CREATED', `Created version: ${versionLabelInc}`, {
          versionId,
          parentVersionUuid: parentVersionUuidInc ?? undefined,
        });

        // Repository source rows as they are now, so undoing the import can put them back.
        const tracksSourcesInc = Boolean(job.merge) && !job.projectCreated;
        const sourcesBeforeInc = tracksSourcesInc ? await listRepositorySourcesTx(client!, projectId) : [];

        // The incremental project/version steps above run in autocommit. The library build is
        // several statements (one per 5,000 new properties), so it gets its own short
        // transaction, committed before the classes are written.
        let propertyIdMapInc: Map<string, string>;
        await benchTime(job.bench, 'db:beginTransaction', () => beginTransaction(client!));
        try {
          propertyIdMapInc = await benchPhase(job, 'phase:buildPropertyLibrary', () =>
            buildPropertyIdMapForImport(
              client!,
              projectId,
              norm,
              job,
              reuseLibraryInc
            )
          );
          await benchTime(job.bench, 'db:commitTransaction', () => commitTransaction(client!));
        } catch (libErr) {
          try {
            await rollbackTransaction(client!);
          } catch (_) { /* ignore */ }
          throw libErr;
        }

        const _writeClassesStart = Date.now();
        await writeClassesForJob(client!, projectId, versionId, norm.classes, job, propertyIdMapInc, 'transaction');
        recordPhase(job, 'phase:writeClasses', Date.now() - _writeClassesStart);

        if (job.merge) {
          // Multi-repository merge (REPO-5.7): carried classes and provenance, in one short transaction.
          await benchTime(job.bench, 'db:beginTransaction', () => beginTransaction(client!));
          try {
            await applyRepositoryMergeForJob(client!, job, projectId, versionId);
            await benchTime(job.bench, 'db:commitTransaction', () => commitTransaction(client!));
          } catch (mergeErr) {
            try {
              await rollbackTransaction(client!);
            } catch { /* ignore */ }
            throw mergeErr;
          }
        }

        if (job.importMerge) {
          // A merge (#591, #592): the kept classes and security schemes, in one short transaction.
          await benchTime(job.bench, 'db:beginTransaction', () => beginTransaction(client!));
          try {
            await applyImportMergeForJob(client!, job, versionId);
            await benchTime(job.bench, 'db:commitTransaction', () => commitTransaction(client!));
          } catch (mergeErr) {
            try {
              await rollbackTransaction(client!);
            } catch { /* ignore */ }
            throw mergeErr;
          }
        }

        if (job.canceled) throw new Error('Import canceled');
        setProgress(job, 'verifying', 3 + norm.classes.length, 2 + norm.classes.length, 'Verifying import...');
        const verificationResultInc = await benchPhase(job, 'phase:verify', () =>
          verifyImport(client!, versionId, norm.classes, job)
        );
        if (job.summary) job.summary.verification = verificationResultInc;
        if (!verificationResultInc.passed && job.summary) job.summary.warnings++;

        await benchPhase(job, 'phase:importPaths', () => importJobPaths(job, versionId, client!));

        // What undoing this import must reverse outside its version (#7832).
        const sourcesAfterInc = tracksSourcesInc ? await listRepositorySourcesTx(client!, projectId) : [];
        job.undoManifest = {
          jobId,
          projectCreated: job.projectCreated === true,
          propertyIds: job.createdPropertyIds ?? [],
          ...diffRepositorySources(sourcesBeforeInc, sourcesAfterInc),
        };

        job.result = { projectId, versionId };
        await recordRepositoryImportMetricIfApplicable(job);
        await reportCommittedFederationMerge(job);

        setProgress(job, 'finalizing', 3 + norm.classes.length, 3 + norm.classes.length);
        job.state = 'completed';
        if (job.summary) {
          job.summary.totalTime = Date.now() - startTime;
          job.summary.incrementalMode = true;
        }
        emit(job, 'info', 'INCREMENTAL_COMPLETE', 'Incremental import complete. Successful classes were saved; failed classes were skipped.', job.result);
        await releaseClient(client!);
        return;
      }

      // Transaction mode (DBP-1.9, #7192): one transaction writes the import and commits it
      // *staged* — the version, and the project when this import creates it, are hidden until
      // the reviewer accepts. No client is held while the import awaits approval.
      await withRetry(() => beginTransaction(client!), {
        maxAttempts: 3,
        initialDelayMs: 300,
        label: 'beginTransaction'
      });
      inTransaction = true;
      job.transactionPending = true;
      emit(job, 'info', 'TRANSACTION_STARTED', 'Database transaction started - changes will be committed only after approval');

      if (job.canceled) throw new Error('Import canceled');

      setProgress(job, 'creating-project', 1, 0, input.project.name);
      let projectId: string;
      // Reuse an existing project when one is explicitly targeted, or when a project with the same
      // slug already exists in the tenant (a new version of an existing API). Only a duplicate
      // project *and* version is rejected — caught at version creation below.
      const existingTx =
        (await resolveExistingProjectIdTx(client!, input)) ||
        (await getProjectIdBySlugTx(client!, input.tenantId, input.project.slug)) ||
        null;
      if (existingTx) {
        projectId = existingTx;
        emit(job, 'info', 'EXISTING_PROJECT', `Using existing project: ${input.project.name}`, { projectId });
      } else {
        const resProj = JSON.parse(
          await withRetry(
            () =>
              createProjectTx(
                client!,
                input.tenantId,
                input.userId,
                input.project.name,
                input.project.description || '',
                input.project.slug,
                input.projectMetadata ?? undefined,
                { pending: true },
              ),
            { maxAttempts: 3, initialDelayMs: 500, label: 'createProject' }
          )
        );
        if (!resProj.success) throw new Error(resProj.error || 'Failed to create project');
        projectId = resProj.project.id as string;
        emit(job, 'info', 'PROJECT_CREATED', `Created project: ${input.project.name}`, { projectId });
      }

      if (job.canceled) throw new Error('Import canceled');

      const versionLabelTx = await resolveImportVersionLabel(client!, job, input, existingTx);
      setProgress(job, 'creating-version', 2, 1, versionLabelTx);
      const reuseLibraryTx = Boolean(existingTx);
      const parentVersionUuidTx = reuseLibraryTx
        ? await getLatestVersionUuidForProjectTx(client!, projectId)
        : null;
      await prepareRepositoryMerge(
        client! as unknown as Queryable,
        job,
        projectId,
        parentVersionUuidTx,
        norm.classes.map((c) => c.name),
      );
      await prepareImportMerge(client!, job, parentVersionUuidTx, norm);
      // The spec's info is merged into an existing project when the import is accepted: until
      // then nothing a reader can see has changed.
      job.projectCreated = !existingTx;
      job.projectInfoMergeTarget = existingTx ?? undefined;
      const resVer = JSON.parse(
        await withRetry(
          () =>
            createVersionTx(
              client!,
              projectId,
              input.userId,
              versionLabelTx,
              input.version.description || '',
              parentVersionUuidTx
                ? 'Imported from specification (follow-on revision in same project)'
                : 'Imported from specification',
              {
                tenantId: input.tenantId,
                parentVersionUuid: parentVersionUuidTx ?? undefined,
                projectSlug: input.project.slug,
                pending: true,
                // A project this import created is staged (hidden) until Accept (#7871).
                stagedProject: !existingTx,
              }
            ),
          { maxAttempts: 3, initialDelayMs: 500, label: 'createVersion' }
        )
      );
      if (!resVer.success) {
        const verErr = resVer.error || 'Failed to create version';
        if (input.options.skipDuplicateVersions === true && isDuplicateCatalogVersionLineError(verErr)) {
          const existingUuid = await getVersionUuidForCatalogVersionLineTx(
            client!,
            projectId,
            versionLabelTx
          );
          if (!existingUuid) throw new Error(verErr);
          if (job.transactionPending) {
            await rollbackTransaction(client!);
            inTransaction = false;
            job.transactionPending = false;
            emit(job, 'info', 'TRANSACTION_ROLLED_BACK', 'Transaction rolled back after duplicate-version skip');
          }
          emit(
            job,
            'info',
            'DUPLICATE_VERSION_SKIPPED',
            `API Library version "${versionLabelTx}" already exists for this project; skipping import.`,
            { projectId, versionRecordId: existingUuid }
          );
          job.result = { projectId, versionId: existingUuid };
          setProgress(job, 'finalizing', 3, 3, 'Skipped — version already exists');
          job.state = 'completed';
          job.percent = 100;
          if (job.summary) {
            job.summary.totalTime = Date.now() - startTime;
            job.summary.skippedDuplicateVersion = true;
          }
          emit(job, 'info', 'IMPORT_SKIPPED_NOOP', 'Import finished without changes (duplicate API Library version line).', job.result);
          await releaseClient(client!);
            return;
        }
        throw new Error(verErr);
      }
      const versionId = resVer.version.id as string;
      emit(job, 'info', 'VERSION_CREATED', `Created version: ${versionLabelTx}`, {
        versionId,
        parentVersionUuid: parentVersionUuidTx ?? undefined,
      });

      // Repository source rows as they are now, so a rejected import can put them back.
      const tracksSources = Boolean(job.merge) && !job.projectCreated;
      const sourcesBefore = tracksSources ? await listRepositorySourcesTx(client, projectId) : [];

      const propertyIdMap = await buildPropertyIdMapForImport(client, projectId, norm, job, reuseLibraryTx);

      // Create classes and link properties
      await writeClassesForJob(client, projectId, versionId, norm.classes, job, propertyIdMap, 'savepoint');

      // Multi-repository merge (REPO-5.7): carried classes and provenance, in the import's transaction.
      await applyRepositoryMergeForJob(client, job, projectId, versionId);
      // A merge (#591, #592): the kept classes and security schemes, in the import's transaction.
      await applyImportMergeForJob(client, job, versionId);

      // What rejecting this import must undo outside its version.
      const sourcesAfter = tracksSources ? await listRepositorySourcesTx(client, projectId) : [];
      job.undoManifest = {
        jobId,
        projectCreated: job.projectCreated === true,
        propertyIds: job.createdPropertyIds ?? [],
        ...diffRepositorySources(sourcesBefore, sourcesAfter),
      };
      await writeStagedManifestTx(client, versionId, job.undoManifest);

      // Verification phase - sanity check imported data matches schema
      if (job.canceled) throw new Error('Import canceled');
      setProgress(job, 'verifying', 3 + norm.classes.length, 2 + norm.classes.length, 'Verifying import...');

      const verificationResult = await verifyImport(client, versionId, norm.classes, job);

      if (job.summary) {
        job.summary.verification = verificationResult;
      }

      // Graceful degradation: verification mismatches are non-critical — continue to pending-approval
      if (!verificationResult.passed) {
        emit(job, 'warn', 'VERIFY_MISMATCHES', `Verification found ${verificationResult.mismatches.length} mismatch(es). You can still commit this import and review the findings in the project.`, {
          mismatchCount: verificationResult.mismatches.length,
          firstMessage: verificationResult.mismatches[0]?.message
        });
        if (job.summary) job.summary.warnings++;
      }

      if (job.canceled) throw new Error('Import canceled');
      await commitTransaction(client);
      inTransaction = false;
      job.stagedVersionId = versionId;
      job.result = { projectId, versionId };
      emit(job, 'info', 'IMPORT_STAGED', 'Import written and staged; it stays hidden until it is accepted.', job.result);

      // Paths and security schemes, on the same client. The version is still hidden.
      await importJobPaths(job, versionId, client);
      // Canceled while the paths were written: nobody is left to decide, so discard it now.
      if (job.canceled) throw new Error('Import canceled');

      const stagingClient = client;
      client = null;
      await releaseClient(stagingClient);

      setProgress(job, 'finalizing', 3 + norm.classes.length, 3 + norm.classes.length);

      // Set state to pending-approval - waiting for user to accept or reject
      job.state = 'pending-approval';
      if (job.summary) {
        job.summary.totalTime = Date.now() - startTime;
      }
      emit(job, 'info', 'PENDING_APPROVAL', 'Import ready for review. Accept to commit changes or reject to rollback.', job.result);

      // Nothing is held here: the staged import is committed, and the client is back in the pool.

    } catch (err: any) {
      // Rollback transaction on any error
      if (client && inTransaction) {
        try {
          await rollbackTransaction(client);
          emit(job, 'info', 'TRANSACTION_ROLLED_BACK', 'Transaction rolled back due to error');
        } catch (rollbackErr) {
          emit(job, 'error', 'ROLLBACK_FAILED', `Failed to rollback transaction: ${rollbackErr}`);
        }
      }
      job.transactionPending = false;

      // Release client on error
      if (client) {
        try {
          await releaseClient(client);
        } catch (releaseErr) {
          emit(job, 'error', 'RELEASE_FAILED', `Failed to release client: ${releaseErr}`);
        }
      }

      // A failure after the import was staged: remove what was committed.
      if (job.stagedVersionId) {
        try {
          await discardStagedImport(job.stagedVersionId);
          emit(job, 'info', 'STAGED_IMPORT_DISCARDED', 'The staged import was removed.');
        } catch (discardErr) {
          emit(job, 'error', 'ROLLBACK_FAILED', `Failed to remove the staged import: ${discardErr}`);
        }
        job.stagedVersionId = undefined;
      }

      if (job.canceled) {
        job.state = 'canceled';
        emit(job, 'warn', 'CANCELED', 'Import canceled by user');
      } else {
        job.state = 'failed';
        emit(job, 'error', 'FAILED', err?.message || 'Import failed');
      }
    } finally {
      // Always surface the timing breakdown (success, early-skip, or failure) so slow
      // imports can be diagnosed without re-running. Best-effort: never mask the outcome.
      try {
        finalizeBenchmark(job, startTime);
      } catch {
        /* benchmarking must never affect the import result */
      }
    }
  })();

  return { jobId };
}

/** The rows of `after` an import added, and the rows of `before` it changed, for the manifest. */
function diffRepositorySources(
  before: TouchedRepositorySource[],
  after: TouchedRepositorySource[],
): { sourcesCreated: string[]; sourcesTouched: TouchedRepositorySource[] } {
  const previous = new Map(before.map((row) => [row.id, row]));
  const sourcesCreated: string[] = [];
  const sourcesTouched: TouchedRepositorySource[] = [];
  for (const row of after) {
    const was = previous.get(row.id);
    if (!was) sourcesCreated.push(row.id);
    else if (
      was.last_version_id !== row.last_version_id ||
      was.last_blob_sha !== row.last_blob_sha ||
      was.updated_at !== row.updated_at
    ) {
      sourcesTouched.push(was);
    }
  }
  return { sourcesCreated, sourcesTouched };
}

/**
 * Accept a staged import - called when the user accepts the import.
 *
 * One short transaction makes the staged version (and the project the import created) visible
 * and, for an existing project, merges the spec's info into it. If the import is no longer
 * staged — it waited past `IMPORT_PENDING_TTL_MINUTES`, or the server restarted and the sweeper
 * removed it — nothing is changed and the job fails with a message saying so.
 */
export async function commitImport(jobId: string): Promise<{ success: boolean; error?: string }> {
  const job = jobs.get(jobId);
  if (!job) {
    return { success: false, error: 'Job not found' };
  }

  if (job.state !== 'pending-approval') {
    return { success: false, error: `Cannot commit import in state: ${job.state}` };
  }

  const versionId = job.stagedVersionId;
  if (!versionId || !job.transactionPending) {
    return { success: false, error: 'No pending transaction to commit' };
  }

  let client: PoolClient | null = null;
  let inTransaction = false;
  try {
    job.state = 'committing';
    emit(job, 'info', 'COMMITTING', 'Committing import transaction...');

    client = await withRetry(() => getTransactionClient(), {
      maxAttempts: 3,
      initialDelayMs: 500,
      label: 'getTransactionClient'
    });
    await beginTransaction(client);
    inTransaction = true;

    const accepted = await acceptStagedImportTx(client, versionId, job.input.userId);
    if (!accepted.ok) throw new Error(accepted.error);
    if (job.projectInfoMergeTarget) {
      await mergeOpenApiIntoExistingProjectIfNeeded(client, job, job.input, job.projectInfoMergeTarget);
    }

    await commitTransaction(client);
    inTransaction = false;
    job.transactionPending = false;
    job.stagedVersionId = undefined;

    emit(job, 'info', 'COMMITTED', 'Import transaction committed successfully');

    // Release the client
    const acceptClient = client;
    client = null;
    await releaseClient(acceptClient);

    await recordRepositoryImportMetricIfApplicable(job);
    await reportCommittedFederationMerge(job);

    job.state = 'completed';
    emit(job, 'info', 'DONE', 'Import completed successfully', job.result);

    return { success: true };
  } catch (err: any) {
    emit(job, 'error', 'COMMIT_FAILED', `Failed to commit transaction: ${err?.message}`);
    job.state = 'failed';

    if (client) {
      if (inTransaction) {
        try {
          await rollbackTransaction(client);
        } catch {
          // The connection is gone; PostgreSQL has rolled the transaction back.
        }
      }
      try {
        await releaseClient(client);
      } catch {
        // Ignore release errors
      }
    }

    // The import was not accepted: remove what it staged (the sweeper does so if this fails).
    if (job.stagedVersionId) {
      try {
        await discardStagedImport(job.stagedVersionId);
        job.stagedVersionId = undefined;
        job.transactionPending = false;
      } catch {
        // Left for the sweeper.
      }
    }

    return { success: false, error: err?.message || 'Failed to commit transaction' };
  }
}

/**
 * Reject an import - called when the user rejects the import or closes the dialog.
 *
 * A staged import is deleted, with what it changed outside its version. An import that is still
 * being written is flagged canceled: it stops at its next step and rolls its own transaction back.
 */
export async function rollbackImport(jobId: string): Promise<{ success: boolean; error?: string }> {
  const job = jobs.get(jobId);
  if (!job) {
    return { success: false, error: 'Job not found' };
  }

  // Allow rollback from pending-approval or running states
  if (job.state !== 'pending-approval' && job.state !== 'running') {
    // Already finished (completed, failed, canceled, rolled-back)
    return { success: true };
  }

  if (job.state === 'running') {
    job.canceled = true;
    return { success: true };
  }

  if (!job.stagedVersionId || !job.transactionPending) {
    // Nothing staged
    job.state = 'rolled-back';
    return { success: true };
  }

  try {
    emit(job, 'info', 'ROLLING_BACK', 'Rolling back import transaction...');

    await discardStagedImport(job.stagedVersionId);
    job.stagedVersionId = undefined;
    job.transactionPending = false;

    emit(job, 'info', 'ROLLED_BACK', 'Import transaction rolled back - no changes were saved');

    job.state = 'rolled-back';
    job.canceled = true;

    return { success: true };
  } catch (err: any) {
    emit(job, 'error', 'ROLLBACK_FAILED', `Failed to rollback transaction: ${err?.message}`);
    return { success: false, error: err?.message || 'Failed to rollback transaction' };
  }
}

/** What undoing a committed import removes: the project it created, or only the version it added. */
export type CompletedImportUndoScope = 'project' | 'version';

/**
 * What "Undo import" would remove for a job (#7832), so the action layer can ask for the right
 * permission before it runs.
 *
 * @param jobId The import job.
 * @returns `'project'` when the import created its project, `'version'` when it added a version
 *   to a project that already existed, or `null` when there is nothing to undo (unknown job, not
 *   committed, or the import was skipped as a duplicate version).
 */
export function getCompletedImportUndoScope(jobId: string): CompletedImportUndoScope | null {
  const job = jobs.get(jobId);
  if (!job || job.state !== 'completed' || !job.result?.projectId) return null;
  if (job.summary?.skippedDuplicateVersion || job.summary?.dryRun) return null;
  return job.projectCreated === true ? 'project' : 'version';
}

/**
 * Undo a committed import (#735, #7832). Only allowed once the import has been committed
 * (state === 'completed').
 *
 * - The import **created** its project: the project is deleted, with its version, classes and
 *   properties (`permanentDeleteProject`, which checks `projects:delete`).
 * - The import **added a version to an existing project** — targeted explicitly, or reused because
 *   the slug matched: only that version is deleted, with the library properties it added that
 *   nothing else uses and the repository source rows it added or moved. The project and its other
 *   versions are kept.
 * - The import was skipped as a duplicate version: nothing was written, so nothing is undone.
 *
 * @param jobId The import job.
 * @returns `success`, or the reason nothing was removed.
 */
export async function rollbackCompletedImport(jobId: string): Promise<{ success: boolean; error?: string }> {
  const job = jobs.get(jobId);
  if (!job) {
    return { success: false, error: 'Job not found' };
  }

  if (job.state !== 'completed') {
    return { success: false, error: `Rollback of completed import is only allowed when the import has been committed (current state: ${job.state})` };
  }

  const projectId = job.result?.projectId;
  if (!projectId) {
    return { success: false, error: 'No project ID associated with this import' };
  }

  if (job.summary?.skippedDuplicateVersion) {
    return { success: false, error: 'This import was skipped because the version already existed, so it added nothing to undo.' };
  }

  const scope = getCompletedImportUndoScope(jobId);
  const versionId = job.result?.versionId;
  if (scope === 'version' && !versionId) {
    return { success: false, error: 'No version ID associated with this import' };
  }

  try {
    if (scope === 'project') {
      emit(job, 'info', 'ROLLBACK_STARTED', 'Rolling back completed import - removing imported project and data...');
      const raw = await permanentDeleteProject(projectId);
      const result = typeof raw === 'string' ? JSON.parse(raw) : raw;
      if (!result.success) {
        emit(job, 'error', 'ROLLBACK_FAILED', result.error || 'Failed to delete project');
        return { success: false, error: result.error || 'Failed to delete project' };
      }
    } else {
      emit(
        job,
        'info',
        'ROLLBACK_STARTED',
        'Rolling back completed import - removing the imported version; the existing project and its other versions are kept...',
      );
      const removed = await removeImportedVersion(projectId, versionId!, job.undoManifest ?? emptyUndoManifest(jobId));
      if (!removed.ok) {
        emit(job, 'error', 'ROLLBACK_FAILED', removed.error);
        return { success: false, error: removed.error };
      }
    }

    job.state = 'rolled-back';
    job.result = undefined;
    emit(
      job,
      'info',
      'ROLLED_BACK',
      scope === 'project'
        ? 'Completed import was rolled back - all imported data has been removed.'
        : 'Completed import was rolled back - the imported version has been removed; the project was kept.',
    );

    return { success: true };
  } catch (err: any) {
    const message = err?.message || 'Failed to rollback completed import';
    emit(job, 'error', 'ROLLBACK_FAILED', message);
    return { success: false, error: message };
  }
}

/**
 * The manifest for an import that recorded none (it cannot happen for a committed import, but an
 * undo must never fall back to deleting more than the version).
 *
 * @param jobId The import job.
 * @returns A manifest that undoes nothing outside the version.
 */
function emptyUndoManifest(jobId: string): StagedImportManifest {
  return { jobId, projectCreated: false, propertyIds: [], sourcesCreated: [], sourcesTouched: [] };
}

/** The single event a status for a missing job carries. */
function jobNotFoundEvent(): ImportEvent {
  return { id: rndId(), ts: now(), level: 'error', code: 'NOT_FOUND', message: 'Job not found' };
}

/**
 * The status reported for a job that does not exist — and, by the action layer, for one the
 * caller may not see.
 *
 * @param jobId The requested job id.
 * @returns A failed status carrying one `NOT_FOUND` event.
 */
export function importJobNotFoundStatus(jobId: string): Awaited<ReturnType<typeof getImportStatus>> {
  return { jobId, state: 'failed', percent: 0, events: [jobNotFoundEvent()] };
}

export async function getImportStatus(jobId: string) {
  const job = jobs.get(jobId);
  if (!job) {
    return { jobId, state: 'failed' as ImportJobState, percent: 0, events: [jobNotFoundEvent()] };
  }
  return {
    jobId,
    state: job.state,
    percent: job.percent,
    events: job.events.slice(-200),
    progress: job.progress,
    summary: job.summary,
    transactionPending: job.transactionPending,
    result: job.result,
    /** Whether the import created its project; "Undo import" removes only the version when not (#7832). */
    projectCreated: job.projectCreated === true,
  };
}

/**
 * Retry a failed or canceled import by re-running with the same input.
 * Returns a new job ID so the UI can switch to the new job.
 */
export async function retryImport(jobId: string): Promise<{ success: boolean; jobId?: string; error?: string }> {
  const job = jobs.get(jobId);
  if (!job) {
    return { success: false, error: 'Job not found' };
  }
  if (job.state !== 'failed' && job.state !== 'canceled') {
    return { success: false, error: `Import can only be retried when it has failed or was canceled (current state: ${job.state})` };
  }
  try {
    const { jobId: newJobId } = await startImport(job.input);
    return { success: true, jobId: newJobId };
  } catch (err: any) {
    return { success: false, error: err?.message || 'Failed to start retry' };
  }
}

export async function cancelImport(jobId: string) {
  const job = jobs.get(jobId);
  if (!job) return { success: false };

  job.canceled = true;

  // A staged import awaiting approval is removed; a running one stops at its next step.
  if (job.state === 'pending-approval') {
    return rollbackImport(jobId);
  }

  return { success: true };
}

