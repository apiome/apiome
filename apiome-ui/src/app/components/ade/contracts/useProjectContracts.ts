'use client';

import { useEffect, useState } from 'react';
import { projectContractsOf, type ProjectContracts } from '@lib/contracts-verdicts';

/**
 * How a project's contracts stand (SCT-6.7, #7409), for the links beside it and its versions.
 *
 * The links are extras on another area's page, so nothing is shown while they load, when the role
 * cannot view contracts, or when the read fails: the page is complete without them.
 *
 * @param project - The project's or Catalog item's id, or `null` to read nothing.
 * @returns The verdicts, or `null`.
 */
export function useProjectContracts(project: string | null | undefined): ProjectContracts | null {
  const [read, setRead] = useState<{ project: string; contracts: ProjectContracts } | null>(null);
  useEffect(() => {
    if (!project) return undefined;
    let live = true;
    void (async () => {
      try {
        const response = await fetch(`/api/contracts/runs/by-version?${new URLSearchParams({ project }).toString()}`);
        const contracts = response.ok ? projectContractsOf(await response.json()) : null;
        if (live && contracts) setRead({ project, contracts });
      } catch {
        // The page is complete without the links.
      }
    })();
    return () => {
      live = false;
    };
  }, [project]);
  // Another project's answer is never shown while this one's is read.
  return read && read.project === project ? read.contracts : null;
}
