import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { formatCount, formatDate } from '../format';

const ORIGINAL_TZ = process.env.TZ;

afterEach(() => {
  if (ORIGINAL_TZ === undefined) delete process.env.TZ;
  else process.env.TZ = ORIGINAL_TZ;
});

describe('formatDate', () => {
  it('prints a short en-US date', () => {
    expect(formatDate('2026-12-05T12:00:00Z')).toBe('Dec 5, 2026');
    expect(formatDate(new Date('2026-01-31T00:00:00Z'))).toBe('Jan 31, 2026');
    expect(formatDate(Date.parse('2026-07-04T08:00:00Z'))).toBe('Jul 4, 2026');
  });

  it('uses the UTC day, whatever the process timezone', () => {
    const lateEvening = '2026-12-05T23:30:00Z';
    process.env.TZ = 'Pacific/Auckland';
    expect(formatDate(lateEvening)).toBe('Dec 5, 2026');
    process.env.TZ = 'America/Los_Angeles';
    expect(formatDate('2026-12-06T00:30:00Z')).toBe('Dec 6, 2026');
  });

  it('returns undefined for a missing or invalid value', () => {
    expect(formatDate(undefined)).toBeUndefined();
    expect(formatDate(null)).toBeUndefined();
    expect(formatDate('')).toBeUndefined();
    expect(formatDate('not a date')).toBeUndefined();
  });
});

describe('formatCount', () => {
  it('groups with commas', () => {
    expect(formatCount(0)).toBe('0');
    expect(formatCount(1234)).toBe('1,234');
    expect(formatCount(1234567)).toBe('1,234,567');
  });
});

/**
 * Every `.ts` / `.tsx` file under a directory, skipping tests.
 *
 * @param dir - The directory to walk.
 * @returns Absolute paths.
 */
function sourceFiles(dir: string): string[] {
  const out: string[] = [];
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) {
      if (name !== '__tests__' && name !== 'node_modules') out.push(...sourceFiles(path));
    } else if (/\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name)) {
      out.push(path);
    }
  }
  return out;
}

describe('hydration guard (#7593)', () => {
  const srcDir = join(__dirname, '..', '..', 'src');

  /**
   * Files allowed to format in the visitor's own locale, because they only do so for data fetched
   * after mount (never in the server HTML).
   */
  const CLIENT_ONLY_FORMATTING = new Set([
    'app/tenant/[tenantSlug]/[projectSlug]/[versionSlug]/FeedbackPanel.tsx',
  ]);

  it('no component formats a date or number in the runtime locale; use lib/format', () => {
    const offenders: string[] = [];
    for (const file of sourceFiles(srcDir)) {
      const rel = relative(srcDir, file).split('\\').join('/');
      if (CLIENT_ONLY_FORMATTING.has(rel)) continue;
      const lines = readFileSync(file, 'utf8').split('\n');
      lines.forEach((line, i) => {
        if (/\.toLocale(Date|Time)?String\(/.test(line)) offenders.push(`${rel}:${i + 1}`);
      });
    }
    expect(offenders).toEqual([]);
  });

  it('no client component reads the clock or the window during render', () => {
    const offenders: string[] = [];
    for (const file of sourceFiles(srcDir)) {
      const text = readFileSync(file, 'utf8');
      if (!/^\s*['"]use client['"]/.test(text)) continue;
      const rel = relative(srcDir, file).split('\\').join('/');
      text.split('\n').forEach((line, i) => {
        // `useNow()` (components/NowProvider) gives a clock both renders agree on; `useStoredPref`
        // and `useSyncExternalStore` give browser-only values after hydration.
        if (/Date\.now\(\)/.test(line) && !rel.endsWith('components/NowProvider.tsx')) {
          offenders.push(`${rel}:${i + 1} Date.now()`);
        }
        if (/useState(<[^>]*>)?\(\s*read[A-Z]/.test(line)) offenders.push(`${rel}:${i + 1} useState(read…)`);
      });
    }
    expect(offenders).toEqual([]);
  });
});
