/**
 * The first-run checklist's columns in the dashboard stats SQL (REL-21, #8113): every one counts
 * the reader's own projects only, never the sample.
 */

import { DASHBOARD_STATS_SQL } from '../../lib/db/dashboard-stats-query';

describe('DASHBOARD_STATS_SQL first-run columns', () => {
  it('selects the four checklist columns', () => {
    for (const column of ['own_project_ids', 'own_published_projects', 'own_improved_projects', 'own_clean_projects']) {
      expect(DASHBOARD_STATS_SQL).toContain(column);
    }
  });

  it('leaves the sample project out of both the projects and the quality history', () => {
    expect(DASHBOARD_STATS_SQL.match(/NOT p\.is_sample/g)).toHaveLength(2);
  });

  it('reads quality history from the server snapshots', () => {
    expect(DASHBOARD_STATS_SQL).toContain('apiome.quality_snapshot');
  });
});
