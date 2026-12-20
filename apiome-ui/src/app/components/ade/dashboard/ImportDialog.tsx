'use client';

/**
 * The import wizard (HIVE-6.4, #5315).
 *
 * Authority: `docs/mockups/build/import-wizard.html`, design language `docs/mockups/DESIGN.md`.
 *
 * This file keeps every piece of state and every write it had before the redesign — the intake,
 * the analysis, the async job, the quality snapshot. What
 * moved out is the skin and the decisions:
 *
 *   - the stepper, the head and the footer are `components/ade/import/ImportWizardChrome`;
 *   - which verb the footer carries, whether Back is allowed, how a job state reads and what the
 *     quality gate says are `importWizardModel`, so `import-wizard-model.test.ts` can assert the
 *     whole table without starting an import;
 *   - the one document an intake has produced, and when it may be analyzed, is `importIntake`;
 *   - the source grid, the intake tab bar and the File intake are their own components.
 *
 * The flow: Source → Analyze → Preview → [Changes] → Import → Done. Adding an MCP server is not a
 * spec import and has its own dialog (`mcp/AddMcpServerDialog`). *Changes* (IXH-3.7, #6321) is asked
 * for when Preview's **Import →** is pressed: if the slug resolves to an existing Project the
 * wizard stops there to compare the spec with that project's latest version; otherwise (and for
 * the Catalog) it goes straight to Import.
 */

import { useState, useEffect, useRef, useCallback } from 'react';
import { ListChecks } from 'lucide-react';
import {
  Dialog,
  DialogContent,
} from '../../../components/ui/Dialog';
import { Alert } from '../../../components/ui/Alert';
import { Button } from '../../../components/ui/Button';
import { AnalysisPanel } from './AnalysisPanel';
import { PreviewPanel, ImportOptions } from './PreviewPanel';
import type { AnalysisResult, FileMetadataPreview } from '../../../utils/openapi-analyzer';
import { analyzeSpecificationInWorker, extractFileMetadataInWorker } from '../../../utils/spec-analysis-client';
import { specFileTooLarge } from '../../../utils/spec-source-limit';
import ImportExecutionPanel from './ImportExecutionPanel';
import ImportCompletePanel from './ImportCompletePanel';
import UrlImportPanel, { type UrlImportPanelHandle, type UrlImportFooterState } from './UrlImportPanel';
import { useImportSources } from './useImportSources';
import { type ImportVariant } from './importSourceCatalog';
import ClipboardImportPanel from './ClipboardImportPanel';
import GitImportPanel from './GitImportPanel';
import SwaggerHubImportPanel from './SwaggerHubImportPanel';
import PostmanImportPanel from './PostmanImportPanel';
import { startImport, getImportStatus, rollbackImport } from '../../../../../lib/db/import-actions';
import { fetchProjectDelta, type ProjectDeltaState } from '../../../utils/import-project-delta';
import { planImportVersion } from '../../../utils/import-version-label';
import { generateSlug } from '../../../utils/slug';
import { appendProjectQualitySnapshot, buildQualitySnapshotReportExtras } from '../../../utils/project-quality-score-history';
import { buildUrlImportRecord, recordUrlImport, type UrlImportSource } from '../../../utils/url-import-record';
import { buildImportOriginalRecord, recordImportOriginal } from '../../../utils/import-original-record';
import {
  FileIntakePanel,
  ImportChangesPanel,
  ImportIntakeTabs,
  ImportSourceCards,
  ImportWizardBody,
  ImportWizardFooter,
  ImportWizardHead,
  ImportWizardSteps,
  RecentImportJobsDrawer,
  RecentImportsList,
  importFooterFor,
  importQualityGate,
  importWizardStepsFor,
  showsChangesStep,
  stepperIdFor,
  isAcceptedImportFile,
  detectAndDescribe,
  urlTestAction,
  IMPORT_WIZARD_COPY,
  type ImportArrayChoice,
  type ImportMergeChoice,
  type ImportWizardStep,
  projectsIntakeSourceFor,
  type ProjectsImportHandoff,
  canRestoreIntake,
  fileIntake,
  importStartErrorMessage,
  isIntakeReady,
  textIntake,
  type ImportIntake,
} from '../import';

interface ImportDialogProps {
  open: boolean;
  onClose: () => void;
  onSuccess?: () => void;
  tenantId: string;
  userId: string;
  /** When set, dialog opens and runs analysis with this spec (e.g. from AI Design Chat). */
  initialLLMSpec?: string | null;
  /** Called when initialLLMSpec has been consumed so parent can clear it. */
  onConsumeInitialLLMSpec?: () => void;
  /** True when this dialog was opened from New Project → Design with AI → Import This Spec. Back/Cancel then return to the New Project form (AI tab) instead of source selection. */
  openedFromNewProjectAI?: boolean;
  /** When openedFromNewProjectAI is true, called instead of onClose when user goes Back to "source" or clicks Cancel, so parent can reopen New Project on AI tab. */
  onReturnToNewProjectAI?: () => void;
  /** When set, the dialog opens straight onto this import source (e.g. 'git'). */
  initialSource?: string | null;
  /** Called once initialSource has been applied so the parent can clear it. */
  onConsumeInitialSource?: () => void;
  /**
   * A source handed over from **Import to catalog** (COA-4.3b, #7127). When set, the dialog loads
   * it into the matching intake (Clipboard, File or URL) and runs Analyze, so it opens on the
   * analysis step without the user pasting or uploading it again.
   */
  initialHandoff?: ProjectsImportHandoff | null;
  /** Called once initialHandoff has been applied so the parent can clear it. */
  onConsumeInitialHandoff?: () => void;
  /**
   * Which importer surface this dialog serves (MFI-23.12). `projects` offers the native
   * OpenAPI/Swagger intake; `catalog` offers the alternative (non-OpenAPI) formats; `all` (default)
   * shows every source card. Drives which source cards the grid lists.
   */
  variant?: ImportVariant;
}

const ImportDialog: React.FC<ImportDialogProps> = ({
  open,
  onClose,
  onSuccess,
  tenantId,
  userId,
  initialLLMSpec,
  onConsumeInitialLLMSpec,
  openedFromNewProjectAI,
  onReturnToNewProjectAI,
  initialSource,
  onConsumeInitialSource,
  initialHandoff,
  onConsumeInitialHandoff,
  variant = 'all',
}) => {
  const [currentStep, setCurrentStep] = useState<ImportWizardStep>('source');
  const [selectedSource, setSelectedSource] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  /**
   * The one document the active source has produced (#7858). Read through `intakeRef` after an
   * `await`, and written only through {@link replaceIntake}.
   */
  const [intake, setIntake] = useState<ImportIntake | null>(null);
  const intakeRef = useRef<ImportIntake | null>(null);
  /** Bumped whenever the source is chosen again, so a panel that has gone can no longer report. */
  const [intakeSession, setIntakeSession] = useState(0);
  const intakeSessionRef = useRef(0);
  /** Bumped per analysis, and whenever its document or the dialog goes, so a late result is ignored. */
  const analysisRequestRef = useRef(0);
  // A non-blocking notice about the picked file (FMT-1.1, #5412): either its extension is one no
  // registered adapter declares, or analysis failed and the detector identified the format. Never
  // an error — the file is analyzed regardless, and content sniffing has the final word.
  const [advisoryNotice, setAdvisoryNotice] = useState<string | null>(null);
  const [isLoadingMetadata, setIsLoadingMetadata] = useState(false);
  const [analysisResult, setAnalysisResult] = useState<AnalysisResult | null>(null);
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [importOptions, setImportOptions] = useState<ImportOptions | null>(null);
  /** The same options, for the import that starts after an `await`. */
  const importOptionsRef = useRef<ImportOptions | null>(null);
  /** `startImport` has been called and has not answered; the footer is disabled meanwhile. */
  const [starting, setStarting] = useState(false);
  /** The start in flight, or `null`. A ref, so a second press in the same tick is refused too. */
  const startRef = useRef<symbol | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [importSucceeded, setImportSucceeded] = useState(false);
  const [importComplete, setImportComplete] = useState(false);
  /** Where a URL import came from and the kind and options it used, captured when it starts (RAR-6.1). */
  const urlRecordRef = useRef<{
    jobId: string;
    source: UrlImportSource | null;
    sourceKind: string;
    options: Record<string, unknown>;
  } | null>(null);
  // COA-5.3: the text Analyze read, and the job that imported it, so REST can keep the original.
  const analyzedSourceRef = useRef<{ content: string; filename: string } | null>(null);
  const originalRecordRef = useRef<{ jobId: string; content: string; filename: string } | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  /** The Changes step's comparison with the target project's latest version (IXH-3.7). */
  const [projectDelta, setProjectDelta] = useState<ProjectDeltaState>({ status: 'idle' });
  /** Bumped per comparison request (and on Back / reset) so a stale answer is ignored. */
  const deltaRequestRef = useRef(0);
  /** The Changes step's merge strategy: `replace` (default), `additive` (#591) or `override` (#592). */
  const [mergeChoice, setMergeChoice] = useState<ImportMergeChoice>('replace');
  /** Under a merge, how arrays both sides define are combined (#595): `replace` (default), `append`, `deduplicate`. */
  const [arrayChoice, setArrayChoice] = useState<ImportArrayChoice>('replace');
  /** The mockup's *Recent import jobs* side-sheet (HIVE-6.4). */
  const [jobsDrawerOpen, setJobsDrawerOpen] = useState(false);

  const urlImportRef = useRef<UrlImportPanelHandle>(null);
  const dryRunRef = useRef(false);
  const [urlImportFooter, setUrlImportFooter] = useState<UrlImportFooterState>({
    canTestUrl: false,
    isTesting: false,
    urlTestedSuccessfully: false,
  });
  const handleUrlImportFooterState = useCallback((s: UrlImportFooterState) => {
    setUrlImportFooter(s);
  }, []);

  // MFI-1.3: the source-selection grid is data-driven. Built-in cards render immediately; any
  // server-registered adapter is merged in once `GET /api/import/sources` resolves. Only fetched
  // while the dialog is open.
  const { cards: sourceCards, fileExtensions } = useImportSources(open, variant);

  useEffect(() => {
    if (!importComplete || !importSucceeded || !jobId || !analysisResult?.qualityScore) return;
    if (dryRunRef.current) return;

    let cancelled = false;
    void (async () => {
      try {
        const status = await getImportStatus(jobId);
        if (cancelled) return;
        const projectId = (status as { result?: { projectId?: string } }).result?.projectId;
        if (!projectId) return;
        appendProjectQualitySnapshot(projectId, {
          overall: analysisResult.qualityScore.overall,
          grade: analysisResult.qualityScore.grade,
          importJobId: jobId,
          ...buildQualitySnapshotReportExtras(analysisResult),
        });
      } catch {
        // ignore
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [importComplete, importSucceeded, jobId, analysisResult]);

  // RAR-6.1: a successful URL import is recorded so REST re-checks the URL on its refresh cadence.
  // Best-effort and once per job; a dry run is never recorded (urlRecordRef is null for one).
  useEffect(() => {
    const pending = urlRecordRef.current;
    if (!importComplete || !importSucceeded || !jobId || !pending || pending.jobId !== jobId) return;
    urlRecordRef.current = null;
    void (async () => {
      try {
        const status = await getImportStatus(jobId);
        const result = (status as { result?: { projectId?: string; versionId?: string } }).result;
        const body = buildUrlImportRecord(pending.source, result, pending.sourceKind, pending.options);
        if (body) await recordUrlImport(body);
      } catch {
        // The import succeeded; only its auto-refresh is missing.
      }
    })();
  }, [importComplete, importSucceeded, jobId]);

  // COA-5.3: a successful import sends the text it read to REST, which keeps it (after the secret
  // scrub) as the revision's original. Best-effort and once per job; never for a dry run.
  useEffect(() => {
    const pending = originalRecordRef.current;
    if (!importComplete || !importSucceeded || !jobId || !pending || pending.jobId !== jobId) return;
    originalRecordRef.current = null;
    void (async () => {
      try {
        const status = await getImportStatus(jobId);
        const result = (status as { result?: { versionId?: string } }).result;
        const body = buildImportOriginalRecord(result, pending.content, pending.filename);
        if (body) await recordImportOriginal(body);
      } catch {
        // The import succeeded; only its stored original is missing.
      }
    })();
  }, [importComplete, importSucceeded, jobId]);

  /** Ignore the analysis in flight, if any: its document is no longer the one on screen. */
  const abandonAnalysis = useCallback(() => {
    analysisRequestRef.current += 1;
    setIsAnalyzing(false);
  }, []);

  /** Replace the intake record. An analysis of the previous one is abandoned. */
  const replaceIntake = useCallback(
    (next: ImportIntake | null) => {
      intakeRef.current = next;
      setIntake(next);
      abandonAnalysis();
    },
    [abandonAnalysis],
  );

  /** Show a source's intake afresh: whatever another source produced is dropped with its notices. */
  const openIntake = useCallback(
    (source: string | null, next: ImportIntake | null = null) => {
      intakeSessionRef.current += 1;
      setIntakeSession(intakeSessionRef.current);
      setSelectedSource(source);
      setIsLoadingMetadata(false);
      setAdvisoryNotice(null);
      setErrorMessage(null);
      replaceIntake(next);
    },
    [replaceIntake],
  );

  /**
   * Analyze a document and go on to the Analysis step, unless it is replaced, or the dialog
   * closes, before the answer arrives.
   *
   * @param read Returns the document's text.
   * @param filename The name to read it under.
   */
  const runAnalysis = useCallback(async (read: () => string | Promise<string>, filename: string) => {
    const request = ++analysisRequestRef.current;
    const isCurrent = () => analysisRequestRef.current === request;
    setErrorMessage(null);
    setIsAnalyzing(true);
    try {
      const content = await read();
      if (!isCurrent()) return;
      const result = await analyzeSpecificationInWorker(content, filename);
      // FMT-1.1 (#5412): the local analyzer reads only the OpenAPI/Swagger/Arazzo family. When it
      // cannot place a document, ask the registry-wide detector what the bytes actually are and
      // report *its* verdict, instead of leaving the user with a bare parse error.
      const notice = result.formatSupported || !isCurrent() ? null : await detectAndDescribe(content, filename);
      if (!isCurrent()) return;
      analyzedSourceRef.current = { content, filename };
      setAdvisoryNotice(notice);
      setAnalysisResult(result);
      setCurrentStep('analysis');
    } catch (error) {
      if (!isCurrent()) return;
      setErrorMessage(error instanceof Error ? error.message : 'Analysis failed. Please check the specification and try again.');
    } finally {
      if (isCurrent()) setIsAnalyzing(false);
    }
  }, []);

  // A dialog the parent closes keeps its state, so anything in flight must not move it later.
  useEffect(() => {
    if (open) return;
    abandonAnalysis();
    deltaRequestRef.current += 1;
    startRef.current = null;
    setStarting(false);
  }, [open, abandonAnalysis]);

  // When opened with spec from AI Design Chat (Projects dashboard), run analysis immediately
  useEffect(() => {
    if (!open || !initialLLMSpec) return;
    onConsumeInitialLLMSpec?.();
    openIntake('llm', textIntake('llm', initialLLMSpec, 'ai-generated-spec.json'));
    setCurrentStep('file-upload');
    void runAnalysis(() => initialLLMSpec, 'ai-generated-spec.json');
  }, [open, initialLLMSpec, onConsumeInitialLLMSpec, openIntake, runAnalysis]);

  // COA-4.3b (#7127): a source handed over from Import to catalog. It is loaded into the intake it
  // came in through — so Back from Analyze shows that intake with the source still in hand — and
  // analyzed straight away, the same way the AI Design Chat hand-off above is.
  useEffect(() => {
    if (!open || !initialHandoff) return;
    onConsumeInitialHandoff?.();
    const { text, filename, method, url } = initialHandoff;
    const source = projectsIntakeSourceFor(method);
    const handedOver =
      source === 'file'
        ? fileIntake(new File([text], filename))
        : textIntake(source, text, filename, {
            // Recorded like a URL fetched here, so the imported version keeps its auto-refresh (RAR-6.1).
            urlSource: source === 'url' && url ? { url, authenticated: false, contentType: null } : null,
          });
    openIntake(source, handedOver);
    setCurrentStep('file-upload');
    void runAnalysis(async () => {
      const metadata = await extractFileMetadataInWorker(text);
      // Not `replaceIntake`: the document is the same, so this analysis of it goes on.
      if (intakeRef.current === handedOver) {
        intakeRef.current = { ...handedOver, metadata };
        setIntake(intakeRef.current);
      }
      return text;
    }, filename);
  }, [open, initialHandoff, onConsumeInitialHandoff, openIntake, runAnalysis]);

  // When opened with a pre-selected source, jump straight to it.
  useEffect(() => {
    if (!open || !initialSource) return;
    onConsumeInitialSource?.();
    openIntake(initialSource);
    setCurrentStep('file-upload');
  }, [open, initialSource, onConsumeInitialSource, openIntake]);

  const handleSourceClick = (source: string) => {
    // Pressing the tab that is already open keeps what it holds.
    if (currentStep === 'file-upload' && source === selectedSource) return;
    openIntake(source);
    setCurrentStep('file-upload');
  };

  /** Drop the comparison, the version plan read from it, and any answer still on its way. */
  const resetProjectDelta = useCallback(() => {
    deltaRequestRef.current += 1;
    setProjectDelta({ status: 'idle' });
  }, []);

  /**
   * Take Preview's options. Naming another project while the comparison runs drops it, because
   * its answer would be about the project named before; the reader presses Import again.
   */
  const handleImportOptionsChange = useCallback(
    (next: ImportOptions | null) => {
      if (importOptionsRef.current?.projectSlug !== next?.projectSlug) resetProjectDelta();
      importOptionsRef.current = next;
      setImportOptions(next);
    },
    [resetProjectDelta],
  );

  const handleBack = () => {
    setErrorMessage(null);
    if (currentStep === 'done') {
      setCurrentStep('import');
    } else if (currentStep === 'import') {
      setCurrentStep(showsChangesStep(projectDelta) ? 'changes' : 'preview');
      setJobId(null);
    } else if (currentStep === 'changes') {
      // The plan belongs to this comparison. Preview can change the project, so it asks again.
      resetProjectDelta();
      setCurrentStep('preview');
    } else if (currentStep === 'preview') {
      resetProjectDelta();
      setCurrentStep('analysis');
    } else if (currentStep === 'analysis') {
      // If the source was LLM and we were opened from New Project AI, return to that conversation instead of source
      if (selectedSource === 'llm' && openedFromNewProjectAI && onReturnToNewProjectAI) {
        onReturnToNewProjectAI();
        return;
      }
      // If the source was LLM, skip file-upload and go straight back to source selection
      if (selectedSource === 'llm') {
        setCurrentStep('source');
        openIntake(null);
      } else {
        if (intake && !canRestoreIntake(intake)) replaceIntake(null);
        setCurrentStep('file-upload');
      }
      setAnalysisResult(null);
    } else if (currentStep === 'file-upload') {
      // If we were opened from New Project AI (e.g. landed on analysis then went back to file-upload), return to that conversation
      if (openedFromNewProjectAI && onReturnToNewProjectAI) {
        onReturnToNewProjectAI();
        return;
      }
      setCurrentStep('source');
      openIntake(null);
    }
  };

  const resetDialogState = () => {
    setCurrentStep('source');
    openIntake(null);
    setAnalysisResult(null);
    handleImportOptionsChange(null);
    setJobId(null);
    setImportSucceeded(false);
    setImportComplete(false);
    // A start still in flight is rolled back when it answers; see `beginImport`.
    startRef.current = null;
    setStarting(false);
    setJobsDrawerOpen(false);
    resetProjectDelta();
    setMergeChoice('replace');
    setArrayChoice('replace');
    dryRunRef.current = false;
  };

  const handleClose = async () => {
    // If opened from New Project AI, return to that conversation instead of closing to projects list
    if (openedFromNewProjectAI && onReturnToNewProjectAI) {
      if (jobId && currentStep === 'import') {
        try {
          await rollbackImport(jobId);
        } catch (e) {
          console.error('Failed to rollback import on close:', e);
        }
      }
      resetDialogState();
      onReturnToNewProjectAI();
      return;
    }

    // If there's a pending import job (during import step), roll back the transaction
    if (jobId && currentStep === 'import') {
      try {
        await rollbackImport(jobId);
      } catch (e) {
        console.error('Failed to rollback import on close:', e);
      }
    }

    // Call onSuccess callback if an import landed so the list refreshes.
    if (importSucceeded && onSuccess) {
      onSuccess();
    }

    resetDialogState();
    onClose();
  };

  const handleAnalyze = () => {
    if (!isIntakeReady(intake, selectedSource)) return;
    const { file, content, filename } = intake;
    void runAnalysis(() => (file ? file.text() : content ?? ''), filename);
  };

  /**
   * The active panel's document, or `null` when what it last reported no longer matches its form.
   * Nothing is analyzed here: the reader presses *Analyze →* (*Continue* on the URL tab).
   *
   * Both callbacks are bound to the session they were made in, so a fetch that answers after its
   * panel has gone cannot put its document under another source.
   */
  const reportIntake = useCallback(
    (next: ImportIntake | null) => {
      if (intakeSessionRef.current !== intakeSession) return;
      const held = intakeRef.current;
      // The clipboard panel reads its text again on mount; the same text is not a new document.
      if (held === next || (held && next && held.source === next.source && held.content === next.content && !next.urlSource)) return;
      replaceIntake(next);
    },
    [intakeSession, replaceIntake],
  );

  const handleSpecificationInvalidated = useCallback(() => reportIntake(null), [reportIntake]);

  const handleSpecificationReady = useCallback(
    (content: string, filename: string, metadata?: FileMetadataPreview, urlSource?: UrlImportSource) => {
      reportIntake(
        content && selectedSource ? textIntake(selectedSource, content, filename, { metadata, urlSource }) : null,
      );
    },
    [reportIntake, selectedSource],
  );

  const handleDragEnter = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
  };

  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);

    const files = e.dataTransfer.files;
    if (files && files.length > 0) {
      void handleFileSelect(files[0]);
    }
  };

  const handleFileSelect = async (file: File) => {
    // FMT-1.1 (#5412): the extension is a *hint*, not a gate. This used to reject anything outside a
    // hard-coded ten-entry list, which made thirty-three registered adapters unreachable. An
    // unrecognized name is now accepted and routed to detection — content sniffing decides the
    // format, and the detector's verdict is what the user is told if it turns out to be nothing.
    const recognized = isAcceptedImportFile(file.name, fileExtensions);

    const tooLarge = specFileTooLarge(file);
    if (tooLarge) {
      setErrorMessage(tooLarge);
      return;
    }

    setErrorMessage(null);
    setIsLoadingMetadata(false);
    replaceIntake(fileIntake(file));
    setAdvisoryNotice(
      recognized
        ? null
        : `No import source claims the extension on "${file.name}". We'll analyze its contents anyway and tell you what it turns out to be.`,
    );

    // A ZIP is a bundle, not a document — it is only opened once Analyze runs.
    if (file.name.toLowerCase().endsWith('.zip')) return;

    // Another file, or another source, may be chosen while this one is read.
    const isCurrent = () => intakeRef.current?.file === file;
    setIsLoadingMetadata(true);
    try {
      const metadata = await extractFileMetadataInWorker(await file.text());
      if (!isCurrent()) return;
      // Not `replaceIntake`: the document is the same, so an analysis of it goes on.
      intakeRef.current = fileIntake(file, metadata);
      setIntake(intakeRef.current);
    } catch (error) {
      if (!isCurrent()) return;
      setErrorMessage(
        error instanceof Error ? error.message : 'Could not read or preview this file. Try another file or format.'
      );
    } finally {
      if (isCurrent()) setIsLoadingMetadata(false);
    }
  };

  /**
   * The project slug the commit will use — Preview's slug, else one derived from the title.
   * Shared by the commit and the Changes comparison so both resolve the same project.
   */
  const importProjectSlug = (): string =>
    importOptionsRef.current?.projectSlug ||
    generateSlug(analysisResult?.document?.info?.title || 'new-project') ||
    'imported-project';

  /**
   * Ask whether this import is a new version of an existing Project (IXH-3.7).
   *
   * @param fromPreview `true` when Preview's primary asked: a "not a new version" answer then goes
   *   straight on to the import. From the Changes step's retry it only refreshes the step.
   */
  const checkProjectDelta = async (fromPreview: boolean) => {
    if (!analysisResult || !importOptionsRef.current || startRef.current) return;
    setErrorMessage(null);
    // An Arazzo workflow document is not an API version — there is nothing to compare.
    if (analysisResult.format === 'arazzo') {
      if (fromPreview) void beginImport({ status: 'skip' });
      return;
    }
    const request = ++deltaRequestRef.current;
    setProjectDelta({ status: 'checking' });
    // A new comparison (another project or spec) starts from the default strategy (#591).
    if (fromPreview) {
      setMergeChoice('replace');
      setArrayChoice('replace');
    }
    const next = await fetchProjectDelta({
      document: analysisResult.document,
      project_slug: importProjectSlug(),
    });
    if (request !== deltaRequestRef.current) return; // the reader moved on
    setProjectDelta(next);
    if (!fromPreview) return;
    if (showsChangesStep(next)) setCurrentStep('changes');
    else void beginImport(next);
  };

  /** The version label Preview asks for. */
  const requestedVersionLabel = (): string =>
    importOptionsRef.current?.targetVersion || analysisResult?.document?.info?.version || '1.0.0';

  /**
   * The version the import will create, when it lands in an existing project (#590): the requested
   * label, or the next free sub-version (`1.0.0b`) when the project already has it.
   *
   * @param delta The comparison with the project the import targets.
   * @returns The plan, or `null` for a first-time import or when the comparison could not say.
   */
  const versionPlanFor = (delta: ProjectDeltaState) =>
    delta.status === 'ready'
      ? planImportVersion(requestedVersionLabel(), delta.delta.existing_version_labels)
      : null;

  /**
   * Start the import job and go on to the Import step.
   *
   * @param delta The comparison this import was decided on. It is passed in rather than read from
   *   state, which still holds the previous one when the import follows the comparison directly.
   */
  const beginImport = async (delta: ProjectDeltaState) => {
    const importOptions = importOptionsRef.current;
    if (!analysisResult || !importOptions || startRef.current) return;
    const versionPlan = versionPlanFor(delta);
    const merging = showsChangesStep(delta) && mergeChoice !== 'replace';

    setErrorMessage(null);
    dryRunRef.current = Boolean(importOptions.dryRun);

    // Validate that we have required IDs
    if (!tenantId) {
      setErrorMessage('Import failed: no workspace is selected.');
      return;
    }
    if (!userId) {
      setErrorMessage('Import failed: you are not signed in.');
      return;
    }

    const document = analysisResult.document;
    const sourceKind = analysisResult.format === 'arazzo' ? 'arazzo' : 'openapi';
    const jobOptions = {
      selectedSchemas: importOptions.selectedSchemas,
      applyNamingConvention: importOptions.applyNamingConvention ?? true,
      classNamingConvention: importOptions.classNamingConvention ?? 'PascalCase',
      propertyNamingConvention: importOptions.propertyNamingConvention ?? 'camelCase',
      classNameMap: importOptions.classNameMap,
      classPrefix: (importOptions.classPrefix ?? '').trim() || undefined,
      classSuffix: (importOptions.classSuffix ?? '').trim() || undefined,
      typeMapping: importOptions.typeMapping,
      defaultValues: importOptions.defaultValues,
      requiredOverrides: importOptions.requiredOverrides,
      descriptionOverrides: importOptions.descriptionOverrides,
      generateExamples: importOptions.generateExamples ?? false,
      dryRun: importOptions.dryRun ?? false,
      incrementalMode: importOptions.incrementalMode ?? false,
      // #590: an import the Changes step showed lands in an existing project; if its label is taken
      // by the time it commits, the importer picks the next free sub-version rather than failing.
      ...(versionPlan ? { onVersionConflict: 'create-version' as const } : {}),
      // #591: the Changes step's merge strategy; only offered there, so only sent when it was shown.
      ...(merging ? { mergeStrategy: mergeChoice } : {}),
      // #595: how that merge combines arrays; only under a merge, and only when not the default.
      ...(merging && arrayChoice !== 'replace' ? { arrayMergeStrategy: arrayChoice } : {}),
    };
    const start = Symbol('import start');
    startRef.current = start;
    setStarting(true);
    let job: { jobId: string };
    try {
      job = await startImport({
        tenantId,
        userId,
        sourceKind,
        document,
        project: {
          name: importOptions.projectName || (document?.info?.title || 'New Project'),
          slug: importProjectSlug(),
          description: document?.info?.description || null
        },
        version: {
          versionId: versionPlan?.label ?? requestedVersionLabel(),
          description: 'Imported from OpenAPI specification'
        },
        options: jobOptions
      });
    } catch (error) {
      // A dialog that has closed has nowhere to say it, and nothing was started.
      if (startRef.current !== start) return;
      startRef.current = null;
      setStarting(false);
      setErrorMessage(importStartErrorMessage(error));
      return;
    }
    if (startRef.current !== start) {
      // Closed while the job was being created: undo it, as closing on the Import step does.
      try {
        await rollbackImport(job.jobId);
      } catch (e) {
        console.error('Failed to rollback import on close:', e);
      }
      return;
    }
    startRef.current = null;
    setStarting(false);

    urlRecordRef.current =
      selectedSource === 'url' && !importOptions.dryRun
        ? { jobId: job.jobId, source: intake?.urlSource ?? null, sourceKind, options: { ...jobOptions } }
        : null;
    originalRecordRef.current =
      analyzedSourceRef.current && !importOptions.dryRun
        ? { jobId: job.jobId, ...analyzedSourceRef.current }
        : null;
    setJobId(job.jobId);
    setCurrentStep('import');
  };

  const footer = importFooterFor({
    step: currentStep,
    source: selectedSource,
    importComplete,
    importSucceeded,
    analyzing: isAnalyzing,
    intakeReady: isIntakeReady(intake, selectedSource),
    analysisImportable: Boolean(analysisResult?.isValid && analysisResult?.formatSupported),
    hasSelection: Boolean(importOptions && importOptions.selectedSchemas.length > 0),
    checkingChanges: currentStep === 'preview' && projectDelta.status === 'checking',
    starting,
  });

  const qualityGate = currentStep === 'analysis' ? importQualityGate(analysisResult) : null;

  /** The one forward action of the step the wizard is on. */
  const handlePrimary = () => {
    if (currentStep === 'analysis') {
      setCurrentStep('preview');
      return;
    }
    if (currentStep === 'preview') {
      void checkProjectDelta(true);
      return;
    }
    if (currentStep === 'changes') {
      void beginImport(projectDelta);
      return;
    }
    if (currentStep === 'import') {
      setCurrentStep('done');
      return;
    }
    if (currentStep === 'done') {
      void handleClose();
      return;
    }
    if (currentStep === 'file-upload') {
      handleAnalyze();
    }
  };

  const handleCancel = () => {
    void handleClose();
  };

  /** What the picked file's preview detected; Done names it. Other sources leave it unsaid. */
  const importedFileFormat = intake?.file ? intake.metadata?.format : undefined;

  const urlTest = urlTestAction(urlImportFooter);
  const showUrlTest = currentStep === 'file-upload' && selectedSource === 'url';

  /** The intake panel for the chosen source, or the card grid when none is chosen yet. */
  const renderStep = () => {
    if (currentStep === 'source') {
      return (
        <div className="flex flex-col gap-5">
          <ImportSourceCards
            cards={sourceCards}
            selected={selectedSource}
            onSelect={handleSourceClick}
            hotkeys
          />
          {/* HIVE-11.11: the space under the tiles shows the last three imports, when any. */}
          <RecentImportsList onShowAll={() => setJobsDrawerOpen(true)} />
        </div>
      );
    }

    if (currentStep === 'analysis' && analysisResult) {
      return (
        <div className="flex flex-col gap-4">
          {qualityGate ? (
            <Alert variant={qualityGate.tone}>
              <span className="font-semibold">{qualityGate.title}</span> — {qualityGate.body}
            </Alert>
          ) : null}
          <AnalysisPanel fileName={intake?.file?.name || ''} analysis={analysisResult} />
        </div>
      );
    }

    if (currentStep === 'preview' && analysisResult) {
      return <PreviewPanel analysis={analysisResult} onImportOptionsChange={handleImportOptionsChange} />;
    }

    if (currentStep === 'changes') {
      return (
        <ImportChangesPanel
          state={projectDelta}
          onRetry={() => void checkProjectDelta(false)}
          versionPlan={versionPlanFor(projectDelta)}
          mergeChoice={mergeChoice}
          onMergeChoiceChange={setMergeChoice}
          arrayChoice={arrayChoice}
          onArrayChoiceChange={setArrayChoice}
        />
      );
    }

    if (currentStep === 'import' && jobId) {
      return (
        <ImportExecutionPanel
          jobId={jobId}
          selectedSchemas={importOptions?.selectedSchemas ?? []}
          isReviewing={importComplete}
          onComplete={(succeeded) => {
            setImportComplete(true);
            setImportSucceeded(succeeded);
          }}
          onRetry={(newJobId) => {
            setJobId(newJobId);
            setImportComplete(false);
          }}
        />
      );
    }

    if (currentStep === 'done') {
      return jobId ? (
        <ImportCompletePanel
          jobId={jobId}
          sourceFormat={importedFileFormat === 'unknown' ? null : importedFileFormat}
        />
      ) : null;
    }

    // Everything below is the intake step: the tab bar, then the chosen source's panel.
    const panel = (() => {
      switch (selectedSource) {
        case 'file':
          return (
            <FileIntakePanel
              extensions={fileExtensions}
              file={intake?.file ?? null}
              metadata={intake?.metadata ?? null}
              loading={isLoadingMetadata}
              dragging={isDragging}
              onDragEnter={handleDragEnter}
              onDragOver={handleDragOver}
              onDragLeave={handleDragLeave}
              onDrop={handleDrop}
              onPick={(file) => void handleFileSelect(file)}
              onRemove={() => {
                replaceIntake(null);
                setIsLoadingMetadata(false);
                setAdvisoryNotice(null);
              }}
            />
          );
        case 'url':
          return (
            <UrlImportPanel
              key={intakeSession}
              ref={urlImportRef}
              initialSpecification={
                intake?.source === 'url' && intake.content && intake.urlSource
                  ? { url: intake.urlSource.url, content: intake.content, metadata: intake.metadata }
                  : null
              }
              onSpecificationFetched={handleSpecificationReady}
              onSpecificationInvalidated={handleSpecificationInvalidated}
              onFooterStateChange={handleUrlImportFooterState}
            />
          );
        case 'clipboard':
        case 'llm':
          return (
            <ClipboardImportPanel
              key={intakeSession}
              initialContent={intake?.content ?? ''}
              onSpecificationReady={handleSpecificationReady}
            />
          );
        case 'git':
          return (
            <GitImportPanel
              key={intakeSession}
              userId={userId}
              onSpecificationFetched={handleSpecificationReady}
              onSpecificationInvalidated={handleSpecificationInvalidated}
              fileExtensions={fileExtensions}
            />
          );
        case 'swaggerhub':
          return (
            <SwaggerHubImportPanel
              key={intakeSession}
              onSpecificationFetched={handleSpecificationReady}
              onSpecificationInvalidated={handleSpecificationInvalidated}
            />
          );
        case 'postman':
          return (
            <PostmanImportPanel
              key={intakeSession}
              onSpecificationFetched={handleSpecificationReady}
              onSpecificationInvalidated={handleSpecificationInvalidated}
            />
          );
        default:
          return null;
      }
    })();

    return (
      <div className="flex min-h-0 flex-col gap-4">
        <ImportIntakeTabs cards={sourceCards} active={selectedSource} onSelect={handleSourceClick} />
        {panel}
      </div>
    );
  };

  return (
    <>
      <Dialog
        open={open}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) void handleClose();
        }}
      >
        {/* HIVE-11.11: `lg` and as tall as the step needs (up to the viewport), not a fixed
            full-height sheet that leaves the source step half empty. */}
        <DialogContent
          size="lg"
          className="imp-wizard imp-wizard--fit"
          closeLabel={IMPORT_WIZARD_COPY.closeWarning}
        >
          <ImportWizardHead
            actions={
              <Button variant="ghost" size="sm" onClick={() => setJobsDrawerOpen(true)}>
                <ListChecks aria-hidden />
                {IMPORT_WIZARD_COPY.jobsDrawerTitle}
              </Button>
            }
          />
          <ImportWizardSteps
            steps={importWizardStepsFor(showsChangesStep(projectDelta))}
            current={stepperIdFor(currentStep)}
            complete={currentStep === 'done'}
          />
          <ImportWizardBody>
            {errorMessage ? (
              <Alert variant="danger" className="mb-4">
                {errorMessage}
              </Alert>
            ) : null}
            {/*
              FMT-1.1 (#5412): an extension no adapter declares is a *warning*, not a rejection —
              the file is analyzed anyway and detection decides. `info`, never `danger`: nothing has
              failed yet, and the common case is a correctly-named file of a format whose adapter
              simply does not spell that suffix.
            */}
            {advisoryNotice ? (
              <Alert variant="info" className="mb-4" data-testid="import-advisory-notice">
                {advisoryNotice}
              </Alert>
            ) : null}
            {renderStep()}
          </ImportWizardBody>
          <ImportWizardFooter
            footer={footer}
            onBack={handleBack}
            onCancel={handleCancel}
            onPrimary={handlePrimary}
            extra={
              showUrlTest ? (
                <Button
                  variant={urlTest.tested ? 'success' : 'outline'}
                  onClick={() => void urlImportRef.current?.testUrl()}
                  disabled={urlTest.disabled}
                  title={
                    urlImportFooter.isTesting
                      ? 'Testing the URL…'
                      : urlTest.disabled
                        ? 'Enter a valid URL first'
                        : undefined
                  }
                >
                  {urlTest.label}
                </Button>
              ) : undefined
            }
          />
        </DialogContent>
      </Dialog>
      <RecentImportJobsDrawer open={jobsDrawerOpen} onOpenChange={setJobsDrawerOpen} />
    </>
  );
};

export default ImportDialog;
