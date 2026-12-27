/**
 * Embeddable status-badge helpers — MCAT-19.3 (#4652).
 *
 * Framework-free logic behind the "Status badge" snippet the public MCP endpoint page offers: the
 * badge image URL against the anonymous `/mcp/badge/{tenant}/{slug}.svg` REST surface, the link
 * target (the endpoint's own public detail page), and the ready-to-copy Markdown / HTML / URL
 * snippets an author drops into a README. Kept free of React/DOM so it is unit-testable under the
 * browse Vitest setup (which only runs `lib/**` tests).
 *
 * The badge endpoint lives at the REST origin *root* (`/mcp/badge/...`), not under `/v1`, so
 * {@link badgeOrigin} strips the trailing `/v1` from `NEXT_PUBLIC_REST_API_BASE_URL` before
 * composing the URL.
 */

import { basePath, withBasePath } from '../basePath';
import { escapeXml } from '../escapeXml';

/** The metrics the badge endpoint can render, in display order. `grade` is the default. */
export const BADGE_METRICS = ['grade', 'health', 'version'] as const;
export type BadgeMetric = (typeof BADGE_METRICS)[number];

/** The label-variant themes the badge endpoint accepts. `light` is the default. */
export const BADGE_THEMES = ['light', 'dark'] as const;
export type BadgeTheme = (typeof BADGE_THEMES)[number];

/** Human labels for the metric selector. */
export const BADGE_METRIC_LABELS: Record<BadgeMetric, string> = {
  grade: 'Grade',
  health: 'Health',
  version: 'Version',
};

/**
 * Reduce the REST API base URL to the origin the badge endpoint is served from.
 *
 * `NEXT_PUBLIC_REST_API_BASE_URL` ends in `/v1` (the versioned API root the rest of the app uses),
 * but the public badge route is mounted at the origin root, so the trailing `/v1` is stripped.
 * Any trailing slashes are trimmed so the composed URL never doubles a separator.
 *
 * @param restApiBaseUrl - The browser-reachable REST base URL, ending in `/v1`.
 * @returns The origin the badge path is appended to (no trailing slash).
 */
export function badgeOrigin(restApiBaseUrl: string): string {
  return restApiBaseUrl.replace(/\/+$/, '').replace(/\/v1$/, '');
}

/**
 * Build the badge image URL for an endpoint, metric, and theme.
 *
 * @param restApiBaseUrl - The browser-reachable REST base URL, ending in `/v1`.
 * @param tenantSlug - The owning tenant's slug.
 * @param endpointSlug - The endpoint's catalog slug.
 * @param metric - Which signal to render (default `grade`).
 * @param theme - The label variant (default `light`).
 * @returns The absolute `.svg` badge URL, with the metric/theme query only when non-default.
 */
export function badgeImageUrl(
  restApiBaseUrl: string,
  tenantSlug: string,
  endpointSlug: string,
  metric: BadgeMetric = 'grade',
  theme: BadgeTheme = 'light'
): string {
  const base = `${badgeOrigin(restApiBaseUrl)}/mcp/badge/${encodeURIComponent(
    tenantSlug
  )}/${encodeURIComponent(endpointSlug)}.svg`;
  const query: string[] = [];
  // Keep the URL clean: only emit params that differ from the endpoint's own defaults.
  if (metric !== 'grade') query.push(`metric=${metric}`);
  if (theme !== 'light') query.push(`theme=${theme}`);
  return query.length ? `${base}?${query.join('&')}` : base;
}

/**
 * Build the badge's link target — the endpoint's public detail page.
 *
 * RCB-13 (#7592): the page lives under the Browse base path (`NEXT_PUBLIC_BASE_PATH`), so the link
 * carries it; without it a README badge hosted under `/browse` links to a 404.
 *
 * @param appOrigin - The browse app's own origin (e.g. `https://catalog.example.com`).
 * @param tenantSlug - The owning tenant's slug.
 * @param endpointSlug - The endpoint's catalog slug.
 * @param base - The Browse base path; defaults to the configured one (`''` at the root).
 * @returns The absolute URL of the endpoint's detail page.
 */
export function badgeLinkUrl(
  appOrigin: string,
  tenantSlug: string,
  endpointSlug: string,
  base: string = basePath()
): string {
  return `${appOrigin.replace(/\/+$/, '')}${withBasePath(
    `/mcp/${encodeURIComponent(tenantSlug)}/${encodeURIComponent(endpointSlug)}`,
    base
  )}`;
}

/** The alt / title text for a badge of a given metric and endpoint name. */
export function badgeAltText(endpointName: string, metric: BadgeMetric): string {
  return `${endpointName} MCP ${metric}`;
}

/** The three copyable snippet formats. */
export type BadgeSnippetFormat = 'markdown' | 'html' | 'url';

/**
 * Escape text for a Markdown image's alt: the brackets that would end it, the backslash, and the
 * characters that open a code span or an HTML tag.
 */
function escapeMarkdownText(raw: string): string {
  return raw.replace(/[\\[\]`<]/g, '\\$&');
}

/** Percent-encode the parentheses `encodeURIComponent` keeps, which would end a Markdown URL. */
function escapeMarkdownUrl(url: string): string {
  return url.replace(/\(/g, '%28').replace(/\)/g, '%29');
}

/**
 * Compose a copyable badge snippet in one of the supported formats.
 *
 * `markdown` and `html` wrap the badge image in a link to the endpoint's detail page (so a reader
 * clicks through to the catalog); `url` is the bare image URL for consumers that only want the SVG.
 *
 * RCB-11 (#7590): the alt text carries the publisher's endpoint name into somebody else's README or
 * page, so it and the URLs are escaped for the format, and line breaks become spaces.
 *
 * @param format - `markdown`, `html`, or `url`.
 * @param imageUrl - The badge image URL (from {@link badgeImageUrl}).
 * @param linkUrl - The endpoint detail-page URL (from {@link badgeLinkUrl}).
 * @param alt - Alt text describing the badge, unescaped.
 * @returns The snippet text to place on the clipboard.
 */
export function badgeSnippet(
  format: BadgeSnippetFormat,
  imageUrl: string,
  linkUrl: string,
  alt: string
): string {
  const altLine = alt.replace(/\s+/g, ' ');
  switch (format) {
    case 'markdown':
      return `[![${escapeMarkdownText(altLine)}](${escapeMarkdownUrl(imageUrl)})](${escapeMarkdownUrl(linkUrl)})`;
    case 'html':
      return `<a href="${escapeXml(linkUrl)}"><img src="${escapeXml(imageUrl)}" alt="${escapeXml(altLine)}" /></a>`;
    case 'url':
    default:
      return imageUrl;
  }
}
