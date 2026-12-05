/** The pure parts of the Usage tab — CAG-2.4 (#6984). */

import {
  archiveDaysProblem,
  chartTypes,
  dayLevel,
  deviationText,
  formatUsageTime,
  limitText,
  niceMax,
  pickUsageLogQuery,
  pickUsageRangeQuery,
  pickUsageSettings,
  rangeStart,
  shortDay,
  usageChart,
  type UsageClass,
} from '../lib/agreement-usage';
import {
  checkElement,
  elementFromSchema,
  pickDataSharingSave,
  pickUsageLimits,
  toElementBodies,
  usageLimitsSummary,
} from '../lib/agreement-data-sharing';

const CS = 'c5000000-0000-4000-8000-000000000001';

describe('levels and words', () => {
  it.each([
    [0, null, 'green'],
    [100, null, 'green'],
    [1, 0, 'red'],
    [3199, 4000, 'green'],
    [3200, 4000, 'yellow'],
    [4000, 4000, 'red'],
  ] as const)('%d of %s is %s', (used, limit, level) => {
    expect(dayLevel(used, limit)).toBe(level);
  });

  it('says limits, days and times the same way everywhere', () => {
    expect(limitText(null)).toBe('No limit');
    expect(limitText(0)).toBe('Not permitted');
    expect(limitText(4000)).toBe('4,000 a day');
    expect(shortDay('2026-12-04')).toBe('Dec 4');
    expect(shortDay('soon')).toBe('soon');
    expect(formatUsageTime('2026-12-04T14:05:09Z')).toBe('2026-12-04 14:05 UTC');
    expect(rangeStart('2026-12-04', 30)).toBe('2026-11-05');
    expect(rangeStart('2026-03-01', 7)).toBe('2026-02-23');
  });

  it('words a deviation', () => {
    const base = {
      day: '2026-12-04',
      class_schema_id: CS,
      class_name: 'Customer',
      access_type: 'read' as const,
      used: 4120,
      limit: 4000,
      percent: 103,
      permitted: true,
      level: 'red' as const,
    };
    expect(deviationText(base)).toBe('Reads of Customer: 4,120 of 4,000 (103%)');
    expect(
      deviationText({ ...base, access_type: 'export', limit: 0, percent: null, permitted: false }),
    ).toBe('Exports of Customer: 4,120, not permitted');
  });

  it('charts the permitted types and any that was used anyway', () => {
    const cls = {
      permitted_types: ['read', 'export'],
      totals: { read: 0, write: 3, export: 0 },
    } as unknown as UsageClass;
    expect(chartTypes(cls)).toEqual(['read', 'write', 'export']);
  });
});

describe('the chart', () => {
  it('rounds the scale and places the limit and warning lines', () => {
    expect(niceMax(0)).toBe(1);
    expect(niceMax(4120)).toBe(5000);
    expect(niceMax(180)).toBe(200);
    expect(niceMax(2400)).toBe(2500);
    const series = [
      { day: '2026-12-03', read: 1000, write: 0, export: 0 },
      { day: '2026-12-04', read: 4120, write: 0, export: 0 },
    ];
    const chart = usageChart(series, 'read', 4000, { width: 200, height: 100 });
    expect(chart.max).toBe(5000);
    expect(chart.bars.map((bar) => bar.level)).toEqual(['green', 'red']);
    expect(chart.bars[1].height).toBeGreaterThan(chart.bars[0].height);
    expect(chart.limitY).toBeCloseTo(chart.bottom - ((chart.bottom - chart.top) * 4000) / 5000);
    expect(chart.warningY!).toBeGreaterThan(chart.limitY!);
    expect(chart.ticks.map((tick) => tick.value)).toEqual([5000, 2500, 0]);
    const unlimited = usageChart(series, 'read', null);
    expect(unlimited.limitY).toBeNull();
    expect(unlimited.max).toBe(5000);
    expect(usageChart([], 'read', 10).bars).toEqual([]);
  });
});

describe('the BFF pickers', () => {
  it('checks the range query', () => {
    expect(pickUsageRangeQuery(new URLSearchParams('from=2026-11-01&to=2026-12-01'))).toEqual({
      ok: true,
      query: 'from=2026-11-01&to=2026-12-01',
    });
    expect(pickUsageRangeQuery(new URLSearchParams(`class_schema_id=${CS}`)).ok).toBe(true);
    expect(pickUsageRangeQuery(new URLSearchParams('from=yesterday')).ok).toBe(false);
    expect(pickUsageRangeQuery(new URLSearchParams('class_schema_id=x')).ok).toBe(false);
    expect(pickUsageRangeQuery(new URLSearchParams('sort=asc')).ok).toBe(false);
  });

  it('checks the log query', () => {
    const picked = pickUsageLogQuery(
      new URLSearchParams('from=2026-11-01&access_type=export&party=Globex&limit=25&cursor=abc'),
    );
    expect(picked).toEqual({
      ok: true,
      query: 'from=2026-11-01&access_type=export&party=Globex&limit=25&cursor=abc',
    });
    expect(pickUsageLogQuery(new URLSearchParams('access_type=delete')).ok).toBe(false);
    expect(pickUsageLogQuery(new URLSearchParams('limit=500')).ok).toBe(false);
    expect(pickUsageLogQuery(new URLSearchParams(`party=${'x'.repeat(201)}`)).ok).toBe(false);
    expect(pickUsageLogQuery(new URLSearchParams('status=open')).ok).toBe(false);
    expect(pickUsageLogQuery(new URLSearchParams('from=')).ok).toBe(true);
  });

  it('checks the retention body', () => {
    expect(pickUsageSettings({ archive_days: 90 })).toEqual({
      ok: true,
      body: { archive_days: 90 },
    });
    expect(pickUsageSettings({ archive_days: 0 }).ok).toBe(true);
    expect(pickUsageSettings({ archive_days: 3651 }).ok).toBe(false);
    expect(pickUsageSettings({ archive_days: 1.5 }).ok).toBe(false);
    expect(pickUsageSettings({ archive_days: 30, extra: true }).ok).toBe(false);
    expect(pickUsageSettings(null).ok).toBe(false);
    expect(archiveDaysProblem(365)).toBeNull();
    expect(archiveDaysProblem(-1)).toContain('0 to 3,650');
  });
});

describe('usage limits on the Data sharing tab', () => {
  const schema = {
    class_schema_id: CS,
    project_slug: 'crm',
    project_name: 'CRM',
    version_label: '2.1.0',
    published: true,
    class_name: 'Customer',
    properties: [{ name: 'id', type: 'string', required: true }],
  };

  it('starts a new element with no limit and sends all three', () => {
    const element = elementFromSchema(schema as never);
    expect(usageLimitsSummary(element.usage_limits)).toBe('No usage limits');
    expect(toElementBodies([element])[0].usage_limits).toEqual({
      reads_per_day: null,
      writes_per_day: null,
      exports_per_day: null,
    });
    const withLimits = {
      ...element,
      usage_limits: { reads_per_day: 4000, writes_per_day: null, exports_per_day: 10 },
    };
    expect(usageLimitsSummary(withLimits.usage_limits)).toBe('4,000 reads · 10 exports a day');
    expect(
      toElementBodies([{ ...element, usage_limits: undefined }])[0].usage_limits.reads_per_day,
    ).toBeNull();
  });

  it('flags a limit that is not a whole number from 1', () => {
    const element = elementFromSchema(schema as never);
    expect(checkElement(element).limits).toBeUndefined();
    expect(
      checkElement({ ...element, usage_limits: { ...element.usage_limits!, reads_per_day: 0 } })
        .limits,
    ).toContain('whole number from 1');
    expect(
      checkElement({
        ...element,
        usage_limits: { ...element.usage_limits!, writes_per_day: Number.NaN },
      }).limits,
    ).toBeDefined();
  });

  it('checks the limits of a save body', () => {
    expect(pickUsageLimits(undefined)).toEqual({
      ok: true,
      limits: { reads_per_day: null, writes_per_day: null, exports_per_day: null },
    });
    expect(pickUsageLimits({ reads_per_day: 5 })).toEqual({
      ok: true,
      limits: { reads_per_day: 5, writes_per_day: null, exports_per_day: null },
    });
    expect(pickUsageLimits({ hourly: 5 }).ok).toBe(false);
    expect(pickUsageLimits({ reads_per_day: 0 }).ok).toBe(false);
    expect(pickUsageLimits([]).ok).toBe(false);
    const save = pickDataSharingSave({
      elements: [
        {
          class_schema_id: CS,
          included_properties: ['id'],
          access_level: 'read',
          usage_limits: { exports_per_day: 3 },
        },
      ],
    });
    expect(save.ok && save.elements[0].usage_limits.exports_per_day).toBe(3);
    expect(
      pickDataSharingSave({
        elements: [
          {
            class_schema_id: CS,
            included_properties: ['id'],
            access_level: 'read',
            usage_limits: { reads_per_day: -1 },
          },
        ],
      }).ok,
    ).toBe(false);
  });
});
