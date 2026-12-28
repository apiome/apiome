'use client';

import Link from 'next/link';
import { useState } from 'react';
import { AppShell } from '../../../components/AppShell';
import { Breadcrumb } from '../../../components/Breadcrumb';
import { EntityHeader } from '../../../components/EntityHeader';
import { VersionTimeline } from '../../../components/VersionTimeline';
import { IntentLink } from '../../../components/IntentLink';
import { useNow } from '../../../components/NowProvider';
import { ReportLink } from '../../../components/ReportLink';
import { PactBadges } from './PactBadges';
import type { Severity } from '../../../../../lib/changelog/types';
import { pickCardFacts, type CardFacts } from '../../../../../lib/cardFacts';
import { relativeTime } from '../../../../../lib/relativeTime';
import { basePath as configuredBasePath } from '../../../../../lib/basePath';

/** The project row, with its latest version's card facts (BDX-2.2). */
interface Project extends Partial<CardFacts> {
  id: string;
  name: string;
  slug: string;
  description?: string;
  tenant_name?: string;
  created_at?: string;
}

interface Version {
  id: string;
  version_id: string;
  description?: string;
  change_log?: string;
  published: boolean;
  published_at?: string;
  created_at?: string;
}

interface ProjectClientProps {
  project: Project;
  /** The newest versions (at most 200; DBP-1.27). */
  versions: Version[];
  /** Every published public version of the project, listed here or not. */
  versionCount?: number;
  /** Classified max severity per version label, when a changelog row exists (CTG-3.2, #4476). */
  changelogSeverities: Record<string, Severity>;
  tenantSlug: string;
  projectSlug: string;
  /** The REST root browsers reach, from the server (`publicConfig()`). */
  restApiBaseUrl: string;
  /** The **Report this API** link (`reportHref()`); null when the site has no contact address. */
  reportHref: string | null;
}

export function ProjectClient({
  project,
  versions,
  versionCount,
  changelogSeverities,
  tenantSlug,
  projectSlug,
  restApiBaseUrl,
  reportHref,
}: ProjectClientProps) {
  const now = useNow();
  const latest = versions[0];
  // The list carries the newest versions only; the count is of all of them.
  const total = Math.max(versionCount ?? 0, versions.length);
  const [copied, setCopied] = useState(false);
  const basePath = configuredBasePath();

  const onCopyShareUrl = async () => {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* ignore clipboard failures */
    }
  };

  return (
    <AppShell containerSize="wide">
      <div className="space-y-8 py-8">
        <Breadcrumb
          items={[
            {
              label: project.tenant_name || tenantSlug,
              href: `/tenant/${tenantSlug}`,
            },
            { label: project.name },
          ]}
        />

        <EntityHeader
          variant="project"
          title={project.name}
          subtitle={`/${tenantSlug}/${project.slug}`}
          description={project.description}
          facts={pickCardFacts(project)}
          factsOmit={['updated']}
          badges={
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-medium text-emerald-700 dark:bg-emerald-500/10 dark:text-emerald-300">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-500"></span>
              Public
            </span>
          }
          meta={[
            { label: 'Versions', value: total },
            {
              label: 'Latest version',
              value: latest ? `v${latest.version_id}` : '—',
            },
            {
              label: 'Last updated',
              value: relativeTime(latest?.published_at, now) ?? '—',
            },
            {
              label: 'Organization',
              value: (
                <IntentLink
                  href={`/tenant/${tenantSlug}`}
                  className="text-[var(--brand-soft-text)] hover:underline"
                >
                  {project.tenant_name || tenantSlug}
                </IntentLink>
              ),
            },
          ]}
          actions={
            <>
              {latest && (
                <IntentLink
                  href={`/tenant/${tenantSlug}/${projectSlug}/${latest.version_id}`}
                  className="inline-flex items-center gap-1.5 rounded-md bg-[var(--brand)] px-3 py-1.5 text-sm font-medium text-white transition-colors hover:bg-[var(--brand-hover)]"
                >
                  <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                    <path strokeLinecap="round" strokeLinejoin="round" d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                  </svg>
                  View latest
                </IntentLink>
              )}
              {versions.length > 1 && (
                <Link
                  href={`/tenant/${tenantSlug}/${projectSlug}/compare`}
                  className="inline-flex items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-3 py-1.5 text-sm font-medium text-zinc-700 shadow-xs transition-colors hover:bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
                >
                  <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
                    <path strokeLinecap="round" strokeLinejoin="round" d="M8 7h12m0 0l-4-4m4 4l-4 4m0 6H4m0 0l4 4m-4-4l4-4" />
                  </svg>
                  Compare
                </Link>
              )}
              <button
                type="button"
                onClick={onCopyShareUrl}
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-3 py-1.5 text-sm font-medium text-zinc-700 shadow-xs transition-colors hover:bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
                aria-label="Copy share URL"
              >
                {copied ? (
                  <>
                    <svg className="h-4 w-4 text-emerald-600 dark:text-emerald-400" fill="none" stroke="currentColor" strokeWidth={2} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M5 13l4 4L19 7" />
                    </svg>
                    Copied
                  </>
                ) : (
                  <>
                    <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" d="M13.828 10.172a4 4 0 00-5.656 0l-4 4a4 4 0 105.656 5.656l1.102-1.101m-.758-4.899a4 4 0 005.656 0l4-4a4 4 0 00-5.656-5.656l-1.1 1.1" />
                    </svg>
                    Share
                  </>
                )}
              </button>
              {/* Subscribe links: plain anchors (route handlers, not pages), basePath-prefixed. */}
              <a
                href={`${basePath}/tenant/${tenantSlug}/${projectSlug}/changelog.xml`}
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-3 py-1.5 text-sm font-medium text-zinc-700 shadow-xs transition-colors hover:bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
                title="Subscribe to the changelog RSS feed"
              >
                <svg className="h-4 w-4 text-amber-500" fill="currentColor" viewBox="0 0 24 24">
                  <path d="M6.18 15.64a2.18 2.18 0 110 4.36 2.18 2.18 0 010-4.36zM4 10.1a9.9 9.9 0 019.9 9.9h-2.83A7.07 7.07 0 004 12.93V10.1zM4 4a16 16 0 0116 16h-2.83A13.17 13.17 0 004 6.83V4z" />
                </svg>
                RSS
              </a>
              <a
                href={`${basePath}/tenant/${tenantSlug}/${projectSlug}/changelog.json`}
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-3 py-1.5 text-sm font-medium text-zinc-700 shadow-xs transition-colors hover:bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
                title="Subscribe to the changelog JSON Feed"
              >
                <svg className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M17.25 6.75L22.5 12l-5.25 5.25m-10.5 0L1.5 12l5.25-5.25m7.5-3l-4.5 16.5" />
                </svg>
                JSON Feed
              </a>
              <ReportLink href={reportHref} />
            </>
          }
        />

        <PactBadges tenantSlug={tenantSlug} projectSlug={projectSlug} restApiBaseUrl={restApiBaseUrl} />

        <section className="space-y-4">
          <header className="flex items-end justify-between gap-3">
            <div>
              <h2 className="text-base font-semibold text-zinc-900 dark:text-zinc-50">
                Version history
              </h2>
              <p className="mt-0.5 text-[13px] text-zinc-500 dark:text-zinc-400">
                {versions.length === 0
                  ? 'No published versions yet.'
                  : total > versions.length
                    ? `${total} published versions. The newest ${versions.length} are listed here; the changelog has them all.`
                    : `${total} published ${total === 1 ? 'version' : 'versions'}, newest first.`}
              </p>
            </div>
            {versions.length > 0 && (
              // PCX-2.1 (#5896): every version's classified changes on one page.
              <Link
                href={`/tenant/${tenantSlug}/${projectSlug}/changelog`}
                className="inline-flex items-center gap-1.5 rounded-md border border-zinc-200 bg-white px-3 py-1.5 text-sm font-medium text-zinc-700 shadow-xs transition-colors hover:bg-zinc-50 dark:border-zinc-800 dark:bg-zinc-900 dark:text-zinc-300 dark:hover:bg-zinc-800"
              >
                <svg aria-hidden="true" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                </svg>
                Changelog
              </Link>
            )}
          </header>

          <VersionTimeline
            versions={versions}
            changelogSeverities={changelogSeverities}
            tenantSlug={tenantSlug}
            projectSlug={projectSlug}
            latestVersionId={latest?.version_id}
            searchable={versions.length > 5}
          />
        </section>
      </div>
    </AppShell>
  );
}
