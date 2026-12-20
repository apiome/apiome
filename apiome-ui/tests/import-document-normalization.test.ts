/**
 * #7685 — `startImport` is where every intake path ends (the wizard, the REST spec-import job the
 * CLI, bulk, URL and repository imports run), so it is where the one set of document
 * normalisations is applied and reported.
 *
 * Dry runs are used so no database is needed: normalisation runs before the dry-run branch.
 */

/** OpenAPI documents and job statuses are read untyped, like the other import tests. */
/* eslint-disable @typescript-eslint/no-explicit-any */

import { describe, test, expect, beforeEach, afterEach, jest } from '@jest/globals';

jest.mock('../lib/db/import-transaction', () => ({
  getTransactionClient: jest.fn(),
  beginTransaction: jest.fn(),
  commitTransaction: jest.fn(),
  rollbackTransaction: jest.fn(),
  releaseClient: jest.fn(),
  createProjectTx: jest.fn(),
  createVersionTx: jest.fn(),
  createPropertyTx: jest.fn(),
  createClassTx: jest.fn(),
  addPropertyToClassTx: jest.fn(),
  getClassesWithPropertiesAndTagsTx: jest.fn(),
  getLatestVersionUuidForProjectTx: jest.fn(() => Promise.resolve(null)),
  getProjectIdBySlugTx: jest.fn(() => Promise.resolve(null)),
  listProjectLibraryPropertiesTx: jest.fn(() => Promise.resolve([])),
}));

/** The documents the importer was handed, in call order. */
const importerDocuments: any[] = [];

jest.mock('../lib/importers', () => ({
  getImporter: jest.fn(() => ({
    kind: 'openapi',
    normalize: ({ document }: { document: any }) => {
      importerDocuments.push(document);
      return { classes: [], warnings: [] };
    },
  })),
  ImportSourceKind: { openapi: 'openapi', arazzo: 'arazzo', unknown: 'unknown' },
}));

async function waitForJobEnd(getImportStatus: (jobId: string) => Promise<any>, jobId: string): Promise<any> {
  const start = Date.now();
  while (Date.now() - start < 3000) {
    const status = await getImportStatus(jobId);
    if (status.state !== 'queued' && status.state !== 'running') return status;
    await new Promise((r) => setTimeout(r, 30));
  }
  throw new Error(`Job ${jobId} did not finish`);
}

/** A document with one quirk the normaliser repairs and one look-alike example it must not touch. */
function quirkyDocument(): any {
  return {
    openapi: '3.0.3',
    info: { title: 'Files', version: '1.0.0' },
    paths: {
      '/files': {
        get: {
          parameters: [{ name: 'limit', in: 'query', required: 'true', schema: { type: 'integer', default: '100' } }],
          responses: {
            '200': {
              description: 'ok',
              content: { 'application/json': { example: { name: 'README.md', type: 'file' } } },
            },
          },
        },
      },
    },
  };
}

function input(document: any, sourceKind: 'openapi' | 'arazzo' = 'openapi'): any {
  return {
    tenantId: 'tenant-1',
    userId: 'user-1',
    sourceKind,
    document,
    project: { name: 'Files', slug: 'files', description: null },
    version: { versionId: '1.0.0', description: null },
    options: { selectedSchemas: [], dryRun: true },
  };
}

describe('startImport normalises the document once, for every intake path (#7685)', () => {
  beforeEach(() => {
    importerDocuments.length = 0;
  });

  afterEach(() => {
    jest.resetModules();
  });

  test('the importer gets the normalised document, and each change is a warn event', async () => {
    const { startImport, getImportStatus } = await import('../lib/db/import-helper');
    const document = quirkyDocument();
    const asWritten = JSON.stringify(document);

    const { jobId } = await startImport(input(document));
    const status = await waitForJobEnd(getImportStatus, jobId);

    expect(status.state).toBe('completed');
    const imported = importerDocuments[0];
    const parameter = imported.paths['/files'].get.parameters[0];
    expect(parameter.required).toBe(true);
    expect(parameter.schema.default).toBe(100);
    // The example is data: it is stored as written.
    expect(imported.paths['/files'].get.responses['200'].content['application/json'].example).toEqual({
      name: 'README.md',
      type: 'file',
    });

    const warnings = status.events.filter((e: any) => e.level === 'warn');
    expect(warnings.map((e: any) => [e.code, e.context])).toEqual([
      ['openapi_boolean_field_coerced', { pointer: '/paths/~1files/get/parameters/0/required' }],
      ['schema_default_type_coercion', { pointer: '/paths/~1files/get/parameters/0/schema/default' }],
    ]);
    expect(status.summary.warnings).toBe(2);
    // The caller's document (kept as the version's original) is not changed.
    expect(JSON.stringify(document)).toBe(asWritten);
  });

  test('a document that needs no change is imported as the same object, with no warning', async () => {
    const { startImport, getImportStatus } = await import('../lib/db/import-helper');
    const document = { openapi: '3.1.0', info: { title: 'Clean', version: '1.0.0' }, paths: {} };

    const { jobId } = await startImport(input(document));
    const status = await waitForJobEnd(getImportStatus, jobId);

    expect(importerDocuments[0]).toBe(document);
    expect(status.events.filter((e: any) => e.level === 'warn')).toEqual([]);
  });

  test('a document of another kind is not normalised', async () => {
    const { startImport, getImportStatus } = await import('../lib/db/import-helper');
    const document = { arazzo: '1.0.0', components: { schemas: { A: { type: 'integer', default: '1' } } } };

    const { jobId } = await startImport(input(document, 'arazzo'));
    await waitForJobEnd(getImportStatus, jobId);

    expect(importerDocuments[0]).toBe(document);
  });
});
