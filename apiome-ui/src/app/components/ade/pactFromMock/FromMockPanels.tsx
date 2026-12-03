'use client';

/**
 * The panels of **Generate a pact from a mock** (PFX-9.3, #7321), built to
 * `docs/mockups/pacts/pact-from-mock.html`:
 *
 * * {@link RecordPanel} — *Point your consumer here*: the set-up snippet, the live counter, stop,
 *   start clean, and a private capture URL for a consumer that cannot add a header;
 * * {@link CapturedCalls} — the grouped table, a reason on every row; a row the pact cannot use
 *   (chaos, off-spec, refused) is listed and cannot be ticked;
 * * {@link StrictnessCard} — the presets over the two axes, the sensitive values, the overrides;
 * * {@link PactSoFar} — the aside: the pair, how much of the spec the consumer uses, and the pact
 *   against the mocked spec.
 *
 * They hold no data of their own beyond a draft being typed: the page owns the state.
 */

import * as React from 'react';
import { CircleCheck, Copy, Link2, Plus, Square, TriangleAlert, X } from 'lucide-react';
import {
  Badge,
  Button,
  Input,
  Label,
  MethodChip,
  Segmented,
  SegmentedItem,
} from '@/app/components/ui';
import {
  MATCHING_HINTS,
  MATCHING_LABELS,
  MATCHING_MODES,
  OVERRIDE_LABELS,
  OVERRIDE_MATCHERS,
  PRESETS,
  STRICTNESS_PRESETS,
  capturedCountLine,
  capturedRows,
  mockedSpecLine,
  overrideProblem,
  presetOf,
  redactionRows,
  refusedSentence,
  setupSnippet,
  statusTone,
  usageSummary,
  type CaptureSession,
  type FieldMode,
  type FieldOverride,
  type GenerateReport,
  type Matching,
  type OverrideMatcher,
  type RecordingPhase,
  type StrictnessPreset,
} from '@lib/pact-from-mock';
import { initials } from '@lib/pact-overview';
import type { CaptureLink } from './fromMockApi';

/** The badge tone of a response status. */
const STATUS_BADGE = { passed: 'ok', warn: 'warn', failed: 'danger' } as const;

// --- recording -------------------------------------------------------------------------------------

/** What {@link RecordPanel} shows and does. */
export interface RecordPanelProps {
  phase: RecordingPhase;
  /** `02:14`, running while it records and frozen after. */
  elapsed: string;
  session: CaptureSession | null;
  mockBaseUrl: string;
  consumer: string;
  consumerVersion: string;
  /** Calls the session held before this recording started (so *Start clean* is offered). */
  earlierCalls: number;
  busy: 'clean' | 'link' | null;
  /** A capture URL just created — shown once. */
  link: CaptureLink | null;
  /** A refusal of *Start clean* or *Create a capture URL*. */
  problem: string | null;
  onStop: () => void;
  onResume: () => void;
  onStartClean: () => void;
  onCreateLink: () => void;
}

/**
 * *Point your consumer here*.
 *
 * @param props - The recording and its actions.
 * @returns The panel.
 */
export function RecordPanel(props: RecordPanelProps) {
  const {
    phase,
    elapsed,
    session,
    mockBaseUrl,
    consumer,
    consumerVersion,
    earlierCalls,
    busy,
    link,
    problem,
  } = props;
  const [copied, setCopied] = React.useState<'snippet' | 'link' | 'failed' | null>(null);
  const snippet = setupSnippet(mockBaseUrl, consumer, consumerVersion);
  const calls = session?.callCount ?? 0;
  const refused = session ? refusedSentence(session) : null;

  const copy = async (what: 'snippet' | 'link', value: string) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(what);
    } catch {
      setCopied('failed');
    }
  };

  return (
    <div className="pfm-record" data-testid="pfm-record">
      <div className="pfm-record__head">
        <span className="pfm-record__title">Point your consumer here</span>
        <span className="pfm-record__counter" role="status" data-testid="pfm-counter">
          {phase === 'recording' ? <span className="pfm-rec" aria-hidden /> : null}
          {phase === 'recording' ? 'Recording for' : 'Stopped after'} {elapsed} · {calls}{' '}
          {calls === 1 ? 'call' : 'calls'}
        </span>
      </div>
      <pre className="pfm-code" aria-label="Recording set-up" data-testid="pfm-snippet">
        {snippet}
      </pre>
      <div className="ppub-row-actions">
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => void copy('snippet', snippet)}
          data-testid="pfm-copy"
        >
          <Copy aria-hidden />
          {copied === 'snippet' ? 'Copied' : 'Copy'}
        </Button>
        {phase === 'recording' ? (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={props.onStop}
            data-testid="pfm-stop"
          >
            <Square aria-hidden />
            Stop recording
          </Button>
        ) : (
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={props.onResume}
            data-testid="pfm-resume"
          >
            Record more
          </Button>
        )}
        <span className="ppub-hint">
          Only calls carrying the header are captured. Others using this mock are untouched.
        </span>
      </div>
      {copied === 'failed' ? (
        <p className="ppub-hint ppub-hint--danger" role="status">
          Could not copy: select the text and copy it.
        </p>
      ) : null}
      {earlierCalls > 0 && session ? (
        <p className="ppub-hint" data-testid="pfm-earlier">
          {consumer} {consumerVersion} already had {earlierCalls} captured{' '}
          {earlierCalls === 1 ? 'call' : 'calls'} when this recording started; they are part of the
          pact.{' '}
          <button
            type="button"
            className="pfm-link"
            onClick={props.onStartClean}
            disabled={busy !== null}
            title={busy !== null ? 'Wait for the current action to finish' : undefined}
            data-testid="pfm-clean"
          >
            {busy === 'clean' ? 'Deleting…' : 'Start clean'}
          </button>{' '}
          deletes every call captured for this version.
        </p>
      ) : null}
      {refused ? (
        <p className="ppub-hint ppub-hint--danger" data-testid="pfm-refused">
          {refused}
        </p>
      ) : null}
      <details className="ppub-more">
        <summary>No way to add a header?</summary>
        <div className="ppub-more__body">
          <p className="ppub-hint">
            Use a private capture URL instead: every call made under it is served by this mock and
            recorded for {consumer} {consumerVersion}. It tags calls only — a private mock still
            needs its API key.
          </p>
          {link ? (
            <>
              <pre className="pfm-code" aria-label="Capture URL" data-testid="pfm-link-url">
                {link.url}
              </pre>
              <div className="ppub-row-actions">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void copy('link', link.url)}
                >
                  <Copy aria-hidden />
                  {copied === 'link' ? 'Copied' : 'Copy the URL'}
                </Button>
                <span className="ppub-hint">
                  Shown once: copy it now.
                  {link.expiresAt
                    ? ` It stops recording on ${new Date(link.expiresAt).toLocaleDateString()}.`
                    : ''}
                </span>
              </div>
            </>
          ) : (
            <div className="ppub-row-actions">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={props.onCreateLink}
                disabled={busy !== null}
                title={busy !== null ? 'Wait for the current action to finish' : undefined}
                data-testid="pfm-create-link"
              >
                <Link2 aria-hidden />
                {busy === 'link' ? 'Creating…' : 'Create a capture URL'}
              </Button>
            </div>
          )}
        </div>
      </details>
      {problem ? (
        <p className="ppub-hint ppub-hint--danger" role="alert" data-testid="pfm-record-problem">
          {problem}
        </p>
      ) : null}
    </div>
  );
}

// --- captured calls --------------------------------------------------------------------------------

/** What {@link CapturedCalls} shows and does. */
export interface CapturedCallsProps {
  /** The section's heading: *Captured calls*, or *Interactions* for scenarios (PFX-9.5). */
  title?: string;
  /** The report, or `null` before the first generation. */
  report: GenerateReport | null;
  /** Whether a generation is running. */
  loading: boolean;
  /** What to say while there is no report. */
  empty: string;
  /** Tick or untick one interaction. */
  onToggle: (interaction: string, include: boolean) => void;
  /** Tick or untick every interaction that can be. */
  onToggleAll: (include: boolean) => void;
}

/**
 * Section 2 — **Captured calls**.
 *
 * @param props - The report and what a tick does.
 * @returns The card.
 */
export function CapturedCalls({
  title = 'Captured calls',
  report,
  loading,
  empty,
  onToggle,
  onToggleAll,
}: CapturedCallsProps) {
  const rows = report ? capturedRows(report) : [];
  const toggleable = rows.filter((row) => row.canToggle);
  const allIncluded = toggleable.length > 0 && toggleable.every((row) => row.included);
  return (
    <section className="ppub-card" aria-labelledby="pfm-step-2" data-testid="pfm-captured">
      <div className="ppub-card__head">
        <h2 className="ppub-card__title" id="pfm-step-2">
          <span className="ppub-step" aria-hidden>
            2
          </span>
          {title}
        </h2>
        <span className="ppub-hint" role="status" data-testid="pfm-captured-count">
          {loading ? 'Reading the calls…' : report ? capturedCountLine(report, rows) : ''}
        </span>
      </div>
      {rows.length ? (
        <div className="ppub-table-wrap">
          <table className="ppub-table" data-testid="pfm-calls">
            <thead>
              <tr>
                <th scope="col">
                  <input
                    type="checkbox"
                    className="pfm-check"
                    checked={allIncluded}
                    disabled={!toggleable.length}
                    onChange={(event) => onToggleAll(event.target.checked)}
                    aria-label="Include every interaction"
                  />
                </th>
                <th scope="col">Request</th>
                <th scope="col">Response</th>
                <th scope="col">Provider state</th>
                <th scope="col" className="ppub-table__num">
                  Calls
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={row.key}
                  className={row.included ? undefined : 'pfm-row--out'}
                  data-testid="pfm-call-row"
                >
                  <td>
                    <input
                      type="checkbox"
                      className="pfm-check"
                      checked={row.included}
                      disabled={!row.canToggle}
                      onChange={(event) =>
                        row.interaction && onToggle(row.interaction, event.target.checked)
                      }
                      aria-label={`Include ${row.method} ${row.path} returning ${row.status}${row.stateTag ? ` (${row.stateTag})` : ''}`}
                    />
                  </td>
                  <td>
                    <div className="pfm-request">
                      <MethodChip method={row.method} />
                      <span className="ppx__mono">{row.path}</span>
                    </div>
                    <div className="pfm-reason" data-testid="pfm-call-reason">
                      {row.reason}
                    </div>
                  </td>
                  <td>
                    {row.status ? (
                      <Badge variant={STATUS_BADGE[statusTone(row.status)]}>{row.status}</Badge>
                    ) : (
                      <span className="ppub-hint">—</span>
                    )}
                  </td>
                  <td>
                    {row.stateTag ? <Badge variant="neutral">{row.stateTag}</Badge> : null}
                    {row.stateName ? <div className="pfm-reason">“{row.stateName}”</div> : null}
                  </td>
                  <td className="ppub-table__num">{row.calls}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="ppub-card__lead" data-testid="pfm-captured-empty">
          {empty}
        </p>
      )}
    </section>
  );
}

// --- strictness ------------------------------------------------------------------------------------

/** What {@link StrictnessCard} shows and does. */
export interface StrictnessCardProps {
  matching: Matching;
  onMatching: (matching: Matching) => void;
  /** Which response fields the pact expects (PFX-9.8). */
  fields: FieldMode;
  onFields: (fields: FieldMode) => void;
  /** Why *Only what was read* cannot be chosen, or `null` when it can ({@link fieldUsageProblem}). */
  fieldUsageProblem: string | null;
  overrides: FieldOverride[];
  onOverrides: (overrides: FieldOverride[]) => void;
  /** The report, for the operations to choose from, the sensitive values and what each override did. */
  report: GenerateReport | null;
}

/**
 * Section 3 — **How strict the pact should be**.
 *
 * @param props - The two axes, the overrides and the report.
 * @returns The card.
 */
export function StrictnessCard({
  matching,
  onMatching,
  fields,
  onFields,
  fieldUsageProblem,
  overrides,
  onOverrides,
  report,
}: StrictnessCardProps) {
  const preset = presetOf(matching, fields);
  const readOnly = report?.interactions.filter((row) => row.fields === 'read').length ?? 0;
  const keptAll = fields === 'read' ? (report?.interactions.length ?? 0) - readOnly : 0;
  const operations = [...new Set((report?.interactions ?? []).map((row) => row.operation))];
  const redactions = report ? redactionRows(report) : [];
  const [adding, setAdding] = React.useState(false);
  const [draft, setDraft] = React.useState<FieldOverride>({
    interaction: '',
    path: '',
    match: 'uuid',
  });
  const [problem, setProblem] = React.useState<string | null>(null);

  const add = () => {
    const next = {
      ...draft,
      interaction: draft.interaction || operations[0] || '',
      path: draft.path.trim(),
    };
    const issue = overrideProblem(next, overrides);
    if (issue) return setProblem(issue);
    onOverrides([
      ...overrides,
      next.match === 'regex'
        ? next
        : { interaction: next.interaction, path: next.path, match: next.match },
    ]);
    setDraft({ interaction: next.interaction, path: '', match: 'uuid' });
    setProblem(null);
    setAdding(false);
  };

  /** What the last generation did with one override. */
  const outcome = (override: FieldOverride): string | null => {
    const row = report?.overrides.find(
      (item) => item.interaction === override.interaction && item.path === override.path,
    );
    if (!row) return null;
    if (row.notApplied.length && !row.appliedTo.length) return `Not applied: ${row.notApplied[0]}`;
    if (row.notApplied.length)
      return `Applied to ${row.appliedTo.length}; not to ${row.notApplied.length}: ${row.notApplied[0]}`;
    return null;
  };

  return (
    <section className="ppub-card" aria-labelledby="pfm-step-3" data-testid="pfm-strictness">
      <div className="ppub-card__head">
        <h2 className="ppub-card__title" id="pfm-step-3">
          <span className="ppub-step" aria-hidden>
            3
          </span>
          How strict the pact should be
        </h2>
        <Segmented
          size="sm"
          aria-label="Preset"
          value={preset ?? ''}
          onValueChange={(value) => {
            const chosen = PRESETS[value as StrictnessPreset];
            onMatching(chosen.matching);
            onFields(chosen.fields);
          }}
          data-testid="pfm-preset"
        >
          {STRICTNESS_PRESETS.map((id) => (
            <SegmentedItem
              key={id}
              value={id}
              disabled={PRESETS[id].fields === 'read' && fieldUsageProblem !== null}
              title={
                PRESETS[id].fields === 'read' && fieldUsageProblem
                  ? fieldUsageProblem
                  : PRESETS[id].hint
              }
            >
              {PRESETS[id].label}
            </SegmentedItem>
          ))}
        </Segmented>
      </div>
      <div className="ppub-grid">
        <div className="ppub-field">
          <span className="ppub-field__label" id="pfm-values-label">
            Values
          </span>
          <Segmented
            size="sm"
            aria-labelledby="pfm-values-label"
            value={matching}
            onValueChange={(value) => onMatching(value as Matching)}
            data-testid="pfm-matching"
          >
            {MATCHING_MODES.map((mode) => (
              <SegmentedItem key={mode} value={mode}>
                {MATCHING_LABELS[mode]}
              </SegmentedItem>
            ))}
          </Segmented>
          <p className="ppub-hint ppx__mono" data-testid="pfm-matching-hint">
            {MATCHING_HINTS[matching]}
          </p>
        </div>
        <div className="ppub-field">
          <span className="ppub-field__label" id="pfm-fields-label">
            Response fields
          </span>
          <Segmented
            size="sm"
            aria-labelledby="pfm-fields-label"
            aria-describedby="pfm-fields-hint"
            value={fieldUsageProblem ? 'all' : fields}
            onValueChange={(value) => onFields(value as FieldMode)}
            data-testid="pfm-fields"
          >
            <SegmentedItem value="read" disabled={fieldUsageProblem !== null}>
              Only what was read
            </SegmentedItem>
            <SegmentedItem value="all">All returned</SegmentedItem>
          </Segmented>
          <p className="ppub-hint" id="pfm-fields-hint" data-testid="pfm-fields-hint">
            {fieldUsageProblem ? (
              <>
                <b>Only what was read</b> is not available:{' '}
                {fieldUsageProblem.charAt(0).toLowerCase() + fieldUsageProblem.slice(1)}
              </>
            ) : fields === 'read' ? (
              keptAll ? (
                `Only the fields the consumer read, from its field-usage reports. ${keptAll} ${
                  keptAll === 1 ? 'interaction has' : 'interactions have'
                } no report and keep every field.`
              ) : (
                'Only the fields the consumer read, from its field-usage reports.'
              )
            ) : (
              `Field-usage reports are in: ${report?.fieldUsage.operations ?? 0} ${
                (report?.fieldUsage.operations ?? 0) === 1 ? 'operation' : 'operations'
              } say which fields were read.`
            )}
          </p>
        </div>
      </div>
      <div className="ppub-grid">
        <div className="ppub-field">
          <span className="ppub-field__label">Sensitive values</span>
          {redactions.length ? (
            <ul className="pfm-kv" data-testid="pfm-redactions">
              {redactions.map((row) => (
                <li key={`${row.where} ${row.field} ${row.handling}`}>
                  <span className="ppx__mono">
                    {row.where} → {row.field}
                  </span>
                  <Badge variant="neutral">{row.handling}</Badge>
                </li>
              ))}
            </ul>
          ) : null}
          <p className="ppub-hint">
            {redactions.length
              ? 'The mock’s redaction rules removed these before anything was stored. Example: the spec’s example stands in, matched by type.'
              : 'The mock’s redaction rules remove credentials and personal data before a call is stored; nothing in these calls needed it.'}
          </p>
        </div>
        <div className="ppub-field">
          <span className="ppub-field__label">Per-field overrides</span>
          {overrides.length ? (
            <ul className="pfm-kv" data-testid="pfm-overrides">
              {overrides.map((override) => {
                const note = outcome(override);
                return (
                  <li key={`${override.interaction} ${override.path}`}>
                    <span>
                      <span className="ppx__mono">
                        {override.interaction} → {override.path}
                      </span>
                      {note ? <span className="pfm-reason pfm-reason--warn">{note}</span> : null}
                    </span>
                    <span className="pfm-kv__end">
                      <Badge variant="neutral">
                        {override.match === 'regex' ? `regex ${override.regex}` : override.match}
                      </Badge>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        aria-label={`Remove the override on ${override.path} of ${override.interaction}`}
                        onClick={() => onOverrides(overrides.filter((item) => item !== override))}
                      >
                        <X aria-hidden />
                      </Button>
                    </span>
                  </li>
                );
              })}
            </ul>
          ) : null}
          {adding ? (
            <div className="pfm-override" data-testid="pfm-override-form">
              <div className="ppub-field">
                <Label htmlFor="pfm-override-operation">Operation</Label>
                <select
                  id="pfm-override-operation"
                  className="ppub-select"
                  value={draft.interaction || operations[0] || ''}
                  onChange={(event) => setDraft({ ...draft, interaction: event.target.value })}
                >
                  {operations.map((operation) => (
                    <option key={operation} value={operation}>
                      {operation}
                    </option>
                  ))}
                </select>
              </div>
              <div className="ppub-field">
                <Label htmlFor="pfm-override-path">Response field</Label>
                <Input
                  id="pfm-override-path"
                  className="ppx__mono"
                  value={draft.path}
                  maxLength={500}
                  placeholder="$.id"
                  onChange={(event) => setDraft({ ...draft, path: event.target.value })}
                />
              </div>
              <div className="ppub-field">
                <Label htmlFor="pfm-override-match">Match as</Label>
                <select
                  id="pfm-override-match"
                  className="ppub-select"
                  value={draft.match}
                  onChange={(event) =>
                    setDraft({ ...draft, match: event.target.value as OverrideMatcher })
                  }
                >
                  {OVERRIDE_MATCHERS.map((matcher) => (
                    <option key={matcher} value={matcher}>
                      {OVERRIDE_LABELS[matcher]}
                    </option>
                  ))}
                </select>
              </div>
              {draft.match === 'regex' ? (
                <div className="ppub-field">
                  <Label htmlFor="pfm-override-regex">Expression</Label>
                  <Input
                    id="pfm-override-regex"
                    className="ppx__mono"
                    value={draft.regex ?? ''}
                    maxLength={2000}
                    placeholder="^INV-\d+$"
                    onChange={(event) => setDraft({ ...draft, regex: event.target.value })}
                  />
                </div>
              ) : null}
              {problem ? (
                <p
                  className="ppub-hint ppub-hint--danger"
                  role="alert"
                  data-testid="pfm-override-problem"
                >
                  {problem}
                </p>
              ) : null}
              <div className="ppub-row-actions">
                <Button type="button" size="sm" onClick={add} data-testid="pfm-override-add">
                  Add override
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setAdding(false);
                    setProblem(null);
                  }}
                >
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <div className="ppub-row-actions">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setAdding(true)}
                disabled={!operations.length}
                title={!operations.length ? 'No operations recorded yet' : undefined}
                data-testid="pfm-override-open"
              >
                <Plus aria-hidden />
                Override
              </Button>
              {!operations.length ? (
                <span className="ppub-hint">
                  Overrides apply to captured interactions: record a call first.
                </span>
              ) : null}
            </div>
          )}
        </div>
      </div>
    </section>
  );
}

// --- the aside -------------------------------------------------------------------------------------

/**
 * The aside's first card — **The pact so far**.
 *
 * @param props - The report (`null` before the first generation), the mocked version, and the
 *   comparison with other provider versions drawn under *Against*.
 * @returns The card.
 */
export function PactSoFar({
  report,
  versionLabel,
  children,
}: {
  report: GenerateReport | null;
  versionLabel: string;
  children?: React.ReactNode;
}) {
  const usage = report ? usageSummary(report) : null;
  const interactions = report?.interactions.length ?? 0;
  const mocked = report && interactions ? mockedSpecLine(report, versionLabel) : null;
  return (
    <section className="ppub-card" aria-labelledby="pfm-so-far" data-testid="pfm-so-far-card">
      <h2 className="ppub-caps" id="pfm-so-far">
        The pact so far
      </h2>
      {report && interactions ? (
        <>
          <div className="pfm-pair">
            <span className="pfm-avatar" aria-hidden>
              {initials(report.consumer)}
            </span>
            <div>
              <div className="pfm-pair__name" data-testid="pfm-pair">
                {report.consumer} → {report.provider}
              </div>
              <div className="ppub-hint">
                {interactions} {interactions === 1 ? 'interaction' : 'interactions'} · Pact v4 ·{' '}
                {report.consumerVersion}
              </div>
            </div>
          </div>
          <h3 className="ppub-caps">Of the spec, this consumer uses</h3>
          {usage ? (
            <>
              <progress
                className="pset-progress__bar"
                max={100}
                value={usage.percent}
                aria-label={usage.label}
              />
              <p className="ppub-hint" data-testid="pfm-usage">
                {usage.line}
              </p>
            </>
          ) : (
            <p className="ppub-hint" data-testid="pfm-usage">
              {report.specReason ??
                'The mocked spec could not be read, so its use cannot be measured.'}
            </p>
          )}
          <h3 className="ppub-caps">Against</h3>
          {mocked ? (
            <p
              className={`pfm-against pfm-against--${mocked.tone}`}
              data-testid="pfm-against-mocked"
            >
              {mocked.tone === 'ok' ? <CircleCheck aria-hidden /> : <TriangleAlert aria-hidden />}
              <span>{mocked.text}</span>
            </p>
          ) : null}
          {children}
        </>
      ) : (
        <p className="ppub-card__lead" data-testid="pfm-so-far-empty">
          Nothing yet. The pact appears here as calls arrive: its pair, how much of the spec the
          consumer uses, and how it compares with the provider.
        </p>
      )}
    </section>
  );
}
