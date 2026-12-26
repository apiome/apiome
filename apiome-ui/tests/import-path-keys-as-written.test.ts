/**
 * @jest-environment node
 *
 * #7687 — an import stores path keys as written. The CLI used to split a query string out of a path
 * key and to merge templates that differ only by parameter name, which lost literal query pairs,
 * whole operations and `$ref` parameters. These tests hold the server's import steps (normalise,
 * extract the paths, build the rows) to the same documents.
 */

import { describe, expect, jest, test } from '@jest/globals';

jest.mock('../lib/db/db', () => ({}));

import { buildPathImportRows, type PathImportRows } from '../lib/db/import-openapi-paths-security';
import { normalizeOpenApiDocument } from '../lib/importers/openapi-document-normalization';
import { extractPaths } from '../src/app/utils/openapi-import';

type Parameter = Record<string, unknown>;

/** A path item with one `get` that declares `parameters`. */
function pathItem(operationId: string, ...parameters: Parameter[]) {
  return { get: { operationId, parameters, responses: { '200': { description: 'OK' } } } };
}

/** Run a document with `paths` through the import's steps, up to the rows it would insert. */
function importRows(paths: Record<string, unknown>): PathImportRows {
  const { document, warnings } = normalizeOpenApiDocument({
    openapi: '3.0.3',
    info: { title: 'Demo', version: '1.0.0' },
    paths,
    components: {
      parameters: {
        Id: { name: 'id', in: 'path', required: true, schema: { type: 'string' } },
        UserIdParam: { name: 'userId', in: 'path', required: true, schema: { type: 'string' } },
        Expand: { name: 'expand', in: 'query', schema: { type: 'string' } },
      },
    },
  });
  expect(warnings).toEqual([]);
  return buildPathImportRows('ver-1', extractPaths(document), new Map());
}

/** What the rows store: each path with its operation ids and its linked `name:in` parameters. */
function stored(rows: PathImportRows) {
  return rows.version_path.map((path) => {
    const operationIds = rows.path_operation.filter((op) => op.version_path_id === path.id).map((op) => op.id);
    const linked = rows.path_operation_parameter_link
      .filter((link) => operationIds.includes(link.path_operation_id))
      .map((link) => rows.shared_path_parameter.find((p) => p.id === link.shared_path_parameter_id));
    return {
      path: path.pathname,
      operations: rows.path_operation_description
        .filter((d) => operationIds.includes(d.path_operation_id))
        .map((d) => d.operation_id),
      parameters: linked.map((p) => `${p?.name}:${p?.in_location}`),
    };
  });
}

const ID_IN_QUERY = { name: 'id', in: 'query', schema: { type: 'string' } };

describe('path keys are imported as written (#7687)', () => {
  test('a literal query pair stays in the path key', () => {
    expect(stored(importRows({ '/items?format=json&id={id}': pathItem('getItem', ID_IN_QUERY) }))).toEqual([
      { path: '/items?format=json&id={id}', operations: ['getItem'], parameters: ['id:query'] },
    ]);
  });

  test('two keys that differ only in a literal value keep both operations', () => {
    const rows = importRows({
      '/items?type=a&id={id}': pathItem('getA', ID_IN_QUERY),
      '/items?type=b&id={id}': pathItem('getB', ID_IN_QUERY),
    });
    expect(stored(rows)).toEqual([
      { path: '/items?type=a&id={id}', operations: ['getA'], parameters: ['id:query'] },
      { path: '/items?type=b&id={id}', operations: ['getB'], parameters: ['id:query'] },
    ]);
  });

  test('a path parameter keeps the template that names it', () => {
    const userId = { name: 'userId', in: 'path', required: true, schema: { type: 'string' } };
    expect(stored(importRows({ '/x?user={userId}&q={q}': pathItem('getX', userId) }))).toEqual([
      { path: '/x?user={userId}&q={q}', operations: ['getX'], parameters: ['userId:path'] },
    ]);
  });

  test('templates that differ only by name stay apart, each with all its $ref parameters', () => {
    const rows = importRows({
      '/users/{id}': pathItem('getUser', { $ref: '#/components/parameters/Id' }),
      '/users/{userId}': pathItem(
        'getUserById',
        { $ref: '#/components/parameters/UserIdParam' },
        { $ref: '#/components/parameters/Expand' },
      ),
    });
    expect(stored(rows)).toEqual([
      { path: '/users/{id}', operations: ['getUser'], parameters: ['id:path'] },
      { path: '/users/{userId}', operations: ['getUserById'], parameters: ['userId:path', 'expand:query'] },
    ]);
  });
});
