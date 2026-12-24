'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import Link from 'next/link';
import { toast } from '../../../ui/toast';
import {
  ArrowLeft,
  Check,
  CheckCircle2,
  Download,
  FileArchive,
  FileOutput,
  Link2,
  Loader2,
  Package,
  SlidersHorizontal,
  Sparkles,
} from 'lucide-react';
import { Button } from '../../../ui/Button';
import { Alert } from '../../../ui/Alert';
import { Badge } from '../../../ui/Badge';
import { BetaFormatNotice } from '../../../ui/FormatMaturityBadge';
import { LoadingState } from '../../../ui/LoadingState';
import { EmptyState } from '../../../ui/EmptyState';
import { ErrorState } from '../../../ui/ErrorState';
import { StaleTargetsNotice } from './StaleTargetsNotice';
import { isStudioTestTool, trackStudioEvent } from './studioTelemetry';
import { ExportStudioSteps, STUDIO_STEPS } from './ExportStudioSteps';
import PageHeader from '../../../shell/PageHeader';
import { Page, PageBody } from '../../../shell/pageChrome';
import { useExportTargets } from './useExportTargets';
import { useExportVerify } from './useExportVerify';
import { useExportJob } from './useExportJob';
import { GenerateProgress } from './GenerateProgress';
import { DeliveryGatePanel } from './DeliveryGatePanel';
import { deliveryReportFor } from './exportJob';
import { RecentAsyncJobsPanel } from '../asyncJobs/RecentAsyncJobsPanel';
import { MultiExportRun } from './MultiExportRun';
import { ExportStudioTitle, exportStudioBreadcrumb } from './ExportStudioHeaderParts';
import { MissingSourceNotice, isMissingSourceCode } from './MissingSourceNotice';
import { MultiTargetChecklist } from './MultiTargetChecklist';
import { ExportOverlaysStep } from './ExportOverlaysStep';
import { useStoredOverlayChain } from '../../versionOverlays/useStoredOverlayChain';
import { OverlayReportPanel } from './OverlayReportPanel';
import { overlaysRequestField, type ExportStudioOverlay } from './exportOverlays';
import { multiTargetJobBody, withTargetOptions } from './exportBatchJob';
import type { ExportJobStatus } from './exportJob';
import { useCatalogSourceContext } from './useCatalogSourceContext';
import type { EmittedValidationReport } from './exportVerify';
import { FormatPill } from '../../../ui/catalog/FormatPill';
import { ProtocolPill } from '../../../ui/catalog/ProtocolPill';
import { ExportTargetGrid } from './ExportTargetGrid';
import type { ExportTargetOrder } from './exportReadiness';
import { useExportPreflight } from './useExportPreflight';
import { ExportOptionsForm } from './ExportOptionsForm';
import { VerifyWorkbench, VerdictBanner } from './VerifyWorkbench';
import { ProjectionGraphPanel } from './ProjectionGraphPanel';
import { ArtifactPreviewCard } from './ArtifactPreviewCard';
import { BundleExplorer } from './BundleExplorer';
import { ExportManifestPanel } from './ExportManifestPanel';
import { ExportMappingGraphPanel } from './ExportMappingGraphPanel';
import { FidelityLossHeatmapPanel } from './FidelityLossHeatmapPanel';
import { RoundtripComparisonPanel } from './RoundtripComparisonPanel';
import { useExportRoundtrip } from './useExportRoundtrip';
import { MockTestDrivePanel } from './MockTestDrivePanel';
import { TestDrivePanel, type TestDriveRenderers } from './TestDrivePanel';
import { ToolCheckReport, ToolchainChecksConsole } from './ToolchainChecksConsole';
import { OpenApiTestDriveFrame } from './OpenApiTestDriveFrame';
import { GraphQLTestDriveFrame } from './GraphQLTestDriveFrame';
import { AsyncApiTestDriveFrame } from './AsyncApiTestDriveFrame';
import { mockIsLive } from './exportMockTestDrive';
import { useExportMockTestDrive } from './useExportMockTestDrive';
import { useExportToolChecks } from './useExportToolChecks';
import { useExportPreviewManifest } from './useExportPreviewManifest';
import type { EntityRevealRequest, ExportManifestEntity } from './exportPreviewManifest';
import { OriginalSourceOption } from './OriginalSourceOption';
import { deriveVerifyVerdict, validationRan, verifyGatePasses } from './exportVerify';
import { describeVerifyConfig } from './exportVerifyCache';
import { zipFilenameFor, type EmittedArtifact } from './exportArtifactPreview';
import {
  collectLocatedProblems,
  problemsForFile,
  type LocatedProblem,
  type ProblemRevealRequest,
} from './exportProblemMarkers';
import {
  buildBundleManifest,
  countFindingsByFile,
  isMultiFileBundle,
  normalizeBundlePath,
  type BundleManifest,
} from './exportBundle';
import { buildZip, looksLikeZip, readZip } from './zipBundle';
import { downloadBlob, filenameFromDisposition } from './exportDownload';
import {
  EXPORT_STUDIO_PATH,
  buildExportStudioShareUrl,
  exportStudioHref,
  resolveStudioBack,
  type ExportStudioScope,
} from './exportStudioLink';
import {
  EXPORT_STUDIO_STEP_ORDER,
  describeStudioSourceFailure,
  isExportStudioStep,
  resolveResumableStep,
  type ExportStudioLinkIssue,
  type ExportStudioStep,
} from './exportStudioUrlState';
import type { ExportedArtifactSummary } from './ExportDialog';
import { ExportJobDeliveryPanel } from '../../export-studio/delivery/ExportJobDeliveryPanel';
import { registryFormatFor, type RegistryPushSource } from '../../export-studio/delivery/registryPushModel';
import { ExportPresetPicker, SavePresetForm } from '../../export-studio/presets/ExportPresetControls';
import {
  applyPresetToStudio,
  disabledPresetNotice,
  selectionSignature,
  type ExportPreset,
  type PresetInPlay,
  type PresetTarget,
} from '../../export-studio/presets/exportPresetsModel';
import { fetchExportPresets } from '../../export-studio/presets/exportPresetsApi';
import { StudioAutoExportToggle } from '../../export-studio/presets/StudioAutoExportToggle';
import { exportStudioTabHref } from '../../export-studio';
import {
  changedOptions,
  exportTargetCards,
  filterSameFormatTargets,
  optionFieldsFromSchema,
  resolveExportDialect,
  tierLabel,
  tierTone,
  validateExportOptions,
  type ExportTargetCard,
} from './exportTargetCatalog';

interface ExportStudioProps {
  /** The artifact (project / catalog-item) id to export — export is version-scoped. */
  artifact: string;
  /** Human name of the source, shown in the header; falls back to the id. */
  artifactLabel?: string | null;
  /** The revision to export (UUID or version label); the latest revision when omitted. */
  version?: string | null;
  /** A target emitter key to pre-select (carried from the ExportDialog escalation). */
  initialTarget?: string | null;
  /**
   * Non-default option overrides to pre-fill for {@link initialTarget}, so a "re-run in Studio"
   * (MFX-41.3) reproduces the prior run's configuration. Applied over the target's defaults once,
   * during the same seeding pass that selects the target; ignored without an `initialTarget`.
   */
  initialOptions?: Record<string, unknown> | null;
  /**
   * The stepper stop the deep link asked to resume on (MFX-41.4). Clamped to what the link can
   * actually establish — a link cannot carry a verify verdict, so `review` resumes at Verify.
   */
  initialStep?: string | null;
  /**
   * An export preset (id or name) to apply once the targets load (MFX-46.4) — the Presets tab's
   * **Open in Studio**, carried through the Source picker. Applied once; a preset that no longer
   * exists is explained in the preset notice.
   */
  initialPreset?: string | null;
  /**
   * Notices the route's URL parser already produced (unreadable options, redacted credentials),
   * rendered with the ones the Studio derives once the target registry has loaded (MFX-41.4).
   */
  linkIssues?: ExportStudioLinkIssue[];
  /** The workspace's name, the first crumb (HIVE-11.11b); `Home` until it is known. */
  workspaceName?: string | null;
  /** Where the export was launched from — resolves the back link (Versions vs Catalog). */
  origin?: string | null;
  /**
   * The source's original import format (e.g. `graphql`), when known (catalog sources). Hides the
   * redundant same-format target and offers the original source unchanged instead.
   */
  sourceFormat?: string | null;
  /** Called after a successful generate, so an entry point can record it as a recent export. */
  onGenerated?: (summary: ExportedArtifactSummary) => void;
  /** The Export · SDK & branding tab strip, drawn under the header (HIVE-12.2). */
  tabs?: ReactNode;
}

type StudioStep = ExportStudioStep;


const STEP_ORDER: readonly StudioStep[] = EXPORT_STUDIO_STEP_ORDER;

/** A stable empty default, so the `linkIssues` prop never changes identity between renders. */
const EMPTY_LINK_ISSUES: ExportStudioLinkIssue[] = [];

/**
 * Seed an options form for a target: every option at its default, overridden by the matching keys
 * of a deep link's overrides. Foreign keys are ignored, so a stale or hand-edited link can never
 * inject an option the target does not have.
 *
 * @param card The selected target card.
 * @param seedOptions The link's overrides (or null for a plain default seed).
 * @returns The option values to render, plus the seed keys the target does not define.
 */
function seedOptionValues(
  card: ExportTargetCard,
  seedOptions?: Record<string, unknown> | null,
): { values: Record<string, unknown>; foreignKeys: string[] } {
  const values: Record<string, unknown> = {};
  const fields = optionFieldsFromSchema(card.entry.options_schema, card.entry.default_options);
  for (const field of fields) {
    values[field.key] =
      seedOptions && Object.prototype.hasOwnProperty.call(seedOptions, field.key)
        ? seedOptions[field.key]
        : field.defaultValue;
  }
  const known = new Set(fields.map((field) => field.key));
  const foreignKeys = seedOptions ? Object.keys(seedOptions).filter((key) => !known.has(key)) : [];
  return { values, foreignKeys };
}

/**
 * ExportStudio — the full-page export workspace (MFX-41.1, #4348).
 *
 * The ExportDialog (MFX-6.1) is the quick modal path; the Studio is where an enterprise user can
 * *work* an export: a numbered stepper **Source → Target → Options → Verify → Review & Generate**
 * over the same registry-driven target grid and generated options form the dialog uses (shared
 * components, not forks). Each step gates forward navigation — no Verify until a target is picked,
 * no Options step advance until the options validate, and no Generate until the Verify workbench
 * (MFX-42.1) has run and returned a passing verdict (or a lossy one the user acknowledged). The
 * stepper's state (selected target, option values, verify verdict) survives moving back and forth
 * between steps.
 *
 * The route is always scoped to a source (`artifact` [+ `version`]); it is never a bare global
 * screen. The ExportDialog's "Open in Export Studio" footer action lands here with the source —
 * and, when one was picked, the target — pre-selected.
 */
export function ExportStudio({
  artifact,
  artifactLabel,
  version = null,
  initialTarget = null,
  initialOptions = null,
  initialStep = null,
  initialPreset = null,
  linkIssues = EMPTY_LINK_ISSUES,
  origin = null,
  sourceFormat = null,
  workspaceName = null,
  onGenerated,
  tabs,
}: ExportStudioProps) {
  const [step, setStep] = useState<StudioStep>('source');
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [optionValues, setOptionValues] = useState<Record<string, unknown>>({});
  /** Whether the user acknowledged a lossy conversion ("Export anyway"). */
  const [acknowledged, setAcknowledged] = useState(false);
  // MFX-38.4: the delivery profiles a new export is delivered with as soon as it completes.
  const [deliveryProfileIds, setDeliveryProfileIds] = useState<string[]>([]);
  /** The emitted document being reviewed on the Review step, once generated + downloaded. */
  const [emitted, setEmitted] = useState<EmittedArtifact | null>(null);
  /** The emitted bundle when the target produced multiple files (MFX-43.2); null for single-file. */
  const [bundle, setBundle] = useState<BundleManifest | null>(null);
  /** A pending "open this finding in the Review editor" request (MFX-43.3), from a lens click. */
  const [problemReveal, setProblemReveal] = useState<ProblemRevealRequest | null>(null);
  /** Monotonic nonce so re-clicking the same finding still re-triggers the reveal. */
  const revealNonce = useRef(0);
  /** The manifest explorer's selected entity (IXH-4.1), shared by the tree and the viewer. */
  const [selectedEntityKey, setSelectedEntityKey] = useState<string | null>(null);
  /** A pending "reveal this entity in the code" request (a manifest tree click). */
  const [entityReveal, setEntityReveal] = useState<EntityRevealRequest | null>(null);
  /**
   * Which Review-step surface owns the evidence drawer for the shared entity selection
   * (IXH-4.3). The mapping graph and the loss heatmap render over the same manifest and the
   * same selection, so the evidence has to appear beside the one the user selected from —
   * otherwise one selection opens two identical drawers. The mapping graph owns it by
   * default; every other selection path (the explorer tree, a code-line click) hands it back.
   */
  const [evidenceSurface, setEvidenceSurface] = useState<'mapping' | 'heatmap'>('mapping');
  /** Monotonic nonce so re-selecting the same entity still re-triggers the reveal. */
  const entityRevealNonce = useRef(0);
  const [error, setError] = useState<string | null>(null);
  // MFX-46.5: a generated artifact that could not be fetched for Review — shown by the viewer with Retry.
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [downloadAttempt, setDownloadAttempt] = useState(0);
  /**
   * The validation report from a validation-gate job failure (MFX-46.2). When set, the Verify
   * step renders it in place of the last verify result so the user sees exactly what the real emit
   * was rejected for, and the Generate gate re-locks until they re-verify.
   */
  const [jobValidationOverride, setJobValidationOverride] = useState<EmittedValidationReport | null>(
    null,
  );

  const {
    response,
    loading,
    error: targetsError,
    status: targetsStatus,
    code: targetsErrorCode,
    retry: retryTargets,
    stale: staleTargets,
  } = useExportTargets(true, artifact, version);
  // IXH-2.4: rank the same targets by expected outcome — source lint grade, projected fidelity,
  // capability fit, and the tenant's export policy — so the grid leads with the best bet and shows
  // a policy-blocked target as blocked rather than as just another card.
  const { report: preflight, readiness } = useExportPreflight(true, artifact, version);
  const [targetOrder, setTargetOrder] = useState<ExportTargetOrder>('readiness');
  // E1-3: "Several targets" — one job to 2+ targets, each with its defaults (Options is skipped);
  // Verify is one multi-target dry run, Generate one job whose `.zip` holds a folder per target.
  const [multiMode, setMultiMode] = useState(false);
  const [multiKeys, setMultiKeys] = useState<string[]>([]);
  const [multiVerified, setMultiVerified] = useState(false);
  // MFX-39.3: options for "Several targets", by target key — set by applying a multi-target preset
  // (the checklist itself exports each target with its defaults).
  const [multiOptions, setMultiOptions] = useState<Record<string, Record<string, unknown>>>({});
  /** What the last preset apply did, or could not do, shown under the picker. */
  const [presetNotice, setPresetNotice] = useState<string | null>(null);
  // MFX-46.4: the preset just applied or saved, and the selection it stood for — while the selection
  // still matches, it is the preset "Auto-export on publish" subscribes this project to.
  const [presetInPlay, setPresetInPlay] = useState<PresetInPlay | null>(null);
  /**
   * The Overlays step's chain (GVM-4.2), in application order. Sent on Verify and on Generate so
   * both describe the overlaid document; an empty chain sends nothing.
   */
  const [overlays, setOverlays] = useState<ExportStudioOverlay[]>([]);
  const overlayField = useMemo(() => overlaysRequestField(overlays), [overlays]);
  /**
   * The revision's stored overlay chain (GVM-4.3): applied by the server before `overlays` unless
   * the Overlays step switches it off, which sends `apply_stored_overlays: false`.
   */
  const storedOverlays = useStoredOverlayChain(artifact, version);
  const applyStoredOverlays = storedOverlays.apply;
  // Drop the redundant same-format target (e.g. GraphQL→GraphQL); the "Original source" option
  // replaces it when the source's format is known.
  const cards = useMemo(
    // A target the link asked for is kept even when it is the source's own format (CDG-5.3 push-back).
    () => filterSameFormatTargets(exportTargetCards(response), sourceFormat, initialTarget),
    [response, sourceFormat, initialTarget],
  );
  const backTarget = useMemo(() => resolveStudioBack(origin), [origin]);
  const selected = useMemo(
    () => cards.find((card) => card.key === selectedKey) ?? null,
    [cards, selectedKey],
  );
  const optionFields = useMemo(
    () =>
      selected
        ? optionFieldsFromSchema(selected.entry.options_schema, selected.entry.default_options)
        : [],
    [selected],
  );
  const validation = useMemo(
    () => validateExportOptions(optionFields, optionValues),
    [optionFields, optionValues],
  );
  // FMT-3.2: the version a multi-version target will actually emit (AsyncAPI 3.1 vs its 2.6
  // downgrade). The card's tier badge is computed for the source before any option is picked,
  // so this is what makes the choice visible where the target is chosen and reviewed.
  const dialect = useMemo(
    () => resolveExportDialect(selected?.entry, optionValues),
    [selected, optionValues],
  );
  // Only the non-default overrides are sent (to verify and to generate), so the two dry-run and
  // real emits share one configuration — a verify verdict always describes what Generate produces.
  const changedOpts = useMemo(
    () => (selected ? changedOptions(optionValues, selected.entry.default_options) : null),
    [selected, optionValues],
  );

  /**
   * Whether verification re-runs itself (debounced) after every configuration change — the
   * explicit "Verify automatically" opt-in (MFX-42.6). Off by default: a verify is a real emit,
   * so the user asks for the convenience rather than paying for it silently.
   */
  const [autoVerify, setAutoVerify] = useState(false);

  // The one-call, pre-generation Verify (MFX-42.1): a manual "Run verification" dry-run that
  // returns all three lenses (fidelity + validation + lint) and a go/no-go verdict without
  // emitting an artifact. Its result lives here so the Review step shows the same verdict.
  //
  // The hook keys every result by its (source, target, options) configuration (MFX-42.6): a
  // verdict is exposed only while it still describes what is configured, so changing a target or
  // an option re-locks Generate on its own, and returning to a configuration verified earlier in
  // the session re-displays its verdict instantly instead of re-running the dry-run.
  const {
    result: verifyResult,
    running: verifyRunning,
    hasRun: verifyHasRun,
    error: verifyError,
    run: runVerify,
    reset: resetVerify,
    fromCache: verifyFromCache,
  } = useExportVerify(artifact, version, selectedKey, changedOpts, {
    overlays: overlayField,
    applyStoredOverlays,
    // Only while the Verify step is showing: a dry-run is a real emit, so browsing the target grid
    // with the opt-in on must not fire one per card the user tries. A change made on an earlier
    // step verifies itself the moment the user arrives at Verify, which is when it is needed.
    auto: autoVerify && step === 'verify',
  });
  const verifyVerdict = verifyResult ? deriveVerifyVerdict(verifyResult) : null;

  // MFX-46.5: every verify verdict (or a verification that could not run), and each time a lossy
  // verdict asks for the acknowledgement — once per result, never for a cached replay of the same one.
  const reportedVerify = useRef<unknown>(null);
  useEffect(() => {
    const outcome = verifyResult ?? verifyError;
    if (!outcome || reportedVerify.current === outcome) return;
    reportedVerify.current = outcome;
    if (!verifyResult) {
      void trackStudioEvent({ kind: 'verify_verdict', verdict: 'error' });
      return;
    }
    const verdict = deriveVerifyVerdict(verifyResult);
    void trackStudioEvent({ kind: 'verify_verdict', verdict });
    if (verdict === 'lossy' || verdict === 'severe') void trackStudioEvent({ kind: 'lossy_prompt_shown', verdict });
  }, [verifyResult, verifyError]);
  /** The acknowledgement ticked (or typed) on Verify — counted for the acknowledge-lossy rate. */
  const onAcknowledgedChange = useCallback(
    (value: boolean) => {
      setAcknowledged(value);
      if (value && (verifyVerdict === 'lossy' || verifyVerdict === 'severe')) {
        void trackStudioEvent({ kind: 'lossy_acknowledged', verdict: verifyVerdict });
      }
    },
    [verifyVerdict],
  );

  // The on-demand round-trip comparison (IXH-4.4): emit → re-import → diff → reconcile with
  // the fidelity report, run only when the Review step's panel action asks for it (there is
  // deliberately no auto mode — the loop is a real emit *plus* a real re-import). Results are
  // keyed by the same (source, target, options) configuration a verify verdict is, so a
  // changed option drops the comparison on its own and re-entering a configuration measured
  // earlier in the session restores it instantly.
  const roundtrip = useExportRoundtrip(artifact, version, selectedKey, changedOpts);
  /**
   * Whether the Fidelity lens asked to see the round trip (MFX-43.4): the comparison panel then
   * also renders on the Verify step, under the lenses. A different target starts unasked again.
   */
  const [roundtripOnVerify, setRoundtripOnVerify] = useState(false);
  useEffect(() => {
    setRoundtripOnVerify(false);
  }, [selectedKey]);
  const runRoundtrip = roundtrip.run;
  const roundtripHasRun = roundtrip.hasRun;
  const roundtripRunning = roundtrip.running;
  /** The Fidelity lens's "See what a round-trip changes": show the panel and run it once. */
  const seeRoundtrip = useCallback(() => {
    setRoundtripOnVerify(true);
    if (!roundtripHasRun && !roundtripRunning) runRoundtrip();
  }, [runRoundtrip, roundtripHasRun, roundtripRunning]);

  // The mock-server test drive (MFX-44.5): serve the emitted artifact as a live API for a few
  // minutes and send it real requests. Enabled only once Review is actually showing a generated
  // artifact — a mock of a document the user has not produced yet would describe nothing — and
  // capability-gated beyond that, so a target the mock engine cannot serve renders no panel.
  const mockTestDrive = useExportMockTestDrive(
    artifact,
    version,
    selectedKey,
    changedOpts,
    step === 'review',
  );

  // The async export job (MFX-46.2): Generate submits a job that runs the emit → fidelity →
  // validate → package pipeline and reports staged progress. The tracker keeps polling across
  // navigation and toasts on background completion, so `job` reflects the current run for this
  // source even after leaving and returning.
  const { job, submitting, start, retry, cancel, clear } = useExportJob(artifact, version);
  const jobStatus = job?.status ?? null;
  const jobState = jobStatus?.state ?? null;
  const jobCompleted = jobState === 'completed' && !jobStatus?.result?.dry_run;

  // MFX-44.6: the target's toolchain checks (`buf lint`, `tsp compile`…), run on demand against the
  // completed job's artifact the Review step shows. Keyed by configuration + job, so another target,
  // option or generate starts with no results; the settled ones attach to the verify report below.
  const toolChecks = useExportToolChecks({
    artifact,
    version,
    target: selectedKey,
    options: changedOpts,
    jobId: jobCompleted ? (job?.jobId ?? null) : null,
  });
  // The delivery gate's decision, when it has something to say (IXH-2.5): a warning on a delivered
  // artifact, or the reasons a blocked delivery was refused. A clean allow yields null.
  const deliveryDecision = jobStatus ? deliveryReportFor(jobStatus) : null;

  // When the Verify step is showing a validation-gate override, the last verify verdict no longer
  // reflects reality: present it as `invalid` and re-lock Generate until the user re-verifies.
  const displayVerifyResult =
    jobValidationOverride && verifyResult
      ? { ...verifyResult, validation: jobValidationOverride, verdict: 'invalid' as const }
      : verifyResult;
  const displayVerifyVerdict = jobValidationOverride ? ('invalid' as const) : verifyVerdict;

  // Catalog-launched exports (MFX-41.2) show the item's provenance on the Source step so a
  // non-OpenAPI import is recognizable before a target is chosen. The context is advisory: it
  // never gates the export, so a failed fetch simply hides the extra pills.
  const isCatalogSource = origin === 'catalog';
  const { context: catalogContext } = useCatalogSourceContext(isCatalogSource, artifact);
  // Prefer the URL-carried format (instant, no round-trip) and fall back to the fetched context.
  const catalogFormat = sourceFormat ?? catalogContext?.sourceFormat ?? null;

  const sourceLabel = artifactLabel || artifact;
  const versionLabel = response?.version_label || version || 'latest';

  // The source's own catalog lint report, linked from the Verify lint lens's distinguishing note so
  // the emitted-artifact lint is never conflated with the source's catalog lint (MFX-42.3). Only
  // catalog sources have a catalog detail (with its Lint & Score tab) to link to.
  const sourceLintReport = useMemo(
    () =>
      isCatalogSource
        ? { href: `/ade/dashboard/api-library/${encodeURIComponent(artifact)}`, label: sourceLabel }
        : null,
    [isCatalogSource, artifact, sourceLabel],
  );

  const fidelity = selected?.entry.fidelity ?? null;

  // The one-line "which configuration is this verdict for" caption under the verdict banner
  // (MFX-42.6): the target plus the option overrides the verification was measured with.
  const verifyConfigSummary = useMemo(
    () =>
      selected
        ? describeVerifyConfig({
            targetLabel: selected.entry.descriptor.label,
            options: changedOpts,
          })
        : null,
    [selected, changedOpts],
  );

  // Guards the "fetch the completed artifact once" effect so a re-render never re-downloads.
  const downloadedJobRef = useRef<string | null>(null);

  /**
   * Forget the active export job and any generated artifact — called whenever the configuration
   * changes (a new target or option), so a stale job/preview from the previous config never
   * lingers into a new Generate.
   */
  const clearActiveJob = useCallback(() => {
    clear();
    setJobValidationOverride(null);
    setEmitted(null);
    downloadedJobRef.current = null;
  }, [clear]);

  /**
   * Select a target card and seed the options form with that target's defaults. When `seedOptions`
   * is given (a re-run's prior overrides, MFX-41.3), its values replace the defaults for the
   * matching option keys — foreign keys are ignored, so a stale or hand-edited override can never
   * inject an option the target doesn't have.
   */
  const selectCard = useCallback(
    (card: ExportTargetCard, seedOptions?: Record<string, unknown> | null) => {
      if (!card.available) return;
      setSelectedKey(card.key);
      setError(null);
      // A different target is a different conversion: its loss and acknowledgement must be
      // re-established, and any artifact/bundle from the previous target no longer describes it.
      // The verdict needs no explicit reset — it is keyed by configuration (MFX-42.6), so it
      // disappears with the target and reappears (from the session cache) if the user comes back.
      setAcknowledged(false);
      setEmitted(null);
      setBundle(null);
      setProblemReveal(null);
      setOptionValues(seedOptionValues(card, seedOptions).values);
    },
    [],
  );

  // The deep link's own state, captured once at mount (MFX-41.4). The Studio writes its session
  // back into the address bar, which re-renders the route with fresh props — reading these from a
  // ref keeps the restore describing the link the user actually opened.
  const link = useRef({ target: initialTarget, options: initialOptions, step: initialStep });
  /** Notices derived once the registry has loaded: an unknown/unavailable target, foreign options. */
  const [resolvedIssues, setResolvedIssues] = useState<ExportStudioLinkIssue[]>(EMPTY_LINK_ISSUES);
  /** False until the deep link has been restored — the URL is not rewritten before then. */
  const [restored, setRestored] = useState(false);

  // Restore the deep link once the target registry has settled (MFX-41.1 escalation, MFX-41.3
  // re-run overrides, MFX-41.4 resumable step). Runs at most once, so a later manual re-pick is
  // never overwritten, and degrades every unverifiable part of the link into a notice: an
  // unregistered or unavailable target lands the user on the Target step with an explanation
  // instead of a silently empty selection.
  const restoring = useRef(false);
  useEffect(() => {
    if (restoring.current || loading) return;
    // Wait for the registry to settle either way; a failed load is explained by its own notice.
    if (!response && !targetsError) return;
    restoring.current = true;
    // A source that would not load is explained by its own notice; nothing about the link's target
    // can be judged against a registry that never arrived, so do not pile a second notice on top.
    if (!response) {
      setRestored(true);
      return;
    }
    const issues: ExportStudioLinkIssue[] = [];
    const requestedTarget = link.current.target;
    const card = requestedTarget ? cards.find((c) => c.key === requestedTarget) ?? null : null;
    let hasTarget = false;
    let optionsValid = false;
    if (requestedTarget && !card) {
      issues.push({
        code: 'target-unknown',
        message: `This link's target (“${requestedTarget}”) is not available for this source. Choose a target below to continue.`,
      });
    } else if (card && !card.available) {
      issues.push({
        code: 'target-unavailable',
        message: `This link's target (${card.entry.descriptor.label}) cannot run for this source${
          card.entry.descriptor.unavailable_reason
            ? `: ${card.entry.descriptor.unavailable_reason}`
            : '.'
        } Choose another target below.`,
      });
    } else if (card) {
      const { values, foreignKeys } = seedOptionValues(card, link.current.options);
      hasTarget = true;
      optionsValid = validateExportOptions(
        optionFieldsFromSchema(card.entry.options_schema, card.entry.default_options),
        values,
      ).valid;
      if (foreignKeys.length > 0) {
        issues.push({
          code: 'options-foreign',
          message: `${foreignKeys.join(', ')} ${
            foreignKeys.length === 1 ? 'is not an option' : 'are not options'
          } of ${card.entry.descriptor.label} and ${
            foreignKeys.length === 1 ? 'was' : 'were'
          } ignored.`,
        });
      }
      selectCard(card, link.current.options);
    }
    if (issues.length > 0) setResolvedIssues(issues);
    const requestedStep = isExportStudioStep(link.current.step) ? link.current.step : null;
    // A target the link could not honour is worth landing on even when no step was carried: the
    // Target step is where the user resolves it.
    const targetProblem = issues.some(
      (issue) => issue.code === 'target-unknown' || issue.code === 'target-unavailable',
    );
    if (requestedStep || targetProblem) {
      setStep(
        resolveResumableStep(requestedStep ?? 'target', { hasTarget, optionsValid }),
      );
    }
    setRestored(true);
  }, [loading, response, targetsError, cards, selectCard]);

  const setOption = useCallback(
    (key: string, value: unknown) => {
      setOptionValues((current) => ({ ...current, [key]: value }));
      // The configuration changed: the prior verdict no longer describes what Generate would
      // produce, so the gate re-locks on its own — the verdict is keyed by configuration
      // (MFX-42.6) and simply stops matching. Acknowledgement is a decision about *that* verdict,
      // so it clears with it, and any already-generated artifact/bundle is stale. With "Verify
      // automatically" on, the new configuration re-verifies itself after a short debounce.
      setAcknowledged(false);
      setEmitted(null);
      setBundle(null);
      setProblemReveal(null);
      clearActiveJob();
    },
    [clearActiveJob],
  );

  /** Turn "Several targets" on or off; turning it on starts from the single target picked so far. */
  const toggleMultiMode = useCallback(
    (on: boolean) => {
      setMultiMode(on);
      setMultiVerified(false);
      setMultiKeys(on && selectedKey ? [selectedKey] : []);
    },
    [selectedKey],
  );

  /** Tick or untick one target of the "Several targets" checklist (a change re-opens Verify). */
  const toggleMultiKey = useCallback((key: string) => {
    // MFX-46.5: a target ticked under "Several targets" is a target chosen, too.
    if (!multiKeys.includes(key)) void trackStudioEvent({ kind: 'target_chosen', target: key, mode: 'multi' });
    setMultiVerified(false);
    setMultiKeys((keys) => (keys.includes(key) ? keys.filter((k) => k !== key) : [...keys, key]));
    // An unticked target forgets the options a preset gave it.
    setMultiOptions((current) => Object.fromEntries(Object.entries(current).filter(([k]) => k !== key)));
  }, [multiKeys]);

  const multiBody = useMemo(() => {
    // MFX-39.3 / 38.4: a preset's per-target options, and the delivery profiles ticked on Review.
    const body = withTargetOptions(
      multiTargetJobBody(artifact, version, multiKeys, false, overlayField, applyStoredOverlays),
      multiOptions,
    );
    return deliveryProfileIds.length > 0 ? { ...body, delivery_profiles: deliveryProfileIds } : body;
  }, [artifact, version, multiKeys, overlayField, applyStoredOverlays, multiOptions, deliveryProfileIds]);

  /**
   * Apply an export preset (MFX-39.3): a one-target preset selects its card with its options; a
   * multi-target one ticks its targets under "Several targets" with theirs; its delivery profile is
   * ticked for Review. A target this source cannot export to is named in the notice instead.
   */
  const applyPreset = useCallback(
    (preset: ExportPreset) => {
      // #8016: a preset that targets a removed format is never applied; the notice says why.
      const refused = disabledPresetNotice(preset);
      if (refused) {
        setPresetNotice(refused);
        return;
      }
      const applied = applyPresetToStudio(preset, cards);
      clearActiveJob();
      let appliedTargets: PresetTarget[] = [];
      if (applied.single) {
        const { card, options } = applied.single;
        setMultiMode(false);
        setMultiOptions({});
        selectCard(card, options);
        appliedTargets = [
          { target: card.key, options: changedOptions(seedOptionValues(card, options).values, card.entry.default_options) },
        ];
      } else if (applied.multi) {
        const { keys, options } = applied.multi;
        setMultiMode(true);
        setMultiVerified(false);
        setMultiKeys(keys);
        setMultiOptions(options);
        appliedTargets = keys.map((key) => ({ target: key, options: options[key] ?? null }));
      }
      setDeliveryProfileIds(applied.deliveryProfiles);
      // Partly applied (a target this source lacks) is not the preset: auto-export would run all of it.
      setPresetInPlay(
        applied.missing.length === 0
          ? { preset, signature: selectionSignature(appliedTargets, applied.deliveryProfiles) }
          : null,
      );
      setPresetNotice(
        applied.missing.length > 0
          ? `Applied ${preset.name}, except ${applied.missing.join(', ')}, which this source cannot export to.`
          : `Applied ${preset.name}.`,
      );
    },
    [cards, clearActiveJob, selectCard],
  );

  /** What "Save as preset" saves: the targets Generate would export, with their changed options. */
  const presetTargets = useMemo<PresetTarget[]>(() => {
    if (multiMode) return multiKeys.map((key) => ({ target: key, options: multiOptions[key] ?? null }));
    return selected
      ? [{ target: selected.key, options: changedOptions(optionValues, selected.entry.default_options) }]
      : [];
  }, [multiMode, multiKeys, multiOptions, selected, optionValues]);
  /** The preset in play, while the selection is still the one it was applied or saved as (MFX-46.4). */
  const activePreset =
    presetInPlay && presetInPlay.signature === selectionSignature(presetTargets, deliveryProfileIds)
      ? presetInPlay.preset
      : null;
  const onPresetSaved = useCallback(
    (preset: ExportPreset) =>
      setPresetInPlay({ preset, signature: selectionSignature(presetTargets, deliveryProfileIds) }),
    [presetTargets, deliveryProfileIds],
  );

  // MFX-46.4: a link naming a preset (the Presets tab's "Open in Studio") applies it once, after the
  // deep link is restored and the targets have loaded.
  const presetLink = useRef(initialPreset);
  useEffect(() => {
    const wanted = presetLink.current;
    if (!wanted || !restored || cards.length === 0) return;
    presetLink.current = null;
    let live = true;
    fetchExportPresets()
      .then((presets) => {
        if (!live) return;
        const found = presets.find((p) => p.id === wanted) ?? presets.find((p) => p.name === wanted);
        if (found) applyPreset(found);
        else setPresetNotice(`The preset “${wanted}” in this link no longer exists. Choose one below.`);
      })
      .catch(() => live && setPresetNotice('The presets could not be loaded. Choose a target below.'));
    return () => {
      live = false;
    };
  }, [restored, cards, applyPreset]);
  const targetLabels = useMemo(
    () => Object.fromEntries(cards.map((card) => [card.key, card.entry.descriptor.label])),
    [cards],
  );
  const onMultiVerified = useCallback(
    (status: ExportJobStatus) => setMultiVerified(status.state === 'completed'),
    [],
  );

  /** Pick a target from the grid — a manual re-pick forgets any job from the previous target. */
  const handleSelectCard = useCallback(
    (card: ExportTargetCard) => {
      clearActiveJob();
      selectCard(card);
      // Whatever the link could not honour about *its* target is now moot: the user just chose one.
      setResolvedIssues(EMPTY_LINK_ISSUES);
      // MFX-46.5: which targets people choose.
      if (card.available) void trackStudioEvent({ kind: 'target_chosen', target: card.key, mode: 'single' });
    },
    [clearActiveJob, selectCard],
  );

  // Resume a job that is still running (or finished) for this source after navigating away and
  // back (MFX-46.2 / MFX-41.4): once the targets load, re-select the job's target and land on the
  // Review step so the staged progress (or the result) is where the user left it. Runs at most
  // once, and never fights an explicit target already chosen this mount.
  const resumed = useRef(false);
  useEffect(() => {
    if (resumed.current || !job || cards.length === 0) return;
    resumed.current = true;
    if (selectedKey) return;
    const card = cards.find((c) => c.key === job.params.target);
    if (!card) return;
    selectCard(card, job.params.options);
    setStep('review');
  }, [job, cards, selectedKey, selectCard]);

  /** Submit an export job for the selected target (MFX-46.2); progress renders on Review. */
  const handleGenerate = useCallback(() => {
    if (!selected) return;
    setError(null);
    setEmitted(null);
    setBundle(null);
    setProblemReveal(null);
    downloadedJobRef.current = null;
    const acceptedSnapshot =
      displayVerifyResult?.fidelity?.projection?.manifest_hash ?? null;
    start({
      target: selected.key,
      targetLabel: selected.entry.descriptor.label,
      options: changedOptions(optionValues, selected.entry.default_options),
      // A conversion past the lossy acknowledgement is confirmed, so the transcoding guard
      // (MFX-3.3) does not fail a severe-but-acknowledged job.
      confirm: acknowledged,
      acknowledgedSnapshot: acceptedSnapshot,
      overlays: overlayField,
      applyStoredOverlays,
      deliveryProfiles: deliveryProfileIds,
    });
  }, [
    selected,
    optionValues,
    acknowledged,
    displayVerifyResult,
    start,
    overlayField,
    applyStoredOverlays,
    deliveryProfileIds,
  ]);

  /**
   * Run verification, dropping any validation-gate override so the fresh result shows.
   *
   * @param force True for the explicit re-run/retry actions, which re-measure the conversion
   *   instead of re-displaying this session's cached verdict for the same configuration.
   */
  const handleRunVerify = useCallback(
    (force?: boolean) => {
      setJobValidationOverride(null);
      void runVerify(force);
    },
    [runVerify],
  );

  /** Route a validation-gate job failure back to the Verify lenses with its findings loaded. */
  const handleFixInVerify = useCallback(
    (validation: EmittedValidationReport | null) => {
      setJobValidationOverride(validation);
      clear();
      downloadedJobRef.current = null;
      setStep('verify');
    },
    [clear],
  );

  /** Acknowledge a severe conversion and re-submit the job with confirmation (MFX-3.3). */
  const handleAcknowledgeAndRetry = useCallback(() => {
    setAcknowledged(true);
    void retry({ confirm: true });
  }, [retry]);

  /** Route a stale-preview failure back to Verify so the user re-runs and re-acknowledges (EFP-3.1). */
  const handleRefreshPreview = useCallback(() => {
    clear();
    downloadedJobRef.current = null;
    setAcknowledged(false);
    resetVerify();
    setStep('verify');
  }, [clear, resetVerify]);

  // Once a real export job completes, fetch its emitted artifact (single document or bundle) so the
  // Review step can preview and download it, and record the recent export. Runs once per job id.
  useEffect(() => {
    const result = jobStatus?.state === 'completed' ? jobStatus.result : null;
    if (!job?.jobId || !result || result.dry_run) return;
    // Compare the key the job was submitted with: `result.target` is the resolved format, which
    // differs for some targets (`protobuf` resolves to `proto3`) (REL-13, #8103).
    const targetKey = job.params.target;
    if (!selected || selected.key !== targetKey) return;
    if (downloadedJobRef.current === job.jobId) return;
    const jobId = job.jobId;
    downloadedJobRef.current = jobId;
    let cancelled = false;
    let settled = false;
    void (async () => {
      setDownloadError(null);
      try {
        const res = await fetch(`/api/export/jobs/${encodeURIComponent(jobId)}/download`, {
          credentials: 'include',
        });
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          throw new Error(
            typeof data?.error === 'string'
              ? data.error
              : 'The export generated but the artifact could not be downloaded.',
          );
        }
        const contentType = res.headers.get('content-type') || result.media_type || '';
        const bytes = new Uint8Array(await res.arrayBuffer());
        const filename = filenameFromDisposition(res.headers.get('content-disposition'));
        if (cancelled) return;
        let emittedFilename = `${artifact}-${targetKey}.txt`;
        if (looksLikeZip(bytes, contentType)) {
          const files = await readZip(bytes);
          const manifest = buildBundleManifest(
            files.map((file) => ({ path: file.path, text: file.text })),
          );
          setBundle(manifest);
          setProblemReveal(null);
          const primary = manifest.files[0];
          emittedFilename = primary.path;
          setEmitted({
            filename: primary.path,
            mediaType: primary.mediaType,
            text: primary.text,
          });
        } else {
          const text = new TextDecoder('utf-8').decode(bytes);
          emittedFilename = filename || `${artifact}-${targetKey}.txt`;
          setBundle(null);
          setEmitted({ filename: emittedFilename, mediaType: contentType, text });
        }
        const targetCard = cards.find((card) => card.key === targetKey);
        if (targetCard) {
          onGenerated?.({
            targetKey: targetCard.key,
            targetLabel: targetCard.entry.descriptor.label,
            tier: (targetCard.entry.fidelity ?? verifyResult?.fidelity?.summary)?.tier ?? null,
            preservedPercent:
              (targetCard.entry.fidelity ?? verifyResult?.fidelity?.summary)?.preserved_percent ?? null,
            filename: emittedFilename,
            options: job.params.options,
          });
        }
        settled = true;
      } catch (e) {
        if (cancelled) return;
        // Allow the fetch to be retried (Retry by the viewer) after a transient download error.
        downloadedJobRef.current = null;
        setDownloadError(
          e instanceof Error ? e.message : 'The generated artifact could not be downloaded.',
        );
        settled = true;
      }
    })();
    return () => {
      cancelled = true;
      if (!settled && downloadedJobRef.current === jobId) {
        downloadedJobRef.current = null;
      }
    };
    // `jobStatus` is derived from `job`; depending on `job` alone keeps this to one run per job id.
  }, [job, jobStatus, artifact, selected, cards, onGenerated, downloadAttempt, verifyResult]);

  // MFX-46.3: an Avro, JSON Schema or Protobuf export can also be registered on a schema registry.
  const registryFormat = selected ? registryFormatFor(selected.key, selected.entry.descriptor.format) : null;
  const registrySource = useMemo<RegistryPushSource | null>(
    () =>
      registryFormat
        ? { format: registryFormat, artifact, version: version ?? null, options: changedOpts ?? null }
        : null,
    [registryFormat, artifact, version, changedOpts],
  );

  /** Download the generated document as its single file. */
  const handleDownloadFile = useCallback(() => {
    if (!emitted) return;
    downloadBlob(
      new Blob([emitted.text], { type: emitted.mediaType || 'text/plain' }),
      emitted.filename,
    );
  }, [emitted]);

  /**
   * Download the generated export as a `.zip` built client-side. For a multi-file bundle every
   * member is packed (MFX-43.2); for a single document the one file is packed as before.
   */
  const handleDownloadZip = useCallback(() => {
    if (!emitted && !bundle) return;
    try {
      const entries = bundle
        ? bundle.files.map((file) => ({ path: file.path, content: file.text }))
        : [{ path: emitted!.filename, content: emitted!.text }];
      const zipName = zipFilenameFor(bundle ? bundle.primaryPath : emitted!.filename);
      const bytes = buildZip(entries);
      downloadBlob(new Blob([bytes], { type: 'application/zip' }), zipName);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The zip download failed. Try again.');
    }
  }, [bundle, emitted]);

  // Per-file finding counts for the bundle tree/tabs badges (MFX-43.2): the Verify lenses' located
  // validation + lint findings, bucketed by the bundle file they name.
  const bundleFindingCounts = useMemo(
    () =>
      countFindingsByFile(
        verifyResult?.validation.findings ?? [],
        verifyResult?.lint?.findings ?? [],
      ),
    [verifyResult],
  );

  // The Verify lenses' located problems (MFX-43.3): findings with a real line number, unified
  // across validation + lint. These drive the Review viewers' markers/gutter/problems list and
  // the lenses' click-through rows.
  const locatedProblems = useMemo(
    () =>
      collectLocatedProblems(
        verifyResult?.validation.findings ?? [],
        verifyResult?.lint?.findings ?? [],
      ),
    [verifyResult],
  );

  // The problems a Verify lens click can actually open (MFX-43.3). Nothing is openable until a
  // generated artifact exists; a multi-file bundle can open only problems naming one of its files
  // (an unfiled problem has no unambiguous home there); a single document also owns the unfiled
  // ones — the only file the location can mean.
  const openableProblems = useMemo(() => {
    if (bundle && isMultiFileBundle(bundle)) {
      const paths = new Set(bundle.files.map((file) => file.path));
      return locatedProblems.filter((p) => p.file !== null && paths.has(p.file));
    }
    if (emitted) {
      return problemsForFile(locatedProblems, normalizeBundlePath(emitted.filename), {
        includeUnfiled: true,
      });
    }
    return [];
  }, [bundle, emitted, locatedProblems]);

  /** Open a located finding on the Review step: jump there and ask the viewer to reveal it. */
  const openProblem = useCallback((problem: LocatedProblem) => {
    revealNonce.current += 1;
    setProblemReveal({ problem, nonce: revealNonce.current });
    setStep('review');
  }, []);

  // IXH-4.1: the structural manifest of the generated artifact. Fetched lazily — only once
  // the Review step is actually showing an artifact — for the same (artifact, version,
  // target, options) the export ran with, so it describes exactly what is on screen.
  const manifestEnabled = step === 'review' && Boolean(bundle || emitted);
  const {
    page: manifestPage,
    entities: manifestEntities,
    loading: manifestLoading,
    error: manifestError,
    complete: manifestComplete,
    loadMore: manifestLoadMore,
  } = useExportPreviewManifest(manifestEnabled, artifact, version, selectedKey, changedOpts);

  // A different target/config or source is a different manifest — drop the stale selection.
  useEffect(() => {
    setSelectedEntityKey(null);
    setEntityReveal(null);
  }, [artifact, version, selectedKey]);

  /**
   * Tree-side selection (IXH-4.1): record it and reveal a located entity in the viewer. The
   * mapping graph is the evidence surface for every selection except the heatmap's own.
   */
  const selectEntity = useCallback((entity: ExportManifestEntity) => {
    setEvidenceSurface('mapping');
    setSelectedEntityKey(entity.key);
    if (entity.location?.line != null) {
      entityRevealNonce.current += 1;
      setEntityReveal({ entity, nonce: entityRevealNonce.current });
    }
  }, []);

  /** Heatmap-side selection (IXH-4.3): the same selection, with the evidence drawn there. */
  const selectEntityFromHeatmap = useCallback(
    (entity: ExportManifestEntity) => {
      selectEntity(entity);
      setEvidenceSurface('heatmap');
    },
    [selectEntity],
  );

  /** Viewer-side selection (IXH-4.1): a code line click highlights its entity in the tree. */
  const handleEntityLineClick = useCallback((entity: ExportManifestEntity) => {
    setEvidenceSurface('mapping');
    setSelectedEntityKey(entity.key);
  }, []);

  /** Clear the shared entity selection (IXH-4.2: closing the mapping evidence drawer). */
  const clearEntitySelection = useCallback(() => {
    setSelectedEntityKey(null);
    setEntityReveal(null);
  }, []);

  /**
   * The canonical → target mapping graph (IXH-4.2), rendered under whichever artifact
   * viewer the Review step is showing. It reads the same manifest walk the explorer does,
   * so the graph, the tree, and the code viewer describe one snapshot and share one
   * selection: a node click reveals the entity in the code, a code-line click highlights
   * the node. The drawer's remediation navigates back to Target/Options, which resets the
   * verify, the acknowledgement, and any generated artifact.
   */
  // MFX-45.2: the fidelity overlay paints this report onto the mapping graph — the completed job's
  // own report when it carries one (the artifact under review), else the Verify step's prediction.
  const overlayReport =
    (jobStatus?.state === 'completed' ? jobStatus.result?.fidelity?.report : null) ??
    displayVerifyResult?.fidelity?.report ??
    null;
  const mappingGraph = selected ? (
    <ExportMappingGraphPanel
      page={manifestPage}
      entities={manifestEntities}
      loading={manifestLoading}
      error={manifestError}
      complete={manifestComplete}
      onLoadMore={manifestLoadMore}
      targetLabel={selected.entry.descriptor.label}
      selectedEntityKey={selectedEntityKey}
      onSelectEntity={selectEntity}
      onClearSelection={clearEntitySelection}
      showEvidence={evidenceSurface === 'mapping'}
      report={overlayReport}
      onChangeTarget={() => setStep('target')}
      onChangeOptions={() => setStep('options')}
    />
  ) : null;

  /**
   * The ranked fidelity-loss heatmap (IXH-4.3), rendered under the mapping graph. It reads
   * the same manifest walk — so the aggregate ring, the map, and this ranking describe one
   * snapshot — and shares the same entity selection, so selecting a cell or a ranked
   * finding opens the same evidence drawer and reveals the entity in the code viewer.
   */
  const lossHeatmap = selected ? (
    <FidelityLossHeatmapPanel
      page={manifestPage}
      entities={manifestEntities}
      loading={manifestLoading}
      error={manifestError}
      complete={manifestComplete}
      onLoadMore={manifestLoadMore}
      targetLabel={selected.entry.descriptor.label}
      selectedEntityKey={selectedEntityKey}
      onSelectEntity={selectEntityFromHeatmap}
      onClearSelection={clearEntitySelection}
      showEvidence={evidenceSurface === 'heatmap'}
      onChangeTarget={() => setStep('target')}
      onChangeOptions={() => setStep('options')}
    />
  ) : null;

  /**
   * The on-demand round-trip comparison (IXH-4.4), rendered under the loss heatmap. Where
   * the graph and the heatmap *predict* the export's fidelity, this panel checks the
   * prediction empirically — emit, re-import, diff — but only when its explicit action is
   * clicked; it never runs as part of showing the Review step.
   */
  const roundtripPanel = selected ? (
    <RoundtripComparisonPanel
      result={roundtrip.result}
      running={roundtrip.running}
      hasRun={roundtrip.hasRun}
      error={roundtrip.error}
      fromCache={roundtrip.fromCache}
      onRun={roundtrip.run}
      targetLabel={selected.entry.descriptor.label}
      options={changedOpts}
      // MFX-43.4: the predicted drops are listed beside what the round trip observed.
      predictedItems={verifyResult?.fidelity?.report?.items ?? null}
      targetKey={selected.key}
    />
  ) : null;

  /**
   * MFX-44.5: the strongest test of the emitted artifact — run it. Rendered beside the round-trip
   * panel and gated the same way: an explicit action, never an ambient one. The panel decides for
   * itself whether to appear at all (a target the mock engine cannot serve) or to appear disabled
   * (a server with no mock infrastructure), from the server's capability report.
   */
  const mockPanel = selected ? (
    <MockTestDrivePanel
      testDrive={mockTestDrive}
      targetKey={selected.key}
      targetLabel={selected.entry.descriptor.label}
      artifact={artifact}
      version={version ?? null}
    />
  ) : null;

  /**
   * MFX-44.1: the Test drive tab strip, drawn from the selected target's registry entry
   * (`descriptor.test_tools`) alone. Each kind this build can draw has a renderer here; the strip
   * shows a tab per declared kind, disabled with the server's reason when it cannot run here. An
   * older REST that sends no `test_tools` keeps the mock panel on its own.
   */
  // MFX-44.2: Swagger UI's Try it out reaches the test-drive mock while one is running.
  const liveMock = mockIsLive(mockTestDrive.instance) && mockTestDrive.instance
    ? { id: mockTestDrive.instance.id, baseUrl: mockTestDrive.instance.baseUrl }
    : null;
  // MFX-46.5: test-drive usage — a tab opened, a toolchain check run.
  const onTestDriveOpen = (kind: string) => {
    if (isStudioTestTool(kind)) void trackStudioEvent({ kind: 'test_drive_used', tool: kind });
  };
  const runToolCheck = (tool: Parameters<typeof toolChecks.run>[0]) => {
    void trackStudioEvent({ kind: 'test_drive_used', tool: 'toolchain', action: 'run' });
    toolChecks.run(tool);
  };
  const testDriveRenderers: TestDriveRenderers = {
    'swagger-ui': () =>
      emitted ? <OpenApiTestDriveFrame viewer="swagger-ui" text={emitted.text} mock={liveMock} /> : null,
    redoc: () => (emitted ? <OpenApiTestDriveFrame viewer="redoc" text={emitted.text} /> : null),
    // MFX-44.3: GraphiQL over the emitted SDL, answering with mock data in the browser.
    graphiql: () => (emitted ? <GraphQLTestDriveFrame sdl={emitted.text} /> : null),
    // MFX-44.4: the AsyncAPI React component over the emitted AsyncAPI 2.x / 3.x document.
    'asyncapi-render': () => (emitted ? <AsyncApiTestDriveFrame text={emitted.text} /> : null),
    'mock-server': () => mockPanel,
    toolchain: (tab) => <ToolchainChecksConsole tools={tab.tools} runs={toolChecks.runs} onRun={runToolCheck} />,
  };
  const testDriveTools = selected?.entry.descriptor.test_tools;
  const testDrivePanel = !selected ? null : testDriveTools === undefined ? (
    mockPanel
  ) : (
    <TestDrivePanel tools={testDriveTools} targetKey={selected.key} renderers={testDriveRenderers} onOpen={onTestDriveOpen} />
  );

  /** Whether the current step permits advancing to the next one. */
  const canAdvance = useMemo(() => {
    switch (step) {
      case 'source':
        return Boolean(response) && !loading;
      case 'target':
        return multiMode ? multiKeys.length >= 2 : Boolean(selected);
      case 'options':
        return Boolean(selected) && validation.valid;
      case 'overlays':
        // Overlays are optional: an empty chain exports the version as it is.
        return true;
      case 'verify':
        if (multiMode) return multiVerified;
        // Generate is gated on the verdict (MFX-42.1): clean proceeds, lossy needs the
        // acknowledgement, invalid is blocked outright, and an unrun/failed verify stays closed. A
        // validation-gate override (MFX-46.2) keeps it closed until the user re-verifies.
        return !jobValidationOverride && verifyGatePasses(verifyVerdict, acknowledged);
      default:
        return false;
    }
  }, [
    step,
    response,
    loading,
    selected,
    validation.valid,
    verifyVerdict,
    acknowledged,
    jobValidationOverride,
    multiMode,
    multiKeys.length,
    multiVerified,
  ]);

  // MFX-41.4: the session as a link. Source, target, non-default options (credential-shaped keys
  // stripped by the builder), and the current step — everything a teammate needs to arrive where
  // this user is. Verify verdicts and acknowledgements are deliberately absent: they are facts
  // about a dry-run, so the recipient re-verifies rather than inheriting a stale go-ahead.
  const shareScope = useMemo<ExportStudioScope>(
    () => ({
      artifact,
      version,
      label: artifactLabel,
      target: selectedKey,
      origin: origin === 'catalog' ? 'catalog' : 'versions',
      sourceFormat,
      options: changedOpts,
      step,
    }),
    [artifact, version, artifactLabel, selectedKey, origin, sourceFormat, changedOpts, step],
  );
  const shareHref = useMemo(() => exportStudioHref(shareScope), [shareScope]);

  // Mirror that link into the address bar, so a reload — or a copy of the URL straight from the
  // browser — reproduces the session. `history.replaceState` (the convention used by the versions
  // screen) keeps it out of the back-button history: stepping through the Studio should not turn
  // Back into an undo stack. Nothing is written until the incoming link has been restored, so the
  // rewrite can never erase the state it is still reading.
  useEffect(() => {
    if (!restored || typeof window === 'undefined') return;
    if (window.location.pathname !== EXPORT_STUDIO_PATH) return;
    if (`${window.location.pathname}${window.location.search}` === shareHref) return;
    window.history.replaceState(null, '', shareHref);
  }, [restored, shareHref]);

  // Everything the link could not honour: the route's parse-time notices (unreadable options,
  // redacted credentials) plus the registry-resolved ones (unknown/unavailable target).
  const linkNotices = useMemo(
    () => [...linkIssues, ...resolvedIssues],
    [linkIssues, resolvedIssues],
  );

  // A failed source load is usually a stale link, not a broken service: say which.
  const sourceError = targetsError
    ? describeStudioSourceFailure(targetsStatus, targetsError)
    : null;

  const stepIndex = STEP_ORDER.indexOf(step);
  // "Several targets" (E1-3) steps over Options: each target exports with its defaults.
  const goBack = useCallback(() => {
    const previous = STEP_ORDER[Math.max(0, stepIndex - 1)];
    setStep(multiMode && previous === 'options' ? 'target' : previous);
  }, [stepIndex, multiMode]);
  const goNext = useCallback(() => {
    const next = STEP_ORDER[Math.min(STEP_ORDER.length - 1, stepIndex + 1)];
    setStep(multiMode && next === 'options' ? 'overlays' : next);
  }, [stepIndex, multiMode]);

  // Stepping is a content swap in place, so a keyboard/screen-reader user gets no signal that the
  // page changed under a Continue button that never moves (MFX-41.5). Move focus to the step panel
  // — which is named "Step N of 5: <label>" — whenever the step actually changes, the WAI wizard
  // pattern. The first render (including a deep link resuming mid-flow) is deliberately skipped:
  // landing focus should stay at the top of the route.
  const stepPanelRef = useRef<HTMLDivElement | null>(null);
  const focusedStepRef = useRef<StudioStep>(step);
  useEffect(() => {
    if (focusedStepRef.current === step) return;
    focusedStepRef.current = step;
    stepPanelRef.current?.focus();
  }, [step]);
  const stepPanelLabel = `Step ${stepIndex + 1} of ${STUDIO_STEPS.length}: ${
    STUDIO_STEPS[stepIndex]?.label ?? ''
  }`;

  return (
    <Page data-testid="export-studio">
      {/* The standard header (HIVE-11.11b): crumbs `<workspace> › Ship › Export studio`, the
          icon in the title row, and the way back to Versions or the Catalog as a ghost action
          beside "Copy link". Generate stays in the footer nav, where every step's primary lives. */}
      <PageHeader
        breadcrumb={exportStudioBreadcrumb(workspaceName)}
        title={<ExportStudioTitle />}
        description={
          <>
            Verify a conversion before you generate it. Exporting{' '}
            <strong>{sourceLabel}</strong>
            {versionLabel !== 'latest' ? ` (version ${versionLabel})` : ''}.
          </>
        }
        /* MFX-41.4: "look at this export config" as a URL. */
        actions={
          <>
            <Button asChild variant="ghost" size="sm">
              <Link href={backTarget.href} data-testid="export-studio-back">
                <ArrowLeft aria-hidden />
                Back to {backTarget.label}
              </Link>
            </Button>
            <CopyStudioLinkButton scope={shareScope} />
          </>
        }
        tabs={tabs}
      />
      <PageBody>
        {/* The numbered stepper (MFX-41.1), shared with the source picker (E1-2). */}
        <ExportStudioSteps stepIndex={stepIndex} />

        {/* E1-6: a source with nothing captured says why and offers Re-import. */}
        {!error && isMissingSourceCode(targetsErrorCode) && targetsErrorCode ? (
          <MissingSourceNotice code={targetsErrorCode} sourceLabel={sourceLabel} />
        ) : (
          (error || sourceError) && (
            <Alert
              variant="error"
              data-testid="export-studio-error"
              // MFX-46.5: a targets load that failed can be tried again from here.
              actions={
                !error && sourceError ? (
                  <Button size="sm" variant="outline" onClick={retryTargets} data-testid="export-studio-retry-targets">
                    Retry
                  </Button>
                ) : undefined
              }
            >
              {error || sourceError}
            </Alert>
          )
        )}
        {/* MFX-46.5: the targets service is unreachable — keep this source's last list, say so. */}
        {staleTargets ? <StaleTargetsNotice savedAt={staleTargets.savedAt} onRetry={retryTargets} /> : null}

        {/* MFX-41.4: every part of the deep link that could not be honoured, stated plainly. */}
        {linkNotices.length > 0 && (
          <Alert variant="warning" data-testid="export-studio-link-notice">
            <ul className="space-y-1 text-sm">
              {linkNotices.map((notice) => (
                <li key={`${notice.code}-${notice.message}`} data-issue={notice.code}>
                  {notice.message}
                </li>
              ))}
            </ul>
          </Alert>
        )}

        <div
          ref={stepPanelRef}
          role="group"
          aria-label={stepPanelLabel}
          tabIndex={-1}
          className="xstd-panel"
          data-testid="export-studio-body"
        >
          {step === 'source' && (
            <div className="xstd-stack">
              <div className="xstd-caps">
                <Package aria-hidden />
                Source
              </div>
              {loading ? (
                <div className="xstd-loading-row">
                  <Loader2 className="motion-safe:animate-spin" aria-hidden />
                  Measuring export fidelity for this source…
                </div>
              ) : (
                <div className="xstd-stack xstd-stack--tight">
                  <div className="xstd-source__name">{sourceLabel}</div>
                  <div className="hive-quiet">
                    Version {versionLabel}
                    {response ? ` · ${cards.length} export targets available` : ''}
                  </div>
                  {/* Catalog-item context (MFX-41.2, #4349): format + paradigm pills and the
                      normalized counts — the same provenance the catalog detail idhead shows —
                      so the "not an OpenAPI project" source is recognizable here. */}
                  {isCatalogSource && (catalogFormat || catalogContext) && (
                    <div className="xstd-stack xstd-stack--tight" data-testid="export-studio-catalog-context">
                      <div className="xstd-source__pills">
                        <FormatPill format={catalogFormat} />
                        <ProtocolPill protocol={catalogContext?.protocol} />
                      </div>
                      {catalogContext && <CatalogSummaryCounts summary={catalogContext.summary} />}
                    </div>
                  )}
                </div>
              )}
              <p className="hive-quiet">
                Export is scoped to this version: the fidelity badge on every target card is
                computed for this source, not a generic estimate.
                {isCatalogSource
                  ? ' Exporting a library item produces an artifact — it never turns the item into a project.'
                  : ''}
              </p>
            </div>
          )}

          {step === 'target' && (
            <div className="xstd-stack">
              <ExportPresetPicker
                onApply={applyPreset}
                notice={presetNotice}
                manageHref={exportStudioTabHref(EXPORT_STUDIO_PATH, null, 'presets')}
              />
              <label className="xstd-check" data-testid="export-studio-multi-toggle">
                <input
                  type="checkbox"
                  checked={multiMode}
                  onChange={(event) => toggleMultiMode(event.target.checked)}
                />
                Several targets — one archive with a folder per target, each with its default options
              </label>
              {/* MFX-46.5: the Target step's non-happy paths — loading, nothing to export to, nothing chosen. */}
              {loading && !response ? (
                <LoadingState message="Loading export targets…" minHeightClassName="min-h-40" />
              ) : null}
              {!loading && response && cards.length === 0 ? (
                <EmptyState
                  variant="compact"
                  title="No export targets for this source"
                  description="No registered target can take this source. Check that it imported completely."
                  data-testid="export-studio-no-targets"
                />
              ) : null}
              {!multiMode && cards.length > 0 && !selectedKey ? (
                <p className="hive-quiet" data-testid="export-studio-choose-target">
                  Choose a target to continue.
                </p>
              ) : null}
              {multiMode ? (
                <MultiTargetChecklist cards={cards} selected={multiKeys} onToggle={toggleMultiKey} />
              ) : (
                <>
                  {sourceFormat && <OriginalSourceOption artifact={artifact} sourceFormat={sourceFormat} />}
                  <ExportTargetGrid
                    cards={cards}
                    selectedKey={selectedKey}
                    onSelect={handleSelectCard}
                    readiness={readiness}
                    preflight={preflight}
                    order={targetOrder}
                    onOrderChange={setTargetOrder}
                    dialect={dialect}
                    // HIVE-8.3: the Studio groups all 36 registry targets under the four family
                    // headings; the ExportDialog, which mounts the same grid, does not.
                    groupByFamily
                    heading={
                      <div>
                        <div className="xstd-source__name">Choose a target format</div>
                        <p className="hive-quiet">
                          Fidelity badges are computed for <strong>this</strong> source (version{' '}
                          {versionLabel}).
                        </p>
                      </div>
                    }
                  />
                </>
              )}
            </div>
          )}

          {step === 'options' && (
            <div className="xstd-stack">
              <div className="xstd-caps">
                <SlidersHorizontal aria-hidden />
                {selected ? `${selected.entry.descriptor.label} options` : 'Target options'}
                {dialect && (
                  <Badge
                    variant={dialect.tone}
                    data-testid="export-studio-options-dialect"
                    title={dialect.detail}
                  >
                    {dialect.label}
                  </Badge>
                )}
              </div>
              <div className="xstd-rule" />
              {optionFields.length === 0 ? (
                <p className="hive-quiet" data-testid="export-studio-no-options">
                  This target has no options — it exports with its defaults. Continue to verify the
                  conversion.
                </p>
              ) : (
                <ExportOptionsForm
                  targetKey={selected?.key ?? 'target'}
                  fields={optionFields}
                  values={optionValues}
                  errors={validation.errors}
                  onChange={setOption}
                />
              )}
            </div>
          )}

          {step === 'overlays' && (
            <ExportOverlaysStep
              overlays={overlays}
              onChange={(next) => {
                // A different chain is a different document: any multi-target verify is moot.
                setMultiVerified(false);
                setOverlays(next);
              }}
              stored={
                storedOverlays.available
                  ? {
                      chain: storedOverlays.chain,
                      error: storedOverlays.error,
                      apply: storedOverlays.apply,
                      onToggleApply: (apply) => {
                        setMultiVerified(false);
                        storedOverlays.setApply(apply);
                      },
                      onSaveToChain: storedOverlays.saveToChain,
                    }
                  : null
              }
            />
          )}

          {step === 'verify' && multiMode && (
            <MultiExportRun
              mode="verify"
              body={multiBody}
              labels={targetLabels}
              archiveName={`${artifact}-export.zip`}
              onSettled={onMultiVerified}
            />
          )}

          {step === 'review' && multiMode && (
            <div className="xstd-stack">
              {/* MFX-38.4: delivered with the ticked profiles as soon as the archive is built. */}
              <ExportJobDeliveryPanel
                jobId={null}
                selected={deliveryProfileIds}
                onSelectedChange={setDeliveryProfileIds}
                expected={0}
                manageHref={exportStudioTabHref(EXPORT_STUDIO_PATH, null, 'delivery')}
              />
              <MultiExportRun
                mode="generate"
                body={multiBody}
                labels={targetLabels}
                archiveName={`${artifact}-export.zip`}
              />
              <SavePresetForm targets={presetTargets} deliveryProfileIds={deliveryProfileIds} onSaved={onPresetSaved} />
              {!isCatalogSource && (
                <StudioAutoExportToggle
                  projectId={artifact}
                  preset={activePreset}
                  presetsHref={exportStudioTabHref(EXPORT_STUDIO_PATH, null, 'presets')}
                />
              )}
            </div>
          )}

          {/* MFX-46.5: nothing to verify yet — never a blank step. */}
          {step === 'verify' && !multiMode && !(selected && fidelity) && (
            <EmptyState
              variant="compact"
              title="Choose a target to verify"
              description="Verify checks one export target's fidelity, validation and lint."
              data-testid="export-studio-verify-no-target"
              action={
                <Button size="sm" variant="outline" onClick={() => setStep('target')}>
                  Choose a target
                </Button>
              }
            />
          )}
          {step === 'verify' && !multiMode && selected && fidelity && (
            <>
              {jobValidationOverride && (
                <Alert variant="error" data-testid="verify-gate-failure-notice">
                  The generated artifact failed validation. Review the findings below, then fix the
                  source or options and re-run verification before generating again.
                </Alert>
              )}
              <VerifyWorkbench
                onSeeRoundtrip={seeRoundtrip}
                roundtripPanel={roundtripOnVerify ? roundtripPanel : null}
                targetLabel={selected.entry.descriptor.label}
                targetDescription={selected.entry.descriptor.description}
                fidelitySummary={fidelity}
                running={verifyRunning}
                hasRun={verifyHasRun || Boolean(jobValidationOverride)}
                error={verifyError}
                result={displayVerifyResult}
                verdict={displayVerifyVerdict}
                acknowledged={acknowledged}
                onAcknowledgedChange={onAcknowledgedChange}
                onRun={handleRunVerify}
                autoVerify={autoVerify}
                onAutoVerifyChange={setAutoVerify}
                configSummary={verifyConfigSummary}
                // A validation-gate override is a *job* failure standing in for the verdict, not
                // a cached measurement — never label it as one.
                fromCache={verifyFromCache && !jobValidationOverride}
                sourceLintReport={sourceLintReport}
                openableProblems={openableProblems}
                onOpenProblem={openProblem}
                projectionPanel={
                  // The destination-aware projection map (EFP-2.2) with its evidence drawer
                  // (EFP-2.3): rendered once a verify has settled, for the same (source,
                  // target, changed-options) the verify ran with — so the evidence pages
                  // describe the snapshot whose summary the fidelity lens shows. The drawer's
                  // safe remediation navigates to the Target/Options steps; an actual change
                  // there resets the verify, the acknowledgement, and any generated artifact.
                  displayVerifyResult ? (
                    <ProjectionGraphPanel
                      artifact={artifact}
                      version={version}
                      target={selected.key}
                      targetLabel={selected.entry.descriptor.label}
                      options={changedOpts}
                      envelopeProjection={displayVerifyResult.fidelity?.projection ?? null}
                      enabled
                      onChangeTarget={() => setStep('target')}
                      onChangeOptions={() => setStep('options')}
                    />
                  ) : null
                }
              />
              {/* GVM-4.2: what the overlays changed in the document this verdict describes. */}
              {displayVerifyResult?.overlay && <OverlayReportPanel report={displayVerifyResult.overlay} />}
            </>
          )}

          {step === 'review' && !multiMode && selected && (
            <div className="xstd-stack">
              {/* The verify verdict follows the user to Review (MFX-42.1): the same banner it saw
                  on the Verify step, so what gated Generate stays visible while generating. */}
              {verifyVerdict && (
                <VerdictBanner
                  verdict={verifyVerdict}
                  validated={verifyResult ? validationRan(verifyResult.validation) : true}
                />
              )}
              {/* MFX-44.6: what the format's own toolchain said, attached to the verify report. */}
              <ToolCheckReport results={toolChecks.results} />
              {/* MFX-38.4: deliver with saved profiles — chosen before Generate, listed after. */}
              {(!job || (jobCompleted && job.jobId)) && (
                <ExportJobDeliveryPanel
                  jobId={jobCompleted ? (job?.jobId ?? null) : null}
                  selected={deliveryProfileIds}
                  onSelectedChange={setDeliveryProfileIds}
                  expected={job?.params.deliveryProfiles?.length ?? 0}
                  manageHref={exportStudioTabHref(EXPORT_STUDIO_PATH, null, 'delivery')}
                  // MFX-46.3: Download is the default destination; a registry-format export can also be pushed.
                  downloadHint={
                    bundle ? '“Download .zip”' : emitted ? `“Download ${emitted.filename}” or “Download .zip”` : null
                  }
                  registry={registrySource}
                />
              )}
              {/* MFX-39.3: keep this target, its options and the ticked delivery as a preset. */}
              {!job && (
                <SavePresetForm targets={presetTargets} deliveryProfileIds={deliveryProfileIds} onSaved={onPresetSaved} />
              )}
              {/* MFX-46.4: run the preset in play on every publish of this project (MFX-39.4). */}
              {!isCatalogSource && (
                <StudioAutoExportToggle
                  projectId={artifact}
                  preset={activePreset}
                  presetsHref={exportStudioTabHref(EXPORT_STUDIO_PATH, null, 'presets')}
                />
              )}
              {/* GVM-4.2: the generated artifact's overlay ledger, from the job itself. */}
              {jobCompleted && jobStatus?.result?.overlay && (
                <OverlayReportPanel report={jobStatus.result.overlay} />
              )}
              {bundle && isMultiFileBundle(bundle) ? (
                <div className="xstd-stack xstd-stack--tight">
                  <p className="xstd-notice" data-tone="ok">
                    <CheckCircle2 aria-hidden />
                    <span className="xstd-notice__grow">
                      Generated a <strong>{bundle.files.length}-file bundle</strong>. Navigate the
                      files or the artifact entities on the left, then download the .zip.
                    </span>
                  </p>
                  <BetaFormatNotice formats={[selectedKey]} />
                  {/* IXH-4.1: the structural manifest tree beside the code viewer, two-way. */}
                  <div className="grid min-h-0 grid-cols-1 gap-3 xl:grid-cols-[minmax(18rem,22rem)_1fr]">
                    <ExportManifestPanel
                      page={manifestPage}
                      entities={manifestEntities}
                      loading={manifestLoading}
                      error={manifestError}
                      complete={manifestComplete}
                      onLoadMore={manifestLoadMore}
                      selectedKey={selectedEntityKey}
                      onSelectEntity={selectEntity}
                    />
                    <BundleExplorer
                      manifest={bundle}
                      countsByPath={bundleFindingCounts}
                      targetKey={selected.key}
                      problems={locatedProblems}
                      reveal={problemReveal}
                      manifestEntities={manifestEntities}
                      selectedEntityKey={selectedEntityKey}
                      entityReveal={entityReveal}
                      onEntityLineClick={handleEntityLineClick}
                      // MFX-43.5: the same .zip the footer builds, offered where the files are.
                      onDownloadBundle={handleDownloadZip}
                      // MFX-45.4: the pictures the target declares (an import graph, a service map…).
                      vizModes={selected.entry.descriptor.viz_modes}
                      relational={manifestPage?.relational ?? null}
                      views={manifestPage?.views ?? null}
                      onSelectEntity={selectEntity}
                    />
                  </div>
                  {/* IXH-4.2: what became of each canonical entity in this bundle. */}
                  {mappingGraph}
                  {/* IXH-4.3: the same findings ranked by what they cost. */}
                  {lossHeatmap}
                  {/* IXH-4.4: check the prediction empirically — emit, re-import, diff. */}
                  {roundtripPanel}
                  {/* MFX-44.1: the target's test-drive tools — the mock (MFX-44.5), toolchain checks. */}
                  {testDrivePanel}
                </div>
              ) : emitted ? (
                <div className="xstd-stack xstd-stack--tight">
                  <p className="xstd-notice" data-tone="ok">
                    <CheckCircle2 aria-hidden />
                    <span className="xstd-notice__grow">
                      Generated <strong>{emitted.filename}</strong>. Review it below, then download
                      the file or a .zip bundle.
                    </span>
                  </p>
                  <BetaFormatNotice formats={[selectedKey]} />
                  {/* IXH-2.5: a delivered artifact that carries warnings (or an attestation worth
                      naming) says so before the user downloads it. */}
                  {deliveryDecision && (
                    <div className="shrink-0">
                      <DeliveryGatePanel delivery={deliveryDecision} />
                    </div>
                  )}
                  {/* IXH-4.1: same explorer beside the single-document viewer. */}
                  <div className="grid min-h-0 grid-cols-1 gap-3 xl:grid-cols-[minmax(18rem,22rem)_1fr]">
                    <ExportManifestPanel
                      page={manifestPage}
                      entities={manifestEntities}
                      loading={manifestLoading}
                      error={manifestError}
                      complete={manifestComplete}
                      onLoadMore={manifestLoadMore}
                      selectedKey={selectedEntityKey}
                      onSelectEntity={selectEntity}
                    />
                    <ArtifactPreviewCard
                      artifact={emitted}
                      report={verifyResult?.fidelity.report ?? null}
                      targetKey={selected.key}
                      problems={openableProblems}
                      reveal={problemReveal}
                      manifestEntities={manifestEntities}
                      selectedEntityKey={selectedEntityKey}
                      entityReveal={entityReveal}
                      onEntityLineClick={handleEntityLineClick}
                      // MFX-45.3: a database export can be read as an ERD, on the same selection.
                      relational={manifestPage?.relational ?? null}
                      // MFX-45.4: the other pictures the target declares (a channel topology…).
                      vizModes={selected.entry.descriptor.viz_modes}
                      views={manifestPage?.views ?? null}
                      onSelectEntity={selectEntity}
                    />
                  </div>
                  {/* IXH-4.2: what became of each canonical entity in this document. */}
                  {mappingGraph}
                  {/* IXH-4.3: the same findings ranked by what they cost. */}
                  {lossHeatmap}
                  {/* IXH-4.4: check the prediction empirically — emit, re-import, diff. */}
                  {roundtripPanel}
                  {/* MFX-44.1: the target's test-drive tools — the mock (MFX-44.5), toolchain checks. */}
                  {testDrivePanel}
                </div>
              ) : job && jobStatus ? (
                jobCompleted && downloadError ? (
                  // MFX-46.5: generated, but the artifact could not be fetched — say so here, with Retry.
                  <ErrorState
                    data-testid="export-studio-download-error"
                    title="The generated file could not be opened"
                    description={downloadError}
                    onRetry={() => setDownloadAttempt((count) => count + 1)}
                  />
                ) : jobCompleted ? (
                  // Completed — the emitted artifact is being fetched for the preview/download.
                  <LoadingState
                    data-testid="export-studio-preparing-download"
                    minHeightClassName="min-h-[14rem]"
                    message={`Generated ${selected.entry.descriptor.label} — preparing your download…`}
                  />
                ) : (
                  <GenerateProgress
                    status={jobStatus}
                    targetLabel={selected.entry.descriptor.label}
                    submitting={submitting}
                    onRetry={handleGenerate}
                    onCancel={cancel}
                    onReconfigureTarget={() => {
                      clearActiveJob();
                      setStep('target');
                    }}
                    onReconfigureOptions={() => {
                      clearActiveJob();
                      setStep('options');
                    }}
                    onAcknowledgeAndRetry={handleAcknowledgeAndRetry}
                    onFixInVerify={handleFixInVerify}
                    onRefreshPreview={handleRefreshPreview}
                  />
                )
              ) : (
                <ExportReviewSummary
                  sourceLabel={sourceLabel}
                  versionLabel={versionLabel}
                  targetLabel={selected.entry.descriptor.label}
                  tierBadge={
                    fidelity ? (
                      <Badge variant={tierTone(fidelity.tier)}>
                        {tierLabel(fidelity.tier)} · {fidelity.preserved_percent}% preserved
                      </Badge>
                    ) : null
                  }
                  changedOptionKeys={Object.keys(
                    changedOptions(optionValues, selected.entry.default_options) ?? {},
                  )}
                />
              )}
            </div>
          )}
        </div>

        {/* IXH-6.3: paginated recent jobs — never fetches the unbounded full history. */}
        <RecentAsyncJobsPanel kind="export" limit={10} />

        {/* Step navigation (MFX-41.1): Back / Continue, with Generate + downloads on the last step. */}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button variant="outline" onClick={goBack} title={stepIndex === 0 ? 'This is the first step.' : undefined} disabled={stepIndex === 0}>
            <ArrowLeft className="h-4 w-4" aria-hidden />
            Back
          </Button>
          <div className="flex flex-wrap gap-2">
            {step === 'source' && (
              <Button onClick={goNext} title={!canAdvance ? 'Wait for the source to load.' : undefined} disabled={!canAdvance}>
                <FileOutput className="h-4 w-4" aria-hidden />
                Choose target
              </Button>
            )}
            {(step === 'target' || step === 'options' || step === 'overlays') && (
              <Button onClick={goNext} title={!canAdvance ? (step === 'target' ? 'Choose a target to continue.' : 'Fix the options marked above to continue.') : undefined} disabled={!canAdvance}>
                Continue
              </Button>
            )}
            {step === 'verify' && (
              <Button
                onClick={goNext}
                disabled={!canAdvance}
                title={
                  !canAdvance
                    ? 'Verify the conversion (or skip it) — acknowledge any fidelity loss — to continue.'
                    : undefined
                }
              >
                Continue to review
              </Button>
            )}
            {step === 'review' && !multiMode && !emitted && !job && (
              <Button
                data-testid="export-studio-generate"
                onClick={handleGenerate}
                title={submitting ? 'Wait for the export to start.' : undefined}
                disabled={submitting}
              >
                <Sparkles className="h-4 w-4" aria-hidden />
                Generate
              </Button>
            )}
            {step === 'review' && !multiMode && emitted && (
              <>
                <Button variant="outline" onClick={handleDownloadZip}>
                  <FileArchive className="h-4 w-4" aria-hidden />
                  Download .zip
                </Button>
                {/* A bundle downloads as the .zip here; single files download from the viewer's
                    own actions bar, which knows which file is open (MFX-43.5). */}
                {!(bundle && isMultiFileBundle(bundle)) && (
                  <Button variant="outline" onClick={handleDownloadFile}>
                    <Download className="h-4 w-4" aria-hidden />
                    Download {emitted.filename}
                  </Button>
                )}
              </>
            )}
          </div>
        </div>
      </PageBody>
    </Page>
  );
}

/**
 * "Copy link" — the Studio session as a shareable URL (MFX-41.4, #4351).
 *
 * The URL is built at click time from the live session scope, so it always matches what is on
 * screen (and matches the address bar, which the Studio keeps in sync). Delivery credentials are
 * never encoded — the link builder strips credential-shaped option keys — so a link is safe to
 * paste into a ticket or a chat. The recipient needs access to the same tenant: the export API
 * resolves the tenant from their session, not from the URL.
 */
function CopyStudioLinkButton({ scope }: { scope: ExportStudioScope }) {
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    if (!copied) return undefined;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);

  const copy = useCallback(async () => {
    const url = buildExportStudioShareUrl(scope);
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
    } catch {
      // Clipboard unavailable (insecure context / denied permission): the address bar already
      // carries the same URL, so say so rather than failing silently.
      toast.error('Could not copy the link — copy it from the address bar instead.');
    }
  }, [scope]);

  return (
    <Button
      variant="outline"
      size="sm"
      data-testid="export-studio-copy-link"
      onClick={() => void copy()}
      title="Copy a link that reopens this export configuration. Credentials are never included."
    >
      {copied ? <Check aria-hidden /> : <Link2 aria-hidden />}
      {copied ? 'Link copied' : 'Copy link'}
    </Button>
  );
}

/**
 * The normalized-content counts for a catalog source, shown on the Studio Source step (MFX-41.2).
 * Only the counts the import captured (non-null) are shown; a source with none renders nothing.
 */
function CatalogSummaryCounts({
  summary,
}: {
  summary: { services: number | null; operations: number | null; types: number | null; channels: number | null };
}) {
  const entries: { label: string; value: number }[] = [
    { label: 'Services', value: summary.services ?? -1 },
    { label: 'Operations', value: summary.operations ?? -1 },
    { label: 'Types', value: summary.types ?? -1 },
    { label: 'Channels', value: summary.channels ?? -1 },
  ].filter((entry) => entry.value >= 0);
  if (entries.length === 0) return null;
  return (
    <div className="xstd-source__counts" data-testid="export-studio-catalog-counts">
      {entries.map((entry) => (
        <span key={entry.label} className="xstd-count-chip">
          <span className="xstd-count-chip__value">{entry.value}</span>
          {entry.label}
        </span>
      ))}
    </div>
  );
}

interface ExportReviewSummaryProps {
  sourceLabel: string;
  versionLabel: string;
  targetLabel: string;
  tierBadge: React.ReactNode;
  changedOptionKeys: string[];
}

/** The pre-generate summary on the Review step: what will be generated, before the user commits. */
function ExportReviewSummary({
  sourceLabel,
  versionLabel,
  targetLabel,
  tierBadge,
  changedOptionKeys,
}: ExportReviewSummaryProps) {
  return (
    <dl className="grid gap-3 text-sm sm:grid-cols-2" data-testid="export-studio-review-summary">
      <div>
        <dt className="xstd-caps">Source</dt>
        <dd className="mt-1">
          {sourceLabel} {versionLabel !== 'latest' ? `· v${versionLabel}` : ''}
        </dd>
      </div>
      <div>
        <dt className="xstd-caps">Target</dt>
        <dd className="mt-1 flex items-center gap-2">
          {targetLabel}
          {tierBadge}
        </dd>
      </div>
      <div className="sm:col-span-2">
        <dt className="xstd-caps">Options</dt>
        <dd className="mt-1 text-fg-muted">
          {changedOptionKeys.length === 0
            ? 'Defaults for every option.'
            : `Overridden: ${changedOptionKeys.join(', ')}.`}
        </dd>
      </div>
    </dl>
  );
}

export default ExportStudio;
