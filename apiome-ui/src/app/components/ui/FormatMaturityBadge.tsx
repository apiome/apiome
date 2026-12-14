'use client';

/**
 * Format maturity in the UI (FMT-2, #8018): the **Beta** badge, the result notice and the
 * **Stable formats only** filter, shared by every screen that chooses or shows a format.
 *
 * - {@link FormatMaturityBadge} — a small "Beta" badge for a beta format; nothing for a stable or
 *   unknown one. `FormatPill` draws it, so every catalog row, detail header and picker that shows a
 *   format pill gets it with no further change.
 * - {@link BetaFormatNotice} — the one-line notice on the result of a beta import, export or
 *   conversion, linking to the Format maturity docs. Nothing when no format involved is beta.
 * - {@link StableFormatsOnlyToggle} — the optional picker filter.
 *
 * Colours come from theme tokens (`.fmt-maturity-*` in `globals.css` and the shared Alert tone), so
 * light and dark themes are handled there. The badge is a `<span>`, not the `<div>` Badge, because it
 * sits beside a format pill inside text, table cells and buttons.
 */

import * as React from 'react';

import { Alert } from './Alert';
import { useFormatMaturityIndex } from './formatMaturityStore';
import {
  BETA_BADGE_LABEL,
  BETA_BADGE_TITLE,
  BETA_RESULT_NOTICE,
  FORMAT_MATURITY_DOCS_HREF,
  FORMAT_MATURITY_LINK_LABEL,
  STABLE_ONLY_FILTER_LABEL,
  isBetaFormat,
  type FormatMaturity,
} from '@/app/utils/format-maturity';
import { cn } from '@lib/utils';

/**
 * Whether a format is beta, according to the loaded maturity index.
 *
 * @param format Any format token (catalog `sourceFormat`, import key, export target key).
 * @returns `true` only when the server declares the format beta.
 */
export function useIsBetaFormat(format: string | null | undefined): boolean {
  const index = useFormatMaturityIndex();
  return isBetaFormat(index, format);
}

export interface FormatMaturityBadgeProps {
  /** The format to label. */
  format: string | null | undefined;
  /**
   * The format's maturity, when the caller already knows it (the design-system gallery). Omitted:
   * read from the loaded maturity index.
   */
  maturity?: FormatMaturity | null;
  /** Extra classes for placement. */
  className?: string;
}

/**
 * The **Beta** badge, or nothing for a stable, unknown or absent format.
 *
 * @param props See {@link FormatMaturityBadgeProps}.
 * @returns The badge, or `null`.
 */
export function FormatMaturityBadge({ format, maturity, className }: FormatMaturityBadgeProps) {
  const fromIndex = useIsBetaFormat(format);
  const beta = maturity === undefined ? fromIndex : maturity === 'beta';
  if (!beta) return null;
  return (
    <span
      className={cn('fmt-maturity-badge', className)}
      title={BETA_BADGE_TITLE}
      data-maturity="beta"
      data-testid="format-maturity-badge"
    >
      {BETA_BADGE_LABEL}
    </span>
  );
}

export interface BetaFormatNoticeProps {
  /**
   * The formats the result involved — the imported format, the export target, or a conversion's
   * source. The notice shows when any of them is beta.
   */
  formats: ReadonlyArray<string | null | undefined>;
  /**
   * Whether the result involved a beta format, when the caller already knows (the design-system
   * gallery). Omitted: decided from `formats` and the loaded maturity index.
   */
  beta?: boolean;
  /** Extra classes for placement. */
  className?: string;
}

/**
 * The one-line result notice for a beta format, or nothing when every format involved is stable
 * or unknown.
 *
 * @param props See {@link BetaFormatNoticeProps}.
 * @returns The notice, or `null`.
 */
export function BetaFormatNotice({ formats, beta: betaOverride, className }: BetaFormatNoticeProps) {
  const index = useFormatMaturityIndex();
  const beta = betaOverride ?? formats.some((format) => isBetaFormat(index, format));
  if (!beta) return null;
  return (
    <Alert
      variant="info"
      role="note"
      className={cn('fmt-maturity-notice', className)}
      data-testid="beta-format-notice"
    >
      <span>
        {BETA_RESULT_NOTICE}{' '}
        <a
          href={FORMAT_MATURITY_DOCS_HREF}
          target="_blank"
          rel="noopener noreferrer"
          className="fmt-maturity-notice__link"
        >
          {FORMAT_MATURITY_LINK_LABEL}
        </a>
      </span>
    </Alert>
  );
}

export interface StableFormatsOnlyToggleProps {
  /** Whether the filter is on. */
  checked: boolean;
  /** Called with the new value. */
  onCheckedChange: (checked: boolean) => void;
  /** Extra classes for placement. */
  className?: string;
}

/**
 * The **Stable formats only** checkbox a format picker offers above its options.
 *
 * @param props See {@link StableFormatsOnlyToggleProps}.
 * @returns The labelled checkbox.
 */
export function StableFormatsOnlyToggle({ checked, onCheckedChange, className }: StableFormatsOnlyToggleProps) {
  return (
    <label className={cn('fmt-maturity-filter', className)} data-testid="stable-formats-only">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onCheckedChange(event.target.checked)}
      />
      <span>{STABLE_ONLY_FILTER_LABEL}</span>
    </label>
  );
}
