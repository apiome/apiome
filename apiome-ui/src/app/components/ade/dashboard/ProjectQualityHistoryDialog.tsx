'use client';

/**
 * Project scores — Trend / Quality / Lint (HIVE-6.1, #5312).
 *
 * Authority: `docs/mockups/build/projects.html` §"Project scores" overlay — three underline
 * tabs, a gridded trend chart over a dense `Recorded · Overall · Grade` table, the quality
 * ring beside its grade with per-category meters and the improvement cards, and the lint
 * banner over its findings.
 *
 * ### Kept 1:1, re-skinned entirely
 *
 * Every sentence, empty state and derivation is the one this screen already had — the ticket
 * asks for "their existing copy and empty states". What changed is that none of it names a colour
 * any more. It carried eleven palettes: `bg-red-100 / text-red-800`, `bg-amber-100`,
 * `bg-blue-100`, `border-red-200 bg-red-50`, `text-emerald-500`, `stroke-gray-200`,
 * `fill-gray-500`, `text-indigo-500 dark:text-indigo-400` for the chart, and three
 * `text-gray-*` quiet lines. They are the shared vocabulary now — `statusTone` for a
 * severity, `Ring` and `Meter` for a score, `Badge` for a pill — so a *medium* here is the
 * same amber as a *medium* in the lint workspace.
 *
 * ### Opened from three screens
 *
 * Projects (the card's Quality and Lint orbs, and the table's trend cell), the Catalog list
 * and a catalog item's detail. Its props are unchanged for exactly that reason: this ticket
 * re-skins a dialog three screens share rather than forking a fourth copy of it.
 *
 * ### The history is the server's (QOT-1.1, #7923)
 *
 * `history` is what apiome-rest recorded each time a version was scored, so everyone in the
 * workspace sees the same trend. A snapshot keeps the score, the grade, the per-axis scores and
 * the finding counts by severity and by rule — not the findings themselves, which the lint
 * report of the version shows. A snapshot whose rules errored is marked incomplete.
 */

import * as React from 'react';
import { CheckCircle2 } from 'lucide-react';

import { Alert } from '@/app/components/ui/Alert';
import { Badge } from '@/app/components/ui/Badge';
import { Card } from '@/app/components/ui/Card';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/app/components/ui/Dialog';
import { EmptyState } from '@/app/components/ui/EmptyState';
import {
  Meter,
  METRIC_TONE_INK_CLASS,
  METRIC_TONE_MARK_CLASS,
  Ring,
  ringTier,
} from '@/app/components/ui/metrics';
import { SVG_TEXT_SIZE } from '@/app/components/ui/svgTypography';
import { TAB_LIST_CLASS, tabTriggerClass } from '@/app/components/ui/tabStyles';
import {
  latestSnapshot,
  QUALITY_HISTORY_NOTE,
  snapshotHasLintReport,
  snapshotHasQualityReport,
  type ProjectQualityReportSection,
  type ProjectQualitySnapshot,
  type QualitySnapshotSource,
} from '@/app/utils/quality-history';
import { cn } from '@lib/utils';
import { useReturnFocus } from '@/app/components/dialogs/useReturnFocus';
import { recordReportOpened } from '@/app/components/ade/dashboard/firstRunChecklist';

interface ProjectQualityHistoryDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  projectName: string;
  projectId: string;
  history: ProjectQualitySnapshot[];
  initialSection?: ProjectQualityReportSection;
}

/** The plotting box of the Trend tab's chart, in user units. */
const CHART_W = 700;
const CHART_H = 160;
const CHART_PAD_LEFT = 28;
const CHART_PAD_RIGHT = 8;
const CHART_PAD_Y = 14;

/** The scores the chart rules, top first — the A boundary and the three below it. */
const CHART_GRIDLINES = [100, 75, 50, 25] as const;

/**
 * An instant, as the dialog prints it.
 *
 * @param iso The timestamp.
 * @returns `Aug 15, 09:12` in the reader's locale, or the raw string if it will not parse.
 */
function formatShortDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** What scored a snapshot, as the table and headline print it. */
const SOURCE_LABEL: Record<QualitySnapshotSource, string> = {
  import: 'Import',
  edit: 'Edit',
  publish: 'Publish',
  scheduled: 'Scheduled',
  ci: 'CI',
  repository: 'Repository',
  backfill: 'Before history',
};

/**
 * A snapshot's source, as printed.
 *
 * @param source The recorded source, when there is one.
 * @returns Its label, or an empty string.
 */
function sourceLabel(source: QualitySnapshotSource | undefined): string {
  return source ? (SOURCE_LABEL[source] ?? source) : '';
}

/** The severities of the Lint tab's banner and their badge statuses, most severe first. */
const SEVERITIES = ['error', 'warning', 'info'] as const;

/** The rules a snapshot counted findings for, most findings first. */
function RuleCountList({ counts }: { counts: Record<string, number> }) {
  const rows = Object.entries(counts)
    .filter(([, count]) => count > 0)
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  if (rows.length === 0) {
    return (
      <EmptyState
        variant="compact"
        surface={false}
        tone="neutral"
        icon={<CheckCircle2 />}
        title="No lint findings recorded"
        description="No rule reported a finding when this score was taken."
      />
    );
  }

  return (
    <div className="pqh-list">
      {rows.map(([rule, count]) => (
        <Card variant="flat" key={rule} className="pqh-finding">
          <div className="pqh-finding__head">
            <Badge variant="outline">{count}</Badge>
            <span className="pqh-finding__title mono">{rule}</span>
          </div>
        </Card>
      ))}
    </div>
  );
}

/**
 * One line saying how much the snapshot's rules checked, or nothing when it was not recorded.
 *
 * @param props The snapshot.
 * @returns The coverage line.
 */
function CoverageNote({ snapshot }: { snapshot: ProjectQualitySnapshot }) {
  const rules = snapshot.coverage?.rules;
  if (!rules) return null;
  return (
    <p className="pqh-headline__note" data-testid="project-scores-coverage">
      {rules.ran} of {rules.applicable} rules ran · {rules.skipped} skipped · {rules.errored} errored
    </p>
  );
}

const SECTIONS: { id: ProjectQualityReportSection; label: string }[] = [
  { id: 'trend', label: 'Trend' },
  { id: 'quality', label: 'Quality' },
  { id: 'lint', label: 'Lint' },
];

/**
 * Render the scores dialog.
 *
 * @param props The project it is about, its recorded history, and which tab to open on.
 * @returns The dialog.
 */
export function ProjectQualityHistoryDialog({
  open,
  onOpenChange,
  projectName,
  projectId,
  history,
  initialSection = 'trend',
}: ProjectQualityHistoryDialogProps) {
  // Opened from plain buttons and menu items, not a `Dialog.Trigger`, so Radix has nowhere to
  // put focus back on close; this hands it to whatever opened the dialog (MFI-28.8).
  const returnFocus = useReturnFocus(open);
  const [section, setSection] = React.useState<ProjectQualityReportSection>(initialSection);

  // Opening the report is what ticks "See its score" on Home's getting-started card (#8113).
  React.useEffect(() => {
    if (open) recordReportOpened(projectId);
  }, [open, projectId]);

  // The newest snapshot: what the Quality and Lint tabs describe. The history is already this
  // project's.
  const reportSnapshot = React.useMemo(() => latestSnapshot(history), [history]);

  const plotWidth = CHART_W - CHART_PAD_LEFT - CHART_PAD_RIGHT;
  const plotHeight = CHART_H - CHART_PAD_Y * 2;
  const scoreY = (score: number) =>
    CHART_PAD_Y + plotHeight * (1 - Math.min(100, Math.max(0, score)) / 100);
  const points = history.map((snapshot, index) => ({
    x:
      history.length <= 1
        ? CHART_PAD_LEFT + plotWidth / 2
        : CHART_PAD_LEFT + (index / (history.length - 1)) * plotWidth,
    y: scoreY(snapshot.overall),
  }));
  const line = points
    .map((point, index) => `${index === 0 ? 'M' : 'L'} ${point.x.toFixed(1)} ${point.y.toFixed(1)}`)
    .join(' ');
  const floor = CHART_PAD_Y + plotHeight;
  const area =
    points.length > 1
      ? `${line} L ${points[points.length - 1].x.toFixed(1)} ${floor} L ${points[0].x.toFixed(1)} ${floor} Z`
      : '';

  const first = history[0];
  const last = history[history.length - 1];
  const trendTone = ringTier(last?.overall ?? null).tone;
  const severityCounts = reportSnapshot?.severityCounts ?? {};

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent onCloseAutoFocus={returnFocus} size="lg" className="pqh-dialog" aria-describedby={undefined}>
        <div className="pqh-dialog__head">
          <DialogHeader className="pr-8">
            <DialogTitle className="truncate">Project scores — {projectName}</DialogTitle>
          </DialogHeader>
          <div className={TAB_LIST_CLASS} role="tablist" aria-label="Project score views">
            {SECTIONS.map((item) => (
              <button
                key={item.id}
                type="button"
                role="tab"
                id={`project-scores-tab-${item.id}`}
                aria-selected={section === item.id}
                aria-controls={`project-scores-panel-${item.id}`}
                data-testid={`project-scores-tab-${item.id}`}
                className={tabTriggerClass({ active: section === item.id })}
                onClick={() => setSection(item.id)}
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>

        <div className="pqh-dialog__body">
          {section === 'trend' ? (
            <div
              role="tabpanel"
              id="project-scores-panel-trend"
              aria-labelledby="project-scores-tab-trend"
              className="pqh-panel"
            >
              <p className="pqh-lede">
                Quality scores (0–100) recorded each time a version is scored: on import, edit,
                publish and repository import. Everyone in the workspace sees the same history.
              </p>
              <p className="pqh-lede" data-testid="project-scores-note">
                {QUALITY_HISTORY_NOTE}
              </p>

              {history.length === 0 ? (
                <EmptyState
                  variant="compact"
                  surface={false}
                  tone="neutral"
                  title="No snapshots yet"
                  description="Import or edit a specification to record the first score."
                />
              ) : (
                <>
                  <div className="pqh-chart">
                    <svg
                      viewBox={`0 0 ${CHART_W} ${CHART_H}`}
                      className={cn('pqh-chart__svg', METRIC_TONE_MARK_CLASS[trendTone])}
                      role="img"
                      aria-label={`Quality trend from ${
                        first ? formatShortDate(first.recordedAt) : ''
                      } to ${last ? formatShortDate(last.recordedAt) : ''}`}
                      focusable="false"
                    >
                      <g className="pqh-chart__grid">
                        {CHART_GRIDLINES.map((score) => (
                          <line
                            key={score}
                            x1={CHART_PAD_LEFT}
                            y1={scoreY(score)}
                            x2={CHART_W - CHART_PAD_RIGHT}
                            y2={scoreY(score)}
                          />
                        ))}
                      </g>
                      <g className="pqh-chart__ticks" fontSize={SVG_TEXT_SIZE.tick}>
                        {CHART_GRIDLINES.map((score) => (
                          <text key={score} x={0} y={scoreY(score) + 3}>
                            {score}
                          </text>
                        ))}
                      </g>
                      {area ? <path className="pqh-chart__area" d={area} /> : null}
                      {points.length > 1 ? (
                        <path className="pqh-chart__line" d={line} />
                      ) : null}
                      {points.map((point, index) => (
                        <circle
                          key={`${point.x}-${point.y}-${index}`}
                          className="pqh-chart__dot"
                          cx={point.x}
                          cy={point.y}
                          r={3.5}
                        />
                      ))}
                    </svg>
                    <div className="pqh-chart__axis">
                      <span>{first ? formatShortDate(first.recordedAt) : ''}</span>
                      <span>{last ? formatShortDate(last.recordedAt) : ''}</span>
                    </div>
                  </div>

                  <div className="pqh-table-wrap">
                    <table className="pqh-table">
                      <caption className="sr-only">Recorded quality scores, newest first</caption>
                      <thead>
                        <tr>
                          <th scope="col">Recorded</th>
                          <th scope="col">Version</th>
                          <th scope="col">Source</th>
                          <th scope="col">Overall</th>
                          <th scope="col">Grade</th>
                        </tr>
                      </thead>
                      <tbody>
                        {[...history].reverse().map((row, index) => (
                          <tr key={row.id ?? `${row.recordedAt}-${row.overall}-${index}`}>
                            <td className="mono">{formatShortDate(row.recordedAt)}</td>
                            <td className="mono">{row.versionLabel ?? ''}</td>
                            <td>{sourceLabel(row.source)}</td>
                            <td>
                              <span
                                className={cn(
                                  'pqh-score mono',
                                  METRIC_TONE_INK_CLASS[ringTier(row.overall).tone]
                                )}
                              >
                                {row.overall}
                              </span>
                              {row.incomplete ? (
                                <Badge status="warning" className="pqh-table__flag">
                                  Incomplete
                                </Badge>
                              ) : null}
                            </td>
                            <td>{row.grade}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>
          ) : null}

          {section === 'quality' ? (
            <div
              role="tabpanel"
              id="project-scores-panel-quality"
              aria-labelledby="project-scores-tab-quality"
              className="pqh-panel"
            >
              <p className="pqh-lede">
                Per-axis scores of the most recent score on record, and how much its rules
                checked.
              </p>
              {!reportSnapshot ? (
                <EmptyState
                  variant="compact"
                  surface={false}
                  tone="neutral"
                  title="No scores recorded yet"
                  description="Import or edit a specification to record the first score."
                />
              ) : !snapshotHasQualityReport(reportSnapshot) ? (
                <EmptyState
                  variant="compact"
                  surface={false}
                  tone="neutral"
                  title={`This snapshot only records the overall score (${reportSnapshot.overall})`}
                  description="The next time this API is scored, its per-axis scores are recorded too."
                />
              ) : (
                <>
                  {reportSnapshot.incomplete ? (
                    <Alert variant="warning" data-testid="project-scores-incomplete">
                      <span>
                        Some rules failed to run when this score was taken, so it is not a complete
                        score.
                      </span>
                    </Alert>
                  ) : null}
                  <div className="pqh-headline">
                    <Ring score={reportSnapshot.overall} label="Overall quality score" size="lg" />
                    <div>
                      <p className="pqh-headline__grade">Grade {reportSnapshot.grade}</p>
                      <p className="pqh-headline__note">
                        {sourceLabel(reportSnapshot.source) || 'Scored'} on{' '}
                        {formatShortDate(reportSnapshot.recordedAt)}
                      </p>
                      <CoverageNote snapshot={reportSnapshot} />
                    </div>
                  </div>
                  {(reportSnapshot.categories?.length ?? 0) > 0 ? (
                    <div className="pqh-categories">
                      {reportSnapshot.categories!.map((category) => (
                        <Card variant="flat" key={category.id} className="pqh-category">
                          <p className="pqh-category__label">{category.label}</p>
                          <p className="pqh-category__value">{category.percent} / 100</p>
                          <Meter
                            label={`${category.label} score`}
                            value={category.percent}
                            tone={ringTier(category.percent).tone}
                            warnAt={null}
                          />
                        </Card>
                      ))}
                    </div>
                  ) : null}
                </>
              )}
            </div>
          ) : null}

          {section === 'lint' ? (
            <div
              role="tabpanel"
              id="project-scores-panel-lint"
              aria-labelledby="project-scores-tab-lint"
              className="pqh-panel"
            >
              <p className="pqh-lede">
                Finding counts by severity and by rule from the most recent score on record. The
                lint letter grade on the project card is derived from the overall quality score.
              </p>
              {!reportSnapshot ? (
                <EmptyState
                  variant="compact"
                  surface={false}
                  tone="neutral"
                  title="No scores recorded yet"
                  description="Import or edit a specification to record the first score."
                />
              ) : !snapshotHasLintReport(reportSnapshot) ? (
                <EmptyState
                  variant="compact"
                  surface={false}
                  tone="neutral"
                  title={`This snapshot only records the overall score (${reportSnapshot.overall})`}
                  description="The next time this API is scored, its finding counts are recorded too."
                />
              ) : (
                <>
                  {/* `info`, not a bare neutral banner: DESIGN.md's untinted `.banner--neutral`
                      is `--fg-muted` on `--bg-subtle`, which HIVE-5.6 measured at 4.35:1 in
                      Solarized — under AA. `info` is a designed soft/ink pair. */}
                  <Alert variant="info">
                    <span>
                      {sourceLabel(reportSnapshot.source) || 'Scored'} on{' '}
                      {formatShortDate(reportSnapshot.recordedAt)} ·{' '}
                      {SEVERITIES.map((severity, index) => {
                        const count = severityCounts[severity] ?? 0;
                        return (
                          <React.Fragment key={severity}>
                            {index > 0 ? ', ' : ''}
                            <strong>{count}</strong> {count === 1 ? severity : `${severity}s`}
                          </React.Fragment>
                        );
                      })}
                      .
                    </span>
                  </Alert>
                  <RuleCountList counts={reportSnapshot.ruleCounts ?? {}} />
                </>
              )}
            </div>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
