'use client';

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Button } from '../../../components/ui/Button';
import { Badge } from '../../../components/ui/Badge';
import { ErrorState } from '../../../components/ui/ErrorState';
import { BetaFormatNotice } from '../../../components/ui/FormatMaturityBadge';
import {
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Palette,
  FileText,
  Plus,
  ListChecks,
  FolderOpen,
  Download,
  ShieldCheck,
  ShieldX,
  Undo2
} from 'lucide-react';
import { getImportStatus, rollbackCompletedImport } from '../../../../../lib/db/import-actions';
import { buildDesignerEditorHref } from '../../../../../lib/external-links';
import { buildImportErrorReport, getImportErrorReportFilename, type ImportErrorReport, type ImportStatusForReport } from '../../../../../lib/db/import-error-report';
import { describeImportMerge, type ImportMergeStats } from '../../../../../lib/import-merge';
import { describeImportUndo } from '../../../../../lib/import-undo';
import ConfirmDialog from '../../../components/dialogs/ConfirmDialog';
import { SchemaVersionScoringPanel } from './SchemaVersionScoringPanel';

interface ImportCompletePanelProps {
  jobId: string;
  /**
   * The format the import read (the wizard's detected format), so a beta format's result carries
   * the FMT-2 notice (#8018). Omitted or unknown: no notice.
   */
  sourceFormat?: string | null;
}

interface VerificationResult {
  passed: boolean;
  classesVerified: number;
  propertiesVerified: number;
  mismatches: Array<{
    type: string;
    className: string;
    propertyName?: string;
    message: string;
  }>;
}

interface RawImportSummary {
  classesCreated?: number;
  warnings?: number;
  failed?: number;
  propertiesCreated?: number;
  pathsImported?: number;
  totalTime?: number;
  sourceName?: string;
  projectName?: string;
  projectId?: string;
  versionId?: string;
  dryRun?: boolean;
  incrementalMode?: boolean;
  /** True when the import was skipped because the version already existed: nothing to undo. */
  skippedDuplicateVersion?: boolean;
  /** Set when the requested version was taken and a sub-version was created instead (#590). */
  versionLabelAdjusted?: { requested: string; used: string };
  /** Set when the import was merged into the latest version (#591 additive, #592 override). */
  importMerge?: ImportMergeStats;
  classes?: Array<{
    name: string;
    status: 'success' | 'warning' | 'failed';
  }>;
  verification?: VerificationResult;
}

interface ImportStatusResponse {
  state: string;
  result?: {
    projectId?: string;
    versionId?: string;
  };
  /** Whether the import created its project; when not, undo removes only its version (#7832). */
  projectCreated?: boolean;
  summary?: RawImportSummary;
}

interface ImportSummary {
  success: number;
  warnings: number;
  failed: number;
  properties: number;
  paths: number;
  totalTime?: number;
  sourceName?: string;
  projectName?: string;
  projectId?: string;
  versionId?: string;
  /** The version label the import created (`versionId` is the version's record id). */
  versionLabel?: string;
  dryRun?: boolean;
  incrementalMode?: boolean;
  /** True when the import was skipped because the version already existed: nothing to undo. */
  skippedDuplicateVersion?: boolean;
  /** Set when the requested version was taken and a sub-version was created instead (#590). */
  versionLabelAdjusted?: { requested: string; used: string };
  /** Set when the import was merged into the latest version (#591 additive, #592 override). */
  importMerge?: ImportMergeStats;
  schemas?: Array<{
    name: string;
    status: 'success' | 'warning' | 'failed';
  }>;
  verification?: VerificationResult;
}


/** The project's lint findings, worst first: the lint workspace filtered to the project, sorted by severity. */
export function buildImportFindingsHref(projectId: string): string {
  return `/ade/dashboard/lint-workspace?projectId=${encodeURIComponent(projectId)}&sort=severity`;
}

/** The project's versions page. */
export function buildImportProjectHref(projectId: string): string {
  return `/ade/dashboard/versions?projectId=${encodeURIComponent(projectId)}`;
}

export default function ImportCompletePanel({ jobId, sourceFormat = null }: ImportCompletePanelProps) {
  const router = useRouter();
  const [summary, setSummary] = useState<ImportSummary | null>(null);
  const [report, setReport] = useState<ImportErrorReport | null>(null);
  /**
   * The job's state. `unknown` until the status has been read: the panel must not claim
   * "Import Complete!" for a job whose status it could not read (RCU-70, #7874).
   */
  const [state, setState] = useState<'unknown' | 'completed' | 'failed' | 'canceled' | 'rolled-back' | string>('unknown');
  const [loading, setLoading] = useState(true);
  /** Why the status could not be read, or null. While set, the panel offers Retry and no summary. */
  const [statusError, setStatusError] = useState<string | null>(null);
  const [statusAttempt, setStatusAttempt] = useState(0);
  const [isRollingBack, setIsRollingBack] = useState(false);
  const [rollbackError, setRollbackError] = useState<string | null>(null);
  /** Whether the import created its project (undo deletes it) or added a version (undo removes only that). */
  const [projectCreated, setProjectCreated] = useState(false);
  const [confirmingUndo, setConfirmingUndo] = useState(false);

  useEffect(() => {
    // A status that answers after the job (or the attempt) changed is not this panel's to show.
    let cancelled = false;
    const fetchStatus = async () => {
      setLoading(true);
      setStatusError(null);
      try {
        const status = await getImportStatus(jobId) as ImportStatusResponse;
        if (cancelled) return;
        if (!status || typeof status.state !== 'string') {
          throw new Error('The import status came back empty.');
        }
        setState(status.state);
        setProjectCreated(status.projectCreated === true);

        // Surface the same failures the downloadable report contains (errors,
        // warnings, failed classes, verification mismatches) directly in the UI.
        try {
          setReport(buildImportErrorReport(status as unknown as ImportStatusForReport));
        } catch (reportErr) {
          console.error('Error building import error report:', reportErr);
        }

        // Extract summary from status; use result for projectId/versionId when completed
        const result = status.result;
        if (status.summary) {
          const rawSummary = status.summary;
          setSummary({
            success: rawSummary.classesCreated ?? 0,
            warnings: rawSummary.warnings ?? 0,
            failed: rawSummary.failed ?? 0,
            properties: rawSummary.propertiesCreated ?? 0,
            paths: rawSummary.pathsImported ?? 0,
            totalTime: rawSummary.totalTime,
            sourceName: rawSummary.sourceName,
            projectName: rawSummary.projectName,
            projectId: result?.projectId ?? rawSummary.projectId,
            versionId: result?.versionId ?? rawSummary.versionId,
            versionLabel: rawSummary.versionId,
            dryRun: rawSummary.dryRun === true,
            incrementalMode: rawSummary.incrementalMode === true,
            skippedDuplicateVersion: rawSummary.skippedDuplicateVersion === true,
            versionLabelAdjusted: rawSummary.versionLabelAdjusted,
            importMerge: rawSummary.importMerge,
            schemas: rawSummary.classes?.map((c) => ({
              name: c.name,
              status: c.status
            })) || [],
            verification: rawSummary.verification ? {
              passed: rawSummary.verification.passed,
              classesVerified: rawSummary.verification.classesVerified,
              propertiesVerified: rawSummary.verification.propertiesVerified,
              mismatches: rawSummary.verification.mismatches || []
            } : undefined
          });
        }
      } catch (e) {
        if (cancelled) return;
        console.error('Error fetching import status:', e);
        setState('unknown');
        setSummary(null);
        setStatusError(e instanceof Error && e.message ? e.message : 'The import status could not be read.');
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void fetchStatus();
    return () => {
      cancelled = true;
    };
  }, [jobId, statusAttempt]);

  /** Where the new project's lint findings are, errors before warnings. */
  const handleSeeWhatToFix = () => {
    if (!summary?.projectId) return;
    router.push(buildImportFindingsHref(summary.projectId));
  };

  /** Where the new project's versions are. */
  const handleOpenProject = () => {
    if (!summary?.projectId) return;
    router.push(buildImportProjectHref(summary.projectId));
  };

  const handleViewInDesigner = () => {
    if (designerHref) router.push(designerHref);
  };

  const handleRollbackCompleted = async () => {
    if (!jobId) return;
    setIsRollingBack(true);
    setRollbackError(null);
    try {
      const result = await rollbackCompletedImport(jobId);
      if (result.success) {
        setState('rolled-back');
        setConfirmingUndo(false);
      } else {
        setRollbackError(result.error ?? 'Rollback failed');
      }
    } catch (e) {
      console.error('Rollback failed:', e);
      setRollbackError(e instanceof Error ? e.message : 'Rollback failed');
    } finally {
      setIsRollingBack(false);
    }
  };

  const handleDownloadErrorReport = async () => {
    try {
      const status = await getImportStatus(jobId);
      const exportedAt = new Date().toISOString();
      const report = buildImportErrorReport(status as ImportStatusForReport, exportedAt);
      const blob = new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = getImportErrorReportFilename(status.jobId, exportedAt);
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      console.error('Failed to download error report:', e);
    }
  };

  const formatDuration = (ms?: number) => {
    if (!ms) return 'N/A';
    if (ms < 1000) return `${ms}ms`;
    return `${(ms / 1000).toFixed(1)} seconds`;
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-12">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-accent"></div>
      </div>
    );
  }

  if (statusError || state === 'unknown') {
    return (
      <div data-testid="import-status-unknown">
        <ErrorState
          title="Import status unavailable"
          description={`${statusError ?? 'The import status could not be read.'} The import may still have finished: try again, or check the project list.`}
          onRetry={() => setStatusAttempt((attempt) => attempt + 1)}
        />
      </div>
    );
  }

  const isSuccess = state === 'completed';
  const isDryRun = isSuccess && summary?.dryRun === true;
  const isIncremental = isSuccess && summary?.incrementalMode === true && !summary?.dryRun;
  const isFailed = state === 'failed';
  const isRolledBack = state === 'rolled-back';
  const undoCopy = describeImportUndo({
    projectCreated,
    projectName: summary?.projectName,
    versionLabel: summary?.versionLabel,
  });
  const canOpenProject =
    isSuccess && !isDryRun && Boolean(summary?.projectId) && !isRolledBack;
  // The Designer button shows only when a Designer is configured (the link is null otherwise).
  const designerHref =
    canOpenProject && summary?.projectId && summary?.versionId
      ? buildDesignerEditorHref(summary.projectId, summary.versionId)
      : null;
  // Nothing to report: no error report button.
  const hasFindingsToReport =
    (summary?.warnings ?? 0) > 0 ||
    (summary?.failed ?? 0) > 0 ||
    (report?.errorsAndWarnings.length ?? 0) > 0 ||
    (report?.failedClasses.length ?? 0) > 0 ||
    (report?.verificationMismatches.length ?? 0) > 0;
  const canUndo =
    isSuccess && !isDryRun && Boolean(summary?.projectId) && !summary?.skippedDuplicateVersion && !isRolledBack;

  return (
    <div className="space-y-6">
      {/* Success/Failure/Rolled-back Header */}
      <div className="flex flex-col items-center justify-center py-8">
        <div className={`w-20 h-20 rounded-full flex items-center justify-center mb-4 ${
          isSuccess 
            ? 'bg-ok-soft' 
            : isFailed 
            ? 'bg-danger-soft'
            : isRolledBack
            ? 'bg-inset'
            : 'bg-warn-soft'
        }`}>
          {isSuccess ? (
            <CheckCircle2 className="h-10 w-10 text-ok" />
          ) : isFailed ? (
            <XCircle className="h-10 w-10 text-danger" />
          ) : isRolledBack ? (
            <Undo2 className="h-10 w-10 text-fg-muted" />
          ) : (
            <AlertTriangle className="h-10 w-10 text-warn" />
          )}
        </div>
        <h2 className="text-2xl font-bold text-fg">
          {isDryRun ? 'Dry run complete' : isSuccess ? 'Import Complete!' : isFailed ? 'Import Failed' : isRolledBack ? 'Import Rolled Back' : 'Import Canceled'}
        </h2>
        {isSuccess && <BetaFormatNotice formats={[sourceFormat]} className="mt-3 max-w-md" />}
        {isDryRun && (
          <p className="text-fg-muted mt-2 text-center max-w-md">
            No project or data was created. To import for real, go back and run again with &quot;Dry run (preview only)&quot; unchecked.
          </p>
        )}
        {isIncremental && (summary?.failed ?? 0) > 0 && (
          <p className="text-fg-muted mt-2 text-center max-w-md">
            {summary?.success ?? 0} class(es) imported; {summary?.failed ?? 0} skipped due to errors.
          </p>
        )}
        {isRolledBack && (
          <p className="text-fg-muted mt-2">{undoCopy.doneMessage}</p>
        )}
        {!isSuccess && !isRolledBack && !isDryRun && (
          <p className="text-fg-muted mt-2">
            {isFailed
              ? 'There was an error during the import process.'
              : 'The import was canceled before completion.'}
          </p>
        )}
      </div>

      {/* Import Summary */}
      <div className="bg-surface rounded-xl border border-border p-6">
        <div className="flex items-center gap-2 mb-4">
          <h3 className="text-lg font-semibold text-fg">Import Summary</h3>
          {isDryRun && (
            <Badge variant="secondary" className="text-xs">Preview only</Badge>
          )}
          {isIncremental && (
            <Badge variant="secondary" className="text-xs">Incremental</Badge>
          )}
        </div>

        {/* Imported Counts */}
        <div className="grid grid-cols-1 gap-4 mb-6 sm:grid-cols-3">
          <div className="bg-ok-soft rounded-lg p-4 text-center border border-ok">
            <div className="text-3xl font-bold text-ok">
              {(summary?.success || 0).toLocaleString()}
            </div>
            <div className="text-sm text-ok flex items-center justify-center gap-1 mt-1">
              <CheckCircle2 className="h-4 w-4" />
              Classes imported
            </div>
          </div>
          <div className="bg-accent-soft rounded-lg p-4 text-center border border-accent">
            <div className="text-3xl font-bold text-accent">
              {(summary?.properties || 0).toLocaleString()}
            </div>
            <div className="text-sm text-accent flex items-center justify-center gap-1 mt-1">
              <FileText className="h-4 w-4" />
              Properties imported
            </div>
          </div>
          <div className="bg-accent-soft rounded-lg p-4 text-center">
            <div className="text-3xl font-bold text-accent">
              {(summary?.paths || 0).toLocaleString()}
            </div>
            <div className="text-sm text-accent flex items-center justify-center gap-1 mt-1">
              <Plus className="h-4 w-4" />
              Paths imported
            </div>
          </div>
        </div>

        {/* Import Health */}
        <div className="grid grid-cols-1 gap-4 mb-6 sm:grid-cols-2">
          <div className="bg-warn-soft rounded-lg p-4 text-center border border-warn">
            <div className="text-3xl font-bold text-warn">
              {(summary?.warnings || 0).toLocaleString()}
            </div>
            <div className="text-sm text-warn flex items-center justify-center gap-1 mt-1">
              <AlertTriangle className="h-4 w-4" />
              Warning
            </div>
          </div>
          <div className="bg-danger-soft rounded-lg p-4 text-center border border-danger">
            <div className="text-3xl font-bold text-danger">
              {(summary?.failed || 0).toLocaleString()}
            </div>
            <div className="text-sm text-danger flex items-center justify-center gap-1 mt-1">
              <XCircle className="h-4 w-4" />
              Failed
            </div>
          </div>
        </div>

        {/* Verification Status */}
        {summary?.verification && (
          <div className={`rounded-lg p-4 mb-6 border ${
            summary.verification.passed 
              ? 'bg-ok-soft border-ok'
              : 'bg-danger-soft border-danger'
          }`}>
            <div className="flex items-center gap-3 mb-2">
              {summary.verification.passed ? (
                <ShieldCheck className="h-6 w-6 text-ok" />
              ) : (
                <ShieldX className="h-6 w-6 text-danger" />
              )}
              <div className={`font-semibold ${
                summary.verification.passed 
                  ? 'text-ok-fg'
                  : 'text-danger'
              }`}>
                {summary.verification.passed ? 'Import Verification Passed' : 'Import Verification Failed'}
              </div>
            </div>
            <div className={`text-sm ${
              summary.verification.passed 
                ? 'text-ok'
                : 'text-danger'
            }`}>
              {summary.verification.passed ? (
                <span>
                  Successfully verified {summary.verification.classesVerified} classes and{' '}
                  {summary.verification.propertiesVerified} properties match the imported schema.
                </span>
              ) : (
                <div className="space-y-2">
                  <span>
                    Found {summary.verification.mismatches.length} mismatches during verification.
                  </span>
                  {summary.verification.mismatches.slice(0, 5).map((mismatch, idx) => (
                    <div key={idx} className="ps-4 border-s-2 border-danger text-xs">
                      <div className="font-medium">{mismatch.className}{mismatch.propertyName ? `.${mismatch.propertyName}` : ''}</div>
                      <div className="text-danger">{mismatch.message}</div>
                    </div>
                  ))}
                  {summary.verification.mismatches.length > 5 && (
                    <div className="text-xs italic">
                      ...and {summary.verification.mismatches.length - 5} more
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        )}

        {/* Metadata — the mockup's `.kv-mini`: label in quiet ink, value in mono. */}
        <dl className="imp-kv">
          <dt>Total time</dt>
          <dd>{formatDuration(summary?.totalTime)}</dd>
          {summary?.sourceName && (
            <>
              <dt>Source</dt>
              <dd>{summary.sourceName}</dd>
            </>
          )}
          {(summary?.projectName || summary?.versionId) && (
            <>
              <dt>Target</dt>
              <dd>
                {summary.projectName || 'Project'} / {summary.versionId || 'Version'}
              </dd>
            </>
          )}
          {summary?.versionLabelAdjusted && (
            // #590: the requested version existed, so the import was added as a sub-version.
            <>
              <dt>Version</dt>
              <dd data-testid="import-complete-version-adjusted">
                {summary.versionLabelAdjusted.used} ({summary.versionLabelAdjusted.requested} was taken)
              </dd>
            </>
          )}
          {summary?.importMerge && (
            // #591 / #592: the import was merged into the latest version's content.
            <>
              <dt>Merge</dt>
              <dd data-testid="import-complete-merge">{describeImportMerge(summary.importMerge)}</dd>
            </>
          )}
        </dl>
      </div>

      {/* Failure details — the same errors/warnings carried in the downloadable report */}
      {report && (report.errorsAndWarnings.length > 0 || report.failedClasses.length > 0) && (
        <div className="bg-surface rounded-xl border border-danger p-6">
          <div className="flex items-center gap-2 mb-4">
            <XCircle className="h-5 w-5 text-danger" />
            <h3 className="text-lg font-semibold text-fg">Failure details</h3>
          </div>

          {report.failedClasses.length > 0 && (
            <div className="mb-4">
              <h4 className="text-sm font-medium text-fg mb-2">
                Failed classes ({report.failedClasses.length})
              </h4>
              <div className="flex flex-wrap gap-2">
                {report.failedClasses.map((c, idx) => (
                  <Badge key={idx} variant="error" className="flex items-center gap-1">
                    <XCircle className="h-3 w-3" />
                    {c.name}
                  </Badge>
                ))}
              </div>
            </div>
          )}

          {report.errorsAndWarnings.length > 0 && (
            <div>
              <h4 className="text-sm font-medium text-fg mb-2">
                Errors &amp; warnings ({report.errorsAndWarnings.length})
              </h4>
              <div className="space-y-2">
                {[...report.errorsAndWarnings]
                  .sort((a, b) => (a.level === b.level ? 0 : a.level === 'error' ? -1 : 1))
                  .map((entry, idx) => {
                    const isError = entry.level === 'error';
                    return (
                      <div
                        key={idx}
                        className={`rounded-lg border p-3 ${
                          isError
                            ? 'border-danger bg-danger-soft'
                            : 'border-warn bg-warn-soft'
                        }`}
                      >
                        <div className="flex items-start gap-2">
                          {isError ? (
                            <XCircle className="h-4 w-4 mt-0.5 shrink-0 text-danger" />
                          ) : (
                            <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0 text-warn" />
                          )}
                          <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge variant={isError ? 'error' : 'warning'} className="text-2xs uppercase">
                                {entry.level}
                              </Badge>
                              <span className="font-mono text-xs text-fg-muted">{entry.code}</span>
                            </div>
                            <p
                              className={`mt-1 text-sm break-words ${
                                isError
                                  ? 'text-danger'
                                  : 'text-warn-fg'
                              }`}
                            >
                              {entry.message}
                            </p>
                            {entry.context != null && (
                              <pre className="mt-2 max-h-40 overflow-auto rounded bg-inset p-2 text-2xs text-fg">
                                {typeof entry.context === 'string'
                                  ? entry.context
                                  : JSON.stringify(entry.context, null, 2)}
                              </pre>
                            )}
                          </div>
                        </div>
                      </div>
                    );
                  })}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Quality lint report (GOV-2.4) — server findings with rule metadata after a successful import. */}
      {isSuccess && !isDryRun && summary?.projectId && summary?.versionId && !isRolledBack && (
        <SchemaVersionScoringPanel
          projectId={summary.projectId}
          versionId={summary.versionId}
          versionLabel={summary.versionId}
          active
          preferenceView="import-report"
        />
      )}

      {/* Imported Schemas */}
      {summary?.schemas && summary.schemas.length > 0 && (
        <div className="bg-surface rounded-xl border border-border p-6">
          <h3 className="text-lg font-semibold text-fg mb-4">Imported Schemas</h3>
          <div className="flex flex-wrap gap-2">
            {summary.schemas.map((schema, index) => (
              <Badge
                key={index}
                variant={
                  schema.status === 'success' ? 'success' :
                  schema.status === 'warning' ? 'warning' :
                  'error'
                }
                className="flex items-center gap-1"
              >
                {schema.status === 'success' ? (
                  <CheckCircle2 className="h-3 w-3" />
                ) : schema.status === 'warning' ? (
                  <AlertTriangle className="h-3 w-3" />
                ) : (
                  <XCircle className="h-3 w-3" />
                )}
                {schema.name}
              </Badge>
            ))}
          </div>
        </div>
      )}

      {/* Rollback error */}
      {rollbackError && !confirmingUndo && (
        <div className="rounded-xl border border-danger bg-danger-soft p-4 flex items-center gap-3">
          <XCircle className="h-5 w-5 text-danger shrink-0" />
          <p className="text-sm text-danger">{rollbackError}</p>
        </div>
      )}

      {/* Next Actions */}
      <div className="bg-surface rounded-xl border border-border p-6">
        <h3 className="text-lg font-semibold text-fg mb-4">Next Actions</h3>
        <div className="text-center py-8 text-fg-muted">
          {isDryRun && (
            <p className="text-sm text-accent mb-4">
              This was a preview only. No project was created, so there is nothing to open and Undo is not available.
            </p>
          )}
          <div className="flex flex-wrap justify-center gap-4 mb-4">
            {canOpenProject && (
              <>
                <Button
                  variant="primary"
                  className="flex items-center gap-2"
                  onClick={handleSeeWhatToFix}
                >
                  <ListChecks className="h-4 w-4" />
                  See what to fix
                </Button>
                <Button
                  variant="outline"
                  className="flex items-center gap-2"
                  onClick={handleOpenProject}
                >
                  <FolderOpen className="h-4 w-4" />
                  Open project
                </Button>
                {designerHref && (
                  <Button
                    variant="outline"
                    className="flex items-center gap-2"
                    onClick={handleViewInDesigner}
                  >
                    <Palette className="h-4 w-4" />
                    View in Designer
                  </Button>
                )}
              </>
            )}
            {canUndo && (
              <Button
                variant="outline"
                className="flex items-center gap-2 text-warn hover:bg-warn-soft"
                onClick={() => {
                  setRollbackError(null);
                  setConfirmingUndo(true);
                }}
                disabled={isRollingBack}
                title={isRollingBack ? 'Undoing the import…' : undefined}
              >
                <Undo2 className={`h-4 w-4 ${isRollingBack ? 'animate-pulse' : ''}`} />
                {isRollingBack ? 'Rolling back...' : undoCopy.buttonLabel}
              </Button>
            )}
            {hasFindingsToReport && (
              <Button
                variant="outline"
                className="flex items-center gap-2"
                onClick={handleDownloadErrorReport}
              >
                <Download className="h-4 w-4" />
                Download error report
              </Button>
            )}
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={confirmingUndo}
        variant="danger"
        title={undoCopy.title}
        message={undoCopy.message}
        consequence={undoCopy.consequence}
        confirmLabel={undoCopy.confirmLabel}
        busy={isRollingBack}
        error={confirmingUndo ? rollbackError : null}
        onConfirm={handleRollbackCompleted}
        onCancel={() => setConfirmingUndo(false)}
      />
    </div>
  );
}

