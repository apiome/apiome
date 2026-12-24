'use client';

/**
 * The Catalog item detail screen (HIVE-7.2, #5319; originally MFI-23.9, #4018).
 *
 * Authority: `docs/mockups/sources/catalog-item.html` and its **Notes → Keeps (1:1)** list.
 *
 * This is the "what was imported, where it came from, and what became of it" screen — the
 * `publishable = false` slice of projects (MFI-23.1), read-only by design: there is no Publish
 * and no Edit here, because a catalog item is minted by the import routing (MFI-23.7) rather
 * than authored.
 *
 * ### What this file is, after the redesign
 *
 * A shell. It owns the one read (`/api/catalog/{id}`), the deep links, the tab state and the
 * three dialogs; everything it used to *draw* now lives in a pane. The rules it used to decide
 * inline — which of two quality numbers the orbs show, when Convert and Export disappear, what
 * the converted strip says, how the four provenance steps are worded — are
 * `components/ade/catalog/detail/catalogItemView.ts`, so they are assertable without mounting
 * a screen.
 *
 * ### The eight panes
 *
 * All eight stay mounted (`hidden` on the inactive ones, which also removes them from the
 * accessibility tree) so deep-linked state survives a tab switch, and every pane that fetches
 * does so lazily off its `active` flag:
 *
 *  1. **Overview** — the normalized surface, its composition, the model's observability and
 *     the parsed entity groups.
 *  2. **Format details** — the imported payload in its *own* vocabulary (CPDO-2.1), hosting
 *     the X12 interchange inspector and the capability panel.
 *  3. **Source & code** — the raw imported source, read-only, in Monaco (MFI-25.4).
 *  4. **Provenance** — the import as its actual journey: intake → detection → normalization →
 *     catalog record.
 *  5. **Conversions** — the evidence history (CPDO-3.3), each row replaying the exact stored
 *     snapshot it was approved with, with the projection graph and its evidence drawer.
 *  6. **Lint & score** — the axes, the source-format checks, the findings and the Waive dialog.
 *  7. **Test bench** — validate or generate payloads against this item's schemas (IXH-5.3).
 *  8. **Versions** — the tick-any-two revision timeline and its inline diff (MFI-25.7).
 *
 * ### Deep links
 *
 * `?tab=` opens any pane; `?tab=source&sourcePath=&line=` is the CI/compatibility link
 * (CLX-2.3) and wins outright; `?tab=format&node=` addresses one construct inside the native
 * analysis. `catalogDetailTabFromQuery` is the single rule that resolves the three.
 *
 * The address also *follows* the reader (MFI-28.8): every pane switch goes through `selectTab`,
 * which replaces the current history entry with `catalogDetailTabSearch`'s query — shallow, so
 * nothing is refetched and Back still leaves the item rather than stepping through its tabs.
 * Overview is the bare route.
 *
 * ### A removed format (#8015)
 *
 * An item whose source format Apiome no longer supports (`formatSupported: false` from REST,
 * read through `isFormatSupported`) still opens, read-only: a "Format no longer supported"
 * notice sits above the panes, every verb that converts, exports, re-imports, refreshes, lints
 * or edits it is withdrawn (`catalogDetailActions`), and View code and the original-source
 * download stay.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import {
  Binary,
  BookKey,
  Code2,
  FileOutput,
  FlaskConical,
  GitBranch,
  GitMerge,
  Layers,
  LayoutDashboard,
  Network,
  PanelsTopLeft,
  Route,
  ShieldCheck,
  Tags,
  Workflow,
  ArrowUpCircle,
  Download,
} from 'lucide-react';
import { OpenapiUpgradeDialog } from '@/app/components/ade/openapi-upgrade/OpenapiUpgradeDialog';
import { DependenciesPanel } from '@/app/components/ade/graph/DependenciesPanel';
import { CatalogFactsPanel } from '@/app/components/ade/catalogFacts/CatalogFactsPanel';
import { CatalogSubjectsPanel } from '@/app/components/ade/schemaRegistry/CatalogSubjectsPanel';
import ArazzoWorkflowsPanel from '@/app/components/ade/workflows/ArazzoWorkflowsPanel';
import { isRegistryFormat } from '@lib/schema-registry';

import { parseCompatibilitySourceQuery } from '@lib/compatibility-source-link';
import { ContractsLink } from '@/app/components/ade/contracts/ContractsLink';
import { useProjectContracts } from '@/app/components/ade/contracts/useProjectContracts';
import { checkRoute } from '@lib/contracts-check';
import DownloadOriginalButton from '@/app/components/ade/versions/DownloadOriginalButton';
import { useAuthSession } from '@lib/auth/session-client';
import { useMyPermissions } from '@/app/components/ade/access/useMyPermissions';
import { isFeatureReleased } from '@lib/feature-release';

import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { Avatar } from '@/app/components/ui/Avatar';
import { Alert, AlertDescription, AlertTitle } from '@/app/components/ui/Alert';
import { Badge } from '@/app/components/ui/Badge';
import { Button } from '@/app/components/ui/Button';
import { ErrorState } from '@/app/components/ui/ErrorState';
import { Ring } from '@/app/components/ui/metrics';
import { TAB_COUNT_CLASS, TAB_LIST_CLASS, tabTriggerClass } from '@/app/components/ui/tabStyles';
import { FormatPill } from '@/app/components/ui/catalog/FormatPill';
import { ProtocolPill } from '@/app/components/ui/catalog/ProtocolPill';
import { SourceBadge } from '@/app/components/ui/catalog/SourceBadge';
import { SuiteRegressionBadge } from '@/app/components/ade/dashboard/SuiteRegressionBadge';
import { ProjectQualityHistoryDialog } from '@/app/components/ade/dashboard/ProjectQualityHistoryDialog';
import { CatalogLintReportDialog } from '@/app/components/ade/dashboard/catalog/CatalogLintReportDialog';
import { ConversionPreviewDialog } from '@/app/components/ade/dashboard/catalog/ConversionPreviewDialog';
import ExportDialog from '@/app/components/ade/dashboard/export/ExportDialog';
import { CatalogConversionHistoryPanel } from '@/app/components/ade/dashboard/catalog/CatalogConversionHistoryPanel';
import { CatalogFormatDetailPanel } from '@/app/components/ade/dashboard/catalog/CatalogFormatDetailPanel';
import { CatalogLintPanel } from '@/app/components/ade/dashboard/catalog/CatalogLintPanel';
import { CatalogRelatedArtifactsPanel } from '@/app/components/ade/dashboard/catalog/CatalogRelatedArtifactsPanel';
import { CatalogSourceViewer } from '@/app/components/ade/dashboard/catalog/CatalogSourceViewer';
import { CatalogVersionsPanel } from '@/app/components/ade/dashboard/catalog/CatalogVersionsPanel';
import { SchemaTestBench } from '@/app/components/ade/dashboard/test-bench/SchemaTestBench';
import { deriveParsedSummaryNote, type CatalogParsedGroup } from '@/app/components/ade/dashboard/catalog/CatalogParsedModel';
import {
  CATALOG_LIST_HREF,
  CatalogConvertedStrip,
  CatalogItemOverview,
  CatalogItemProvenance,
  CatalogDriftBanner,
  CatalogDriftPanel,
  CatalogItemRefreshCard,
  CatalogItemUploadCard,
  CatalogReuploadDialog,
  CatalogStaleUploadBanner,
  reuploadResultText,
  useCatalogItemUpload,
  type CatalogReuploadResult,
  catalogDetailActions,
  catalogDetailBreadcrumb,
  catalogDetailIdLine,
  catalogDetailDescription,
  catalogDetailLifecycle,
  catalogDetailOrbs,
  catalogDetailStatusLabel,
  catalogDetailTabFromQuery,
  catalogDetailTabSearch,
  catalogDetailTabs,
  catalogFormatNodeHref,
  isCatalogDetailReadonly,
  type CatalogDetailTabId,
  type CatalogNormalizedSummary,
  type CatalogSourceDescriptor,
} from '@/app/components/ade/catalog/detail';
import { driftVersionsSearch, type CatalogDriftBadgeData } from '@/app/components/ade/catalog/catalogDriftModel';
import { exportStudioHref } from '@/app/components/ade/dashboard/export/exportStudioLink';
import { CATALOG_EXPORT_VS_CONVERT_COPY, type CatalogConversion } from '@/app/utils/catalog-conversion';
import { catalogEntityAnchorId } from '@/app/utils/catalog-lint-panel';
import { resolveCatalogFormat, resolveCatalogSource } from '@/app/utils/catalog-format-registry';
import {
  FORMAT_UNSUPPORTED_DESCRIPTION,
  FORMAT_UNSUPPORTED_TITLE,
  isFormatSupported,
} from '@/app/utils/catalog-item-format-supported';
import type { CatalogProvenanceSummary } from '@/app/utils/catalog-provenance';
import { useProjectQualityHistory } from '@/app/hooks/useQualityHistory';
import type { AnalysisSummary } from '@/app/utils/catalog-payload-analysis';
import type { RelatedArtifact } from '@/app/utils/catalog-related-artifacts';
import { cn } from '@lib/utils';
import { CatalogDetailSkeleton } from '@/app/components/ade/catalog/CatalogSkeletons';
import { CatalogCategoryRow } from '@/app/components/ade/catalog/CatalogCard';
import { CatalogCategoriesDialog } from '@/app/components/ade/catalog/CatalogCategoriesDialog';
import { scrollBehavior } from '@lib/motion';

/** The detail payload (MFI-23.2 envelope + the MFI-23.9 `summary`/`source` enrichments). */
interface CatalogItemDetail {
  id: string;
  name: string;
  slug?: string | null;
  description?: string | null;
  enabled: boolean;
  deleted_at: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  creator_name?: string | null;
  creator_email?: string | null;
  metadata?: Record<string, unknown> | null;
  qualityScore?: number | null;
  qualityGrade?: string | null;
  publishable?: boolean;
  sourceFormat?: string | null;
  protocol?: string | null;
  formatMetadata?: Record<string, unknown> | null;
  toolVersions?: Record<string, unknown> | null;
  summary?: CatalogNormalizedSummary;
  /** The normalized, paradigm-tagged parsed entity groups (MFI-25.2); `[]`/absent when unavailable. */
  parsed?: CatalogParsedGroup[] | null;
  /** FMT-8.6: per-class construct counts (declared / inferred / synthesized) and the inferred ratio. */
  provenanceSummary?: CatalogProvenanceSummary | null;
  /** The tree-free native-payload-analysis summary (CPDO-1.1, #4794). */
  analysis?: AnalysisSummary | null;
  source?: CatalogSourceDescriptor;
  /** The convert-to-OpenAPI back-link (MFI-23.11): present once the item has been converted. */
  conversion?: CatalogConversion | null;
  /**
   * `false` when the item's source format was removed from Apiome (#8015): the item opens
   * read-only. Absent (an older REST build) reads as supported — see `isFormatSupported`.
   */
  formatSupported?: boolean | null;
  /** The newest undismissed drift a live refresh recorded (MFI-31.3); null for none. */
  drift?: CatalogDriftBadgeData | null;
  /** Cross-format identity group (MFI-6.4, #4410). */
  identityGroupId?: string | null;
  relatedArtifacts?: RelatedArtifact[];
  /** Categorization (MFI-6.3): derived paradigm, manual domain, free-form tags. */
  paradigm?: string | null;
  domain?: string | null;
  tags?: string[];
}

/** Element-id prefix shared by the tab bar and the panes so their ARIA wiring lines up. */
const ID_PREFIX = 'catalog-detail';

/** The DOM id of a tab button, so a panel's `aria-labelledby` can point back at it. */
function tabId(id: CatalogDetailTabId): string {
  return `${ID_PREFIX}-tab-${id}`;
}

/** The DOM id of a tab panel, so a tab's `aria-controls` can point at it. */
function panelId(id: CatalogDetailTabId): string {
  return `${ID_PREFIX}-panel-${id}`;
}

/** The glyph each tab leads with — the mockup's icons, resolved from the view model's key. */
const TAB_GLYPH: Readonly<Record<string, typeof LayoutDashboard>> = {
  overview: LayoutDashboard,
  format: Binary,
  source: Code2,
  provenance: Route,
  conversions: GitMerge,
  lint: ShieldCheck,
  'test-bench': FlaskConical,
  versions: GitBranch,
  dependencies: Network,
  subjects: BookKey,
  workflows: Workflow,
};

/** The empty summary a payload without one degrades to. */
const EMPTY_SUMMARY: CatalogNormalizedSummary = {
  services: null,
  operations: null,
  types: null,
  channels: null,
};

/**
 * One detail pane.
 *
 * Every pane stays mounted so deep-linked state survives a tab switch; the inactive ones are
 * `hidden`, which also takes them out of the accessibility tree.
 */
function TabPanel({
  id,
  active,
  children,
}: {
  id: CatalogDetailTabId;
  active: CatalogDetailTabId;
  children: React.ReactNode;
}) {
  return (
    <div
      role="tabpanel"
      id={panelId(id)}
      aria-labelledby={tabId(id)}
      tabIndex={0}
      hidden={active !== id}
      data-testid={`catalog-detail-pane-${id}`}
      className="cid-pane"
    >
      {children}
    </div>
  );
}

/** One header orb: the ring plus its caps label, as a button when there is something to open. */
function HeaderOrb({
  label,
  title,
  testId,
  onClick,
  children,
}: {
  label: string;
  title: string;
  testId: string;
  onClick?: () => void;
  children: React.ReactNode;
}) {
  if (!onClick) {
    return (
      <span className="cid-orb" data-testid={testId}>
        {children}
        <span className="cid-orb__label">{label}</span>
      </span>
    );
  }
  return (
    <button type="button" className="cid-orb" data-testid={testId} onClick={onClick} title={title}>
      {children}
      <span className="cid-orb__label">{label}</span>
    </button>
  );
}

export function CatalogItemDetailClient({
  itemId,
  designerPreviewHref = null,
}: {
  itemId: string;
  /**
   * The Designer's read-only preview of this item (MFI-23.12, #4021), or `null` when the tenant is
   * not entitled to the Designer suite — then the header does not offer it.
   */
  designerPreviewHref?: string | null;
}) {
  const router = useRouter();
  const searchParams = useSearchParams();
  // The Test bench scopes its saved payloads to the current tenant (IXH-5.3).
  const { data: session } = useAuthSession();
  const currentTenantId =
    (session?.user as { current_tenant_id?: string } | undefined)?.current_tenant_id ?? null;
  /* What the viewer's role may write (RC6-H5): Convert and Categorize only for a role that can. */
  const permissions = useMyPermissions(Boolean(currentTenantId));

  const sourceDeepLink = useMemo(() => parseCompatibilitySourceQuery(searchParams), [searchParams]);

  const [item, setItem] = useState<CatalogItemDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [qualityOpen, setQualityOpen] = useState(false);
  const [lintOpen, setLintOpen] = useState(false);
  const [convertOpen, setConvertOpen] = useState(false);
  /** The in-place export dialog, used while the Export studio is unreleased. */
  const [exportOpen, setExportOpen] = useState(false);
  /** The categorize dialog (MFI-6.3). */
  const [categorizeOpen, setCategorizeOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<CatalogDetailTabId>('overview');
  // The counts the three counted panes report once they have loaded (MFI-25.1 tab chips).
  const [tabCounts, setTabCounts] = useState<{
    conversions: number | null;
    lint: number | null;
    versions: number | null;
    subjects: number | null;
    workflows: number | null;
  }>({ conversions: null, lint: null, versions: null, subjects: null, workflows: null });
  // A lint finding deep-link (MFI-28.2) wants to scroll to this Overview entity once it mounts.
  const [pendingAnchor, setPendingAnchor] = useState<string | null>(null);
  const [highlightedAnchor, setHighlightedAnchor] = useState<string | null>(null);
  // A source location the Format details pane asked the Source viewer to reveal (CPDO-2.1); it
  // overrides the `?line=` compatibility deep link while set. `range` carries the exact
  // characters when the analyzer recorded them (CPDO-2.2), so the viewer selects the construct
  // rather than merely centring the line it starts on.
  const [sourceFocus, setSourceFocus] = useState<{
    line: number;
    file: string | null;
    range: { offset: number; length: number } | null;
    label: string | null;
  } | null>(null);

  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  /**
   * Open a pane and record it in the address (MFI-28.8) — the one way a *reader's* action
   * switches panes, so the URL a teammate is sent always names the pane on screen.
   *
   * `history.replaceState` is Next's shallow-routing path: `useSearchParams` sees the change,
   * the deep-link effect below resolves it back to the same pane, and nothing reloads.
   *
   * @param id The pane to open.
   */
  const selectTab = useCallback((id: CatalogDetailTabId) => {
    setActiveTab(id);
    try {
      const search = catalogDetailTabSearch(window.location.search, id);
      if (search === window.location.search) return;
      const url = `${window.location.pathname}${search}${window.location.hash}`;
      window.history.replaceState(window.history.state, '', url);
    } catch {
      // The address is a convenience; the pane has already switched.
    }
  }, []);

  /**
   * The banner's "See what changed" (MFI-31.3): open the Versions pane on one drift event and
   * record it in the address, so the link a teammate is sent opens the same drift.
   *
   * @param eventId The drift event.
   */
  const openDrift = useCallback((eventId: string) => {
    setActiveTab('versions');
    try {
      const url = `${window.location.pathname}${driftVersionsSearch(window.location.search, eventId)}${window.location.hash}`;
      window.history.replaceState(window.history.state, '', url);
    } catch {
      // The address is a convenience; the pane has already switched.
    }
  }, []);

  /** The drift event the address names (`?drift=`), for the Versions pane's "What changed". */
  const requestedDriftId = searchParams.get('drift');
  /** The two versions "What changed" asked the timeline to diff. */
  const [driftPair, setDriftPair] = useState<{ base: string; head: string } | null>(null);
  /** The drift the reader dismissed on this visit, so the banner and the panel agree at once. */
  const [dismissedDriftId, setDismissedDriftId] = useState<string | null>(null);

  /** "View code" (and any deep link into the raw source) jumps to the Source & code pane. */
  const showSourceTab = useCallback(() => selectTab('source'), [selectTab]);

  // Compatibility / CI deep links open the Source pane; any other `?tab=` naming a known pane
  // opens that pane. An unknown value leaves the reader where they are.
  useEffect(() => {
    const requested = catalogDetailTabFromQuery(searchParams.get('tab'), sourceDeepLink);
    if (requested) setActiveTab(requested);
  }, [searchParams, sourceDeepLink]);

  /** The analysis node a `?node=` deep link wants the Format details pane to reveal. */
  const focusNodeId = searchParams.get('node');

  /** Reveal a native-analysis node's source location in the Source & code pane. */
  const showSourceLine = useCallback(
    (
      line: number,
      file: string | null,
      range?: { offset: number; length: number } | null,
      label?: string | null,
    ) => {
      setSourceFocus({ line, file, range: range ?? null, label: label ?? null });
      selectTab('source');
    },
    [selectTab],
  );

  /** The shareable address of one analysis node — `?tab=format&node=<id>` on this route. */
  const nodeHref = useCallback((nodeId: string) => catalogFormatNodeHref(itemId, nodeId), [itemId]);

  /** Follow a lint finding to its parsed entity: switch to Overview and queue the scroll. */
  const navigateToEntity = useCallback((name: string) => {
    setPendingAnchor(catalogEntityAnchorId(name));
    selectTab('overview');
  }, [selectTab]);

  // Once Overview is active and its content has mounted, scroll the pending entity into view
  // and highlight it. Runs after commit so the anchor element exists.
  useEffect(() => {
    if (activeTab !== 'overview' || !pendingAnchor) return;
    const el = document.getElementById(pendingAnchor);
    if (el) {
      el.scrollIntoView({ behavior: scrollBehavior(), block: 'center' });
      setHighlightedAnchor(pendingAnchor);
    }
    setPendingAnchor(null);
  }, [activeTab, pendingAnchor]);

  // Clear the deep-link highlight after a short, self-cancelling delay.
  useEffect(() => {
    if (!highlightedAnchor) return undefined;
    const timer = setTimeout(() => setHighlightedAnchor(null), 2500);
    return () => clearTimeout(timer);
  }, [highlightedAnchor]);

  // SCT-6.7 (#7409): the contract count and latest verdicts of the item and its revisions.
  const contracts = useProjectContracts(itemId);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`/api/catalog/${encodeURIComponent(itemId)}`);
      const data = await res.json();
      if (!res.ok || !data?.success || !data.item) {
        setError(data?.error || 'Library item not found.');
        setItem(null);
      } else {
        setItem(data.item as CatalogItemDetail);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load library item.');
      setItem(null);
    } finally {
      setLoading(false);
    }
  }, [itemId]);

  useEffect(() => {
    void load();
  }, [load]);

  /* RAR-6.2: whether the item is an upload that may be stale — read once, shared by the banner
     above the panes and the Uploaded file card on the Provenance tab. */
  const {
    upload,
    error: uploadError,
    setUpload,
  } = useCatalogItemUpload(itemId, Boolean(item && !item.deleted_at));
  const [reuploadOpen, setReuploadOpen] = useState(false);
  const [reuploadKey, setReuploadKey] = useState(0);
  const [reuploadResult, setReuploadResult] = useState<string | null>(null);
  const openReupload = useCallback(() => {
    setReuploadKey((key) => key + 1);
    setReuploadOpen(true);
  }, []);
  /** After a re-upload: show what it did, and reload the item when it added a version. */
  const handleReuploaded = useCallback(
    (result: CatalogReuploadResult) => {
      setUpload(result.upload);
      setReuploadResult(reuploadResultText(result));
      if (result.status === 'changed') void load();
    },
    [load, setUpload],
  );

  /* COA-2.6: the Upgrade OpenAPI version dialog, mounted with a fresh key per open. */
  const [upgradeOpen, setUpgradeOpen] = useState(false);
  const [upgradeKey, setUpgradeKey] = useState(0);
  const openUpgrade = useCallback(() => {
    setUpgradeKey((key) => key + 1);
    setUpgradeOpen(true);
  }, []);

  /** After a conversion (MFI-23.11), reload so the back-link appears and Convert relabels. */
  const handleConverted = useCallback(() => {
    void load();
  }, [load]);

  const setConversionsCount = useCallback(
    (count: number) => setTabCounts((prev) => (prev.conversions === count ? prev : { ...prev, conversions: count })),
    [],
  );
  const setLintCount = useCallback(
    (count: number) => setTabCounts((prev) => (prev.lint === count ? prev : { ...prev, lint: count })),
    [],
  );
  const setVersionsCount = useCallback(
    (count: number) => setTabCounts((prev) => (prev.versions === count ? prev : { ...prev, versions: count })),
    [],
  );
  const setSubjectsCount = useCallback(
    (count: number) => setTabCounts((prev) => (prev.subjects === count ? prev : { ...prev, subjects: count })),
    [],
  );
  const setWorkflowsCount = useCallback(
    (count: number) => setTabCounts((prev) => (prev.workflows === count ? prev : { ...prev, workflows: count })),
    [],
  );

  /** **Export** — the in-place Export dialog for this item's latest revision. */
  const handleExport = useCallback(() => setExportOpen(true), []);

  /**
   * **Export to another format…** (MFX-41.2, E1-1 #6217) — Export studio with this item as the
   * source, the power path with the full verify-then-generate flow. Carries the launch origin (so
   * the studio's back link returns to Catalog) and the source format (so the redundant same-format
   * target is hidden). Unlike Convert, this never mints a Project and never mutates the item.
   * Offered only while the studio is released, from the header's ⋯ menu.
   */
  const handleExportStudio = useCallback(() => {
    if (!item || !isFeatureReleased('export-studio')) return;
    router.push(
      exportStudioHref({
        artifact: item.id,
        label: item.name,
        origin: 'catalog',
        sourceFormat: item.sourceFormat ?? null,
      }),
    );
  }, [item, router]);

  // The orbs reuse the project quality machinery — a catalog item's id *is* a project id.
  // The server's history (QOT-1.1, #7923), the same for everyone in the workspace.
  const qualityHistory = useProjectQualityHistory(item?.id);
  const orbs = useMemo(
    () => (item ? catalogDetailOrbs(item, qualityHistory) : null),
    [item, qualityHistory],
  );

  const openQualityReport = useCallback(() => {
    if (!item || !orbs) return;
    if (orbs.qualityOpensLintReport) setLintOpen(true);
    else setQualityOpen(true);
  }, [item, orbs]);

  // Subjects (CDG-4.5) is a schema item's tab: Avro, JSON Schema or Protobuf. It and
  // Dependencies (CDG-3.4) wait for their features' release (lib/feature-release.ts).
  const hasSubjects = isFeatureReleased('schema-registry') && isRegistryFormat(item?.sourceFormat);
  const hasDependencies = isFeatureReleased('dependency-graph');
  // Workflows (COA-1.3) is an Arazzo item's tab: its workflows as steps and a step graph.
  const hasWorkflows = item?.sourceFormat === 'arazzo';
  const tabs = useMemo(
    () =>
      catalogDetailTabs(tabCounts, {
        subjects: hasSubjects,
        dependencies: hasDependencies,
        workflows: hasWorkflows,
      }),
    [tabCounts, hasSubjects, hasDependencies, hasWorkflows]
  );

  // A `?tab=subjects`, `?tab=dependencies` or `?tab=workflows` link to an item without that tab
  // opens Overview.
  useEffect(() => {
    if (item && !hasSubjects && activeTab === 'subjects') setActiveTab('overview');
    if (item && !hasWorkflows && activeTab === 'workflows') setActiveTab('overview');
    if (!hasDependencies && activeTab === 'dependencies') setActiveTab('overview');
  }, [item, hasSubjects, hasDependencies, hasWorkflows, activeTab]);

  /** Select and focus the tab at `index`, wrapping around the ends (WAI-ARIA automatic activation). */
  const focusTab = useCallback(
    (index: number) => {
      const count = tabs.length;
      const next = ((index % count) + count) % count;
      selectTab(tabs[next].id);
      tabRefs.current[next]?.focus();
    },
    [tabs, selectTab],
  );

  if (loading && !item) {
    // The page's own header, tab strip and Overview, pending (MFI-28.6) — not a spinner. Only on
    // the first read: a reload after a convert or a link change keeps the page (and the open
    // tab's state) on screen rather than flashing back to the skeleton (RC6-H3, #6210).
    return <CatalogDetailSkeleton />;
  }

  if (error || !item) {
    return (
      <Page>
        <PageHeader
          breadcrumb={[{ label: 'API Library', href: CATALOG_LIST_HREF }]}
          title="Library item"
        />
        <PageBody>
          <ErrorState
            data-testid="catalog-detail-error"
            title="Library item unavailable"
            description={error || 'It may have been deleted — go back to the API Library.'}
            onRetry={() => void load()}
            action={
              <Button variant="outline" onClick={() => router.push(CATALOG_LIST_HREF)}>
                Back to API Library
              </Button>
            }
          />
        </PageBody>
      </Page>
    );
  }

  const lifecycle = catalogDetailLifecycle(item);
  const actions = catalogDetailActions(item, permissions.can);
  const source = item.source ?? null;
  const resolvedSource = resolveCatalogSource(item.formatMetadata, item.metadata);
  // The item's format hue washes the header and fills the avatar (facelift "color" / "hex").
  const formatTone = resolveCatalogFormat(item.sourceFormat)?.tone;
  const summary = item.summary ?? EMPTY_SUMMARY;
  const parsed = item.parsed ?? [];
  const entityNames = parsed.flatMap((group) => group.entities.map((entity) => entity.name));
  const sourceHref = `/api/catalog/${encodeURIComponent(item.id)}/source`;
  // #8015: a removed format is read-only — no lint report, no quality report that opens one.
  const formatSupported = isFormatSupported(item);

  return (
    <Page>
      <PageHeader
        mood="identity"
        formatTone={formatTone}
        leading={<Avatar shape="hex" size="xl" name={item.name} seed={item.id} data-fmt-tone={formatTone} />}
        breadcrumb={catalogDetailBreadcrumb(item)}
        title={item.name}
        truncateTitle
        badge={
          <Badge status={lifecycle} dot data-testid="catalog-detail-status">
            {catalogDetailStatusLabel(item)}
          </Badge>
        }
        description={
          <>
            <span className="mono cid-idline">{catalogDetailIdLine(item)}</span>
            {' — '}
            {catalogDetailDescription(item)}
          </>
        }
        meta={
          <div className="cid-meta">
            <FormatPill format={item.sourceFormat} />
            <ProtocolPill protocol={item.protocol} />
            {resolvedSource ? <SourceBadge source={resolvedSource} /> : null}
            {/* IXH-5.7: appears only when a saved suite's newest run regressed. The mockup makes
                it a link — the verdict diff it names lives in the Test bench pane. */}
            <SuiteRegressionBadge
              surface="catalog"
              artifact={item.slug || item.id}
              onSelect={() => selectTab('test-bench')}
            />
            {/* SCT-6.7: the item's contracts, and a check against its newest revision. */}
            {contracts ? (
              <ContractsLink
                project={item.slug || item.id}
                contracts={contracts.contracts}
                verdict={contracts.verdict}
                testId="catalog-detail-contracts"
              />
            ) : null}
            {item.paradigm === 'rest' && (summary.operations ?? 0) > 0 ? (
              <Link href={checkRoute({ project: item.slug || item.id })} className="ctx-link" data-testid="catalog-detail-check">
                Check a payload
              </Link>
            ) : null}
            {/* MFI-6.3: the item's domain and tags, and the way to change them. */}
            <CatalogCategoryRow item={item} />
            {actions.categorize.shown ? (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => setCategorizeOpen(true)}
                data-testid="catalog-detail-categorize"
              >
                <Tags aria-hidden />
                {item.domain || (item.tags ?? []).length > 0 ? 'Edit categories' : 'Categorize…'}
              </Button>
            ) : null}
          </div>
        }
        overflow={
          actions.exportStudio.shown || actions.upgradeOpenapi.shown
            ? {
                items: [
                  ...(actions.exportStudio.shown
                    ? [
                        {
                          id: 'export-studio',
                          label: 'Export to another format…',
                          icon: PanelsTopLeft,
                          onSelect: handleExportStudio,
                        },
                      ]
                    : []),
                  ...(actions.upgradeOpenapi.shown
                    ? [
                        {
                          id: 'upgrade-openapi',
                          label: 'Upgrade OpenAPI version…',
                          icon: ArrowUpCircle,
                          onSelect: openUpgrade,
                        },
                      ]
                    : []),
                ],
              }
            : undefined
        }
        actions={
          <>
            <div className="cid-orbs">
              <HeaderOrb
                label="Quality"
                title="Open quality score history"
                testId="catalog-detail-quality-orb"
                onClick={formatSupported && orbs?.quality != null ? openQualityReport : undefined}
              >
                <Ring score={orbs?.quality ?? null} label="Quality score" size="lg" />
              </HeaderOrb>
              <HeaderOrb
                label="Lint"
                title="Open lint report"
                testId="catalog-detail-lint-orb"
                onClick={formatSupported && orbs?.grade ? () => setLintOpen(true) : undefined}
              >
                <Ring
                  score={orbs?.quality ?? null}
                  grade={orbs?.grade ?? null}
                  display="grade"
                  label="Lint grade"
                  size="lg"
                />
              </HeaderOrb>
            </div>
            {/* The CTAs stack as the mockup draws them — the primary above, the rest under it —
                so the cluster stays narrow and the description and pills keep their width (#6263). */}
            <div className="cid-ctas">
              {actions.convert.shown ? (
                <Button
                  variant="primary"
                  onClick={() => setConvertOpen(true)}
                  data-testid="catalog-detail-convert"
                >
                  <GitMerge aria-hidden />
                  {actions.convert.label}
                </Button>
              ) : null}
              {actions.export.shown ? (
                <Button
                  variant="outline"
                  onClick={handleExport}
                  title={CATALOG_EXPORT_VS_CONVERT_COPY}
                  data-testid="catalog-detail-export"
                >
                  <FileOutput aria-hidden />
                  Export
                </Button>
              ) : null}
              <Button variant="outline" onClick={showSourceTab} data-testid="catalog-detail-view-code">
                <Code2 aria-hidden />
                View code
              </Button>
              {/* COA-5.7: the file the latest revision was imported from, as it was stored. */}
              {source?.hasContent && source.revisionId ? (
                <DownloadOriginalButton
                  projectId={item.id}
                  versionId={source.revisionId}
                  testId="catalog-detail-download-original"
                />
              ) : null}
              {designerPreviewHref && !item.deleted_at ? (
                <Button variant="outline" asChild>
                  <a
                    href={designerPreviewHref}
                    title="View this item in the Designer, read-only"
                    data-testid="catalog-detail-open-designer"
                  >
                    <Layers aria-hidden />
                    Open in Designer
                  </a>
                </Button>
              ) : null}
            </div>
          </>
        }
        tabs={
          /* A hand-built strip on the shared tab classes rather than `ui/Tabs`, for the reason
             the style-guides editor records: `Tabs.Root` is one element that would have to wrap
             the header *and* the body, and `.page` is a flex column whose two children are
             exactly those. The roles, the roving tabindex and the panel association are all
             stated here. */
          <div
            role="tablist"
            aria-label="Library item detail sections"
            data-testid="catalog-detail-tabs"
            className={cn(TAB_LIST_CLASS, 'cid-tabs')}
          >
            {tabs.map((tab, index) => {
              const Glyph = TAB_GLYPH[tab.icon];
              const isActive = tab.id === activeTab;
              return (
                <button
                  key={tab.id}
                  ref={(el) => {
                    tabRefs.current[index] = el;
                  }}
                  type="button"
                  role="tab"
                  id={tabId(tab.id)}
                  aria-selected={isActive}
                  aria-controls={panelId(tab.id)}
                  tabIndex={isActive ? 0 : -1}
                  data-testid={`catalog-detail-tab-${tab.id}`}
                  className={tabTriggerClass({ active: isActive })}
                  onClick={() => selectTab(tab.id)}
                  onKeyDown={(event) => {
                    switch (event.key) {
                      case 'ArrowRight':
                      case 'ArrowDown':
                        event.preventDefault();
                        focusTab(index + 1);
                        break;
                      case 'ArrowLeft':
                      case 'ArrowUp':
                        event.preventDefault();
                        focusTab(index - 1);
                        break;
                      case 'Home':
                        event.preventDefault();
                        focusTab(0);
                        break;
                      case 'End':
                        event.preventDefault();
                        focusTab(tabs.length - 1);
                        break;
                      default:
                        break;
                    }
                  }}
                >
                  <Glyph aria-hidden className="cid-tab__glyph" />
                  {tab.label}
                  {tab.count !== null ? (
                    <span className={TAB_COUNT_CLASS}>{tab.count}</span>
                  ) : null}
                </button>
              );
            })}
          </div>
        }
      />

      <PageBody>
        {/* The converted strip and Related artifacts sit above the panes, as the mockup's
            "Adds" note puts it: both are facts about the item as a whole, not about one pane. */}
        <div className="cid-top">
          <div className="cid-top__main">
            {!formatSupported ? (
              <Alert
                variant="warn"
                role="status"
                className="cid-format-unsupported"
                data-testid="catalog-format-unsupported"
                actions={
                  source?.downloadable ? (
                    <Button size="sm" variant="outline" asChild>
                      <a
                        href={sourceHref}
                        data-testid="catalog-format-unsupported-download"
                        {...(source.hasContent ? { download: '' } : { target: '_blank', rel: 'noopener noreferrer' })}
                      >
                        <Download aria-hidden />
                        {source.hasContent ? 'Download original source' : 'View original source'}
                      </a>
                    </Button>
                  ) : null
                }
              >
                <AlertTitle>{FORMAT_UNSUPPORTED_TITLE}</AlertTitle>
                <AlertDescription>{FORMAT_UNSUPPORTED_DESCRIPTION}</AlertDescription>
              </Alert>
            ) : null}
            <CatalogDriftBanner
              itemId={item.id}
              drift={item.drift && item.drift.eventId !== dismissedDriftId ? item.drift : null}
              canDismiss={actions.dismissDrift.shown}
              onOpen={openDrift}
              onDismissed={setDismissedDriftId}
            />
            <CatalogStaleUploadBanner
              upload={upload}
              canReupload={actions.reupload.shown}
              onReupload={openReupload}
              onOpenDetails={() => selectTab('provenance')}
            />
            <CatalogConvertedStrip
              conversion={item.conversion}
              conversionCount={tabCounts.conversions ?? 0}
              onOpenHistory={() => selectTab('conversions')}
            />
          </div>
          <CatalogRelatedArtifactsPanel
            projectId={item.id}
            identityGroupId={item.identityGroupId}
            relatedArtifacts={item.relatedArtifacts ?? []}
            readonly={isCatalogDetailReadonly(item) || !formatSupported}
            onChanged={() => void load()}
          />
        </div>

        <TabPanel id="overview" active={activeTab}>
          <CatalogItemOverview
            summary={summary}
            parsed={parsed}
            summaryNote={deriveParsedSummaryNote(parsed)}
            source={source}
            qualityScore={orbs?.quality ?? null}
            qualityGrade={item.qualityGrade ?? null}
            highlightedAnchor={highlightedAnchor}
            provenanceSummary={item.provenanceSummary ?? null}
            onOpenLint={() => selectTab('lint')}
            onOpenSource={showSourceTab}
          />
          {/* CDG-5.4: the item's scorecard facts, as a plain checklist (no score). Held back with
              the other catalog entity kinds (lib/feature-release.ts). */}
          {isFeatureReleased('catalog-entities') ? (
            <CatalogFactsPanel kind="spec" id={item.id} active={activeTab === 'overview'} />
          ) : null}
        </TabPanel>

        <TabPanel id="format" active={activeTab}>
          <CatalogFormatDetailPanel
            itemId={item.id}
            summary={item.analysis ?? null}
            sourceFormat={item.sourceFormat ?? null}
            active={activeTab === 'format'}
            sourceAvailable={Boolean(source?.downloadable)}
            onViewSourceLine={showSourceLine}
            nodeHref={nodeHref}
            focusNodeId={focusNodeId}
          />
        </TabPanel>

        <TabPanel id="source" active={activeTab}>
          <CatalogSourceViewer
            sourceHref={sourceHref}
            sourceFormat={item.sourceFormat}
            resolvedSource={resolvedSource}
            downloadable={Boolean(source?.downloadable)}
            hasContent={Boolean(source?.hasContent)}
            sourceUri={source?.uri ?? null}
            active={activeTab === 'source'}
            highlightLine={sourceFocus?.line ?? sourceDeepLink.line}
            focusSourcePath={sourceFocus?.file ?? sourceDeepLink.sourcePath}
            highlightOrigin={sourceFocus ? 'format-analysis' : 'compatibility'}
            highlightRange={sourceFocus?.range ?? null}
            highlightLabel={sourceFocus?.label ?? null}
          />
        </TabPanel>

        <TabPanel id="provenance" active={activeTab}>
          <CatalogItemProvenance
            source={source}
            resolvedSource={resolvedSource}
            sourceFormat={item.sourceFormat ?? null}
            protocol={item.protocol ?? null}
            toolVersions={item.toolVersions}
            formatMetadata={item.formatMetadata}
            creatorName={item.creator_name}
            creatorEmail={item.creator_email}
            createdAt={item.created_at}
            updatedAt={item.updated_at}
            publishable={item.publishable ?? false}
          />
          <CatalogItemRefreshCard
            item={{ id: item.id, name: item.name }}
            active={activeTab === 'provenance'}
            canEdit={actions.refresh.shown}
          />
          <CatalogItemUploadCard
            upload={upload}
            error={uploadError}
            canReupload={actions.reupload.shown}
            onReupload={openReupload}
            lastResult={reuploadResult}
          />
        </TabPanel>

        <TabPanel id="conversions" active={activeTab}>
          <CatalogConversionHistoryPanel
            itemId={item.id}
            active={activeTab === 'conversions'}
            onOpenConvertPreview={actions.convert.shown ? () => setConvertOpen(true) : undefined}
            onCountChange={setConversionsCount}
          />
        </TabPanel>

        <TabPanel id="lint" active={activeTab}>
          {formatSupported ? (
            <CatalogLintPanel
              itemId={item.id}
              active={activeTab === 'lint'}
              onOpenReport={() => setLintOpen(true)}
              onOpenQualityHistory={openQualityReport}
              qualityAvailable={orbs?.quality != null}
              entityNames={entityNames}
              onNavigateToEntity={navigateToEntity}
              scoredAt={item.updated_at ?? item.created_at ?? null}
              sourceFormat={item.sourceFormat ?? null}
              sourceHref={sourceHref}
              sourceAvailable={Boolean(source?.downloadable)}
              onCountChange={setLintCount}
            />
          ) : (
            <Alert variant="neutral" data-testid="catalog-detail-lint-unsupported">
              <AlertDescription>Apiome no longer lints this format.</AlertDescription>
            </Alert>
          )}
        </TabPanel>

        <TabPanel id="test-bench" active={activeTab}>
          <SchemaTestBench
            surface="catalog"
            artifact={item.slug || item.id}
            artifactName={item.name}
            tenantId={currentTenantId}
            active={activeTab === 'test-bench'}
          />
        </TabPanel>

        <TabPanel id="versions" active={activeTab}>
          <CatalogDriftPanel
            itemId={item.id}
            active={activeTab === 'versions'}
            requestedEventId={requestedDriftId}
            dismissedEventId={dismissedDriftId}
            onCompare={setDriftPair}
          />
          <CatalogVersionsPanel
            itemId={item.id}
            active={activeTab === 'versions'}
            onCountChange={setVersionsCount}
            requestedPair={driftPair}
            contracts={contracts}
          />
        </TabPanel>
        {hasDependencies ? (
          <TabPanel id="dependencies" active={activeTab}>
            <DependenciesPanel
              kind="catalog_item"
              id={item.id}
              active={activeTab === 'dependencies'}
              label={{ name: item.name, slug: item.slug ?? null, owner: null }}
            />
          </TabPanel>
        ) : null}
        {hasSubjects ? (
          <TabPanel id="subjects" active={activeTab}>
            <CatalogSubjectsPanel
              itemId={item.id}
              itemSlug={item.slug ?? null}
              active={activeTab === 'subjects'}
              onCountChange={setSubjectsCount}
            />
          </TabPanel>
        ) : null}
        {hasWorkflows ? (
          <TabPanel id="workflows" active={activeTab}>
            <ArazzoWorkflowsPanel
              endpoint={`/api/workflows/catalog/${encodeURIComponent(item.id)}`}
              active={activeTab === 'workflows'}
              onLoaded={setWorkflowsCount}
            />
          </TabPanel>
        ) : null}
      </PageBody>

      <ProjectQualityHistoryDialog
        key={qualityOpen ? `${item.id}:quality` : 'catalog-detail-dialog-closed'}
        open={qualityOpen}
        onOpenChange={setQualityOpen}
        projectName={item.name}
        projectId={item.id}
        history={qualityHistory}
        initialSection="quality"
      />

      <CatalogLintReportDialog
        key={lintOpen ? `${item.id}:lint` : 'catalog-detail-lint-closed'}
        itemId={lintOpen ? item.id : null}
        itemName={item.name}
        open={lintOpen}
        onOpenChange={setLintOpen}
      />

      <ConversionPreviewDialog
        key={convertOpen ? `${item.id}:convert` : 'catalog-detail-convert-closed'}
        itemId={convertOpen ? item.id : null}
        itemName={item.name}
        sourceFormat={item.sourceFormat ?? null}
        open={convertOpen}
        onOpenChange={setConvertOpen}
        onConverted={handleConverted}
        conversion={item.conversion ?? null}
      />

      {categorizeOpen ? (
        <CatalogCategoriesDialog
          open
          item={{
            id: item.id,
            name: item.name,
            paradigm: item.paradigm ?? null,
            domain: item.domain ?? null,
            tags: [...(item.tags ?? [])],
          }}
          onOpenChange={setCategorizeOpen}
          onSaved={(saved) =>
            setItem((current) =>
              current ? { ...current, domain: saved.domain, tags: [...saved.tags].sort() } : current
            )
          }
        />
      ) : null}

      {upload?.eligible && actions.reupload.shown ? (
        <CatalogReuploadDialog
          key={reuploadKey}
          open={reuploadOpen}
          item={{ id: item.id, name: item.name }}
          upload={upload}
          onOpenChange={setReuploadOpen}
          onReuploaded={handleReuploaded}
        />
      ) : null}

      {upgradeOpen && actions.upgradeOpenapi.shown ? (
        <OpenapiUpgradeDialog
          key={upgradeKey}
          open
          onOpenChange={setUpgradeOpen}
          projectId={item.id}
          onApplied={() => void load()}
        />
      ) : null}

      {exportOpen ? (
        <ExportDialog
          open
          onClose={() => setExportOpen(false)}
          artifact={item.id}
          artifactLabel={item.name}
          sourceFormat={item.sourceFormat ?? null}
          studioOrigin="catalog"
        />
      ) : null}
    </Page>
  );
}
