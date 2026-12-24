'use client';

/**
 * Read the server's quality history — QOT-1.1 (#7923).
 *
 * Two hooks over {@link fetchWorkspaceQualityHistory} and {@link fetchProjectQualityHistory}:
 * the Projects and API Library lists read the whole workspace once (one bounded, paged read, not
 * one call per card), and a catalog item's page reads its own project.
 *
 * A failed read is silent: the views fall back to the score stored on each project, exactly as
 * they do for a project with no history yet.
 */

import { useEffect, useState } from 'react';

import {
  fetchProjectQualityHistory,
  fetchWorkspaceQualityHistory,
  type ProjectQualitySnapshot,
} from '@/app/utils/quality-history';

/** Nothing recorded (also the value while a read is in flight). */
const EMPTY_WORKSPACE: Record<string, ProjectQualitySnapshot[]> = {};
const EMPTY_PROJECT: ProjectQualitySnapshot[] = [];

/**
 * The workspace's quality history, by project id (each list oldest first).
 *
 * @param refreshKey Read again whenever this changes (e.g. after an import closes).
 * @param enabled False to skip the read (no tenant selected yet).
 * @returns Project id → its snapshots; empty until the read resolves.
 */
export function useWorkspaceQualityHistory(
  refreshKey: unknown = 0,
  enabled = true
): Record<string, ProjectQualitySnapshot[]> {
  const [history, setHistory] = useState<Record<string, ProjectQualitySnapshot[]>>(EMPTY_WORKSPACE);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    void (async () => {
      try {
        const next = await fetchWorkspaceQualityHistory();
        if (!cancelled) setHistory(next);
      } catch {
        // Silent: see the module note.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [refreshKey, enabled]);

  return history;
}

/**
 * One project's quality history (oldest first).
 *
 * @param projectId The project id; nothing is read while it is empty.
 * @returns Its snapshots; empty until the read resolves.
 */
export function useProjectQualityHistory(projectId: string | null | undefined): ProjectQualitySnapshot[] {
  const [loaded, setLoaded] = useState<{ id: string; history: ProjectQualitySnapshot[] } | null>(null);

  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    void (async () => {
      try {
        const history = await fetchProjectQualityHistory(projectId);
        if (!cancelled) setLoaded({ id: projectId, history });
      } catch {
        // Silent: see the module note.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [projectId]);

  return loaded && loaded.id === projectId ? loaded.history : EMPTY_PROJECT;
}
