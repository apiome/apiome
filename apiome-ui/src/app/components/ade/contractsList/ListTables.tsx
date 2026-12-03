'use client';

/**
 * The tables of the **Contracts** list (SCT-6.3, #7405): the live contracts with their selection
 * boxes, the bulk bar a selection opens, and the Deleted view with **Restore**. Built to
 * `docs/mockups/contract-testing/contracts.html`; the tables wear the landing's `ppx__` / `ctx-` /
 * `ctl-` classes, plus a few `ctc-` classes of their own.
 */

import * as React from 'react';
import Link from 'next/link';
import { Download, Play, Tag, Trash2, Undo2 } from 'lucide-react';
import { Badge, Button, Checkbox, SkeletonTableRows } from '@/app/components/ui';
import { contractSubline, formatRunWhen, policyText, verdictText } from '@lib/contracts-overview';
import { contractRoute } from '@lib/contracts-detail';
import { deletedText, type ListRow } from '@lib/contracts-list';

/** The loading rows of the live table (selection, then its eight columns). */
const LIVE_SKELETON = ['2rem', '26%', '8rem', '10rem', '4rem', '8rem', '7rem', '7rem', '6rem'] as const;

/** The loading rows of the Deleted view. */
const DELETED_SKELETON = ['30%', '10rem', '12rem', '6rem'] as const;

/** What the viewer may do on the list. */
export interface ListAbilities {
  /** `contracts:create`: New contract, Run against…. */
  create: boolean;
  /** `contracts:edit`: Import contract files, Label. */
  edit: boolean;
  /** `contracts:delete`: Delete, Restore. */
  remove: boolean;
}

/**
 * Whether the viewer may select rows: only a role that can act on a selection sees the boxes
 * (the mockup's read-only state has none).
 *
 * @param can - The viewer's abilities.
 * @returns True when any bulk action is theirs.
 */
export function canSelect(can: ListAbilities): boolean {
  return can.create || can.edit || can.remove;
}

/**
 * A row's project cell: its name, or **Project deleted** when the bound project is gone.
 *
 * @param props - The row.
 * @returns The cell's content.
 */
function ProjectCell({ row }: { row: ListRow }) {
  if (row.binding === 'project-deleted' || row.project?.deleted) {
    return (
      <span className="ppx__muted" title="The project this contract was bound to is deleted; the contract is kept">
        Project deleted
      </span>
    );
  }
  return <>{row.project?.name ?? '—'}</>;
}

/**
 * The live contracts table: selection, contract (name over handle), project, the versions it is
 * checked against, cases, last run, verdict, owner and labels. A label filters the list by it.
 *
 * @param props - The rows (`null` while loading), the selection and what changes it, whether the
 *   viewer may select, and what a label does.
 * @returns The table.
 */
export function LiveTable({
  rows,
  selected,
  onSelected,
  selectable,
  onLabel,
}: {
  rows: ListRow[] | null;
  selected: ReadonlySet<string>;
  onSelected: (next: Set<string>) => void;
  selectable: boolean;
  onLabel: (label: string) => void;
}) {
  const all = rows !== null && rows.length > 0 && rows.every((row) => selected.has(row.slug));
  const some = rows !== null && rows.some((row) => selected.has(row.slug));
  const toggle = (slug: string, on: boolean) => {
    const next = new Set(selected);
    if (on) next.add(slug);
    else next.delete(slug);
    onSelected(next);
  };
  const columns = selectable ? LIVE_SKELETON : LIVE_SKELETON.slice(1);
  return (
    <div className="ppx__table-wrap">
      <table className="ppx__table ctx-table" data-testid="ctc-table">
        <caption className="sr-only">Contracts, by handle</caption>
        <thead>
          <tr>
            {selectable ? (
              <th scope="col" className="ctc-select-cell">
                <Checkbox
                  aria-label="Select every contract on this page"
                  checked={all ? true : some ? 'indeterminate' : false}
                  disabled={rows === null || rows.length === 0}
                  onCheckedChange={(value) => onSelected(value === true && rows ? new Set(rows.map((row) => row.slug)) : new Set())}
                  data-testid="ctc-select-all"
                />
              </th>
            ) : null}
            <th scope="col">Contract</th>
            <th scope="col">Project</th>
            <th scope="col">Checked against</th>
            <th scope="col" className="ctc-num">
              Cases
            </th>
            <th scope="col">Last run</th>
            <th scope="col">Verdict</th>
            <th scope="col">Owner</th>
            <th scope="col">Labels</th>
          </tr>
        </thead>
        {rows === null ? (
          <SkeletonTableRows columns={columns} data-testid="ctc-skeleton" />
        ) : (
          <tbody>
            {rows.map((row) => {
              const verdict = verdictText(row.latest_verdict);
              const chosen = selected.has(row.slug);
              return (
                <tr key={row.id} data-testid={`ctc-row-${row.slug}`} aria-selected={selectable ? chosen : undefined}>
                  {selectable ? (
                    <td className="ctc-select-cell">
                      <Checkbox
                        aria-label={`Select ${row.name}`}
                        checked={chosen}
                        onCheckedChange={(value) => toggle(row.slug, value === true)}
                        data-testid={`ctc-select-${row.slug}`}
                      />
                    </td>
                  ) : null}
                  <th scope="row" className="ctl-contract-cell">
                    <Link className="ctl-contract__name ctl-contract__link" href={contractRoute(row.slug)} data-testid={`ctc-open-${row.slug}`}>
                      {row.name}
                    </Link>
                    <span className="ppx__mono ctl-contract__sub" title={contractSubline(row)}>
                      {row.slug}
                    </span>
                  </th>
                  <td>
                    <ProjectCell row={row} />
                  </td>
                  <td>{policyText(row.version_policy)}</td>
                  <td className="ctc-num">{row.revision?.case_count ?? 0}</td>
                  <td className="ppx__when">{formatRunWhen(row.latest_run?.finished_at)}</td>
                  <td>
                    <Badge status={verdict.status} dot>
                      {verdict.label}
                    </Badge>
                  </td>
                  <td>{row.owner_team?.name ?? <span className="ppx__muted">—</span>}</td>
                  <td>
                    {row.labels.length === 0 ? (
                      <span className="ppx__muted">—</span>
                    ) : (
                      <span className="ctc-labels">
                        {row.labels.map((label) => (
                          <button
                            key={label}
                            type="button"
                            className="ctc-label"
                            title={`List the contracts labelled ${label}`}
                            onClick={() => onLabel(label)}
                            data-testid={`ctc-label-${row.slug}-${label}`}
                          >
                            {label}
                          </button>
                        ))}
                      </span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        )}
      </table>
    </div>
  );
}

/** A bulk action. */
export type BulkAction = 'run' | 'label' | 'download' | 'delete';

/**
 * The bar a selection opens: how many are chosen and what can be done with them — only the actions
 * the viewer's role allows.
 *
 * @param props - The count, the viewer's abilities, and what each action does.
 * @returns The bar.
 */
export function BulkBar({
  count,
  can,
  onAction,
  onClear,
}: {
  count: number;
  can: ListAbilities;
  onAction: (action: BulkAction) => void;
  onClear: () => void;
}) {
  return (
    <div className="ctx-toolbar ctc-bulk" role="toolbar" aria-label="With the chosen contracts" data-testid="ctc-bulk">
      <span className="ctc-bulk__count" aria-live="polite">
        {count} selected
      </span>
      {can.create ? (
        <Button size="sm" variant="outline" onClick={() => onAction('run')} data-testid="ctc-bulk-run">
          <Play aria-hidden />
          Run against…
        </Button>
      ) : null}
      {can.edit ? (
        <Button size="sm" variant="outline" onClick={() => onAction('label')} data-testid="ctc-bulk-label">
          <Tag aria-hidden />
          Label
        </Button>
      ) : null}
      <Button size="sm" variant="outline" onClick={() => onAction('download')} data-testid="ctc-bulk-download">
        <Download aria-hidden />
        Download files
      </Button>
      {can.remove ? (
        <Button size="sm" variant="danger-soft" onClick={() => onAction('delete')} data-testid="ctc-bulk-delete">
          <Trash2 aria-hidden />
          Delete
        </Button>
      ) : null}
      <span className="ctx-toolbar__spacer" />
      <Button size="sm" variant="ghost" onClick={onClear} data-testid="ctc-bulk-clear">
        Clear selection
      </Button>
    </div>
  );
}

/**
 * The Deleted view: each deleted contract, its project, when and by whom it was deleted, and
 * **Restore** (hidden for a role without `contracts:delete`).
 *
 * @param props - The rows (`null` while loading), whether the viewer may restore, the one being
 *   restored, and what **Restore** does.
 * @returns The table.
 */
export function DeletedTable({
  rows,
  canRestore,
  restoring,
  onRestore,
}: {
  rows: ListRow[] | null;
  canRestore: boolean;
  restoring: string | null;
  onRestore: (row: ListRow) => void;
}) {
  return (
    <div className="ppx__table-wrap">
      <table className="ppx__table ctx-table" data-testid="ctc-deleted-table">
        <caption className="sr-only">Deleted contracts</caption>
        <thead>
          <tr>
            <th scope="col">Contract</th>
            <th scope="col">Project</th>
            <th scope="col">Deleted</th>
            <th scope="col">
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        {rows === null ? (
          <SkeletonTableRows columns={canRestore ? DELETED_SKELETON : DELETED_SKELETON.slice(0, 3)} data-testid="ctc-skeleton" />
        ) : (
          <tbody>
            {rows.map((row) => (
              <tr key={row.id} data-testid={`ctc-deleted-${row.slug}`}>
                <th scope="row" className="ctl-contract-cell">
                  <b className="ctl-contract__name">{row.name}</b>
                  <span className="ppx__mono ctl-contract__sub">{row.slug}</span>
                </th>
                <td>
                  <ProjectCell row={row} />
                </td>
                <td className="ppx__muted">{deletedText(row)}</td>
                <td className="ctx-actions-cell">
                  {canRestore ? (
                    <Button
                      size="sm"
                      variant="outline"
                      disabled={restoring !== null}
                      title={restoring !== null ? 'Wait for the restore to finish' : undefined}
                      onClick={() => onRestore(row)}
                      data-testid={`ctc-restore-${row.slug}`}
                    >
                      <Undo2 aria-hidden />
                      {restoring === row.id ? 'Restoring…' : 'Restore'}
                    </Button>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        )}
      </table>
    </div>
  );
}
