'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import { isFeatureReleased } from '@lib/feature-release';
import { cn } from '@lib/utils';
import {
  CheckCircle2,
  Download,
  FileArchive,
  FileOutput,
  Loader2,
  Package,
  PanelsTopLeft,
  SlidersHorizontal,
} from 'lucide-react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '../../../ui/Dialog';
import { ErrorBanner } from '../../../ui/ErrorState';
import { Button } from '../../../ui/Button';
import { Alert } from '../../../ui/Alert';
import { useExportTargets } from './useExportTargets';
import { useExportPreview } from './useExportPreview';
import { FidelityWarningPanel } from './FidelityWarningPanel';
import { ProjectionGraphPanel } from './ProjectionGraphPanel';
import { ArtifactPreviewCard } from './ArtifactPreviewCard';
import { ExportTargetGrid } from './ExportTargetGrid';
import type { ExportTargetOrder } from './exportReadiness';
import { useExportPreflight } from './useExportPreflight';
import { ExportOptionsForm } from './ExportOptionsForm';
import { OriginalSourceOption } from './OriginalSourceOption';
import { requiresExportAcknowledgement } from './exportFidelityPreview';
import { zipFilenameFor, type EmittedArtifact } from './exportArtifactPreview';
import { buildZip } from './zipBundle';
import { downloadBlob, filenameFromDisposition } from './exportDownload';
import { MissingSourceNotice, isMissingSourceCode } from './MissingSourceNotice';
import {
  downloadMultiExportArchive,
  multiTargetJobBody,
  pollMultiExportJob,
  singleTargetJobBody,
  submitMultiExportJob,
  withTargetOptions,
} from './exportBatchJob';
import { MultiTargetChecklist } from './MultiTargetChecklist';
import { MultiExportRun } from './MultiExportRun';
import { ExportPresetPicker, SavePresetForm } from '../../export-studio/presets/ExportPresetControls';
import { StaleTargetsNotice } from './StaleTargetsNotice';
import { trackStudioEvent } from './studioTelemetry';
import {
  applyPresetToStudio,
  disabledPresetNotice,
  presetProfileIds,
  presetProfileNames,
  type ExportPreset,
  type PresetTarget,
} from '../../export-studio/presets/exportPresetsModel';
import { exportStudioHref, type ExportStudioOrigin } from './exportStudioLink';
import type { ExportStudioStep } from './exportStudioUrlState';
import {
  changedOptions,
  exportTargetCards,
  filterSameFormatTargets,
  optionFieldsFromSchema,
  resolveExportDialect,
  writesMultipleFiles,
  type ExportFidelityTier,
  type ExportTargetCard,
} from './exportTargetCatalog';
import { useReturnFocus } from '@/app/components/dialogs/useReturnFocus';
import { BetaFormatNotice } from '@/app/components/ui/FormatMaturityBadge';

/** What a successful emit produced — handed to `onExported` (e.g. to record it as a recent export, MFX-6.5). */
export interface ExportedArtifactSummary {
  /** Registry key of the emitted target, e.g. `"proto"`. */
  targetKey: string;
  /** Human label of the emitted target, e.g. `"Protobuf"`. */
  targetLabel: string;
  /** Fidelity tier of the conversion (MFX-2.5); null when it was not scored yet. */
  tier: ExportFidelityTier | null;
  /** Share of constructs carried faithfully, 0–100; null when it was not scored yet. */
  preservedPercent: number | null;
  /** Filename of the emitted document. */
  filename: string;
  /**
   * The non-default option overrides the emit used (the `changedOptions` payload, MFX-1.4), so a
   * recent-export record can offer an exact "re-run in Studio" (MFX-41.3). Null when every option
   * ran at its default.
   */
  options?: Record<string, unknown> | null;
}

interface ExportDialogProps {
  open: boolean;
  onClose: () => void;
  /** The artifact (project) id to export — export is version-scoped (MFX-6.5). */
  artifact: string;
  /** Human name of the artifact, shown in the header; falls back to the id. */
  artifactLabel?: string;
  /** The revision to export (UUID or version label); the latest revision when omitted. */
  version?: string | null;
  /**
   * The source's original import format (e.g. `graphql`), when known (catalog sources). Hides the
   * redundant same-format target and offers the original source unchanged instead (MFX-41.1).
   */
  sourceFormat?: string | null;
  /** Where the export was launched from — carried into the Studio so its back link returns there. */
  studioOrigin?: ExportStudioOrigin;
  /** Called after a successful export (the document has been emitted and is being previewed). */
  onExported?: (summary: ExportedArtifactSummary) => void;
  /**
   * A target to open on (CDG-5.3 push-back): once the targets load it is selected and the dialog
   * goes straight to the fidelity report. It is kept even when it is the source's own format.
   */
  initialTarget?: string | null;
}

type Step = 'source' | 'target' | 'fidelity' | 'export';

/**
 * The Studio stop that corresponds to a dialog step (HIVE-6.3, #5314).
 *
 * The two steppers are not the same list — the dialog folds the Studio's *options* and *verify*
 * stops into one *Fidelity* view, and its *export* stop has no Studio equivalent because the
 * Studio re-verifies before it generates. The mapping keeps a reader roughly where they were:
 *
 * | dialog     | Studio    |
 * | ---------- | --------- |
 * | `source`   | `source`  |
 * | `target`   | `target`  |
 * | `fidelity` | `options` |
 * | `export`   | `verify`  |
 *
 * With no target chosen the Studio cannot establish anything past `target`, so the stop is
 * clamped there; `exportStudioUrlState` clamps again on read, and this only avoids minting a
 * link that would visibly snap backwards.
 *
 * @param step Where the dialog is.
 * @param hasTarget Whether a target has been selected.
 * @returns The Studio stop to resume at.
 */
export function studioStepForDialogStep(step: Step, hasTarget: boolean): ExportStudioStep {
  if (!hasTarget) return step === 'source' ? 'source' : 'target';
  switch (step) {
    case 'source':
      return 'source';
    case 'target':
      return 'target';
    case 'fidelity':
      return 'options';
    case 'export':
    default:
      return 'verify';
  }
}

const STEP_LABELS = ['Source', 'Target', 'Fidelity', 'Export'] as const;
const STEP_ORDER: Step[] = ['source', 'target', 'fidelity', 'export'];

/**
 * ExportDialog — the export mirror of the ImportDialog (MFX-6.1, #3855).
 *
 * A numbered stepper (Source → Target → Fidelity → Export) over a data-driven target-card grid:
 * every registered emitter from `GET /api/export/targets`, each card carrying a per-source
 * fidelity badge (`lossless` / `lossy` / `types-only`, MFX-2.5) so the trade-off is visible
 * before selecting. Picking a target updates the fidelity headline under the grid; the Fidelity
 * step renders the full warning panel (MFX-6.2, #3856): the server-computed advisory (MFX-2.4),
 * a preserved-% ring with count chips, and the expandable per-construct report from the
 * `POST /api/export/preview` dry run. A lossy conversion keeps the download gated behind an
 * explicit "Export anyway" acknowledgement; a lossless one stays quiet. Per-target options
 * (MFX-1.4) render from the target's options schema. Export emits via `POST /api/export/document`
 * and shows the emitted artifact in a preview card (MFX-6.3, #3857) — content, size, and the
 * "valid · round-trip OK" status badge — before the user downloads it as the single file or as
 * a `.zip` bundle built client-side.
 */
export function ExportDialog({
  open,
  onClose,
  artifact,
  artifactLabel,
  version = null,
  sourceFormat = null,
  studioOrigin,
  onExported,
  initialTarget = null,
}: ExportDialogProps) {
  // Opened from plain buttons and menu items, not a `Dialog.Trigger`, so Radix has nowhere to
  // put focus back on close; this hands it to whatever opened the dialog (MFI-28.8).
  const returnFocus = useReturnFocus(open);
  const router = useRouter();
  const [step, setStep] = useState<Step>('source');
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [optionValues, setOptionValues] = useState<Record<string, unknown>>({});
  const [exporting, setExporting] = useState(false);
  /** The emitted document being previewed on the Export step (MFX-6.3), once emitted. */
  const [emitted, setEmitted] = useState<EmittedArtifact | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** Whether the user has acknowledged a lossy conversion ("Export anyway", MFX-6.2). */
  const [acknowledged, setAcknowledged] = useState(false);
  /** Whether a multi-file target's bundle is being exported for download (E1-4). */
  const [zipping, setZipping] = useState(false);
  /**
   * MFX-39.5: "Several targets" — one job, one archive with a folder per target, each with this
   * source's fidelity badge in the checklist and its own options when a preset gave it some.
   */
  const [multiMode, setMultiMode] = useState(false);
  const [multiKeys, setMultiKeys] = useState<string[]>([]);
  const [multiOptions, setMultiOptions] = useState<Record<string, Record<string, unknown>>>({});
  /** MFX-39.5: the delivery profile an applied preset carries, sent with the multi-target job. */
  const [presetDelivery, setPresetDelivery] = useState<{ ids: string[]; names: string[] } | null>(null);
  const [presetNotice, setPresetNotice] = useState<string | null>(null);

  const {
    response,
    loading,
    error: targetsError,
    code: targetsErrorCode,
    retry: retryTargets,
    stale: staleTargets,
  } = useExportTargets(open, artifact, version);
  // IXH-2.4: the same readiness ranking the Studio uses, so the dialog's grid orders by expected
  // outcome and surfaces a policy-blocked target's reason before a job is submitted.
  const { report: preflight, readiness } = useExportPreflight(open, artifact, version);
  const [targetOrder, setTargetOrder] = useState<ExportTargetOrder>('readiness');
  // Drop the redundant same-format target (e.g. GraphQL→GraphQL); the "Original source" option
  // replaces it when the source's format is known.
  const cards = useMemo(
    () => filterSameFormatTargets(exportTargetCards(response), sourceFormat, initialTarget),
    [response, sourceFormat, initialTarget],
  );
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

  // Only the non-default option overrides are sent — to the preview, the projection
  // evidence, and the emit — so all three describe one configuration and one projection
  // snapshot (EFP-2.3): an option change refreshes the report and the graph together.
  const changedOpts = useMemo(
    () => (selected ? changedOptions(optionValues, selected.entry.default_options) : null),
    [selected, optionValues],
  );
  // FMT-3.2: which version of its format the selected target will emit, when it offers more
  // than one. The dialog mounts the same grid as the Studio, so the badge lands in both.
  const dialect = useMemo(
    () => resolveExportDialect(selected?.entry, optionValues),
    [selected, optionValues],
  );

  // The dry-run fidelity preview (advisory + per-construct report, MFX-6.2) for the chosen
  // target and options, fetched while the Fidelity step is showing.
  const {
    preview,
    loading: previewLoading,
    error: previewError,
  } = useExportPreview(open && step === 'fidelity', artifact, version, selectedKey, changedOpts);

  const sourceLabel = artifactLabel || artifact;
  const versionLabel = response?.version_label || version || 'latest';

  const reset = useCallback(() => {
    setStep('source');
    setSelectedKey(null);
    setOptionValues({});
    setExporting(false);
    setEmitted(null);
    setError(null);
    setAcknowledged(false);
    setMultiMode(false);
    setMultiKeys([]);
    setMultiOptions({});
    setPresetDelivery(null);
    setPresetNotice(null);
  }, []);

  const handleClose = useCallback(() => {
    reset();
    onClose();
  }, [reset, onClose]);

  /**
   * Escalate to the full-page Export Studio (MFX-41.1), carrying the current selection.
   *
   * HIVE-6.3 (#5314) made "the current selection" mean all of it. The link used to carry the
   * source coordinates and the chosen target only, so a reader who had picked GraphQL, unticked
   * *Emit input types* and read the fidelity report arrived in the Studio back at defaults, on
   * step one. It now carries the non-default option overrides and the equivalent stepper stop
   * as well — the same `opts` / `step` params the version panel's *Re-run in Studio* and the
   * Studio's own *Copy link* already use, so the three ways of reaching the Studio agree.
   */
  const openInStudio = useCallback(() => {
    const href = exportStudioHref({
      artifact,
      version,
      label: artifactLabel,
      target: selectedKey,
      origin: studioOrigin,
      sourceFormat,
      options: changedOpts,
      step: studioStepForDialogStep(step, Boolean(selectedKey)),
    });
    handleClose();
    router.push(href);
  }, [
    artifact,
    version,
    artifactLabel,
    selectedKey,
    studioOrigin,
    sourceFormat,
    changedOpts,
    step,
    handleClose,
    router,
  ]);

  /** Select a target card and seed the options form with that target's defaults. */
  const handleSelect = useCallback((card: ExportTargetCard) => {
    if (!card.available) return;
    setSelectedKey(card.key);
    setError(null);
    // MFX-46.5: which targets people choose, from the dialog.
    void trackStudioEvent({ kind: 'target_chosen', target: card.key, mode: 'single' }, 'dialog');
    // A different target is a different conversion — its loss must be re-acknowledged.
    setAcknowledged(false);
    const defaults: Record<string, unknown> = {};
    for (const field of optionFieldsFromSchema(card.entry.options_schema, card.entry.default_options)) {
      defaults[field.key] = field.defaultValue;
    }
    setOptionValues(defaults);
  }, []);

  /** Tick or untick one target of "Several targets" (an unticked target forgets its preset options). */
  const toggleMultiKey = useCallback((key: string) => {
    setMultiKeys((keys) => (keys.includes(key) ? keys.filter((k) => k !== key) : [...keys, key]));
    setMultiOptions((current) => Object.fromEntries(Object.entries(current).filter(([k]) => k !== key)));
  }, []);

  /**
   * Apply an export preset (MFX-39.3 / 39.5): a one-target preset selects its card with its options; a
   * multi-target one ticks its targets under "Several targets" with theirs. Its delivery profile rides
   * with a multi-target job; a target this source cannot export to is named instead.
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
      if (applied.single) {
        setMultiMode(false);
        const { card, options: presetOptions } = applied.single;
        handleSelect(card);
        // Only options this target's schema knows are seeded, as the Studio's restore does.
        const known = new Set(
          optionFieldsFromSchema(card.entry.options_schema, card.entry.default_options).map((field) => field.key),
        );
        const seeded = Object.fromEntries(Object.entries(presetOptions).filter(([key]) => known.has(key)));
        setOptionValues((current) => ({ ...current, ...seeded }));
      } else if (applied.multi) {
        setMultiMode(true);
        setMultiKeys(applied.multi.keys);
        setMultiOptions(applied.multi.options);
      }
      const presetProfiles = presetProfileIds(preset);
      setPresetDelivery(presetProfiles.length ? { ids: presetProfiles, names: presetProfileNames(preset) } : null);
      setPresetNotice(
        applied.missing.length > 0
          ? `Applied ${preset.name}, except ${applied.missing.join(', ')}, which this source cannot export to.`
          : `Applied ${preset.name}.`,
      );
    },
    [cards, handleSelect],
  );

  /** The multi-target job (MFX-39.1): the ticked targets with their preset options, and its delivery. */
  const multiBody = useMemo(() => {
    const body = withTargetOptions(multiTargetJobBody(artifact, version ?? null, multiKeys), multiOptions);
    return presetDelivery ? { ...body, delivery_profiles: presetDelivery.ids } : body;
  }, [artifact, version, multiKeys, multiOptions, presetDelivery]);
  const targetLabels = useMemo(
    () => Object.fromEntries(cards.map((card) => [card.key, card.entry.descriptor.label])),
    [cards],
  );

  /** What "Save as preset" saves: the ticked targets, or the selected one with its changed options. */
  const presetTargets = useMemo<PresetTarget[]>(() => {
    if (multiMode) return multiKeys.map((key) => ({ target: key, options: multiOptions[key] ?? null }));
    return selected ? [{ target: selected.key, options: changedOpts }] : [];
  }, [multiMode, multiKeys, multiOptions, selected, changedOpts]);

  // CDG-5.3 push-back: open on the requested target's fidelity report once the targets load, so
  // the reader sees what the gateway format will lose before anything is exported.
  useEffect(() => {
    if (!open || !initialTarget || selectedKey !== null || step !== 'source') return;
    const card = cards.find((entry) => entry.key === initialTarget);
    if (!card || !card.available) return;
    handleSelect(card);
    setStep('fidelity');
  }, [open, initialTarget, selectedKey, step, cards, handleSelect]);

  const setOption = useCallback((key: string, value: unknown) => {
    setOptionValues((current) => ({ ...current, [key]: value }));
    // A different option is a different conversion (EFP-2.3): the old acknowledgement no
    // longer describes what would be exported, so it clears; the preview and the projection
    // evidence re-fetch for the new configuration together.
    setAcknowledged(false);
  }, []);

  /** Emit the document for the selected target and show it in the preview card (MFX-6.3). */
  const handleExport = useCallback(async () => {
    if (!selected) return;
    setStep('export');
    setExporting(true);
    setError(null);
    try {
      const res = await fetch('/api/export/document', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          artifact,
          version: version || null,
          target: selected.key,
          options: changedOptions(optionValues, selected.entry.default_options),
        }),
      });
      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        throw new Error(
          typeof data?.error === 'string' ? data.error : 'The export failed. Try again.',
        );
      }
      const text = await res.text();
      const filename =
        filenameFromDisposition(res.headers.get('content-disposition')) ||
        `${artifact}-${selected.key}.txt`;
      setEmitted({ filename, mediaType: res.headers.get('content-type') || '', text });
      onExported?.({
        targetKey: selected.key,
        targetLabel: selected.entry.descriptor.label,
        // A large source may still be scoring its cards: the preview's summary is the same badge.
        tier: (selected.entry.fidelity ?? preview?.fidelity.summary)?.tier ?? null,
        preservedPercent: (selected.entry.fidelity ?? preview?.fidelity.summary)?.preserved_percent ?? null,
        filename,
        options: changedOptions(optionValues, selected.entry.default_options),
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The export failed. Try again.');
      setStep('fidelity');
    } finally {
      setExporting(false);
    }
  }, [artifact, onExported, optionValues, preview, selected, version]);

  /** Download the previewed document as its single file (MFX-6.3). */
  const handleDownloadFile = useCallback(() => {
    if (!emitted) return;
    downloadBlob(
      new Blob([emitted.text], { type: emitted.mediaType || 'text/plain' }),
      emitted.filename,
    );
  }, [emitted]);

  /**
   * Whether the export writes several files (its preview shows the primary one): a multi-file
   * target, or an option such as OpenAPI's `refs: split` (COA-2.4).
   */
  const multiFile = writesMultipleFiles(selected?.entry, optionValues);

  /**
   * Download the export as a `.zip`.
   *
   * - A **single-file** target zips the previewed document client-side (MFX-6.3).
   * - A **multi-file** target (E1-4) runs the same export as a job and downloads the job's
   *   MFX-4.2 bundle — every emitted file plus `manifest.json` — since the document endpoint
   *   returns only the primary file.
   */
  const handleDownloadZip = useCallback(async () => {
    if (!emitted || !selected) return;
    setError(null);
    if (!multiFile) {
      try {
        const bytes = buildZip([{ path: emitted.filename, content: emitted.text }]);
        downloadBlob(new Blob([bytes], { type: 'application/zip' }), zipFilenameFor(emitted.filename));
      } catch (e) {
        setError(e instanceof Error ? e.message : 'The zip download failed. Try again.');
      }
      return;
    }
    setZipping(true);
    try {
      const jobId = await submitMultiExportJob(
        singleTargetJobBody(
          artifact,
          version || null,
          selected.key,
          changedOptions(optionValues, selected.entry.default_options),
          acknowledged,
        ),
      );
      const status = await pollMultiExportJob(jobId);
      if (status.state !== 'completed') {
        throw new Error(status.error?.message ?? `The bundle export ${status.state}.`);
      }
      await downloadMultiExportArchive(jobId, zipFilenameFor(emitted.filename));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The bundle download failed. Try again.');
    } finally {
      setZipping(false);
    }
  }, [acknowledged, artifact, emitted, multiFile, optionValues, selected, version]);

  const stepIndex = STEP_ORDER.indexOf(step);
  // The card's badge, or — while a large source is still scoring its cards — the preview's summary
  // of the same conversion.
  const fidelity = selected?.entry.fidelity ?? preview?.fidelity.summary ?? null;
  // Lossy conversions gate the download behind the explicit "Export anyway" acknowledgement
  // (MFX-6.2). Driven by the coarse tier so the gate never depends on the preview fetch; with no
  // tier known yet the gate stays on, so an unscored lossy export can never skip it.
  const needsAck = fidelity ? requiresExportAcknowledgement(fidelity.tier) : selected != null;

  return (
    <Dialog open={open} onOpenChange={(o) => (!o ? handleClose() : undefined)}>
      <DialogContent onCloseAutoFocus={returnFocus} className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden">
        <DialogHeader className="shrink-0">
          <DialogTitle>
            Export “{sourceLabel}” {versionLabel !== 'latest' ? `v${versionLabel}` : ''}
          </DialogTitle>
          <DialogDescription>
            Pick a target format and options. Each target shows how faithfully this source
            survives the conversion before you commit to it.
          </DialogDescription>
        </DialogHeader>

        <div className="mt-3 grid shrink-0 grid-cols-4 gap-2 text-xs">
          {STEP_LABELS.map((label, idx) => (
            <div
              key={label}
              className={`rounded-full border px-3 py-1.5 text-center ${
                idx <= stepIndex
                  ? 'border-accent bg-accent-soft font-medium text-accent-fg'
                  : 'border-border text-fg-muted'
              }`}
            >
              {idx + 1}. {label}
            </div>
          ))}
        </div>

        {error ? (
          <Alert variant="error" className="mt-3 shrink-0">
            {error}
          </Alert>
        ) : isMissingSourceCode(targetsErrorCode) && targetsErrorCode ? (
          // E1-6 (#6221): nothing captured to export from — say why and offer Re-import, not a retry.
          <MissingSourceNotice className="mt-3 shrink-0" code={targetsErrorCode} sourceLabel={sourceLabel} />
        ) : targetsError ? (
          // RC6-H3 (#6210): the targets read failed — say so, with a retry, not "reopen the dialog".
          <ErrorBanner
            className="mt-3 shrink-0"
            title="Couldn't load the export targets"
            description={targetsError}
            onRetry={retryTargets}
            data-testid="export-dialog-targets-error"
          />
        ) : staleTargets ? (
          // MFX-46.5: the targets service is unreachable — keep this source's last list, like the
          // import dialog keeps its built-in cards.
          <div className="mt-3 shrink-0">
            <StaleTargetsNotice savedAt={staleTargets.savedAt} onRetry={retryTargets} />
          </div>
        ) : null}

        <div
          data-testid="export-dialog-body"
          className={cn(
            'mt-4 flex flex-col',
            step === 'export' && emitted
              ? 'h-[60vh] min-h-[420px] overflow-hidden'
              : 'h-[60vh] min-h-[420px] overflow-y-auto',
          )}
        >
        {step === 'source' && (
          <div className="space-y-4">
            <div className="vdlg-export__card">
              <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-fg">
                <Package className="h-4 w-4 text-accent" aria-hidden />
                Source
              </div>
              <div className="my-3 h-px bg-inset" />
              {loading ? (
                <div className="flex items-center gap-2 text-sm text-fg-muted">
                  <Loader2 className="h-4 w-4 animate-spin text-accent" aria-hidden />
                  Measuring export fidelity for this source…
                </div>
              ) : (
                <div className="space-y-1">
                  <div className="text-sm font-medium text-fg">
                    {sourceLabel}
                  </div>
                  <div className="text-xs text-fg-muted">
                    Version {versionLabel}
                    {response ? ` · ${cards.length} export targets available` : ''}
                  </div>
                </div>
              )}
            </div>
            <p className="text-xs text-fg-muted">
              Export is scoped to this version: the fidelity badge on every target card is
              computed for this source, not a generic estimate.
            </p>
          </div>
        )}

        {step === 'target' && (
          <div className="space-y-4">
            {/* MFX-39.5: apply a saved preset, or pick several targets for one job. */}
            <ExportPresetPicker
              onApply={applyPreset}
              notice={presetNotice}
              manageHref="/ade/dashboard/export/studio?tab=presets"
            />
            <label className="xstd-check" data-testid="export-dialog-multi-toggle">
              <input
                type="checkbox"
                checked={multiMode}
                onChange={(event) => {
                  setMultiMode(event.target.checked);
                  setMultiKeys(event.target.checked && selectedKey ? [selectedKey] : []);
                  setMultiOptions({});
                }}
              />
              Several targets — one archive with a folder per target
            </label>
            {multiMode ? (
              <MultiTargetChecklist cards={cards} selected={multiKeys} onToggle={toggleMultiKey} />
            ) : (
            <>
            {sourceFormat && <OriginalSourceOption artifact={artifact} sourceFormat={sourceFormat} />}
            <ExportTargetGrid
              cards={cards}
              selectedKey={selectedKey}
              onSelect={handleSelect}
              readiness={readiness}
              preflight={preflight}
              order={targetOrder}
              onOrderChange={setTargetOrder}
              dialect={dialect}
              heading={
                <div className="text-center">
                  <div className="text-sm font-semibold text-fg">
                    Choose a target format
                  </div>
                  <p className="mt-1 text-xs text-fg-muted">
                    Fidelity badges are computed for <strong>this</strong> source (version{' '}
                    {versionLabel}).
                  </p>
                </div>
              }
            />

            {selected && optionFields.length > 0 && (
              <div className="vdlg-export__card">
                <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wide text-fg">
                  <SlidersHorizontal className="h-4 w-4 text-accent" aria-hidden />
                  Target options
                </div>
                <div className="my-3 h-px bg-inset" />
                <ExportOptionsForm
                  targetKey={selected.key}
                  fields={optionFields}
                  values={optionValues}
                  onChange={setOption}
                />
              </div>
            )}
            </>
            )}
            <SavePresetForm targets={presetTargets} deliveryProfileIds={presetDelivery?.ids ?? []} />
          </div>
        )}

        {step === 'export' && multiMode && (
          <div className="space-y-4" data-testid="export-dialog-multi-run">
            {presetDelivery ? (
              <p className="hive-quiet">
                Delivered with{' '}
                <strong>{presetDelivery.names.length ? presetDelivery.names.join(', ') : 'the preset’s delivery profiles'}</strong>{' '}
                as soon as
                the archive is built.
              </p>
            ) : null}
            <BetaFormatNotice formats={multiKeys} />
            <MultiExportRun
              mode="generate"
              body={multiBody}
              labels={targetLabels}
              archiveName={`${sourceLabel}-export.zip`}
            />
          </div>
        )}

        {step === 'fidelity' && selected && fidelity && (
          <div className="space-y-4">
            <FidelityWarningPanel
              targetLabel={selected.entry.descriptor.label}
              targetDescription={selected.entry.descriptor.description}
              fidelity={fidelity}
              preview={preview}
              previewLoading={previewLoading}
              previewError={previewError}
              acknowledged={acknowledged}
              onAcknowledgedChange={setAcknowledged}
            />
            {/* The destination-aware projection map (EFP-2.2) with its evidence drawer
                (EFP-2.3): where each construct lands, why, and what to do about it. Fetches
                the evidence for the same (source, target, changed-options) the preview above
                described, so both always show one projection snapshot. The drawer's safe
                remediation navigates back to the Target step (targets and options both live
                there in this dialog); an actual change re-previews and re-gates. */}
            <ProjectionGraphPanel
              artifact={artifact}
              version={version}
              target={selected.key}
              targetLabel={selected.entry.descriptor.label}
              options={changedOpts}
              envelopeProjection={preview?.fidelity.projection ?? null}
              enabled={open && step === 'fidelity'}
              onChangeTarget={() => setStep('target')}
              onChangeOptions={() => setStep('target')}
            />
          </div>
        )}

        {step === 'export' && !multiMode &&
          (emitted ? (
            <div className="flex h-full min-h-0 flex-col gap-2">
              <p className="shrink-0 text-xs text-fg-muted" data-testid="export-dialog-emitted">
                <CheckCircle2 className="mr-1.5 inline h-4 w-4 text-ok align-text-bottom" aria-hidden />
                {multiFile ? (
                  <>
                    Review <strong>{emitted.filename}</strong>, the main file, below. This target writes
                    several files: download the main file, or every file as a .zip.
                  </>
                ) : (
                  <>
                    Review <strong>{emitted.filename}</strong> below, then download the file or a .zip bundle.
                  </>
                )}
              </p>
              <BetaFormatNotice formats={[selected?.key]} className="shrink-0" />
              <ArtifactPreviewCard
                className="min-h-0 flex-1"
                artifact={emitted}
                report={preview?.fidelity.report ?? null}
                targetKey={selected?.key ?? null}
              />
            </div>
          ) : (
            <div className="flex h-full flex-col items-center justify-center gap-3 py-10 text-center">
              <Loader2 className="h-8 w-8 animate-spin text-accent" aria-hidden />
              <div className="text-sm text-fg">
                Emitting {selected?.entry.descriptor.label ?? 'the document'}…
              </div>
            </div>
          ))}
        </div>

        <div className="mt-4 flex shrink-0 justify-between gap-2 border-t border-border pt-3">
          <div className="flex gap-2">
            <Button variant="outline" onClick={handleClose} title={exporting ? 'Wait for the export to finish.' : undefined} disabled={exporting}>
              {emitted ? 'Close' : 'Cancel'}
            </Button>
            {!emitted && isFeatureReleased('export-studio') && (
              <Button
                variant="ghost"
                onClick={openInStudio}
                disabled={exporting}
                title="Open this export in the full-page Export Studio, carrying your selection."
              >
                <PanelsTopLeft className="h-4 w-4" aria-hidden />
                Open in Export Studio
              </Button>
            )}
          </div>
          <div className="flex gap-2">
            {(step === 'target' || step === 'fidelity' || (step === 'export' && multiMode)) && (
              <Button
                variant="outline"
                onClick={() => setStep(step === 'target' ? 'source' : 'target')}
              >
                Back
              </Button>
            )}
            {step === 'source' && (
              <Button
                onClick={() => setStep('target')}
                title={loading || !response ? 'Wait for the source to load.' : undefined}
                disabled={loading || !response}
                data-testid="export-dialog-choose-target"
              >
                <FileOutput className="h-4 w-4" aria-hidden />
                Choose target
              </Button>
            )}
            {step === 'target' && (
              <Button
                onClick={() => setStep(multiMode ? 'export' : 'fidelity')}
                title={multiMode ? (multiKeys.length < 2 ? 'Choose at least two targets.' : undefined) : !selected ? 'Choose a target.' : undefined}
                disabled={multiMode ? multiKeys.length < 2 : !selected}
                data-testid="export-dialog-continue"
              >
                Continue
              </Button>
            )}
            {step === 'fidelity' && (
              <Button
                onClick={() => void handleExport()}
                disabled={exporting || (needsAck && !acknowledged)}
                data-testid="export-dialog-export"
                title={
                  needsAck && !acknowledged
                    ? 'Acknowledge the fidelity loss to enable the export.'
                    : undefined
                }
              >
                <Download className="h-4 w-4" aria-hidden />
                {needsAck ? 'Export anyway' : 'Export'}
              </Button>
            )}
            {step === 'export' && emitted && (
              <>
                <Button
                  variant="outline"
                  onClick={() => void handleDownloadZip()}
                  disabled={zipping}
                  title={zipping ? 'Exporting every file of the bundle…' : undefined}
                  data-testid="export-dialog-download-zip"
                >
                  {zipping ? (
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden />
                  ) : (
                    <FileArchive className="h-4 w-4" aria-hidden />
                  )}
                  {multiFile ? 'Download all files (.zip)' : 'Download .zip'}
                </Button>
                <Button variant="outline" onClick={handleDownloadFile}>
                  <Download className="h-4 w-4" aria-hidden />
                  Download {emitted.filename}
                </Button>
                <Button onClick={handleClose} data-testid="export-dialog-done">
                  Done
                </Button>
              </>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export default ExportDialog;
