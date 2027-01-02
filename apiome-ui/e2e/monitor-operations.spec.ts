import { expect, test, type Locator, type Page } from '@playwright/test';

import {
  ANSWERS_END,
  ANSWER_TIMES,
  askedPanels,
  monitorAnswers,
  stopPostgres,
} from '../tests/helpers/monitor-answers';

/**
 * The Operations page, driven in a browser (OPS-1.11, #8182).
 *
 * `tests/monitor-operations.test.tsx` pins the page through jsdom, which has no layout. What only a
 * browser can answer: that a real mouse and keyboard move the **cursor** and **zoom**, that
 * **compare**, the **legend** and the **Data** table do what they say on the drawn charts, and that
 * each **failure state** is on screen.
 *
 * The sign-in is the real one (`MONITOR_PASSWORD`, which `playwright.signed-out.config.ts` sets).
 * `GET /api/monitor/batch` is answered here from the jest suite's answers, so the spec needs no REST
 * API, no metrics database and no PostgreSQL, and the browser's clock is put at the end of the hour
 * they cover. Against a running stack, set `E2E_MONITOR_PASSWORD` to its monitor password.
 */

const PASSWORD = process.env.E2E_MONITOR_PASSWORD || 'apiome-monitor-dev';

type Answers = ReturnType<typeof monitorAnswers>;

/** What the stand-in batch route answers with; a test changes it to change the world. */
interface World {
  answers: Answers;
  /** Answer every request with this status instead. */
  fail: { status: number; body: unknown } | null;
  /** The query of every request made. */
  requests: URLSearchParams[];
}

/** Sign in, answer the batch route from a world of the test's own, and open the page. */
async function open(page: Page, change: (world: World) => void = () => {}, search = '?range=1h'): Promise<World> {
  const world: World = { answers: monitorAnswers(), fail: null, requests: [] };
  change(world);
  await page.route('**/api/monitor/batch?**', async (route) => {
    const url = new URL(route.request().url());
    world.requests.push(url.searchParams);
    if (world.fail) return route.fulfill({ status: world.fail.status, json: world.fail.body });
    const panels = askedPanels(url.toString()).map(
      (name) => world.answers[name] ?? { panel: name, kind: 'unknown', status: 'unavailable', detail: 'Not answered.' },
    );
    return route.fulfill({ json: { panels } });
  });
  await page.clock.setFixedTime(ANSWERS_END);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`/monitor${search}`);
  await page.getByLabel('Monitor password').fill(PASSWORD);
  await page.getByLabel('Monitor password').press('Enter');
  await expect(page.getByTestId('monitor-site')).toBeVisible({ timeout: 30_000 });
  return world;
}

const panel = (page: Page, name: string) => page.getByTestId(`monitor-panel-${name}`);

/** Bring a panel's place into view: a panel is drawn only once it has been there. */
async function show(page: Page, name: string): Promise<void> {
  await page.locator(`[data-panel="${name}"]`).scrollIntoViewIfNeeded();
}

/** A panel's drawing, brought into view. */
async function plot(page: Page, name: string): Promise<Locator> {
  await show(page, name);
  const svg = panel(page, name).locator('svg.ops-plot__svg');
  await expect(svg).toBeVisible();
  return svg;
}

/** The middle of a drawing, at a share of its width. */
async function at(svg: Locator, share: number): Promise<[number, number]> {
  const box = (await svg.boundingBox())!;
  return [box.x + box.width * share, box.y + box.height * 0.5];
}

test.use({ timezoneId: 'UTC', locale: 'en-GB' });

test.describe('the Operations page', () => {
  test('pointing at one chart marks the same moment on the others', async ({ page }) => {
    await open(page);
    const errors = await plot(page, 'error_rate');
    await page.mouse.move(...(await at(errors, 0.5)));
    await expect(panel(page, 'error_rate').getByTestId('ops-cursor')).toHaveCount(1);
    await expect(panel(page, 'latency_percentiles').getByTestId('ops-cursor')).toHaveCount(1);
    await expect(page.getByTestId('ops-readout')).toHaveCount(1);
  });

  test('the keyboard moves the moment, zooms and resets', async ({ page }) => {
    await open(page);
    const errors = await plot(page, 'error_rate');
    await errors.focus();
    await page.keyboard.press('ArrowLeft');
    await expect(page.getByTestId('ops-readout')).toHaveCount(1);
    await page.keyboard.press('+');
    await expect(page.getByRole('button', { name: 'Reset zoom' })).toBeVisible();
    await page.keyboard.press('0');
    await expect(page.getByRole('button', { name: 'Reset zoom' })).toHaveCount(0);
  });

  test('dragging zooms every chart, into the address and the request, and Reset zoom goes back', async ({ page }) => {
    const world = await open(page);
    const errors = await plot(page, 'error_rate');
    await page.mouse.move(...(await at(errors, 0.3)));
    await page.mouse.down();
    await page.mouse.move(...(await at(errors, 0.7)), { steps: 5 });
    await page.mouse.up();
    await expect(page.getByTestId('monitor-live')).toHaveText('Zoomed: not refreshing');
    await expect(page).toHaveURL(/[?&]from=.+&to=/);
    await expect.poll(() => world.requests.some((query) => query.has('start') && query.has('end'))).toBe(true);
    await page.getByRole('button', { name: 'Reset zoom' }).click();
    await expect(page).not.toHaveURL(/[?&]from=/);
    await expect(page.getByTestId('monitor-live')).toContainText('Live');
  });

  test('compare draws the period before, dashed, and says so in the address', async ({ page }) => {
    const world = await open(page);
    await plot(page, 'error_rate');
    const before = panel(page, 'error_rate').locator('.ops-line--previous');
    await expect(before).toHaveCount(0);
    const compare = page.getByRole('button', { name: 'Compare with previous period' });
    await compare.click();
    await expect(compare).toHaveAttribute('aria-pressed', 'true');
    await expect(before.first()).toBeAttached();
    await expect(page).toHaveURL(/compare=1/);
    await expect.poll(() => world.requests.some((query) => query.get('compare') === 'true')).toBe(true);
  });

  test('the legend hides a series and shows it again', async ({ page }) => {
    await open(page);
    await plot(page, 'latency_percentiles');
    const lines = panel(page, 'latency_percentiles').locator('.ops-line');
    const all = await lines.count();
    const p50 = panel(page, 'latency_percentiles').getByRole('button', { name: 'p50' });
    await p50.click();
    await expect(p50).toHaveAttribute('aria-pressed', 'false');
    await expect(lines).toHaveCount(all - 1);
    await p50.click();
    await expect(lines).toHaveCount(all);
  });

  test('Data shows a chart’s numbers as a table, a row for each reading', async ({ page }) => {
    await open(page);
    await plot(page, 'error_rate');
    await panel(page, 'error_rate').getByRole('button', { name: 'Data for Error rate (5xx)' }).click();
    const table = page.getByRole('dialog').getByRole('table');
    await expect(table.getByRole('columnheader').first()).toHaveText('Time');
    await expect(table.locator('tbody tr')).toHaveCount(ANSWER_TIMES.length);
  });
});

/** Every panel but the ones PostgreSQL answers says that the metrics database did not. */
function metricsDatabaseStopped(world: World): void {
  for (const [name, answer] of Object.entries(world.answers)) {
    if (answer.kind === 'events') continue;
    world.answers[name] = { panel: name, kind: answer.kind, status: 'unavailable', detail: 'The metrics database did not answer.' };
  }
}

test.describe('the Operations page when something is wrong', () => {
  test('the metrics database is down: said once for the page, and in each panel', async ({ page }) => {
    await open(page, metricsDatabaseStopped);
    await expect(page.getByTestId('monitor-database-down')).toContainText('Nothing can be drawn until it does.');
    await expect(panel(page, 'latency_percentiles')).toHaveAttribute('data-state', 'unavailable');
  });

  test('the monitor API does not answer: what was drawn stays, with the time it was read', async ({ page }) => {
    const world = await open(page);
    await plot(page, 'error_rate');
    world.fail = { status: 502, body: { error: 'rest_unreachable', message: 'apiome-rest did not answer.' } };
    await page.getByRole('button', { name: '6h', exact: true }).click();
    await expect(page.getByTestId('monitor-unreachable')).toContainText('What is drawn was read at');
    await expect(panel(page, 'error_rate').locator('.ops-line').first()).toBeAttached();
  });

  test('PostgreSQL is unreachable: a bar says since when, and its charts stop there', async ({ page }) => {
    await open(page, (world) => stopPostgres(world.answers, ANSWER_TIMES[48]), '');
    await expect(page.getByTestId('monitor-postgres-down')).toContainText('Database unreachable since 11:48');
    await expect(page.getByRole('button', { name: '1h', exact: true })).toHaveAttribute('aria-pressed', 'true');
    await plot(page, 'connections_by_service');
    await expect(panel(page, 'connections_by_service').getByTestId('ops-stopped')).toBeVisible();
    const record = page.getByTestId('monitor-record');
    await record.scrollIntoViewIfNeeded();
    await expect(record).toContainText('Unavailable');
  });

  test('a service is not being collected: it is named', async ({ page }) => {
    await open(page, (world) => {
      const mock = world.answers.collectors.series!.find((each) => each.name === 'Mock')!;
      mock.values = mock.values.map((value, i) => (i > 50 ? 0 : value));
    });
    await expect(page.getByTestId('monitor-not-collected')).toContainText('Mock is not being collected');
  });

  test('PostgreSQL cannot give the deploys and changes: the charts are drawn without them', async ({ page }) => {
    await open(page, (world) => {
      world.answers.timeline = { panel: 'timeline', kind: 'events', status: 'unavailable', detail: 'PostgreSQL did not answer.' };
    });
    await expect(page.getByTestId('monitor-timeline-unavailable')).toContainText('Deploys and changes are not marked');
    await plot(page, 'error_rate');
  });

  test('a panel with no readings says so, and the others are drawn', async ({ page }) => {
    await open(page, (world) => {
      world.answers.error_rate = { ...world.answers.error_rate, status: 'no_data', series: [] };
    });
    await show(page, 'error_rate');
    await expect(panel(page, 'error_rate').getByRole('status')).toContainText('No readings in this range yet.');
    await plot(page, 'latency_percentiles');
    await expect(page.getByTestId('monitor-database-down')).toHaveCount(0);
  });

  test('the session has ended: the password screen opens again', async ({ page, context }) => {
    const world = await open(page);
    await plot(page, 'error_rate');
    await context.clearCookies();
    world.fail = { status: 401, body: { error: 'Monitor site sign-in required.' } };
    // A tab that comes back asks at once. Not a click: any request already due would take the page away first.
    await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')));
    await expect(page.getByLabel('Monitor password')).toBeVisible();
  });
});
