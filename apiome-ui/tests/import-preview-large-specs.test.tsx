/**
 * The import wizard's Preview step on large and malformed specifications (RCU-56, #7860).
 *
 *  1. A 12-schema reference cycle renders, filters and expands within a time budget, and the tree is
 *     not built in List View.
 *  2. A long schema list mounts only the rows near the viewport, and every row can be scrolled to.
 *  3. A `null` property, composition entry or schema does not take the wizard down.
 */

import fs from 'node:fs';
import path from 'node:path';
import React from 'react';
import { fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';

import { PreviewPanel } from '../src/app/components/ade/dashboard/PreviewPanel';
import { analyzeSpecification, type AnalysisResult } from '../src/app/utils/openapi-analyzer';
import * as treeUtils from '../src/app/utils/schema-tree-utils';

jest.mock('@monaco-editor/react', () => ({ __esModule: true, default: () => null }));
jest.mock('../src/app/utils/schema-tree-utils', () => {
  const actual = jest.requireActual('../src/app/utils/schema-tree-utils');
  return {
    ...actual,
    buildSchemaTree: jest.fn(actual.buildSchemaTree),
    buildRelationshipDiagramEdges: jest.fn(actual.buildRelationshipDiagramEdges),
  };
});

const CYCLE_SPEC = fs.readFileSync(path.join(__dirname, 'fixtures/openapi-12-schema-cycle.yaml'), 'utf8');
/** Far above what the interactions take, far below what building the whole tree would. */
const BUDGET_MS = 10_000;

const withSchemas = (schemas: Record<string, unknown>) =>
  ({ document: { openapi: '3.1.0', info: { title: 'Big', version: '1.0.0' }, components: { schemas } } }) as unknown as AnalysisResult;

const expandButtons = (list: HTMLElement) => within(list).getAllByRole('button', { name: 'Expand' });

beforeEach(() => jest.clearAllMocks());
afterEach(() => jest.restoreAllMocks());

describe('Preview of a 12-schema reference cycle', () => {
  it('stays within the time budget, and builds the tree and diagram only where they are shown', async () => {
    const analysis = await analyzeSpecification(CYCLE_SPEC, 'cycle.yaml');
    const start = performance.now();
    render(<PreviewPanel analysis={analysis} />);
    fireEvent.change(screen.getByPlaceholderText('Search by name...'), { target: { value: 'o' } });
    fireEvent.change(screen.getByPlaceholderText('Search by name...'), { target: { value: '' } });
    expect(treeUtils.buildSchemaTree).not.toHaveBeenCalled();
    expect(treeUtils.buildRelationshipDiagramEdges).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('tab', { name: 'Tree View' }));
    const tree = screen.getByRole('group', { name: 'Schema tree' });
    const rows = () => tree.querySelectorAll('[data-windowed-row]').length;
    expect(rows()).toBe(13);

    // Account unfolds into the other eleven; the rest of the tree stays folded, whatever its names.
    fireEvent.click(expandButtons(tree)[0]);
    expect(rows()).toBe(13 + 11);
    fireEvent.click(expandButtons(tree)[0]);
    expect(rows()).toBe(13 + 11 + 10);
    fireEvent.click(within(tree).getAllByRole('button', { name: 'Collapse' })[0]);
    expect(rows()).toBe(13);
    expect(performance.now() - start).toBeLessThan(BUDGET_MS);
  });
});

describe('Preview of a specification with many schemas', () => {
  const COUNT = 2000;
  const many = withSchemas(
    Object.fromEntries(Array.from({ length: COUNT }, (_, i) => [`Schema${i}`, { type: 'object', properties: { id: { type: 'string' } } }]))
  );

  it('mounts only the rows near the viewport, and reaches the last one by scrolling', () => {
    jest.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(400);
    render(<PreviewPanel analysis={many} />);
    const list = screen.getByRole('group', { name: 'Schemas to import' });
    const mounted = () => list.querySelectorAll('[data-windowed-row]').length;
    expect(mounted()).toBeLessThan(60);
    expect(within(list).queryByText(`Schema${COUNT - 1}`)).toBeNull();

    list.scrollTop = COUNT * 40;
    fireEvent.scroll(list);
    expect(within(list).getByText(`Schema${COUNT - 1}`)).toBeInTheDocument();
    expect(mounted()).toBeLessThan(60);

    // A filter that shortens the list under the scrolled viewport still shows its rows.
    fireEvent.change(screen.getByPlaceholderText('Search by name...'), { target: { value: 'schema19' } });
    expect(mounted()).toBeGreaterThan(0);
  });

  it('windows the per-property override tables too', () => {
    jest.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(280);
    render(<PreviewPanel analysis={many} />);
    fireEvent.click(screen.getByRole('button', { name: 'Required field override' }));
    const table = screen.getByRole('group', { name: 'Required field overrides' });
    expect(table.querySelectorAll('tr[data-windowed-row]').length).toBeLessThan(60);
    expect(within(table).getByRole('table')).toHaveAttribute('aria-rowcount', String(COUNT + 1));
  });

  it('mounts every row when the viewport cannot be measured', () => {
    render(<PreviewPanel analysis={withSchemas(Object.fromEntries(Array.from({ length: 70 }, (_, i) => [`S${i}`, {}])))} />);
    const list = screen.getByRole('group', { name: 'Schemas to import' });
    expect(list.querySelectorAll('[data-windowed-row]')).toHaveLength(70);
  });
});

describe('Preview of malformed schemas', () => {
  it('renders null properties, composition entries and schemas', () => {
    render(
      <PreviewPanel
        analysis={withSchemas({
          Broken: {
            description: 'Still shown',
            required: true,
            properties: { gone: null, kept: { type: 'string' }, any: true },
            allOf: [null],
            oneOf: [null],
            anyOf: [null, { properties: { deep: null } }],
          },
          Empty: null,
        })}
      />
    );
    fireEvent.click(screen.getByText('Broken'));
    expect(screen.getByText('Still shown')).toBeInTheDocument();
    expect(screen.getByText('gone')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Empty'));
    fireEvent.click(screen.getByRole('tab', { name: 'Tree View' }));
    expect(screen.getByRole('group', { name: 'Schema tree' })).toHaveTextContent('Empty');
  });
});
