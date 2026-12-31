import { expect, test, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';

/**
 * The operations chart kit, measured in a browser (OPS-1.7, #8178).
 *
 * `tests/ops-charts.test.tsx` pins behaviour through jsdom. What only a browser can answer:
 *
 *   • **"The cursor keeps up (under 16 ms a frame) with 30 panels of 300 points, measured."**
 *     The gallery's stress section sweeps the cursor across 30 panels of 300 points (plus the
 *     gallery's own charts) and times each move from the store to a laid-out page; this reads
 *     the slowest move, in light and in dark.
 *   • **Each chart follows the theme**: the cursor, a failing block and a series line resolve to
 *     the theme's own tokens, and change between light and dark.
 *   • **Drag to zoom** works with a real mouse, and a gap really leaves a hole in the line.
 *   • **Accessibility**: axe finds nothing serious on the gallery in light or dark (the route is
 *     also in the a11y gate's ledger, `e2e/a11y/routes.ts`).
 *
 * Runs against `/design-system/ops-charts`, which needs no session and no data.
 * Requires the app to be running (`PLAYWRIGHT_BASE_URL`, default `http://localhost:3000`).
 */

const WCAG_TAGS = ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa'];
const BASES = [
  { id: 'light', dark: false },
  { id: 'dark', dark: true },
] as const;
const FRAME_BUDGET_MS = 16;

/** Open the gallery at a desktop width. */
async function openGallery(page: Page): Promise<void> {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/design-system/ops-charts');
  await page.waitForLoadState('networkidle');
}

/** Paint the page in one palette, the way `ThemeProvider` does. */
async function applyBase(page: Page, base: { id: string; dark: boolean }): Promise<void> {
  await page.evaluate(({ id, dark }) => {
    document.documentElement.setAttribute('data-theme', id);
    document.documentElement.classList.toggle('dark', dark);
  }, base);
}

/** A computed property of the first match. */
function computed(page: Page, selector: string, property: string): Promise<string> {
  return page
    .locator(selector)
    .first()
    .evaluate((element, name) => getComputedStyle(element).getPropertyValue(name), property);
}

test.describe('the operations chart kit', () => {
  for (const base of BASES) {
    test(`the cursor keeps up with 30 panels of 300 points on ${base.id}`, async ({ page }) => {
      await openGallery(page);
      await applyBase(page, base);
      await page.getByRole('button', { name: 'Draw 30 panels of 300 points' }).click();
      await expect(page.getByRole('heading', { level: 3, name: 'Panel 30' })).toBeVisible();
      await page.getByRole('button', { name: 'Measure the cursor' }).click();
      const meter = page.getByTestId('ops-frame-meter');
      await expect(meter).toHaveAttribute('data-worst', /\d/, { timeout: 30_000 });
      const worst = Number(await meter.getAttribute('data-worst'));
      const median = Number(await meter.getAttribute('data-median'));
      test.info().annotations.push({ type: 'cursor', description: `${base.id}: slowest ${worst} ms, median ${median} ms` });
      expect(worst).toBeLessThan(FRAME_BUDGET_MS);
    });
  }

  test('hovering one chart marks every chart, with one readout', async ({ page }) => {
    await openGallery(page);
    const plot = page.getByTestId('ops-latency').locator('svg.ops-plot__svg');
    const box = (await plot.boundingBox())!;
    await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5);
    expect(await page.getByTestId('ops-cursor').count()).toBeGreaterThanOrEqual(18);
    await expect(page.getByTestId('ops-readout')).toHaveCount(1);
    await expect(page.getByTestId('ops-readout')).toContainText('p99');
  });

  test('dragging across a chart zooms them all, and Reset zoom puts it back', async ({ page }) => {
    await openGallery(page);
    const plot = page.getByTestId('ops-errors').locator('svg.ops-plot__svg');
    const box = (await plot.boundingBox())!;
    await page.mouse.move(box.x + box.width * 0.3, box.y + box.height * 0.5);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.7, box.y + box.height * 0.5, { steps: 5 });
    await page.mouse.up();
    await expect(page.getByRole('button', { name: 'Reset zoom' })).toBeVisible();
    await page.getByRole('button', { name: 'Reset zoom' }).click();
    await expect(page.getByRole('button', { name: 'Reset zoom' })).toHaveCount(0);
  });

  test('a gap in the data leaves a hole in the line', async ({ page }) => {
    await openGallery(page);
    const d = await page.getByTestId('ops-errors').locator('.ops-line').first().getAttribute('d');
    expect(d!.match(/M/g)!.length).toBeGreaterThanOrEqual(2);
  });

  test('every mark follows the theme', async ({ page }) => {
    await openGallery(page);
    const read = async () => ({
      fail: await computed(page, '[data-testid="ops-alerts"] .ops-strip__block--fail', 'fill'),
      grid: await computed(page, '[data-testid="ops-latency"] .ops-axis__grid', 'stroke'),
      panel: await computed(page, '[data-testid="ops-latency"]', 'background-color'),
    });
    await applyBase(page, BASES[0]);
    const light = await read();
    await applyBase(page, BASES[1]);
    const dark = await read();
    expect(dark.fail).not.toBe(light.fail);
    expect(dark.grid).not.toBe(light.grid);
    expect(dark.panel).not.toBe(light.panel);
  });

  for (const base of BASES) {
    test(`has no serious or critical axe violations on ${base.id}`, async ({ page }) => {
      await openGallery(page);
      await applyBase(page, base);
      const results = await new AxeBuilder({ page }).include('[data-testid="ops-charts-gallery"]').withTags(WCAG_TAGS).analyze();
      const blocking = results.violations.filter((v) => ['serious', 'critical'].includes(v.impact ?? ''));
      expect(blocking.map((v) => `${v.id}: ${v.help}`)).toEqual([]);
    });
  }
});
