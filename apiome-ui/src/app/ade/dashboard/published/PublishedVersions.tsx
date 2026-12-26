'use client';

/**
 * Ship → Published versions (HIVE-8.1, #5327).
 *
 * Authority: `docs/mockups/ship/published.html`, whose **Notes → Keeps (1:1)** list is this
 * ticket's acceptance criteria; DESIGN.md §5.3 (page header), §8 (list page: header → toolbar
 * → table → foot) and §3.1 (status vocabulary).
 *
 * ### What this screen is
 *
 * Every locked, published revision in the workspace, and the three things a consumer-facing
 * publication has that a draft does not: an access URL, a visibility, and a hosted mock. It is
 * a *ship* surface — nothing is authored here. There is deliberately no unpublish and no
 * delete: both belong to the revision, and the revision is edited on Build → Versions.
 *
 * ### What it owns, and what it no longer decides
 *
 * It owns the read, the two writes (visibility, and the mock toggle it delegates), which
 * overlay is open, and the clipboard. It owns none of the rules: the four viewer URLs, the
 * search predicate, the confirm's copy, the gate on the View fly-out, the foot's sentence and
 * the lifecycle pill are all `publishedModel`, where they are tested without rendering a
 * screen. The 707-line component this replaces decided every one of them inline.
 *
 * ### Five things this fixes rather than restyles
 *
 * 1. **A failed read looked like an empty workspace.** `getPublishedVersionsForTenant` used to
 *    answer a database outage with `[]`, and the screen drew "No published versions" over it.
 *    The read reports its failure now, and the table draws it with a retry.
 * 2. **The copied state was invisible.** A `copiedUrl` state was set and cleared after two
 *    seconds and never rendered; the only way to copy an access URL was the kebab, and nothing
 *    confirmed it. The Access URL cell is the copy button now.
 * 3. **The View fly-out was mouse-only.** It opened on `mouseenter`, closed on `mouseleave`,
 *    and had no keyboard route in or out. It is a Radix `DropdownMenu.Sub` now.
 * 4. **A failed visibility change opened a second dialog.** The screen answered one modal with
 *    another; the failure is the mockup's danger banner now, and it names what went wrong.
 * 5. **The search box vanished with the rows.** Loading, empty and search-miss each replaced
 *    the whole table *and* its toolbar, so the only way out of a bad search was to reload. All
 *    three are inside the table's card now.
 *
 * ### Sunset readiness (RDG-5.3, #5788)
 *
 * When any row is deprecated the screen also reads the sunset timeline once, for its
 * `stillUsed` blocks, and the table draws *Still used by N consumers* under those rows. The
 * read only decorates rows already on screen: a failure leaves them without the line.
 */

import { useRouter, useSearchParams } from 'next/navigation';
import { OwnerFilter, useTeams } from '@/app/components/ade/owners';
import { sanitizeTeamParam, TEAM_PARAM, withTeamParam, type EntityOwner } from '@lib/owners';
import { isFeatureReleased } from '@lib/feature-release';
import * as React from 'react';
import Link from 'next/link';
import { KeyRound } from 'lucide-react';
import { toast } from '../../../components/ui/toast';

import { useAuthSession } from '@lib/auth/session-client';
import type { ShortcutBinding } from '@lib/shortcuts';
import {
  getApiKeysForTenant,
  getPublishedVersionsForTenant,
  updateVersionVisibility,
} from '@lib/db/helper-actions';
import { buildMockBaseUrl } from '@lib/mock/mockUrl';
import { DEFAULT_LIST_ROWS } from '@lib/db/list-bounds';

import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { useShortcuts } from '@/app/hooks/useShortcuts';
import { useMockUsage } from '@/app/hooks/useMockUsage';
import { Alert, AlertDescription } from '@/app/components/ui/Alert';
import { Button } from '@/app/components/ui/Button';
import {
  DataTableFoot,
  DataTableSearch,
  DataTableToolbar,
} from '@/app/components/ui/DataTable';
import { EmptyState, GatedState } from '@/app/components/ui/EmptyState';
import { useDialog } from '@/app/components/providers/DialogProvider';
import type { VersionMockChange } from '@/app/components/ade/dashboard/VersionMockCell';
import { stillUsedByRevision, type SunsetUsage } from '@/app/components/ade/sunset/sunsetModel';
import {
  clearLegacyPreviewApiKeys,
  clearStoredPreviewApiKey,
  getStoredPreviewApiKey,
  setStoredPreviewApiKey,
} from '@/app/utils/preview-api-key-storage';
import {
  API_KEYS_HREF,
  COPIED_URL_RESET_MS,
  COPY_URL_FAILURE,
  COPY_URL_SUCCESS,
  HOME_HREF,
  PREVIEW_KEY_CLEARED,
  PUBLISHED_EMPTY,
  PUBLISHED_NO_MATCHES,
  PUBLISHED_NO_MATCHES_LOADED,
  PUBLISHED_NO_TENANT,
  PublishedApiKeyDialog,
  PublishedTable,
  VERSIONS_HREF,
  VISIBILITY_UNKNOWN_ERROR,
  hasUsableApiKey,
  isPublishedListFiltered,
  nextVisibility,
  publishedFootLabel,
  publishedLifecyclePill,
  publishedSummaryLine,
  publishedViewUrl,
  searchPublishedVersions,
  visibilityChangedToast,
  visibilityConfirm,
  visibilityErrorMessage,
  withPreviewToken,
  type PublishedApiKeySummary,
  type PublishedRowAction,
  type PublishedVersion,
  type PublishedViewKind,
} from '@/app/components/ade/published';
import { requestPreviewToken } from '@/app/components/ade/published/previewToken';

/** How many revisions one read asks for; "Load more" asks for the next that many. */
const PUBLISHED_PAGE_SIZE = DEFAULT_LIST_ROWS;

/** What `getPublishedVersionsForTenant` answers, parsed. */
interface PublishedVersionsPayload {
  success?: boolean;
  versions?: PublishedVersion[];
  /** Whether the workspace has revisions after this page. */
  hasMore?: boolean;
  /** Where the next page starts; `null` on the last page. */
  nextCursor?: string | null;
  error?: string;
}

export interface PublishedVersionsProps {
  /** The REST base URL, resolved on the server per request (see `page.tsx`). */
  restApiBaseUrl: string;
  /** Public base URL of the hosted mock runtime (#4443, SIM-2.2), e.g. `https://mock.example.com`. */
  mockApiBaseUrl: string;
}

/**
 * Render the Published surface. See {@link PublishedVersionsProps}.
 *
 * @returns The page.
 */
export default function PublishedVersions({
  restApiBaseUrl,
  mockApiBaseUrl,
}: PublishedVersionsProps) {
  const { data: session } = useAuthSession();
  const { confirm: confirmDialog } = useDialog();
  const sessionUser = session?.user as
    | { user_id?: string; current_tenant_id?: string }
    | undefined;
  const currentTenantId = sessionUser?.current_tenant_id;
  const userId = sessionUser?.user_id;

  // ---- the list ---------------------------------------------------------------------------

  const [versions, setVersions] = React.useState<PublishedVersion[]>([]);
  const [loading, setLoading] = React.useState(true);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [query, setQuery] = React.useState('');
  // The list is read a page at a time (DBP-1.13, #7196): `nextCursor` is where "Load more"
  // continues from, and `null` once every revision is loaded.
  const [nextCursor, setNextCursor] = React.useState<string | null>(null);
  const [loadingMore, setLoadingMore] = React.useState(false);
  const [loadMoreError, setLoadMoreError] = React.useState<string | null>(null);
  /** Bumps on every first-page read, so a "Load more" answered after it is dropped. */
  const listGeneration = React.useRef(0);
  const hasMore = nextCursor !== null;

  // CDG-2.4: the owner filter lives in the URL (`?team=`) and is applied in the read's SQL.
  const router = useRouter();
  const searchParams = useSearchParams();
  // Ignored while ownership is held back with Teams (lib/feature-release.ts).
  const teamFilter = isFeatureReleased('teams') ? sanitizeTeamParam(searchParams.get(TEAM_PARAM)) : null;
  const { teams, loading: teamsLoading } = useTeams();
  const setTeamFilter = React.useCallback(
    (team: string | null) => {
      const next = withTeamParam(new URLSearchParams(searchParams.toString()), team);
      router.replace(next.toString() ? `?${next.toString()}` : '?', { scroll: false });
    },
    [router, searchParams]
  );

  const [apiKeys, setApiKeys] = React.useState<PublishedApiKeySummary[]>([]);
  const [changingVisibility, setChangingVisibility] = React.useState<string | null>(null);
  const [visibilityError, setVisibilityError] = React.useState<string | null>(null);
  const [copiedVersionId, setCopiedVersionId] = React.useState<string | null>(null);

  const searchRef = React.useRef<HTMLInputElement | null>(null);
  const copyResetRef = React.useRef<ReturnType<typeof setTimeout> | null>(null);

  const loadPublishedVersions = React.useCallback(async () => {
    listGeneration.current += 1;
    setNextCursor(null);
    setLoadMoreError(null);
    if (!currentTenantId) {
      setVersions([]);
      setLoadError(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const payload = JSON.parse(
        await getPublishedVersionsForTenant(currentTenantId, teamFilter, {
          limit: PUBLISHED_PAGE_SIZE,
        })
      ) as PublishedVersionsPayload;
      if (payload?.success === false) {
        setVersions([]);
        setLoadError(payload.error || 'The published versions could not be read.');
        return;
      }
      setVersions(Array.isArray(payload?.versions) ? payload.versions : []);
      setNextCursor(payload?.hasMore && payload.nextCursor ? payload.nextCursor : null);
      setLoadError(null);
    } catch (error) {
      console.error('Failed to load published versions:', error);
      setVersions([]);
      setLoadError(error instanceof Error ? error.message : 'The published versions could not be read.');
    } finally {
      setLoading(false);
    }
  }, [currentTenantId, teamFilter]);

  /** Read the page after the last loaded revision and append it. */
  const loadMorePublishedVersions = React.useCallback(async () => {
    if (!currentTenantId || !nextCursor) return;
    const generation = listGeneration.current;
    setLoadingMore(true);
    setLoadMoreError(null);
    try {
      const payload = JSON.parse(
        await getPublishedVersionsForTenant(currentTenantId, teamFilter, {
          limit: PUBLISHED_PAGE_SIZE,
          cursor: nextCursor,
        })
      ) as PublishedVersionsPayload;
      if (generation !== listGeneration.current) return;
      if (payload?.success === false) {
        setLoadMoreError(payload.error || 'More published versions could not be read.');
        return;
      }
      const more = Array.isArray(payload?.versions) ? payload.versions : [];
      setVersions((current) => {
        const seen = new Set(current.map((version) => version.id));
        return [...current, ...more.filter((version) => !seen.has(version.id))];
      });
      setNextCursor(payload?.hasMore && payload.nextCursor ? payload.nextCursor : null);
    } catch (error) {
      if (generation !== listGeneration.current) return;
      console.error('Failed to load more published versions:', error);
      setLoadMoreError(
        error instanceof Error ? error.message : 'More published versions could not be read.'
      );
    } finally {
      setLoadingMore(false);
    }
  }, [currentTenantId, teamFilter, nextCursor]);

  /** A suggestion confirmed from the list: every version of that project updates in place. */
  const updateOwner = React.useCallback((projectId: string, owner: EntityOwner | null) => {
    setVersions((current) =>
      current.map((version) => (version.project_id === projectId ? { ...version, owner } : version))
    );
  }, []);

  React.useEffect(() => {
    void loadPublishedVersions();
  }, [loadPublishedVersions]);

  React.useEffect(() => {
    if (!currentTenantId) {
      setApiKeys([]);
      return;
    }
    let cancelled = false;
    void getApiKeysForTenant(currentTenantId).then((result) => {
      if (cancelled) return;
      try {
        const parsed = JSON.parse(result) as PublishedApiKeySummary[];
        setApiKeys(Array.isArray(parsed) ? parsed : []);
      } catch {
        setApiKeys([]);
      }
    });
    return () => {
      cancelled = true;
    };
  }, [currentTenantId]);

  // A pending "copied" reset must not fire into an unmounted screen.
  React.useEffect(
    () => () => {
      if (copyResetRef.current) clearTimeout(copyResetRef.current);
    },
    []
  );

  // ---- sunset readiness (RDG-5.3) ----------------------------------------------------------

  /** Whether any row is deprecated — the only rows the "still used" line is drawn on. */
  const hasDeprecated = React.useMemo(
    () => versions.some((version) => publishedLifecyclePill(version) !== null),
    [versions]
  );
  const [stillUsed, setStillUsed] = React.useState<ReadonlyMap<string, SunsetUsage>>(
    () => new Map()
  );
  React.useEffect(() => {
    if (!currentTenantId || !hasDeprecated) {
      setStillUsed(new Map());
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const response = await fetch('/api/versions/sunset-timeline');
        const data = await response.json();
        if (!cancelled && response.ok && data?.success && Array.isArray(data.entries)) {
          setStillUsed(stillUsedByRevision(data.entries));
        }
      } catch {
        // Decoration only: the rows stay, without the line.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [currentTenantId, hasDeprecated]);

  /** 30-day mock usage across the tenant's published versions (#4443, SIM-2.2). */
  const { seriesByVersion: mockUsageByVersion } = useMockUsage({
    enabled: Boolean(currentTenantId),
  });

  const visible = React.useMemo(
    () => searchPublishedVersions(versions, query),
    [versions, query]
  );

  const menuContext = React.useMemo(
    () => ({ hasApiKey: hasUsableApiKey(apiKeys) }),
    [apiKeys]
  );

  // ---- the remembered preview key -----------------------------------------------------------

  const [apiKeyDialog, setApiKeyDialog] = React.useState<{
    version: PublishedVersion;
    kind: PublishedViewKind;
  } | null>(null);
  const [apiKeyInput, setApiKeyInput] = React.useState('');
  const [rememberApiKey, setRememberApiKey] = React.useState(false);
  const [apiKeyError, setApiKeyError] = React.useState<string | null>(null);
  const [checkingKey, setCheckingKey] = React.useState(false);
  /** Bumps when a key prompt opens or closes, so the answer for a cancelled one is dropped. */
  const promptGeneration = React.useRef(0);
  /** Bumps when the stored key changes, so the dialog re-reads `sessionStorage`. */
  const [storedKeyRevision, setStoredKeyRevision] = React.useState(0);

  // Earlier releases kept the key in `localStorage`, past sign-out (RCU-61, #7865).
  React.useEffect(() => clearLegacyPreviewApiKeys(), []);

  const hasSavedKey = React.useMemo(() => {
    void storedKeyRevision;
    return getStoredPreviewApiKey(userId, currentTenantId) !== null;
  }, [currentTenantId, storedKeyRevision, userId]);

  /** Open one viewer in a new tab, with a preview token when the revision is private. */
  const openViewer = React.useCallback(
    (version: PublishedVersion, kind: PublishedViewKind, previewToken: string | null) => {
      window.open(
        withPreviewToken(publishedViewUrl(restApiBaseUrl, version, kind), previewToken),
        '_blank',
        'noopener'
      );
    },
    [restApiBaseUrl]
  );

  /** Ask for a key, seeded empty and with "remember" back off; `reason` says why it is asked again. */
  const promptForKey = React.useCallback(
    (version: PublishedVersion, kind: PublishedViewKind, reason: string | null = null) => {
      promptGeneration.current += 1;
      setApiKeyInput('');
      setRememberApiKey(false);
      setApiKeyError(reason);
      setCheckingKey(false);
      setApiKeyDialog({ version, kind });
    },
    []
  );

  /** Close the prompt and forget what was typed. */
  const closeKeyPrompt = React.useCallback(() => {
    promptGeneration.current += 1;
    setApiKeyDialog(null);
    setApiKeyInput('');
    setApiKeyError(null);
    setCheckingKey(false);
  }, []);

  /**
   * Open a viewer, prompting for a key only when the revision is private and this tab does not
   * already remember one that works.
   */
  const openWithKeyIfNeeded = React.useCallback(
    async (version: PublishedVersion, kind: PublishedViewKind) => {
      if (version.visibility !== 'private') {
        openViewer(version, kind, null);
        return;
      }
      const stored = getStoredPreviewApiKey(userId, currentTenantId);
      if (!stored) {
        promptForKey(version, kind);
        return;
      }
      const result = await requestPreviewToken(version, stored);
      if (result.ok) openViewer(version, kind, result.token);
      else promptForKey(version, kind, result.error);
    },
    [currentTenantId, openViewer, promptForKey, userId]
  );

  const submitApiKey = React.useCallback(async () => {
    if (!apiKeyDialog) return;
    const key = apiKeyInput.trim();
    if (!key) return;
    const generation = promptGeneration.current;
    setApiKeyError(null);
    setCheckingKey(true);
    const result = await requestPreviewToken(apiKeyDialog.version, key);
    if (generation !== promptGeneration.current) return;
    if (!result.ok) {
      setCheckingKey(false);
      setApiKeyError(result.error);
      return;
    }
    openViewer(apiKeyDialog.version, apiKeyDialog.kind, result.token);
    if (rememberApiKey && userId && currentTenantId) {
      setStoredPreviewApiKey(userId, currentTenantId, key);
      setStoredKeyRevision((revision) => revision + 1);
    }
    closeKeyPrompt();
  }, [apiKeyDialog, apiKeyInput, closeKeyPrompt, currentTenantId, openViewer, rememberApiKey, userId]);

  const clearSavedKey = React.useCallback(() => {
    clearStoredPreviewApiKey(userId, currentTenantId);
    setStoredKeyRevision((revision) => revision + 1);
    toast.success(PREVIEW_KEY_CLEARED);
  }, [currentTenantId, userId]);

  // ---- the writes ---------------------------------------------------------------------------

  const copyAccessUrl = React.useCallback(
    async (version: PublishedVersion) => {
      try {
        await navigator.clipboard.writeText(publishedViewUrl(restApiBaseUrl, version, 'openapi'));
        setCopiedVersionId(version.id);
        toast.success(COPY_URL_SUCCESS);
        if (copyResetRef.current) clearTimeout(copyResetRef.current);
        copyResetRef.current = setTimeout(() => setCopiedVersionId(null), COPIED_URL_RESET_MS);
      } catch (error) {
        console.error('Failed to copy URL:', error);
        toast.error(COPY_URL_FAILURE);
      }
    },
    [restApiBaseUrl]
  );

  const toggleVisibility = React.useCallback(
    async (version: PublishedVersion) => {
      const next = nextVisibility(version);
      if (!(await confirmDialog(visibilityConfirm(version)))) return;

      setVisibilityError(null);
      setChangingVisibility(version.id);
      try {
        const response = JSON.parse(await updateVersionVisibility(version.id, next)) as {
          success?: boolean;
          error?: string;
        };
        if (response?.success) {
          setVersions((current) =>
            current.map((row) => (row.id === version.id ? { ...row, visibility: next } : row))
          );
          toast.success(visibilityChangedToast(next));
          return;
        }
        setVisibilityError(visibilityErrorMessage(response?.error));
      } catch (error) {
        console.error('Failed to update visibility:', error);
        setVisibilityError(VISIBILITY_UNKNOWN_ERROR);
      } finally {
        setChangingVisibility(null);
      }
    },
    [confirmDialog]
  );

  /** Fold a successful mock toggle round-trip back into the row (#4443). */
  const handleMockChanged = React.useCallback(
    (versionRecordId: string, change: VersionMockChange) => {
      setVersions((current) =>
        current.map((row) =>
          row.id === versionRecordId ? { ...row, mock_enabled: change.mockEnabled } : row
        )
      );
    },
    []
  );

  const handleRowAction = React.useCallback(
    (action: PublishedRowAction, version: PublishedVersion) => {
      switch (action) {
        case 'openapi':
        case 'arazzo':
        case 'json':
        case 'swagger':
          void openWithKeyIfNeeded(version, action);
          break;
        case 'key':
          // The row's key button always asks, so a remembered key can be replaced.
          promptForKey(version, 'openapi');
          break;
        case 'copy':
          void copyAccessUrl(version);
          break;
        case 'visibility':
          void toggleVisibility(version);
          break;
      }
    },
    [copyAccessUrl, openWithKeyIfNeeded, promptForKey, toggleVisibility]
  );

  /** Where the hosted mock for one row is served from — the REST `_mock_base_url` shape (#4422). */
  const mockBaseUrl = React.useCallback(
    (version: PublishedVersion) =>
      buildMockBaseUrl(mockApiBaseUrl, version.tenant_slug, version.project_slug, version.version_id),
    [mockApiBaseUrl]
  );

  /* `/` — DESIGN.md §8's list-page key. Registered only while a workspace is chosen, because
     it acts on a list that does not exist without one. There is no `N`: nothing is created
     here. */
  const shortcuts = React.useMemo<readonly ShortcutBinding[]>(
    () =>
      currentTenantId
        ? [
            {
              id: 'published-filter',
              scope: 'list',
              description: 'Filter published versions',
              chord: { key: '/' },
              run: () => searchRef.current?.focus(),
            },
          ]
        : [],
    [currentTenantId]
  );
  useShortcuts(shortcuts);

  // ---- the page -----------------------------------------------------------------------------

  const toolbar = (
    <DataTableToolbar data-testid="published-toolbar">
      <DataTableSearch
        ref={searchRef}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder="Search by project name, version, or description…  ( / )"
        aria-label="Search published versions"
        data-testid="published-search"
      />
      <OwnerFilter
        teams={teams}
        loading={teamsLoading}
        value={teamFilter}
        onChange={setTeamFilter}
        testId="published-owner-filter"
      />
    </DataTableToolbar>
  );

  const footer =
    versions.length > 0 ? (
      <DataTableFoot data-testid="published-foot">
        <span>
          {publishedFootLabel(visible.length, versions.length, hasMore)}
          {isPublishedListFiltered(query, visible.length, versions.length) ? (
            <span className="pub-foot__filtered"> (filtered)</span>
          ) : null}
        </span>
        {hasMore ? (
          <Button
            variant="outline"
            size="sm"
            disabled={loadingMore}
            title={loadingMore ? 'Loading the next page of published versions' : undefined}
            onClick={() => void loadMorePublishedVersions()}
            data-testid="published-load-more"
          >
            {loadingMore ? 'Loading…' : 'Load more'}
          </Button>
        ) : null}
        <span className="pub-foot__hint">
          Visibility is the only change made here — publish and unpublish live on Versions.
        </span>
      </DataTableFoot>
    ) : undefined;

  const empty =
    versions.length === 0 ? (
      <EmptyState
        variant="compact"
        surface={false}
        title={PUBLISHED_EMPTY.title}
        description={PUBLISHED_EMPTY.description}
        action={
          <Button asChild data-testid="published-empty-versions">
            <Link href={VERSIONS_HREF}>{PUBLISHED_EMPTY.actionLabel}</Link>
          </Button>
        }
      />
    ) : (
      <EmptyState
        variant="compact"
        surface={false}
        tone="neutral"
        title={(hasMore ? PUBLISHED_NO_MATCHES_LOADED : PUBLISHED_NO_MATCHES).title}
        description={(hasMore ? PUBLISHED_NO_MATCHES_LOADED : PUBLISHED_NO_MATCHES).description}
        action={
          <Button variant="outline" onClick={() => setQuery('')} data-testid="published-clear-search">
            Clear search
          </Button>
        }
      />
    );

  return (
    <Page>
      <PageHeader
        breadcrumb={[{ label: 'Home', href: HOME_HREF }, { label: 'Ship' }, { label: 'Published' }]}
        title="Published versions"
        description={publishedSummaryLine(versions, hasMore)}
        actions={
          <Button variant="outline" asChild data-testid="published-api-keys">
            <Link href={API_KEYS_HREF}>
              <KeyRound aria-hidden />
              API keys
            </Link>
          </Button>
        }
      />

      <PageBody>
        {!currentTenantId ? (
          <GatedState
            title={PUBLISHED_NO_TENANT.title}
            description={PUBLISHED_NO_TENANT.description}
          />
        ) : (
          <>
            {visibilityError ? (
              <Alert
                variant="danger"
                data-testid="published-visibility-error"
                actions={
                  <Button variant="ghost" size="sm" onClick={() => setVisibilityError(null)}>
                    Dismiss
                  </Button>
                }
              >
                <AlertDescription>{visibilityError}</AlertDescription>
              </Alert>
            ) : null}

            {loadMoreError ? (
              <Alert
                variant="danger"
                data-testid="published-load-more-error"
                actions={
                  <Button variant="ghost" size="sm" onClick={() => void loadMorePublishedVersions()}>
                    Retry
                  </Button>
                }
              >
                <AlertDescription>{loadMoreError}</AlertDescription>
              </Alert>
            ) : null}

            <PublishedTable
              versions={visible}
              loading={loading}
              error={loadError}
              onRetry={() => void loadPublishedVersions()}
              menuContext={menuContext}
              changingVisibility={changingVisibility}
              copiedVersionId={copiedVersionId}
              mockBaseUrl={mockBaseUrl}
              mockUsageByVersion={mockUsageByVersion}
              onMockChanged={handleMockChanged}
              onToggleVisibility={(version) => void toggleVisibility(version)}
              onCopyAccessUrl={(version) => void copyAccessUrl(version)}
              onRowAction={handleRowAction}
              toolbar={toolbar}
              footer={footer}
              empty={empty}
              onOwnerChange={updateOwner}
              stillUsedByRevision={stillUsed}
            />
          </>
        )}
      </PageBody>

      <PublishedApiKeyDialog
        open={apiKeyDialog !== null}
        onClose={closeKeyPrompt}
        value={apiKeyInput}
        onValueChange={(next) => {
          setApiKeyInput(next);
          setApiKeyError(null);
        }}
        error={apiKeyError}
        pending={checkingKey}
        remember={rememberApiKey}
        onRememberChange={setRememberApiKey}
        hasSavedKey={hasSavedKey}
        onClearSavedKey={clearSavedKey}
        onSubmit={() => void submitApiKey()}
      />
    </Page>
  );
}
