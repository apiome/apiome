'use client';

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { getPlatformNavGroups, type ResolvedPlatformNavGroup } from '@lib/platform-nav';
import {
  PALETTE_SHORTCUT,
  SEARCH_SHORTCUT,
  type ShortcutBinding,
} from '@lib/shortcuts';
import { guardedPush } from '@/app/hooks/leaveCheck';
import { useShortcuts } from '@/app/hooks/useShortcuts';
import CommandPalette from './CommandPalette';
import {
  registerCommandPaletteHost,
  type CommandPaletteRequest,
} from './commandPaletteBus';
import {
  buildCommandGroups,
  parseCommandQuery,
  type PaletteCommand,
} from './commandPaletteModel';
import { useCommandPaletteRecents } from './commandPaletteRecents';
import {
  publishCommandPaletteSession,
  useCommandPaletteProviderGroups,
} from './commandPaletteProviders';
import { listPinnedProjectsForSession } from '@lib/db/project-pins';
import type { PinnedProject } from '@lib/db/dashboard-home-model';

/**
 * Mounts the command palette and answers requests to open it (HIVE-3.6, #5292).
 *
 * The same shape as `PreferencesDrawerHost` (HIVE-1.4), because the palette has the same
 * problem: three entry points in three component trees — the rail's search trigger, the
 * `⌘K` chord and the preferences pane's shortcut row — and no component among them that
 * could sensibly own the dialog for the others. The host registers on
 * `registerCommandPaletteHost()` and every entry point calls `openCommandPalette()`.
 *
 * ### Where it is mounted, and why exactly once
 *
 * The same two places `PreferencesDrawerHost` is mounted, which between them cover every
 * `/ade` route with exactly one host on each: `AppShell` (every route with a rail, Tools
 * included since HIVE-3.8) and `AdeHome` (the launcher, the one route without one). The two
 * are mutually exclusive by construction — the launcher is not a shell route — so the
 * acceptance criterion *`⌘K` opens from any `/ade` route* holds without two palettes ever
 * binding the chord at once. A third mount used to live in `TopHeader`, for the routes the
 * rail had not reached yet; #5294 retired the header once it had reached all of them.
 *
 * Mounting it in `AppShell` rather than in the `/ade` layout is also what gives the
 * dashboard's palette the *whole* navigation model: the shell has already resolved the
 * commercial destinations this licence is entitled to, and passes them in, so the palette
 * and the rail cannot offer different lists. `AppShell` can be told not to
 * (`commandPalette={false}`), which is what the admin console's rail needs —
 * `docs/mockups/foundations/shell.html` specifies it with *no ⌘K search*, because the admin
 * console has no workspace scope to search within.
 *
 * ### What it knows
 *
 * One field: the active workspace. It is passed in rather than read from the session,
 * because every chrome that mounts this already holds it — `AdeAppShell` reads it from the
 * session — and a second `useAuthSession()` here would both duplicate that read and make the
 * palette unmountable by a surface that injects its session rather than providing one, which
 * is what the commercial Studio's shell does.
 *
 * Everything else follows from it: destinations come from the HIVE-3.2 navigation model
 * resolved for that workspace, exactly as the rail resolves them (commercial destinations
 * can be handed in by a chrome that has already fetched its entitlements —
 * {@link CommandPaletteHostProps.groups}), and Recent rows come from `localStorage`, scoped
 * to it.
 *
 * ### What surfaces add — providers (SUX-4.5)
 *
 * A surface with commands of its own registers a provider (`commandPaletteProviders.ts`)
 * rather than mounting a second palette, and its groups are merged into this one list. The
 * host publishes its open flag and query back through the same module, so a provider can
 * answer from a server search while the palette is open.
 */

/** Props for {@link CommandPaletteHost}. */
export interface CommandPaletteHostProps {
  /**
   * Navigation groups to offer, gating already resolved.
   *
   * Defaults to `getPlatformNavGroups()` for {@link currentTenantId} — the first-party
   * model. A surface that has already resolved commercial destinations (as `AdeAppShell`
   * does for the rail) can pass its own list so the palette and the rail agree.
   */
  groups?: readonly ResolvedPlatformNavGroup[];
  /**
   * `current_tenant_id` from the session, if any.
   *
   * Gates the workspace-scoped rows and scopes the Recent group. Absent, the palette is the
   * one a reader with no workspace sees: every destination still listed, each saying why it
   * cannot be used.
   */
  currentTenantId?: string | null;
}

/**
 * The palette, wired to the surface that mounts it.
 *
 * @param props See {@link CommandPaletteHostProps}.
 * @returns The palette dialog; Radix keeps it out of the DOM while it is closed.
 */
export default function CommandPaletteHost({
  groups,
  currentTenantId = null,
}: CommandPaletteHostProps) {
  const router = useRouter();

  const [open, setOpen] = React.useState(false);
  const [query, setQuery] = React.useState('');

  const { recents, record } = useCommandPaletteRecents(currentTenantId);

  // Favorites (#542): the reader's pinned projects, re-read each time the palette opens so a pin
  // made on another page (or another device) is there without a reload. Nothing is read while
  // the palette is closed, and a failed read just leaves the group out.
  const [favorites, setFavorites] = React.useState<readonly PinnedProject[]>([]);
  React.useEffect(() => {
    if (!open || !currentTenantId) return;
    let cancelled = false;
    void listPinnedProjectsForSession()
      .catch(() => [] as PinnedProject[])
      .then((pins) => {
        if (!cancelled) setFavorites(pins);
      });
    return () => {
      cancelled = true;
    };
  }, [open, currentTenantId]);

  const derivedGroups = React.useMemo(
    () => groups ?? getPlatformNavGroups({ currentTenantId }),
    [groups, currentTenantId]
  );

  // Every surface's own rows (SUX-4.5), and what they need to know to produce them.
  const providerGroups = useCommandPaletteProviderGroups();
  React.useEffect(() => {
    publishCommandPaletteSession({ open, query });
  }, [open, query]);
  // A host that unmounts leaves no open palette behind for a provider to keep searching for.
  React.useEffect(() => () => publishCommandPaletteSession({ open: false, query: '' }), []);

  const { commandsOnly } = parseCommandQuery(query);
  const commandGroups = React.useMemo(
    () =>
      buildCommandGroups({
        navGroups: derivedGroups,
        recents,
        favorites: currentTenantId ? favorites : [],
        currentTenantId,
        commandsOnly,
        providerGroups,
      }),
    [derivedGroups, recents, favorites, currentTenantId, commandsOnly, providerGroups]
  );

  /**
   * Open the palette, optionally with something already typed.
   *
   * Every open starts from the request rather than from the last search: a palette that
   * remembered what you typed a route ago would answer a question nobody asked.
   */
  const openPalette = React.useCallback((request?: CommandPaletteRequest) => {
    setQuery(request?.query ?? '');
    setOpen(true);
  }, []);

  // Answer `openCommandPalette()` for as long as this host is mounted.
  React.useEffect(() => registerCommandPaletteHost(openPalette), [openPalette]);

  // `⌘K` / `Ctrl+K` — which works wherever focus is, including inside a filter box, because
  // that is the case the palette exists for — and `/`, the *search* key of `DESIGN.md` §8.
  // Both are registered with the shared registry (HIVE-3.7), so they are in the `?` sheet
  // exactly while a palette is mounted to answer them, and a list page that wants `/` for
  // its own filter box registers over the top of this one while it is on screen.
  const shortcuts = React.useMemo<readonly ShortcutBinding[]>(
    () => [
      { ...PALETTE_SHORTCUT, run: () => openPalette() },
      { ...SEARCH_SHORTCUT, run: () => openPalette() },
    ],
    [openPalette]
  );
  useShortcuts(shortcuts);

  /**
   * Act on a chosen row: close, remember, then go.
   *
   * Closing first is what lets the dialog give focus back to whatever opened it before the
   * route changes — a navigation that happened while the trap was still up would leave the
   * caret in a dialog that no longer exists.
   *
   * Only *destinations* are remembered. An action is a thing you do, not a place you were,
   * and "Recent: New project…" would offer to repeat work rather than to resume it.
   *
   * @param command The row the reader chose.
   */
  const handleSelect = React.useCallback(
    (command: PaletteCommand) => {
      if (command.disabled) return;
      setOpen(false);

      if (command.href) {
        // Actions are verbs, not places; favorites are already one step away.
        if (command.group !== 'action' && command.group !== 'favorite') {
          record({
            id: command.id.replace(/^recent-/, ''),
            label: command.label,
            href: command.href,
            meta: command.meta,
            icon: command.icon,
          });
        }
        // Asks first when the screen holds unsaved work, as a click on a link does.
        guardedPush(router, command.href);
        return;
      }

      command.run?.();
    },
    [record, router]
  );

  return (
    <CommandPalette
      open={open}
      onOpenChange={setOpen}
      groups={commandGroups}
      query={query}
      onQueryChange={setQuery}
      onSelect={handleSelect}
    />
  );
}
