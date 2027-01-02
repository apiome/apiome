'use client';

/**
 * Reports how the page felt, for the share of page views the server chose (OPS-1.15, #8188).
 *
 * Draws nothing. What is measured and sent: `lib/browserTimings/measure.ts`, which is loaded only for a page view
 * that reports.
 */

import { useEffect } from 'react';
import { apiPath, basePath } from '../../../lib/basePath';
import { BROWSER_TIMINGS_PATH, sampleRateOf } from '../../../lib/browserTimings/report';

/** Whether this document has been decided on: once, however often the component mounts. */
let decided = false;

export function BrowserTimings(): null {
  useEffect(() => {
    if (decided) return;
    decided = true;
    if (Math.random() >= sampleRateOf(performance)) return;
    const pathname = window.location.pathname.slice(basePath().length);
    Promise.all([import('../../../lib/browserTimings/measure'), import('../../../lib/browserTimings/routes')])
      .then(([{ reportPageView }, { BROWSE_PAGES }]) =>
        reportPageView({ pathname, routes: BROWSE_PAGES, url: apiPath(BROWSER_TIMINGS_PATH) })
      )
      .catch(() => {}); // The script did not load: this page view is not reported.
  }, []);
  return null;
}
