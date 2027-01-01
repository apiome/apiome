/**
 * The operations chart kit (OPS-1.7, #8178) — a dense page of time charts read together.
 *
 * Beside `ui/metrics` (stats, rings, sparklines), which answer "what is the number"; this kit
 * answers "what happened, when, and what else happened then". Built for the operations dashboard
 * (`docs/mockups/ops-dashboard/index.html`), shown at `/design-system/ops-charts`.
 *
 * | Component | Draws |
 * | --- | --- |
 * | {@link TimeChart} | lines, or a stacked area (`kind="stack"`) |
 * | {@link HeatmapChart} | a distribution over time (latency buckets), with an overlay line |
 * | {@link HealthStrip} | rows of healthy / warning / failing blocks (services, alert rules) |
 * | {@link SmallMultiples} | one small chart per thing, on one scale |
 * | {@link MatrixChart} | counts by two things, as a shaded table |
 * | {@link ForecastChart} | a trend carried forward to a threshold |
 *
 * Wrap them in one {@link OpsTimeProvider}: hovering any time chart marks the same moment on
 * every one, with a readout of the hovered chart's series; dragging across one zooms them all;
 * {@link OpsTimeToolbar} resets the zoom and turns on comparison with the previous period.
 *
 * Same rules as `ui/metrics`: inline SVG and CSS, **no new dependency**; colours are the design
 * system's role tokens (series tones from `ui/mcp/charts/chartTokens`); every chart has its
 * numbers as a table (**Data**), works from the keyboard and by touch, and never shows state by
 * colour alone. Imported by path (`@/app/components/ui/opsCharts`), like `ui/metrics`.
 */

export * from './opsChartModel';
export * from './OpsTimeContext';
export * from './OpsTimeToolbar';
export * from './ChartPanel';
export { CursorLine, EventMarks, LimitLine, StoppedArea, TimeAxis, TimePlot, ValueAxis, plotFrame, useMeasuredWidth } from './TimePlot';
export type { PlotFrame, ReadoutRow, TimePlotProps } from './TimePlot';
export * from './TimeChart';
export * from './HeatmapChart';
export * from './HealthStrip';
export * from './SmallMultiples';
export * from './MatrixChart';
export * from './ForecastChart';
