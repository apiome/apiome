'use client';

/**
 * Reports how the page felt, for the share of page views the server chose (OPS-1.15, #8188).
 *
 * Draws nothing. What is measured and sent: `lib/browser-timings/measure.ts`, which is loaded only for a page
 * view that reports.
 */

import { useEffect } from 'react';
import { BROWSER_TIMINGS_PATH, sampleRateOf } from '@lib/browser-timings/report';

/** Whether this document has been decided on: once, however often the component mounts. */
let decided = false;

export default function BrowserTimings(): null {
  useEffect(() => {
    if (decided) return;
    decided = true;
    if (Math.random() >= sampleRateOf(performance)) return;
    const { pathname } = window.location;
    Promise.all([import('@lib/browser-timings/measure'), import('@lib/browser-timings/routes')])
      .then(([{ reportPageView }, { UI_PAGES }]) =>
        reportPageView({ pathname, routes: UI_PAGES, url: BROWSER_TIMINGS_PATH })
      )
      .catch(() => {}); // The script did not load: this page view is not reported.
  }, []);
  return null;
}
