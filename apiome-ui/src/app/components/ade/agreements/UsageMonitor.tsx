'use client';

/**
 * An agreement's **Usage** tab — CAG-2.4 (#6984), Data Usage Monitoring.
 *
 * What the receiving party actually did with the shared data, against the daily limits the Data
 * sharing tab sets:
 *
 * * **Summary** — the compliance indicator for the range (**Within limits** green, **Approaching
 *   limits** yellow at 80 %, **Limit exceeded** red at 100 % or for an access the class does not
 *   permit), today's level and the open breaches the usage check opened.
 * * **Deviations** — each day, class and access type that reached yellow or red.
 * * **Shared classes** — per class a bar chart of one access type's daily use (Reads, Writes,
 *   Exports), each bar coloured by its level, with the dashed daily limit and the dotted 80 % line.
 * * **Access log** — the reported events, newest first, filtered by day range, access type and
 *   accessing party, a page at a time.
 * * **Retention** — how many days the log is kept after the agreement ends.
 *
 * The range switch (7, 30 or 90 days, ending today in UTC) drives the summary, the deviations and the
 * charts. Events come from a gateway or the provider's service (`POST …/usage/events`); the tab only
 * reads them.
 */

import * as React from 'react';
import Link from 'next/link';
import { RefreshCw, Save } from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  EmptyState,
  FormField,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/app/components/ui';
import { Stat, StatGrid } from '@/app/components/ui/metrics';
import { Segmented, SegmentedItem } from '@/app/components/ui/Segmented';
import {
  ACCESS_TYPES,
  ACCESS_TYPE_IDS,
  RANGE_DAYS,
  USAGE_LEVELS,
  archiveDaysProblem,
  chartTypes,
  deviationText,
  formatCount,
  formatUsageTime,
  limitText,
  rangeStart,
  shortDay,
  usageChart,
  type AccessType,
  type RangeDays,
  type UsageClass,
  type UsageCompliance,
  type UsageEvent,
  type UsageLevel,
  type UsageSettings,
  type UsageSummary,
} from '@lib/agreement-usage';
import { agreementTabHref } from '@lib/agreements';
import type { AgreementFrameApi } from './AgreementFrame';
import {
  fetchUsage,
  fetchUsageCompliance,
  fetchUsageLogs,
  fetchUsageSettings,
  saveUsageRetention,
  type UsageLogFilters,
} from './agreementsApi';

/** What the tab has read. */
type Loaded =
  | { phase: 'loading' }
  | { phase: 'failed'; message: string }
  | { phase: 'ready'; summary: UsageSummary; compliance: UsageCompliance };

/** The log's "any" choice in a select. */
const ANY = 'any';

/**
 * A level as a badge.
 *
 * @param props - The level and a test id.
 * @returns The badge.
 */
function LevelBadge({ level, testId }: { level: UsageLevel; testId?: string }) {
  return (
    <Badge variant={USAGE_LEVELS[level].badge} data-testid={testId} data-level={level}>
      {USAGE_LEVELS[level].label}
    </Badge>
  );
}

/**
 * One access type's daily bars against its limit.
 *
 * @param props - The class and the access type charted.
 * @returns An SVG chart with a text alternative.
 */
function UsageBars({ cls, kind }: { cls: UsageClass; kind: AccessType }) {
  const limit = cls.limits[kind];
  const chart = usageChart(cls.series, kind, limit);
  const noun = ACCESS_TYPES[kind].plural.toLowerCase();
  const summary = `${ACCESS_TYPES[kind].plural} of ${cls.class_name} a day: ${formatCount(
    cls.totals[kind],
  )} in the range, at most ${formatCount(cls.peaks[kind])} in a day; limit ${limitText(limit).toLowerCase()}.`;
  const first = cls.series[0]?.day;
  const last = cls.series[cls.series.length - 1]?.day;
  return (
    <figure className="agu-chart" data-testid={`agr-usage-chart-${cls.class_name}`}>
      <div className="agu-chart__plot">
        <div className="agu-chart__axis" aria-hidden>
          {chart.ticks.map((tick, index) => (
            <span key={tick.value} className={`agu-chart__tick agu-chart__tick--${index}`}>
              {formatCount(Math.round(tick.value))}
            </span>
          ))}
        </div>
        <svg
          className="agu-chart__svg"
          viewBox={`0 0 ${chart.width} ${chart.height}`}
          role="img"
          aria-label={summary}
          preserveAspectRatio="none"
        >
          {chart.ticks.map((tick) => (
            <line
              key={tick.value}
              className="agu-chart__grid"
              x1={0}
              x2={chart.width}
              y1={tick.y}
              y2={tick.y}
            />
          ))}
          {chart.bars.map((bar) => (
            <rect
              key={bar.day}
              className={`agu-chart__bar agu-chart__bar--${bar.level}`}
              x={bar.x}
              y={bar.y}
              width={bar.width}
              height={Math.max(bar.height, bar.value > 0 ? 1 : 0)}
            >
              <title>{`${shortDay(bar.day)}: ${formatCount(bar.value)} ${noun}`}</title>
            </rect>
          ))}
          {chart.warningY !== null ? (
            <line
              className="agu-chart__warning"
              x1={0}
              x2={chart.width}
              y1={chart.warningY}
              y2={chart.warningY}
            />
          ) : null}
          {chart.limitY !== null ? (
            <line
              className="agu-chart__limit"
              x1={0}
              x2={chart.width}
              y1={chart.limitY}
              y2={chart.limitY}
              data-testid="agr-usage-limit-line"
            />
          ) : null}
        </svg>
        <div className="agu-chart__days" aria-hidden>
          <span>{first ? shortDay(first) : null}</span>
          <span>{last ? shortDay(last) : null}</span>
        </div>
      </div>
      <figcaption className="agu-legend">
        <span className="agu-legend__item">
          <span className="agu-legend__swatch agu-legend__swatch--bar" aria-hidden />
          Actual {noun}
        </span>
        <span className="agu-legend__item">
          <span className="agu-legend__swatch agu-legend__swatch--limit" aria-hidden />
          Limit: {limitText(limit)}
        </span>
        {chart.warningY !== null ? (
          <span className="agu-legend__item">
            <span className="agu-legend__swatch agu-legend__swatch--warning" aria-hidden />
            80% warning
          </span>
        ) : null}
      </figcaption>
    </figure>
  );
}

/**
 * One shared class: its limits, its level and a chart per access type.
 *
 * @param props - The class.
 * @returns The card.
 */
function ClassCard({ cls }: { cls: UsageClass }) {
  const kinds = chartTypes(cls);
  const [kind, setKind] = React.useState<AccessType>(kinds[0] ?? 'read');
  return (
    <li className="agr-card agu-class" data-testid={`agr-usage-class-${cls.class_name}`}>
      <div className="agu-class__head">
        <div className="agr-card__titles">
          <span className="agr-card__title">{cls.class_name}</span>
          <span className="agr-card__summary">
            {cls.project_slug} · {cls.version_label} ·{' '}
            {ACCESS_TYPE_IDS.map(
              (id) => `${ACCESS_TYPES[id].plural} ${limitText(cls.limits[id]).toLowerCase()}`,
            ).join(' · ')}
          </span>
        </div>
        <LevelBadge level={cls.status} testId="agr-usage-class-status" />
      </div>
      {kinds.length > 1 ? (
        <Segmented
          size="sm"
          className="agu-class__switch"
          value={kind}
          aria-label={`Access type charted for ${cls.class_name}`}
          onValueChange={(next) => setKind(next as AccessType)}
          data-testid="agr-usage-type"
        >
          {kinds.map((id) => (
            <SegmentedItem key={id} value={id}>
              {ACCESS_TYPES[id].plural} · {formatCount(cls.totals[id])}
            </SegmentedItem>
          ))}
        </Segmented>
      ) : null}
      <UsageBars cls={cls} kind={kind} />
    </li>
  );
}

/**
 * The days, classes and access types that reached yellow or red.
 *
 * @param props - The compliance read.
 * @returns A table, or a note that every day stayed within limits.
 */
function Deviations({ compliance }: { compliance: UsageCompliance }) {
  if (!compliance.deviations.length) {
    return (
      <p className="agr-note" data-testid="agr-usage-no-deviations">
        No day in this range reached 80% of a limit.
      </p>
    );
  }
  return (
    <div className="agr-table-wrap">
      <table className="agr-table" data-testid="agr-usage-deviations">
        <thead>
          <tr>
            <th scope="col">Day</th>
            <th scope="col">Use</th>
            <th scope="col">Level</th>
          </tr>
        </thead>
        <tbody>
          {compliance.deviations.map((row) => (
            <tr key={`${row.day}-${row.class_schema_id}-${row.access_type}`}>
              <td>{shortDay(row.day)}</td>
              <td>{deviationText(row)}</td>
              <td>
                <LevelBadge level={row.level} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {compliance.truncated ? <p className="agr-note">Showing the newest 500 deviations.</p> : null}
    </div>
  );
}

/**
 * The access log: filters, a page of events and **Load more**.
 *
 * @param props - The agreement's id, the parties to filter by and the range the tab shows.
 * @returns The section's content.
 */
function AccessLog({
  agreementId,
  parties,
  range,
}: {
  agreementId: string;
  parties: string[];
  range: { from: string; to: string };
}) {
  const [filters, setFilters] = React.useState<UsageLogFilters>({ ...range });
  const [events, setEvents] = React.useState<UsageEvent[] | null>(null);
  const [next, setNext] = React.useState<string | null>(null);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    setFilters((current) => ({ ...current, ...range }));
  }, [range]);

  const load = React.useCallback(
    async (cursor?: string | null) => {
      setBusy(true);
      setFailure(null);
      const answer = await fetchUsageLogs(agreementId, filters, cursor);
      setBusy(false);
      if (!answer.ok) {
        setFailure(answer.message);
        return;
      }
      setEvents((current) => (cursor && current ? [...current, ...answer.events] : answer.events));
      setNext(answer.nextCursor);
    },
    [agreementId, filters],
  );

  React.useEffect(() => {
    void load();
  }, [load]);

  const set = (patch: UsageLogFilters) => setFilters((current) => ({ ...current, ...patch }));

  return (
    <>
      <div className="agu-filters" data-testid="agr-usage-log-filters">
        <FormField label="From" htmlFor="agr-usage-from">
          <Input
            id="agr-usage-from"
            type="date"
            value={filters.from ?? ''}
            onChange={(event) => set({ from: event.target.value || undefined })}
            data-testid="agr-usage-log-from"
          />
        </FormField>
        <FormField label="To" htmlFor="agr-usage-to">
          <Input
            id="agr-usage-to"
            type="date"
            value={filters.to ?? ''}
            onChange={(event) => set({ to: event.target.value || undefined })}
            data-testid="agr-usage-log-to"
          />
        </FormField>
        <FormField label="Access type" htmlFor="agr-usage-type-filter">
          <Select
            value={filters.access_type ?? ANY}
            onValueChange={(value) =>
              set({ access_type: value === ANY ? undefined : (value as AccessType) })
            }
          >
            <SelectTrigger id="agr-usage-type-filter" data-testid="agr-usage-log-type">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ANY}>Every type</SelectItem>
              {ACCESS_TYPE_IDS.map((id) => (
                <SelectItem key={id} value={id}>
                  {ACCESS_TYPES[id].plural}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </FormField>
        <FormField label="Accessing party" htmlFor="agr-usage-party-filter">
          <Select
            value={filters.party ?? ANY}
            onValueChange={(value) => set({ party: value === ANY ? undefined : value })}
          >
            <SelectTrigger id="agr-usage-party-filter" data-testid="agr-usage-log-party">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value={ANY}>Every party</SelectItem>
              {parties.map((party) => (
                <SelectItem key={party} value={party}>
                  {party}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </FormField>
      </div>
      {failure ? (
        <Alert variant="danger" data-testid="agr-usage-log-error">
          {failure}
        </Alert>
      ) : null}
      {events === null ? (
        <p className="agr-note">Reading the access log…</p>
      ) : events.length ? (
        <div className="agr-table-wrap">
          <table className="agr-table" data-testid="agr-usage-log">
            <thead>
              <tr>
                <th scope="col">When</th>
                <th scope="col">Class</th>
                <th scope="col">Access</th>
                <th scope="col">Party</th>
                <th scope="col" className="agu-num">
                  Quantity
                </th>
                <th scope="col">What</th>
                <th scope="col">Reported by</th>
              </tr>
            </thead>
            <tbody>
              {events.map((event) => (
                <tr key={event.id}>
                  <td className="agu-nowrap">{formatUsageTime(event.occurred_at)}</td>
                  <td>{event.class_name}</td>
                  <td>{ACCESS_TYPES[event.access_type].label}</td>
                  <td>{event.party}</td>
                  <td className="agu-num">{formatCount(event.quantity)}</td>
                  <td className="agu-detail">{event.detail ?? '—'}</td>
                  <td>{event.reported_by ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <EmptyState
          variant="compact"
          title="No access matches these filters"
          description="Widen the day range, or choose Every type and Every party."
          data-testid="agr-usage-log-empty"
        />
      )}
      {next ? (
        <div>
          <Button
            variant="outline"
            onClick={() => void load(next)}
            disabled={busy}
            title={busy ? 'Wait for the log to load' : undefined}
            data-testid="agr-usage-log-more"
          >
            Load more
          </Button>
        </div>
      ) : null}
    </>
  );
}

/**
 * The retention form: days the log is kept after the agreement ends.
 *
 * @param props - The agreement's id.
 * @returns The form.
 */
function Retention({ agreementId }: { agreementId: string }) {
  const [settings, setSettings] = React.useState<UsageSettings | null>(null);
  const [days, setDays] = React.useState('');
  const [message, setMessage] = React.useState<{ tone: 'success' | 'danger'; text: string } | null>(
    null,
  );
  const [busy, setBusy] = React.useState(false);

  React.useEffect(() => {
    let live = true;
    void fetchUsageSettings(agreementId).then((answer) => {
      if (!live) return;
      if (answer.ok) {
        setSettings(answer.settings);
        setDays(String(answer.settings.archive_days));
      } else setMessage({ tone: 'danger', text: answer.message });
    });
    return () => {
      live = false;
    };
  }, [agreementId]);

  const value = Number(days);
  const problem = days.trim() === '' ? 'Enter a number of days.' : archiveDaysProblem(value);
  const unchanged = settings !== null && value === settings.archive_days;

  const save = async () => {
    setBusy(true);
    setMessage(null);
    const answer = await saveUsageRetention(agreementId, value);
    setBusy(false);
    if (!answer.ok) {
      setMessage({ tone: 'danger', text: answer.message });
      return;
    }
    setSettings(answer.settings);
    setMessage({ tone: 'success', text: 'Retention saved.' });
  };

  return (
    <form
      className="agu-retention"
      onSubmit={(event) => {
        event.preventDefault();
        if (!problem && !unchanged) void save();
      }}
      data-testid="agr-usage-retention"
    >
      <FormField
        label="Keep the log after the agreement ends (days)"
        htmlFor="agr-usage-archive"
        error={settings ? (problem ?? undefined) : undefined}
      >
        <Input
          id="agr-usage-archive"
          type="number"
          min={0}
          step={1}
          inputMode="numeric"
          value={days}
          disabled={settings === null}
          onChange={(event) => setDays(event.target.value)}
          data-testid="agr-usage-archive"
        />
      </FormField>
      <Button
        type="submit"
        disabled={settings === null || busy || Boolean(problem) || unchanged}
        title={
          settings === null
            ? 'Wait for the settings to load'
            : busy
              ? 'Wait for the current change to finish'
              : problem
                ? 'Fix the retention period first'
                : unchanged
                  ? 'Change the retention period first'
                  : undefined
        }
        data-testid="agr-usage-retention-save"
      >
        <Save aria-hidden />
        Save retention
      </Button>
      <p className="agr-note agu-retention__note" data-testid="agr-usage-retention-note">
        {settings?.retained_until
          ? `The agreement ended on ${settings.ended_on}; its log is kept until ${settings.retained_until}.`
          : 'The log is kept while the agreement is in effect, and for this many days after it expires or is terminated.'}
      </p>
      {message ? (
        <Alert variant={message.tone} className="agu-retention__note" role="status">
          {message.text}
        </Alert>
      ) : null}
    </form>
  );
}

/**
 * The tab.
 *
 * @param props - The agreement from the frame.
 * @returns The tab's content.
 */
export function UsageMonitor({ agreement }: AgreementFrameApi) {
  const [days, setDays] = React.useState<RangeDays>(30);
  const [loaded, setLoaded] = React.useState<Loaded>({ phase: 'loading' });

  const load = React.useCallback(async () => {
    const first = await fetchUsageCompliance(agreement.id);
    if (!first.ok) {
      setLoaded({ phase: 'failed', message: first.message });
      return;
    }
    const range = { from: rangeStart(first.compliance.as_of, days), to: first.compliance.as_of };
    const [summary, compliance] = await Promise.all([
      fetchUsage(agreement.id, range),
      days === 30 ? Promise.resolve(first) : fetchUsageCompliance(agreement.id, range),
    ]);
    if (!summary.ok) setLoaded({ phase: 'failed', message: summary.message });
    else if (!compliance.ok) setLoaded({ phase: 'failed', message: compliance.message });
    else setLoaded({ phase: 'ready', summary: summary.summary, compliance: compliance.compliance });
  }, [agreement.id, days]);

  React.useEffect(() => {
    void load();
  }, [load]);

  const range = React.useMemo(
    () => (loaded.phase === 'ready' ? { from: loaded.summary.from, to: loaded.summary.to } : null),
    [loaded],
  );

  if (loaded.phase === 'loading') {
    return (
      <p className="agr-note" data-testid="agr-usage-loading">
        Reading the data usage…
      </p>
    );
  }
  if (loaded.phase === 'failed') {
    return (
      <EmptyState
        variant="compact"
        surface={false}
        tone="danger"
        title="The data usage could not be read"
        description={loaded.message}
        action={
          <Button variant="soft" onClick={() => void load()}>
            <RefreshCw aria-hidden />
            Try again
          </Button>
        }
      />
    );
  }

  const { summary, compliance } = loaded;
  const level = USAGE_LEVELS[compliance.status];

  return (
    <div className="agc-page" data-testid="agr-usage">
      <div className="agc-head">
        <div className="agc-head__text">
          <h2 className="agr-section-title">Data usage</h2>
          <p className="agr-note">
            The reads, writes and exports of the shared data a gateway reported, against the daily
            limits on the Data sharing tab. Yellow from 80% of a limit, red from 100%.
          </p>
        </div>
        <Segmented
          size="sm"
          value={String(days)}
          aria-label="Range"
          onValueChange={(next) => setDays(Number(next) as RangeDays)}
          data-testid="agr-usage-range"
        >
          {RANGE_DAYS.map((value) => (
            <SegmentedItem key={value} value={String(value)}>
              {value} days
            </SegmentedItem>
          ))}
        </Segmented>
      </div>
      {!summary.accepts_usage ? (
        <p className="agr-note" data-testid="agr-usage-not-in-effect">
          Usage is reported while the agreement is in effect.
        </p>
      ) : null}

      <StatGrid columns={3} role="group" aria-label="Usage summary" data-testid="agr-usage-summary">
        <Stat
          label="Compliance"
          value={<LevelBadge level={compliance.status} testId="agr-usage-status" />}
          footnote={`${level.hint} ${shortDay(summary.from)} – ${shortDay(summary.to)}.`}
        />
        <Stat
          label="Today"
          value={<LevelBadge level={compliance.today_status} testId="agr-usage-today" />}
          footnote={`${formatCount(summary.totals.read)} reads · ${formatCount(
            summary.totals.write,
          )} writes · ${formatCount(summary.totals.export)} exports in the range`}
        />
        <Stat
          label="Open usage breaches"
          value={String(compliance.open_usage_breaches)}
          footnote="A day that reaches a limit opens a breach of the data-sharing clause."
          data-testid="agr-usage-breaches"
        />
      </StatGrid>

      <section className="agc-section" aria-labelledby="agu-deviations-title">
        <h3 id="agu-deviations-title" className="agr-section-title">
          Deviations
        </h3>
        <Deviations compliance={compliance} />
      </section>

      <section className="agc-section" aria-labelledby="agu-classes-title">
        <h3 id="agu-classes-title" className="agr-section-title">
          Shared classes
        </h3>
        {summary.classes.length ? (
          <ul className="agu-classes">
            {summary.classes.map((cls) => (
              <ClassCard key={cls.class_schema_id} cls={cls} />
            ))}
          </ul>
        ) : (
          <EmptyState
            variant="compact"
            title="This agreement shares no schema class"
            description="Usage is measured per shared class. Set classes and daily limits under Data sharing."
            action={
              <Button asChild variant="soft">
                <Link href={agreementTabHref(agreement.id, 'data-sharing')}>Open Data sharing</Link>
              </Button>
            }
            data-testid="agr-usage-no-classes"
          />
        )}
      </section>

      <section className="agc-section" aria-labelledby="agu-log-title">
        <h3 id="agu-log-title" className="agr-section-title">
          Access log
        </h3>
        {range ? (
          <AccessLog agreementId={agreement.id} parties={summary.parties} range={range} />
        ) : null}
      </section>

      <section className="agc-section" aria-labelledby="agu-retention-title">
        <h3 id="agu-retention-title" className="agr-section-title">
          Retention
        </h3>
        <Retention agreementId={agreement.id} />
      </section>
    </div>
  );
}
