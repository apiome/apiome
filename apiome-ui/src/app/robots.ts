import type { MetadataRoute } from 'next';

/**
 * `/robots.txt` (#8244): the application is behind sign-in, so crawlers are asked to stay out of all
 * of it. `lib/security-headers.ts` also sends `X-Robots-Tag` for those that fetch a page anyway.
 *
 * @returns Rules that disallow every path for every crawler.
 */
export default function robots(): MetadataRoute.Robots {
  return { rules: { userAgent: '*', disallow: '/' } };
}
