'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { GitCompareArrows, Loader2, ScrollText } from 'lucide-react';
import { Alert } from '@/app/components/ui/Alert';
import { Badge } from '@/app/components/ui/Badge';
import { EmptyState } from '@/app/components/ui/EmptyState';
import { ErrorBanner, ErrorState } from '@/app/components/ui/ErrorState';
import { Skeleton } from '@/app/components/ui/Skeleton';
import { CatalogTimelineSkeleton } from '@/app/components/ade/catalog/CatalogSkeletons';
import {
  countsSummary,
  groupChangelogEntries,
  severityBadgeVariant,
  severityLabel,
  type ChangelogSeverity,
  type VersionChangelog,
  type VersionChangelogSummary,
} from '@lib/version-changelog';
import { formatVersionWithPrefix } from '@/app/utils/version-display';

export type VersionChangesVersionRow = {
  id: string;
  project_id: string;
  version_id: string;
  published: boolean;
  published_at: string | null;
};

export type VersionChangesPanelProps = {
  projectId: string;
  versions: VersionChangesVersionRow[];
  /**
   * Open the compare dialog for `(baseRevisionId → headRevisionId)` and scroll
   * the diff to `pointer` (a `ctg.changelog.v1` JSON Pointer).
   */
  onOpenDiff: (baseRevisionId: string, headRevisionId: string, pointer: string) => void;
};

/** Severity count pill row (hides zero counts). */
function SeverityCountBadges({ counts }: { counts: Record<string, number> | null | undefined }) {
  if (!counts) return null;
  const severities: ChangelogSeverity[] = ['breaking', 'non-breaking', 'docs-only'];
  const shown = severities.filter((s) => (counts[s] ?? 0) > 0);
  if (shown.length === 0) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      {shown.map((s) => (
        <Badge key={s} variant={severityBadgeVariant(s)} data-testid={`changes-count-${s}`}>
          {counts[s]} {severityLabel(s).toLowerCase()}
        </Badge>
      ))}
    </span>
  );
}

/**
 * "Changes" main tab on the Versions dashboard (CTG-3.2, #4476).
 *
 * Lists every published revision with its stored classification badge, and
 * renders the selected revision's persisted `ctg.changelog.v1` changelog:
 * severity sections (breaking first), grouped by path, with per-entry deep
 * links into the compare dialog.
 */
export function VersionChangesPanel({ projectId, versions, onOpenDiff }: VersionChangesPanelProps) {
  const published = useMemo(
    () =>
      versions
        .filter((v) => v.published && v.project_id === projectId)
        .sort((a, b) => b.version_id.localeCompare(a.version_id, undefined, { numeric: true })),
    [versions, projectId],
  );

  const [summaries, setSummaries] = useState<VersionChangelogSummary[] | null>(null);
  const [summariesError, setSummariesError] = useState<string | null>(null);
  // RC6-H3 (#6210): while the summaries load each revision's badge is a placeholder, not
  // "Pending" — which is a real classification state — and a failed read can be retried.
  const [summariesLoading, setSummariesLoading] = useState(false);
  const [summariesAttempt, setSummariesAttempt] = useState(0);
  const [revisionId, setRevisionId] = useState<string>('');
  const [detail, setDetail] = useState<VersionChangelog | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  useEffect(() => {
    if (published.length === 0) {
      setRevisionId('');
      return;
    }
    if (!revisionId || !published.some((p) => p.id === revisionId)) {
      setRevisionId(published[0].id);
    }
  }, [published, revisionId]);

  useEffect(() => {
    if (!projectId) {
      setSummaries(null);
      return;
    }
    let cancelled = false;
    setSummariesLoading(true);
    (async () => {
      try {
        const res = await fetch(`/api/projects/${encodeURIComponent(projectId)}/changelogs`);
        const json = (await res.json()) as {
          success?: boolean;
          error?: string;
          changelogs?: VersionChangelogSummary[];
        };
        if (cancelled) return;
        if (!json.success || !Array.isArray(json.changelogs)) {
          setSummaries(null);
          setSummariesError(typeof json.error === 'string' ? json.error : 'Failed to load changelogs');
          return;
        }
        setSummaries(json.changelogs);
        setSummariesError(null);
      } catch (e) {
        if (!cancelled) {
          setSummaries(null);
          setSummariesError(e instanceof Error ? e.message : 'Failed to load changelogs');
        }
      } finally {
        if (!cancelled) setSummariesLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [projectId, summariesAttempt]);

  const summaryByRevision = useMemo(() => {
    const map = new Map<string, VersionChangelogSummary>();
    for (const s of summaries ?? []) {
      map.set(s.publishedRevisionId, s);
    }
    return map;
  }, [summaries]);

  /** The newest detail request: an older revision's answer that arrives late is dropped. */
  const detailToken = useRef(0);

  const loadDetail = useCallback(async () => {
    // Taken before the early return too, so choosing "no revision" also cancels a request in flight.
    const token = ++detailToken.current;
    const isCurrent = () => detailToken.current === token;
    if (!revisionId || !projectId) {
      setDetail(null);
      setDetailLoading(false);
      return;
    }
    setDetailLoading(true);
    setDetailError(null);
    try {
      const qs = new URLSearchParams({ projectId });
      const res = await fetch(
        `/api/versions/${encodeURIComponent(revisionId)}/changelog?${qs.toString()}`,
      );
      const json = (await res.json()) as {
        success?: boolean;
        error?: string;
        changelog?: VersionChangelog;
      };
      // Another revision was chosen meanwhile: this changelog is not the one on screen (RCU-70, #7874).
      if (!isCurrent()) return;
      if (!json.success || !json.changelog) {
        setDetail(null);
        // A 404 means classification is still pending (or predates the backfill);
        // that is a state, not an error banner.
        if (res.status === 404) {
          setDetailError(null);
        } else {
          setDetailError(typeof json.error === 'string' ? json.error : 'Failed to load changelog');
        }
        return;
      }
      setDetail(json.changelog);
    } catch (e) {
      if (!isCurrent()) return;
      setDetail(null);
      setDetailError(e instanceof Error ? e.message : 'Failed to load changelog');
    } finally {
      if (isCurrent()) setDetailLoading(false);
    }
  }, [revisionId, projectId]);

  useEffect(() => {
    setDetail(null);
    void loadDetail();
  }, [loadDetail]);

  if (published.length === 0) {
    return (
      <EmptyState
        icon={<ScrollText />}
        title="No Published Versions"
        description="Publish a version to see its classified changelog here."
      />
    );
  }

  const payload = detail?.changelog ?? null;
  const sections = groupChangelogEntries(payload?.entries);
  const selectedSummary = summaryByRevision.get(revisionId) ?? null;

  return (
    <div className="vdlg-panel" data-testid="version-changes-panel">
      <div className="vdlg-changes">
        {/* Published revision list with severity badges */}
        <div className="vdlg-changes__aside">
          <h3 className="vdlg-section-title">
            <ScrollText aria-hidden />
            Published versions
          </h3>
          {summariesError ? (
            <ErrorBanner
              className="vdlg-changes__alert"
              title="Couldn't load the change classifications"
              description={summariesError}
              onRetry={() => setSummariesAttempt((attempt) => attempt + 1)}
              data-testid="changes-summaries-error"
            />
          ) : null}
          <div className="vdlg-changes__list">
            {published.map((v, index) => {
              const s = summaryByRevision.get(v.id);
              const active = v.id === revisionId;
              // The list is newest first: an unchanged newest revision reads "Latest", not
              // "No changes", so the head of the list says where the project stands.
              const latest = index === 0;
              return (
                <button
                  key={v.id}
                  type="button"
                  data-testid={`changes-version-${v.id}`}
                  aria-pressed={active}
                  onClick={() => setRevisionId(v.id)}
                  className="vdlg-changes__item"
                  data-active={active || undefined}
                >
                  <span className="vdlg-changes__item-label">
                    {formatVersionWithPrefix(v.version_id)}
                  </span>
                  {summariesLoading && !s ? (
                    <Skeleton className="h-5 w-16 rounded-sm" data-testid="changes-badge-loading" />
                  ) : s?.maxSeverity ? (
                    <Badge variant={severityBadgeVariant(s.maxSeverity)}>
                      {severityLabel(s.maxSeverity)}
                    </Badge>
                  ) : s?.status === 'initial' ? (
                    <Badge variant="secondary">Initial</Badge>
                  ) : s?.status === 'ready' ? (
                    <Badge variant="success" data-testid={latest ? 'changes-badge-latest' : undefined}>
                      {latest ? 'Latest' : 'No changes'}
                    </Badge>
                  ) : s?.status === 'failed' ? (
                    <Badge variant="outline">Failed</Badge>
                  ) : (
                    <Badge variant="outline">Pending</Badge>
                  )}
                </button>
              );
            })}
          </div>
        </div>

        {/* Stored changelog for the selected revision */}
        <div className="vdlg-changes__main" data-testid="changes-detail">
          {detailLoading ? (
            <CatalogTimelineSkeleton message="Loading changelog…" testId="changes-detail-loading" />
          ) : detailError ? (
            <ErrorState
              title="Couldn't load this version's changelog"
              description={detailError}
              onRetry={() => void loadDetail()}
              data-testid="changes-detail-error"
            />
          ) : !detail ? (
            /* The empty pane names the version, says why it is empty and says how the tab fills
               up (facelift "voids", PROPOSALS_FACELIFT.md §2) — never a bare sentence in a
               viewport of white. */
            <div className="vdlg-changes__void" data-testid="changes-not-classified">
              <EmptyState
                variant="inline"
                icon={<GitCompareArrows />}
                title={`No changelog for ${formatVersionWithPrefix(selectedSummary?.versionLabel ?? undefined)} yet`}
                description={
                  selectedSummary?.status === 'failed'
                    ? 'The last classification attempt failed; it is retried on the next publish.'
                    : 'Changes are classified right after a publish. This version was published before classification ran, so its changelog arrives with the next publish on this line.'
                }
              />
              <ol className="vdlg-changes__steps" aria-label="How the Changes tab fills up">
                <li>
                  <span className="vdlg-changes__step-n" aria-hidden>1</span>
                  <span>
                    <b>Publish a version.</b> Classification compares it with the previous published
                    version on the line.
                  </span>
                </li>
                <li>
                  <span className="vdlg-changes__step-n" aria-hidden>2</span>
                  <span>
                    <b>Every change is graded.</b> Breaking, dangerous and safe changes are listed by
                    path, operation and schema.
                  </span>
                </li>
                <li>
                  <span className="vdlg-changes__step-n" aria-hidden>3</span>
                  <span>
                    <b>Open the diff.</b> Each entry links to the side-by-side comparison at that
                    pointer.
                  </span>
                </li>
              </ol>
            </div>
          ) : detail.status === 'failed' ? (
            <Alert variant="error" data-testid="changes-failed">
              Changelog classification failed for this version
              {detail.error ? `: ${detail.error}` : '.'}
            </Alert>
          ) : detail.status === 'initial' || payload?.initialPublication ? (
            <div className="vdlg-changes__initial" data-testid="changes-initial">
              <Badge variant="secondary">Initial publication</Badge>
              <p className="vdlg-changes__note">
                {formatVersionWithPrefix(detail.versionLabel ?? undefined)} is the first published
                version on this line — there is no baseline to compare against.
              </p>
            </div>
          ) : (
            <div className="vdlg-changes__detail">
              <div className="vdlg-changes__detail-head">
                <span className="vdlg-changes__pair">
                  {formatVersionWithPrefix(payload?.fromVersion ?? detail.baselineVersionLabel ?? undefined)}
                  {' → '}
                  {formatVersionWithPrefix(payload?.toVersion ?? detail.versionLabel ?? undefined)}
                </span>
                {detail.maxSeverity ? (
                  <Badge variant={severityBadgeVariant(detail.maxSeverity)} data-testid="changes-max-severity">
                    {severityLabel(detail.maxSeverity)}
                  </Badge>
                ) : null}
                <SeverityCountBadges counts={payload?.counts} />
              </div>

              {sections.length === 0 ? (
                <p className="vdlg-changes__note" data-testid="changes-empty">
                  No changes detected between these versions.
                </p>
              ) : (
                sections.map((section) => (
                  <section key={section.severity} data-testid={`changes-section-${section.severity}`}>
                    <h4 className="vdlg-changes__severity">
                      <Badge variant={severityBadgeVariant(section.severity)}>
                        {severityLabel(section.severity)}
                      </Badge>
                      <span className="hive-quiet">
                        {section.entries.length} change{section.entries.length === 1 ? '' : 's'}
                      </span>
                    </h4>
                    <div className="vdlg-changes__groups">
                      {section.groups.map((group) => (
                        <div key={group.pathGroup} className="vdlg-changes__group">
                          <div className="vdlg-changes__group-head">
                            <code className="mono">{group.pathGroup}</code>
                          </div>
                          <ul className="vdlg-changes__entries">
                            {group.entries.map((entry, i) => (
                              <li
                                key={`${entry.pointer}-${entry.ruleId}-${i}`}
                                className="vdlg-changes__entry"
                                data-testid="changes-entry"
                              >
                                <div className="min-w-0 flex-1">
                                  <p className="vdlg-changes__entry-summary">
                                    {entry.summary || entry.changeKind || entry.ruleId}
                                    {entry.unclassified ? (
                                      <span className="vdlg-changes__unclassified">unclassified</span>
                                    ) : null}
                                  </p>
                                  <code className="vdlg-changes__pointer">{entry.pointer}</code>
                                </div>
                                {detail.baselineRevisionId ? (
                                  <button
                                    type="button"
                                    data-testid="changes-entry-diff-link"
                                    onClick={() =>
                                      onOpenDiff(
                                        detail.baselineRevisionId as string,
                                        detail.publishedRevisionId,
                                        entry.pointer,
                                      )
                                    }
                                    className="vdlg-changes__diff-link"
                                    title="Open this change in the diff view"
                                  >
                                    <GitCompareArrows aria-hidden />
                                    View in diff
                                  </button>
                                ) : null}
                              </li>
                            ))}
                          </ul>
                        </div>
                      ))}
                    </div>
                  </section>
                ))
              )}

              {detailLoading ? (
                <p className="vdlg-changes__refreshing">
                  <Loader2 className="animate-spin" aria-hidden /> Refreshing…
                </p>
              ) : null}
              {countsSummary(payload?.counts) ? (
                <p className="hive-quiet">Totals: {countsSummary(payload?.counts)}</p>
              ) : null}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
