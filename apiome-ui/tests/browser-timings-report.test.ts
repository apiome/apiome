/**
 * @jest-environment node
 */
/**
 * What a browser may report, and how many page views do (OPS-1.15, #8188): `lib/browser-timings/report.ts`,
 * the list of pages beside it, and the header `src/middleware.ts` sends.
 */

import { readdirSync } from 'node:fs';
import { join, relative } from 'node:path';
import { NextRequest } from 'next/server';

import {
  DEFAULT_SAMPLE_RATE,
  MAX_TIMING_MS,
  readReport,
  routeTemplate,
  sampleRate,
  sampleRateOf,
  serverTimingHeader,
} from '../lib/browser-timings/report';
import { UI_PAGES } from '../lib/browser-timings/routes';
import { middleware } from '../src/middleware';

const APP = join(__dirname, '..', 'src', 'app');

/** The route of every `page.tsx` under `directory`, as Next.js writes it. */
function pages(directory: string = APP): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name);
    if (entry.isDirectory()) return pages(path);
    if (entry.name !== 'page.tsx') return [];
    const segments = relative(APP, directory).split('/').filter((segment) => segment && !/^\(.*\)$/.test(segment));
    return [`/${segments.join('/')}`];
  });
}

describe('the sampling rate', () => {
  const rate = (value?: string) => sampleRate({ APIOME_BROWSER_TIMINGS_SAMPLE_RATE: value });

  it('is 1 page view in 10 unless it is set', () => {
    expect(DEFAULT_SAMPLE_RATE).toBe(0.1);
    expect(rate()).toBe(0.1);
    expect(rate(' ')).toBe(0.1);
    expect(rate('0.25')).toBe(0.25);
    expect(rate('1')).toBe(1);
  });

  it.each(['0', '0.0', '10', '-1', 'off', 'NaN'])('measures nobody at %s', (value) => {
    expect(rate(value)).toBe(0);
    expect(serverTimingHeader(rate(value))).toBeNull();
  });

  it('reaches the page in the header the browser shows it', () => {
    expect(serverTimingHeader(0.1)).toBe('apiome-browser-timings;dur=0.1');
    const shown = (serverTiming: unknown) => ({ getEntriesByType: () => [{ serverTiming }] }) as never;
    expect(sampleRateOf(shown([{ name: 'db', duration: 9 }, { name: 'apiome-browser-timings', duration: 0.1 }]))).toBe(0.1);
    expect(sampleRateOf(shown([]))).toBe(0);
    expect(sampleRateOf(shown(undefined))).toBe(0);
    expect(sampleRateOf({ getEntriesByType: () => [] })).toBe(0);
  });
});

describe('the middleware', () => {
  const setting = process.env.APIOME_BROWSER_TIMINGS_SAMPLE_RATE;
  afterEach(() => {
    if (setting === undefined) delete process.env.APIOME_BROWSER_TIMINGS_SAMPLE_RATE;
    else process.env.APIOME_BROWSER_TIMINGS_SAMPLE_RATE = setting;
  });
  const header = async (path: string) =>
    (await middleware(new NextRequest(`http://localhost:3000${path}`))).headers.get('server-timing');

  it('tells a page the rate as it is set now, and no API route', async () => {
    process.env.APIOME_BROWSER_TIMINGS_SAMPLE_RATE = '0.5';
    expect(await header('/login')).toBe('apiome-browser-timings;dur=0.5');
    expect(await header('/api/projects')).toBeNull();
  });

  it('tells a page nothing at 0', async () => {
    process.env.APIOME_BROWSER_TIMINGS_SAMPLE_RATE = '0';
    expect(await header('/login')).toBeNull();
  });
});

describe('the list of pages', () => {
  it('holds every page of the app but the monitor site', () => {
    expect([...UI_PAGES].sort()).toEqual(pages().filter((route) => route !== '/monitor' && !route.startsWith('/monitor/')).sort());
  });

  it('holds only templates REST accepts', () => {
    for (const page of UI_PAGES) expect(page).toMatch(/^\/(?:[A-Za-z0-9_\-[\].]+(?:\/[A-Za-z0-9_\-[\].]+)*)?$/);
  });
});

describe('routeTemplate', () => {
  it.each([
    ['/', '/'],
    ['/login', '/login'],
    ['/login/', '/login'],
    ['/ade/dashboard/projects/4711/consumers', '/ade/dashboard/projects/[projectId]/consumers'],
    // A word before a parameter, and a parameter before the rest of the path.
    ['/ade/dashboard/api-library/imports', '/ade/dashboard/api-library/imports'],
    ['/ade/dashboard/api-library/acme-orders', '/ade/dashboard/api-library/[id]'],
    ['/ade/dashboard/acme-corp/secret', '/ade/dashboard/[...missing]'],
  ])('%s is %s', (path, template) => {
    expect(routeTemplate(path, UI_PAGES)).toBe(template);
  });

  it.each(['/acme-corp', '/login/ada@example.com', '/monitor', '/monitor/adoption', '/ade/reviews'])('%s is no page that reports', (path) => {
    expect(routeTemplate(path, UI_PAGES)).toBeNull();
  });

  it('knows an optional rest of the path', () => {
    expect(routeTemplate('/docs', ['/docs/[[...slug]]'])).toBe('/docs/[[...slug]]');
    expect(routeTemplate('/docs/a/b', ['/docs/[[...slug]]'])).toBe('/docs/[[...slug]]');
    expect(routeTemplate('/docs', ['/docs/[...slug]'])).toBeNull();
  });
});

describe('readReport', () => {
  const good = { route: '/login', page_load_ms: 1450, click_delay_ms: 112 };

  it('takes a template and one or both timings', () => {
    expect(readReport(good, UI_PAGES)).toEqual(good);
    expect(readReport({ route: '/login', page_load_ms: 0 }, UI_PAGES)).toEqual({ route: '/login', page_load_ms: 0 });
    expect(readReport({ route: '/login', click_delay_ms: 8 }, UI_PAGES)).toEqual({ route: '/login', click_delay_ms: 8 });
  });

  it.each([
    ['a user', { ...good, user: 'ada@example.com' }],
    ['a workspace', { ...good, workspace: 'acme-corp' }],
    ['a URL', { ...good, url: 'https://app.example.com/ade?token=x' }],
    ['an app of its choice', { ...good, app: 'browse' }],
    ['a path that is no template', { ...good, route: '/ade/dashboard/projects/4711/consumers' }],
    ['no route', { page_load_ms: 1450 }],
    ['no timing', { route: '/login' }],
    ['text for a timing', { ...good, page_load_ms: 'ada' }],
    ['null for a timing', { ...good, click_delay_ms: null }],
    ['a timing below 0', { ...good, page_load_ms: -1 }],
    ['a timing past the longest', { ...good, page_load_ms: MAX_TIMING_MS + 1 }],
    ['a list', [good]],
    ['nothing', null],
  ])('refuses %s', (_, body) => {
    expect(readReport(body, UI_PAGES)).toBeNull();
  });
});
