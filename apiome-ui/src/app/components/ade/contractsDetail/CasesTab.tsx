'use client';

/**
 * The **Cases** tab of a contract's page (SCT-6.4, #7406), to
 * `docs/mockups/contract-testing/contract.html`: the contract's cases in order, each with its
 * operation, expectation and last verdict, a switch that enables or disables it, and a ⋯ menu to
 * duplicate, move or delete it. A schema case (SCT-9.8) names its schema there, and the **Kind** box
 * narrows to one kind of case. A case that resolves to no operation in the bound version says why
 * and offers **Pick the operation**.
 *
 * The tab holds only what narrows the table (the search box, the chip, the page) and the row being
 * dragged; the page owns the cases and makes every write. A role that cannot edit sees no drag
 * handles, no switches and no menus.
 */

import * as React from 'react';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { ArrowDown, ArrowUp, Copy, Ellipsis, GripVertical, Plus, Search, Trash2 } from 'lucide-react';
import { Badge, Button, EmptyState, MethodChip, SkeletonTableRows, Switch } from '@/app/components/ui';
import { count } from '@lib/contracts-check-payload';
import {
  CASES_PAGE_SIZE,
  CASE_FILTERS,
  CASE_FILTER_LABEL,
  CASE_KIND_FILTERS,
  CASE_KIND_LABEL,
  filterCases,
  movedOrder,
  type CaseFilter,
  type CaseKindFilter,
  type CaseRow,
} from '@lib/contracts-detail';

/** Props for {@link CasesTab}. */
export interface CasesTabProps {
  /** Every case's row; `null` while the cases load. */
  rows: CaseRow[] | null;
  /** The verdict column's heading, e.g. `Last verdict · 3.1.0`. */
  verdictHeading: string;
  /** A note when the newest run checked an older revision, or `null`. */
  staleNote: string | null;
  /** The version label a case failed to resolve in, for the reason's wording. */
  boundVersion: string | null;
  /** Whether the viewer may edit the cases. */
  canEdit: boolean;
  /** The case a write is in flight for, or `null`. */
  busyCase: string | null;
  /** Open the editor on a case; `pickOperation` puts the cursor in the operation box. */
  onOpen: (id: string, pickOperation?: boolean) => void;
  /** Open the editor on a new case. */
  onAdd: () => void;
  onToggle: (id: string, enabled: boolean) => void;
  onDuplicate: (id: string) => void;
  onDelete: (id: string) => void;
  /** Save a new order: every case id, in order, and the case that moved. */
  onReorder: (order: string[], movedId: string) => void;
}

/** The widths of the skeleton rows, by column. */
const SKELETON = ['1.5rem', '34%', '26%', '4rem', '9rem', '2.5rem', '2rem'];

/**
 * The Cases tab.
 *
 * @param props - The rows, what the viewer may do, and what each action does.
 * @returns The toolbar, the table and its foot.
 */
export function CasesTab(props: CasesTabProps) {
  const { rows, canEdit, busyCase } = props;
  const [search, setSearch] = React.useState('');
  const [filter, setFilter] = React.useState<CaseFilter>('all');
  const [kind, setKind] = React.useState<CaseKindFilter>('all');
  const [page, setPage] = React.useState(0);
  const [dragging, setDragging] = React.useState<string | null>(null);
  const [over, setOver] = React.useState<string | null>(null);

  const shown = React.useMemo(() => (rows ? filterCases(rows, filter, search, kind) : []), [rows, filter, search, kind]);
  const pages = Math.max(1, Math.ceil(shown.length / CASES_PAGE_SIZE));
  const at = Math.min(page, pages - 1);
  const visible = shown.slice(at * CASES_PAGE_SIZE, (at + 1) * CASES_PAGE_SIZE);
  const narrowed = filter !== 'all' || kind !== 'all' || search.trim() !== '';
  const order = (rows ?? []).map((row) => row.item.id);
  // A drop lands where the reader sees it only when every case is in view.
  const draggable = canEdit && !narrowed && rows !== null && rows.length > 1;

  const move = (id: string, to: number) => {
    const next = movedOrder(order, id, to);
    if (next) props.onReorder(next, id);
  };

  if (rows !== null && rows.length === 0) {
    return (
      <EmptyState
        variant="compact"
        titleAs="h2"
        title="No cases yet"
        description="Add one, or save one from the Check page."
        action={
          canEdit ? (
            <Button onClick={props.onAdd} data-testid="ctd-empty-add">
              <Plus aria-hidden />
              Add a case
            </Button>
          ) : undefined
        }
        data-testid="ctd-cases-empty"
      />
    );
  }

  return (
    <section className="ctx-table-wrap" aria-label="Cases" data-testid="ctd-cases">
      <div className="ctx-toolbar ctc-toolbar">
        <div className="ctx-search" role="search">
          <Search className="ctx-search__glyph" aria-hidden />
          <input
            className="ctx-search__input"
            type="search"
            value={search}
            placeholder="Search cases…"
            aria-label="Search cases"
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(0);
            }}
            data-testid="ctd-search"
          />
        </div>
        <div className="ctx-chips" role="group" aria-label="Filter">
          {CASE_FILTERS.map((chip) => (
            <button
              key={chip}
              type="button"
              className="ctx-chip"
              aria-pressed={chip === filter}
              onClick={() => {
                setFilter(chip);
                setPage(0);
              }}
              data-testid={`ctd-chip-${chip}`}
            >
              {CASE_FILTER_LABEL[chip]}
            </button>
          ))}
        </div>
        <select
          className="ppub-select crs-filter"
          aria-label="Kind"
          value={kind}
          onChange={(event) => {
            setKind(event.target.value as CaseKindFilter);
            setPage(0);
          }}
          data-testid="ctd-kind"
        >
          {CASE_KIND_FILTERS.map((option) => (
            <option key={option} value={option}>
              {CASE_KIND_LABEL[option]}
            </option>
          ))}
        </select>
      </div>

      {props.staleNote ? (
        <p className="ctc-view-note" data-testid="ctd-stale">
          {props.staleNote}
        </p>
      ) : null}

      {rows !== null && shown.length === 0 ? (
        <EmptyState
          variant="compact"
          titleAs="h2"
          title="No case matches."
          description="Clear the search and the filters to see every case."
          action={
            <Button
              variant="outline"
              onClick={() => {
                setSearch('');
                setFilter('all');
                setKind('all');
              }}
              data-testid="ctd-clear"
            >
              Clear filters
            </Button>
          }
          data-testid="ctd-no-match"
        />
      ) : (
        <div className="ppx__table-wrap">
          <table className="ppx__table ctx-table" data-testid="ctd-table">
            <caption className="sr-only">Cases, in the order a run checks them</caption>
            <thead>
              <tr>
                {canEdit ? (
                  <th scope="col" className="ctd-grip-cell">
                    <span className="sr-only">Order</span>
                  </th>
                ) : null}
                <th scope="col">Case</th>
                <th scope="col">Operation or schema</th>
                <th scope="col">Expect</th>
                <th scope="col">{props.verdictHeading}</th>
                {canEdit ? <th scope="col">On</th> : null}
                {canEdit ? (
                  <th scope="col">
                    <span className="sr-only">Actions</span>
                  </th>
                ) : null}
              </tr>
            </thead>
            {rows === null ? (
              <SkeletonTableRows columns={canEdit ? SKELETON : SKELETON.slice(1, 5)} data-testid="ctd-skeleton" />
            ) : (
              <tbody>
                {visible.map((row) => (
                  <CaseTableRow
                    key={row.item.id}
                    row={row}
                    index={order.indexOf(row.item.id)}
                    total={order.length}
                    canEdit={canEdit}
                    draggable={draggable}
                    busy={busyCase === row.item.id}
                    boundVersion={props.boundVersion}
                    dropTarget={over === row.item.id && dragging !== null && dragging !== row.item.id}
                    onDragStart={() => setDragging(row.item.id)}
                    onDragOver={() => setOver(row.item.id)}
                    onDragEnd={() => {
                      setDragging(null);
                      setOver(null);
                    }}
                    onDrop={() => {
                      if (dragging) move(dragging, order.indexOf(row.item.id));
                      setDragging(null);
                      setOver(null);
                    }}
                    onMove={(delta) => move(row.item.id, order.indexOf(row.item.id) + delta)}
                    onOpen={props.onOpen}
                    onToggle={props.onToggle}
                    onDuplicate={props.onDuplicate}
                    onDelete={props.onDelete}
                  />
                ))}
              </tbody>
            )}
          </table>
        </div>
      )}

      {rows !== null && shown.length > 0 ? (
        <div className="ctx-table-foot">
          <span className="ppx__meta" data-testid="ctd-count">
            {narrowed || pages > 1 ? `${visible.length} of ${count(rows.length, 'case')}` : count(rows.length, 'case')}
            {canEdit && narrowed ? ' · clear the filters to reorder' : ''}
          </span>
          {pages > 1 ? (
            <div className="ctx-pager">
              <Button size="sm" variant="outline" disabled={at === 0} title={at === 0 ? 'This is the first page' : undefined} onClick={() => setPage(at - 1)}>
                Previous
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={at >= pages - 1}
                title={at >= pages - 1 ? 'This is the last page' : undefined}
                onClick={() => setPage(at + 1)}
              >
                Next
              </Button>
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

/** Props for one row of the table. */
interface CaseTableRowProps {
  row: CaseRow;
  /** The case's place among every case (not among the filtered ones). */
  index: number;
  total: number;
  canEdit: boolean;
  draggable: boolean;
  busy: boolean;
  boundVersion: string | null;
  /** A dragged row is over this one. */
  dropTarget: boolean;
  onDragStart: () => void;
  onDragOver: () => void;
  onDragEnd: () => void;
  onDrop: () => void;
  onMove: (delta: number) => void;
  onOpen: (id: string, pickOperation?: boolean) => void;
  onToggle: (id: string, enabled: boolean) => void;
  onDuplicate: (id: string) => void;
  onDelete: (id: string) => void;
}

/**
 * One case.
 *
 * @param props - The row, where it sits, what the viewer may do and what each action does.
 * @returns The table row.
 */
function CaseTableRow(props: CaseTableRowProps) {
  const { row, canEdit, busy } = props;
  const { item, operation, schema, verdict, unresolved } = row;
  const said = item.kind === 'trace' ? 'workflow trace' : item.kind === 'schema' ? 'payload for a schema' : null;
  return (
    <tr
      className={props.dropTarget ? 'ctd-row ctd-row--drop' : item.enabled ? 'ctd-row' : 'ctd-row ctd-row--off'}
      data-testid={`ctd-row-${item.id}`}
      draggable={props.draggable || undefined}
      onDragStart={
        props.draggable
          ? (event) => {
              event.dataTransfer.effectAllowed = 'move';
              event.dataTransfer.setData('text/plain', item.id);
              props.onDragStart();
            }
          : undefined
      }
      onDragOver={
        props.draggable
          ? (event) => {
              event.preventDefault();
              props.onDragOver();
            }
          : undefined
      }
      onDragEnd={props.draggable ? props.onDragEnd : undefined}
      onDrop={
        props.draggable
          ? (event) => {
              event.preventDefault();
              props.onDrop();
            }
          : undefined
      }
    >
      {canEdit ? (
        <td className="ctd-grip-cell">
          {props.draggable ? <GripVertical className="ctd-grip" aria-hidden data-testid={`ctd-grip-${item.id}`} /> : null}
        </td>
      ) : null}
      <th scope="row" className="ctl-contract-cell">
        <button type="button" className="ctc-link ctd-case-name" onClick={() => props.onOpen(item.id)} data-testid={`ctd-open-${item.id}`}>
          {item.name}
        </button>
        <span className="ppx__muted ctl-contract__sub">
          {said}
          {said && item.tags.length ? ' · ' : null}
          {item.tags.length ? `tags: ${item.tags.join(', ')}` : null}
        </span>
      </th>
      <td>
        {schema !== null ? (
          <span className="ctd-operation" data-testid={`ctd-schema-${item.id}`}>
            <Badge variant="outline">Schema</Badge>
            <span className="ppx__mono">{schema}</span>
          </span>
        ) : operation ? (
          <span className="ctd-operation">
            {operation.method ? <MethodChip method={operation.method} /> : null}
            <span className="ppx__mono">{operation.path || operation.operationId}</span>
          </span>
        ) : (
          <span className="ppx__muted">—</span>
        )}
        {unresolved ? (
          <span className="ctd-unresolved" data-testid={`ctd-unresolved-${item.id}`}>
            {schema !== null ? 'Schema not' : 'No operation'}{props.boundVersion ? ` in ${props.boundVersion}` : ''}: {unresolved}
            {canEdit ? (
              <>
                {' · '}
                <button type="button" className="ctc-link" onClick={() => props.onOpen(item.id, true)} data-testid={`ctd-pick-${item.id}`}>
                  {schema !== null ? 'Pick another schema' : 'Pick the operation'}
                </button>
              </>
            ) : null}
          </span>
        ) : null}
      </td>
      <td>{item.expect === 'invalid' ? <Badge variant="outline">Invalid</Badge> : 'Valid'}</td>
      <td>
        <Badge status={verdict.status} dot data-testid={`ctd-verdict-${item.id}`}>
          {verdict.label}
        </Badge>
      </td>
      {canEdit ? (
        <td>
          <Switch
            aria-label={`${item.name} is enabled`}
            checked={item.enabled}
            disabled={busy}
            onCheckedChange={(checked) => props.onToggle(item.id, checked)}
            data-testid={`ctd-switch-${item.id}`}
          />
        </td>
      ) : null}
      {canEdit ? (
        <td className="ctx-actions-cell">
          <DropdownMenu.Root>
            <DropdownMenu.Trigger asChild>
              <Button variant="ghost" size="sm" className="ctx-row-menu" aria-label={`Actions for ${item.name}`} data-testid={`ctd-menu-${item.id}`}>
                <Ellipsis aria-hidden />
              </Button>
            </DropdownMenu.Trigger>
            <DropdownMenu.Portal>
              <DropdownMenu.Content className="tnt-menu" sideOffset={4} align="end">
                <DropdownMenu.Item className="tnt-menu__item" onSelect={() => props.onDuplicate(item.id)} data-testid={`ctd-duplicate-${item.id}`}>
                  <Copy aria-hidden />
                  Duplicate
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  className="tnt-menu__item"
                  disabled={props.index <= 0}
                  onSelect={() => props.onMove(-1)}
                  data-testid={`ctd-up-${item.id}`}
                >
                  <ArrowUp aria-hidden />
                  Move up
                </DropdownMenu.Item>
                <DropdownMenu.Item
                  className="tnt-menu__item"
                  disabled={props.index >= props.total - 1}
                  onSelect={() => props.onMove(1)}
                  data-testid={`ctd-down-${item.id}`}
                >
                  <ArrowDown aria-hidden />
                  Move down
                </DropdownMenu.Item>
                <DropdownMenu.Separator className="ppx-versions__menu-sep" />
                <DropdownMenu.Item className="tnt-menu__item" onSelect={() => props.onDelete(item.id)} data-testid={`ctd-delete-${item.id}`}>
                  <Trash2 aria-hidden />
                  Delete case
                </DropdownMenu.Item>
              </DropdownMenu.Content>
            </DropdownMenu.Portal>
          </DropdownMenu.Root>
        </td>
      ) : null}
    </tr>
  );
}

export default CasesTab;
