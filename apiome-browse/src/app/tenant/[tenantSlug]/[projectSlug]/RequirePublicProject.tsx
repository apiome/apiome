import { notFound } from 'next/navigation';
import type { ReactNode } from 'react';

import { getPublicProjectIdentity } from '../../../../../lib/db/identity';

/**
 * The layout of a project's pages that have a `loading.tsx` (RCB-30, #7609).
 *
 * A page with a skeleton starts its response with `200` before its data is read, so it can no longer
 * answer `404`. A layout runs before the skeleton is sent, so the check for a project that is not
 * public is made here. The page shares the read through React's `cache()`.
 *
 * @param props.params - The route's parameters.
 * @param props.children - The page.
 */
export async function RequirePublicProject({
  params,
  children,
}: {
  params: Promise<{ tenantSlug: string; projectSlug: string }>;
  children: ReactNode;
}) {
  const { tenantSlug, projectSlug } = await params;
  if (!(await getPublicProjectIdentity(tenantSlug, projectSlug))) notFound();
  return children;
}
