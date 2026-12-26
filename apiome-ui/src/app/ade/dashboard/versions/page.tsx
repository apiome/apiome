'use client';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAuthSession } from '@lib/auth/session-client';
import { controlState, useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import { useEffect, useState, useRef, useMemo, useCallback } from 'react';
import {
  Check,
  GitBranch,
  GitBranchPlus,
  Loader2,
  Package,
  Tag as TagIcon,
  Undo2,
  GitMerge,
  GitFork,
  GitGraph,
  LayoutGrid,
  ScrollText,
  ListOrdered,
  GitCompareArrows,
  FileText,
  ArrowUpDown,
  FlaskConical,
  History,
  ShieldCheck,
  Upload,
  MessagesSquare,
  GitPullRequestArrow,
  Network,
  Layers,
  Link2,
  Workflow,
} from 'lucide-react';
import { PanelErrorBoundary } from '@/app/components/errors/PanelErrorBoundary';
import { DependenciesPanel } from '@/app/components/ade/graph/DependenciesPanel';
import ArazzoWorkflowsPanel from '@/app/components/ade/workflows/ArazzoWorkflowsPanel';
import { useArazzoWorkflowCount } from '@/app/components/ade/workflows/useArazzoWorkflowCount';
import { CatalogFactsPanel } from '@/app/components/ade/catalogFacts/CatalogFactsPanel';
import dynamic from 'next/dynamic';
import * as DropdownMenu from '@radix-ui/react-dropdown-menu';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from '../../../components/ui/Dialog';
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '../../../components/ui/AlertDialog';
import { Button } from '../../../components/ui/Button';
import { Input } from '../../../components/ui/Input';
import { Label } from '../../../components/ui/Label';
import { Alert } from '../../../components/ui/Alert';
import { ColdRenderNote } from '../../../components/ui/ColdRenderNote';
import { LoadingState } from '../../../components/ui/LoadingState';
import { ErrorBanner, ErrorState } from '../../../components/ui/ErrorState';
import { EmptyState, GatedState } from '../../../components/ui/EmptyState';
import { Textarea } from '../../../components/ui/Textarea';
import { Badge } from '../../../components/ui/Badge';
import { Card } from '../../../components/ui/Card';
import {
  DataTableClearFilters,
  DataTableFilterChip,
  DataTableFoot,
  DataTablePager,
  dataTablePage,
  DataTableToolbar,
  DataTableToolbarSpacer,
  type DataTableSortState,
} from '../../../components/ui/DataTable';
import { activeTableFilterCount } from '../../../components/ui/dataTableUrlState';
import { useDataTableUrlState } from '../../../components/ui/useDataTableUrlState';
import { FormatPill } from '../../../components/ui/catalog/FormatPill';
import { gradeBand } from '../../../components/ui/statusVocabulary';
import { TAB_COUNT_CLASS, TAB_LIST_CLASS, tabListClass, tabTriggerClass } from '../../../components/ui/tabStyles';
import { ProjectDiscussionPanel } from '../../../components/ade/discussion/ProjectDiscussionPanel';
import { MergeRequestsPanel } from '../../../components/ade/merge-requests/MergeRequestsPanel';
import { PresenceAvatars } from '../../../components/ade/presence/PresenceAvatars';
import { usePresence } from '../../../components/ade/presence/usePresence';
import { VersionBindingPanel } from '../../../components/ade/bindings';
import { RepositorySourcesPanel } from '../../../components/ade/versions/RepositorySourcesPanel';
import { isUuid } from '@lib/comment-discussion';
import { useLatestRequest } from '../../../hooks/useLatestRequest';
import { useProjectUnresolvedTotal } from '../../../components/ade/discussion/useProjectUnresolvedTotal';
import { getStudioWorkspaceRoute } from '@lib/external-links';
import PageHeader from '../../../components/shell/PageHeader';
import { BreadcrumbSwitcher } from '../../../components/shell/BreadcrumbSwitcher';
import { useShortcuts } from '@/app/hooks/useShortcuts';
import type { ShortcutBinding } from '@lib/shortcuts';
import { isFeatureReleased } from '@lib/feature-release';
import { Page, PageBody } from '../../../components/shell/pageChrome';
import { cn } from '@lib/utils';
import { useOverflowEdges } from '@/app/components/ui/useOverflowEdges';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '../../../components/ui/Select';
import { Segmented, SegmentedItem } from '../../../components/ui/Segmented';
import { Checkbox } from '../../../components/ui/Checkbox';
import { CompareRevisionCard } from '../../../components/ade/version-dialogs/CompareRevisionCard';
import {
  VERSION_CHANGE_LABEL,
  VERSION_CHANGE_SIGIL,
  VERSION_CHANGE_TONE,
  VERSION_DIALOG_COPY,
  VERSION_DIFF_LEGEND,
  buildVersionDiffRows,
  type VersionChangeClass,
} from '../../../components/ade/version-dialogs/versionDialogsModel';
import {
  DEFAULT_VERSIONS_SORT,
  EditVersionDialog,
  GITLIKE_FLAG_TITLE,
  GitlikeFlag,
  NewVersionDialog,
  ProjectFactsCard,
  PublishVersionDialog,
  appendToChangelog,
  buildVersionEditMetadata,
  defaultCopySource,
  filterVersionsByLifecycle,
  SUNSET_TIMELINE_ROUTE,
  SpecViewerDialog,
  SunsetScheduleDialog,
  VERSION_FACETS,
  VERSION_FACET_LABELS,
  VERSION_LIFECYCLES,
  VERSION_LIFECYCLE_LABEL,
  VERSION_SORT_OPTIONS,
  VersionDialogHead,
  VersionGitlikePanels,
  VersionsStatusStrip,
  VersionsTable,
  VersionsAuthorFilter,
  VersionsDateFilter,
  VersionsSearchField,
  VERSIONS_PROJECT_SCOPED_FILTERS,
  VERSIONS_TABLE_FILTERS,
  stateFromVersionFacet,
  versionFacetFromState,
  compatibilityBanner,
  deleteVersionConfirm,
  deprecationBanner,
  formatVersionDate,
  freezeSchemaConfirm,
  gitlikeAffordance,
  headRevisionBadge,
  lastPublishedVersion,
  matchesVersionFacet,
  newestPublishedSummary,
  nextVersionsSort,
  sortVersions,
  storedQualityBadge,
  unpublishVersionConfirm,
  versionCopySummary,
  versionFacetCounts,
  versionsFootLabel,
  VERSIONS_PAGE_SIZE,
  versionsHeadLine,
  versionsSortFromMenu,
  versionsSortLabel,
  whatsNewBanner,
  type Project,
  type Version,
  type VersionBranchRow,
  type VersionFacet,
  type VersionRowMenuAction,
  type VersionTagRow,
} from '../../../components/ade/versions';
import VersionsTimeline from '../../../components/ade/versions/VersionsTimeline';
import {
  ALL_PROJECTS_ICON,
  ALL_PROJECTS_ROUTE,
  COPY_PROJECT_LINK_SHORTCUT,
  NEEDS_PROJECT,
  VERSIONS_OVERFLOW_HEADING,
  projectVersionsLink,
  versionsOverflowItems,
  versionsSwitcherItems,
} from '../../../components/ade/versions/versionsHeader';
import type { VersionChangelogSummary } from '@lib/version-changelog';
import { useDialog } from '../../../components/providers/DialogProvider';
import {
  deleteVersion,
  getClassesForVersion,
  getPropertiesForClassesBatch,
  getTenantsAdministratedByUser
} from '../../../../../lib/db/helper-actions';
import {
  loadRevisionDocument,
  sameRevisionDocument,
  type RevisionDocument,
} from '@/app/utils/revision-document';
import { WindowedDiffRows } from '@/app/components/ade/versions/WindowedDiffRows';
import YAML from 'yaml';
import { diffLines, Change } from 'diff';
import {
  compareSchemas,
  buildClassLevelDiff,
  formatClassDiffStatLines,
  formatPropertyDiffLine,
  getClassChangeDiffs,
  type DiffSummary,
  type ClassDiffRow,
  getPathLabel,
} from '../../../../../lib/schema-diff';
import { compareLayouts, type LayoutDiffSummary, type LayoutState } from '../../../../../lib/layout-diff';
import { loadLayoutStateForVersionCompare } from '../../../../../lib/version-canvas-layout';
import {
  COMMIT_EXTERNAL_REF_MAX_CHARS,
  extractBreakingHintsFromChangelog,
  validateVersionNotesClient,
  VERSION_NOTES_LIMITS,
} from '../../../../../lib/version-notes';
import { generateBreakingChangesMarkdownFromSummary } from '../../../../../lib/breaking-changes-doc';
import { generateMigrationGuideMarkdownFromSummary } from '../../../../../lib/migration-guide-doc';
import { downloadMigrationGuidePdf } from '../../../utils/export-migration-guide-pdf';
import { sanitizeFilenameSegment } from '../../../utils/filename-utils';
import RelationshipGraphDialog from './RelationshipGraphDialog';
import ClassHeatmapDialog from './ClassHeatmapDialog';
import type { HeatmapClass } from '@/app/utils/class-heatmap';
import VersionHistoryGraphPanel from './VersionHistoryGraphPanel';
import ProjectConversionPanel from './ProjectConversionPanel';
import ImportDialog from '../../../components/ade/dashboard/ImportDialog';
import { findNewlyImportedProject } from './imported-project';
import { useConversionHistory } from '../../../components/ade/dashboard/catalog/useConversionHistory';
import { DEFAULT_HISTORY_WINDOW } from './version-history-dag';
import { toast } from '../../../components/ui/toast';
import { localDatetimeLocalToUtcIso, utcIsoToDatetimeLocalValue } from '../../../utils/revision-deprecation';
import { usePushConflictBanner } from '@/app/providers/PushConflictBannerProvider';
import { parseStaleHeadFromVersionsPostJson } from '@/app/utils/push-conflict';
import { formatVersionWithPrefix } from '@/app/utils/version-display';
import { isProjectPublishable } from '@/app/utils/catalog-publishable';
import { suggestBranchNameFromRevision } from '../../../../../lib/version-branch-utils';
import { projectHeadRevisionId } from '../../../utils/project-head-revision';
import { projectLatestRevisionId } from '../../../utils/versions-dashboard-sort';
import { normalizeMergeConflictRows } from '../../../../../lib/version-merge';
import { VersionMergeConflictList } from '../../../components/ade/dashboard/VersionMergeConflictList';
import { CompatibilityReportPanel } from '../../../components/ade/dashboard/CompatibilityReportPanel';
import { ExternalCompatEvidencePanel } from '../../../components/ade/dashboard/ExternalCompatEvidencePanel';
import { VersionChangeReportPanel } from './VersionChangeReportPanel';
import { VersionChangesPanel } from './VersionChangesPanel';
import { VersionOverlaysPanel } from '@/app/components/ade/versionOverlays/VersionOverlaysPanel';
import { ProjectReferencesPanel } from '@/app/components/ade/projectReferences/ProjectReferencesPanel';
import { SchemaTestBench } from '@/app/components/ade/dashboard/test-bench/SchemaTestBench';
import { SuiteRegressionBadge } from '@/app/components/ade/dashboard/SuiteRegressionBadge';
import {
  breakingStableIds,
  changelogMatchesComparedPair,
  countsSummary,
  severityBadgeVariant,
  severityLabel,
  stableIdForPointer,
  type VersionChangelog,
} from '@lib/version-changelog';
import ExportDialog, { type ExportedArtifactSummary } from '../../../components/ade/dashboard/export/ExportDialog';
import { OpenapiUpgradeDialog } from '../../../components/ade/openapi-upgrade/OpenapiUpgradeDialog';
import { recordRecentExport } from '../../../components/ade/dashboard/export/recentExports';
import { ProjectRelatedArtifactsSection } from '../../../components/ade/dashboard/ProjectRelatedArtifactsSection';
import { FEATURE_GITLIKE } from '@lib/feature-flags';
import { isApiRouteDisabled } from '@lib/gitlike-route-guard';
import type { VersionMockChange } from '../../../components/ade/dashboard/VersionMockCell';
import {
  guardrailBlocksPublish,
  type BreakingPublishGuardrail,
} from '@/app/utils/breaking-publish-guardrail';
import {
  contractTestsGateBlocksPublish,
  type ContractTestsPublishGate,
} from '@/app/utils/contract-tests-publish-gate';
import type { VersionLintReport } from '@/app/utils/version-lint-report';
import type { VerificationPolicyDecision } from '../style-guides/verification-policy-api';
import { useMockUsage } from '@/app/hooks/useMockUsage';
import { useOpenReviews } from '@/app/hooks/useOpenReviews';
import { useProjectContracts } from '@/app/components/ade/contracts/useProjectContracts';
import { useRecordProjectView } from '@/app/hooks/useRecordProjectView';
import { useProjectTimeTracker } from '@/app/hooks/useProjectTimeTracker';
import { lookupReview } from '@lib/review-status';
import { scrollBehavior } from '@lib/motion';

/** The two ways the revisions are drawn (facelift "timeline"). */
type VersionsView = 'timeline' | 'table';
/** Where the device remembers the chosen view. */
const VERSIONS_VIEW_KEY = 'hive.versions.view';
/** The stored view, or the timeline — the design's default. */
function readVersionsView(): VersionsView {
  try {
    return window.localStorage.getItem(VERSIONS_VIEW_KEY) === 'table' ? 'table' : 'timeline';
  } catch {
    return 'timeline';
  }
}

/** Where the breadcrumb's first crumb goes. */
const HOME_ROUTE = '/ade/dashboard';

/** Where the breadcrumb's Projects crumb and the no-projects state go. */
const PROJECTS_ROUTE = '/ade/dashboard/projects';

/**
 * How this build treats `FEATURE_GITLIKE` affordances (HIVE-6.2, #5313) — decided once, from
 * the build constant and `NODE_ENV`; see `gitlikeAffordance` for the four rows.
 */
const GITLIKE = gitlikeAffordance();

/**
 * Whether the environment allows the change-report UI at all. The flag half of the gate is
 * `FEATURE_GITLIKE`; when only the flag hides it, the tab is drawn inert with its marker.
 */
const CHANGE_REPORT_ENV_ALLOWED = process.env.NEXT_PUBLIC_CHANGE_REPORT_UI !== '0';

/** Radix `Select` cannot use the empty string as a value; these stand in for "no filter". */
const ALL_LIFECYCLES = '__all__';
const ALL_REVISIONS = '__all__';

/**
 * The JSON / YAML switch above the compare and spec panes.
 *
 * HIVE-6.3 (#5314) retired its hand-rolled `ToggleGroup` skin — an inset `bg-gray-100` well
 * with a white thumb and an indigo label — for the `Segmented` primitive, which is the same
 * control drawn from tokens and already carries the radiogroup semantics and the arrow-key
 * behaviour this had to imitate.
 */
function SpecJsonYamlToggle({
  value,
  onChange,
}: {
  value: 'json' | 'yaml';
  onChange: (format: 'json' | 'yaml') => void;
}) {
  return (
    <Segmented
      value={value}
      onValueChange={(next) => onChange(next as 'json' | 'yaml')}
      size="sm"
      aria-label="Spec format"
    >
      <SegmentedItem value="json">JSON</SegmentedItem>
      <SegmentedItem value="yaml">YAML</SegmentedItem>
    </Segmented>
  );
}

/**
 * The Compare dialog's Canvas tab is switched off: its layout read is not reliable yet, so the
 * tab is not offered. Flip this back on once the canvas compare works; the tab's code is kept.
 */
const COMPARE_CANVAS_ENABLED = false;

/**
 * The line diff the Diff tab draws for two rendered documents.
 *
 * When the two documents are known to be the same (equal digests, COA-5.13) no diff is computed:
 * the whole text is one unchanged part.
 *
 * @param spec1 The base document, as JSON text.
 * @param spec2 The compare-to document, as JSON text.
 * @param format Show the documents as JSON or YAML.
 * @param identical Both documents have the same digest.
 * @returns The diff parts, in order.
 */
function diffCompareTexts(spec1: string, spec2: string, format: 'json' | 'yaml', identical: boolean): Change[] {
  const content1 = format === 'json' ? spec1 : YAML.stringify(JSON.parse(spec1));
  if (identical) return [{ value: content1, count: content1.split('\n').length, added: false, removed: false }];
  const content2 = format === 'json' ? spec2 : YAML.stringify(JSON.parse(spec2));
  return diffLines(content1, content2);
}

/** The compare view's Original mode (COA-5.7): loaded when the Diff tab is first switched to it. */
const OriginalsDiffPanel = dynamic(() => import('@/app/components/ade/versions/OriginalsDiffPanel'), {
  ssr: false,
  loading: () => (
    <LoadingState className="vdlg-origdiff__state" spinnerSize="md" message="Loading the originals diff…" />
  ),
});

const VersionCanvasCompare = dynamic(() => import('./VersionCanvasCompare'), {
  ssr: false,
  loading: () => (
    <LoadingState
      className="min-h-[min(380px,45vh)] w-full"
      minHeightClassName="min-h-[min(380px,45vh)]"
      spinnerSize="md"
      message="Loading canvas compare…"
    />
  ),
});

/** Client-side history timeline filters (#2579) — matches REST list `q` / creator / date range semantics. */
function revisionMatchesHistoryFilters(
  v: Version,
  q: string,
  authorCreatorId: string,
  dateFrom: string,
  dateTo: string,
): boolean {
  const needle = q.trim().toLowerCase();
  if (needle) {
    const hay = [v.shortMessage, v.changelog, v.author, v.message]
      .filter((x): x is string => typeof x === 'string' && x.length > 0)
      .join('\n')
      .toLowerCase();
    if (!hay.includes(needle)) return false;
  }
  if (authorCreatorId && v.creator_id !== authorCreatorId) return false;
  if (dateFrom || dateTo) {
    const t = new Date(v.created_at).getTime();
    if (dateFrom) {
      const parts = dateFrom.split('-').map((x) => parseInt(x, 10));
      if (parts.length === 3 && parts.every((n) => !Number.isNaN(n))) {
        const [y, m, d] = parts;
        const start = new Date(y, m - 1, d, 0, 0, 0, 0).getTime();
        if (t < start) return false;
      }
    }
    if (dateTo) {
      const parts = dateTo.split('-').map((x) => parseInt(x, 10));
      if (parts.length === 3 && parts.every((n) => !Number.isNaN(n))) {
        const [y, m, d] = parts;
        const end = new Date(y, m - 1, d, 23, 59, 59, 999).getTime();
        if (t > end) return false;
      }
    }
  }
  return true;
}

/** Rollback confirm dialog (#2581): revision row time in UTC for display. */
function formatRevisionTimestampUtc(iso: string | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toISOString().replace('T', ' ').replace(/\.\d{3}Z$/, ' UTC');
}

const Versions = () => {
  const router = useRouter();
  const searchParams = useSearchParams();
  // The main tab strip scrolls rather than wraps (#6263); this fades the edge that hides tabs (#7128).
  const headerTabsOverflowRef = useOverflowEdges<HTMLDivElement>();
  const { data: session } = useAuthSession();
  const { conflict, setPushConflictFrom409, clearPushConflict } = usePushConflictBanner();
  const [versionsPullBannerLoading, setVersionsPullBannerLoading] = useState(false);
  const { confirm: confirmDialog, alert: alertDialog } = useDialog();
  const [projects, setProjects] = useState<Project[]>([]);
  const [selectedProjectId, setSelectedProjectId] = useState<string>('');
  const [versions, setVersions] = useState<Version[]>([]);
  const [showCreateDialog, setShowCreateDialog] = useState(false);
  const [showEditDialog, setShowEditDialog] = useState(false);
  /** Spec importer opened from this screen's header (#5260) — same dialog the Projects screen uses. */
  const [showImportDialog, setShowImportDialog] = useState(false);
  const [showSunsetScheduleDialog, setShowSunsetScheduleDialog] = useState(false);
  const [showPublishDialog, setShowPublishDialog] = useState(false);
  const [publishVersionId, setPublishVersionId] = useState<string | null>(null);
  const [publishVisibility, setPublishVisibility] = useState<'private' | 'public'>('private');
  const [publishShortMessage, setPublishShortMessage] = useState('');
  const [publishChangelog, setPublishChangelog] = useState('');
  /** Force publish: bypass publish prechecks (missing descriptions, OpenAPI build, compatibility, style-guide errors). */
  const [publishForce, setPublishForce] = useState(false);
  /** Required when force publish is checked (GOV-2.5). */
  const [publishForceReason, setPublishForceReason] = useState('');
  const [publishLintReport, setPublishLintReport] = useState<VersionLintReport | null>(null);
  const [publishVerificationDecision, setPublishVerificationDecision] =
    useState<VerificationPolicyDecision | null>(null);
  /** Breaking-publish guardrail assessment for this revision (CTG-3.4). */
  const [publishBreakingGuardrail, setPublishBreakingGuardrail] =
    useState<BreakingPublishGuardrail | null>(null);
  /** The Contracts gate's answer for this revision (SCT-7.1). */
  const [publishContractTestsGate, setPublishContractTestsGate] = useState<ContractTestsPublishGate | null>(null);
  /** Publication change report baseline (CR): mirrors REST publish-preview / publish bodies. */
  const [publishChangeReportBaselineMode, setPublishChangeReportBaselineMode] = useState<
    'auto' | 'initial' | 'manual'
  >('auto');
  const [publishManualBaselineRevisionId, setPublishManualBaselineRevisionId] = useState('');
  const [publishPreviewLoading, setPublishPreviewLoading] = useState(false);
  const [publishPreviewError, setPublishPreviewError] = useState<string | null>(null);
  const [publishPreview, setPublishPreview] = useState<{
    headerSnapshot: string;
    renderedBody: string;
    footnoteSnapshot: string;
    initialPublication?: boolean;
    fromVersionLabel?: string;
    toVersionLabel?: string;
  } | null>(null);
  const [selectedVersion, setSelectedVersion] = useState<Version | null>(null);
  /** Timeline vs publication change report (CR-05, #2703; gated by `NEXT_PUBLIC_CHANGE_REPORT_UI`) vs stored changelog (CTG-3.2, #4476) vs the Schema Test Bench (IXH-5.3, #5115) vs the project Discussion panel (COL-1.3, #4515) vs the repository binding (GNC-2.1, #4737). */
  const [versionsMainTab, setVersionsMainTab] = useState<
    | 'timeline'
    | 'change-report'
    | 'changes'
    | 'test-bench'
    | 'conversion'
    | 'discussion'
    | 'merge-requests'
    | 'repository'
    | 'sources'
    | 'dependencies'
    | 'overlays'
    | 'references'
    | 'workflows'
  >('timeline');
  /** The thread a COL-3.2 notification deep link asked the Discussion tab to pick out (#4522). */
  const [focusThreadId, setFocusThreadId] = useState<string | null>(null);
  /* Change reports are part of the git-like publication flow, so the UI gate
     is the union of the env opt-out and the master git-like feature flag.
     When git-like is off, all change-report panels, tabs, and publish-preview
     fetches collapse into no-ops. */
  const changeReportUiEnabled =
    FEATURE_GITLIKE && process.env.NEXT_PUBLIC_CHANGE_REPORT_UI !== '0';
  const [versionId, setVersionId] = useState('');
  const [autoGenerate, setAutoGenerate] = useState(true);
  const [bumpStrategy, setBumpStrategy] = useState<'patch' | 'minor'>('patch');
  const [nextAutoVersion, setNextAutoVersion] = useState<string>('');
  const [description, setDescription] = useState('');
  const [changeLog, setChangeLog] = useState('');
  /** Optional ticket / issue id (Jira, Linear, …) stored as external_ref on create (#2564). */
  const [commitExternalRef, setCommitExternalRef] = useState('');
  const [enabled, setEnabled] = useState(true);
  const [sourceVersionId, setSourceVersionId] = useState<string>('');
  // New version → Copy paths (#771): on by default; only sent with a copy source.
  const [copyPaths, setCopyPaths] = useState(true);
  /** When multiple named branches exist, select by branch id before resolving tip (#505). */
  const [copySourceBranchKey, setCopySourceBranchKey] = useState<string>('blank');
  /** True once the user picks a copy source, so the late-loading branches never override it. */
  const copySourceTouchedRef = useRef(false);
  const [branchListLoading, setBranchListLoading] = useState(false);
  const [branchListError, setBranchListError] = useState<string | null>(null);
  const [branchPermissionDenied, setBranchPermissionDenied] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [errorMessage, setErrorMessage] = useState('');

  // Dropdown state

  const [showOpenApiDialog, setShowOpenApiDialog] = useState(false);
  const [openApiSpec, setOpenApiSpec] = useState<string>('');
  /** The revision the ExportDialog is open for — export is version-scoped (MFX-6.5, #3859). */
  const [exportVersion, setExportVersion] = useState<Version | null>(null);
  /** COA-2.6: the revision whose OpenAPI version the upgrade dialog is planning. */
  const [upgradeVersion, setUpgradeVersion] = useState<Version | null>(null);
  /** Bumped after an export is recorded so the recent-exports list re-reads storage. */
  const [recentExportsRefresh, setRecentExportsRefresh] = useState(0);
  const [openApiFormat, setOpenApiFormat] = useState<'json' | 'yaml'>('json');
  const [viewingVersion, setViewingVersion] = useState<Version | null>(null);
  const [isLoadingSpec, setIsLoadingSpec] = useState(false);

  const [showCompareDialog, setShowCompareDialog] = useState(false);
  const [compareVersion1Id, setCompareVersion1Id] = useState<string>('');
  const [compareVersion2Id, setCompareVersion2Id] = useState<string>('');
  const [compareSpec1, setCompareSpec1] = useState<string>('');
  const [compareSpec2, setCompareSpec2] = useState<string>('');
  const [compareFormat, setCompareFormat] = useState<'json' | 'yaml'>('json');
  const [isLoadingComparison, setIsLoadingComparison] = useState(false);
  const [diffResult, setDiffResult] = useState<Change[]>([]);
  const [schemaDiffSummary, setSchemaDiffSummary] = useState<DiffSummary | null>(null);
  const [classDiffRows, setClassDiffRows] = useState<ClassDiffRow[] | null>(null);
  const [classDiffSearch, setClassDiffSearch] = useState('');
  const [classDiffShowUnchanged, setClassDiffShowUnchanged] = useState(true);
  const [expandedClassDiffId, setExpandedClassDiffId] = useState<string | null>(null);
  /** When true, show all property drill lines for that class (performance for large schemas / #741). */
  const [propDrillShowAllByClass, setPropDrillShowAllByClass] = useState<Record<string, boolean>>({});
  const [classListScrollTop, setClassListScrollTop] = useState(0);
  /** The class list's drawn height; the list now fills the tab, so virtualisation measures it. */
  const [classListViewportPx, setClassListViewportPx] = useState(0);
  const classListScrollRef = useRef<HTMLDivElement | null>(null);
  const [diffViewMode, setDiffViewMode] = useState<'overlay' | 'side-by-side'>('overlay');
  /** Diff View folds unchanged lines by default: a spec can run to hundreds of thousands of lines. */
  const [diffChangesOnly, setDiffChangesOnly] = useState(true);
  /** The Diff View's rows, rebuilt only when the diff, the fold or the layout changes. */
  const diffRows = useMemo(
    () =>
      diffViewMode === 'overlay'
        ? { unified: buildVersionDiffRows(diffResult, 'unified', diffChangesOnly), left: [], right: [] }
        : {
            unified: [],
            left: buildVersionDiffRows(diffResult, 'left', diffChangesOnly),
            right: buildVersionDiffRows(diffResult, 'right', diffChangesOnly),
          },
    [diffResult, diffChangesOnly, diffViewMode],
  );
  const [diffFilter, setDiffFilter] = useState<{
    showAdded: boolean;
    showRemoved: boolean;
    showModified: boolean;
  }>({ showAdded: true, showRemoved: true, showModified: true });
  const [activeCompareTab, setActiveCompareTab] = useState<
    'diff' | 'summary' | 'breaking' | 'migration' | 'canvas'
  >('diff');
  /**
   * What the Diff tab compares (COA-5.13): the documents apiome-rest renders from the two
   * revisions, or the two files they were imported from (COA-5.7).
   */
  const [compareSource, setCompareSource] = useState<'rendered' | 'original'>('rendered');
  /** True when both revisions have the same rendered document (equal digests): no diff is computed. */
  const [compareIdentical, setCompareIdentical] = useState(false);
  /** Stored publish-time classification for the compared pair (CTG-3.2, #4476); null when the pair has none. */
  const [compareStoredChangelog, setCompareStoredChangelog] = useState<VersionChangelog | null>(null);
  /** Pending deep-link target inside the compare dialog (a `ctg.changelog.v1` JSON Pointer). */
  const [compareFocusPointer, setCompareFocusPointer] = useState<string | null>(null);
  const [canvasCompareLeft, setCanvasCompareLeft] = useState<LayoutState | null>(null);
  const [canvasCompareRight, setCanvasCompareRight] = useState<LayoutState | null>(null);
  const [canvasCompareDiff, setCanvasCompareDiff] = useState<LayoutDiffSummary | null>(null);
  const [canvasCompareLoading, setCanvasCompareLoading] = useState(false);
  const [canvasCompareError, setCanvasCompareError] = useState<string | null>(null);
  /** Bumped by the Canvas tab's retry, to re-run the layout read for the same pair. */
  const [canvasCompareAttempt, setCanvasCompareAttempt] = useState(0);
  /** When this matches `baseId:compareId`, canvas snapshots for that pair are loaded (lazy). */
  const [canvasComparePairKey, setCanvasComparePairKey] = useState('');
  const [canvasCompareViewMode, setCanvasCompareViewMode] = useState<'split' | 'overlay'>('split');

  const [showRelationshipGraphDialog, setShowRelationshipGraphDialog] = useState(false);
  const [relationshipGraphVersion, setRelationshipGraphVersion] = useState<Version | null>(null);
  const [relationshipGraphClasses, setRelationshipGraphClasses] = useState<Array<{ id: string; name: string; properties?: Array<{ id: string; name: string; data: unknown }> }> | null>(null);
  const [isLoadingRelationshipGraph, setIsLoadingRelationshipGraph] = useState(false);
  /** Why the graph's classes could not be read; `null` when they were, or are still loading. */
  const [relationshipGraphError, setRelationshipGraphError] = useState<string | null>(null);
  // Class heatmap (#560) — not git-like, so it is never flag-gated.
  const [showHeatmapDialog, setShowHeatmapDialog] = useState(false);
  const [heatmapVersion, setHeatmapVersion] = useState<Version | null>(null);
  const [heatmapClasses, setHeatmapClasses] = useState<HeatmapClass[] | null>(null);
  const [isLoadingHeatmap, setIsLoadingHeatmap] = useState(false);

  const [hasClassSchemaMap, setHasClassSchemaMap] = useState<Record<string, boolean>>({});
  /**
   * The last read of {@link hasClassSchemaMap} failed, so a revision missing from the map is
   * unknown, not unfrozen: Freeze schema is refused until the read succeeds (#7859).
   */
  const [classSchemaReadFailed, setClassSchemaReadFailed] = useState(false);
  /* One sequence per loader, so a slow response for one project cannot land over the next
     project's rows (#7859). */
  const versionsRequest = useLatestRequest();
  const branchesRequest = useLatestRequest();
  const tagsRequest = useLatestRequest();
  const relationshipGraphRequest = useLatestRequest();
  const [freezingSchemaVersionId, setFreezingSchemaVersionId] = useState<string | null>(null);

  const [versionBranches, setVersionBranches] = useState<VersionBranchRow[]>([]);
  const [showBranchDialog, setShowBranchDialog] = useState(false);
  const [branchFromVersionId, setBranchFromVersionId] = useState<string>('');
  const [branchNameInput, setBranchNameInput] = useState('');
  const [branchSaving, setBranchSaving] = useState(false);
  /** Scroll target after creating a branch (panel may not exist yet for the first named branch). */
  const historyGraphSectionRef = useRef<HTMLDivElement | null>(null);

  const [showForkDialog, setShowForkDialog] = useState(false);
  const [forkFromVersionId, setForkFromVersionId] = useState('');
  const [forkTargetProjectId, setForkTargetProjectId] = useState('');
  const [forkAutoGenerate, setForkAutoGenerate] = useState(true);
  const [forkVersionId, setForkVersionId] = useState('');
  const [forkBumpStrategy, setForkBumpStrategy] = useState<'patch' | 'minor'>('patch');
  const [forkDescription, setForkDescription] = useState('');
  const [forkChangeLog, setForkChangeLog] = useState('');
  const [forkSaving, setForkSaving] = useState(false);
  const [forkPreviewNext, setForkPreviewNext] = useState<string>('');

  const [versionTags, setVersionTags] = useState<VersionTagRow[]>([]);
  const [showTagDialog, setShowTagDialog] = useState(false);
  const [tagFromVersionId, setTagFromVersionId] = useState<string>('');
  const [tagNameInput, setTagNameInput] = useState('');
  const [tagMessageInput, setTagMessageInput] = useState('');
  const [tagChannelInput, setTagChannelInput] = useState('');
  const [tagImmutable, setTagImmutable] = useState(false);
  const [tagProtected, setTagProtected] = useState(false);
  const [tagSaving, setTagSaving] = useState(false);
  /**
   * The table toolbar's filters live in the address bar (HIVE-11.4, #5600): search, author,
   * date range (#2579), lifecycle, the Drafts / Published chip and the history tag. The
   * names below are the pre-11.4 state names, now read from `VERSIONS_TABLE_FILTERS`.
   */
  const {
    view: tableView,
    setFilters: setTableFilters,
    setPage: setTablePage,
    clearFilters: clearTableFilters,
  } = useDataTableUrlState(VERSIONS_TABLE_FILTERS);
  const historyTagFilter = tableView.filters.tag;
  const historySearchQ = tableView.filters.q;
  const historyAuthorCreatorId = tableView.filters.creatorId;
  const historyDateFrom = tableView.filters.createdAfter;
  const historyDateTo = tableView.filters.createdBefore;
  const lifecycleFilter = tableView.filters.lifecycle;
  const versionFacet = versionFacetFromState(tableView.filters.state);
  const setHistoryTagFilter = useCallback((tag: string) => setTableFilters({ tag }), [setTableFilters]);
  const setLifecycleFilter = useCallback(
    (lifecycle: string) => setTableFilters({ lifecycle }),
    [setTableFilters]
  );
  const setVersionFacet = useCallback(
    (facet: VersionFacet) => setTableFilters({ state: stateFromVersionFacet(facet) }),
    [setTableFilters]
  );
  const activeTableFilters = activeTableFilterCount(tableView.filters, VERSIONS_TABLE_FILTERS);
  /** The table's sort, bridged to the timeline's own comparator by `sortVersions` (HIVE-6.2). */
  const [versionsSort, setVersionsSort] = useState<DataTableSortState>(DEFAULT_VERSIONS_SORT);
  /**
   * False until the selected project's first revisions read lands, so the table draws its
   * skeleton rather than an empty state that a moment later is not (HIVE-6.2). Only the first
   * read of a project (or a lifecycle change) resets it — a reload after a write draws the
   * rows it has while the new ones arrive.
   */
  /**
   * How the revisions are drawn (facelift "timeline", PROPOSALS_FACELIFT.md §2): the timeline —
   * a spine with a node per revision — by default, or the table. Remembered per device.
   */
  const [versionsView, setVersionsView] = useState<VersionsView>(() => readVersionsView());
  const selectVersionsView = useCallback((next: string) => {
    const view: VersionsView = next === 'table' ? 'table' : 'timeline';
    setVersionsView(view);
    try {
      window.localStorage.setItem(VERSIONS_VIEW_KEY, view);
    } catch {
      /* a device without storage simply forgets the choice */
    }
  }, []);
  const [versionsLoaded, setVersionsLoaded] = useState(false);
  // RC6-H3 (#6210): a pending or failed read is said as such — never "No projects yet" or an
  // empty table that reads as "No versions yet".
  const [projectsLoaded, setProjectsLoaded] = useState(false);
  const [specError, setSpecError] = useState<string | null>(null);
  const [heatmapError, setHeatmapError] = useState<string | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);
  const [projectsError, setProjectsError] = useState<string | null>(null);
  const [versionsError, setVersionsError] = useState<string | null>(null);
  /**
   * The project's stored change classifications (`/api/projects/{id}/changelogs`) — what the
   * compatibility banner reads (HIVE-6.2). The Changes tab reads the same list itself.
   */
  const [changelogSummaries, setChangelogSummaries] = useState<VersionChangelogSummary[] | null>(null);
  const [editLifecycle, setEditLifecycle] = useState<string>('stable');
  const [editDeprecationMessage, setEditDeprecationMessage] = useState('');
  const [editSunsetLocal, setEditSunsetLocal] = useState('');
  const [editSuccessorRevisionId, setEditSuccessorRevisionId] = useState('');
  const [editPublishedMetadataOnly, setEditPublishedMetadataOnly] = useState(false);
  const [compareBaseTagId, setCompareBaseTagId] = useState<string>('');
  const [compareToTagId, setCompareToTagId] = useState<string>('');
  /** #743: newest-first window for history DAG + "Load older" */
  const [historyGraphWindowSize, setHistoryGraphWindowSize] = useState(DEFAULT_HISTORY_WINDOW);

  const [showMergeDialog, setShowMergeDialog] = useState(false);
  const [mergeSourceBranch, setMergeSourceBranch] = useState('');
  const [mergeTargetBranch, setMergeTargetBranch] = useState('');
  const [mergePreviewLoading, setMergePreviewLoading] = useState(false);
  const [mergeApplyLoading, setMergeApplyLoading] = useState(false);
  const [mergePreviewData, setMergePreviewData] = useState<{
    classification?: { canAutoMerge: boolean; conflictPaths: string[]; addedSchemaNames: string[] };
    sourceTipVersionId?: string;
    targetTipVersionId?: string;
    mergeBaseVersionId?: string | null;
    conflicts?: Array<{ path: string; kinds: string[] }>;
    /** Branches used for the last successful preview — apply requires a matching preview (#2576). */
    previewSourceBranch?: string;
    previewTargetBranch?: string;
  } | null>(null);
  const [mergeCompatLoading, setMergeCompatLoading] = useState(false);
  const [mergeCompat, setMergeCompat] = useState<{
    overall: string;
    findings: Array<{ id?: string; category: string; rule: string; path: string; message: string }>;
    breakingChangeDocumentationIssueUrl?: string | null;
    tenantCompatGateActive?: boolean;
    mergeBlockedByCompatGate?: boolean;
    ruleHits?: Record<string, number>;
  } | null>(null);
  const [mergeCompatGateOverride, setMergeCompatGateOverride] = useState(false);
  const [mergeCompatGateOverrideReason, setMergeCompatGateOverrideReason] = useState('');

  const [showRollbackDialog, setShowRollbackDialog] = useState(false);
  const [rollbackTargetVersion, setRollbackTargetVersion] = useState<Version | null>(null);
  const [rollbackBranchName, setRollbackBranchName] = useState('');
  const [rollbackPreviewLoading, setRollbackPreviewLoading] = useState(false);
  const [rollbackApplyLoading, setRollbackApplyLoading] = useState(false);
  const [rollbackPreview, setRollbackPreview] = useState<{
    branchTipRevisionId?: string;
    compatOverall?: string;
    findings?: Array<{ id?: string; path: string; message: string; rule?: string }>;
    deprecationWarnings?: unknown[];
    rollbackBlockedByCompatGate?: boolean;
    breakingChangeDocumentationIssueUrl?: string | null;
    impactSummary?: {
      added: number;
      removed: number;
      modified: number;
      unchanged: number;
      changedEntityCount: number;
    };
  } | null>(null);
  const [rollbackSkipCompat, setRollbackSkipCompat] = useState(false);
  const [rollbackShortMessage, setRollbackShortMessage] = useState('');
  const [showRollbackConfirmAlert, setShowRollbackConfirmAlert] = useState(false);

  // Fork targets are real Projects only — forking into a catalog item would bypass the
  // import routing that mints catalog items (#4587).
  const otherProjects = useMemo(
    () => projects.filter((p) => p.id !== selectedProjectId && isProjectPublishable(p)),
    [projects, selectedProjectId]
  );

  // SCT-6.7 (#7409): the contract count and latest verdict beside the project and its versions.
  const projectContracts = useProjectContracts(selectedProjectId);
  const selectedProject = useMemo(
    () => projects.find((p) => p.id === selectedProjectId),
    [projects, selectedProjectId]
  );

  // 30-day mock usage series for the selected project's versions (#4443, SIM-2.2).
  const { seriesByVersion: mockUsageByVersion } = useMockUsage({
    enabled: Boolean(selectedProject?.slug),
    projectSlug: selectedProject?.slug ?? null,
  });

  // Log the project the reader opened for Home's "Recently viewed" panel (#510).
  useRecordProjectView({
    urlProjectId: searchParams.get('projectId'),
    selectedProjectId: selectedProjectId || null,
  });

  // Count active time on the open project for Home's "Time spent" panel (#544).
  useProjectTimeTracker(selectedProjectId || null);

  // The selected project's open reviews (COL-2.4, #4520). One read feeds both the table's
  // Status column and the publish dialog's review panel, so a row and the dialog opened from
  // it can never disagree about where a revision stands.
  const {
    byVersionId: reviewsByVersionId,
    loading: reviewsLoading,
    refresh: refreshOpenReviews,
  } = useOpenReviews({
    enabled: Boolean(selectedProjectId),
    projectId: selectedProjectId || null,
  });

  /** Fold a successful mock toggle round-trip back into the versions table state (#4443). */
  const handleVersionMockChanged = useCallback((versionRecordId: string, change: VersionMockChange) => {
    setVersions((prev) =>
      prev.map((v) =>
        v.id === versionRecordId
          ? {
              ...v,
              mockEnabled: change.mockEnabled,
              mockBaseUrl: change.mockBaseUrl,
              mockPrivate: change.mockPrivate,
            }
          : v
      )
    );
  }, []);

  /**
   * Project selector options (#4587): catalog items (publishable=false) are excluded — they are
   * browsed and exported from Dashboard → Catalog, not the Projects surface. A deep-linked catalog
   * item (the catalog's "View" / "Open version history" actions pass `?projectId=`) stays
   * selectable so those flows keep working; it is appended only while it is the selection.
   */
  const selectableProjects = useMemo(() => {
    const publishable = projects.filter(isProjectPublishable);
    const selected = projects.find((p) => p.id === selectedProjectId);
    return selected && !isProjectPublishable(selected) ? [...publishable, selected] : publishable;
  }, [projects, selectedProjectId]);

  /**
   * Whether a revision's owning project is a publishable Project (vs a non-publishable catalog
   * item — the `publishable = false` slice of projects, MFI-23.1). Catalog items are never publish
   * candidates (MFI-23.8, #4017), so the Publish affordance is withheld for them. An absent flag is
   * treated as publishable for back-compat with older payloads; REST enforces the rule regardless.
   */
  const isVersionPublishable = useCallback(
    (version: Version) => isProjectPublishable(projects.find((p) => p.id === version.project_id)),
    [projects]
  );

  const handleSelectedProjectChange = useCallback(
    (id: string) => {
      setSelectedProjectId(id);
      const params = new URLSearchParams(searchParams.toString());
      params.set('projectId', id);
      // Search, author, dates, tag and lifecycle describe one project's history (HIVE-11.4).
      if (id !== selectedProjectId) {
        for (const key of VERSIONS_PROJECT_SCOPED_FILTERS) params.delete(key);
      }
      router.replace(`/ade/dashboard/versions?${params.toString()}`, { scroll: false });
    },
    [router, searchParams, selectedProjectId]
  );

  const leftPanelRef = useRef<HTMLDivElement>(null);
  const rightPanelRef = useRef<HTMLDivElement>(null);
  const isSyncingScroll = useRef(false);

  const sessionUser = session?.user as
    | { current_tenant_id?: string; user_id?: string; is_tenant_admin?: boolean }
    | undefined;
  const currentTenantId = sessionUser?.current_tenant_id;
  const currentUserId = sessionUser?.user_id;
  /** Who else has this project open (COL-4.1, #4525). */
  const { snapshot: presence } = usePresence(selectedProjectId || null, 'project');
  /* The viewer's role grants (RC6-H5): a write the API would refuse is not offered. REST's
     `is_admin` is the tenant-administrator answer the publish and edit routes use. */
  const permissions = useMyPermissions(Boolean(currentTenantId));
  const isAdmin = Boolean(sessionUser?.is_tenant_admin) || permissions.isAdmin;
  const [effectiveIsAdmin, setEffectiveIsAdmin] = useState<boolean>(isAdmin);
  const importControl = controlState(permissions, 'imports:create');
  const cutControl = controlState(permissions, 'versions:create');

  useEffect(() => {
    let cancelled = false;
    const resolveAdmin = async () => {
      try {
        if (isAdmin) { if (!cancelled) setEffectiveIsAdmin(true); return; }
        if (!currentUserId || !currentTenantId) { if (!cancelled) setEffectiveIsAdmin(false); return; }
        const res = await getTenantsAdministratedByUser(currentUserId);
        const rows = JSON.parse(res) as Array<{ tenant_id: string; user_id: string }>;
        const isAdminForTenant = rows.some(
          (r) => r.tenant_id === currentTenantId && r.user_id === currentUserId
        );
        if (!cancelled) setEffectiveIsAdmin(isAdminForTenant);
      } catch { if (!cancelled) setEffectiveIsAdmin(false); }
    };
    resolveAdmin();
    return () => { cancelled = true; };
  }, [isAdmin, currentUserId, currentTenantId]);

  /**
   * Canvas snapshots load only when the Canvas tab is opened (#742) — not during OpenAPI compare —
   * to keep the initial compare fast and defer React Flow + layout queries.
   */
  useEffect(() => {
    if (activeCompareTab !== 'canvas' || diffResult.length === 0) return;
    if (!compareVersion1Id || !compareVersion2Id) return;
    const key = `${compareVersion1Id}:${compareVersion2Id}`;
    if (canvasComparePairKey === key) return;

    let cancelled = false;
    setCanvasCompareLoading(true);
    setCanvasCompareError(null);
    (async () => {
      try {
        const [left, right] = await Promise.all([
          loadLayoutStateForVersionCompare(compareVersion1Id, currentUserId, currentTenantId),
          loadLayoutStateForVersionCompare(compareVersion2Id, currentUserId, currentTenantId),
        ]);
        if (cancelled) return;
        setCanvasCompareLeft(left);
        setCanvasCompareRight(right);
        const l = left ?? { nodes: [], edges: [] };
        const r = right ?? { nodes: [], edges: [] };
        setCanvasCompareDiff(compareLayouts(l, r));
        setCanvasComparePairKey(key);
      } catch (e) {
        console.error('Canvas compare load failed:', e);
        if (!cancelled) {
          setCanvasCompareDiff(null);
          // RC6-H3 (#6210): said in the tab, with a retry, rather than a toast over a blank canvas.
          setCanvasCompareError(e instanceof Error && e.message ? e.message : 'The canvas layouts could not be read.');
        }
      } finally {
        if (!cancelled) setCanvasCompareLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [
    activeCompareTab,
    diffResult.length,
    compareVersion1Id,
    compareVersion2Id,
    canvasComparePairKey,
    canvasCompareAttempt,
    currentUserId,
    currentTenantId,
  ]);

  useEffect(() => { if (currentTenantId) loadProjects(); }, [currentTenantId]);

  /** Prefer `projectId` from the URL (e.g. drill-down from Projects); otherwise first project. */
  useEffect(() => {
    if (projects.length === 0) return;
    const pid = searchParams.get('projectId');
    if (pid && projects.some((p) => p.id === pid)) {
      setSelectedProjectId(pid);
      return;
    }
    setSelectedProjectId((prev) => {
      if (prev && projects.some((p) => p.id === prev)) return prev;
      // Default to the first real Project — never auto-select a catalog item (#4587).
      return projects.find((p) => isProjectPublishable(p))?.id ?? '';
    });
  }, [projects, searchParams]);

  /**
   * The COL-3.2 deep link: `?tab=discussion&thread=<id>` (#4522).
   *
   * A notification about a mention or a resolved thread lands here, and has to arrive on
   * the Discussion tab with its own thread picked out — a reader sent to a project's
   * timeline to go looking for the comment they were told about has not been deep-linked.
   *
   * The applied value is remembered in a ref so a re-render caused by anything else cannot
   * drag the reader back to the tab the URL names: the link decides the tab *once*, when it
   * changes, and their next click owns it after that. Following a second notification while
   * already on this screen is a soft navigation with new parameters, which this sees.
   */
  const appliedDeepLinkRef = useRef<string | null>(null);
  useEffect(() => {
    const tab = searchParams.get('tab');
    const thread = searchParams.get('thread');
    const applied = `${tab ?? ''}|${thread ?? ''}`;
    if (appliedDeepLinkRef.current === applied) return;
    appliedDeepLinkRef.current = applied;
    if (tab === 'discussion') setVersionsMainTab('discussion');
    if (tab === 'merge-requests') setVersionsMainTab('merge-requests');
    if (tab === 'dependencies') setVersionsMainTab('dependencies');
    if (tab === 'sources') setVersionsMainTab('sources');
    if (tab === 'overlays') setVersionsMainTab('overlays');
    if (tab === 'references') setVersionsMainTab('references');
    if (tab === 'workflows') setVersionsMainTab('workflows');
    setFocusThreadId(thread && isUuid(thread) ? thread : null);
  }, [searchParams]);

  /* The list is read once per project, unfiltered: the lifecycle filter narrows it on the client
     (`lifecycleVersions`), so it cannot change which revision is the head (#7859). The previous
     project's rows are dropped at once — until the new ones land there is nothing for a row
     action to act on. */
  useEffect(() => {
    setVersions([]);
    if (selectedProjectId) {
      setVersionsLoaded(false);
      loadVersions();
    } else {
      versionsRequest.invalidate();
      setVersionsLoaded(true);
    }
  }, [selectedProjectId, versionsRequest]);

  /**
   * The compatibility banner's data (HIVE-6.2): re-read when the project changes and when the
   * set of published revisions changes — a publish or unpublish — but not on every row edit.
   */
  const publishedSignature = useMemo(
    () => versions.filter((v) => v.published).map((v) => v.id).sort().join('|'),
    [versions]
  );
  useEffect(() => {
    if (!selectedProjectId) {
      setChangelogSummaries(null);
      return;
    }
    let cancelled = false;
    fetch(`/api/projects/${encodeURIComponent(selectedProjectId)}/changelogs`)
      .then((r) => r.json())
      .then((json: { success?: boolean; changelogs?: VersionChangelogSummary[] }) => {
        if (cancelled) return;
        setChangelogSummaries(json?.success && Array.isArray(json.changelogs) ? json.changelogs : null);
      })
      .catch(() => {
        if (!cancelled) setChangelogSummaries(null);
      });
    return () => {
      cancelled = true;
    };
    // `publishedSignature` is the dependency: it says which revisions have a classification.
  }, [selectedProjectId, publishedSignature]);

  useEffect(() => {
    if (!forkTargetProjectId || !showForkDialog) {
      setForkPreviewNext('');
      return;
    }
    let cancelled = false;
    fetch(`/api/versions?projectId=${forkTargetProjectId}`)
      .then((r) => r.json())
      .then((data: { success?: boolean; versions?: Array<{ version_id: string }> }) => {
        if (cancelled || !data.success || !Array.isArray(data.versions)) return;
        const list = data.versions;
        if (list.length === 0) {
          setForkPreviewNext('0.1.0');
          return;
        }
        const latest = list[0].version_id;
        const match = latest.match(/^(\d+)\.(\d+)\.(\d+)$/);
        if (!match) {
          setForkPreviewNext('0.1.0');
          return;
        }
        const major = parseInt(match[1], 10);
        const minor = parseInt(match[2], 10);
        const patch = parseInt(match[3], 10);
        const next =
          forkBumpStrategy === 'minor' ? `${major}.${minor + 1}.0` : `${major}.${minor}.${patch + 1}`;
        setForkPreviewNext(next);
      })
      .catch(() => {
        if (!cancelled) setForkPreviewNext('');
      });
    return () => {
      cancelled = true;
    };
  }, [forkTargetProjectId, showForkDialog, forkBumpStrategy]);

  const loadBranches = async () => {
    if (!selectedProjectId) return;
    const branchesPath = `/api/projects/${selectedProjectId}/version-branches`;
    // With git-like features off, `src/middleware.ts` answers every branch route with 404, so
    // asking only drew a red "Couldn't load this project's branches — Not found" banner in
    // every New version dialog (#7060). A build without branches has none to list.
    const isCurrent = branchesRequest.begin();
    if (isApiRouteDisabled(branchesPath, 'GET')) {
      setVersionBranches([]);
      setBranchListError(null);
      return;
    }
    setBranchListLoading(true);
    setBranchListError(null);
    setBranchPermissionDenied(false);
    setVersionBranches([]);
    try {
      const r = await fetch(branchesPath);
      if (!isCurrent()) return;
      if (r.status === 401 || r.status === 403) {
        setBranchPermissionDenied(true);
        setBranchListError('You do not have permission to view branch metadata for this project.');
        return;
      }
      const d = await r.json();
      if (!isCurrent()) return;
      if (d.success && Array.isArray(d.branches)) {
        setVersionBranches(d.branches);
      } else {
        setBranchListError(typeof d.error === 'string' ? d.error : 'Could not load branches');
      }
    } catch {
      if (isCurrent()) setBranchListError('Could not load branches');
    } finally {
      // A superseded read leaves the flag to the read that replaced it.
      if (isCurrent()) setBranchListLoading(false);
    }
  };

  useEffect(() => {
    if (selectedProjectId) loadBranches();
    else {
      branchesRequest.invalidate();
      setVersionBranches([]);
      setBranchListLoading(false);
    }
  }, [selectedProjectId, branchesRequest]);

  const loadVersionTags = async () => {
    if (!selectedProjectId) return;
    const tagsPath = `/api/projects/${selectedProjectId}/version-tags`;
    const isCurrent = tagsRequest.begin();
    // Switched off with git-like features (the middleware answers 404): no tags to list, and
    // no failed request on every Versions load (#7060).
    if (isApiRouteDisabled(tagsPath, 'GET')) {
      setVersionTags([]);
      return;
    }
    try {
      const r = await fetch(tagsPath);
      const d = await r.json();
      if (!isCurrent()) return;
      if (d.success && Array.isArray(d.tags)) setVersionTags(d.tags);
      else setVersionTags([]);
    } catch {
      if (isCurrent()) setVersionTags([]);
    }
  };

  /* The tag and lifecycle filters are URL state now (HIVE-11.4): a project switch clears them
     in `handleSelectedProjectChange`, so a shared link's filters survive the first load. The
     previous project's tags go with it, whichever project comes next (#7859). */
  useEffect(() => {
    tagsRequest.invalidate();
    setVersionTags([]);
  }, [selectedProjectId, tagsRequest]);

  /* Which revisions have a frozen schema. The ids go in a POST body: a project's few hundred
     revisions in one query string exceed the header limits (#7859). A failed read keeps what was
     known and marks the rest unknown — it never turns a frozen revision back into one that
     "Freeze schema" would be offered on. */
  useEffect(() => {
    if (!currentTenantId || versions.length === 0) {
      setHasClassSchemaMap({});
      setClassSchemaReadFailed(false);
      return;
    }
    let cancelled = false;
    const versionIds = versions.map((v) => v.id);
    fetch('/api/database/versions/has-class-schema', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ versionIds }),
    })
      .then((r) => r.json())
      .then((data) => {
        if (cancelled) return;
        if (data.success && data.map) {
          setHasClassSchemaMap(data.map);
          setClassSchemaReadFailed(false);
        } else {
          setClassSchemaReadFailed(true);
        }
      })
      .catch(() => {
        if (!cancelled) setClassSchemaReadFailed(true);
      });
    return () => {
      cancelled = true;
    };
  }, [currentTenantId, versions]);

  /**
   * Reload the tenant's projects into state.
   *
   * @returns The freshly loaded projects, or `null` when the load was skipped or failed. Callers
   *   that must inspect the result immediately (the post-import selector switch, #5260) read the
   *   return value rather than the state, which React has not committed yet.
   */
  const loadProjects = async (): Promise<Project[] | null> => {
    if (!currentTenantId) return null;
    try {
      // include_catalog: the proxy strips catalog items by default (#4587); this page needs the
      // full list — see the comment in loadProjects' success branch below.
      const response = await fetch('/api/projects?include_catalog=true');
      if (!response.ok) {
        throw new Error(`Failed to fetch projects: ${response.statusText}`);
      }
      const data = await response.json();
      if (data.success && data.projects) {
        // The full unfiltered list (catalog items included): revision rows resolve their owning
        // project here for the publish gate (MFI-23.8) and catalog deep-links must keep working.
        // The *selector options* exclude catalog items instead — see `selectableProjects` (#4587).
        setProjects(data.projects);
        setProjectsError(null);
        return data.projects as Project[];
      } else {
        throw new Error(data.error || 'Failed to load projects');
      }
    } catch (error) {
      console.error('Failed to load projects:', error);
      setProjects([]);
      setProjectsError(error instanceof Error ? error.message : 'Failed to load projects');
      return null;
    } finally {
      setProjectsLoaded(true);
    }
  };

  /**
   * Land an import started from this screen's header (#5260).
   *
   * A spec import creates a new project, so the selector is switched to it and its revisions load
   * through the usual `selectedProjectId` effect. When the diff cannot name a single new project —
   * the reload failed, or the import went somewhere this list does not offer (a catalog item, an MCP
   * endpoint) — the current project's revisions are refreshed instead, so an incremental import into
   * the open project still shows up without a manual reload.
   */
  const handleImportSuccess = async () => {
    const before = projects;
    const refreshed = await loadProjects();
    const imported = refreshed ? findNewlyImportedProject(before, refreshed) : null;
    if (imported) {
      handleSelectedProjectChange(imported.id);
      toast.success(`Imported "${imported.name}" — showing its revisions`);
      return;
    }
    if (selectedProjectId) await loadVersions();
  };

  /**
   * Read the selected project's revisions — all of them, whatever the lifecycle filter says.
   *
   * Only the newest read writes state: a response that arrives after a later read began (the
   * project was switched, or the list was reloaded) is dropped, so one project's revisions are
   * never drawn under another's header (#7859).
   *
   * @returns `false` when this read failed. `true` when it loaded the list, and also when a later
   *   read superseded it — that read owns the outcome and reports its own failure.
   */
  const loadVersions = async (): Promise<boolean> => {
    if (!selectedProjectId) return false;
    const isCurrent = versionsRequest.begin();
    try {
      const qs = new URLSearchParams({ projectId: selectedProjectId });
      const response = await fetch(`/api/versions?${qs.toString()}`);
      if (!isCurrent()) return true;
      if (!response.ok) {
        throw new Error(`Failed to fetch versions: ${response.statusText}`);
      }
      const data = await response.json();
      if (!isCurrent()) return true;
      if (data.success && data.versions) {
        setVersions(data.versions);
        setVersionsError(null);
        await loadVersionTags();
        return true;
      } else {
        throw new Error(data.error || 'Failed to load versions');
      }
    } catch (error) {
      if (!isCurrent()) return true;
      console.error('Failed to load versions:', error);
      setVersions([]);
      setVersionsError(error instanceof Error ? error.message : 'Failed to load versions');
      return false;
    } finally {
      if (isCurrent()) setVersionsLoaded(true);
    }
  };

  const handleVersionsPullReconcile = async () => {
    if (!selectedProjectId) return;
    setVersionsPullBannerLoading(true);
    try {
      const ok = await loadVersions();
      if (ok) {
        clearPushConflict();
        toast.success('Version list refreshed. Update your commit base from the latest revision, then try again.');
      } else {
        toast.error('Failed to refresh versions. Please try again.');
      }
    } finally {
      setVersionsPullBannerLoading(false);
    }
  };

  const handleVersionsOpenMerge = () => {
    setMergeSourceBranch('');
    setMergeTargetBranch('');
    setMergePreviewData(null);
    setMergeCompat(null);
    setShowMergeDialog(true);
  };

  useEffect(() => {
    if (typeof window === 'undefined' || projects.length === 0) return;
    const params = new URLSearchParams(window.location.search);
    if (params.get('merge') !== '1') return;
    const pid = params.get('projectId');
    if (pid && projects.some((p) => p.id === pid)) {
      setSelectedProjectId(pid);
    }
    setMergeSourceBranch('');
    setMergeTargetBranch('');
    setMergePreviewData(null);
    setMergeCompat(null);
    setShowMergeDialog(true);
    params.delete('merge');
    params.delete('projectId');
    const qs = params.toString();
    window.history.replaceState(null, '', `${window.location.pathname}${qs ? `?${qs}` : ''}`);
  }, [projects]);

  const calculateNextVersion = (strategy: 'patch' | 'minor' = 'patch'): string => {
    if (versions.length === 0) return '0.1.0';
    const latestVersion = versions[0].version_id;
    const match = latestVersion.match(/^(\d+)\.(\d+)\.(\d+)$/);
    if (!match) return '0.1.0';
    const major = parseInt(match[1], 10);
    const minor = parseInt(match[2], 10);
    const patch = parseInt(match[3], 10);
    return strategy === 'minor' ? `${major}.${minor + 1}.0` : `${major}.${minor}.${patch + 1}`;
  };

  const handleNewVersionClick = () => {
    setVersionId(''); setAutoGenerate(true); setBumpStrategy('minor');
    setNextAutoVersion(calculateNextVersion('minor')); setDescription('');
    setChangeLog(''); setCommitExternalRef(''); setEnabled(true);
    // Start from the head, not from nothing (COA-4.3a, #7126); blank stays an explicit pick.
    const start = defaultCopySource(versions, versionBranches);
    setSourceVersionId(start.sourceVersionId);
    setCopyPaths(true);
    setCopySourceBranchKey(start.branchKey);
    copySourceTouchedRef.current = false;
    setErrorMessage(''); setBranchListError(null);
    void loadBranches();
    setShowCreateDialog(true);
  };

  const createCommitMessageCheck = validateVersionNotesClient(description, '');
  const commitChangelogOverLimit = changeLog.trim().length > VERSION_NOTES_LIMITS.maxChangelogChars;
  const commitExternalRefTrim = commitExternalRef.trim();
  const createCommitFormValid =
    createCommitMessageCheck.ok &&
    !commitChangelogOverLimit &&
    commitExternalRefTrim.length <= COMMIT_EXTERNAL_REF_MAX_CHARS &&
    (autoGenerate || versionId.trim().length > 0);

  const handleCreateSubmit = async () => {
    if (!autoGenerate && !versionId.trim()) { setErrorMessage('Version ID is required when not auto-generating'); return; }
    const notesCheck = validateVersionNotesClient(description, changeLog);
    if (!notesCheck.ok) { setErrorMessage(notesCheck.error); return; }
    if (commitExternalRefTrim.length > COMMIT_EXTERNAL_REF_MAX_CHARS) {
      setErrorMessage(`External reference must be at most ${COMMIT_EXTERNAL_REF_MAX_CHARS} characters`);
      return;
    }

    let baseRevisionId = '';
    let branchName: string | undefined;
    if (versionBranches.length > 1) {
      if (copySourceBranchKey === 'blank') {
        const msg =
          'Select a branch line to push to (choose a branch tip or copy from a branch).';
        setErrorMessage(msg);
        toast.error(msg);
        return;
      }
      if (!copySourceBranchKey.startsWith('branch:')) {
        const msg = 'Select a valid branch.';
        setErrorMessage(msg);
        toast.error(msg);
        return;
      }
      const bid = copySourceBranchKey.slice('branch:'.length);
      const br = versionBranches.find((b) => b.id === bid);
      if (!br?.tip_version_id) {
        const msg = 'Could not resolve branch tip for push.';
        setErrorMessage(msg);
        toast.error(msg);
        return;
      }
      baseRevisionId = br.tip_version_id;
      branchName = br.name;
    } else if (versionBranches.length === 1) {
      baseRevisionId = versionBranches[0].tip_version_id;
      branchName = versionBranches[0].name;
    } else {
      // No named branches: fetch the unfiltered head so lifecycle filtering on the
      // current view doesn't cause a false STALE_HEAD when versions[0] is not the
      // true project head.
      try {
        const headRes = await fetch(`/api/versions?projectId=${encodeURIComponent(selectedProjectId)}`);
        const headJson = (await headRes.json()) as {
          success?: boolean;
          error?: string;
          versions?: Array<{ id?: string }>;
        };
        if (!headRes.ok || !headJson.success) {
          const msg =
            typeof headJson.error === 'string'
              ? headJson.error
              : 'Could not resolve latest revision for push.';
          setErrorMessage(msg);
          toast.error(msg);
          return;
        }
        baseRevisionId = headJson.versions?.[0]?.id ?? '';
      } catch {
        const msg = 'Network error: could not resolve latest revision for push.';
        setErrorMessage(msg);
        toast.error(msg);
        return;
      }
    }

    setIsLoading(true); setErrorMessage('');
    try {
      const body: Record<string, unknown> = {
        projectId: selectedProjectId,
        shortMessage: description.trim(),
        changelog: changeLog.trim() || null,
        baseRevisionId,
      };
      if (branchName) body.branchName = branchName;
      if (commitExternalRefTrim) body.externalRef = commitExternalRefTrim;
      if (!autoGenerate) body.version_id = versionId.trim();
      if (autoGenerate) body.bump_strategy = bumpStrategy;
      if (sourceVersionId?.trim()) {
        body.source_version_id = sourceVersionId.trim();
        body.copyPaths = copyPaths;
      }

      const res = await fetch('/api/versions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const json = (await res.json()) as {
        success?: boolean;
        error?: string;
        code?: string;
        version?: { copied_classes?: number | null; copied_paths?: number | null; copy_warning?: string | null };
      };
      if (!res.ok || !json.success) {
        if (res.status === 409) {
          const stale = parseStaleHeadFromVersionsPostJson(json, res.status);
          if (stale && selectedProjectId) {
            setPushConflictFrom409({
              projectId: selectedProjectId,
              message: stale.message,
              currentHeadRevisionId: stale.currentHeadRevisionId,
              currentHead: stale.currentHead
                ? {
                    revisionId:
                      typeof stale.currentHead.revisionId === 'string'
                        ? stale.currentHead.revisionId
                        : undefined,
                    versionId:
                      typeof stale.currentHead.versionId === 'string'
                        ? stale.currentHead.versionId
                        : undefined,
                    shortMessage:
                      typeof stale.currentHead.shortMessage === 'string'
                        ? stale.currentHead.shortMessage
                        : null,
                    createdAt:
                      typeof stale.currentHead.createdAt === 'string'
                        ? stale.currentHead.createdAt
                        : null,
                  }
                : null,
            });
          }
        }
        const err = typeof json.error === 'string' ? json.error : 'Failed to create version';
        setErrorMessage(err);
        toast.error(err);
        return;
      }
      setShowCreateDialog(false);
      clearPushConflict();
      await loadVersions();
      const v = json.version;
      const successNoun = 'Version created';
      const copiedSummary = v ? versionCopySummary(v.copied_classes, v.copied_paths) : null;
      if (v?.copy_warning) {
        toast.warning(`${successNoun}, but: ${v.copy_warning}`);
      } else if (copiedSummary) {
        toast.success(`${successNoun}. Copied ${copiedSummary}.`);
      } else {
        toast.success(`${successNoun}.`);
      }
    } catch (error: unknown) {
      const msg = error instanceof Error ? error.message : 'An error occurred';
      setErrorMessage(msg);
      toast.error(msg);
    } finally {
      setIsLoading(false);
    }
  };

  const populateVersionEditForm = useCallback(
    (version: Version, options?: { defaultSuccessorRevisionId?: string | null }) => {
      const meta = version.metadata ?? {};
      setEditDeprecationMessage(
        typeof meta.deprecationMessage === 'string'
          ? meta.deprecationMessage
          : typeof meta.message === 'string'
            ? meta.message
            : '',
      );
      const sunsetRaw =
        typeof meta.sunsetAt === 'string'
          ? meta.sunsetAt
          : typeof meta.sunsetDate === 'string'
            ? meta.sunsetDate
            : typeof meta.sunset_date === 'string'
              ? meta.sunset_date
              : '';
      setEditSunsetLocal(sunsetRaw ? utcIsoToDatetimeLocalValue(sunsetRaw) : '');
      const fromMetaSuccessor =
        typeof meta.successorRevisionId === 'string'
          ? meta.successorRevisionId
          : typeof meta.successor_revision_id === 'string'
            ? meta.successor_revision_id
            : '';
      let successor = fromMetaSuccessor;
      if (
        !successor.trim() &&
        options?.defaultSuccessorRevisionId &&
        options.defaultSuccessorRevisionId !== version.id
      ) {
        successor = options.defaultSuccessorRevisionId;
      }
      setEditSuccessorRevisionId(successor);
      setEditPublishedMetadataOnly(Boolean(version.published && effectiveIsAdmin));
      setSelectedVersion(version);
      setVersionId(version.version_id);
      setDescription(version.shortMessage || '');
      setChangeLog(version.changelog || '');
      setEnabled(version.enabled);
      setEditLifecycle(version.lifecycle ?? 'stable');
    },
    [effectiveIsAdmin],
  );

  const handleEditClick = (version: Version) => {
    if (version.published && !effectiveIsAdmin) {
      setErrorMessage('Cannot edit published version');
      return;
    }
    const lc = version.lifecycle ?? 'stable';
    if (lc === 'archived' && !effectiveIsAdmin) {
      toast.warning('Archived revisions are read-only.');
      return;
    }
    populateVersionEditForm(version);
    setErrorMessage('');
    setShowSunsetScheduleDialog(false);
    setShowEditDialog(true);
  };

  const handleOpenSunsetSchedule = (version: Version) => {
    if (version.published && !effectiveIsAdmin) {
      toast.error('Only a tenant admin can set sunset metadata on a published revision.');
      return;
    }
    const lc = version.lifecycle ?? 'stable';
    if (lc === 'archived' && !effectiveIsAdmin) {
      toast.warning('Archived revisions are read-only.');
      return;
    }
    const headId = projectHeadRevisionId(versions);
    populateVersionEditForm(version, { defaultSuccessorRevisionId: headId });
    setErrorMessage('');
    setShowEditDialog(false);
    setShowSunsetScheduleDialog(true);
  };

  const performVersionUpdateSave = async (): Promise<boolean> => {
    if (!selectedVersion) return false;
    let sunsetAtIso: string | null = null;
    if (editSunsetLocal.trim()) {
      sunsetAtIso = localDatetimeLocalToUtcIso(editSunsetLocal.trim());
      if (!sunsetAtIso) {
        setErrorMessage('Invalid sunset date/time');
        return false;
      }
    }
    // Clears reach the older spellings of each key too, so a legacy row can be cleared (#7859).
    const metadata = buildVersionEditMetadata(selectedVersion.metadata, {
      lifecycle: editLifecycle,
      deprecationMessage: editDeprecationMessage,
      sunsetAtIso,
      successorRevisionId: editSuccessorRevisionId,
    });

    const body: Record<string, unknown> = {
      projectId: selectedProjectId,
    };
    if (editPublishedMetadataOnly) {
      body.metadata = metadata;
    } else {
      body.shortMessage = description.trim();
      body.changelog = changeLog.trim() || null;
      body.enabled = enabled;
      body.metadata = metadata;
    }
    try {
      const res = await fetch(`/api/versions/${selectedVersion.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (data.success) {
        await loadVersions();
        return true;
      }
      setErrorMessage(typeof data.error === 'string' ? data.error : 'Failed to update version');
      return false;
    } catch (error: unknown) {
      setErrorMessage(error instanceof Error ? error.message : 'An error occurred');
      return false;
    }
  };

  const runEditVersionValidations = (options?: { requireSunsetDatetime?: boolean }): boolean => {
    if (!selectedVersion) return false;
    if (!editPublishedMetadataOnly) {
      const notesCheck = validateVersionNotesClient(description, changeLog);
      if (!notesCheck.ok) {
        setErrorMessage(notesCheck.error);
        return false;
      }
    }
    const isArchived = (selectedVersion.lifecycle ?? 'stable') === 'archived';
    if (isArchived && !effectiveIsAdmin) return false;
    if (options?.requireSunsetDatetime) {
      if (!editSunsetLocal.trim()) {
        setErrorMessage('Sunset date and time are required.');
        return false;
      }
      const isoProbe = localDatetimeLocalToUtcIso(editSunsetLocal.trim());
      if (!isoProbe) {
        setErrorMessage('Invalid sunset date/time');
        return false;
      }
    }
    if (editSunsetLocal.trim()) {
      if (editLifecycle !== 'deprecated') {
        setErrorMessage('Set lifecycle to Deprecated when scheduling a sunset.');
        return false;
      }
    }
    return true;
  };

  const handleEditSubmit = async () => {
    if (!selectedVersion) return;
    if (!runEditVersionValidations()) return;
    setIsLoading(true);
    setErrorMessage('');
    try {
      const ok = await performVersionUpdateSave();
      if (ok) setShowEditDialog(false);
    } finally {
      setIsLoading(false);
    }
  };

  const handleSunsetScheduleSubmit = async () => {
    if (!selectedVersion) return;
    if (!runEditVersionValidations({ requireSunsetDatetime: true })) return;
    setIsLoading(true);
    setErrorMessage('');
    try {
      const ok = await performVersionUpdateSave();
      if (ok) {
        setShowSunsetScheduleDialog(false);
        toast.success('Sunset schedule saved.');
      }
    } finally {
      setIsLoading(false);
    }
  };

  const handlePublishClick = (versionRecordId: string) => {
    const ver = versions.find(v => v.id === versionRecordId);
    if (!ver) return;
    // Catalog items (non-publishable projects, MFI-23.1) are never publish candidates (MFI-23.8,
    // #4017): never open the publish dialog for one, even if reached defensively.
    if (!isVersionPublishable(ver)) {
      toast.warning('Library items cannot be published. Convert to OpenAPI to create a publishable project.');
      return;
    }
    if (ver.creator_id !== currentUserId && !effectiveIsAdmin) return;
    setPublishVersionId(versionRecordId);
    setPublishVisibility('private');
    setPublishShortMessage(ver.shortMessage?.trim() ?? '');
    setPublishChangelog(ver.changelog?.trim() ?? '');
    setPublishChangeReportBaselineMode('auto');
    setPublishManualBaselineRevisionId('');
    setPublishForce(false);
    setPublishForceReason('');
    setPublishLintReport(null);
    setPublishVerificationDecision(null);
    setPublishBreakingGuardrail(null);
    setPublishContractTestsGate(null);
    setPublishPreview(null);
    setPublishPreviewError(null);
    setShowPublishDialog(true);
  };

  const publishManualBaselineOptions = useMemo(() => {
    if (!publishVersionId) return [];
    const subject = versions.find((x) => x.id === publishVersionId);
    if (!subject) return [];
    return versions
      .filter((v) => v.published && v.project_id === subject.project_id && v.id !== publishVersionId)
      .sort((a, b) => b.version_id.localeCompare(a.version_id, undefined, { numeric: true }));
  }, [versions, publishVersionId]);

  const loadPublishPreview = useCallback(async () => {
    if (!changeReportUiEnabled || !publishVersionId) return;
    const version = versions.find((v) => v.id === publishVersionId);
    if (!version) return;
    if (publishChangeReportBaselineMode === 'manual' && !publishManualBaselineRevisionId.trim()) {
      setPublishPreview(null);
      setPublishPreviewError(null);
      return;
    }
    setPublishPreviewLoading(true);
    setPublishPreviewError(null);
    try {
      const body: Record<string, unknown> = {
        projectId: version.project_id,
        changeReportBaselineMode: publishChangeReportBaselineMode,
      };
      if (publishChangeReportBaselineMode === 'manual') {
        body.changeReportBaselineRevisionId = publishManualBaselineRevisionId.trim();
      }
      const res = await fetch(
        `/api/versions/${encodeURIComponent(publishVersionId)}/change-report/publish-preview`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        },
      );
      const json = (await res.json()) as {
        success?: boolean;
        error?: string;
        preview?: {
          headerSnapshot?: string;
          renderedBody?: string;
          footnoteSnapshot?: string;
          initialPublication?: boolean;
          fromVersionLabel?: string;
          toVersionLabel?: string;
        };
      };
      if (!json.success || !json.preview) {
        setPublishPreview(null);
        setPublishPreviewError(typeof json.error === 'string' ? json.error : 'Preview failed');
        return;
      }
      const p = json.preview;
      setPublishPreview({
        headerSnapshot: p.headerSnapshot ?? '',
        renderedBody: p.renderedBody ?? '',
        footnoteSnapshot: p.footnoteSnapshot ?? '',
        initialPublication: p.initialPublication,
        fromVersionLabel: p.fromVersionLabel,
        toVersionLabel: p.toVersionLabel,
      });
    } catch (e) {
      setPublishPreview(null);
      setPublishPreviewError(e instanceof Error ? e.message : 'Preview failed');
    } finally {
      setPublishPreviewLoading(false);
    }
  }, [
    changeReportUiEnabled,
    publishVersionId,
    versions,
    publishChangeReportBaselineMode,
    publishManualBaselineRevisionId,
  ]);

  useEffect(() => {
    if (!showPublishDialog || !publishVersionId || !changeReportUiEnabled) return;
    void loadPublishPreview();
  }, [showPublishDialog, publishVersionId, changeReportUiEnabled, loadPublishPreview]);

  useEffect(() => {
    if (publishChangeReportBaselineMode !== 'manual' || publishManualBaselineOptions.length === 0) return;
    if (!publishManualBaselineOptions.some((o) => o.id === publishManualBaselineRevisionId)) {
      setPublishManualBaselineRevisionId(publishManualBaselineOptions[0].id);
    }
  }, [publishChangeReportBaselineMode, publishManualBaselineOptions, publishManualBaselineRevisionId]);

  const publishLintErrorCount = publishLintReport?.severityCounts?.error ?? 0;
  const publishBlockedByGuideErrors = publishLintErrorCount > 0 && !publishForce;
  const publishBlockedByVerificationPolicy =
    !!publishVerificationDecision &&
    publishVerificationDecision.enforcement === 'block' &&
    !publishVerificationDecision.passed &&
    !publishForce;
  const publishBlockedByBreakingGuardrail = guardrailBlocksPublish(
    publishBreakingGuardrail,
    publishForce,
  );
  const publishBlockedByContractTests = contractTestsGateBlocksPublish(publishContractTestsGate, publishForce);
  const publishForceReasonMissing = publishForce && !publishForceReason.trim();

  const handlePublishConfirm = async () => {
    if (!publishVersionId) return;
    const version = versions.find((v) => v.id === publishVersionId);
    if (!version) {
      await alertDialog({ message: 'Version not found', variant: 'error' });
      return;
    }
    const notesCheck = validateVersionNotesClient(publishShortMessage, publishChangelog);
    if (!notesCheck.ok) {
      await alertDialog({ message: notesCheck.error, variant: 'error' });
      return;
    }
    if (
      changeReportUiEnabled &&
      publishChangeReportBaselineMode === 'manual' &&
      !publishManualBaselineRevisionId.trim()
    ) {
      await alertDialog({
        message: 'Select a published revision to compare against, or choose another baseline mode.',
        variant: 'error',
      });
      return;
    }
    if (publishForceReasonMissing) {
      await alertDialog({
        message: 'Enter a reason for force publishing — it is recorded in the audit trail.',
        variant: 'error',
      });
      return;
    }
    if (publishBlockedByGuideErrors) {
      await alertDialog({
        message: 'Resolve style-guide error violations or enable force publish with a reason.',
        variant: 'error',
      });
      return;
    }
    if (publishBlockedByVerificationPolicy) {
      await alertDialog({
        message:
          'Resolve verification-policy gates or enable force publish with a reason.',
        variant: 'error',
      });
      return;
    }
    if (publishBlockedByBreakingGuardrail) {
      await alertDialog({
        message:
          `This revision has breaking changes without a major-version bump. Publish as ` +
          `${publishBreakingGuardrail?.recommendedVersion ?? 'the next major version'} ` +
          'or enable force publish with a reason.',
        variant: 'error',
      });
      return;
    }
    if (publishBlockedByContractTests) {
      await alertDialog({
        message: 'Fix the failing contracts or enable force publish with a reason.',
        variant: 'error',
      });
      return;
    }
    try {
      const res = await fetch(`/api/versions/${publishVersionId}/publish`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          projectId: version.project_id,
          visibility: publishVisibility,
          shortMessage: publishShortMessage.trim(),
          changelog: publishChangelog.trim() || null,
          ...(publishForce
            ? { skipPublishChecks: true, forcePublishReason: publishForceReason.trim() }
            : {}),
          ...(changeReportUiEnabled
            ? {
                changeReportBaselineMode: publishChangeReportBaselineMode,
                ...(publishChangeReportBaselineMode === 'manual' && publishManualBaselineRevisionId.trim()
                  ? { changeReportBaselineRevisionId: publishManualBaselineRevisionId.trim() }
                  : {}),
              }
            : {}),
        }),
      });
      const response = await res.json();
      if (response.success) {
        setShowPublishDialog(false);
        setPublishVersionId(null);
        await loadVersions();
        // Publishing does not close an open review (COL-2.3 left that out), but it does move
        // the revision, so the pills are re-read rather than left on the state they had.
        refreshOpenReviews();
      } else {
        await alertDialog({ message: response.error || 'Failed to publish', variant: 'error' });
      }
    } catch (error: unknown) {
      await alertDialog({ message: error instanceof Error ? error.message : 'An error occurred', variant: 'error' });
    }
  };

  const handleUnpublish = async (versionRecordId: string) => {
    const ver = versions.find((v) => v.id === versionRecordId);
    if (!ver) { await alertDialog({ message: 'Version not found', variant: 'error' }); return; }
    if (ver.creator_id !== currentUserId && !effectiveIsAdmin) { toast.warning('Only owner or admin can unpublish'); return; }
    const confirmed = await confirmDialog(unpublishVersionConfirm(ver));
    if (!confirmed) return;
    try {
      const res = await fetch(`/api/versions/${versionRecordId}/unpublish`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ projectId: ver.project_id }),
      });
      const response = await res.json();
      if (response.success) await loadVersions();
      else await alertDialog({ message: response.error || 'Failed to unpublish', variant: 'error' });
    } catch (error: unknown) { await alertDialog({ message: error instanceof Error ? error.message : 'An error occurred', variant: 'error' }); }
  };

  const handleFreezeSchema = async (version: Version) => {
    if (version.creator_id !== currentUserId && !effectiveIsAdmin) {
      toast.warning('Only the version owner or a tenant admin can freeze schema.');
      return;
    }
    if (hasClassSchemaMap[version.id]) {
      toast.info('Schema is already frozen for this version.');
      return;
    }
    if (classSchemaReadFailed && !(version.id in hasClassSchemaMap)) {
      toast.error('Could not check whether this schema is already frozen. Reload the page and try again.');
      return;
    }
    const confirmed = await confirmDialog(freezeSchemaConfirm(version));
    if (!confirmed) return;
    setFreezingSchemaVersionId(version.id);
    try {
      const res = await fetch(`/api/versions/${version.id}/freeze-schema`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ projectId: version.project_id }),
      });
      const response = await res.json();
      if (response.success) {
        await loadVersions();
        toast.success('Schema frozen successfully. This version can now be used in the Database section.');
      } else {
        await alertDialog({ message: response.error || 'Failed to freeze schema', variant: 'error' });
      }
    } catch (error: unknown) {
      await alertDialog({ message: error instanceof Error ? error.message : 'An error occurred', variant: 'error' });
    } finally {
      setFreezingSchemaVersionId(null);
    }
  };

  const handleDelete = async (versionRecordId: string) => {
    const target = versions.find((v) => v.id === versionRecordId);
    const confirmed = await confirmDialog(
      deleteVersionConfirm(target ?? { version_id: versionRecordId.slice(0, 8) })
    );
    if (!confirmed) return;
    try {
      const result = await deleteVersion(versionRecordId);
      const response = JSON.parse(result) as { success?: boolean; error?: string; code?: string };
      if (response.success) await loadVersions();
      else {
        const msg =
          response.code === 'REVISION_LOCKED'
            ? 'This revision is locked by policy and cannot be deleted (tenant admins may override).'
            : response.error || 'Failed to delete';
        await alertDialog({ message: msg, variant: 'error' });
      }
    } catch (error: unknown) {
      await alertDialog({ message: error instanceof Error && error.message ? error.message : 'An error occurred', variant: 'error' });
    }
  };

  const handleViewOpenApi = async (version: Version) => {
    setViewingVersion(version); setShowOpenApiDialog(true); setIsLoadingSpec(true); setOpenApiFormat('json');
    setSpecError(null);
    try {
      // COA-5.13 (#7089): the document apiome-rest keeps in the document store, not one built here.
      const document = await loadRevisionDocument(version.project_id, version.id);
      setOpenApiSpec(document.text);
    } catch (error) {
      // RC6-H3 (#6210): say the read failed, with a retry, instead of showing a made-up spec.
      setOpenApiSpec('');
      setSpecError(error instanceof Error && error.message ? error.message : 'The specification could not be read.');
    }
    finally { setIsLoadingSpec(false); }
  };

  /**
   * Open the relationship graph for a revision: its classes, then every class's properties in
   * one batch query. A failed read is an error with a retry, not "no classes yet" (#7859), and
   * a read for a revision the reader has since left is dropped.
   */
  const handleShowRelationshipGraph = async (version: Version) => {
    const isCurrent = relationshipGraphRequest.begin();
    setRelationshipGraphVersion(version);
    setShowRelationshipGraphDialog(true);
    setIsLoadingRelationshipGraph(true);
    setRelationshipGraphClasses(null);
    setRelationshipGraphError(null);
    try {
      const classesResult = await getClassesForVersion(version.id);
      const classesData = JSON.parse(classesResult) as Array<{ id: string; name: string }>;
      // Every class's properties in one batch query, not one per class (DBP-1.6, #7189).
      const byClass = JSON.parse(
        await getPropertiesForClassesBatch(classesData.map((cls) => cls.id))
      ) as Record<string, Array<{ id: string; name: string; data: unknown }>>;
      if (!isCurrent()) return;
      setRelationshipGraphClasses(classesData.map((cls) => ({ ...cls, properties: byClass[cls.id] ?? [] })));
    } catch (error) {
      if (!isCurrent()) return;
      setRelationshipGraphError(
        error instanceof Error && error.message ? error.message : 'The classes could not be read.'
      );
    } finally {
      if (isCurrent()) setIsLoadingRelationshipGraph(false);
    }
  };

  /**
   * Open the class heatmap (#560) for a revision: its classes, then every class's properties
   * in one batch query. A failed load shows an error with a retry (RC6-H3, #6210).
   */
  const handleShowHeatmap = async (version: Version) => {
    setHeatmapVersion(version);
    setShowHeatmapDialog(true);
    setIsLoadingHeatmap(true);
    setHeatmapClasses(null);
    setHeatmapError(null);
    try {
      const classesData = JSON.parse(await getClassesForVersion(version.id)) as HeatmapClass[];
      const byClass = JSON.parse(
        await getPropertiesForClassesBatch(classesData.map((cls) => cls.id))
      ) as Record<string, HeatmapClass['properties']>;
      setHeatmapClasses(classesData.map((cls) => ({ ...cls, properties: byClass[cls.id] ?? [] })));
    } catch (error) {
      // RC6-H3 (#6210): a failed read is an error with a retry, not "no classes yet".
      setHeatmapError(error instanceof Error && error.message ? error.message : 'The classes could not be read.');
    } finally {
      setIsLoadingHeatmap(false);
    }
  };

  /**
   * Read a revision's rendered OpenAPI document from apiome-rest (COA-5.13, #7089).
   *
   * @param versionId The revision UUID, which must be in the loaded list.
   * @returns The document's text and its digest.
   */
  const loadVersionSpec = async (versionId: string): Promise<RevisionDocument> => {
    const version = versions.find(v => v.id === versionId);
    if (!version) throw new Error('Version not found');
    return loadRevisionDocument(version.project_id, version.id);
  };

  /**
   * Best-effort fetch of the stored publish-time classification for the head of a
   * compared pair. Badges only render when the stored baseline matches the pair's
   * base (CTG-3.2, #4476); missing rows (404) are a normal state, not an error.
   */
  const loadStoredChangelogForPair = async (baseId: string, targetId: string) => {
    const head = versions.find((v) => v.id === targetId);
    const projectId = head?.project_id ?? selectedProjectId;
    if (!projectId || !head?.published) return;
    try {
      const qs = new URLSearchParams({ projectId });
      const res = await fetch(`/api/versions/${encodeURIComponent(targetId)}/changelog?${qs.toString()}`);
      const json = (await res.json()) as { success?: boolean; changelog?: VersionChangelog };
      const stored = json?.success && json.changelog ? json.changelog : null;
      setCompareStoredChangelog(
        changelogMatchesComparedPair(stored, baseId, targetId) ? stored : null,
      );
    } catch {
      setCompareStoredChangelog(null);
    }
  };

  const runCompareBetween = async (baseId: string, targetId: string) => {
    if (!baseId || !targetId) {
      toast.warning('Please select two versions');
      return;
    }
    if (baseId === targetId) {
      toast.warning('Select two different versions');
      return;
    }
    setDiffResult([]);
    setSchemaDiffSummary(null);
    setClassDiffRows(null);
    setCompareStoredChangelog(null);
    setCanvasCompareLeft(null);
    setCanvasCompareRight(null);
    setCanvasCompareDiff(null);
    setCanvasComparePairKey('');
    setCompareError(null);
    setCompareIdentical(false);
    setCompareSource('rendered');
    setIsLoadingComparison(true);
    void loadStoredChangelogForPair(baseId, targetId);
    try {
      // Both sides at once, from the document store (COA-5.13, #7089).
      const [base, target] = await Promise.all([loadVersionSpec(baseId), loadVersionSpec(targetId)]);
      const spec1 = base.text;
      const spec2 = target.text;
      const identical = sameRevisionDocument(base, target);
      setCompareSpec1(spec1);
      setCompareSpec2(spec2);
      setCompareIdentical(identical);
      const diffSummary = compareSchemas(spec1, spec2);
      setSchemaDiffSummary(diffSummary);
      setClassDiffRows(buildClassLevelDiff(spec1, spec2));
      setDiffResult(diffCompareTexts(spec1, spec2, compareFormat, identical));
    } catch (error) {
      console.error('Comparison error:', error);
      // RC6-H3 (#6210): said in the dialog, with a retry, rather than a modal on top of it.
      setCompareError(error instanceof Error && error.message ? error.message : 'The two specifications could not be read.');
    } finally {
      setIsLoadingComparison(false);
    }
  };

  const runCompareBetweenRef = useRef(runCompareBetween);
  runCompareBetweenRef.current = runCompareBetween;

  /** Deep link from canvas divergence chip: compareOpen=1&compareBase=&compareHead= (#2723). */
  useEffect(() => {
    if (typeof window === 'undefined' || projects.length === 0) return;
    const params = new URLSearchParams(window.location.search);
    if (params.get('compareOpen') !== '1') return;
    const compareBase = params.get('compareBase');
    const compareHead = params.get('compareHead');
    /** Optional changelog JSON Pointer to focus inside the diff (CTG-3.2, #4476). */
    const comparePointer = params.get('comparePointer');
    if (!compareBase?.trim() || !compareHead?.trim()) return;
    if (compareBase.trim() === compareHead.trim()) return;
    const pid = params.get('projectId');
    if (pid && projects.some((p) => p.id === pid) && selectedProjectId !== pid) {
      setSelectedProjectId(pid);
      return;
    }
    if (!selectedProjectId) return;
    if (versions.length === 0 || versions[0]?.project_id !== selectedProjectId) return;

    const b = compareBase.trim();
    const h = compareHead.trim();
    const hasBase = versions.some((v) => v.id === b);
    const hasHead = versions.some((v) => v.id === h);

    params.delete('compareOpen');
    params.delete('compareBase');
    params.delete('compareHead');
    params.delete('comparePointer');
    if (pid) params.delete('projectId');
    const qs = params.toString();
    window.history.replaceState(null, '', `${window.location.pathname}${qs ? `?${qs}` : ''}`);

    if (!hasBase || !hasHead) {
      toast.warning('Compare link referred to revisions that are not in the loaded list. Refresh the timeline.');
      return;
    }

    setCompareVersion1Id(b);
    setCompareVersion2Id(h);
    setCompareBaseTagId('');
    setCompareToTagId('');
    if (comparePointer?.trim()) {
      setCompareFocusPointer(comparePointer.trim());
    }
    setActiveCompareTab('diff');
    setShowCompareDialog(true);
    void runCompareBetweenRef.current?.(b, h);
  }, [projects, selectedProjectId, versions]);

  /** Latest revision by `created_at` in the loaded list — used as “current” for compare (#2580). */
  const headRevisionId = useMemo(() => projectHeadRevisionId(versions), [versions]);
  /** The highest version number across the whole project — it reads "(latest)" in both views. */
  const latestRevisionId = useMemo(() => projectLatestRevisionId(versions), [versions]);

  // ---- what the header and the banners say (HIVE-6.2) — derived, never fetched ----------------
  const headBadge = useMemo(() => headRevisionBadge(versions, headRevisionId), [versions, headRevisionId]);
  const headQuality = useMemo(
    () => storedQualityBadge(versions.find((v) => v.id === headRevisionId)),
    [versions, headRevisionId]
  );
  const headLine = useMemo(() => versionsHeadLine(versions, headRevisionId), [versions, headRevisionId]);
  const compatBanner = useMemo(
    () => compatibilityBanner(newestPublishedSummary(changelogSummaries, versions)),
    [changelogSummaries, versions]
  );
  const whatsNew = useMemo(() => whatsNewBanner(versions, headRevisionId), [versions, headRevisionId]);
  const deprecation = useMemo(() => deprecationBanner(versions), [versions]);

  /** Other revisions in the same project (for successor picker — labels are version IDs, values are revision UUIDs). */
  const successorCandidates = useMemo(() => {
    const sv = selectedVersion;
    if (!sv) return [];
    return versions
      .filter((v) => v.project_id === sv.project_id && v.id !== sv.id)
      .sort((a, b) => b.version_id.localeCompare(a.version_id, undefined, { numeric: true }));
  }, [versions, selectedVersion]);

  const handleCompareVersions = async () => {
    await runCompareBetween(compareVersion1Id, compareVersion2Id);
  };

  /** Deep link from the Changes tab: open the diff for the classified pair at a changelog pointer (CTG-3.2, #4476). */
  const handleOpenDiffFromChanges = async (baseId: string, headId: string, pointer: string) => {
    setCompareBaseTagId('');
    setCompareToTagId('');
    setCompareVersion1Id(baseId);
    setCompareVersion2Id(headId);
    setCompareFocusPointer(pointer);
    setActiveCompareTab('diff');
    setShowCompareDialog(true);
    await runCompareBetween(baseId, headId);
  };

  /**
   * Resolve a pending changelog deep link once the comparison is loaded: schema
   * pointers land on the expanded class row in "Schema Changes" (expansion turns
   * off list virtualization, so the row is in the DOM); everything else falls
   * back to the text diff tab.
   */
  useEffect(() => {
    if (!compareFocusPointer || !showCompareDialog || isLoadingComparison || diffResult.length === 0) {
      return;
    }
    const pointer = compareFocusPointer;
    setCompareFocusPointer(null);
    const stableId = stableIdForPointer(pointer);
    if (stableId && classDiffRows?.some((r) => r.stableId === stableId)) {
      setActiveCompareTab('summary');
      setClassDiffSearch('');
      setClassDiffShowUnchanged(true);
      setExpandedClassDiffId(stableId);
      window.setTimeout(() => {
        document
          .getElementById(`class-diff-row-${stableId}`)
          ?.scrollIntoView({ block: 'center' });
      }, 120);
    } else {
      setActiveCompareTab('diff');
    }
  }, [compareFocusPointer, showCompareDialog, isLoadingComparison, diffResult, classDiffRows]);

  const handleHistoryGraphCompareToParent = async (revisionId: string) => {
    const v = versions.find((x) => x.id === revisionId);
    if (!v?.parent_version_id?.trim()) {
      toast.info('This revision has no primary parent to compare against.');
      return;
    }
    setCompareVersion1Id(v.parent_version_id);
    setCompareVersion2Id(v.id);
    setShowCompareDialog(true);
    await runCompareBetween(v.parent_version_id, v.id);
  };

  /** Diff selected revision (base) → project head (current); closing the dialog leaves timeline filters intact (#2580). */
  const handleCompareWithCurrent = async (revisionId: string) => {
    const headId = headRevisionId;
    if (!headId) {
      toast.warning('No revisions loaded.');
      return;
    }
    if (revisionId === headId) {
      toast.info('This revision is already the project head (current).');
      return;
    }
    setCompareBaseTagId('');
    setCompareToTagId('');
    setCompareVersion1Id(revisionId);
    setCompareVersion2Id(headId);
    setActiveCompareTab('diff');
    setShowCompareDialog(true);
    await runCompareBetween(revisionId, headId);
  };

  const handleHistoryGraphViewSpec = async (revisionId: string) => {
    const v = versions.find((x) => x.id === revisionId);
    if (!v) return;
    await handleViewOpenApi(v);
  };

  const handleCompareDialogOpen = () => {
    setShowCompareDialog(true); setCompareVersion1Id(''); setCompareVersion2Id('');
    setCompareSpec1(''); setCompareSpec2(''); setCompareFormat('json');
    setDiffResult([]); setSchemaDiffSummary(null); setClassDiffRows(null);
    setCompareStoredChangelog(null); setCompareFocusPointer(null);
    setClassDiffSearch(''); setClassDiffShowUnchanged(true); setExpandedClassDiffId(null);
    setPropDrillShowAllByClass({});
    setClassListScrollTop(0); setDiffViewMode('overlay');
    setCompareBaseTagId(''); setCompareToTagId('');
    setCanvasCompareLeft(null);
    setCanvasCompareRight(null);
    setCanvasCompareDiff(null);
    setCanvasComparePairKey('');
    setCanvasCompareViewMode('split');
    setActiveCompareTab('diff');
  };

  const tagsByVersionId = useMemo(() => {
    const map = new Map<string, VersionTagRow[]>();
    for (const t of versionTags) {
      const list = map.get(t.version_id) ?? [];
      list.push(t);
      map.set(t.version_id, list);
    }
    return map;
  }, [versionTags]);

  const CLASS_DIFF_ROW_PX = 40;
  /** The class list's height until it has been measured (and in tests, where nothing is laid out). */
  const CLASS_DIFF_VIEWPORT_PX = 288;
  const CLASS_PROP_DRILL_LIMIT = 64;

  const mergeConflictRows = useMemo(
    () =>
      normalizeMergeConflictRows(
        mergePreviewData?.conflicts,
        mergePreviewData?.classification?.conflictPaths ?? []
      ),
    [mergePreviewData?.conflicts, mergePreviewData?.classification?.conflictPaths]
  );

  const mergePreviewMatchesBranches = useMemo(() => {
    if (!mergePreviewData?.previewSourceBranch || !mergePreviewData?.previewTargetBranch) return false;
    return (
      mergePreviewData.previewSourceBranch === mergeSourceBranch.trim() &&
      mergePreviewData.previewTargetBranch === mergeTargetBranch.trim()
    );
  }, [mergePreviewData, mergeSourceBranch, mergeTargetBranch]);

  const mergeHasEngineConflicts = Boolean(
    mergePreviewData?.classification && !mergePreviewData.classification.canAutoMerge
  );

  const filteredClassDiffRows = useMemo(() => {
    if (!classDiffRows) return [];
    let rows = classDiffRows;
    if (!classDiffShowUnchanged) rows = rows.filter((r) => r.status !== 'unchanged');
    const q = classDiffSearch.trim().toLowerCase();
    if (q) rows = rows.filter((r) => r.stableId.toLowerCase().includes(q));
    return rows;
  }, [classDiffRows, classDiffSearch, classDiffShowUnchanged]);

  useEffect(() => {
    setClassListScrollTop(0);
    if (classListScrollRef.current) {
      classListScrollRef.current.scrollTop = 0;
    }
  }, [classDiffSearch, classDiffShowUnchanged]);

  const classListVirtual = useMemo(() => {
    const overscan = 6;
    const total = filteredClassDiffRows.length;
    const start = Math.max(0, Math.floor(classListScrollTop / CLASS_DIFF_ROW_PX) - overscan);
    const end = Math.min(
      total,
      Math.ceil(
        (classListScrollTop + Math.max(classListViewportPx, CLASS_DIFF_VIEWPORT_PX)) / CLASS_DIFF_ROW_PX
      ) + overscan
    );
    return {
      visibleRows: filteredClassDiffRows.slice(start, end),
      padTop: start * CLASS_DIFF_ROW_PX,
      padBottom: Math.max(0, (total - end) * CLASS_DIFF_ROW_PX),
      total,
    };
  }, [filteredClassDiffRows, classListScrollTop, classListViewportPx]);

  /* Track the class list's height: it grows with the dialog, and the virtual window must
     cover all of it or the rows below the first 288 px would be blank. */
  const classListMounted = activeCompareTab === 'summary' && classDiffRows !== null;
  useEffect(() => {
    const el = classListScrollRef.current;
    if (!classListMounted || !el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => setClassListViewportPx(entry.contentRect.height));
    observer.observe(el);
    return () => observer.disconnect();
  }, [classListMounted]);

  /** Class-diff rows with at least one stored breaking entry (badges sourced from the stored classification, #4476). */
  const storedBreakingIds = useMemo(
    () => breakingStableIds(compareStoredChangelog?.changelog?.entries),
    [compareStoredChangelog],
  );

  const classDiffCounts = useMemo(() => {
    if (!classDiffRows) return null;
    return {
      added: classDiffRows.filter((r) => r.status === 'added').length,
      removed: classDiffRows.filter((r) => r.status === 'removed').length,
      modified: classDiffRows.filter((r) => r.status === 'modified').length,
      unchanged: classDiffRows.filter((r) => r.status === 'unchanged').length,
    };
  }, [classDiffRows]);

  const breakingChangesMarkdown = useMemo(() => {
    if (!schemaDiffSummary) return '';
    const vBase = versions.find((v) => v.id === compareVersion1Id);
    const vTo = versions.find((v) => v.id === compareVersion2Id);
    return generateBreakingChangesMarkdownFromSummary(schemaDiffSummary, {
      baseLabel: vBase ? `v${vBase.version_id} (base)` : 'base',
      targetLabel: vTo ? `v${vTo.version_id} (compare)` : 'target',
    });
  }, [schemaDiffSummary, compareVersion1Id, compareVersion2Id, versions]);

  const migrationGuideMarkdown = useMemo(() => {
    if (!schemaDiffSummary) return '';
    const vBase = versions.find((v) => v.id === compareVersion1Id);
    const vTo = versions.find((v) => v.id === compareVersion2Id);
    const hintSet = new Set<string>();
    for (const h of extractBreakingHintsFromChangelog(vBase?.changelog)) {
      hintSet.add(h);
    }
    for (const h of extractBreakingHintsFromChangelog(vTo?.changelog)) {
      hintSet.add(h);
    }
    return generateMigrationGuideMarkdownFromSummary(schemaDiffSummary, {
      baseLabel: vBase ? `v${vBase.version_id} (base)` : 'base',
      targetLabel: vTo ? `v${vTo.version_id} (compare)` : 'target',
      baseRevisionId: compareVersion1Id,
      targetRevisionId: compareVersion2Id,
      breakingHintsFromChangelog: [...hintSet].sort((a, b) => a.localeCompare(b)),
    });
  }, [schemaDiffSummary, compareVersion1Id, compareVersion2Id, versions]);

  /**
   * Open Edit version on the compare-to revision with a generated document appended to its
   * changelog, for the reader to review and save.
   *
   * The whole edit form is filled from that revision first. Setting only the fields the append
   * touches left the others holding the revision edited before: the save then wiped this
   * revision's sunset schedule, wrote another revision's onto it, or — after an admin had
   * opened a published revision — sent the metadata alone and dropped the changelog (#7859).
   *
   * @param markdown The generated Markdown to append.
   * @param copyInstead What to copy when the revision is archived: `doc` or `guide`.
   */
  const appendToCompareTargetChangelog = (markdown: string, copyInstead: 'doc' | 'guide') => {
    const vTo = versions.find((v) => v.id === compareVersion2Id);
    if (!vTo || !markdown.trim()) {
      toast.warning('Nothing to append');
      return;
    }
    if (vTo.published) {
      toast.warning('Cannot edit changelog on a published revision.');
      return;
    }
    if ((vTo.lifecycle ?? 'stable') === 'archived') {
      toast.warning(`Archived revisions cannot update changelog here. Copy the generated ${copyInstead} instead.`);
      return;
    }
    populateVersionEditForm(vTo);
    setChangeLog(appendToChangelog(vTo.changelog, markdown));
    setErrorMessage('');
    setShowSunsetScheduleDialog(false);
    setShowCompareDialog(false);
    setShowEditDialog(true);
    toast.success('Review changelog in Edit Version, then save.');
  };

  const appendBreakingDocToCompareTargetChangelog = () =>
    appendToCompareTargetChangelog(breakingChangesMarkdown, 'doc');

  const appendMigrationGuideToCompareTargetChangelog = () =>
    appendToCompareTargetChangelog(migrationGuideMarkdown, 'guide');

  const downloadMigrationGuideMarkdownFile = () => {
    const vBase = versions.find((v) => v.id === compareVersion1Id);
    const vTo = versions.find((v) => v.id === compareVersion2Id);
    const proj = projects.find((p) => p.id === selectedProjectId);
    const name = `migration-guide-${sanitizeFilenameSegment(proj?.name ?? 'project')}-${sanitizeFilenameSegment(vBase?.version_id ?? 'base')}-to-${sanitizeFilenameSegment(vTo?.version_id ?? 'target')}.md`;
    const blob = new Blob([migrationGuideMarkdown], { type: 'text/markdown;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    a.click();
    URL.revokeObjectURL(url);
    toast.success('Markdown downloaded');
  };

  const classDiffListRender = useMemo(() => {
    const hasVisibleExpandedClassDiff =
      expandedClassDiffId !== null &&
      filteredClassDiffRows.some((row) => row.stableId === expandedClassDiffId);
    const virtualize =
      !hasVisibleExpandedClassDiff && filteredClassDiffRows.length > 64;
    if (virtualize) {
      return {
        virtualize: true as const,
        rows: classListVirtual.visibleRows,
        padTop: classListVirtual.padTop,
        padBottom: classListVirtual.padBottom,
      };
    }
    return {
      virtualize: false as const,
      rows: filteredClassDiffRows,
      padTop: 0,
      padBottom: 0,
    };
  }, [expandedClassDiffId, filteredClassDiffRows, classListVirtual]);

  /** The revisions the lifecycle filter keeps; `versions` stays the whole project (#7859). */
  const lifecycleVersions = useMemo(
    () => filterVersionsByLifecycle(versions, lifecycleFilter) as Version[],
    [versions, lifecycleFilter]
  );

  const tagFilteredVersions = useMemo(() => {
    if (!historyTagFilter) return lifecycleVersions;
    const t = versionTags.find((x) => x.id === historyTagFilter);
    if (!t) return lifecycleVersions;
    return lifecycleVersions.filter((v) => v.id === t.version_id);
  }, [lifecycleVersions, versionTags, historyTagFilter]);

  const historyAuthorOptions = useMemo(() => {
    const byId = new Map<string, string>();
    for (const v of tagFilteredVersions) {
      if (!v.creator_id || byId.has(v.creator_id)) continue;
      const label =
        (v.creator_name && v.creator_name.trim()) ||
        (v.creator_email && v.creator_email.trim()) ||
        v.creator_id;
      byId.set(v.creator_id, label);
    }
    return Array.from(byId.entries())
      .map(([id, label]) => ({ id, label }))
      .sort((a, b) => a.label.localeCompare(b.label));
  }, [tagFilteredVersions]);

  const displayVersions = useMemo(() => {
    return tagFilteredVersions.filter((v) =>
      revisionMatchesHistoryFilters(v, historySearchQ, historyAuthorCreatorId, historyDateFrom, historyDateTo)
    );
  }, [tagFilteredVersions, historySearchQ, historyAuthorCreatorId, historyDateFrom, historyDateTo]);

  const tableDisplayVersions = useMemo(
    () => sortVersions(displayVersions, versionsSort),
    [displayVersions, versionsSort]
  );

  /** The quick chip narrows the sorted rows; its counts come from the rows before it. */
  const facetCounts = useMemo(() => versionFacetCounts(displayVersions), [displayVersions]);
  const visibleVersions = useMemo(
    () => tableDisplayVersions.filter((v) => matchesVersionFacet(v, versionFacet)),
    [tableDisplayVersions, versionFacet]
  );
  /* One page of revisions is drawn (RC6-H6, #6213); the page lives in the URL with the filters,
     which return it to 1. `dataTablePage` clamps a page the narrowed list no longer reaches. */
  const pagedVersions = useMemo(
    () => dataTablePage(visibleVersions, tableView.page, VERSIONS_PAGE_SIZE),
    [visibleVersions, tableView.page]
  );

  /** A header click, through the primitive's asc → desc → null cycle, kept to two states. */
  const handleVersionsSortChange = useCallback((next: DataTableSortState | null) => {
    setVersionsSort((current) => nextVersionsSort(current, next));
  }, []);

  const historyTimelineFiltersActive =
    historySearchQ.trim() !== '' || !!historyAuthorCreatorId || !!historyDateFrom || !!historyDateTo;

  const resetHistoryTimelineFilters = useCallback(() => {
    setTableFilters({ q: '', creatorId: '', createdAfter: '', createdBefore: '' });
  }, [setTableFilters]);

  useEffect(() => {
    setHistoryGraphWindowSize(DEFAULT_HISTORY_WINDOW);
  }, [selectedProjectId, historyTagFilter, lifecycleFilter, historySearchQ, historyAuthorCreatorId, historyDateFrom, historyDateTo]);

  /* An author who is not in the loaded list is dropped — but only once the list has landed,
     so a shared `?creatorId=` link is not cleared while its revisions are still in flight. */
  useEffect(() => {
    if (!versionsLoaded || versions.length === 0) return;
    if (historyAuthorCreatorId && !historyAuthorOptions.some((o) => o.id === historyAuthorCreatorId)) {
      setTableFilters({ creatorId: '' });
    }
  }, [versionsLoaded, versions.length, historyAuthorCreatorId, historyAuthorOptions, setTableFilters]);

  const handleCompareFormatChange = (newFormat: 'json' | 'yaml') => {
    setCompareFormat(newFormat);
    if (compareSpec1 && compareSpec2) {
      setDiffResult(diffCompareTexts(compareSpec1, compareSpec2, newFormat, compareIdentical));
    }
  };

  const handleLeftScroll = () => {
    if (isSyncingScroll.current || !leftPanelRef.current || !rightPanelRef.current) return;
    isSyncingScroll.current = true;
    rightPanelRef.current.scrollTop = leftPanelRef.current.scrollTop;
    requestAnimationFrame(() => { isSyncingScroll.current = false; });
  };

  const handleRightScroll = () => {
    if (isSyncingScroll.current || !leftPanelRef.current || !rightPanelRef.current) return;
    isSyncingScroll.current = true;
    leftPanelRef.current.scrollTop = rightPanelRef.current.scrollTop;
    requestAnimationFrame(() => { isSyncingScroll.current = false; });
  };

  /* Publish / unpublish / freeze: the creator or a tenant admin, holding `versions:publish`
     (freeze: `versions:edit`) — the same pair of checks apiome-rest makes (RC6-H5). */
  const canModify = (version: Version, permission = 'versions:publish') =>
    (version.creator_id === currentUserId || !!effectiveIsAdmin) && permissions.can(permission);

  const openBranchFromRevisionDialog = useCallback(
    (revisionId: string) => {
      const v = versions.find((x) => x.id === revisionId);
      if (!v) {
        toast.warning('Revision not found in the current list.');
        return;
      }
      setBranchFromVersionId(v.id);
      setBranchNameInput(suggestBranchNameFromRevision(v.shortMessage, v.version_id));
      setShowBranchDialog(true);
    },
    [versions]
  );

  // The branches load after the dialog opens: once they arrive, an untouched dialog moves its
  // default to the default branch's tip (COA-4.3a, #7126).
  useEffect(() => {
    if (!showCreateDialog || copySourceTouchedRef.current || versionBranches.length < 2) return;
    const start = defaultCopySource(versions, versionBranches);
    setCopySourceBranchKey(start.branchKey);
    setSourceVersionId(start.sourceVersionId);
  }, [showCreateDialog, versionBranches, versions]);

  /** The New version dialog's branch-tip pick: the key, and the tip it resolves to. */
  const handleCopySourceBranchKeyChange = (val: string) => {
    copySourceTouchedRef.current = true;
    setCopySourceBranchKey(val);
    if (val === 'blank') setSourceVersionId('');
    else if (val.startsWith('branch:')) {
      const bid = val.slice(7);
      const br = versionBranches.find((b) => b.id === bid);
      setSourceVersionId(br?.tip_version_id ?? '');
    }
  };

  /** Auto vs manual version id; auto re-derives the preview from the bump strategy. */
  const handleAutoGenerateChange = (isAuto: boolean) => {
    setAutoGenerate(isAuto);
    if (isAuto) setNextAutoVersion(calculateNextVersion(bumpStrategy));
  };

  /** Patch vs minor; the preview follows. */
  const handleBumpStrategyChange = (strategy: 'patch' | 'minor') => {
    setBumpStrategy(strategy);
    setNextAutoVersion(calculateNextVersion(strategy));
  };

  /**
   * A row action, from a hover button or the row menu (HIVE-6.2).
   *
   * Two ids are the table's own names for handlers this screen already has; every other id is
   * a `handleRowAction` case, unchanged.
   */
  const handleTableRowAction = (action: VersionRowMenuAction, version: Version) => {
    switch (action) {
      case 'compareWithCurrent':
        void handleCompareWithCurrent(version.id);
        return;
      case 'toggleLock':
        void handleToggleRevisionLock(version, !version.revisionLocked);
        return;
      default:
        void handleRowAction(action, version);
    }
  };

  const handleRowAction = async (action: string, version: Version) => {
    const isPublished = !!version.published;
    const canPub = !isPublished && canModify(version);
    const canUnpub = isPublished && canModify(version);
    switch (action) {
      case 'view': await handleViewOpenApi(version); break;
      // Export is version-scoped (MFX-6.5, #3859): an action on the viewed revision, never a
      // global nav item — a tenant may have hundreds of projects/versions.
      case 'export': setExportVersion(version); break;
      case 'upgradeOpenapi': setUpgradeVersion(version); break;
      case 'relationshipGraph': await handleShowRelationshipGraph(version); break;
      case 'heatmap': await handleShowHeatmap(version); break;
      case 'edit':
        if (!isPublished) handleEditClick(version);
        else if (effectiveIsAdmin) handleEditClick(version);
        else setErrorMessage('Cannot edit published version');
        break;
      case 'scheduleSunset':
        handleOpenSunsetSchedule(version);
        break;
      case 'publish':
        if (!isVersionPublishable(version)) {
          toast.warning('Library items cannot be published. Convert to OpenAPI to create a publishable project.');
        } else if (canPub) {
          handlePublishClick(version.id);
        } else {
          toast.warning('Only owner or admin can publish');
        }
        break;
      case 'unpublish': if (canUnpub) await handleUnpublish(version.id); else toast.warning('Only owner or admin can unpublish'); break;
      case 'freezeSchema': if (canModify(version, 'versions:edit')) await handleFreezeSchema(version); else toast.warning('Only owner or admin can freeze schema'); break;
      case 'delete':
        if (version.revisionLocked && !effectiveIsAdmin) {
          toast.warning('This revision is locked by policy; only a tenant admin can delete it.');
          break;
        }
        await handleDelete(version.id);
        break;
      case 'branchFrom':
        setBranchFromVersionId(version.id);
        setBranchNameInput(suggestBranchNameFromRevision(version.shortMessage, version.version_id));
        setShowBranchDialog(true);
        break;
      case 'forkToProject':
        if (otherProjects.length === 0) {
          toast.warning('Create another project in this tenant to fork into — forks are isolated copies in a different project.');
          break;
        }
        setForkFromVersionId(version.id);
        setForkTargetProjectId(otherProjects[0]?.id ?? '');
        setForkAutoGenerate(true);
        setForkVersionId('');
        setForkBumpStrategy('patch');
        setForkDescription(`Fork from v${version.version_id}`);
        setForkChangeLog('');
        setShowForkDialog(true);
        break;
      case 'tagFrom':
        setTagFromVersionId(version.id);
        setTagNameInput('');
        setTagMessageInput('');
        setTagChannelInput('');
        setTagImmutable(false);
        setTagProtected(false);
        setShowTagDialog(true);
        break;
      case 'rollbackBranch':
        if (versionBranches.length === 0) {
          toast.warning('Create a named branch first');
          break;
        }
        setRollbackTargetVersion(version);
        setRollbackBranchName(versionBranches[0]?.name ?? '');
        setRollbackPreview(null);
        setRollbackShortMessage('');
        setRollbackSkipCompat(false);
        setShowRollbackDialog(true);
        break;
    }
  };

  const handleCreateBranchSubmit = async () => {
    const name = branchNameInput.trim();
    if (!name || !branchFromVersionId || !selectedProjectId) {
      toast.warning('Enter a branch name');
      return;
    }
    setBranchSaving(true);
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-branches/from-revision`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ branchName: name, sourceRevisionId: branchFromVersionId }),
      });
      const d = await r.json();
      if (d.success && d.branch?.id && d.branch?.tip_version_id) {
        toast.success(`Branch "${name}" created`);
        setShowBranchDialog(false);
        await loadBranches();
        setCopySourceBranchKey(`branch:${d.branch.id}`);
        setSourceVersionId(d.branch.tip_version_id);
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            const panel = document.getElementById('ade-named-branches-panel');
            if (panel) panel.scrollIntoView({ behavior: scrollBehavior(), block: 'nearest' });
            else historyGraphSectionRef.current?.scrollIntoView({ behavior: scrollBehavior(), block: 'nearest' });
          });
        });
      } else {
        toast.error(typeof d.error === 'string' ? d.error : 'Could not create branch');
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not create branch');
    } finally {
      setBranchSaving(false);
    }
  };

  const handleForkSubmit = async () => {
    if (!forkFromVersionId || !forkTargetProjectId) {
      toast.warning('Choose a target project');
      return;
    }
    const notesCheck = validateVersionNotesClient(forkDescription, forkChangeLog);
    if (!notesCheck.ok) {
      toast.error(notesCheck.error);
      return;
    }
    if (!forkAutoGenerate && !forkVersionId.trim()) {
      toast.warning('Enter a version ID or enable auto-generate');
      return;
    }
    setForkSaving(true);
    try {
      const body: Record<string, string | undefined | null> = {
        targetProjectId: forkTargetProjectId,
        sourceRevisionId: forkFromVersionId,
        shortMessage: forkDescription.trim(),
        changelog: forkChangeLog.trim() || undefined,
      };
      if (!forkAutoGenerate) {
        body.versionId = forkVersionId.trim();
      } else {
        body.bumpStrategy = forkBumpStrategy;
      }
      const r = await fetch('/api/versions/fork', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const d = await r.json();
      if (d.success) {
        toast.success(`Fork created in ${projects.find((p) => p.id === forkTargetProjectId)?.name ?? 'target project'}`);
        setShowForkDialog(false);
        handleSelectedProjectChange(forkTargetProjectId);
      } else {
        toast.error(typeof d.error === 'string' ? d.error : 'Could not create fork');
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not create fork');
    } finally {
      setForkSaving(false);
    }
  };

  const handleCreateTagSubmit = async () => {
    const name = tagNameInput.trim();
    if (!name || !tagFromVersionId || !selectedProjectId) {
      toast.warning('Enter a tag name');
      return;
    }
    setTagSaving(true);
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-tags`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name,
          versionId: tagFromVersionId,
          message: tagMessageInput.trim() || undefined,
          channel: tagChannelInput.trim() || undefined,
          immutable: tagImmutable,
          ...(effectiveIsAdmin && tagProtected ? { protected: true } : {}),
        }),
      });
      const d = await r.json();
      if (d.success) {
        toast.success(`Tag "${name}" created`);
        setShowTagDialog(false);
        await loadVersionTags();
      } else {
        toast.error(d.error || 'Could not create tag');
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not create tag');
    } finally {
      setTagSaving(false);
    }
  };

  const handleDeleteTag = async (tagId: string) => {
    if (!selectedProjectId) return;
    const ok = await confirmDialog({
      title: 'Delete tag',
      message: 'Remove this named tag? Version rows are not deleted.',
      variant: 'danger',
      confirmLabel: 'Delete',
      cancelLabel: 'Cancel',
    });
    if (!ok) return;
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-tags/${tagId}`, {
        method: 'DELETE',
      });
      const d = await r.json();
      if (d.success) {
        toast.success('Tag removed');
        if (historyTagFilter === tagId) setHistoryTagFilter('');
        await loadVersionTags();
      } else {
        toast.error(d.error || 'Could not delete tag');
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not delete tag');
    }
  };

  const handleDeleteBranch = async (branchId: string) => {
    if (!selectedProjectId) return;
    const ok = await confirmDialog({
      title: 'Delete branch',
      message: 'Remove this named branch? The version records are not deleted.',
      variant: 'danger',
      confirmLabel: 'Delete',
      cancelLabel: 'Cancel',
    });
    if (!ok) return;
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-branches/${branchId}`, {
        method: 'DELETE',
      });
      const d = await r.json();
      if (d.success) {
        toast.success('Branch removed');
        await loadBranches();
      } else {
        toast.error(d.error || 'Could not delete branch');
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not delete branch');
    }
  };

  const handleToggleBranchProtection = async (branchId: string, nextProtected: boolean) => {
    if (!selectedProjectId || !effectiveIsAdmin) return;
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-branches/${branchId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protected: nextProtected }),
      });
      const d = await r.json();
      if (d.success) {
        toast.success(nextProtected ? 'Branch is now protected' : 'Branch protection removed');
        await loadBranches();
      } else {
        toast.error(d.error || 'Could not update branch protection');
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not update branch');
    }
  };

  const handleToggleTagProtection = async (tagId: string, nextProtected: boolean) => {
    if (!selectedProjectId || !effectiveIsAdmin) return;
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-tags/${tagId}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ protected: nextProtected }),
      });
      const d = await r.json();
      if (d.success) {
        toast.success(nextProtected ? 'Tag is now protected' : 'Tag protection removed');
        await loadVersionTags();
      } else {
        toast.error(d.error || 'Could not update tag protection');
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not update tag');
    }
  };

  const handleToggleRevisionLock = async (version: Version, nextLocked: boolean) => {
    if (!selectedProjectId || !effectiveIsAdmin) return;
    try {
      const r = await fetch(
        `/api/projects/${selectedProjectId}/versions/${version.id}/revision-lock`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ revisionLocked: nextLocked }),
        }
      );
      const d = await r.json();
      if (d.success) {
        toast.success(nextLocked ? 'Revision locked against deletion' : 'Revision lock removed');
        await loadVersions();
      } else {
        toast.error(d.error || 'Could not update revision lock');
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Could not update lock');
    }
  };

  const runMergePreview = async () => {
    if (!selectedProjectId || !mergeSourceBranch.trim() || !mergeTargetBranch.trim()) {
      toast.warning('Select source and target branch names');
      return;
    }
    if (mergeSourceBranch.trim() === mergeTargetBranch.trim()) {
      toast.warning('Source and target must be different branches');
      return;
    }
    setMergePreviewLoading(true);
    setMergePreviewData(null);
    setMergeCompat(null);
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-branches/merge-preview`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sourceBranchName: mergeSourceBranch.trim(),
          targetBranchName: mergeTargetBranch.trim(),
        }),
      });
      const d = await r.json();
      if (d.success) {
        setMergePreviewData({
          classification: d.classification,
          sourceTipVersionId: d.sourceTipVersionId,
          targetTipVersionId: d.targetTipVersionId,
          mergeBaseVersionId: d.mergeBaseVersionId ?? null,
          conflicts: Array.isArray(d.conflicts) ? d.conflicts : undefined,
          previewSourceBranch: mergeSourceBranch.trim(),
          previewTargetBranch: mergeTargetBranch.trim(),
        });
        if (!d.classification?.canAutoMerge) {
          toast.info('Merge preview: conflicts detected — this merge cannot be applied here.');
        }
        const targetTip = typeof d.targetTipVersionId === 'string' ? d.targetTipVersionId : '';
        const sourceTip = typeof d.sourceTipVersionId === 'string' ? d.sourceTipVersionId : '';
        if (targetTip && sourceTip) {
          setMergeCompatLoading(true);
          try {
            const cr = await fetch(`/api/projects/${selectedProjectId}/compatibility`, {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                baseRevisionId: targetTip,
                headRevisionId: sourceTip,
              }),
            });
            const cd = await cr.json();
            if (cr.ok && cd.success === true && typeof cd.overall === 'string') {
              const rh =
                cd.ruleHits && typeof cd.ruleHits === 'object' && !Array.isArray(cd.ruleHits)
                  ? (cd.ruleHits as Record<string, number>)
                  : undefined;
              setMergeCompat({
                overall: cd.overall,
                findings: Array.isArray(cd.findings) ? cd.findings : [],
                breakingChangeDocumentationIssueUrl: cd.breakingChangeDocumentationIssueUrl ?? null,
                tenantCompatGateActive: Boolean(cd.tenantCompatGateActive),
                mergeBlockedByCompatGate: Boolean(cd.mergeBlockedByCompatGate),
                ruleHits: rh,
              });
            } else {
              setMergeCompat(null);
            }
          } catch {
            setMergeCompat(null);
          } finally {
            setMergeCompatLoading(false);
          }
        }
      } else {
        toast.error(d.error || 'Preview failed');
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Preview failed');
    } finally {
      setMergePreviewLoading(false);
    }
  };

  const runMergeApply = async () => {
    if (!selectedProjectId || !mergeSourceBranch.trim() || !mergeTargetBranch.trim()) {
      toast.warning('Select source and target branch names');
      return;
    }
    if (mergeSourceBranch.trim() === mergeTargetBranch.trim()) {
      toast.warning('Source and target must be different branches');
      return;
    }
    if (!mergePreviewMatchesBranches) {
      toast.warning('Run Preview merge for the current source and target branches before applying.');
      return;
    }
    if (mergeHasEngineConflicts) {
      toast.warning('Merge preview reported conflicts. Change one branch so the paths no longer conflict, then preview again.');
      return;
    }
    const target = versionBranches.find((b) => b.name === mergeTargetBranch.trim());
    if (!target) {
      toast.error('Target branch not found in list — refresh branches');
      return;
    }
    const skipCompatGateOverride =
      Boolean(mergeCompat?.mergeBlockedByCompatGate) &&
      effectiveIsAdmin &&
      mergeCompatGateOverride &&
      mergeCompatGateOverrideReason.trim().length > 0;

    setMergeApplyLoading(true);
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-branches/merge`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          sourceBranchName: mergeSourceBranch.trim(),
          targetBranchName: mergeTargetBranch.trim(),
          baseRevisionId: target.tip_version_id,
          ...(skipCompatGateOverride
            ? {
                skipCompatGate: true,
                compatGateOverrideReason: mergeCompatGateOverrideReason.trim(),
              }
            : {}),
        }),
      });
      const d = await r.json();
      if (d.success) {
        toast.success(`Merged into ${mergeTargetBranch.trim()} — new version ${d.version?.version_id ?? ''}`);
        setShowMergeDialog(false);
        setMergePreviewData(null);
        clearPushConflict();
        await loadVersions();
        await loadBranches();
      } else {
        const err = typeof d.detail === 'object' && d.detail !== null ? d.detail : d;
        const code = typeof err === 'object' && err && 'code' in err ? (err as { code?: string }).code : undefined;
        const reason = typeof err === 'object' && err && 'reason' in err ? (err as { reason?: string }).reason : undefined;
        const conflictPaths =
          typeof err === 'object' && err && 'conflictPaths' in err
            ? (err as { conflictPaths?: string[] }).conflictPaths
            : undefined;
        const unresolvedCount =
          typeof err === 'object' && err && 'unresolvedCount' in err
            ? Number((err as { unresolvedCount?: unknown }).unresolvedCount)
            : NaN;
        const n =
          Number.isFinite(unresolvedCount) && unresolvedCount >= 0
            ? unresolvedCount
            : (conflictPaths?.length ?? 0);
        if (
          r.status === 409 &&
          (code === 'MERGE_CONFLICT' ||
            code === 'MERGE_UNRESOLVED_CONFLICTS' ||
            code === 'MERGE_BLEND')
        ) {
          toast.error(
            n > 0
              ? `Merge blocked: ${n} unresolved conflict(s). Resolve all conflicts before applying.`
              : 'Merge blocked: unresolved conflicts. Resolve all conflicts before applying.'
          );
          const paths = conflictPaths ?? [];
          const conflictKind = reason === 'MERGE_CONFLICT' ? 'threeWay' : reason === 'MERGE_BLEND' ? 'blend' : 'twoWay';
          setMergePreviewData((prev) => ({
            ...(prev ?? {}),
            classification: {
              canAutoMerge: false,
              conflictPaths: paths,
              addedSchemaNames: prev?.classification?.addedSchemaNames ?? [],
            },
            conflicts: paths.map((p) => ({ path: p, kinds: [conflictKind] })),
            previewSourceBranch: prev?.previewSourceBranch ?? mergeSourceBranch.trim(),
            previewTargetBranch: prev?.previewTargetBranch ?? mergeTargetBranch.trim(),
          }));
        } else {
          const msg =
            typeof err === 'object' && err && 'message' in err
              ? String((err as { message?: string }).message)
              : typeof d.error === 'string'
                ? d.error
                : 'Merge failed';
          toast.error(msg);
        }
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Merge failed');
    } finally {
      setMergeApplyLoading(false);
    }
  };

  const runRollbackPreview = async () => {
    if (!selectedProjectId || !rollbackTargetVersion || !rollbackBranchName.trim()) {
      toast.warning('Choose a branch');
      return;
    }
    setRollbackPreviewLoading(true);
    setRollbackPreview(null);
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-branches/rollback-preview`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          branchName: rollbackBranchName.trim(),
          targetRevisionId: rollbackTargetVersion.id,
        }),
      });
      const d = await r.json();
      if (d.success) {
        const rawImpact = d.impactSummary as Record<string, unknown> | undefined;
        const impactSummary =
          rawImpact && typeof rawImpact === 'object'
            ? {
                added: Number(rawImpact.added) || 0,
                removed: Number(rawImpact.removed) || 0,
                modified: Number(rawImpact.modified) || 0,
                unchanged: Number(rawImpact.unchanged) || 0,
                changedEntityCount: Number(rawImpact.changedEntityCount) || 0,
              }
            : undefined;
        setRollbackPreview({
          branchTipRevisionId: typeof d.branchTipRevisionId === 'string' ? d.branchTipRevisionId : undefined,
          compatOverall: typeof d.compatOverall === 'string' ? d.compatOverall : undefined,
          findings: Array.isArray(d.findings) ? d.findings : [],
          deprecationWarnings: Array.isArray(d.deprecationWarnings) ? d.deprecationWarnings : [],
          rollbackBlockedByCompatGate: Boolean(d.rollbackBlockedByCompatGate),
          breakingChangeDocumentationIssueUrl:
            typeof d.breakingChangeDocumentationIssueUrl === 'string' ? d.breakingChangeDocumentationIssueUrl : null,
          ...(impactSummary ? { impactSummary } : {}),
        });
        setRollbackSkipCompat(false);
      } else {
        const msg = (() => {
          if (typeof d.detail === 'string') return d.detail;
          const detail = d.detail as Record<string, unknown> | null | undefined;
          if (detail && typeof detail.message === 'string') return detail.message;
          if (typeof d.error === 'string') return d.error;
          return 'Preview failed';
        })();
        toast.error(msg);
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Preview failed');
    } finally {
      setRollbackPreviewLoading(false);
    }
  };

  const runRollbackApply = async () => {
    if (!selectedProjectId || !rollbackTargetVersion || !rollbackBranchName.trim() || !rollbackPreview?.branchTipRevisionId) {
      toast.warning('Run preview first');
      return;
    }
    const overall = rollbackPreview.compatOverall ?? 'unknown';
    if (rollbackPreview.rollbackBlockedByCompatGate) {
      toast.error('Project policy blocks rollback when compatibility is not safe');
      return;
    }
    if (overall !== 'safe' && !rollbackSkipCompat) {
      toast.warning('Acknowledge compatibility risk using the checkbox below');
      return;
    }
    setRollbackApplyLoading(true);
    try {
      const r = await fetch(`/api/projects/${selectedProjectId}/version-branches/rollback`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          branchName: rollbackBranchName.trim(),
          targetRevisionId: rollbackTargetVersion.id,
          baseRevisionId: rollbackPreview.branchTipRevisionId,
          skipCompatWarning: overall !== 'safe',
          ...(rollbackShortMessage.trim() ? { shortMessage: rollbackShortMessage.trim() } : {}),
        }),
      });
      const d = await r.json();
      if (d.success) {
        toast.success(`Rollback complete — new revision v${d.version?.version_id ?? ''}`);
        setShowRollbackConfirmAlert(false);
        setShowRollbackDialog(false);
        setRollbackPreview(null);
        setRollbackTargetVersion(null);
        await loadVersions();
        await loadBranches();
      } else {
        const err = d.detail;
        const msg =
          typeof err === 'object' && err !== null && 'message' in err
            ? String((err as { message?: string }).message)
            : typeof d.error === 'string'
              ? d.error
              : 'Rollback failed';
        toast.error(msg);
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : 'Rollback failed');
    } finally {
      setRollbackApplyLoading(false);
    }
  };

  const showChangeReportTab = changeReportUiEnabled && Boolean(selectedProjectId);
  /** Stored classified changelogs (CTG-3.2, #4476) — available for any selected project, no feature flag. */
  const showChangesTab = Boolean(selectedProjectId);
  /** Stored overlay chains (GVM-4.3, #5878): every project's revisions can carry one. */
  const showOverlaysTab = Boolean(selectedProjectId);
  /** External $refs, their last fetch and the document's cycles (COA-2.8, #7051): every project. */
  const showReferencesTab = Boolean(selectedProjectId);
  /** Schema Test Bench (IXH-5.3, #5115) — addresses schemas by project slug, so it needs one. */
  const showTestBenchTab = Boolean(selectedProjectId && selectedProject?.slug);
  /** Conversion provenance history (CPDO-3.3, #4803): the tab exists only when this project was
      actually produced by a conversion, so the list itself gates visibility. A fetch error hides
      the tab silently — absence is this page's pre-CPDO-3.3 status quo, not an error state. */
  const conversionHistory = useConversionHistory(
    Boolean(selectedProjectId),
    useMemo(
      () => (selectedProjectId ? { kind: 'project' as const, projectId: selectedProjectId } : null),
      [selectedProjectId],
    ),
  );
  const showConversionTab = conversionHistory.rows.length > 0;
  /** Every project has a Discussion tab (COL-1.3, #4515); its count is the unresolved-thread total. */
  const showDiscussionTab = Boolean(selectedProjectId);
  const [discussionUnresolved, setDiscussionUnresolved] = useProjectUnresolvedTotal(selectedProjectId);
  /** Where a thread's "open in Studio" link points; null when the suite is not configured. */
  const studioWorkspaceRoute = useMemo(() => getStudioWorkspaceRoute(), []);
  /** Branch / merge-request workflow (COL-4.3, #4527) — a git-like surface, so behind its flag. */
  const showMergeRequestsTab = Boolean(selectedProjectId) && GITLIKE.enabled;
  /** Every project has a Repository tab (GNC-2.1, #4737): a draft is bound to a branch from there. */
  const showRepositoryTab = Boolean(selectedProjectId);
  /** Every project has a Sources tab (REPO-5.7, #2792): its contributing repositories and provenance. */
  const showSourcesTab = Boolean(selectedProjectId);
  /**
   * Every project has a Dependencies tab (CDG-3.4, #5969): its edges in the catalog graph — once
   * the dependency graph is released (lib/feature-release.ts).
   */
  const showDependenciesTab = Boolean(selectedProjectId) && isFeatureReleased('dependency-graph');
  /**
   * A project whose HEAD revision holds Arazzo workflows has a Workflows tab (COA-1.3, #7039): its
   * workflows as steps, inputs, outputs and a step graph.
   */
  const workflowCount = useArazzoWorkflowCount(selectedProjectId ? headRevisionId : null);
  const showWorkflowsTab = Boolean(selectedProjectId) && workflowCount > 0;
  /** The tab actually rendered: falls back to the timeline when the selected tab's surface is unavailable. */
  const effectiveMainTab =
    (versionsMainTab === 'repository' && !showRepositoryTab) ||
    (versionsMainTab === 'sources' && !showSourcesTab) ||
    (versionsMainTab === 'dependencies' && !showDependenciesTab) ||
    (versionsMainTab === 'discussion' && !showDiscussionTab) ||
    (versionsMainTab === 'merge-requests' && !showMergeRequestsTab) ||
    (versionsMainTab === 'change-report' && !showChangeReportTab) ||
    (versionsMainTab === 'changes' && !showChangesTab) ||
    (versionsMainTab === 'overlays' && !showOverlaysTab) ||
    (versionsMainTab === 'references' && !showReferencesTab) ||
    (versionsMainTab === 'workflows' && !showWorkflowsTab) ||
    (versionsMainTab === 'test-bench' && !showTestBenchTab) ||
    (versionsMainTab === 'conversion' && !showConversionTab)
      ? 'timeline'
      : versionsMainTab;

  // ---- the page (HIVE-6.2, #5313) -----------------------------------------------------------
  //
  // Everything above this line is the screen as it was: its state, its reads and its writes.
  // Everything below is the Hive skin — `Page` / `PageHeader` / `PageBody`, the components in
  // `components/ade/versions`, and the compare / merge / branch / tag / fork / rollback dialogs
  // that HIVE-6.3 (#5314) will re-skin in their turn.

  /**
   * Copy an absolute link to the selected project's Versions page (HIVE-11.3, #5599) — the
   * ⋯ menu's last row and ⌘⇧C.
   */
  const copyProjectLink = useCallback(() => {
    if (!selectedProjectId) return;
    const link = projectVersionsLink(window.location.origin, selectedProjectId);
    navigator.clipboard.writeText(link).then(
      () => toast.success('Link copied'),
      () => toast.error('Could not copy the link — copy it from the address bar instead')
    );
  }, [selectedProjectId]);

  const copyLinkShortcuts = useMemo<ShortcutBinding[]>(
    () => [
      {
        ...COPY_PROJECT_LINK_SHORTCUT,
        run: copyProjectLink,
        disabledReason: selectedProjectId ? undefined : NEEDS_PROJECT,
      },
    ],
    [copyProjectLink, selectedProjectId]
  );
  useShortcuts(copyLinkShortcuts);

  const breadcrumb = [
    { label: 'Home', href: HOME_ROUTE },
    { label: 'Build' },
    { label: 'Projects', href: PROJECTS_ROUTE },
    { label: selectedProject?.name ?? 'Versions' },
  ];

  const pageDescription = (
    <>
      Revisions and releases for this project ·{' '}
      <Link href={SUNSET_TIMELINE_ROUTE} className="ver-desc-link">
        Sunset timeline (EOL schedule)
      </Link>
    </>
  );

  if (!session) {
    return (
      <Page>
        <PageHeader breadcrumb={breadcrumb} title="Versions" description={pageDescription} />
        <PageBody>
          <LoadingState minHeightClassName="min-h-[13.75rem]" message="Loading versions..." />
        </PageBody>
      </Page>
    );
  }

  if (!currentTenantId) {
    return (
      <Page>
        <PageHeader breadcrumb={breadcrumb} title="Versions" description={pageDescription} />
        <PageBody>
          <GatedState description="Versions are scoped to one workspace. Please select a tenant before managing versions." />
        </PageBody>
      </Page>
    );
  }

  if (!projectsLoaded) {
    return (
      <Page>
        <PageHeader breadcrumb={breadcrumb} title="Versions" description={pageDescription} />
        <PageBody>
          <LoadingState
            minHeightClassName="min-h-[13.75rem]"
            message="Loading projects…"
            data-testid="versions-projects-loading"
          />
        </PageBody>
      </Page>
    );
  }

  if (projectsError) {
    return (
      <Page>
        <PageHeader breadcrumb={breadcrumb} title="Versions" description={pageDescription} />
        <PageBody>
          <ErrorState
            title="Couldn't load your projects"
            description={projectsError}
            onRetry={() => void loadProjects()}
            data-testid="versions-projects-error"
          />
        </PageBody>
      </Page>
    );
  }

  if (projects.length === 0) {
    return (
      <Page>
        <PageHeader breadcrumb={breadcrumb} title="Versions" description={pageDescription} />
        <PageBody>
          <EmptyState
            icon={<Package />}
            title="No projects yet"
            description="Create a project before managing versions."
            data-testid="versions-no-projects"
            action={
              <Button asChild>
                <Link href={PROJECTS_ROUTE}>Go to Projects</Link>
              </Button>
            }
          />
        </PageBody>
      </Page>
    );
  }

  const publishedCount = versions.filter((v) => v.published).length;
  const viewingProject = viewingVersion
    ? projects.find((p) => p.id === viewingVersion.project_id)
    : undefined;
  const publishVersion = publishVersionId
    ? (versions.find((v) => v.id === publishVersionId) ?? null)
    : null;
  const lastPublished = lastPublishedVersion(versions);
  const projectPublishable = isProjectPublishable(selectedProject);
  // A failed read is not "No versions yet": the table draws its error state instead (RC6-H3).
  const noVersionsYet = versionsLoaded && !versionsError && versions.length === 0;

  const headerBadges = (
    <span className="ver-header__badges">
      {selectedProject && projectPublishable ? <FormatPill format="openapi" /> : null}
      {headBadge ? (
        <Badge status={headBadge.status} dot title={headBadge.title} data-testid="versions-head-badge">
          {headBadge.label}
        </Badge>
      ) : null}
      {headQuality ? (
        <Badge
          variant={gradeBand(headQuality.grade).tone}
          title="Stored quality score of the head revision (#5259)"
          data-testid="versions-head-quality"
        >
          <ShieldCheck aria-hidden />
          {headQuality.label}
        </Badge>
      ) : null}
    </span>
  );

  /* HIVE-11.3 (#5599): Compare · Import · ⋯ · New version. The project switcher is the
     breadcrumb's last step; Merge branches, Sunset timeline, Published surface, Export studio
     and Copy link live in the ⋯ menu (`versionsHeader.tsx`). */
  const headerActions = (
    <>
      <Button
        variant="outline"
        onClick={handleCompareDialogOpen}
        disabled={!selectedProjectId || versions.length < 2}
        title="Compare two revisions (needs at least 2 versions)"
        data-testid="versions-compare-button"
      >
        <GitCompareArrows aria-hidden />
        Compare
      </Button>
      {/* Import (#5260): start an import here instead of backtracking to Projects. */}
      {importControl !== 'hidden' ? (
        <Button
          variant="outline"
          data-testid="versions-import-button"
          onClick={() => setShowImportDialog(true)}
          disabled={!currentUserId || importControl === 'disabled'}
          title={
            currentUserId
              ? 'Import a specification into a new project'
              : 'Your session is still resolving — try again in a moment'
          }
        >
          <Upload aria-hidden />
          Import
        </Button>
      ) : null}
    </>
  );

  const headerOverflow = {
    heading: VERSIONS_OVERFLOW_HEADING,
    items: versionsOverflowItems({
      gitlike: GITLIKE,
      projectId: selectedProjectId || null,
      branchCount: versionBranches.length,
      exportStudioReleased: isFeatureReleased('export-studio'),
      projectName: selectedProject?.name ?? null,
      headRevisionId,
      onOpenMerge: handleVersionsOpenMerge,
      onCopyLink: copyProjectLink,
    }),
  };

  const headerPrimaryAction = cutControl === 'hidden' ? null : (
    <Button
      onClick={handleNewVersionClick}
      disabled={!selectedProjectId || cutControl === 'disabled'}
      title="Start a new version (fresh release line, defaults to a minor bump)"
      data-testid="versions-new-button"
    >
      <GitFork aria-hidden />
      New version
    </Button>
  );

  /* Catalog items stay excluded (#4587): `selectableProjects` only adds one back while it is
     the deep-linked selection. */
  const crumbSwitcher = selectedProject ? (
    <BreadcrumbSwitcher
      label={selectedProject.name}
      items={versionsSwitcherItems(selectableProjects)}
      currentId={selectedProjectId || null}
      onSelect={handleSelectedProjectChange}
      triggerTitle="Switch project"
      menuLabel="Projects"
      searchLabel="Jump to project"
      searchPlaceholder="Jump to project…"
      emptyLabel="No matching projects"
      footer={{ label: 'All projects', href: ALL_PROJECTS_ROUTE, icon: <ALL_PROJECTS_ICON aria-hidden /> }}
      testId="versions-project-switch"
    />
  ) : undefined;

  /* A hand-built strip on the shared tab classes rather than `ui/Tabs`: Radix's `Tabs.Root`
     is one element that would have to wrap the header *and* the body, and `.page` is a flex
     column whose two children are exactly those two. The ids and copy are the screen's own.
     The strip never wraps (#6263): a second row of tabs pushed the first revision past the
     Versions first-row budget, so tabs that do not fit scroll sideways instead. */
  const headerTabs = selectedProjectId ? (
    <div
      ref={headerTabsOverflowRef}
      role="tablist"
      aria-label="Versions main view"
      className={cn(tabListClass('underline', { scroll: true }), 'overflow-fade')}
      data-testid="versions-main-tab"
    >
      <button
        type="button"
        role="tab"
        aria-selected={effectiveMainTab === 'timeline'}
        data-testid="versions-tab-timeline"
        className={tabTriggerClass({ active: effectiveMainTab === 'timeline' })}
        onClick={() => setVersionsMainTab('timeline')}
      >
        <ScrollText className="ver-tab-glyph" aria-hidden />
        Timeline
        <span className={TAB_COUNT_CLASS}>{versions.length}</span>
      </button>
      {showChangesTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'changes'}
          data-testid="versions-tab-changes"
          className={tabTriggerClass({ active: effectiveMainTab === 'changes' })}
          onClick={() => setVersionsMainTab('changes')}
        >
          <GitCompareArrows className="ver-tab-glyph" aria-hidden />
          Changes
          <span className={TAB_COUNT_CLASS}>{publishedCount}</span>
        </button>
      ) : null}
      {showChangeReportTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'change-report'}
          data-testid="versions-tab-change-report"
          className={tabTriggerClass({ active: effectiveMainTab === 'change-report' })}
          onClick={() => setVersionsMainTab('change-report')}
        >
          <FileText className="ver-tab-glyph" aria-hidden />
          Change report
          {GITLIKE.marked ? <GitlikeFlag enabled /> : null}
        </button>
      ) : GITLIKE.visible && !GITLIKE.flagOn && CHANGE_REPORT_ENV_ALLOWED ? (
        /* Compiled but hidden: the tab is drawn inert, and its title says why (HIVE-13.1). */
        <button
          type="button"
          role="tab"
          aria-selected={false}
          disabled
          title={GITLIKE_FLAG_TITLE}
          data-testid="versions-tab-change-report"
          className={tabTriggerClass({ active: false, disabled: true })}
        >
          <FileText className="ver-tab-glyph" aria-hidden />
          Change report
        </button>
      ) : null}
      {showOverlaysTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'overlays'}
          data-testid="versions-tab-overlays"
          className={tabTriggerClass({ active: effectiveMainTab === 'overlays' })}
          onClick={() => setVersionsMainTab('overlays')}
        >
          <Layers className="ver-tab-glyph" aria-hidden />
          Overlays
        </button>
      ) : null}
      {showReferencesTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'references'}
          data-testid="versions-tab-references"
          className={tabTriggerClass({ active: effectiveMainTab === 'references' })}
          onClick={() => setVersionsMainTab('references')}
        >
          <Link2 className="ver-tab-glyph" aria-hidden />
          References
        </button>
      ) : null}
      {showTestBenchTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'test-bench'}
          data-testid="versions-tab-test-bench"
          className={tabTriggerClass({ active: effectiveMainTab === 'test-bench' })}
          onClick={() => setVersionsMainTab('test-bench')}
        >
          <FlaskConical className="ver-tab-glyph" aria-hidden />
          Test bench
          {/* IXH-5.7: appears only when a saved test suite's newest run regressed. */}
          {selectedProject?.slug ? (
            <SuiteRegressionBadge surface="project" artifact={selectedProject.slug} />
          ) : null}
        </button>
      ) : null}
      {showConversionTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'conversion'}
          data-testid="versions-tab-conversion"
          className={tabTriggerClass({ active: effectiveMainTab === 'conversion' })}
          title="Only when the project was produced by an API Library conversion"
          onClick={() => setVersionsMainTab('conversion')}
        >
          <History className="ver-tab-glyph" aria-hidden />
          Conversion
        </button>
      ) : null}
      {showDiscussionTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'discussion'}
          data-testid="versions-tab-discussion"
          className={tabTriggerClass({ active: effectiveMainTab === 'discussion' })}
          title={
            discussionUnresolved
              ? `${discussionUnresolved} unresolved comment thread${discussionUnresolved === 1 ? '' : 's'}`
              : 'Comment threads on this project'
          }
          onClick={() => setVersionsMainTab('discussion')}
        >
          <MessagesSquare className="ver-tab-glyph" aria-hidden />
          Discussion
          {/* COL-1.3: the unresolved total, drawn only when there is something to resolve. */}
          {discussionUnresolved ? (
            <span className={TAB_COUNT_CLASS} data-testid="versions-tab-discussion-count">
              {discussionUnresolved}
            </span>
          ) : null}
        </button>
      ) : null}
      {showMergeRequestsTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'merge-requests'}
          data-testid="versions-tab-merge-requests"
          className={tabTriggerClass({ active: effectiveMainTab === 'merge-requests' })}
          title="Draft branches and their merge requests"
          onClick={() => setVersionsMainTab('merge-requests')}
        >
          <GitPullRequestArrow className="ver-tab-glyph" aria-hidden />
          Merge requests
          {GITLIKE.marked ? <GitlikeFlag enabled /> : null}
        </button>
      ) : selectedProjectId && GITLIKE.visible && !GITLIKE.flagOn ? (
        /* Compiled but hidden: the tab is drawn inert, and its title says why (HIVE-13.1). */
        <button
          type="button"
          role="tab"
          aria-selected={false}
          disabled
          title={GITLIKE_FLAG_TITLE}
          data-testid="versions-tab-merge-requests"
          className={tabTriggerClass({ active: false, disabled: true })}
        >
          <GitPullRequestArrow className="ver-tab-glyph" aria-hidden />
          Merge requests
        </button>
      ) : null}
      {showRepositoryTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'repository'}
          data-testid="versions-tab-repository"
          className={tabTriggerClass({ active: effectiveMainTab === 'repository' })}
          title="Bind a draft version to a repository branch and source path"
          onClick={() => setVersionsMainTab('repository')}
        >
          <GitBranch className="ver-tab-glyph" aria-hidden />
          Repository
        </button>
      ) : null}
      {showSourcesTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'sources'}
          data-testid="versions-tab-sources"
          className={tabTriggerClass({ active: effectiveMainTab === 'sources' })}
          title="Which repositories contribute to this project, and where each class and path came from"
          onClick={() => setVersionsMainTab('sources')}
        >
          <GitMerge className="ver-tab-glyph" aria-hidden />
          Sources
        </button>
      ) : null}
      {showDependenciesTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'dependencies'}
          data-testid="versions-tab-dependencies"
          className={tabTriggerClass({ active: effectiveMainTab === 'dependencies' })}
          title="What this project depends on, and what depends on it"
          onClick={() => setVersionsMainTab('dependencies')}
        >
          <Network className="ver-tab-glyph" aria-hidden />
          Dependencies
        </button>
      ) : null}
      {showWorkflowsTab ? (
        <button
          type="button"
          role="tab"
          aria-selected={effectiveMainTab === 'workflows'}
          data-testid="versions-tab-workflows"
          className={tabTriggerClass({ active: effectiveMainTab === 'workflows' })}
          title="The Arazzo workflows in the HEAD revision, as steps and a step graph"
          onClick={() => setVersionsMainTab('workflows')}
        >
          <Workflow className="ver-tab-glyph" aria-hidden />
          Workflows
          <span className={TAB_COUNT_CLASS}>{workflowCount}</span>
        </button>
      ) : null}
    </div>
  ) : undefined;

  /* One toolbar for the table (HIVE-11.4, #5600): search · lifecycle · Any time · All
     authors · history tag · state chips · Clear filters (n) · sort. It replaces the Timeline
     card that used to sit above the table. */
  const tableToolbar = (
    <DataTableToolbar className="ver-toolbar" data-testid="versions-table-toolbar">
      <VersionsSearchField value={historySearchQ} onChange={(q) => setTableFilters({ q })} />
      <Select
        value={lifecycleFilter || ALL_LIFECYCLES}
        onValueChange={(v) => setLifecycleFilter(v === ALL_LIFECYCLES ? '' : v)}
      >
        <SelectTrigger className="ver-toolbar-select" aria-label="Lifecycle filter" data-testid="versions-lifecycle-filter">
          <SelectValue placeholder="All lifecycles" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL_LIFECYCLES}>All lifecycles</SelectItem>
          {VERSION_LIFECYCLES.map((lifecycle) => (
            <SelectItem key={lifecycle} value={lifecycle}>
              {VERSION_LIFECYCLE_LABEL[lifecycle]}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <VersionsDateFilter
        value={{ from: historyDateFrom, to: historyDateTo }}
        onChange={(range) => setTableFilters({ createdAfter: range.from, createdBefore: range.to })}
      />
      <VersionsAuthorFilter
        value={historyAuthorCreatorId}
        onChange={(creatorId) => setTableFilters({ creatorId })}
        options={historyAuthorOptions}
      />
      {versionTags.length > 0 ? (
        <Select
          value={historyTagFilter || ALL_REVISIONS}
          onValueChange={(v) => setHistoryTagFilter(v === ALL_REVISIONS ? '' : v)}
        >
          <SelectTrigger
            className="ver-toolbar-select ver-toolbar-select--history"
            aria-label="History filter"
            title="Filter revisions reachable from a tag"
            data-testid="versions-history-filter"
          >
            <SelectValue placeholder="All revisions" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL_REVISIONS}>All revisions</SelectItem>
            {versionTags.map((tg) => (
              <SelectItem key={tg.id} value={tg.id}>
                Tag {tg.name} → v{tg.target_version_string ?? '?'}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      ) : null}
      {VERSION_FACETS.map((entry) => (
        <DataTableFilterChip
          key={entry}
          active={versionFacet === entry}
          count={facetCounts[entry]}
          data-testid={`versions-facet-${entry}`}
          onClick={() => setVersionFacet(entry)}
        >
          {VERSION_FACET_LABELS[entry]}
        </DataTableFilterChip>
      ))}
      <DataTableClearFilters
        count={activeTableFilters}
        onClick={clearTableFilters}
        data-testid="versions-clear-filters"
      />
      <Segmented
        size="sm"
        value={versionsView}
        onValueChange={selectVersionsView}
        aria-label="View"
        data-testid="versions-view"
      >
        <SegmentedItem value="timeline" data-testid="versions-view-timeline">
          Timeline
        </SegmentedItem>
        <SegmentedItem value="table" data-testid="versions-view-table">
          Table
        </SegmentedItem>
      </Segmented>
      <DataTableToolbarSpacer />
      <DropdownMenu.Root>
        <DropdownMenu.Trigger asChild>
          <Button variant="ghost" size="sm" data-testid="versions-sort-menu">
            <ArrowUpDown aria-hidden />
            Sorted by {versionsSortLabel(versionsSort)}
          </Button>
        </DropdownMenu.Trigger>
        <DropdownMenu.Portal>
          <DropdownMenu.Content className="tnt-menu" sideOffset={4} align="end">
            {VERSION_SORT_OPTIONS.map((option) => (
              <DropdownMenu.Item
                key={option.id}
                className="tnt-menu__item"
                data-testid={`versions-sort-${option.id}`}
                onSelect={() => setVersionsSort((current) => versionsSortFromMenu(current, option.id))}
              >
                {option.label}
                {versionsSort.column === option.id ? (
                  <span className="ver-sort-mark" aria-hidden>
                    {versionsSort.direction === 'asc' ? '↑' : '↓'}
                  </span>
                ) : null}
              </DropdownMenu.Item>
            ))}
          </DropdownMenu.Content>
        </DropdownMenu.Portal>
      </DropdownMenu.Root>
    </DataTableToolbar>
  );

  const tableFooter = (
    <DataTableFoot>
      <span data-testid="versions-table-foot">
        {versionsFootLabel(visibleVersions.length, versionsSort, lifecycleFilter, pagedVersions.page)}
      </span>
      <DataTablePager
        page={pagedVersions.page}
        pageCount={pagedVersions.pageCount}
        onPageChange={setTablePage}
        label="Revision pages"
        data-testid="versions-pager"
      />
      <span className="ver-foot-side" data-testid="versions-table-foot-head">
        Head <span className="mono">{headLine.head ?? '—'}</span> · last published{' '}
        <span className="mono">{headLine.lastPublished ?? '—'}</span>
      </span>
    </DataTableFoot>
  );

  /* The four ways the table can have nothing to draw, each with the way out — lifecycle filter,
     tag filter, timeline filters, and the quick chip. Same copy as before. */
  const tableEmpty =
    lifecycleVersions.length === 0 && lifecycleFilter ? (
      <EmptyState
        variant="compact"
        surface={false}
        tone="neutral"
        title="No revisions match this lifecycle filter"
        description="Choose a different lifecycle or select All lifecycles to see every revision again."
        data-testid="versions-empty-lifecycle"
        action={
          <Button variant="outline" size="sm" onClick={() => setLifecycleFilter('')}>
            Clear lifecycle filter
          </Button>
        }
      />
    ) : lifecycleVersions.length > 0 && tagFilteredVersions.length === 0 ? (
      <EmptyState
        variant="compact"
        surface={false}
        tone="neutral"
        title="No revision matches the selected history tag"
        description="Clear the tag filter above or pick another tag."
        data-testid="versions-empty-tag"
        action={
          <Button variant="outline" size="sm" onClick={() => setHistoryTagFilter('')}>
            Clear tag filter
          </Button>
        }
      />
    ) : displayVersions.length === 0 ? (
      <EmptyState
        variant="compact"
        surface={false}
        tone="neutral"
        title="No revisions match your timeline filters (search, author, or date range)"
        description="Adjust the filters or reset them to see the full history again."
        data-testid="versions-empty-timeline"
        action={
          historyTimelineFiltersActive ? (
            <Button variant="outline" size="sm" onClick={resetHistoryTimelineFilters}>
              Reset timeline filters
            </Button>
          ) : undefined
        }
      />
    ) : (
      <EmptyState
        variant="compact"
        surface={false}
        tone="neutral"
        title={versionFacet === 'drafts' ? 'No drafts in this view' : 'No published revisions in this view'}
        description="Pick another chip above to see the rest of the timeline."
        data-testid="versions-empty-facet"
        action={
          <Button variant="outline" size="sm" onClick={() => setVersionFacet('all')}>
            Show all
          </Button>
        }
      />
    );

  return (
    <Page>
      <PageHeader
        className="ver-header"
        breadcrumb={breadcrumb}
        title={selectedProject?.name ?? 'Versions'}
        badge={headerBadges}
        description={pageDescription}
        actions={headerActions}
        overflow={headerOverflow}
        primaryAction={headerPrimaryAction}
        crumbSwitcher={crumbSwitcher}
        tabs={headerTabs}
      />

      <PageBody>
        <PresenceAvatars snapshot={presence} selfUserId={currentUserId ?? null} />
        {/* The status strip (HIVE-11.2, #5598): the timeline's three statuses and the git-like
            "server is ahead" chip in one row. The server-ahead chip stays on every tab, as its
            banner did; the other three belong to the timeline. */}
        <VersionsStatusStrip
          projectId={selectedProjectId || null}
          compatibility={effectiveMainTab === 'timeline' ? compatBanner : null}
          whatsNew={effectiveMainTab === 'timeline' ? whatsNew : null}
          deprecation={effectiveMainTab === 'timeline' ? deprecation : null}
          serverAhead={
            FEATURE_GITLIKE && conflict && conflict.projectId === selectedProjectId && selectedProjectId
              ? {
                  flagged: GITLIKE.marked,
                  detail: conflict.message,
                  pullLoading: versionsPullBannerLoading,
                  onPull: handleVersionsPullReconcile,
                  onOpenMerge: handleVersionsOpenMerge,
                }
              : null
          }
          changesAvailable={showChangesTab}
          onOpenChanges={() => setVersionsMainTab('changes')}
        />

        {showConversionTab && effectiveMainTab === 'conversion' ? (
          /* Conversion provenance history (CPDO-3.3, #4803): where this project's revisions came
             from. Evidence replay lives on the catalog item's Conversions tab. */
          <Card className="ver-panel">
            <ProjectConversionPanel
              rows={conversionHistory.rows}
              loading={conversionHistory.loading}
              error={conversionHistory.error}
              retry={conversionHistory.retry}
              onSelectVersion={() => setVersionsMainTab('timeline')}
            />
          </Card>
        ) : null}

        {showChangeReportTab && effectiveMainTab === 'change-report' ? (
          <VersionChangeReportPanel
            projectId={selectedProjectId}
            versions={versions}
            currentUserId={currentUserId}
            effectiveIsAdmin={!!effectiveIsAdmin}
          />
        ) : null}

        {showChangesTab && effectiveMainTab === 'changes' ? (
          <VersionChangesPanel
            projectId={selectedProjectId}
            versions={versions}
            onOpenDiff={handleOpenDiffFromChanges}
          />
        ) : null}

        {showOverlaysTab && effectiveMainTab === 'overlays' ? (
          /* Stored overlay chains (GVM-4.3, #5878): applied at export and publish render only.
             The overlay manager (COA-2.7, #7050) adds the editor, previews and Apply as version. */
          <VersionOverlaysPanel
            key={selectedProjectId}
            projectId={selectedProjectId}
            versions={versions}
            initialRevisionId={selectedVersion?.id ?? null}
            onVersionCreated={() => void loadVersions()}
          />
        ) : null}

        {showReferencesTab && effectiveMainTab === 'references' ? (
          /* External $ref hygiene (COA-2.8, #7051): refresh, pin and cycles per revision. */
          <ProjectReferencesPanel
            key={selectedProjectId}
            projectId={selectedProjectId}
            versions={versions}
            initialRevisionId={selectedVersion?.id ?? null}
          />
        ) : null}

        {showDiscussionTab && effectiveMainTab === 'discussion' ? (
          /* Project Discussion (COL-1.3, #4515): every comment thread of the project, each linking
             into the Studio with its element focused and its thread open. */
          <ProjectDiscussionPanel
            key={selectedProjectId}
            projectId={selectedProjectId}
            versions={versions}
            workspaceRoute={studioWorkspaceRoute}
            onUnresolvedTotalChange={setDiscussionUnresolved}
            focusThreadId={focusThreadId}
          />
        ) : null}

        {showMergeRequestsTab && effectiveMainTab === 'merge-requests' && selectedProjectId ? (
          /* Branch / merge-request workflow (COL-4.3, #4527): draft branches off a version line
             and the merge requests that review and merge them. */
          <MergeRequestsPanel
            key={selectedProjectId}
            projectId={selectedProjectId}
            branches={versionBranches}
            onBranchesChanged={() => void loadBranches()}
          />
        ) : null}

        {showRepositoryTab && effectiveMainTab === 'repository' && selectedProjectId ? (
          /* Repository binding (GNC-2.1, #4737): which branch and source path this draft is the
             API review unit of, and what is waiting to be decided about it. */
          <Card className="ver-panel">
            <VersionBindingPanel
              key={selectedProjectId}
              projectId={selectedProjectId}
              versions={versions}
              initialVersionId={selectedVersion?.id ?? null}
            />
          </Card>
        ) : null}

        {showWorkflowsTab && effectiveMainTab === 'workflows' && headRevisionId ? (
          /* Arazzo workflows (COA-1.3, #7039): the HEAD revision's workflows as flows. */
          <Card className="ver-panel">
            <ArazzoWorkflowsPanel
              key={headRevisionId}
              endpoint={`/api/workflows/versions/${encodeURIComponent(headRevisionId)}`}
              active
            />
          </Card>
        ) : null}

        {showSourcesTab && effectiveMainTab === 'sources' && selectedProjectId ? (
          /* Repository sources (REPO-5.7, #2792): the files merged into this project's surface and
             the provenance of every class and path of a version. */
          <Card className="ver-panel">
            <RepositorySourcesPanel
              key={selectedProjectId}
              projectId={selectedProjectId}
              versions={versions}
              initialVersionId={selectedVersion?.id ?? null}
            />
          </Card>
        ) : null}

        {showDependenciesTab && effectiveMainTab === 'dependencies' && selectedProjectId ? (
          /* Dependencies (CDG-3.4, #5969): the project's edges in the catalog graph. */
          <Card className="ver-panel">
            <DependenciesPanel
              key={selectedProjectId}
              kind="project"
              id={selectedProjectId}
              active
              label={{ name: selectedProject?.name ?? null, slug: selectedProject?.slug ?? null, owner: null }}
            />
            {/* CDG-5.4: the project's scorecard facts, beside its edges. */}
            <CatalogFactsPanel key={`facts-${selectedProjectId}`} kind="api" id={selectedProjectId} />
          </Card>
        ) : null}

        {showTestBenchTab && effectiveMainTab === 'test-bench' && selectedProject?.slug ? (
          /* Schema Test Bench (IXH-5.3, #5115): validate/generate payloads against this
             project's schemas, addressed as project/{slug}/{revision-id}/{type}. */
          <SchemaTestBench
            key={selectedProject.id}
            surface="project"
            artifact={selectedProject.slug}
            artifactName={selectedProject.name}
            versionOptions={[
              { value: 'latest', label: 'Latest revision' },
              ...versions
                .filter((v) => !v.deleted_at)
                .map((v) => ({
                  value: v.id,
                  label: `v${v.version_id} · ${v.id.slice(0, 8)}`,
                })),
            ]}
            tenantId={currentTenantId ?? null}
            active
          />
        ) : null}

        {effectiveMainTab === 'timeline' ? (
          <>
            {selectedProjectId ? (
              <div className="ver-overview">
                <ProjectRelatedArtifactsSection projectId={selectedProjectId} />
                {selectedProject ? (
                  <ProjectFactsCard
                    project={selectedProject}
                    headLine={headLine}
                    headRevisionId={headRevisionId}
                    lastPublishedAt={
                      lastPublished?.published_at ? formatVersionDate(lastPublished.published_at) : null
                    }
                    publishable={projectPublishable}
                    contracts={projectContracts}
                  />
                ) : null}
              </div>
            ) : null}

            {noVersionsYet ? (
              <EmptyState
                icon={<Package />}
                title="No versions yet"
                description="Create the first version, or import a spec into this project."
                data-testid="versions-empty"
                action={
                  <Button onClick={handleNewVersionClick} title={!selectedProjectId ? 'Choose a project first' : undefined} disabled={!selectedProjectId}>
                    <GitFork aria-hidden />
                    New version
                  </Button>
                }
                secondaryAction={
                  <Button variant="outline" onClick={() => setShowImportDialog(true)} title={!currentUserId ? 'Sign in to import a version' : undefined} disabled={!currentUserId}>
                    <Upload aria-hidden />
                    Import
                  </Button>
                }
              />
            ) : (
              <>

                {FEATURE_GITLIKE && selectedProjectId ? (
                  <VersionGitlikePanels
                    tags={versionTags}
                    branches={versionBranches}
                    effectiveIsAdmin={!!effectiveIsAdmin}
                    currentUserId={currentUserId}
                    gitlike={GITLIKE}
                    onToggleTagProtection={(tagId, next) => void handleToggleTagProtection(tagId, next)}
                    onDeleteTag={(tagId) => void handleDeleteTag(tagId)}
                    onToggleBranchProtection={(branchId, next) =>
                      void handleToggleBranchProtection(branchId, next)
                    }
                    onDeleteBranch={(branchId) => void handleDeleteBranch(branchId)}
                  />
                ) : null}

                {FEATURE_GITLIKE ? (
                  <Card className="ver-graph-card" ref={historyGraphSectionRef} data-testid="versions-history-graph">
                    <div className="ver-graph-card__head">
                      <GitGraph aria-hidden />
                      <span className="ver-graph-card__title">Revision history graph</span>
                      {GITLIKE.marked ? <GitlikeFlag enabled /> : null}
                      <span>Left-to-right lanes, merge parents dashed.</span>
                    </div>
                    <PanelErrorBoundary key={selectedProjectId} what="the revision history graph">
                      <VersionHistoryGraphPanel
                        key={versionBranches.map((b) => b.id).sort().join('|') || 'graph-branches'}
                        versions={displayVersions.map((v) => ({
                          id: v.id,
                          version_id: v.version_id,
                          parent_version_id: v.parent_version_id ?? null,
                          merge_parent_version_id: v.merge_parent_version_id ?? null,
                          created_at: v.created_at,
                          shortMessage: v.shortMessage,
                          commitMessage: v.message ?? null,
                          authorName: v.author ?? v.creator_name ?? null,
                          creatorId: v.creator_id ?? null,
                        }))}
                        branches={versionBranches.map((b) => ({
                          id: b.id,
                          name: b.name,
                          tip_version_id: b.tip_version_id,
                        }))}
                        tags={versionTags.map((t) => ({
                          id: t.id,
                          name: t.name,
                          version_id: t.version_id,
                          immutable: t.immutable,
                          protected: t.protected,
                        }))}
                        headRevisionId={headRevisionId}
                        windowSize={historyGraphWindowSize}
                        onWindowSizeIncrease={setHistoryGraphWindowSize}
                        onCompareToPrimaryParent={handleHistoryGraphCompareToParent}
                        onViewSpec={handleHistoryGraphViewSpec}
                        onBranchFromRevision={openBranchFromRevisionDialog}
                      />
                    </PanelErrorBoundary>
                  </Card>
                ) : null}

                {versionsView === 'timeline' ? (

                  <VersionsTimeline
                    versions={pagedVersions.rows}
                    loading={!versionsLoaded}
                    error={versionsError}
                    onRetry={() => {
                      setVersionsLoaded(false);
                      void loadVersions();
                    }}
                    onRevisionsChanged={() => void loadVersions()}
                    projectId={selectedProjectId}
                    projectSlug={selectedProject?.slug}
                    headRevisionId={headRevisionId}
                    latestRevisionId={latestRevisionId}
                    tagsByVersionId={tagsByVersionId}
                    hasClassSchemaMap={hasClassSchemaMap}
                    contracts={projectContracts}
                    reviewsByVersionId={reviewsByVersionId}
                    effectiveIsAdmin={!!effectiveIsAdmin}
                    can={permissions.can}
                    currentUserId={currentUserId}
                    hasBranches={versionBranches.length > 0}
                    freezingSchemaVersionId={freezingSchemaVersionId}
                    isVersionPublishable={isVersionPublishable}
                    gitlike={GITLIKE}
                    mockUsageByVersion={mockUsageByVersion}
                    onMockChanged={handleVersionMockChanged}
                    onRowAction={handleTableRowAction}
                    toolbar={tableToolbar}
                    footer={tableFooter}
                    empty={tableEmpty}
                    caption={`Revisions of ${selectedProject?.name ?? 'this project'}`}

                  />

                ) : (

                  <VersionsTable
                    versions={pagedVersions.rows}
                    loading={!versionsLoaded}
                    error={versionsError}
                    onRetry={() => {
                      setVersionsLoaded(false);
                      void loadVersions();
                    }}
                    projectId={selectedProjectId}
                    projectSlug={selectedProject?.slug}
                    headRevisionId={headRevisionId}
                    latestRevisionId={latestRevisionId}
                    tagsByVersionId={tagsByVersionId}
                    hasClassSchemaMap={hasClassSchemaMap}
                    contracts={projectContracts}
                    reviewsByVersionId={reviewsByVersionId}
                    effectiveIsAdmin={!!effectiveIsAdmin}
                    can={permissions.can}
                    currentUserId={currentUserId}
                    hasBranches={versionBranches.length > 0}
                    freezingSchemaVersionId={freezingSchemaVersionId}
                    isVersionPublishable={isVersionPublishable}
                    gitlike={GITLIKE}
                    mockUsageByVersion={mockUsageByVersion}
                    onMockChanged={handleVersionMockChanged}
                    onRowAction={handleTableRowAction}
                    sort={versionsSort}
                    onSortChange={handleVersionsSortChange}
                    toolbar={tableToolbar}
                    footer={tableFooter}
                    empty={tableEmpty}
                    caption={`Revisions of ${selectedProject?.name ?? 'this project'}`}

                  />

                )}
              </>
            )}
          </>
        ) : null}
      </PageBody>

      {/* Import dialog (#5260): the same importer the Projects screen opens, so both surfaces share
          one intake. `projects` variant = native OpenAPI/Swagger sources; the alternative formats
          stay on the Catalog importer (MFI-23.12). */}
      {currentTenantId && currentUserId && (
        <ImportDialog
          open={showImportDialog}
          onClose={() => setShowImportDialog(false)}
          onSuccess={handleImportSuccess}
          tenantId={currentTenantId}
          userId={currentUserId}
          variant="projects"
        />
      )}

      {/* New Version dialog — core version workflow; not gated by FEATURE_GITLIKE (merge/tags/etc. still are). */}
      <NewVersionDialog
        open={showCreateDialog}
        onOpenChange={(open) => {
          if (!isLoading) setShowCreateDialog(open);
        }}
        busy={isLoading}
        error={errorMessage}
        versions={versions}
        branches={versionBranches}
        branchListLoading={branchListLoading}
        branchListError={branchListError}
        // A permission refusal does not change on retry; any other failure might.
        onRetryBranches={branchPermissionDenied ? undefined : () => void loadBranches()}
        branchPermissionDenied={branchPermissionDenied}
        copySourceBranchKey={copySourceBranchKey}
        onCopySourceBranchKeyChange={handleCopySourceBranchKeyChange}
        sourceVersionId={sourceVersionId}
        onSourceVersionIdChange={(id) => {
          copySourceTouchedRef.current = true;
          setSourceVersionId(id);
        }}
        copyPaths={copyPaths}
        onCopyPathsChange={setCopyPaths}
        autoGenerate={autoGenerate}
        onAutoGenerateChange={handleAutoGenerateChange}
        bumpStrategy={bumpStrategy}
        onBumpStrategyChange={handleBumpStrategyChange}
        nextAutoVersion={nextAutoVersion}
        previewFor={calculateNextVersion}
        versionId={versionId}
        onVersionIdChange={setVersionId}
        message={description}
        onMessageChange={setDescription}
        messageError={
          description.length > 0 && !createCommitMessageCheck.ok ? createCommitMessageCheck.error : null
        }
        externalRef={commitExternalRef}
        onExternalRefChange={setCommitExternalRef}
        externalRefOverLimit={commitExternalRefTrim.length > COMMIT_EXTERNAL_REF_MAX_CHARS}
        changelog={changeLog}
        onChangelogChange={setChangeLog}
        changelogOverLimit={commitChangelogOverLimit}
        canSubmit={createCommitFormValid}
        onSubmit={() => void handleCreateSubmit()}
        gitlike={GITLIKE}
      />

      {/* Edit Version Dialog */}
      <EditVersionDialog
        open={showEditDialog}
        onOpenChange={(open) => {
          if (!isLoading) setShowEditDialog(open);
        }}
        busy={isLoading}
        error={errorMessage}
        version={selectedVersion}
        effectiveIsAdmin={!!effectiveIsAdmin}
        publishedMetadataOnly={editPublishedMetadataOnly}
        versionId={versionId}
        lifecycle={editLifecycle}
        onLifecycleChange={setEditLifecycle}
        deprecationMessage={editDeprecationMessage}
        onDeprecationMessageChange={setEditDeprecationMessage}
        sunsetLocal={editSunsetLocal}
        onSunsetLocalChange={setEditSunsetLocal}
        successorRevisionId={editSuccessorRevisionId}
        onSuccessorRevisionIdChange={setEditSuccessorRevisionId}
        successorCandidates={successorCandidates}
        note={description}
        onNoteChange={setDescription}
        changelog={changeLog}
        onChangelogChange={setChangeLog}
        onSubmit={() => void handleEditSubmit()}
      />

      <SunsetScheduleDialog
        open={showSunsetScheduleDialog}
        onOpenChange={(open) => {
          if (isLoading) return;
          setShowSunsetScheduleDialog(open);
          if (!open) setErrorMessage('');
        }}
        busy={isLoading}
        error={errorMessage}
        version={selectedVersion}
        publishedMetadataOnly={editPublishedMetadataOnly}
        lifecycle={editLifecycle}
        onLifecycleChange={setEditLifecycle}
        deprecationMessage={editDeprecationMessage}
        onDeprecationMessageChange={setEditDeprecationMessage}
        sunsetLocal={editSunsetLocal}
        onSunsetLocalChange={setEditSunsetLocal}
        successorRevisionId={editSuccessorRevisionId}
        onSuccessorRevisionIdChange={setEditSuccessorRevisionId}
        successorCandidates={successorCandidates}
        onSubmit={() => void handleSunsetScheduleSubmit()}
      />

      {/* Publish Version Dialog */}
      <PublishVersionDialog
        open={showPublishDialog}
        onOpenChange={(open) => {
          setShowPublishDialog(open);
          if (!open) setPublishVersionId(null);
        }}
        version={publishVersion}
        projectSlug={selectedProject?.slug}
        review={lookupReview(reviewsByVersionId, publishVersionId)}
        reviewLoading={reviewsLoading}
        visibility={publishVisibility}
        onVisibilityChange={setPublishVisibility}
        note={publishShortMessage}
        onNoteChange={setPublishShortMessage}
        changelog={publishChangelog}
        onChangelogChange={setPublishChangelog}
        force={publishForce}
        onForceChange={(next) => {
          setPublishForce(next);
          if (!next) setPublishForceReason('');
        }}
        forceReason={publishForceReason}
        onForceReasonChange={setPublishForceReason}
        onLintReportChange={(report) => setPublishLintReport(report)}
        onGuardrailChange={(guardrail) => setPublishBreakingGuardrail(guardrail)}
        onDecisionChange={setPublishVerificationDecision}
        onContractTestsGateChange={setPublishContractTestsGate}
        blockers={{
          guideErrors: publishBlockedByGuideErrors,
          verificationPolicy: publishBlockedByVerificationPolicy,
          breakingGuardrail: publishBlockedByBreakingGuardrail,
          contractTests: publishBlockedByContractTests,
          forceReasonMissing: publishForceReasonMissing,
        }}
        recommendedVersion={publishBreakingGuardrail?.recommendedVersion}
        changeReportEnabled={changeReportUiEnabled}
        changeReport={
          changeReportUiEnabled
            ? {
                baselineMode: publishChangeReportBaselineMode,
                onBaselineModeChange: (mode) => {
                  setPublishChangeReportBaselineMode(mode);
                  if (mode !== 'manual') setPublishManualBaselineRevisionId('');
                },
                manualBaselineRevisionId: publishManualBaselineRevisionId,
                onManualBaselineRevisionIdChange: setPublishManualBaselineRevisionId,
                manualBaselineOptions: publishManualBaselineOptions,
                previewLoading: publishPreviewLoading,
                previewError: publishPreviewError,
                preview: publishPreview,
                onRefreshPreview: () => void loadPublishPreview(),
              }
            : undefined
        }
        gitlike={GITLIKE}
        onSubmit={() => void handlePublishConfirm()}
      />

      {/* OpenAPI Viewer Dialog */}
      <SpecViewerDialog
        open={showOpenApiDialog}
        onOpenChange={setShowOpenApiDialog}
        version={viewingVersion}
        projectName={viewingProject?.name}
        projectSlug={viewingProject?.slug}
        spec={openApiSpec}
        loading={isLoadingSpec}
        error={specError}
        onRetry={viewingVersion ? () => void handleViewOpenApi(viewingVersion) : undefined}
        format={openApiFormat}
        onFormatChange={setOpenApiFormat}
        recentExportsRefresh={recentExportsRefresh}
      />

      {/* Version-scoped ExportDialog (MFX-6.5, #3859) — the compact quick path, opened from a
          revision's row-menu "Export to another format…" action. (The version view's "Export this
          version" button and its target chips open the full Export Studio instead, MFX-41.3.)
          Mounted per revision so all stepper state resets when a different revision is exported. */}
      {exportVersion && (
        <ExportDialog
          open
          onClose={() => setExportVersion(null)}
          artifact={exportVersion.project_id}
          artifactLabel={projects.find((p) => p.id === exportVersion.project_id)?.name}
          version={exportVersion.id}
          studioOrigin="versions"
          onExported={(summary: ExportedArtifactSummary) => {
            // Feed the version view's recent-exports list (browser-local until MFX-46.1).
            recordRecentExport(exportVersion.project_id, exportVersion.id, summary);
            setRecentExportsRefresh((n) => n + 1);
          }}
        />
      )}

      {/* Upgrade OpenAPI version (COA-2.6, #7049) — opened from a revision's row menu; mounted per
          revision so the plan starts over. Applying adds a version, so the list is reloaded. */}
      {upgradeVersion && (
        <OpenapiUpgradeDialog
          key={upgradeVersion.id}
          open
          onOpenChange={(next) => {
            if (!next) setUpgradeVersion(null);
          }}
          projectId={upgradeVersion.project_id}
          versionId={upgradeVersion.id}
          versionLabel={upgradeVersion.version_id}
          existingLabels={versions
            .filter((row) => row.project_id === upgradeVersion.project_id)
            .map((row) => row.version_id)}
          onApplied={(result) => {
            toast.success(`Created version ${result.version_label} (OpenAPI ${result.target_version}).`);
            void loadVersions();
          }}
        />
      )}

      {/* Version Comparison Dialog */}
      <Dialog open={showCompareDialog} onOpenChange={setShowCompareDialog}>
        <DialogContent className="max-w-6xl h-[90vh] min-h-[90vh] flex flex-col" aria-describedby={undefined}>
          <DialogHeader className="flex-shrink-0">
            <DialogTitle className="vdlg-compare__title">
              <div>
                <div>Compare version schemas</div>
                <div className="vdlg-compare__subtitle">View differences between two version specifications</div>
              </div>
              {diffResult.length > 0 && activeCompareTab === 'diff' && compareSource === 'rendered' && !compareIdentical && (
                <div className="vdlg-compare__switches">
                  <Segmented
                    value={diffViewMode}
                    onValueChange={(next) => setDiffViewMode(next as 'overlay' | 'side-by-side')}
                    size="sm"
                    aria-label="Diff layout"
                  >
                    <SegmentedItem value="overlay">Overlay</SegmentedItem>
                    <SegmentedItem value="side-by-side">Side-by-side</SegmentedItem>
                  </Segmented>
                  <SpecJsonYamlToggle value={compareFormat} onChange={handleCompareFormatChange} />
                  <label className="vdlg-check">
                    <Checkbox
                      checked={diffChangesOnly}
                      onCheckedChange={(checked) => setDiffChangesOnly(checked === true)}
                      data-testid="compare-changes-only"
                    />
                    Show only changes
                  </label>
                </div>
              )}
              {COMPARE_CANVAS_ENABLED && diffResult.length > 0 && activeCompareTab === 'canvas' && (
                <Segmented
                  value={canvasCompareViewMode}
                  onValueChange={(next) => setCanvasCompareViewMode(next as 'split' | 'overlay')}
                  size="sm"
                  aria-label="Canvas layout"
                >
                  <SegmentedItem value="split">Split</SegmentedItem>
                  <SegmentedItem value="overlay">Overlay</SegmentedItem>
                </Segmented>
              )}
            </DialogTitle>
          </DialogHeader>
          <div className="vdlg-compare__scroll">
            {diffResult.length === 0 ? (
              <div className="vdlg-compare__picker">
                <div className="vdlg-compare__picker-row">
                  <div className="vdlg-field">
                    <Label>Version 1 (base)</Label>
                    <Select
                      value={compareVersion1Id}
                      onValueChange={(id) => {
                        setCompareVersion1Id(id);
                        setCompareBaseTagId('');
                      }}
                    >
                      <SelectTrigger><SelectValue placeholder="Select version..." /></SelectTrigger>
                      <SelectContent>{versions.map((v) => <SelectItem key={v.id} value={v.id}>{v.published ? '🔒 ' : ''}v{v.version_id}</SelectItem>)}</SelectContent>
                    </Select>
                  </div>
                  <div className="vdlg-field">
                    <Label>Version 2 (compare to)</Label>
                    <Select
                      value={compareVersion2Id}
                      onValueChange={(id) => {
                        setCompareVersion2Id(id);
                        setCompareToTagId('');
                      }}
                    >
                      <SelectTrigger><SelectValue placeholder="Select version..." /></SelectTrigger>
                      <SelectContent>{versions.map((v) => <SelectItem key={v.id} value={v.id}>{v.published ? '🔒 ' : ''}v{v.version_id}</SelectItem>)}</SelectContent>
                    </Select>
                  </div>
                </div>
                {versionTags.length > 0 && (
                  <div className="vdlg-compare__picker-row">
                    <div className="vdlg-field">
                      <Label>Set base from tag</Label>
                      <Select
                        value={compareBaseTagId || '__none__'}
                        onValueChange={(id) => {
                          if (id === '__none__') {
                            setCompareBaseTagId('');
                            return;
                          }
                          setCompareBaseTagId(id);
                          const t = versionTags.find((x) => x.id === id);
                          if (t) setCompareVersion1Id(t.version_id);
                        }}
                      >
                        <SelectTrigger><SelectValue placeholder="Optional" /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="__none__">—</SelectItem>
                          {versionTags.map((tg) => (
                            <SelectItem key={tg.id} value={tg.id}>
                              {tg.name} → v{tg.target_version_string ?? '?'}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="vdlg-field">
                      <Label>Set compare target from tag</Label>
                      <Select
                        value={compareToTagId || '__none__'}
                        onValueChange={(id) => {
                          if (id === '__none__') {
                            setCompareToTagId('');
                            return;
                          }
                          setCompareToTagId(id);
                          const t = versionTags.find((x) => x.id === id);
                          if (t) setCompareVersion2Id(t.version_id);
                        }}
                      >
                        <SelectTrigger><SelectValue placeholder="Optional" /></SelectTrigger>
                        <SelectContent>
                          <SelectItem value="__none__">—</SelectItem>
                          {versionTags.map((tg) => (
                            <SelectItem key={tg.id} value={tg.id}>
                              {tg.name} → v{tg.target_version_string ?? '?'}
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  </div>
                )}
                {compareError ? (
                  <ErrorBanner
                    title="Couldn't load the two specifications"
                    description={compareError}
                    onRetry={() => void handleCompareVersions()}
                    data-testid="compare-error"
                  />
                ) : null}
                <div className="vdlg-compare__picker-cta">
                  <Button onClick={handleCompareVersions} title={isLoadingComparison ? 'Comparing…' : !compareVersion1Id || !compareVersion2Id ? 'Choose both versions to compare' : undefined} disabled={!compareVersion1Id || !compareVersion2Id || isLoadingComparison}>
                    <GitCompareArrows aria-hidden />
                    {isLoadingComparison ? 'Comparing…' : 'Compare versions'}
                  </Button>
                </div>
              </div>
            ) : (
              <div className="vdlg-compare__results">
                {(() => {
                  const vBase = versions.find((v) => v.id === compareVersion1Id);
                  const vTo = versions.find((v) => v.id === compareVersion2Id);
                  if (!vBase || !vTo) return null;
                  const breakBase = extractBreakingHintsFromChangelog(vBase.changelog);
                  const breakTo = extractBreakingHintsFromChangelog(vTo.changelog);
                  return (
                    <div className="vdlg-compare__summary">
                      <div className="vdlg-compare__cards">
                        <CompareRevisionCard
                          label={`v${vBase.version_id}`}
                          side="base"
                          published={vBase.published}
                          revisionNote={vBase.shortMessage}
                          changelog={vBase.changelog}
                          breakingHints={breakBase}
                        />
                        <CompareRevisionCard
                          label={`v${vTo.version_id}`}
                          side="compare to"
                          published={vTo.published}
                          revisionNote={vTo.shortMessage}
                          changelog={vTo.changelog}
                          breakingHints={breakTo}
                        />
                      </div>
                      {compareStoredChangelog?.maxSeverity ? (
                        <div className="vdlg-compare__classification" data-testid="compare-stored-severity">
                          <span className="vdlg-compare__classification-label">Published classification:</span>
                          <Badge variant={severityBadgeVariant(compareStoredChangelog.maxSeverity)}>
                            {severityLabel(compareStoredChangelog.maxSeverity)}
                          </Badge>
                          {countsSummary(compareStoredChangelog.changelog?.counts) ? (
                            <span>{countsSummary(compareStoredChangelog.changelog?.counts)}</span>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                  );
                })()}
                {/* Tab Navigation */}
                <div role="tablist" aria-label="Comparison views" className={cn(TAB_LIST_CLASS, 'mb-4')}>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeCompareTab === 'diff'}
                    onClick={() => setActiveCompareTab('diff')}
                    className={tabTriggerClass({ active: activeCompareTab === 'diff' })}
                  >
                    <div className="flex items-center gap-2">
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                      </svg>
                      <span>Diff View</span>
                    </div>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeCompareTab === 'summary'}
                    onClick={() => setActiveCompareTab('summary')}
                    className={tabTriggerClass({ active: activeCompareTab === 'summary' })}
                  >
                    <div className="flex items-center gap-2">
                      <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
                      </svg>
                      <span>Schema Changes</span>
                      {schemaDiffSummary && (
                        <span className={TAB_COUNT_CLASS}>
                          {classDiffRows
                            ? classDiffRows.filter((r) => r.status !== 'unchanged').length
                            : schemaDiffSummary.added.length +
                              schemaDiffSummary.removed.length +
                              schemaDiffSummary.modified.length}
                        </span>
                      )}
                    </div>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeCompareTab === 'breaking'}
                    onClick={() => setActiveCompareTab('breaking')}
                    className={tabTriggerClass({ active: activeCompareTab === 'breaking' })}
                  >
                    <div className="flex items-center gap-2">
                      <ScrollText className="h-4 w-4" aria-hidden />
                      <span>Breaking doc</span>
                    </div>
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeCompareTab === 'migration'}
                    onClick={() => setActiveCompareTab('migration')}
                    className={tabTriggerClass({ active: activeCompareTab === 'migration' })}
                  >
                    <div className="flex items-center gap-2">
                      <ListOrdered className="h-4 w-4" aria-hidden />
                      <span>Migration guide</span>
                    </div>
                  </button>
                  {COMPARE_CANVAS_ENABLED && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeCompareTab === 'canvas'}
                    onClick={() => setActiveCompareTab('canvas')}
                    className={tabTriggerClass({ active: activeCompareTab === 'canvas' })}
                  >
                    <div className="flex items-center gap-2">
                      <LayoutGrid className="h-4 w-4" aria-hidden />
                      <span>Canvas</span>
                    </div>
                  </button>
                  )}
                </div>

                {/* Tab Content */}
                {activeCompareTab === 'diff' ? (
                  // Diff View Tab
                  <div className="vdlg-compare__tabpanel vdlg-compare__tabpanel--diff">
                    <div className="vdlg-compare__legend-row">
                      {/* COA-5.13: the documents REST renders, or the files that were imported (COA-5.7). */}
                      <Segmented
                        value={compareSource}
                        onValueChange={(next) => setCompareSource(next as 'rendered' | 'original')}
                        size="sm"
                        aria-label="What to compare"
                      >
                        <SegmentedItem value="rendered" data-testid="compare-source-rendered">Rendered</SegmentedItem>
                        <SegmentedItem value="original" data-testid="compare-source-original">Original</SegmentedItem>
                      </Segmented>
                      <div className="vdlg-legend">
                        {VERSION_DIFF_LEGEND.map((entry) => (
                          <span key={entry.change} className="vdlg-legend__item">
                            <span
                              className="vdlg-legend__swatch"
                              data-tone={VERSION_CHANGE_TONE[entry.change]}
                              aria-hidden
                            />
                            {entry.label}
                          </span>
                        ))}
                      </div>
                      <div className="hive-quiet">{formatVersionWithPrefix(versions.find(v => v.id === compareVersion1Id)?.version_id)} → {formatVersionWithPrefix(versions.find(v => v.id === compareVersion2Id)?.version_id)}</div>
                    </div>
                    {compareSource === 'original' ? (
                      // COA-5.7: a text diff of the two files the versions were imported from.
                      (() => {
                        const baseVersion = versions.find((v) => v.id === compareVersion1Id);
                        const headVersion = versions.find((v) => v.id === compareVersion2Id);
                        if (!baseVersion || !headVersion) return null;
                        return (
                          <OriginalsDiffPanel
                            base={{
                              projectId: baseVersion.project_id,
                              versionId: baseVersion.id,
                              label: formatVersionWithPrefix(baseVersion.version_id),
                            }}
                            head={{
                              projectId: headVersion.project_id,
                              versionId: headVersion.id,
                              label: formatVersionWithPrefix(headVersion.version_id),
                            }}
                          />
                        );
                      })()
                    ) : compareIdentical ? (
                      // Equal digests (COA-5.13): the same document on both sides, so no diff is computed.
                      <div className="vdlg-compare__identical" data-testid="compare-identical">
                        <EmptyState
                          icon={<GitCompareArrows />}
                          title="Identical documents"
                          description="Both versions have the same OpenAPI document. Switch to Original to compare imported files."
                        />
                      </div>
                    ) : (
                    <div className="vdlg-diff" data-testid="compare-diff" data-changes-only={diffChangesOnly}>
                      {diffViewMode === 'overlay' ? (
                        // Overlay/Unified diff view
                        <WindowedDiffRows
                          rows={diffRows.unified}
                          showLineNo={false}
                          className="vdlg-diff__scroll"
                          testId="compare-diff-rows"
                        />
                      ) : (
                        // Side-by-side view
                        <div className="vdlg-diff__split">
                          {/* Left panel - Version 1 (Base) */}
                          <WindowedDiffRows
                            rows={diffRows.left}
                            showLineNo
                            paneRef={leftPanelRef}
                            onScroll={handleLeftScroll}
                            className="vdlg-diff__pane vdlg-diff__pane--left"
                            title={
                              <div className="vdlg-diff__pane-title">
                                v{versions.find(v => v.id === compareVersion1Id)?.version_id} (base)
                              </div>
                            }
                          />
                          {/* Right panel - Version 2 (Compare To) */}
                          <WindowedDiffRows
                            rows={diffRows.right}
                            showLineNo
                            paneRef={rightPanelRef}
                            onScroll={handleRightScroll}
                            className="vdlg-diff__pane"
                            title={
                              <div className="vdlg-diff__pane-title">
                                v{versions.find(v => v.id === compareVersion2Id)?.version_id} (compare to)
                              </div>
                            }
                          />
                        </div>
                      )}
                    </div>
                    )}
                  </div>
                ) : activeCompareTab === 'summary' ? (
                  // Schema Changes Summary Tab
                  <div className="vdlg-compare__tabpanel">
                    {schemaDiffSummary && (
                  <div className="vdlg-classdiff">
                    {classDiffRows && classDiffCounts && (
                      <div className="vdlg-classdiff__block">
                        <div className="vdlg-classdiff__head">
                          <div>
                            <h3 className="vdlg-section-title">Classes</h3>
                            <p className="hive-quiet">
                              Structural diff (git-style). Stable ID = OpenAPI schema name.{' '}
                              <span className="vdlg-stat">+{classDiffCounts.added}</span>
                              {' · '}
                              <span className="vdlg-stat">−{classDiffCounts.removed}</span>
                              {' · '}
                              <span className="vdlg-stat">~{classDiffCounts.modified}</span>
                              {' · '}
                              <span>{classDiffCounts.unchanged} unchanged</span>
                            </p>
                          </div>
                          <div className="vdlg-classdiff__actions">
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              onClick={async () => {
                                try {
                                  await navigator.clipboard.writeText(formatClassDiffStatLines(classDiffRows));
                                  toast.success('Class diff copied to clipboard');
                                } catch {
                                  toast.error('Failed to copy class diff to clipboard');
                                }
                              }}
                            >
                              Copy class stat
                            </Button>
                          </div>
                        </div>
                        <div className="vdlg-classdiff__filters">
                          <Input
                            type="search"
                            placeholder="Search classes…"
                            value={classDiffSearch}
                            onChange={(e) => setClassDiffSearch(e.target.value)}
                            className="vdlg-classdiff__search"
                            aria-label="Filter classes by name"
                          />
                          <label className="vdlg-check">
                            <Checkbox
                              checked={classDiffShowUnchanged}
                              onCheckedChange={(checked) => setClassDiffShowUnchanged(checked === true)}
                            />
                            Show unchanged
                          </label>
                        </div>
                        <p className="hive-quiet">
                          Showing {filteredClassDiffRows.length} of {classDiffRows.length} classes
                          {classDiffListRender.virtualize ? ' · Virtualized list' : ''}
                        </p>
                        <div
                          ref={classListScrollRef}
                          className="vdlg-classdiff__list"
                          onScroll={(e) => setClassListScrollTop(e.currentTarget.scrollTop)}
                        >
                          <div style={{ height: classDiffListRender.padTop }} aria-hidden />
                          {classDiffListRender.rows.map((row) => {
                            const change = row.status as VersionChangeClass;
                            const sym = VERSION_CHANGE_SIGIL[change] ?? ' ';
                            const expanded = expandedClassDiffId === row.stableId;
                            const drill = expanded ? getClassChangeDiffs(schemaDiffSummary, row.stableId) : [];
                            const showAllProps = propDrillShowAllByClass[row.stableId] === true;
                            const drillVisible =
                              drill.length <= CLASS_PROP_DRILL_LIMIT || showAllProps
                                ? drill
                                : drill.slice(0, CLASS_PROP_DRILL_LIMIT);
                            return (
                              <div
                                key={row.stableId}
                                id={`class-diff-row-${row.stableId}`}
                                className="vdlg-classdiff__row"
                              >
                                <button
                                  type="button"
                                  onClick={() =>
                                    setExpandedClassDiffId((id) => (id === row.stableId ? null : row.stableId))
                                  }
                                  className="vdlg-classdiff__summary"
                                  data-change={change}
                                  style={{ minHeight: CLASS_DIFF_ROW_PX }}
                                  aria-expanded={expanded}
                                >
                                  <span className="vdlg-classdiff__sigil" aria-hidden>
                                    {sym}
                                  </span>
                                  <span className="vdlg-classdiff__name">{row.stableId}</span>
                                  {storedBreakingIds.has(row.stableId) && (
                                    <Badge variant="error" data-testid={`class-diff-breaking-${row.stableId}`}>
                                      Breaking
                                    </Badge>
                                  )}
                                  {row.status === 'modified' && (
                                    <span className="vdlg-classdiff__meta">
                                      {row.propertyAdded ? `+${row.propertyAdded} ` : ''}
                                      {row.propertyRemoved ? `−${row.propertyRemoved} ` : ''}
                                      {row.propertyModified ? `~${row.propertyModified} ` : ''}
                                      {row.schemaChanges?.length ? `schema ${row.schemaChanges.join(', ')}` : ''}
                                    </span>
                                  )}
                                  {row.status === 'added' && (
                                    <span className="vdlg-classdiff__meta">+{row.propertyAdded} props</span>
                                  )}
                                  {row.status === 'removed' && (
                                    <span className="vdlg-classdiff__meta">−{row.propertyRemoved} props</span>
                                  )}
                                </button>
                                {expanded && drill.length > 0 && (
                                  <div className="vdlg-classdiff__drill">
                                    <p className="vdlg-classdiff__drill-title">Property-level changes</p>
                                    {drillVisible.map((d, i) => (
                                      <div
                                        key={`${d.path}-${d.type}-${i}`}
                                        className="vdlg-classdiff__drill-row"
                                        data-change={d.type === 'added' ? 'added' : d.type === 'removed' ? 'removed' : 'modified'}
                                      >
                                        <span className="vdlg-classdiff__sigil" aria-hidden>
                                          {d.type === 'added' ? '+' : d.type === 'removed' ? '−' : '~'}
                                        </span>
                                        <span className="min-w-0 break-words">{formatPropertyDiffLine(d)}</span>
                                      </div>
                                    ))}
                                    {drill.length > CLASS_PROP_DRILL_LIMIT && (
                                      <button
                                        type="button"
                                        className="vdlg-link"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          setPropDrillShowAllByClass((prev) => ({
                                            ...prev,
                                            [row.stableId]: !showAllProps,
                                          }));
                                        }}
                                      >
                                        {showAllProps
                                          ? `Show first ${CLASS_PROP_DRILL_LIMIT} only`
                                          : `Show all ${drill.length} changes`}
                                      </button>
                                    )}
                                  </div>
                                )}
                                {expanded && drill.length === 0 && row.status === 'unchanged' && (
                                  <p className="vdlg-classdiff__drill-empty">No property-level changes.</p>
                                )}
                              </div>
                            );
                          })}
                          <div style={{ height: classDiffListRender.padBottom }} aria-hidden />
                        </div>
                      </div>
                    )}
                    <div className="vdlg-classdiff__head">
                      <h3 className="vdlg-section-title">Schema changes summary</h3>

                      {/* Filter Controls */}
                      <div className="vdlg-chips" role="group" aria-label="Filter by change type">
                        <button
                          type="button"
                          onClick={() => setDiffFilter(prev => ({ ...prev, showAdded: !prev.showAdded }))}
                          className="vdlg-chip"
                          data-tone={VERSION_CHANGE_TONE.added}
                          aria-pressed={diffFilter.showAdded}
                          title={diffFilter.showAdded ? 'Hide additions' : 'Show additions'}
                        >
                          {diffFilter.showAdded && <Check className="vdlg-chip__check" aria-hidden />}
                          <span>+ Added ({schemaDiffSummary.added.length})</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => setDiffFilter(prev => ({ ...prev, showRemoved: !prev.showRemoved }))}
                          className="vdlg-chip"
                          data-tone={VERSION_CHANGE_TONE.removed}
                          aria-pressed={diffFilter.showRemoved}
                          title={diffFilter.showRemoved ? 'Hide removals' : 'Show removals'}
                        >
                          {diffFilter.showRemoved && <Check className="vdlg-chip__check" aria-hidden />}
                          <span>- Removed ({schemaDiffSummary.removed.length})</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => setDiffFilter(prev => ({ ...prev, showModified: !prev.showModified }))}
                          className="vdlg-chip"
                          data-tone={VERSION_CHANGE_TONE.modified}
                          aria-pressed={diffFilter.showModified}
                          title={diffFilter.showModified ? 'Hide modifications' : 'Show modifications'}
                        >
                          {diffFilter.showModified && <Check className="vdlg-chip__check" aria-hidden />}
                          <span>~ Modified ({schemaDiffSummary.modified.length})</span>
                        </button>
                        {/* Reset filter button */}
                        {(!diffFilter.showAdded || !diffFilter.showRemoved || !diffFilter.showModified) && (
                          <button
                            onClick={() => setDiffFilter({ showAdded: true, showRemoved: true, showModified: true })}
                            type="button"
                            className="vdlg-link"
                            title="Show all changes"
                          >
                            Clear
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="vdlg-stat-grid">
                      {([
                        ['added', schemaDiffSummary.added.length],
                        ['removed', schemaDiffSummary.removed.length],
                        ['modified', schemaDiffSummary.modified.length],
                      ] as const).map(([change, count]) => (
                        <div key={change} className="vdlg-stat-tile" data-tone={VERSION_CHANGE_TONE[change]}>
                          <div className="vdlg-stat-tile__value">{count}</div>
                          <div className="vdlg-stat-tile__label">{VERSION_CHANGE_LABEL[change]}</div>
                        </div>
                      ))}
                    </div>

                    {/* Detailed changes */}
                    <div className="space-y-4">
                      {/* Empty state when all filters are off or no matching changes */}
                      {(!diffFilter.showAdded && !diffFilter.showRemoved && !diffFilter.showModified) ? (
                        <div className="vdlg-inline-empty">
                          <div>{VERSION_DIALOG_COPY.classDiffAllFiltered}</div>
                          <div className="hive-quiet">Enable at least one filter to see changes</div>
                        </div>
                      ) : (
                        (diffFilter.showAdded && schemaDiffSummary.added.length === 0) &&
                        (diffFilter.showRemoved && schemaDiffSummary.removed.length === 0) &&
                        (diffFilter.showModified && schemaDiffSummary.modified.length === 0) &&
                        (!diffFilter.showAdded || schemaDiffSummary.added.length === 0) &&
                        (!diffFilter.showRemoved || schemaDiffSummary.removed.length === 0) &&
                        (!diffFilter.showModified || schemaDiffSummary.modified.length === 0)
                      ) ? (
                        <div className="vdlg-inline-empty">
                          <div>{VERSION_DIALOG_COPY.classDiffNoMatch}</div>
                        </div>
                      ) : null}

                      {/* Added items */}
                      {diffFilter.showAdded && schemaDiffSummary.added.length > 0 && (
                        <div>
                          <h4 className="vdlg-changelist__title" data-tone={VERSION_CHANGE_TONE.added}>
                            <span className="vdlg-changelist__dot" aria-hidden />
                            Added ({schemaDiffSummary.added.length})
                          </h4>
                          <div className="vdlg-changelist">
                            {schemaDiffSummary.added.map((diff, idx) => (
                              <div key={idx} className="vdlg-changelist__row" data-change="added">
                                <span className="vdlg-classdiff__sigil" aria-hidden>+</span>
                                <span className="vdlg-changelist__path">{getPathLabel(diff.path)}</span>
                                <span className="hive-quiet">({diff.itemType})</span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* Removed items */}
                      {diffFilter.showRemoved && schemaDiffSummary.removed.length > 0 && (
                        <div>
                          <h4 className="vdlg-changelist__title" data-tone={VERSION_CHANGE_TONE.removed}>
                            <span className="vdlg-changelist__dot" aria-hidden />
                            Removed ({schemaDiffSummary.removed.length})
                          </h4>
                          <div className="vdlg-changelist">
                            {schemaDiffSummary.removed.map((diff, idx) => (
                              <div key={idx} className="vdlg-changelist__row" data-change="removed">
                                <span className="vdlg-classdiff__sigil" aria-hidden>−</span>
                                <span className="vdlg-changelist__path">{getPathLabel(diff.path)}</span>
                                <span className="hive-quiet">({diff.itemType})</span>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}

                      {/* Modified items */}
                      {diffFilter.showModified && schemaDiffSummary.modified.length > 0 && (
                        <div>
                          <h4 className="vdlg-changelist__title" data-tone={VERSION_CHANGE_TONE.modified}>
                            <span className="vdlg-changelist__dot" aria-hidden />
                            Modified ({schemaDiffSummary.modified.length})
                          </h4>
                          <div className="vdlg-changelist">
                            {schemaDiffSummary.modified.map((diff, idx) => (
                              <div key={idx} className="vdlg-changelist__row" data-change="modified">
                                <span className="vdlg-classdiff__sigil" aria-hidden>~</span>
                                <div className="flex-1">
                                  <div className="vdlg-changelist__line">
                                    <span className="vdlg-changelist__path">{getPathLabel(diff.path)}</span>
                                    <span className="hive-quiet">({diff.itemType})</span>
                                  </div>
                                  {diff.changes && diff.changes.length > 0 && (
                                    <div className="hive-quiet">Changed: {diff.changes.join(', ')}</div>
                                  )}
                                </div>
                              </div>
                            ))}
                          </div>
                        </div>
                      )}
                    </div>
                  </div>
                    )}
                  </div>
                ) : activeCompareTab === 'breaking' ? (
                  <div className="vdlg-compare__tabpanel vdlg-doc">
                    <div className="vdlg-doc__head">
                      <p className="hive-quiet vdlg-doc__note">
                        Generated from the schema diff. Stable identifiers use{' '}
                        <span className="mono">components.schemas…</span> paths. The same revision pair always yields the same text (template version is in the header).
                      </p>
                      <div className="vdlg-doc__actions">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(breakingChangesMarkdown);
                              toast.success('Breaking-changes doc copied');
                            } catch {
                              toast.error('Copy failed');
                            }
                          }}
                          title={!breakingChangesMarkdown ? 'No breaking changes to copy yet' : undefined}
                          disabled={!breakingChangesMarkdown}
                        >
                          Copy
                        </Button>
                        <Button
                          type="button"
                          variant="default"
                          size="sm"
                          onClick={appendBreakingDocToCompareTargetChangelog}
                          title={!breakingChangesMarkdown ? 'No breaking changes to append yet' : undefined}
                          disabled={!breakingChangesMarkdown}
                        >
                          Append to compare-to changelog
                        </Button>
                      </div>
                    </div>
                    <Textarea
                      readOnly
                      className="vdlg-doc__body"
                      value={breakingChangesMarkdown}
                      placeholder="Compare two versions to generate breaking-changes Markdown."
                      aria-label="Generated breaking changes markdown"
                    />
                  </div>
                ) : activeCompareTab === 'migration' ? (
                  <div className="vdlg-compare__tabpanel vdlg-doc">
                    <div className="vdlg-doc__head">
                      <p className="hive-quiet vdlg-doc__note">
                        Ordered steps for <strong>breaking</strong>{' '}
                        contract changes, tied to this revision pair. Companion to the{' '}
                        <strong>Breaking doc</strong> tab (#746) and
                        compatibility checks (#506). Template version is in the header; edit the Markdown after export if
                        needed (#502).
                      </p>
                      <div className="vdlg-doc__actions">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(migrationGuideMarkdown);
                              toast.success('Migration guide copied');
                            } catch {
                              toast.error('Copy failed');
                            }
                          }}
                          title={!migrationGuideMarkdown ? 'No migration guide to copy yet' : undefined}
                          disabled={!migrationGuideMarkdown}
                        >
                          Copy
                        </Button>
                        <Button
                          type="button"
                          variant="default"
                          className="text-xs h-8"
                          onClick={appendMigrationGuideToCompareTargetChangelog}
                          title={!migrationGuideMarkdown ? 'No migration guide to append yet' : undefined}
                          disabled={!migrationGuideMarkdown}
                        >
                          Append to compare-to changelog
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          className="text-xs h-8"
                          onClick={downloadMigrationGuideMarkdownFile}
                          title={!migrationGuideMarkdown ? 'No migration guide to download yet' : undefined}
                          disabled={!migrationGuideMarkdown}
                        >
                          Download Markdown
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          className="text-xs h-8"
                          onClick={() => {
                            const vBase = versions.find((v) => v.id === compareVersion1Id);
                            const vTo = versions.find((v) => v.id === compareVersion2Id);
                            const proj = projects.find((p) => p.id === selectedProjectId);
                            downloadMigrationGuidePdf({
                              body: migrationGuideMarkdown,
                              projectName: proj?.name ?? 'Project',
                              baseVersionLabel: vBase ? `v${vBase.version_id}` : 'base',
                              targetVersionLabel: vTo ? `v${vTo.version_id}` : 'target',
                            });
                            toast.success('PDF downloaded');
                          }}
                          title={!migrationGuideMarkdown ? 'No migration guide to download yet' : undefined}
                          disabled={!migrationGuideMarkdown}
                        >
                          Download PDF
                        </Button>
                      </div>
                    </div>
                    <Textarea
                      readOnly
                      className="vdlg-doc__body"
                      value={migrationGuideMarkdown}
                      placeholder="Compare two versions to generate a migration guide."
                      aria-label="Generated migration guide markdown"
                    />
                  </div>
                ) : COMPARE_CANVAS_ENABLED ? (
                  <div className="vdlg-compare__tabpanel">
                    {canvasCompareLoading ? (
                      <LoadingState
                        className="vdlg-canvas__loading"
                        minHeightClassName="vdlg-min-h-canvas"
                        spinnerSize="md"
                        message={VERSION_DIALOG_COPY.canvasLoading}
                      />
                    ) : canvasCompareError ? (
                      <ErrorState
                        className="vdlg-canvas__loading"
                        title="Couldn't load the canvas layouts"
                        description={canvasCompareError}
                        onRetry={() => setCanvasCompareAttempt((attempt) => attempt + 1)}
                        data-testid="compare-canvas-error"
                      />
                    ) : (
                      <PanelErrorBoundary key={canvasComparePairKey} what="the canvas comparison">
                        <VersionCanvasCompare
                          left={canvasCompareLeft}
                          right={canvasCompareRight}
                          leftLabel={`v${versions.find((v) => v.id === compareVersion1Id)?.version_id ?? '?'} (base)`}
                          rightLabel={`v${versions.find((v) => v.id === compareVersion2Id)?.version_id ?? '?'} (compare)`}
                          mode={canvasCompareViewMode}
                          diff={canvasCompareDiff}
                        />
                      </PanelErrorBoundary>
                    )}
                  </div>
                ) : null}
              </div>
            )}
          </div>
          <DialogFooter className="flex-shrink-0">
            {diffResult.length > 0 && (
              <Button
                variant="outline"
                onClick={() => {
                  setDiffResult([]);
                  setCompareSpec1('');
                  setCompareSpec2('');
                  setSchemaDiffSummary(null);
                  setClassDiffRows(null);
                  setClassDiffSearch('');
                  setExpandedClassDiffId(null);
                  setPropDrillShowAllByClass({});
                  setCanvasCompareLeft(null);
                  setCanvasCompareRight(null);
                  setCanvasCompareDiff(null);
                  setCanvasComparePairKey('');
                  setActiveCompareTab('diff');
                }}
              >
                Compare Different Versions
              </Button>
            )}
            <Button variant="outline" onClick={() => setShowCompareDialog(false)}>Close</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={FEATURE_GITLIKE && showForkDialog} onOpenChange={(open) => !forkSaving && setShowForkDialog(open)}>
        <DialogContent className="vdlg-dialog vdlg-dialog--md" aria-describedby={undefined}>
          <VersionDialogHead
            icon={<GitFork aria-hidden />}
            tone="violet"
            title="Fork to another project"
            description="Create an isolated copy of this revision in a different project. Forks are isolated copies — later changes are not synced."
          />
          <div className="vdlg-form">
            <div className="vdlg-field">
              <Label htmlFor="fork-target-project">Target project</Label>
              <Select value={forkTargetProjectId} onValueChange={setForkTargetProjectId}>
                <SelectTrigger id="fork-target-project">
                  <SelectValue placeholder="Select project" />
                </SelectTrigger>
                <SelectContent>
                  {otherProjects.map((p) => (
                    <SelectItem key={p.id} value={p.id}>
                      {p.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="vdlg-field">
              <Label>Version ID</Label>
              <Select
                value={forkAutoGenerate ? 'auto' : 'manual'}
                onValueChange={(v) => {
                  const isAuto = v === 'auto';
                  setForkAutoGenerate(isAuto);
                }}
              >
                <SelectTrigger>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="auto">Auto-generate in target project</SelectItem>
                  <SelectItem value="manual">Manual entry</SelectItem>
                </SelectContent>
              </Select>
            </div>
            {forkAutoGenerate ? (
              <div className="vdlg-field">
                <Label>Bump strategy</Label>
                <Select value={forkBumpStrategy} onValueChange={(v) => setForkBumpStrategy(v as 'patch' | 'minor')}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="patch">Patch — next {forkPreviewNext || '…'}</SelectItem>
                    <SelectItem value="minor">Minor — next minor in target</SelectItem>
                  </SelectContent>
                </Select>
              </div>
            ) : (
              <div className="vdlg-field">
                <Label htmlFor="fork-version-id">Version ID (semantic)</Label>
                <Input
                  id="fork-version-id"
                  value={forkVersionId}
                  onChange={(e) => setForkVersionId(e.target.value)}
                  placeholder="e.g. 1.0.0"
                  autoComplete="off"
                />
              </div>
            )}
            <div className="vdlg-field">
              <Label htmlFor="fork-short">Revision note</Label>
              <Input
                id="fork-short"
                value={forkDescription}
                onChange={(e) => setForkDescription(e.target.value)}
                placeholder="Short message"
                autoComplete="off"
              />
            </div>
            <div className="vdlg-field">
              <Label htmlFor="fork-changelog">Changelog (optional)</Label>
              <Textarea
                id="fork-changelog"
                value={forkChangeLog}
                onChange={(e) => setForkChangeLog(e.target.value)}
                placeholder="Markdown release notes"
                rows={3}
                className="vdlg-textarea"
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowForkDialog(false)} title={forkSaving ? 'Wait for the fork to be created' : undefined} disabled={forkSaving}>
              Cancel
            </Button>
            <Button onClick={handleForkSubmit} title={forkSaving ? 'Creating…' : !forkTargetProjectId ? 'Choose a target project first' : undefined} disabled={forkSaving || !forkTargetProjectId}>
              {forkSaving ? 'Creating…' : 'Create fork'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={FEATURE_GITLIKE && showBranchDialog} onOpenChange={(open) => !branchSaving && setShowBranchDialog(open)}>
        <DialogContent className="vdlg-dialog vdlg-dialog--sm" aria-describedby={undefined}>
          <VersionDialogHead
            icon={<GitBranchPlus aria-hidden />}
            tone="accent"
            title="Create named branch"
            description="Point a new branch name at this version snapshot in this project. Further work can advance the tip via merge workflows."
          />
          <div className="vdlg-form">
            <div className="space-y-1">
              <Label htmlFor="branch-name">Branch name</Label>
              <Input
                id="branch-name"
                value={branchNameInput}
                onChange={(e) => setBranchNameInput(e.target.value)}
                placeholder="e.g. feature/payments"
                autoComplete="off"
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowBranchDialog(false)} title={branchSaving ? 'Wait for the branch to be saved' : undefined} disabled={branchSaving}>
              Cancel
            </Button>
            <Button onClick={handleCreateBranchSubmit} title={branchSaving ? 'Saving…' : !branchNameInput.trim() ? 'Enter a branch name first' : undefined} disabled={branchSaving || !branchNameInput.trim()}>
              {branchSaving ? 'Saving…' : 'Create branch'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={FEATURE_GITLIKE && showTagDialog} onOpenChange={(open) => !tagSaving && setShowTagDialog(open)}>
        <DialogContent className="vdlg-dialog vdlg-dialog--sm" aria-describedby={undefined}>
          <VersionDialogHead
            icon={<TagIcon aria-hidden />}
            tone="honey"
            title="Create version tag"
            description={
              <>
                Attach a stable name to this schema revision (like <span className="mono">v1.0</span> or{' '}
                <span className="mono">stable</span>). Immutable tags cannot be moved or deleted afterward.
              </>
            }
          />
          <div className="vdlg-form">
            <div className="vdlg-field">
              <Label htmlFor="tag-name">Tag name</Label>
              <Input
                id="tag-name"
                value={tagNameInput}
                onChange={(e) => setTagNameInput(e.target.value)}
                placeholder="e.g. v1.0.0 or stable"
                autoComplete="off"
              />
            </div>
            <div className="vdlg-field">
              <Label htmlFor="tag-msg">Message (optional)</Label>
              <Input
                id="tag-msg"
                value={tagMessageInput}
                onChange={(e) => setTagMessageInput(e.target.value)}
                placeholder="Release notes or annotation"
                autoComplete="off"
              />
            </div>
            <div className="vdlg-field">
              <Label htmlFor="tag-channel">Channel (optional)</Label>
              <Input
                id="tag-channel"
                value={tagChannelInput}
                onChange={(e) => setTagChannelInput(e.target.value)}
                placeholder="e.g. stable, beta"
                autoComplete="off"
              />
            </div>
            <label className="vdlg-check">
              <Checkbox checked={tagImmutable} onCheckedChange={(v) => setTagImmutable(v === true)} />
              Lock tag (immutable — cannot move or delete)
            </label>
            {effectiveIsAdmin && (
              <label className="vdlg-check">
                <Checkbox checked={tagProtected} onCheckedChange={(v) => setTagProtected(v === true)} />
                Protected (only tenant admins can move or delete)
              </label>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowTagDialog(false)} title={tagSaving ? 'Wait for the tag to be saved' : undefined} disabled={tagSaving}>
              Cancel
            </Button>
            <Button onClick={handleCreateTagSubmit} title={tagSaving ? 'Saving…' : !tagNameInput.trim() ? 'Enter a tag name first' : undefined} disabled={tagSaving || !tagNameInput.trim()}>
              {tagSaving ? 'Saving…' : 'Create tag'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={FEATURE_GITLIKE && showMergeDialog}
        onOpenChange={(open) => {
          if (!open) {
            setMergeCompat(null);
            setMergeCompatGateOverride(false);
            setMergeCompatGateOverrideReason('');
          }
          if (!mergePreviewLoading && !mergeApplyLoading) setShowMergeDialog(open);
        }}
      >
        <DialogContent className="vdlg-dialog vdlg-dialog--lg" aria-describedby={undefined}>
          <VersionDialogHead
            icon={<GitMerge aria-hidden />}
            tone="violet"
            title="Merge branches"
            description="Preview uses a three-way merge of OpenAPI components against the merge-base (LCA) revision. Run Preview merge before Apply. A merge with conflicting paths cannot be applied here."
          />
          <div className="vdlg-form">
            <div className="vdlg-field">
              <Label>Source branch</Label>
              <Select value={mergeSourceBranch || '__pick__'} onValueChange={(v) => setMergeSourceBranch(v === '__pick__' ? '' : v)}>
                <SelectTrigger><SelectValue placeholder="Choose branch" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="__pick__">Choose branch</SelectItem>
                  {versionBranches.map((b) => (
                    <SelectItem key={b.id} value={b.name}>{b.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="vdlg-field">
              <Label>Target branch</Label>
              <Select value={mergeTargetBranch || '__pick__'} onValueChange={(v) => setMergeTargetBranch(v === '__pick__' ? '' : v)}>
                <SelectTrigger><SelectValue placeholder="Choose branch" /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="__pick__">Choose branch</SelectItem>
                  {versionBranches.map((b) => (
                    <SelectItem key={`t-${b.id}`} value={b.name}>{b.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            {mergePreviewData?.classification && (
              <Alert variant={mergePreviewData.classification.canAutoMerge ? 'ok' : 'danger'}>
                {mergePreviewData.classification.canAutoMerge
                  ? 'No overlapping modified or removed paths — apply is allowed if the target tip has not moved.'
                  : `Conflicts: ${mergePreviewData.classification.conflictPaths.length} path(s). This merge cannot be applied here: change one branch so the paths no longer conflict, then preview again.`}
              </Alert>
            )}
            {mergePreviewData?.classification &&
              !mergePreviewData.classification.canAutoMerge &&
              mergeConflictRows.length > 0 && (
                <VersionMergeConflictList
                  conflicts={mergeConflictRows}
                  targetBranchName={mergeTargetBranch.trim()}
                  sourceBranchName={mergeSourceBranch.trim()}
                  /* apiome-rest's merge takes no resolutions yet, so none are asked for (#7859). */
                  readOnly
                />
              )}
            {mergePreviewData?.mergeBaseVersionId != null && mergePreviewData?.classification && (
              <p className="hive-quiet">
                Merge-base revision: <span className="mono">{mergePreviewData.mergeBaseVersionId}</span>
              </p>
            )}
            {mergeCompatLoading && (
              <p className="vdlg-loading-row" role="status">
                <Loader2 className="animate-spin" aria-hidden />
                Checking backward compatibility (target tip → source tip)…
              </p>
            )}
            {mergeCompatLoading && <ColdRenderNote standalone />}
            {mergeCompat && !mergeCompatLoading && (
              <Alert
                variant={
                  mergeCompat.overall === 'safe'
                    ? 'ok'
                    : mergeCompat.overall === 'unknown'
                      ? 'neutral'
                      : 'danger'
                }
              >
                <span className="vdlg-alert__title">Backward compatibility (target tip → source tip)</span>
                <div className="vdlg-alert__body">
                  <CompatibilityReportPanel
                    overall={mergeCompat.overall}
                    findings={mergeCompat.findings}
                    ruleHits={mergeCompat.ruleHits}
                    docUrl={mergeCompat.breakingChangeDocumentationIssueUrl ?? undefined}
                    intro={
                      <span>
                        Compares generated OpenAPI for <strong>target tip</strong> (base) vs <strong>source tip</strong> (head).
                        Merge execution uses the three-way engine plus an optional project compatibility gate on the merged result.
                      </span>
                    }
                  />
                  <div className="vdlg-alert__section">
                    <ExternalCompatEvidencePanel
                      projectId={selectedProjectId}
                      baseRevisionId={mergePreviewData?.targetTipVersionId}
                      headRevisionId={mergePreviewData?.sourceTipVersionId}
                    />
                  </div>
                </div>
                {mergeCompat.mergeBlockedByCompatGate && (
                  <p className="vdlg-alert__note">
                    Project metadata enables compat gating — merge is blocked until compatibility is safe, unless a tenant
                    administrator overrides with a written justification (recorded in the workflow audit log).
                  </p>
                )}
                {mergeCompat.mergeBlockedByCompatGate && effectiveIsAdmin ? (
                  <div className="vdlg-alert__section">
                    <label className="vdlg-check vdlg-check--top">
                      <Checkbox
                        checked={mergeCompatGateOverride}
                        onCheckedChange={(checked) => {
                          const next = checked === true;
                          setMergeCompatGateOverride(next);
                          if (!next) {
                            setMergeCompatGateOverrideReason('');
                          }
                        }}
                      />
                      <span>
                        Override compatibility gate (tenant admin) — required when the gate blocks merge due to unsafe
                        target/source pair analysis
                      </span>
                    </label>
                    {mergeCompatGateOverride ? (
                      <div className="vdlg-field">
                        <Label htmlFor="merge-compat-override-reason">Justification *</Label>
                        <Textarea
                          id="merge-compat-override-reason"
                          value={mergeCompatGateOverrideReason}
                          onChange={(e) => setMergeCompatGateOverrideReason(e.target.value)}
                          rows={3}
                          placeholder="Explain why merge should proceed despite the compatibility gate (audit record)"
                          className="vdlg-textarea"
                          aria-invalid={
                            mergeCompatGateOverride && mergeCompatGateOverrideReason.trim().length === 0
                          }
                        />
                      </div>
                    ) : null}
                  </div>
                ) : null}
              </Alert>
            )}
          </div>
          <DialogFooter className="gap-2 flex-wrap">
            <Button variant="outline" onClick={() => setShowMergeDialog(false)} title={mergePreviewLoading || mergeApplyLoading ? 'Wait for the merge to finish' : undefined} disabled={mergePreviewLoading || mergeApplyLoading}>
              Close
            </Button>
            <Button variant="secondary" onClick={runMergePreview} title={mergePreviewLoading || mergeApplyLoading ? 'Wait for the merge to finish' : !mergeSourceBranch || !mergeTargetBranch ? 'Choose a source and a target branch first' : undefined} disabled={mergePreviewLoading || mergeApplyLoading || !mergeSourceBranch || !mergeTargetBranch}>
              {mergePreviewLoading ? 'Previewing…' : 'Preview merge'}
            </Button>
            <Button
              onClick={runMergeApply}
              title={mergeApplyLoading || mergePreviewLoading || mergeCompatLoading ? 'Wait for the preview to finish' : !mergeSourceBranch || !mergeTargetBranch ? 'Choose a source and a target branch first' : !mergePreviewMatchesBranches ? 'Preview this merge first' : mergeHasEngineConflicts ? 'A merge with conflicting paths cannot be applied here' : mergeCompat?.mergeBlockedByCompatGate === true ? 'The compatibility gate blocks this merge; an admin can override it with a reason' : undefined}
              disabled={
                mergeApplyLoading ||
                mergePreviewLoading ||
                mergeCompatLoading ||
                !mergeSourceBranch ||
                !mergeTargetBranch ||
                !mergePreviewMatchesBranches ||
                mergeHasEngineConflicts ||
                (mergeCompat?.mergeBlockedByCompatGate === true &&
                  !(
                    effectiveIsAdmin &&
                    mergeCompatGateOverride &&
                    mergeCompatGateOverrideReason.trim().length > 0
                  ))
              }
            >
              {mergeApplyLoading ? 'Merging…' : 'Apply merge'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog
        open={FEATURE_GITLIKE && showRollbackDialog}
        onOpenChange={(open) => {
          if (!rollbackPreviewLoading && !rollbackApplyLoading) {
            setShowRollbackDialog(open);
            if (!open) {
              setRollbackPreview(null);
              setShowRollbackConfirmAlert(false);
            }
          }
        }}
      >
        <DialogContent className="vdlg-dialog vdlg-dialog--lg" aria-describedby={undefined}>
          <VersionDialogHead
            icon={<Undo2 aria-hidden />}
            tone="danger"
            title="Rollback branch (revert-style)"
            description={
              <>
                Creates a <strong>new</strong> revision whose schema matches the selected row; the branch tip moves
                forward with <span className="mono">parent</span> pointing at the prior head. History is not rewritten.
                {rollbackTargetVersion ? (
                  <span className="vdlg-dialog__restore">
                    Restore snapshot from{' '}
                    <span className="mono">{formatVersionWithPrefix(rollbackTargetVersion.version_id)}</span>
                  </span>
                ) : null}
              </>
            }
          />
          <div className="vdlg-form">
            {versionBranches.length === 0 ? (
              <Alert variant="warn">{VERSION_DIALOG_COPY.rollbackNoBranches}</Alert>
            ) : null}
            <div className="vdlg-field">
              <Label>Branch to update</Label>
              <Select
                value={rollbackBranchName || '__pick__'}
                onValueChange={(v) => setRollbackBranchName(v === '__pick__' ? '' : v)}
              >
                <SelectTrigger>
                  <SelectValue placeholder="Choose branch" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="__pick__">Choose branch</SelectItem>
                  {versionBranches.map((b) => (
                    <SelectItem key={`rb-${b.id}`} value={b.name}>
                      {b.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="vdlg-field">
              <Label htmlFor="rollback-msg">Revision note (optional)</Label>
              <Input
                id="rollback-msg"
                value={rollbackShortMessage}
                onChange={(e) => setRollbackShortMessage(e.target.value)}
                placeholder="Defaults to a rollback summary"
                autoComplete="off"
              />
            </div>
            {rollbackPreview && (
              <>
                <Alert
                  variant={
                    rollbackPreview.compatOverall === 'safe'
                      ? 'ok'
                      : rollbackPreview.compatOverall === 'unknown'
                        ? 'neutral'
                        : 'danger'
                  }
                >
                  <span className="vdlg-alert__title">
                    Schema impact (current tip → restored content): {rollbackPreview.compatOverall ?? '—'}
                  </span>
                  <p className="vdlg-alert__note">
                    Same compatibility rules as elsewhere (#506): rolling back can remove paths or fields consumers rely on.
                  </p>
                  <div className="vdlg-alert__body">
                    <CompatibilityReportPanel
                      findings={(rollbackPreview.findings ?? []).map((f) => ({
                        id: f.id,
                        category: (f as { category?: string }).category,
                        rule: f.rule ?? '—',
                        path: f.path,
                        message: f.message,
                      }))}
                      docUrl={rollbackPreview.breakingChangeDocumentationIssueUrl ?? undefined}
                    />
                  </div>
                </Alert>
                {rollbackPreview.rollbackBlockedByCompatGate ? (
                  <Alert variant="warn" className="vdlg-note">
                    Project metadata sets <span className="mono">compatGateOnRollback</span> — apply is blocked until the
                    rollback pair is safe or policy is updated.
                  </Alert>
                ) : null}
                {(rollbackPreview.deprecationWarnings ?? []).length > 0 ? (
                  <p className="hive-quiet">
                    Deprecation warnings: {(rollbackPreview.deprecationWarnings ?? []).length} (see compatibility API / sunset
                    timeline)
                  </p>
                ) : null}
                {rollbackPreview.compatOverall && rollbackPreview.compatOverall !== 'safe' ? (
                  <label className="vdlg-check">
                    <Checkbox
                      checked={rollbackSkipCompat}
                      onCheckedChange={(checked) => setRollbackSkipCompat(checked === true)}
                    />
                    I understand this rollback may break existing consumers; proceed anyway
                  </label>
                ) : null}
              </>
            )}
          </div>
          <DialogFooter className="gap-2 flex-wrap">
            <Button
              variant="outline"
              onClick={() => setShowRollbackDialog(false)}
              title={rollbackPreviewLoading || rollbackApplyLoading ? 'Wait for the rollback to finish' : undefined}
              disabled={rollbackPreviewLoading || rollbackApplyLoading}
            >
              Close
            </Button>
            <Button
              variant="secondary"
              onClick={() => void runRollbackPreview()}
              title={rollbackPreviewLoading || rollbackApplyLoading ? 'Wait for the rollback to finish' : !rollbackBranchName || !rollbackTargetVersion ? 'Choose a branch and a target version first' : undefined}
              disabled={rollbackPreviewLoading || rollbackApplyLoading || !rollbackBranchName || !rollbackTargetVersion}
            >
              {rollbackPreviewLoading ? 'Previewing…' : 'Preview impact'}
            </Button>
            <Button
              onClick={() => setShowRollbackConfirmAlert(true)}
              title={rollbackApplyLoading || rollbackPreviewLoading ? 'Wait for the preview to finish' : !rollbackPreview?.branchTipRevisionId ? 'Preview the impact first' : rollbackPreview.rollbackBlockedByCompatGate === true ? 'The compatibility gate blocks this rollback' : Boolean(rollbackPreview.compatOverall) && rollbackPreview.compatOverall !== 'safe' && !rollbackSkipCompat ? 'The rollback is not compatible; tick skip compatibility to apply it anyway' : undefined}
              disabled={
                rollbackApplyLoading ||
                rollbackPreviewLoading ||
                !rollbackPreview?.branchTipRevisionId ||
                rollbackPreview.rollbackBlockedByCompatGate === true ||
                (Boolean(rollbackPreview.compatOverall) &&
                  rollbackPreview.compatOverall !== 'safe' &&
                  !rollbackSkipCompat)
              }
            >
              Apply rollback
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={showRollbackConfirmAlert}
        onOpenChange={(open) => {
          if (!rollbackApplyLoading) setShowRollbackConfirmAlert(open);
        }}
      >
        <AlertDialogContent className="vdlg-dialog vdlg-dialog--sm">
          <AlertDialogHeader>
            <AlertDialogTitle>Roll back?</AlertDialogTitle>
            <AlertDialogDescription asChild>
              <dl className="vdlg-kv">
                <dt>Target revision id</dt>
                <dd className="mono">{rollbackTargetVersion?.id ?? '—'}</dd>
                <dt>Committed UTC</dt>
                <dd className="mono">
                  {rollbackTargetVersion ? formatRevisionTimestampUtc(rollbackTargetVersion.created_at) : '—'}
                </dd>
                <dt>Impact</dt>
                <dd>
                  {rollbackPreview?.impactSummary != null ? (
                    <>
                      ~{rollbackPreview.impactSummary.changedEntityCount} entities differ vs branch tip (+
                      {rollbackPreview.impactSummary.added} added, −{rollbackPreview.impactSummary.removed} removed,{' '}
                      {rollbackPreview.impactSummary.modified} modified)
                    </>
                  ) : (
                    VERSION_DIALOG_COPY.rollbackNoPreview
                  )}
                </dd>
              </dl>
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={rollbackApplyLoading}>Cancel</AlertDialogCancel>
            <Button
              variant="destructive"
              title={rollbackApplyLoading ? 'Rolling back…' : !rollbackPreview?.branchTipRevisionId ? 'Preview the impact first' : undefined}
              disabled={rollbackApplyLoading || !rollbackPreview?.branchTipRevisionId}
              onClick={() => void runRollbackApply()}
            >
              {rollbackApplyLoading ? 'Rolling back…' : 'Roll back'}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Relationship graph (#322) — gated with the rest of git-like UI. */}
      <RelationshipGraphDialog
        open={FEATURE_GITLIKE && showRelationshipGraphDialog}
        onOpenChange={setShowRelationshipGraphDialog}
        version={relationshipGraphVersion}
        projectName={projects.find(p => p.id === relationshipGraphVersion?.project_id)?.name ?? ''}
        classesWithProperties={relationshipGraphClasses}
        isLoading={isLoadingRelationshipGraph}
        error={relationshipGraphError}
        onRetry={relationshipGraphVersion ? () => void handleShowRelationshipGraph(relationshipGraphVersion) : undefined}
      />

      {/* Class heatmap (#560). */}
      <ClassHeatmapDialog
        open={showHeatmapDialog}
        onOpenChange={setShowHeatmapDialog}
        version={heatmapVersion}
        projectName={projects.find(p => p.id === heatmapVersion?.project_id)?.name ?? ''}
        classes={heatmapClasses}
        isLoading={isLoadingHeatmap}
        error={heatmapError}
        onRetry={heatmapVersion ? () => void handleShowHeatmap(heatmapVersion) : undefined}
      />
    </Page>
  );
};

export default Versions;

