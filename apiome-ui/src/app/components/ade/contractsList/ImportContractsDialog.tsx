'use client';

/**
 * **Import contract files** (SCT-6.3, #7405) — the list's dialog, deep-linkable at `?import=1`.
 *
 * Drop `.contract.yaml` files (`.yml`, `.json`) or a `.contract.zip` (a contract file with the files
 * its `$file` cases name, as **Download files** and `apiome contract pull --format zip` write it).
 * The file name gives the contract's handle, as `apiome contract push` reads it. Each file is sent to
 * REST's dry run first (`PUT …/file?dry_run=true`) and the table says what importing it would do:
 * **Creates** *n cases*, **Changes** *2 cases added, 1 edited — new revision*, **No change**, or
 * **Refused** with the JSON Pointer of the problem. Nothing is saved until **Import**, which writes
 * only the files that create or change something — a new contract first, then its file, and a
 * changed one with the revision hash the dry run read, so a contract someone else changed since is
 * refused rather than overwritten. A file whose contract would be created needs `contracts:create`.
 */

import * as React from 'react';
import { FileUp } from 'lucide-react';
import {
  Alert,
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
  Input,
} from '@/app/components/ui';
import { count } from '@lib/contracts-check-payload';
import {
  MAX_IMPORT_BYTES,
  MAX_IMPORT_FILES,
  MAX_MESSAGE_LENGTH,
  handleForFile,
  importCommand,
  importSummary,
  importTally,
  settingLines,
  type ImportRow,
} from '@lib/contracts-list';
import { commitImport, failed, planImport } from './listApi';

/** One dropped file with its row. */
interface Dropped {
  file: File;
  row: ImportRow;
}

/**
 * The **Import contract files** dialog.
 *
 * @param props - Whether it is open, whether the viewer may create contracts, how to close, and what
 *   to do once files were imported.
 * @returns The dialog.
 */
export function ImportContractsDialog({
  open,
  canCreate,
  onClose,
  onImported,
}: {
  open: boolean;
  canCreate: boolean;
  onClose: () => void;
  onImported: (notice: string) => void;
}) {
  const [items, setItems] = React.useState<Dropped[]>([]);
  const [message, setMessage] = React.useState('');
  const [over, setOver] = React.useState(false);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [saving, setSaving] = React.useState(false);

  React.useEffect(() => {
    if (!open) return;
    setItems([]);
    setMessage('');
    setProblem(null);
    setSaving(false);
  }, [open]);

  const patch = (file: File, row: Partial<ImportRow>) =>
    setItems((current) => current.map((item) => (item.file === file ? { ...item, row: { ...item.row, ...row } } : item)));

  const add = (list: FileList | null) => {
    const chosen = Array.from(list ?? []);
    setProblem(null);
    if (chosen.length === 0) return;
    if (items.length + chosen.length > MAX_IMPORT_FILES) {
      setProblem(`Import at most ${MAX_IMPORT_FILES} files at a time.`);
      return;
    }
    const next: Dropped[] = chosen.map((file) => {
      const handle = handleForFile(file.name);
      let refused: string | null = 'problem' in handle ? handle.problem : null;
      if (!refused && file.size > MAX_IMPORT_BYTES) refused = 'Over 32 MiB, the most an import reads.';
      if (!refused && items.some((item) => item.row.slug === ('slug' in handle ? handle.slug : null))) {
        refused = 'Another file here is for the same contract.';
      }
      return { file, row: { file: file.name, slug: 'slug' in handle ? handle.slug : null, plan: null, refused } };
    });
    setItems((current) => [...current, ...next]);
    for (const item of next) {
      if (item.row.refused || !item.row.slug) continue;
      const slug = item.row.slug;
      void planImport(slug, item.file).then((answer) => {
        patch(item.file, failed(answer) ? { refused: answer.failure } : { plan: answer });
      });
    }
  };

  /** A row as it reads now: a contract it would create is refused while the role cannot create. */
  const effective = (row: ImportRow): ImportRow =>
    !row.refused && row.plan?.outcome === 'create' && !canCreate && row.saved !== 'saved'
      ? { ...row, refused: 'This would create a contract, and your role cannot create contracts.' }
      : row;
  const rows = items.map((item) => effective(item.row));
  const tally = importTally(rows);
  const done = rows.some((row) => row.saved === 'saved' || row.saved === 'failed');

  const importAll = async () => {
    if (saving || tally.writes.length === 0) return;
    setSaving(true);
    let saved = 0;
    for (const item of items) {
      const row = effective(item.row);
      if (!importSummary(row).writes || !row.plan || !row.slug) continue;
      patch(item.file, { saved: 'pending' });
      const answer = await commitImport(row.slug, item.file, row.plan, message);
      if (failed(answer)) patch(item.file, { saved: 'failed', refused: answer.failure });
      else {
        saved += 1;
        patch(item.file, { saved: 'saved' });
      }
    }
    setSaving(false);
    if (saved > 0) onImported(`Imported ${count(saved, 'contract')}.`);
    if (saved === tally.writes.length) onClose();
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && !saving && onClose()}>
      <DialogContent size="lg" data-testid="ctc-import-dialog">
        <DialogHeader>
          <DialogTitle>Import contract files</DialogTitle>
          <DialogDescription>See what each file creates or changes before anything is saved.</DialogDescription>
        </DialogHeader>
        <DialogBody>
          <div className="ctc-dialog">
            <label
              className={over ? 'ppub-drop ctk-drop--over' : 'ppub-drop'}
              onDragOver={(event) => {
                event.preventDefault();
                setOver(true);
              }}
              onDragLeave={() => setOver(false)}
              onDrop={(event) => {
                event.preventDefault();
                setOver(false);
                add(event.dataTransfer.files);
              }}
            >
              <FileUp className="ppub-drop__glyph" aria-hidden />
              <span className="ppub-drop__title">Drop .contract.yaml files or a .contract.zip, or browse</span>
              <span className="ppub-drop__hint">The file name gives the contract’s handle: checkout.contract.yaml is the contract checkout.</span>
              <input
                className="sr-only"
                type="file"
                multiple
                accept=".yaml,.yml,.json,.zip"
                aria-label="Contract files"
                disabled={saving}
                onChange={(event) => {
                  add(event.target.files);
                  event.target.value = '';
                }}
                data-testid="ctc-import-file"
              />
            </label>
            {problem ? (
              <p className="ppub-hint ppub-hint--danger" role="alert">
                {problem}
              </p>
            ) : null}

            {items.length > 0 ? (
              <div className="ppx__table-wrap">
                <table className="ppx__table ctx-table" data-testid="ctc-import-table">
                  <caption className="sr-only">What each file does</caption>
                  <thead>
                    <tr>
                      <th scope="col">File</th>
                      <th scope="col">Contract</th>
                      <th scope="col">What happens</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map(({ file, row: stored }) => {
                      const row = effective(stored);
                      const summary = importSummary(row);
                      const settings = row.plan && !row.refused ? settingLines(row.plan) : [];
                      return (
                        <tr key={`${file.name}-${file.lastModified}-${file.size}`} data-testid={`ctc-import-row-${row.file}`}>
                          <th scope="row" className="ppx__mono ctc-import__file">
                            {row.file}
                          </th>
                          <td>{row.plan?.contract?.name ?? (row.plan?.create?.name as string | undefined) ?? row.slug ?? '—'}</td>
                          <td>
                            <span className="ctc-import__what">
                              <Badge status={summary.badge.status} dot>
                                {summary.badge.label}
                              </Badge>
                              <span className={row.refused ? 'ctc-import__detail ctc-import__detail--danger' : 'ctc-import__detail'}>
                                {summary.detail}
                              </span>
                            </span>
                            {settings.length > 0 ? (
                              <ul className="ctc-import__settings">
                                {settings.map((line) => (
                                  <li key={line} className="ppx__mono">
                                    {line}
                                  </li>
                                ))}
                              </ul>
                            ) : null}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : null}

            <div className="ppub-field">
              <label className="ppub-field__label" htmlFor="ctc-import-message">
                Revision message
              </label>
              <Input
                id="ctc-import-message"
                value={message}
                maxLength={MAX_MESSAGE_LENGTH}
                placeholder="Imported from a contract file"
                onChange={(event) => setMessage(event.target.value)}
                data-testid="ctc-import-message"
              />
            </div>
            <CommandBlock
              title="The same from your repository"
              headingLevel={3}
              surfaces={[{ id: 'apiome', label: 'apiome', text: importCommand(message) }]}
              data-testid="ctc-import-command"
            />
            {done && rows.some((row) => row.saved === 'failed') ? (
              <Alert variant="warn" role="alert" data-testid="ctc-import-failed">
                Some files could not be imported; each row says why.
              </Alert>
            ) : null}
          </div>
        </DialogBody>
        <DialogFooter>
          {tally.note ? (
            <span className="ctk-why ctk-why--start" id="ctc-import-why" data-testid="ctc-import-note">
              {tally.note}
            </span>
          ) : null}
          <Button variant="outline" disabled={saving} title={saving ? 'Wait for your changes to save' : undefined} onClick={onClose}>
            {done ? 'Close' : 'Cancel'}
          </Button>
          <Button
            disabled={saving || tally.writes.length === 0 || rows.some((row) => !row.refused && !row.plan)}
            aria-describedby={tally.note ? 'ctc-import-why' : undefined}
            onClick={() => void importAll()}
            data-testid="ctc-import-confirm"
          >
            {saving ? 'Importing…' : tally.writes.length > 0 ? `Import ${count(tally.writes.length, 'contract')}` : 'Import'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
