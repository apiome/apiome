'use client';

/**
 * The parts of the **Contracts** landing (SCT-6.1, #7403): the contracts table and its row menu,
 * the "Start something" entry points, the command dialog an action with no screen yet opens, and
 * **The same, from anywhere**. Built to `docs/mockups/contract-testing/overview.html`; the table and
 * entry points wear the landing classes (`ctx-`, `ppx__`) the sibling area already defines in
 * `globals.css`, plus a few `ctl-` classes of their own.
 */

import * as React from 'react';
import Link from 'next/link';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import { Ellipsis, Terminal } from 'lucide-react';
import {
  Badge,
  Button,
  CommandBlock,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  SkeletonTableRows,
} from '@/app/components/ui';
import { contractRoute } from '@lib/contracts-detail';
import {
  CHECK_COMMAND,
  LIST_COMMAND,
  TEST_COMMAND,
  TRACE_COMMAND,
  WAYS_IN,
  contractSubline,
  formatRunWhen,
  policyText,
  rowCommands,
  verdictText,
  type ContractRow,
  type WayIn,
} from '@lib/contracts-overview';

/** The column widths the loading rows draw, matching the table's seven columns. */
const SKELETON_COLUMNS = ['30%', '8rem', '10rem', '8rem', '7rem', '7rem', ''] as const;

/** An action with no screen yet, opened as its command. */
export interface CommandRequest {
  title: string;
  description: string;
  command: string;
}

/**
 * The dialog an action with no screen yet opens: what to run, and where.
 *
 * @param props - The action, and how to close.
 * @returns The dialog.
 */
export function CommandDialog({ request, onClose }: { request: CommandRequest | null; onClose: () => void }) {
  return (
    <Dialog open={request !== null} onOpenChange={(open) => !open && onClose()}>
      {request ? (
        <DialogContent data-testid="ctl-command-dialog">
          <DialogHeader>
            <DialogTitle>{request.title}</DialogTitle>
            <DialogDescription>{request.description}</DialogDescription>
          </DialogHeader>
          <DialogBody>
            <p className="ctx-dialog__lead">
              Run this from your build or a terminal signed in to this workspace with{' '}
              <span className="ppx__mono">apiome login</span>:
            </p>
            <CommandBlock
              title="Command"
              headingLevel={4}
              surfaces={[{ id: 'apiome', label: 'apiome', text: request.command }]}
              data-testid="ctl-command"
            />
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" onClick={onClose}>
              Close
            </Button>
          </DialogFooter>
        </DialogContent>
      ) : null}
    </Dialog>
  );
}

/**
 * One row's ⋯ menu: each action opens its `apiome contract` command until its screen ships.
 *
 * @param props - The contract, whether the viewer may write, and what opening a command does.
 * @returns The menu.
 */
function RowMenu({
  row,
  canWrite,
  onCommand,
}: {
  row: ContractRow;
  canWrite: boolean;
  onCommand: (request: CommandRequest) => void;
}) {
  const items = rowCommands(row.slug).filter((item) => canWrite || !item.writes);
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <Button
          variant="ghost"
          size="sm"
          className="ctx-row-menu"
          aria-label={`Actions for ${row.name}`}
          data-testid={`ctl-row-menu-${row.slug}`}
        >
          <Ellipsis aria-hidden />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content className="tnt-menu" sideOffset={4} align="end">
          {items.map((item) =>
            item.route ? (
              <DropdownMenu.Item key={item.id} asChild className="tnt-menu__item" data-testid={`ctl-row-${item.id}`}>
                <Link href={item.route}>{item.label}</Link>
              </DropdownMenu.Item>
            ) : (
              <DropdownMenu.Item
                key={item.id}
                className="tnt-menu__item"
                data-testid={`ctl-row-${item.id}`}
                onSelect={() =>
                  onCommand({ title: `${item.label}: ${row.name}`, description: item.description, command: item.command })
                }
              >
                {item.label}
              </DropdownMenu.Item>
            ),
          )}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  );
}

/**
 * The contracts table: contract, project, the versions it is checked against, last run, verdict and
 * owner. Loading draws skeleton rows, never a spinner (DESIGN.md §8).
 *
 * @param props - The rows (`null` while they load), whether the viewer may write, and what opening
 *   a command does.
 * @returns The table.
 */
export function ContractsTable({
  rows,
  canWrite,
  onCommand,
}: {
  rows: ContractRow[] | null;
  canWrite: boolean;
  onCommand: (request: CommandRequest) => void;
}) {
  return (
    <div className="ppx__table-wrap">
      <table className="ppx__table ctx-table" data-testid="ctl-contracts-table">
        <caption className="sr-only">Contracts, by handle</caption>
        <thead>
          <tr>
            <th scope="col">Contract</th>
            <th scope="col">Project</th>
            <th scope="col">Checked against</th>
            <th scope="col">Last run</th>
            <th scope="col">Verdict</th>
            <th scope="col">Owner</th>
            <th scope="col">
              <span className="sr-only">Actions</span>
            </th>
          </tr>
        </thead>
        {rows === null ? (
          <SkeletonTableRows columns={SKELETON_COLUMNS} data-testid="ctl-skeleton" />
        ) : (
          <tbody>
            {rows.map((row) => {
              const verdict = verdictText(row.latest_verdict);
              return (
                <tr key={row.id} data-testid={`ctl-row-${row.slug}`}>
                  <th scope="row" className="ctl-contract-cell">
                    <Link className="ctl-contract__name ctl-contract__link" href={contractRoute(row.slug)} data-testid={`ctl-open-${row.slug}`}>
                      {row.name}
                    </Link>
                    <span className="ppx__muted ctl-contract__sub">{contractSubline(row)}</span>
                  </th>
                  <td>
                    {row.binding === 'project-deleted' || row.project?.deleted ? (
                      <span className="ppx__muted" title="The project this contract was bound to is deleted">
                        Deleted project
                      </span>
                    ) : (
                      (row.project?.name ?? '—')
                    )}
                  </td>
                  <td>{policyText(row.version_policy)}</td>
                  <td className="ppx__when">{formatRunWhen(row.latest_run?.finished_at)}</td>
                  <td>
                    <Badge status={verdict.status} dot>
                      {verdict.label}
                    </Badge>
                  </td>
                  <td>{row.owner_team?.name ?? <span className="ppx__muted">—</span>}</td>
                  <td className="ctx-actions-cell">
                    <RowMenu row={row} canWrite={canWrite} onCommand={onCommand} />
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

/**
 * One entry point: a link to its screen once it ships, a button that opens its command until then.
 *
 * @param props - The entry point, and what opening a command does.
 * @returns The row.
 */
function Way({ way, onCommand }: { way: WayIn; onCommand: (request: CommandRequest) => void }) {
  const body = (
    <>
      <span className="ctx-way__icon" aria-hidden>
        <Terminal />
      </span>
      <span className="ctx-way__text">
        <span className="ctx-way__title">{way.title}</span>
        <span className="ctx-way__desc">{way.description}</span>
      </span>
    </>
  );
  if (way.route) {
    return (
      <Link className="ctx-way" href={way.route} data-testid={`ctl-way-${way.id}`}>
        {body}
      </Link>
    );
  }
  return (
    <button
      type="button"
      className="ctx-way"
      data-testid={`ctl-way-${way.id}`}
      onClick={() => onCommand({ title: way.title, description: way.description, command: way.command ?? '' })}
    >
      {body}
    </button>
  );
}

/**
 * "Start something", grouped by who is asking: someone with a payload, someone who wants to keep it
 * working, the pipeline owner.
 *
 * @param props - The groups to draw (a read-only role sees no write entries), and what opening a
 *   command does.
 * @returns The groups.
 */
export function WaysIn({
  canWrite,
  onCommand,
}: {
  canWrite: boolean;
  onCommand: (request: CommandRequest) => void;
}) {
  const groups = WAYS_IN.filter((group) => canWrite || group.id !== 'keep');
  return (
    <div className="ctx-ways" data-testid="ctl-ways">
      {groups.map((group) => (
        <section key={group.id} className="ctx-ways__group" aria-labelledby={`ctl-ways-${group.id}`}>
          <h3 className="ctx-ways__caption" id={`ctl-ways-${group.id}`}>
            {group.title}
          </h3>
          {group.ways.map((way) => (
            <Way key={way.id} way={way} onCommand={onCommand} />
          ))}
        </section>
      ))}
    </div>
  );
}

/**
 * **The same, from anywhere**: every way into the area as a command, the GitHub Action step and
 * the REST read behind the table.
 *
 * @returns The command block.
 */
export function SameFromAnywhere() {
  return (
    <CommandBlock
      title="The same, from anywhere"
      headingLevel={2}
      data-testid="ctl-cli"
      footnote="Replace {tenant} with your workspace’s handle. The CLI reads it from apiome login."
      surfaces={[
        {
          id: 'apiome',
          label: 'apiome',
          text: [CHECK_COMMAND, TEST_COMMAND, TRACE_COMMAND, LIST_COMMAND].join('\n'),
        },
        {
          id: 'action',
          label: 'GitHub Action',
          text: [
            '- uses: apiome/apiome/contract-action@main',
            '  with:',
            '    path: contracts',
            '    api-key: ${{ secrets.APIOME_CONTRACTS_KEY }}',
            '    tenant: {tenant}',
          ].join('\n'),
        },
        { id: 'rest', label: 'REST', text: 'GET /v1/tenants/{tenant}/contracts' },
      ]}
    />
  );
}
