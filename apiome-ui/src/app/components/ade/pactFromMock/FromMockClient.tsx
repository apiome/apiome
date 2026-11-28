'use client';

/**
 * **Generate a pact from a mock** — `/ade/dashboard/pacts/from-mock` (PFX-9.3, #7321).
 *
 * Built to `docs/mockups/contracts/pact-from-mock.html`:
 *
 * 1. **Where the interactions come from** — the mock (a project and one of its versions), the
 *    consumer and its version, the provider, and **Record a session**: the set-up snippet, a live
 *    counter while the page watches the capture session, stop, start clean, a private capture URL.
 * 2. **Captured calls** — grouped as the generation engine groups them, with the reason on every
 *    row; unticking an interaction leaves it out of the pact, and a call no pact can use (chaos,
 *    off-spec, refused) is listed with why.
 * 3. **How strict the pact should be** — presets over values and response fields, the sensitive
 *    values the mock's redaction removed, per-field overrides.
 * 4. The aside — the pact so far, how much of the spec the consumer uses, the pact against the
 *    mocked spec and (PFX-8.4's check) against the provider's main branch, what is deployed and
 *    the latest draft; then **The same, from anywhere**.
 *
 * **Review pact** opens the dialog: changes since the previous pact first, JSON second, then
 * **Publish pact** through the Publish page's route.
 *
 * Capturing happens in the mock whether or not this page is open: *recording* is the page watching
 * the session of this mock version, consumer and consumer version. So a reload loses nothing — start
 * again with the same four values and the calls are there until they expire.
 *
 * States (the mockup's **Notes → States**): mock off for the version (the switch inline), waiting
 * for the first call, only off-spec calls, field usage unknown (*Only what was read* disabled, with
 * why) and an expired capture. One status line carries whichever applies.
 */

import * as React from 'react';
import Link from 'next/link';
import { ArrowRight, CircleDot, ShieldCheck, WandSparkles } from 'lucide-react';
import { Alert, Badge, Button, CommandBlock, Input, Label, Switch } from '@/app/components/ui';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import { pactCommandSurfaces, unsupportedLines } from '@lib/pact-commands';
import {
  CODE_PROVIDER_UNKNOWN,
  CODE_SESSION_NOT_FOUND,
  POLL_MS,
  elapsedLabel,
  findSession,
  fromMockCommandAction,
  mockIsOn,
  nameProblem,
  pactFileName,
  statusLine,
  type CaptureSession,
  type FieldOverride,
  type FromMockPrefill,
  type GenerateAnswer,
  type Matching,
  type MockVersion,
  type RecordingPhase,
} from '@lib/pact-from-mock';
import { DEFAULT_MATRIX_LIMIT, MATRIX_ROUTE, matrixQueryParams } from '@lib/pact-matrix';
import { CONTRACTS_CRUMBS } from '@lib/pact-overview';
import { defaultSelectors, differenceView, type DifferenceView } from '@lib/pact-publish-check';
import {
  EMPTY_WHOSE,
  PUBLISH_ROUTE,
  publishBatches,
  readPactFile,
  validateWhose,
} from '@lib/pact-publish-page';
import { ContractsTabs } from '../pactOverview/ContractsTabs';
import { CheckResultCard, DifferenceDrawer, type CheckState } from '../pactPublish/CheckPanels';
import { ResultDialog, type PublishResult } from '../pactPublish/PublishPanels';
import {
  comparePact,
  fetchCompareEnvironments,
  fetchProjects,
  publishBatch,
  type ProjectChoice,
} from '../pactPublish/publishApi';
import { CapturedCalls, PactSoFar, RecordPanel, StrictnessCard } from './FromMockPanels';
import {
  createCaptureLink,
  deleteSession,
  fetchMockVersions,
  fetchPacticipantNames,
  fetchSessions,
  generatePact,
  turnMockOn,
  type CaptureLink,
} from './fromMockApi';
import { ReviewDialog } from './ReviewDialog';

/** The permission publishing needs. */
const WRITE_PERMISSION = 'pacts:create';

/** The steps of the flow strip, in order; the emphasised ones are the consumer's own. */
const FLOW = [
  { text: 'Spec', strong: false },
  { text: 'Hosted mock', strong: false },
  { text: 'Your consumer calls it', strong: true },
  { text: 'Captured calls', strong: false },
  { text: 'Pact', strong: true },
  { text: 'Verified against the real provider', strong: false },
] as const;

/**
 * The wall clock, read only from event handlers and timers (never while rendering).
 *
 * @returns Milliseconds since the epoch.
 */
function clock(): number {
  return Date.now();
}

/**
 * The page.
 *
 * @param props - What the address pre-fills.
 * @returns The page.
 */
export function FromMockClient({ prefill }: { prefill: FromMockPrefill }) {
  const permissions = useMyPermissions();
  const canPublish = permissions.can(WRITE_PERMISSION);

  // Section 1: the mock, the consumer, the provider.
  const [projects, setProjects] = React.useState<ProjectChoice[] | null>(null);
  const [project, setProject] = React.useState(prefill.project);
  const [versions, setVersions] = React.useState<MockVersion[] | null>(null);
  const [versionLabel, setVersionLabel] = React.useState(prefill.version);
  const [consumer, setConsumer] = React.useState(prefill.consumer);
  const [consumerVersion, setConsumerVersion] = React.useState(prefill.consumerVersion);
  const [providerDraft, setProviderDraft] = React.useState('');
  const [provider, setProvider] = React.useState('');
  const [providerProblem, setProviderProblem] = React.useState<string | null>(null);
  const [names, setNames] = React.useState<string[]>([]);
  const [listProblem, setListProblem] = React.useState<string | null>(null);
  const [mockBusy, setMockBusy] = React.useState(false);

  // The recording.
  const [phase, setPhase] = React.useState<RecordingPhase>('idle');
  const [startedAt, setStartedAt] = React.useState(0);
  const [elapsedMs, setElapsedMs] = React.useState(0);
  const [session, setSession] = React.useState<CaptureSession | null>(null);
  const [earlierCalls, setEarlierCalls] = React.useState(0);
  const [retentionDays, setRetentionDays] = React.useState<number | null>(null);
  const [expired, setExpired] = React.useState(false);
  const [recordBusy, setRecordBusy] = React.useState<'clean' | 'link' | null>(null);
  const [recordProblem, setRecordProblem] = React.useState<string | null>(null);
  const [link, setLink] = React.useState<CaptureLink | null>(null);
  const [startProblem, setStartProblem] = React.useState<string | null>(null);

  // The generation.
  const [matching, setMatching] = React.useState<Matching>('type');
  const [overrides, setOverrides] = React.useState<FieldOverride[]>([]);
  const [leaveOut, setLeaveOut] = React.useState<string[]>([]);
  const [answer, setAnswer] = React.useState<GenerateAnswer | null>(null);
  const [generating, setGenerating] = React.useState(false);
  const [error, setError] = React.useState<string | null>(null);
  const generation = React.useRef(0);
  /** Counts every change of what is watched, so a read that returns late is dropped. */
  const watching = React.useRef(0);
  /** Whether the session being watched has ever held a call (so its vanishing means it expired). */
  const seenCalls = React.useRef(false);

  // The review and the checks.
  const [reviewOpen, setReviewOpen] = React.useState(false);
  const [branch, setBranch] = React.useState('');
  const [publishing, setPublishing] = React.useState(false);
  const [publishProblem, setPublishProblem] = React.useState<string | null>(null);
  const [result, setResult] = React.useState<PublishResult | null>(null);
  const [check, setCheck] = React.useState<CheckState | null>(null);
  const [difference, setDifference] = React.useState<DifferenceView | null>(null);

  const chosenProject = (projects ?? []).find((item) => item.slug === project) ?? null;
  const version = (versions ?? []).find((item) => item.label === versionLabel) ?? null;
  const projectName = chosenProject?.name ?? project;

  // The projects and the pacticipant names, read once.
  React.useEffect(() => {
    void fetchProjects().then((list) => {
      if (Array.isArray(list)) setProjects(list);
      else {
        setProjects([]);
        setListProblem(list.error);
      }
    });
    void fetchPacticipantNames().then(setNames);
  }, []);

  // The chosen project's versions.
  const projectId = chosenProject?.id ?? '';
  React.useEffect(() => {
    setVersions(null);
    if (!projectId) return;
    let live = true;
    void fetchMockVersions(projectId).then((list) => {
      if (!live) return;
      if (Array.isArray(list)) {
        setVersions(list);
        setListProblem(null);
      } else {
        setVersions([]);
        setListProblem(list.error);
      }
    });
    return () => {
      live = false;
    };
  }, [projectId]);

  /** Forget the session and everything derived from it (the mock or the consumer changed). */
  const forget = () => {
    setPhase('idle');
    setSession(null);
    setAnswer(null);
    setExpired(false);
    setLeaveOut([]);
    setOverrides([]);
    setLink(null);
    setCheck(null);
    setError(null);
    setRecordProblem(null);
    setStartProblem(null);
    setProviderProblem(null);
    seenCalls.current = false;
    generation.current += 1;
    watching.current += 1;
  };

  /** Read the session of the chosen mock version, consumer and consumer version once. */
  const poll = React.useCallback(async (): Promise<CaptureSession | null> => {
    const mine = watching.current;
    const list = await fetchSessions(project, versionLabel, consumer);
    // The mock or the consumer changed while this was in flight: the answer is about another session.
    if (mine !== watching.current) return null;
    if ('error' in list) {
      setError(list.error);
      return null;
    }
    setError(null);
    setRetentionDays(list.retentionDays);
    const found = findSession(list.sessions, consumerVersion);
    if (found?.callCount) seenCalls.current = true;
    if (!found && seenCalls.current) {
      // It held calls and is no longer listed: they expired (or someone deleted the session).
      seenCalls.current = false;
      setExpired(true);
      setPhase('stopped');
      setAnswer(null);
    }
    setSession((current) =>
      current?.id === found?.id &&
      current?.callCount === found?.callCount &&
      current?.refusedCount === found?.refusedCount
        ? current
        : found,
    );
    return found;
  }, [project, versionLabel, consumer, consumerVersion]);

  // While recording: watch the session, and keep the clock.
  React.useEffect(() => {
    if (phase !== 'recording') return;
    const polling = window.setInterval(() => void poll(), POLL_MS);
    const ticking = window.setInterval(() => setElapsedMs(clock() - startedAt), 1000);
    return () => {
      window.clearInterval(polling);
      window.clearInterval(ticking);
    };
  }, [phase, poll, startedAt]);

  // Generate whenever the session's calls or the choices change. The newest request wins.
  const sessionId = session?.id ?? null;
  const callCount = session?.callCount ?? 0;
  React.useEffect(() => {
    if (!sessionId || !callCount) return;
    const mine = ++generation.current;
    setGenerating(true);
    void generatePact({
      session: sessionId,
      ...(provider ? { provider } : {}),
      matching,
      fields: 'all',
      overrides,
      leave_out: leaveOut,
    }).then((next) => {
      if (mine !== generation.current) return;
      setGenerating(false);
      setCheck(null);
      if (!('error' in next)) {
        setAnswer(next);
        setError(null);
        setProviderProblem(null);
      } else if (next.code === CODE_SESSION_NOT_FOUND) {
        seenCalls.current = false;
        setExpired(true);
        setPhase('stopped');
        setSession(null);
        setAnswer(null);
      } else if (next.code === CODE_PROVIDER_UNKNOWN) {
        setAnswer(null);
        setProviderProblem(`${next.error} Type the provider’s name here.`);
      } else {
        setError(next.error);
      }
    });
  }, [sessionId, callCount, provider, matching, overrides, leaveOut]);

  const consumerIssue = nameProblem(consumer, 'consumer');
  const versionIssue = nameProblem(consumerVersion, 'consumer version');

  /** **Start recording**: begin watching the session; calls already in it are part of it. */
  const start = async () => {
    setStartProblem(null);
    if (!version) return setStartProblem('Choose the mock: a project and one of its versions.');
    if (!mockIsOn(version))
      return setStartProblem(`Turn on the hosted mock for ${projectName} ${version.label} first.`);
    if (consumerIssue ?? versionIssue) return setStartProblem(consumerIssue ?? versionIssue);
    setExpired(false);
    setStartedAt(clock());
    setElapsedMs(0);
    setPhase('recording');
    const found = await poll();
    setEarlierCalls(found?.callCount ?? 0);
  };

  /** **Stop recording**: one last read, then the counter stands still. */
  const stop = () => {
    setElapsedMs(clock() - startedAt);
    setPhase('stopped');
    void poll();
  };

  /** **Record more**: watch again; the clock continues from where it stopped. */
  const resume = () => {
    setExpired(false);
    setStartedAt(clock() - elapsedMs);
    setPhase('recording');
    void poll();
  };

  /** **Start clean**: delete the session, so the next tagged call starts a new one. */
  const startClean = async () => {
    if (!session) return;
    setRecordBusy('clean');
    setRecordProblem(null);
    const refusal = await deleteSession(session.id);
    setRecordBusy(null);
    if (refusal) return setRecordProblem(refusal.error);
    seenCalls.current = false;
    generation.current += 1;
    watching.current += 1;
    setSession(null);
    setAnswer(null);
    setLeaveOut([]);
    setEarlierCalls(0);
    setStartedAt(clock());
    setElapsedMs(0);
  };

  /** **Create a capture URL**. */
  const createLink = async () => {
    setRecordBusy('link');
    setRecordProblem(null);
    const created = await createCaptureLink({
      project,
      version: versionLabel,
      consumer,
      consumer_version: consumerVersion,
    });
    setRecordBusy(null);
    if ('error' in created) setRecordProblem(created.error);
    else setLink(created);
  };

  /** The inline switch of the *mock off* state. */
  const switchMockOn = async () => {
    if (!version || !chosenProject) return;
    setMockBusy(true);
    const next = await turnMockOn(version.id, chosenProject.id);
    setMockBusy(false);
    if ('error' in next) return setError(next.error);
    setError(null);
    setStartProblem(null);
    setVersions((list) => (list ?? []).map((item) => (item.id === next.id ? next : item)));
  };

  const report = answer?.report ?? null;
  const pact = answer?.pact ?? null;
  const pactText = React.useMemo(() => (pact ? JSON.stringify(pact, null, 2) : ''), [pact]);
  const fileName = report ? pactFileName(report.consumer, report.provider) : 'pact.json';

  /** **Compare** (PFX-8.4): the pact against the provider's main branch, what is deployed, the latest draft. */
  const compare = async () => {
    if (!pact) return;
    setCheck({ status: 'loading' });
    const environments = await fetchCompareEnvironments();
    const selectors = [
      ...defaultSelectors(Array.isArray(environments) ? environments : []),
      'draft:latest',
    ];
    const compared = await comparePact(readPactFile('generated', fileName, pactText), selectors);
    setCheck(
      'error' in compared
        ? { status: 'error', error: compared.error }
        : { status: 'done', answer: compared },
    );
  };

  /** **Download**: the document as a file, for `apiome pact publish`. */
  const download = () => {
    if (!pact) return;
    const url = URL.createObjectURL(new Blob([pactText], { type: 'application/json' }));
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = fileName;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  /** **Publish pact**: through the Publish page's route, as one consumer's one pact. */
  const publish = async () => {
    if (!pact || !report) return;
    const whose = { ...EMPTY_WHOSE, version: report.consumerVersion, branch };
    const issue = validateWhose(whose);
    if (issue) return setPublishProblem(issue);
    const [batch] = publishBatches([readPactFile('generated', fileName, pactText)], whose);
    if (!batch)
      return setPublishProblem(
        'This pact names no consumer or provider, so it cannot be published.',
      );
    setPublishing(true);
    setPublishProblem(null);
    const outcome = await publishBatch(batch);
    setPublishing(false);
    if ('error' in outcome) return setPublishProblem(outcome.error);
    setReviewOpen(false);
    setResult({
      version: whose.version,
      branch: branch.trim(),
      outcomes: [outcome],
      failures: [],
      skipped: [],
      derived: null,
    });
  };

  const status = statusLine({
    version,
    projectName,
    phase,
    session,
    expired,
    retentionDays,
    report,
    error: error ?? listProblem,
    address: prefill.problems.length ? prefill.problems.join(' ') : null,
  });
  const elapsed = elapsedLabel(elapsedMs);
  /** The matrix rows of the consumer version just published: where its verdict appears. */
  const matrixHref = result
    ? `${MATRIX_ROUTE}?${matrixQueryParams({
        selectors: [
          { pacticipant: consumer, scope: 'version', value: result.version, latest: false },
        ],
        latestby: 'cvp',
        limit: DEFAULT_MATRIX_LIMIT,
      }).toString()}`
    : undefined;
  const hasPact = Boolean(pact && report?.interactions.length);
  const action = fromMockCommandAction({
    project,
    version: versionLabel,
    consumer,
    consumerVersion,
    session: sessionId,
    provider,
    matching,
    overrides,
    leaveOut,
  });
  const tableEmpty =
    phase === 'idle'
      ? 'Nothing recorded yet. Start recording, then run your app or its tests against the mock.'
      : expired
        ? 'This session’s calls are gone.'
        : providerProblem
          ? 'The calls are captured, but the pact needs its provider: name it in section 1.'
          : (report?.emptyReason ??
            'No calls yet. Each call that carries the header appears here within a few seconds.');

  return (
    <Page>
      <PageHeader
        title="Generate a pact from a mock"
        breadcrumb={[...CONTRACTS_CRUMBS, { label: 'Pact from a mock' }]}
        description="Run your consumer against the hosted mock. Apiome watches what it asks for and writes the pact — no Pact library, no test rewrite."
        tabs={<ContractsTabs active="overview" />}
        actions={
          <Button variant="outline" asChild>
            <Link href={PUBLISH_ROUTE}>Other ways to publish</Link>
          </Button>
        }
        primaryAction={
          <Button
            onClick={() => setReviewOpen(true)}
            disabled={!hasPact}
            title={hasPact ? undefined : 'Record at least one call the spec knows first'}
            data-testid="pfm-review-open"
          >
            <WandSparkles aria-hidden />
            Review pact
          </Button>
        }
      />
      <PageBody>
        <div className="ppub" data-testid="pact-from-mock">
          {status ? (
            <Alert
              variant={status.tone}
              data-testid="pfm-status"
              data-state={status.id}
              actions={
                status.id === 'mock-off' ? (
                  <span className="pfm-switch">
                    <Label htmlFor="pfm-mock-switch">Hosted mock</Label>
                    <Switch
                      id="pfm-mock-switch"
                      checked={false}
                      disabled={mockBusy}
                      onCheckedChange={() => void switchMockOn()}
                    />
                  </span>
                ) : undefined
              }
            >
              {status.text}
            </Alert>
          ) : null}
          <section className="ppub-card" aria-label="How it works">
            <ol className="pfm-flow">
              <li>
                <Badge variant="accent">How it works</Badge>
              </li>
              {FLOW.map((step, index) => (
                <li
                  key={step.text}
                  className={
                    step.strong ? 'pfm-flow__step pfm-flow__step--strong' : 'pfm-flow__step'
                  }
                >
                  {index ? <ArrowRight aria-hidden className="pfm-flow__arrow" /> : null}
                  {step.text}
                </li>
              ))}
            </ol>
            <p className="ppub-hint">
              The mock answers from the spec, so every captured call already agrees with the
              provider contract. The pact adds the part only you know: which of it this consumer
              relies on.
            </p>
          </section>
          <div className="ppub__split">
            <div className="ppub__main">
              <section className="ppub-card" aria-labelledby="pfm-step-1" data-testid="pfm-source">
                <div className="ppub-card__head">
                  <h2 className="ppub-card__title" id="pfm-step-1">
                    <span className="ppub-step" aria-hidden>
                      1
                    </span>
                    Where the interactions come from
                  </h2>
                </div>
                <div className="ppub-grid">
                  <div className="ppub-field">
                    <Label htmlFor="pfm-project">Mock — project</Label>
                    <select
                      id="pfm-project"
                      className="ppub-select"
                      value={project}
                      disabled={phase === 'recording'}
                      onChange={(event) => {
                        setProject(event.target.value);
                        setVersionLabel('');
                        forget();
                      }}
                    >
                      <option value="">
                        {projects === null ? 'Loading projects…' : 'Choose a project'}
                      </option>
                      {project && !chosenProject ? (
                        <option value={project}>{project}</option>
                      ) : null}
                      {(projects ?? []).map((item) => (
                        <option key={item.id} value={item.slug}>
                          {item.name}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="ppub-field">
                    <Label htmlFor="pfm-version">Mock — version</Label>
                    <select
                      id="pfm-version"
                      className="ppub-select"
                      value={versionLabel}
                      disabled={!chosenProject || phase === 'recording'}
                      aria-describedby="pfm-version-hint"
                      onChange={(event) => {
                        setVersionLabel(event.target.value);
                        forget();
                      }}
                    >
                      <option value="">
                        {chosenProject && versions === null
                          ? 'Loading versions…'
                          : 'Choose a version'}
                      </option>
                      {versionLabel && !version ? (
                        <option value={versionLabel}>{versionLabel}</option>
                      ) : null}
                      {(versions ?? []).map((item) => (
                        <option key={item.id} value={item.label}>
                          {item.label}
                          {mockIsOn(item) ? '' : ' — mock off'}
                        </option>
                      ))}
                    </select>
                    <p
                      className="ppub-hint ppx__mono"
                      id="pfm-version-hint"
                      data-testid="pfm-mock-url"
                    >
                      {mockIsOn(version)
                        ? version.mockBaseUrl
                        : version
                          ? 'The hosted mock is off for this version.'
                          : 'The mock’s address appears here.'}
                    </p>
                  </div>
                  <div className="ppub-field">
                    <Label htmlFor="pfm-consumer">Consumer</Label>
                    <Input
                      id="pfm-consumer"
                      list="pfm-pacticipants"
                      value={consumer}
                      maxLength={200}
                      placeholder="Orders UI"
                      disabled={phase === 'recording'}
                      aria-describedby="pfm-consumer-hint"
                      onChange={(event) => {
                        setConsumer(event.target.value);
                        forget();
                      }}
                    />
                    <p className="ppub-hint" id="pfm-consumer-hint">
                      A pacticipant, or a new name: publishing registers it.
                    </p>
                  </div>
                  <div className="ppub-field">
                    <Label htmlFor="pfm-consumer-version">Consumer version</Label>
                    <Input
                      id="pfm-consumer-version"
                      className="ppx__mono"
                      value={consumerVersion}
                      maxLength={200}
                      placeholder="3.4.0+a1c9e02"
                      disabled={phase === 'recording'}
                      aria-describedby="pfm-consumer-version-hint"
                      onChange={(event) => {
                        setConsumerVersion(event.target.value);
                        forget();
                      }}
                    />
                    <p className="ppub-hint" id="pfm-consumer-version-hint">
                      The version the pact is published for — a git SHA is ideal.
                    </p>
                  </div>
                  <div className="ppub-field">
                    <Label htmlFor="pfm-provider">Provider (optional)</Label>
                    <Input
                      id="pfm-provider"
                      list="pfm-pacticipants"
                      value={providerDraft}
                      maxLength={200}
                      placeholder="The pacticipant bound to the mocked project"
                      aria-describedby="pfm-provider-hint"
                      aria-invalid={providerProblem ? true : undefined}
                      onChange={(event) => setProviderDraft(event.target.value)}
                      onBlur={() => setProvider(providerDraft.trim())}
                    />
                    <p
                      className={providerProblem ? 'ppub-hint ppub-hint--danger' : 'ppub-hint'}
                      id="pfm-provider-hint"
                      data-testid="pfm-provider-hint"
                    >
                      {providerProblem ??
                        'Leave empty when one pacticipant is linked to the mocked project.'}
                    </p>
                  </div>
                </div>
                <datalist id="pfm-pacticipants">
                  {names.map((name) => (
                    <option key={name} value={name} />
                  ))}
                </datalist>
                {phase === 'idle' ? (
                  <div className="pfm-record" data-testid="pfm-record-idle">
                    <div className="pfm-record__head">
                      <span className="pfm-record__title">Record a session</span>
                    </div>
                    <p className="ppub-hint">
                      Start, run your app or its tests against the mock, stop.
                    </p>
                    <div className="ppub-row-actions">
                      <Button type="button" onClick={() => void start()} data-testid="pfm-start">
                        <CircleDot aria-hidden />
                        Start recording
                      </Button>
                      {startProblem ? (
                        <span
                          className="ppub-hint ppub-hint--danger"
                          role="alert"
                          data-testid="pfm-start-problem"
                        >
                          {startProblem}
                        </span>
                      ) : null}
                    </div>
                  </div>
                ) : (
                  <RecordPanel
                    phase={phase}
                    elapsed={elapsed}
                    session={session}
                    mockBaseUrl={mockIsOn(version) ? version.mockBaseUrl : ''}
                    consumer={consumer}
                    consumerVersion={consumerVersion}
                    earlierCalls={earlierCalls}
                    busy={recordBusy}
                    link={link}
                    problem={recordProblem}
                    onStop={stop}
                    onResume={resume}
                    onStartClean={() => void startClean()}
                    onCreateLink={() => void createLink()}
                  />
                )}
              </section>
              <CapturedCalls
                report={report}
                loading={generating && !report}
                empty={tableEmpty}
                onToggle={(name, include) =>
                  setLeaveOut((list) =>
                    include
                      ? list.filter((item) => item !== name)
                      : [...list.filter((item) => item !== name), name],
                  )
                }
                onToggleAll={(include) =>
                  setLeaveOut(
                    include
                      ? []
                      : [...(report?.interactions ?? []), ...(report?.leftOutInteractions ?? [])]
                          .filter((row) => row.calls > 0)
                          .map((row) => row.description),
                  )
                }
              />
              <StrictnessCard
                matching={matching}
                onMatching={setMatching}
                overrides={overrides}
                onOverrides={setOverrides}
                report={report}
              />
            </div>
            <aside className="ppub__aside" aria-label="The pact so far and the same, from anywhere">
              <PactSoFar report={report} versionLabel={versionLabel}>
                {check ? (
                  <CheckResultCard
                    pair={`${report?.consumer} → ${report?.provider}`}
                    state={check}
                    onRecheck={() => void compare()}
                    onOpen={(interaction, picked, providerName) =>
                      setDifference(differenceView(interaction, picked, providerName))
                    }
                  />
                ) : (
                  <div className="ppub-row-actions">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => void compare()}
                      data-testid="pfm-compare"
                    >
                      <ShieldCheck aria-hidden />
                      Compare with the provider’s versions
                    </Button>
                    <span className="ppub-hint">
                      Its main branch, what is deployed, and the latest draft.
                    </span>
                  </div>
                )}
              </PactSoFar>
              <CommandBlock
                className="ppub-command-block"
                surfaces={pactCommandSurfaces(action)}
                unsupported={unsupportedLines(action)}
                footnote="apiome pact record runs your tests (npm test here) against the mock, then writes the pact and publishes it when they pass. In the REST request, replace {tenant} with your workspace’s handle."
                data-testid="pfm-command-block"
              />
            </aside>
          </div>
          <ReviewDialog
            answer={answer}
            open={reviewOpen}
            onClose={() => setReviewOpen(false)}
            branch={branch}
            onBranch={setBranch}
            cannotPublish={
              canPublish
                ? null
                : permissions.status === 'loading'
                  ? 'Checking what your role can do…'
                  : 'Your role cannot publish pacts: publishing needs the Pacts create permission. Download the pact and publish it from a build instead.'
            }
            problem={publishProblem}
            publishing={publishing}
            onPublish={() => void publish()}
            onDownload={download}
          />
          <ResultDialog
            result={result}
            onClose={() => setResult(null)}
            onAgain={() => setResult(null)}
            matrixHref={matrixHref}
          />
          <DifferenceDrawer view={difference} onClose={() => setDifference(null)} />
        </div>
      </PageBody>
    </Page>
  );
}

export default FromMockClient;
