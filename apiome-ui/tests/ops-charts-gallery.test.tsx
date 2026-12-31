/**
 * `/design-system/ops-charts` — the operations chart gallery (OPS-1.7, #8178), rendered, and the
 * stylesheet it paints with.
 *
 *   - every chart of the kit is on the page, in the mockup's sections, sharing one cursor;
 *   - the stress section draws 30 panels of 300 points and offers the measurement
 *     (`e2e/ops-charts.spec.ts` runs it in a browser, where the timing means something);
 *   - the sample data has the collector gap, and the gap reaches the charts;
 *   - the stylesheet's ops-chart section paints only from the design system's tokens — no hex,
 *     no `rgb()` — so every chart follows the theme (light, dark and the rest).
 */

import fs from 'fs';
import path from 'path';
import React from 'react';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import '@testing-library/jest-dom';

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  usePathname: () => '/design-system/ops-charts',
  useSearchParams: () => new URLSearchParams(),
}));

import OpsChartsGalleryPage from '../src/app/design-system/ops-charts/page';
import { GALLERY_RANGES, gallerySample, stressSeries } from '../src/app/design-system/ops-charts/sampleData';

beforeAll(() => {
  window.HTMLElement.prototype.scrollIntoView = jest.fn();
  if (!('PointerEvent' in window)) {
    class PointerEventPolyfill extends MouseEvent {
      pointerType = 'mouse';
      pointerId = 1;
    }
    (window as unknown as { PointerEvent: unknown }).PointerEvent = PointerEventPolyfill;
  }
});

describe('the gallery', () => {
  it('has every chart of the kit, in the mockup’s sections', () => {
    render(<OpsChartsGalleryPage />);
    expect(screen.getByRole('heading', { level: 1, name: /Operations charts/ })).toBeInTheDocument();
    for (const section of ['Traffic', 'Jobs', 'Machines', 'Keeping up: 30 panels of 300 points']) {
      expect(screen.getByRole('heading', { level: 2, name: section })).toBeInTheDocument();
    }
    for (const id of ['ops-health-strip', 'ops-heatmap', 'ops-latency', 'ops-by-result', 'ops-errors', 'ops-by-client', 'ops-matrix', 'ops-alerts', 'ops-multiples', 'ops-forecast']) {
      expect(screen.getByTestId(id)).toBeInTheDocument();
    }
    expect(screen.getByRole('toolbar', { name: 'Time' })).toBeInTheDocument();
    expect(screen.getAllByTestId('preference-axes').length).toBeGreaterThan(0);
  });

  it('shares one cursor across every time chart on the page', () => {
    render(<OpsChartsGalleryPage />);
    const plot = screen.getByTestId('ops-latency').querySelector('svg.ops-plot__svg')!;
    fireEvent.pointerMove(plot, { clientX: 300 });
    // Health strip, heatmap, five time charts, the alerts strip and ten small multiples.
    expect(screen.getAllByTestId('ops-cursor').length).toBeGreaterThanOrEqual(18);
    expect(screen.getAllByTestId('ops-readout')).toHaveLength(1);
  });

  it('switches range from the toolbar', () => {
    render(<OpsChartsGalleryPage />);
    const toolbar = screen.getByRole('toolbar', { name: 'Time' });
    expect(within(toolbar).getByRole('button', { name: '6h' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(within(toolbar).getByRole('button', { name: '1h' }));
    expect(within(toolbar).getByRole('button', { name: '1h' })).toHaveAttribute('aria-pressed', 'true');
    expect(toolbar).toHaveTextContent('17:00 to 24 Dec, 18:00');
  });

  it('draws 30 panels of 300 points on demand, then lets them be measured', async () => {
    render(<OpsChartsGalleryPage />);
    const measure = screen.getByRole('button', { name: 'Measure the cursor' });
    expect(measure).toBeDisabled();
    expect(screen.getByTestId('ops-frame-meter')).toHaveTextContent('Not measured yet.');
    fireEvent.click(screen.getByRole('button', { name: 'Draw 30 panels of 300 points' }));
    expect(screen.getByRole('heading', { level: 3, name: 'Panel 30' })).toBeInTheDocument();
    expect(measure).toBeEnabled();

    // In jsdom the frame is a timer, so the sweep runs; its numbers are only meaningful in a browser.
    const raf = jest.spyOn(window, 'requestAnimationFrame').mockImplementation((cb) => {
      cb(0);
      return 0;
    });
    await act(async () => {
      fireEvent.click(measure);
    });
    const meter = screen.getByTestId('ops-frame-meter');
    expect(meter).toHaveTextContent(/slowest move [\d.]+ ms, median [\d.]+ ms, over 121 moves/);
    expect(Number(meter.getAttribute('data-worst'))).toBeGreaterThanOrEqual(0);
    raf.mockRestore();
  });
});

describe('the sample data', () => {
  it('has 300 points a series and leaves the collector restart out', () => {
    const sample = gallerySample(GALLERY_RANGES['6h']);
    expect(sample.times).toHaveLength(300);
    const gaps = sample.latency[2].values.filter((v) => v === null).length;
    expect(gaps).toBeGreaterThan(0);
    expect(sample.latency[2].previous!.every((v) => typeof v === 'number')).toBe(true);
    expect(sample.heatCounts.some((c) => c === null)).toBe(true);
    expect(sample.health.find((r) => r.name === 'Mock')!.levels).toContain(null);
  });

  it('the stress set is 30 panels of 300 points', () => {
    const { times, series } = stressSeries(GALLERY_RANGES['6h']);
    expect(times).toHaveLength(300);
    expect(series).toHaveLength(30);
    expect(series.every((s) => s[0].values.length === 300)).toBe(true);
  });
});

describe('the stylesheet', () => {
  const css = fs.readFileSync(path.join(__dirname, '../src/app/globals.css'), 'utf8');
  const start = css.indexOf('/* ---- Operations charts (OPS-1.7, #8178)');
  const section = css.slice(start);

  it('has an operations chart section', () => {
    expect(start).toBeGreaterThan(0);
    for (const cls of ['.ops-grid', '.ops-panel', '.ops-cursor', '.ops-readout', '.ops-heat__cell', '.ops-strip__block--fail', '.ops-matrix__cell']) {
      expect(section).toContain(cls);
    }
  });

  it('paints only from design tokens, so every theme recolours it', () => {
    // Comments may name tickets (`#8178`); only the rules are checked.
    const rules = section.replace(/\/\*[\s\S]*?\*\//g, '');
    expect(rules).not.toMatch(/#[0-9a-fA-F]{3,8}\b/);
    expect(rules).not.toMatch(/\brgba?\(/);
    expect(rules).not.toMatch(/\bhsla?\(/);
  });

  it('tells states apart by shape, not colour alone: alert marks and hidden series', () => {
    expect(section).toMatch(/\.ops-event--alert \{[^}]*stroke-dasharray: 1 2/);
    expect(section).toMatch(/\.ops-legend__item\[data-off\] \.ops-legend__name \{[^}]*line-through/);
  });
});
