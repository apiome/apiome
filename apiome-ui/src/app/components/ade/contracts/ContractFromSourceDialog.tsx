'use client';

/**
 * Create cases from what you already have — SCT-3.6 (#7390).
 *
 * The review dialog of a contract's **Add cases** flow, in two steps. First pick a source — the
 * spec's examples, a HAR file, a mock capture session, a Test bench suite, or the Try-it call that opened the dialog —
 * and **Find cases** asks REST for candidate cases. Each comes back redacted, resolved to an
 * operation and checked against the contract's bound version; the second step lists them with their
 * verdicts, ticks the ones that pass and are not in the contract yet, and says what was skipped and
 * why. **Change source** goes back. Nothing is saved until **Add cases** sends the ticked ones.
 */

import * as React from 'react';

import { Badge } from '@/app/components/ui/Badge';
import { Button } from '@/app/components/ui/Button';
import { Checkbox } from '@/app/components/ui/Checkbox';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/app/components/ui/Dialog';
import { FormField } from '@/app/components/ui/FormField';
import { Input } from '@/app/components/ui/Input';
import { MethodChip } from '@/app/components/ui/MethodChip';
import { Segmented, SegmentedItem } from '@/app/components/ui/Segmented';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/app/components/ui/Select';
import { useReturnFocus } from '@/app/components/dialogs/useReturnFocus';

import {
  SEED_SOURCES,
  candidateName,
  candidateNotes,
  candidateProblem,
  candidateSchema,
  counted,
  defaultSelection,
  listCaptureSessions,
  listSchemas,
  listSuites,
  requestBlocker,
  requestReview,
  reviewHeadline,
  saveBlocker,
  saveCandidates,
  statusFilterProblem,
  type CaptureSessionOption,
  type SeedCandidate,
  type SeedReview,
  type SeedSaved,
  type SeedSource,
  type SeedVerdict,
  type SuiteOption,
} from '@lib/contracts-from-source';

export interface ContractFromSourceDialogProps {
  /** Whether the dialog is showing. Mount it with a fresh `key` per open so it starts over. */
  open: boolean;
  /** Called with the open state. */
  onOpenChange: (open: boolean) => void;
  /** The contract's handle. */
  contractSlug: string;
  /** The contract's name, for the title. */
  contractName?: string | null;
  /** The handle of the project the contract is bound to (its capture sessions are offered). */
  projectSlug: string;
  /** The version the contract's policy names, whose schemas are suggested for a suite (default: the latest). */
  versionLabel?: string;
  /** The source shown first (default: spec examples). */
  initialSource?: SeedSource;
  /**
   * The exchange JSON of a Try-it or mock try-out call
   * ({@link import('@lib/contracts-from-source').tryItExchange}). The **Try-it call** source is
   * offered only with it.
   */
  tryItCall?: string;
  /** A review to show without fetching (fixtures and tests). */
  initialReview?: SeedReview;
  /** Called after the ticked cases were saved. */
  onSaved?: (result: SeedSaved) => void;
}

const FIELD = 'contract-from-source';

const VERDICT_TONE: Record<SeedVerdict, 'ok' | 'danger' | 'neutral'> = {
  passed: 'ok',
  failed: 'danger',
  unchecked: 'neutral',
};

/**
 * Render the dialog. See {@link ContractFromSourceDialogProps}.
 *
 * @returns The dialog.
 */
export function ContractFromSourceDialog({
  open,
  onOpenChange,
  contractSlug,
  contractName,
  projectSlug,
  versionLabel,
  initialSource = 'examples',
  tryItCall,
  initialReview,
  onSaved,
}: ContractFromSourceDialogProps) {
  const [source, setSource] = React.useState<SeedSource>(initialReview?.source ?? initialSource);
  const [file, setFile] = React.useState<File | null>(null);
  const [urls, setUrls] = React.useState('');
  const [methods, setMethods] = React.useState('');
  const [statuses, setStatuses] = React.useState('');
  const [sessions, setSessions] = React.useState<CaptureSessionOption[] | null>(null);
  const [session, setSession] = React.useState('');
  const [suites, setSuites] = React.useState<SuiteOption[] | null>(null);
  const [suite, setSuite] = React.useState('');
  const [schemas, setSchemas] = React.useState<string[]>([]);
  const [schema, setSchema] = React.useState('');
  const [review, setReview] = React.useState<SeedReview | null>(initialReview ?? null);
  const [picked, setPicked] = React.useState<number[]>(initialReview ? defaultSelection(initialReview) : []);
  const [consumerReading, setConsumerReading] = React.useState(true);
  const [finding, setFinding] = React.useState(false);
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const [saved, setSaved] = React.useState<SeedSaved | null>(null);
  const returnFocus = useReturnFocus(open);

  // The capture sessions are listed the first time that source is opened.
  React.useEffect(() => {
    if (!open || source !== 'capture' || sessions !== null) return;
    let cancelled = false;
    listCaptureSessions(projectSlug)
      .then((found) => {
        if (!cancelled) setSessions(found);
      })
      .catch((caught) => {
        if (cancelled) return;
        setSessions([]);
        setError(caught instanceof Error ? caught.message : 'The capture sessions could not be listed.');
      });
    return () => {
      cancelled = true;
    };
  }, [open, source, sessions, projectSlug]);

  // So are the suites, and the schemas one can be checked against, while there is a suite to choose.
  const reviewed = review !== null;
  React.useEffect(() => {
    if (!open || source !== 'suite' || reviewed || suites !== null) return;
    let cancelled = false;
    listSuites(projectSlug)
      .then((found) => {
        if (!cancelled) setSuites(found);
      })
      .catch((caught) => {
        if (cancelled) return;
        setSuites([]);
        setError(caught instanceof Error ? caught.message : 'The suites could not be listed.');
      });
    return () => {
      cancelled = true;
    };
  }, [open, source, reviewed, suites, projectSlug]);
  React.useEffect(() => {
    if (!open || source !== 'suite' || reviewed) return;
    let cancelled = false;
    void listSchemas(projectSlug, versionLabel || 'latest').then((found) => {
      if (!cancelled) setSchemas(found);
    });
    return () => {
      cancelled = true;
    };
  }, [open, source, reviewed, projectSlug, versionLabel]);

  const busy = finding || saving;
  const request = {
    source,
    urls,
    methods,
    statuses,
    session,
    suite,
    schema,
    body: source === 'har' ? (file ?? undefined) : source === 'tryit' ? tryItCall : undefined,
  };
  const findBlocker = busy ? 'Wait for the request to finish' : (requestBlocker(request) ?? undefined);
  const addBlocker = saveBlocker(picked.length, busy);
  const offered = SEED_SOURCES.filter((option) => option.id !== 'tryit' || Boolean(tryItCall));
  /** Step one (choose a source and find cases) until a review arrives; step two is the review. */
  const choosing = !saved && !review;
  const needsConsumer = Boolean(review?.reading.from_field_usage && review.reading.contract_mode !== 'consumer');

  const changeSource = (next: SeedSource) => {
    setSource(next);
    setReview(null);
    setPicked([]);
    setError(null);
  };

  const handleFind = async () => {
    setFinding(true);
    setError(null);
    try {
      const next = await requestReview(contractSlug, request);
      setReview(next);
      setPicked(defaultSelection(next));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'The cases could not be read.');
    } finally {
      setFinding(false);
    }
  };

  const handleSave = async () => {
    if (!review) return;
    setSaving(true);
    setError(null);
    try {
      const result = await saveCandidates(contractSlug, review, picked, {
        consumerReading: needsConsumer && consumerReading,
      });
      setSaved(result);
      onSaved?.(result);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'The cases could not be saved.');
    } finally {
      setSaving(false);
    }
  };

  const toggle = (index: number, on: boolean) =>
    setPicked((current) => (on ? [...current.filter((item) => item !== index), index] : current.filter((item) => item !== index)));

  return (
    <Dialog open={open} onOpenChange={(next) => (!busy ? onOpenChange(next) : undefined)}>
      <DialogContent size="xl" onCloseAutoFocus={returnFocus} data-testid="contract-from-source-dialog">
        <DialogHeader>
          <DialogTitle>Add cases from what you already have{contractName ? ` — ${contractName}` : ''}</DialogTitle>
          <DialogDescription>
            Find candidate cases, review each one with its verdict, then add the ones you keep. Nothing is saved until
            you add them.
          </DialogDescription>
        </DialogHeader>

        <div className="cfs-body">
          {choosing ? (
            <div className="cfs-source">
              <span className="hive-label" id={`${FIELD}-source-label`}>
                Source
              </span>
              <Segmented
                value={source}
                onValueChange={(value) => changeSource(value as SeedSource)}
                aria-labelledby={`${FIELD}-source-label`}
                size="sm"
                data-testid="contract-from-source-source"
              >
                {offered.map((option) => (
                  <SegmentedItem
                    key={option.id}
                    value={option.id}
                    disabled={busy}
                    title={busy ? 'Wait for the request to finish' : undefined}
                  >
                    {option.label}
                  </SegmentedItem>
                ))}
              </Segmented>
              <p className="cid-note">{SEED_SOURCES.find((option) => option.id === source)?.hint}</p>
            </div>
          ) : null}

          {choosing && source === 'har' ? (
            <div className="cfs-options">
              <FormField label="HAR file" htmlFor={`${FIELD}-file`} required>
                <Input
                  id={`${FIELD}-file`}
                  type="file"
                  accept=".har,.json,application/json"
                  disabled={busy}
                  title={busy ? 'Wait for the request to finish' : undefined}
                  onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                  data-testid="contract-from-source-file"
                />
              </FormField>
              <div className="cfs-filters">
                <FormField label="URL contains" htmlFor={`${FIELD}-urls`} helperText="A part of the URL, or a pattern with *.">
                  <Input
                    id={`${FIELD}-urls`}
                    value={urls}
                    placeholder="https://api.example.com/v1/*"
                    onChange={(event) => setUrls(event.target.value)}
                    data-testid="contract-from-source-urls"
                  />
                </FormField>
                <FormField label="Methods" htmlFor={`${FIELD}-methods`} helperText="For example GET, POST.">
                  <Input
                    id={`${FIELD}-methods`}
                    value={methods}
                    placeholder="GET, POST"
                    onChange={(event) => setMethods(event.target.value)}
                    data-testid="contract-from-source-methods"
                  />
                </FormField>
                <FormField
                  label="Statuses"
                  htmlFor={`${FIELD}-statuses`}
                  helperText="Codes or classes: 200, 2xx."
                  error={statusFilterProblem(statuses) ?? undefined}
                >
                  <Input
                    id={`${FIELD}-statuses`}
                    value={statuses}
                    placeholder="2xx, 404"
                    onChange={(event) => setStatuses(event.target.value)}
                    data-testid="contract-from-source-statuses"
                  />
                </FormField>
              </div>
            </div>
          ) : null}

          {choosing && source === 'capture' ? (
            <div className="cfs-options">
              <FormField
                label="Capture session"
                htmlFor={`${FIELD}-session`}
                required
                helperText={
                  sessions !== null && sessions.length === 0
                    ? `No consumer has a live capture session on the mock of ${projectSlug}.`
                    : 'The consumer, its version, the mocked version and the calls recorded.'
                }
              >
                <Select value={session} onValueChange={setSession} disabled={busy || !sessions?.length}>
                  <SelectTrigger
                    id={`${FIELD}-session`}
                    title={
                      busy
                        ? 'Wait for the request to finish'
                        : !sessions?.length
                          ? 'There is no capture session to choose'
                          : undefined
                    }
                    data-testid="contract-from-source-session"
                  >
                    <SelectValue placeholder={sessions === null ? 'Loading sessions…' : 'Choose a session'} />
                  </SelectTrigger>
                  <SelectContent>
                    {(sessions ?? []).map((option) => (
                      <SelectItem key={option.id} value={option.id}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </FormField>
            </div>
          ) : null}

          {choosing && source === 'suite' ? (
            <div className="cfs-options">
              <FormField
                label="Suite"
                htmlFor={`${FIELD}-suite`}
                required
                helperText={
                  suites !== null && suites.length === 0
                    ? 'This workspace has no Test bench suites.'
                    : 'A suite on another project, a Catalog item or a registry type cannot be brought. The review says so.'
                }
              >
                <Select value={suite} onValueChange={setSuite} disabled={busy || !suites?.length}>
                  <SelectTrigger
                    id={`${FIELD}-suite`}
                    title={
                      busy ? 'Wait for the request to finish' : !suites?.length ? 'There is no suite to choose' : undefined
                    }
                    data-testid="contract-from-source-suite"
                  >
                    <SelectValue placeholder={suites === null ? 'Loading suites…' : 'Choose a suite'} />
                  </SelectTrigger>
                  <SelectContent>
                    {(suites ?? []).map((option) => (
                      <SelectItem key={option.id} value={option.id}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </FormField>
              <FormField
                label="Schema"
                htmlFor={`${FIELD}-schema`}
                helperText="Needed when the suite names no schema. Leave it empty to use the suite’s own."
              >
                <Input
                  id={`${FIELD}-schema`}
                  value={schema}
                  list={`${FIELD}-schemas`}
                  disabled={busy}
                  title={busy ? 'Wait for the request to finish' : undefined}
                  placeholder="Order"
                  onChange={(event) => setSchema(event.target.value)}
                  data-testid="contract-from-source-schema"
                />
                <datalist id={`${FIELD}-schemas`}>
                  {schemas.map((name) => (
                    <option key={name} value={name} />
                  ))}
                </datalist>
              </FormField>
            </div>
          ) : null}

          {choosing ? (
            <div className="cfs-find">
              <Button
                variant="primary"
                disabled={Boolean(findBlocker)}
                title={findBlocker}
                onClick={() => void handleFind()}
                data-testid="contract-from-source-find"
              >
                {finding ? 'Finding cases…' : 'Find cases'}
              </Button>
              {finding ? (
                <span className="cfs-status" role="status">
                  Reading the source and checking each case…
                </span>
              ) : null}
            </div>
          ) : null}

          {review && !saved ? (
            <div className="cfs-find">
              <span className="hive-label">Source: {SEED_SOURCES.find((option) => option.id === source)?.label}</span>
              <Button
                variant="outline"
                size="sm"
                disabled={busy}
                title={busy ? 'Wait for the request to finish' : undefined}
                onClick={() => changeSource(source)}
                data-testid="contract-from-source-change"
              >
                Change source
              </Button>
            </div>
          ) : null}

          {review && !saved ? (
            <ReviewView
              review={review}
              picked={picked}
              busy={busy}
              onToggle={toggle}
              onPickAll={(on) => setPicked(on ? review.candidates.map((candidate) => candidate.index) : [])}
            />
          ) : null}

          {review && !saved && needsConsumer ? (
            <label className="cfs-reading" htmlFor={`${FIELD}-consumer`}>
              <Checkbox
                id={`${FIELD}-consumer`}
                checked={consumerReading}
                disabled={busy}
                title={busy ? 'Wait for the request to finish' : undefined}
                onCheckedChange={(value) => setConsumerReading(value === true)}
                data-testid="contract-from-source-consumer"
              />
              <span>
                Set this contract’s reading to <strong>consumer</strong>. These responses hold only the fields the
                consumer read, and a provider reading would fail them.
              </span>
            </label>
          ) : null}

          {saved ? (
            <p className="cfs-done" role="status" data-testid="contract-from-source-saved">
              Added {counted(saved.added, 'case')} to the contract
              {saved.modeChanged ? ' and set its reading to consumer' : ''}.
            </p>
          ) : null}

          {error ? (
            <div className="cid-refresh__error" role="alert" data-testid="contract-from-source-error">
              {error}
            </div>
          ) : null}
        </div>

        <DialogFooter>
          <Button
            variant="outline"
            disabled={busy}
            title={busy ? 'Wait for the request to finish' : undefined}
            onClick={() => onOpenChange(false)}
          >
            {saved ? 'Close' : 'Cancel'}
          </Button>
          {review && !saved ? (
            <Button
              variant="primary"
              disabled={Boolean(addBlocker)}
              title={addBlocker}
              onClick={() => void handleSave()}
              data-testid="contract-from-source-add"
            >
              {saving ? 'Adding…' : `Add ${counted(picked.length, 'case')}`}
            </Button>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * The review: the headline, what was skipped, the notes and one row per candidate.
 *
 * @param props.review - The review.
 * @param props.picked - The ticked candidates.
 * @param props.busy - A request is running (the boxes are disabled).
 * @param props.onToggle - Tick or untick one candidate.
 * @param props.onPickAll - Tick or untick every candidate.
 * @returns The review view.
 */
function ReviewView({
  review,
  picked,
  busy,
  onToggle,
  onPickAll,
}: {
  review: SeedReview;
  picked: readonly number[];
  busy: boolean;
  onToggle: (index: number, on: boolean) => void;
  onPickAll: (on: boolean) => void;
}) {
  const all = review.candidates.length > 0 && picked.length === review.candidates.length;
  const waiting = busy ? 'Wait for the request to finish' : undefined;
  return (
    <section className="cfs-review" aria-label="Candidate cases" data-testid="contract-from-source-review">
      <p className="cfs-headline" data-testid="contract-from-source-headline">
        {reviewHeadline(review)}
      </p>
      <p className="cid-note">
        Checked against {review.reference ?? 'the bound version'}
        {review.version?.version_label ? ` (${review.version.version_label})` : ''}, read as a {review.reading.mode}{' '}
        reads a {review.source === 'suite' ? 'payload' : 'response'}.
      </p>

      {review.summary.skipped.length ? (
        <ul className="cfs-skipped" aria-label="Not kept" data-testid="contract-from-source-skipped">
          {review.summary.skipped.map((row) => (
            <li key={row.reason} className="cfs-skipped__row">
              <span className="cfs-skipped__count">{counted(row.count, 'skipped', 'skipped')}</span>
              <span>{row.message}</span>
            </li>
          ))}
        </ul>
      ) : null}

      {review.notes.map((note) => (
        <p key={note} className="cid-note">
          {note}
        </p>
      ))}

      {review.candidates.length ? (
        <div className="cfs-table-wrap">
          <table className="cfs-table" data-testid="contract-from-source-candidates">
            <caption className="cfs-caption">
              {counted(picked.length, 'case')} of {review.candidates.length} ticked
            </caption>
            <thead>
              <tr>
                <th scope="col" className="cfs-table__check">
                  <Checkbox
                    checked={all ? true : picked.length ? 'indeterminate' : false}
                    disabled={busy}
                    title={waiting}
                    aria-label="Tick every case"
                    onCheckedChange={(value) => onPickAll(value === true)}
                    data-testid="contract-from-source-all"
                  />
                </th>
                <th scope="col">Case</th>
                <th scope="col">{review.source === 'suite' ? 'Schema' : 'Operation'}</th>
                <th scope="col">Verdict</th>
              </tr>
            </thead>
            <tbody>
              {review.candidates.map((candidate) => (
                <CandidateRow
                  key={candidate.index}
                  candidate={candidate}
                  checked={picked.includes(candidate.index)}
                  busy={busy}
                  onToggle={onToggle}
                />
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="cfs-status" data-testid="contract-from-source-empty">
          This source gave no case to add.
        </p>
      )}
    </section>
  );
}

/**
 * One candidate: its tick box, name and notes, operation, verdict and first finding.
 *
 * @param props.candidate - The candidate.
 * @param props.checked - Whether it is ticked.
 * @param props.busy - A request is running.
 * @param props.onToggle - Tick or untick it.
 * @returns The table row.
 */
function CandidateRow({
  candidate,
  checked,
  busy,
  onToggle,
}: {
  candidate: SeedCandidate;
  checked: boolean;
  busy: boolean;
  onToggle: (index: number, on: boolean) => void;
}) {
  const problem = candidateProblem(candidate);
  const notes = candidateNotes(candidate);
  const name = candidateName(candidate);
  const schema = candidateSchema(candidate);
  const id = `${FIELD}-case-${candidate.index}`;
  return (
    <tr data-testid={`contract-from-source-row-${candidate.index}`}>
      <td className="cfs-table__check">
        <Checkbox
          id={id}
          checked={checked}
          disabled={busy}
          title={busy ? 'Wait for the request to finish' : undefined}
          aria-label={`Add ${name}`}
          onCheckedChange={(value) => onToggle(candidate.index, value === true)}
        />
      </td>
      <td>
        <label htmlFor={id} className="cfs-case__name">
          {name}
        </label>
        {notes.length ? <span className="cfs-case__notes">{notes.join(' · ')}</span> : null}
      </td>
      <td>
        {candidate.operation ? (
          <span className="cfs-operation">
            <MethodChip method={candidate.operation.method} block={false} />
            <code className="oau-code">{candidate.operation.path}</code>
          </span>
        ) : schema !== null ? (
          <code className="oau-code">{schema}</code>
        ) : (
          <span className="cfs-case__notes">No operation</span>
        )}
      </td>
      <td>
        <Badge variant={VERDICT_TONE[candidate.verdict]}>{candidate.verdict}</Badge>
        {problem ? <span className="cfs-case__problem">{problem}</span> : null}
      </td>
    </tr>
  );
}
