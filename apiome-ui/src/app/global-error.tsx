'use client';

import * as React from 'react';
import type { ErrorInfo } from 'next/error';

import './globals.css';
import { FullPageError } from '@/app/components/errors/ScreenError';
import { interSans, jetbrainsMono, manropeDisplay } from './fonts';
import { applyPreferences, readPreferences, readStoredThemeChoice } from './config/preferences';
import { SYSTEM_THEME_ID, appearanceOf, resolveTheme } from './config/themes';

/**
 * Put the reader's theme and text size back on `<html>`. This page replaces the element the root
 * layout set them on, along with the providers that would set them again.
 */
function restoreAppearance(): void {
  const root = document.documentElement;
  const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
  const theme = resolveTheme(readStoredThemeChoice() ?? SYSTEM_THEME_ID, prefersDark);
  applyPreferences(root, readPreferences());
  root.setAttribute('data-theme', theme.id);
  root.style.colorScheme = appearanceOf(theme);
}

/**
 * The last resort: the root layout itself failed (RCU-16, #7820). Next draws this instead of the
 * layout, so it brings its own document and uses none of the app's providers.
 *
 * @param props What Next passes: the error, and `retry`.
 * @returns A whole document.
 */
export default function GlobalError({ error, retry }: ErrorInfo) {
  React.useLayoutEffect(restoreAppearance, []);
  return (
    <html
      lang="en"
      className={`${interSans.variable} ${jetbrainsMono.variable} ${manropeDisplay.variable}`}
      suppressHydrationWarning
    >
      <body className="antialiased">
        <title>Apiome</title>
        <FullPageError error={error} retry={retry} boundary="global" />
      </body>
    </html>
  );
}
