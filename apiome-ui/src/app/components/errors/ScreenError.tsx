'use client';

import * as React from 'react';
import type { ErrorInfo } from 'next/error';

import { AuthShell } from '@/app/components/auth/AuthShell';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import { Button } from '@/app/components/ui/Button';
import { ErrorState, type ErrorStateProps } from '@/app/components/ui/ErrorState';
import { useErrorId } from './useErrorId';

/**
 * What a failed screen says (RCU-16, #7820). The parts Next's `error.tsx` files are made of:
 *
 * - {@link CaughtErrorState} — the message, the retry button and the error id;
 * - {@link ShellPageError} — that, as a page beside the rail or the admin sidebar;
 * - {@link FullPageError} — that, alone on the page, where there is no navigation to keep.
 *
 * The error's own message is never shown: it is written for a developer, and it is in the log.
 */

/** Props for {@link CaughtErrorState}. */
export interface CaughtErrorStateProps extends Omit<ErrorStateProps, 'onRetry'> {
  /** What was thrown. */
  error: unknown;
  /** Which boundary caught it, for the log. */
  boundary: string;
  /** Draw the failed part again. */
  onRetry: () => void;
}

/**
 * An `ErrorState` for a caught error, with the id that finds it in the server's log.
 *
 * @param props See {@link CaughtErrorStateProps}; the rest goes to `ErrorState`.
 * @returns The state.
 */
export function CaughtErrorState({ error, boundary, description, ...rest }: CaughtErrorStateProps) {
  const errorId = useErrorId(error, boundary);
  return (
    <ErrorState
      description={
        <>
          {description}
          {errorId ? (
            <span className="hive-meta">
              Error id: <code data-testid="error-id">{errorId}</code>
            </span>
          ) : null}
        </>
      }
      {...rest}
    />
  );
}

/** Props for {@link ShellPageError}: what Next gives an `error.tsx`, and where it is mounted. */
export interface ShellPageErrorProps extends Pick<ErrorInfo, 'error' | 'retry'> {
  /** Which boundary caught it, for the log. */
  boundary: string;
}

/**
 * A failed page inside a layout that draws the navigation, which stays usable beside it.
 *
 * @param props See {@link ShellPageErrorProps}.
 * @returns The page.
 */
export function ShellPageError({ error, retry, boundary }: ShellPageErrorProps) {
  return (
    <Page data-testid="page-error">
      <PageBody>
        <CaughtErrorState
          error={error}
          boundary={boundary}
          onRetry={retry}
          titleAs="h2"
          title="This page failed to load"
          description="Try again, or open another page from the menu."
        />
      </PageBody>
    </Page>
  );
}

/** Props for {@link FullPageError}. */
export interface FullPageErrorProps extends ShellPageErrorProps {
  /** Where the way out leads. A plain link: it reloads the app, whatever state it is in. */
  homeHref?: string;
}

/**
 * A failed page with no navigation around it, on the frame the sign-in pages use.
 *
 * @param props See {@link FullPageErrorProps}.
 * @returns The page.
 */
export function FullPageError({ error, retry, boundary, homeHref = '/ade' }: FullPageErrorProps) {
  return (
    <AuthShell>
      <CaughtErrorState
        error={error}
        boundary={boundary}
        onRetry={retry}
        titleAs="h2"
        title="This page failed to load"
        description="Try again, or go back to the start."
        action={
          <Button variant="ghost" size="sm" asChild>
            <a href={homeHref}>Go to Apiome home</a>
          </Button>
        }
      />
    </AuthShell>
  );
}
