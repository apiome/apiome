import * as React from 'react';

import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { LoadingState } from '@/app/components/ui/LoadingState';
import { Skeleton, SkeletonCardGrid } from '@/app/components/ui/Skeleton';

/**
 * What stands beside the navigation while a page is on its way (RCU-16, #7820): a title bar and a
 * few cards, the outline most pages share. A page with a better outline adds its own `loading.tsx`.
 *
 * @returns The placeholder page.
 */
export function PageLoading() {
  return (
    <Page data-testid="page-loading">
      <PageBody>
        <LoadingState
          message="Loading this page…"
          skeleton={
            <div className="flex flex-col gap-6">
              <Skeleton className="h-7 w-1/3" />
              <SkeletonCardGrid count={6} />
            </div>
          }
        />
      </PageBody>
    </Page>
  );
}
