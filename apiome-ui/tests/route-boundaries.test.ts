/**
 * @jest-environment node
 *
 * Every screen has an error, loading and not-found page — RCU-16 (#7820).
 *
 * Next finds these by file name, so a missing or renamed one fails nowhere: the framework's own
 * page silently takes over, without the product's navigation. This suite holds the files in place.
 * What they draw is `tests/error-boundaries.test.tsx`.
 */

import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';

const APP = join(__dirname, '..', 'src', 'app');

/** Every file named `name` under `directory`, relative to `src/app`. */
function filesNamed(name: string, directory: string = APP): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return filesNamed(name, path);
    return entry.name === name ? [relative(APP, path)] : [];
  });
}

/** The segments whose layout draws the navigation (the rail, or the admin sidebar). */
const SHELL_SEGMENTS = filesNamed('layout.tsx')
  .filter((file) => /<(AdeAppShell|AdminSidebar)\b/.test(readFileSync(join(APP, file), 'utf8')))
  .map((file) => dirname(file));

describe('route boundaries', () => {
  it.each(['global-error.tsx', 'error.tsx', 'not-found.tsx'])('the app root has %s', (file) => {
    expect(existsSync(join(APP, file))).toBe(true);
  });

  it('finds the segments that draw the navigation', () => {
    expect(SHELL_SEGMENTS).toEqual(
      expect.arrayContaining(['ade/dashboard', 'admin/dashboard', 'ade/reviews', 'ade/merge-requests']),
    );
  });

  // The boundary has to sit beside the layout: one further up replaces the navigation too.
  it.each(SHELL_SEGMENTS)('%s keeps its navigation while a page fails or loads', (segment) => {
    expect(existsSync(join(APP, segment, 'error.tsx'))).toBe(true);
    expect(existsSync(join(APP, segment, 'loading.tsx'))).toBe(true);
  });

  // Next sends an unmatched URL to the root not-found page, which has no rail. The catch-all route
  // brings it under the segment's own layout.
  it.each(['ade/dashboard', 'admin/dashboard'])('%s answers an unknown URL inside its navigation', (segment) => {
    expect(existsSync(join(APP, segment, 'not-found.tsx'))).toBe(true);
    const catchAll = join(APP, segment, '[...missing]', 'page.tsx');
    expect(existsSync(catchAll)).toBe(true);
    expect(readFileSync(catchAll, 'utf8')).toContain('notFound()');
  });

  it('error pages are client components, as Next requires', () => {
    const pages = [...filesNamed('error.tsx'), ...filesNamed('global-error.tsx')];
    expect(pages.length).toBeGreaterThan(0);
    for (const page of pages) {
      expect(readFileSync(join(APP, page), 'utf8')).toMatch(/^'use client';/);
    }
  });
});
