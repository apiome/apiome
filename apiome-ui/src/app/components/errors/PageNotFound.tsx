import * as React from 'react';
import { SearchX } from 'lucide-react';

import { AuthShell } from '@/app/components/auth/AuthShell';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { Button } from '@/app/components/ui/Button';
import { EmptyState } from '@/app/components/ui/EmptyState';

/** Props for {@link PageNotFound}. */
export interface PageNotFoundProps {
  /** Where the way out leads. */
  homeHref: string;
  /** The way out's label. */
  homeLabel: string;
  /** True inside a layout that draws the navigation; false for a page on its own. */
  inShell?: boolean;
}

/**
 * The answer to an address with no page behind it (RCU-16, #7820).
 *
 * @param props See {@link PageNotFoundProps}.
 * @returns The page, beside the navigation or on the sign-in pages' frame.
 */
export function PageNotFound({ homeHref, homeLabel, inShell = false }: PageNotFoundProps) {
  const state = (
    <EmptyState
      icon={<SearchX />}
      tone="neutral"
      titleAs="h2"
      title="Page not found"
      description="Check the address, or start again from home."
      data-testid="page-not-found"
      action={
        <Button variant="primary" asChild>
          <a href={homeHref}>{homeLabel}</a>
        </Button>
      }
    />
  );
  if (!inShell) return <AuthShell>{state}</AuthShell>;
  return (
    <Page>
      <PageBody>{state}</PageBody>
    </Page>
  );
}
