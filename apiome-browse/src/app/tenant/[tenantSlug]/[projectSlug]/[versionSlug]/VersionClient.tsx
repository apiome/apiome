'use client';

import { useState, useCallback, useEffect, useMemo, useRef } from 'react';
import Link from 'next/link';
import { AppShell } from '../../../../components/AppShell';
import { Breadcrumb } from '../../../../components/Breadcrumb';
import { EntityHeader } from '../../../../components/EntityHeader';
import { ReportLink } from '../../../../components/ReportLink';
import { SpecSidebar } from '../../../../components/SpecSidebar';
import { SpecViewer, type SpecFormat } from '../../../../components/SpecViewer';
import { TryItAccessProvider, type TryItAccess } from '../../../../components/tryit/TryItAccess';
import { PublicExportDialog } from '../../../../components/export/PublicExportDialog';
import { GetSdkPanel } from '../../../../components/sdk/GetSdkPanel';
import { VersionFindBox } from '../../../../components/search/VersionFindBox';
import { parseQuery } from '../../../../../../lib/search/query';
import { formatDate } from '../../../../../../lib/format';
import {
  buildFindItems,
  findInVersion,
  nextFindAnchor,
  withFindParam,
} from '../../../../../../lib/search/findInVersion';
import {
  publicSdkInfoUrl,
  type PublicSdkInfoResponse,
} from '../../../../../../lib/sdk/publicSdk';
import { mockCurlCommand, sampleMockPath } from '../../../../../../lib/mock/mockUrl';
import type {
  PublicVersionChangelogRow,
  Severity,
} from '../../../../../../lib/changelog/types';
import {
  groupChangelogEntries,
  severityBadgeClasses,
  severityDotClasses,
  severityLabel,
} from '../../../../../../lib/changelog/group';
import { compareFocusHref, versionAnchor } from '../../../../../../lib/changelog/projectChangelog';
import { ChangesNote, SeverityPill } from '../../../../components/SeverityPill';
import { formatLabel } from '../../../../../../lib/browseFacets';
import { pickCardFacts, type CardFacts } from '../../../../../../lib/cardFacts';
import { MockCallout } from './MockCallout';
import { FeedbackPanel } from './FeedbackPanel';
import { basePath } from '../../../../../../lib/basePath';
import { parseVersionUrl, type VersionTab } from './versionUrl';

/** The version row, with its card facts (BDX-2.2). */
interface Version extends Partial<CardFacts> {
  id: string;
  version_id: string;
  description?: string;
  change_log?: string;
  published_at?: string;
  tenant_name?: string;
  project_name?: string;
  mock_enabled?: boolean;
  /** The project's switch for Check a payload (SCT-7.5). */
  public_payload_check?: boolean;
}

interface SidebarVersion {
  id: string;
  version_id: string;
  published_at?: string;
}

interface VersionClientProps {
  version: Version;
  versions: SidebarVersion[];
  /**
   * Stored publish changelog row for this version (CTG-3.2). When it is marked `entriesOmitted`
   * (DBP-1.27) its entries were not read with the page; the Changes tab fetches them when opened.
   */
  changelog: PublicVersionChangelogRow | null;
  tenantSlug: string;
  projectSlug: string;
  versionSlug: string;
  restApiBaseUrl: string;
  /** Public mock base URL for this version; null when its mock is disabled (SIM-2.3, #4444). */
  mockBaseUrl: string | null;
  /** The relay token and custom-host switch for this page's Try It panels (RCB-3, #7582). */
  tryItAccess: TryItAccess;
  /** The **Report this API** link (`reportHref()`); null when the site has no contact address. */
  reportHref: string | null;
}

export function VersionClient({
  version,
  versions,
  changelog: initialChangelog,
  tenantSlug,
  projectSlug,
  versionSlug,
  restApiBaseUrl,
  mockBaseUrl,
  tryItAccess,
  reportHref,
}: VersionClientProps) {
  // The changelog with its entries, once the Changes tab has fetched them (DBP-1.27).
  const [loadedChangelog, setLoadedChangelog] = useState<PublicVersionChangelogRow | null>(null);
  const [changesError, setChangesError] = useState(false);
  const changelog = loadedChangelog ?? initialChangelog;
  const [spec, setSpec] = useState<unknown>(null);
  const [format, setFormat] = useState<SpecFormat>('openapi');
  const [activeAnchor, setActiveAnchor] = useState<string | undefined>(undefined);
  const [showExport, setShowExport] = useState(false);
  const [activeTab, setActiveTab] = useState<VersionTab>('specification');
  const [sdkInfo, setSdkInfo] = useState<PublicSdkInfoResponse | null>(null);
  const [find, setFind] = useState('');
  const findInputRef = useRef<HTMLInputElement>(null);

  // BDX-1.3: find in this version. The matcher runs over the spec already loaded in the browser;
  // the items are rebuilt only when the spec changes, the match on every keystroke.
  const findItems = useMemo(() => buildFindItems(spec, format), [spec, format]);
  const findResult = useMemo(
    () => (spec ? findInVersion(findItems, parseQuery(find)) : null),
    [spec, findItems, find]
  );

  // The page is cached without its query (RCB-30, #7609), so the tab to open (`?tab=feedback` after
  // reader sign-in returns here) and the find box's text (`?find=`, BDX-1.3) are read once here.
  const [urlRead, setUrlRead] = useState(false);
  useEffect(() => {
    const initial = parseVersionUrl(window.location.search);
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the URL is not known to the server render
    setActiveTab(initial.tab);
    setFind(initial.find);
    setUrlRead(true);
  }, []);

  // Mirror the query to `?find=` so the narrowed page can be shared and reloaded. replaceState, not
  // push: each keystroke is not a history entry.
  useEffect(() => {
    if (!urlRead) return;
    const next = withFindParam(window.location.href, find, window.location.origin);
    if (next !== `${window.location.pathname}${window.location.search}${window.location.hash}`) {
      history.replaceState(history.state, '', next);
    }
  }, [find, urlRead]);

  const coords = useMemo(
    () => ({ tenantSlug, projectSlug, versionSlug }),
    [tenantSlug, projectSlug, versionSlug]
  );

  // DBP-1.27: the page arrives with the changelog's summary only. Its entries are fetched the first
  // time the Changes tab is shown; `changesAttempt` counts retries after a failed fetch.
  const [changesAttempt, setChangesAttempt] = useState(0);
  const entriesPending = activeTab === 'changes' && Boolean(changelog?.entriesOmitted);
  useEffect(() => {
    if (!entriesPending) return;
    let cancelled = false;
    const base = basePath();
    const url = `${base}/tenant/${encodeURIComponent(tenantSlug)}/${encodeURIComponent(projectSlug)}/${encodeURIComponent(versionSlug)}/changes.json`;
    fetch(url, { headers: { Accept: 'application/json' } })
      .then((res) => {
        if (!res.ok) throw new Error(`changes.json answered ${res.status}`);
        return res.json() as Promise<PublicVersionChangelogRow>;
      })
      .then((row) => {
        if (!cancelled) setLoadedChangelog(row);
      })
      .catch(() => {
        if (!cancelled) setChangesError(true);
      });
    return () => {
      cancelled = true;
    };
  }, [entriesPending, changesAttempt, tenantSlug, projectSlug, versionSlug]);

  // SDK-3.3 (#4493). The publisher opts a project into public SDK access per project, and a
  // project that has not opted in answers this call with the same 404 an unpublished version
  // does — so a failure here means "render no SDK affordance at all", not "render a disabled
  // one". The base URL is documented as browser-reachable, which is why this is a client fetch
  // rather than an SSR one.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const response = await fetch(publicSdkInfoUrl(restApiBaseUrl, coords));
        if (!response.ok) return;
        const info: PublicSdkInfoResponse = await response.json();
        if (!cancelled) setSdkInfo(info);
      } catch {
        // Offline, blocked, or no SDK on offer — either way there is nothing to show.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [restApiBaseUrl, coords]);

  const onSpecChange = useCallback((next: unknown, nextFormat: SpecFormat) => {
    setSpec(next);
    setFormat(nextFormat);
  }, []);

  // A deep link (a search result, a shared URL) names an anchor the spec has not rendered when the
  // page loads, so the browser's own hash jump finds nothing. Re-run it once the spec is in and its
  // tab is shown: nothing scrolls to an element that is hidden.
  const specShown = activeTab === 'specification';
  useEffect(() => {
    if (!spec || !specShown) return;
    const hash = window.location.hash.slice(1);
    if (!hash) return;
    const id = requestAnimationFrame(() => {
      const el = document.getElementById(hash);
      if (!el) return;
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      setActiveAnchor(hash);
    });
    return () => cancelAnimationFrame(id);
  }, [spec, specShown]);

  const onSelectAnchor = useCallback((anchorId: string) => {
    setActiveAnchor(anchorId);
    const el = document.getElementById(anchorId);
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      history.replaceState(null, '', `#${anchorId}`);
    }
  }, []);

  /** `↵` / `⇧↵` in the find box: scroll to the next or previous match and mark it active. */
  const onFindJump = useCallback(
    (direction: 1 | -1) => {
      const next = nextFindAnchor(findResult?.anchors ?? [], activeAnchor, direction);
      if (next) onSelectAnchor(next);
    },
    [findResult, activeAnchor, onSelectAnchor]
  );

  const onFindClear = useCallback(() => {
    setFind('');
    findInputRef.current?.focus();
  }, []);

  const sidebar = (
    <SpecSidebar
      tenantSlug={tenantSlug}
      projectSlug={projectSlug}
      versionSlug={versionSlug}
      versions={versions}
      spec={spec}
      format={format}
      activeAnchorId={activeAnchor}
      onSelectAnchor={onSelectAnchor}
      // The find box lives on the Specification tab, so it only narrows the outline there.
      find={specShown ? findResult : null}
    />
  );

  const changeCount =
    changelog?.status === 'ready' ? changelog.changelog?.counts?.total : undefined;

  const tabs: { value: VersionTab; label: string; count?: number }[] = [
    { value: 'specification', label: 'Specification' },
    { value: 'changes', label: 'Changes', count: changeCount },
    { value: 'feedback', label: 'Feedback' },
  ];

  return (
    <AppShell containerSize="wide" sidebar={sidebar}>
      <div className="space-y-6 py-8">
        <Breadcrumb
          items={[
            { label: version.tenant_name || tenantSlug, href: `/tenant/${tenantSlug}` },
            { label: version.project_name || projectSlug, href: `/tenant/${tenantSlug}/${projectSlug}` },
            { label: `v${version.version_id}` },
          ]}
        />

        <EntityHeader
          variant="version"
          title={`Version ${version.version_id}`}
          subtitle={`/${tenantSlug}/${projectSlug}/${version.version_id}`}
          description={version.description}
          monogram={`v${(version.version_id.split('.')[0] || '0').slice(0, 2)}`}
          badges={
            <>
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
                <span className="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>
                Published
              </span>
              {mockBaseUrl && (
                <span className="inline-flex items-center gap-1 rounded-full bg-sky-50 px-2 py-0.5 text-[11px] font-medium text-sky-700 dark:bg-sky-500/10 dark:text-sky-300">
                  <span className="h-1.5 w-1.5 rounded-full bg-sky-500"></span>
                  Mock available
                </span>
              )}
              {changelog?.maxSeverity && (
                <span
                  className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium ${severityBadgeClasses(changelog.maxSeverity)}`}
                >
                  <span
                    className={`h-1.5 w-1.5 rounded-full ${severityDotClasses(changelog.maxSeverity)}`}
                  ></span>
                  {severityLabel(changelog.maxSeverity)} changes
                </span>
              )}
            </>
          }
          actions={reportHref && <ReportLink href={reportHref} />}
          // BDX-2.2: counts, grade and SDK; the mock badge, Published and Format cells say the rest.
          facts={pickCardFacts(version)}
          factsOmit={['mock', 'updated', 'format']}
          meta={[
            { label: 'Project', value: version.project_name ?? projectSlug },
            { label: 'Organization', value: version.tenant_name ?? tenantSlug },
            {
              label: 'Published',
              value: formatDate(version.published_at) ?? '—',
            },
            {
              label: 'Format',
              value: version.facts_format ? formatLabel(version.facts_format) : 'OpenAPI / Arazzo / JSON Schema',
            },
          ]}
        />

        {mockBaseUrl && (
          <MockCallout
            mockBaseUrl={mockBaseUrl}
            curlCommand={mockCurlCommand(
              mockBaseUrl,
              format === 'openapi' ? sampleMockPath(spec) : '/'
            )}
          />
        )}

        <div className="flex flex-wrap gap-1 border-b border-zinc-200 dark:border-zinc-800">
          {tabs.map((tab) => (
            <button
              key={tab.value}
              type="button"
              data-testid={`version-tab-${tab.value}`}
              onClick={() => setActiveTab(tab.value)}
              className={`-mb-px border-b-2 px-3 py-2 text-sm font-medium transition-colors ${
                activeTab === tab.value
                  ? 'border-[var(--brand)] text-[var(--brand)]'
                  : 'border-transparent text-zinc-500 hover:text-zinc-800 dark:text-zinc-400 dark:hover:text-zinc-200'
              }`}
            >
              {tab.label}
              {tab.count !== undefined && (
                <span className="ml-1.5 rounded-full bg-zinc-100 px-1.5 py-0.5 text-[10px] text-zinc-600 dark:bg-zinc-800 dark:text-zinc-300">
                  {tab.count}
                </span>
              )}
            </button>
          ))}
        </div>

        {specShown && (
          <>
            <VersionFindBox
              ref={findInputRef}
              value={find}
              onChange={setFind}
              result={findResult}
              onJump={onFindJump}
              onClear={onFindClear}
            />

            {version.change_log && (
              <section className="rounded-xl border border-zinc-200 bg-white shadow-xs dark:border-zinc-800 dark:bg-zinc-950">
                <header className="border-b border-zinc-100 px-4 py-2.5 dark:border-zinc-800/80">
                  <h2 className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                    Changelog
                  </h2>
                </header>
                <div className="p-4">
                  <p className="whitespace-pre-wrap text-[13.5px] leading-relaxed text-zinc-700 dark:text-zinc-300">
                    {version.change_log}
                  </p>
                </div>
              </section>
            )}

            {sdkInfo && (
              <GetSdkPanel
                info={sdkInfo}
                coords={coords}
                restApiBaseUrl={restApiBaseUrl}
              />
            )}
          </>
        )}

        {/* RCB-17 (#7596): hidden on the other tabs, never unmounted. The viewer loads the spec that the
            sidebar, the mock command and the Feedback tab use, and it holds the chosen format and view. */}
        <section className="space-y-3" hidden={!specShown}>
          <header className="flex items-end justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-50">
                Specification
              </h2>
              <p className="mt-0.5 text-[13px] text-zinc-500 dark:text-zinc-400">
                Browse the structured overview or view the raw document.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowExport(true)}
              className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-700 shadow-xs transition-colors hover:bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
            >
              <svg className="h-3.5 w-3.5" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" d="M7.5 21L3 16.5m0 0L7.5 12M3 16.5h13.5m0-13.5L21 7.5m0 0L16.5 12M21 7.5H7.5" />
              </svg>
              Export to another format…
            </button>
          </header>
          <TryItAccessProvider value={tryItAccess}>
            <SpecViewer
              tenantSlug={tenantSlug}
              projectSlug={projectSlug}
              versionSlug={versionSlug}
              restApiBaseUrl={restApiBaseUrl}
              mockBaseUrl={mockBaseUrl}
              sdkEnabled={sdkInfo !== null}
              payloadCheckEnabled={version.public_payload_check === true}
              onSpecChange={onSpecChange}
              find={findResult}
            />
          </TryItAccessProvider>
        </section>

        {activeTab === 'changes' && (
          <div className="space-y-3">
            <div className="flex justify-end">
              {/* PCX-2.1 (#5896): every version's changes on one page, scrolled to this version. */}
              <Link
                href={`/tenant/${tenantSlug}/${projectSlug}/changelog#${versionAnchor(versionSlug)}`}
                className="text-[13px] font-medium text-[var(--brand-soft-text)] hover:underline"
              >
                See the whole changelog →
              </Link>
            </div>
            {changelog?.entriesOmitted && changesError ? (
              <div className="space-y-2 text-center" role="alert">
                <ChangesNote text="The changes could not be loaded." />
                <button
                  type="button"
                  className="text-[13px] font-medium text-[var(--brand-soft-text)] hover:underline"
                  onClick={() => {
                    setChangesError(false);
                    setChangesAttempt((n) => n + 1);
                  }}
                >
                  Try again
                </button>
              </div>
            ) : changelog?.entriesOmitted ? (
              <div aria-live="polite" data-testid="version-changes-loading">
                <ChangesNote text="Loading changes…" />
              </div>
            ) : (
              <ChangesPanel
                changelog={changelog}
                tenantSlug={tenantSlug}
                projectSlug={projectSlug}
              />
            )}
          </div>
        )}

        {activeTab === 'feedback' && (
          <FeedbackPanel
            tenantSlug={tenantSlug}
            projectSlug={projectSlug}
            versionSlug={versionSlug}
            tenantName={version.tenant_name || tenantSlug}
            spec={spec}
          />
        )}
      </div>

      <PublicExportDialog
        open={showExport}
        onClose={() => setShowExport(false)}
        tenantSlug={tenantSlug}
        projectSlug={projectSlug}
        versionSlug={versionSlug}
        restApiBaseUrl={restApiBaseUrl}
      />
    </AppShell>
  );
}

/**
 * The Changes tab: the stored `ctg.changelog.v1` payload rendered as severity count badges, a
 * `fromVersion → toVersion` line, and grouped entries (severity section → pathGroup → entry).
 * All grouping/labeling logic lives in `lib/changelog` where it is unit-tested.
 */
function ChangesPanel({
  changelog,
  tenantSlug,
  projectSlug,
}: {
  changelog: PublicVersionChangelogRow | null;
  tenantSlug: string;
  projectSlug: string;
}) {
  if (!changelog || changelog.status === null) {
    return <ChangesNote text="Changelog not available yet." />;
  }
  if (changelog.status === 'failed') {
    return <ChangesNote text="Classification failed for this version." />;
  }
  if (changelog.status === 'initial') {
    return <ChangesNote text="Initial publication — no prior baseline to compare against." />;
  }
  const payload = changelog.changelog;
  if (!payload) {
    return <ChangesNote text="Changelog not available yet." />;
  }

  const severities: Severity[] = ['breaking', 'non-breaking', 'docs-only'];
  const counts = payload.counts;
  const sections = groupChangelogEntries(payload.entries ?? []);
  const fromLabel = payload.fromVersion ?? changelog.baselineVersionLabel;
  const toLabel = payload.toVersion ?? changelog.versionLabel;

  /** Compare deep-link for one entry; null when there is no baseline to diff against. */
  const compareHref = (pointer: string): string | null =>
    compareFocusHref(
      tenantSlug,
      projectSlug,
      changelog.baselineVersionLabel,
      changelog.versionLabel,
      pointer
    );

  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        {counts &&
          severities.map(
            (sev) =>
              (counts[sev] ?? 0) > 0 && (
                <SeverityPill
                  key={sev}
                  severity={sev}
                  label={`${counts[sev]} ${severityLabel(sev)}`}
                />
              )
          )}
        <span className="font-mono text-xs text-zinc-500 dark:text-zinc-400">
          {fromLabel ? `v${fromLabel} → ` : ''}v{toLabel}
        </span>
      </div>

      {sections.length === 0 ? (
        <ChangesNote text="No changes detected." />
      ) : (
        sections.map((section) => (
          <section
            key={section.severity}
            className="rounded-xl border border-zinc-200 bg-white shadow-xs dark:border-zinc-800 dark:bg-zinc-950"
          >
            <header className="flex items-center gap-2 border-b border-zinc-100 px-4 py-2.5 dark:border-zinc-800/80">
              <SeverityPill
                severity={section.severity}
                label={`${severityLabel(section.severity)}`}
              />
              <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                {section.count} {section.count === 1 ? 'change' : 'changes'}
              </span>
            </header>
            <div className="divide-y divide-zinc-100 dark:divide-zinc-800/80">
              {section.groups.map((group) => (
                <div key={group.pathGroup} className="px-4 py-3">
                  <h3 className="font-mono text-xs font-semibold text-zinc-600 dark:text-zinc-300">
                    {group.pathGroup}
                  </h3>
                  <ul className="mt-2 space-y-2">
                    {group.entries.map((entry, i) => {
                      const href = compareHref(entry.pointer);
                      const body = (
                        <>
                          <div className="flex flex-wrap items-center gap-2">
                            <SeverityPill
                              severity={entry.severity}
                              label={severityLabel(entry.severity)}
                            />
                            <span className="text-[13px] text-zinc-700 dark:text-zinc-300">
                              {entry.summary}
                            </span>
                          </div>
                          <code className="mt-1 block truncate font-mono text-[11px] text-zinc-500 dark:text-zinc-400">
                            {entry.pointer}
                          </code>
                        </>
                      );
                      return (
                        <li key={`${entry.pointer}-${i}`}>
                          {href ? (
                            <Link
                              href={href}
                              className="block rounded-md border border-transparent p-2 transition-colors hover:border-zinc-200 hover:bg-zinc-50 dark:hover:border-zinc-800 dark:hover:bg-zinc-900"
                              title="View in compare"
                            >
                              {body}
                            </Link>
                          ) : (
                            <div className="p-2">{body}</div>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
            </div>
          </section>
        ))
      )}
    </section>
  );
}
