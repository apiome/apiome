/**
 * Where each top-level `e2e/*.spec.ts` runs (RCU-67, #7871).
 *
 * Every top-level spec is in exactly one of these lists or in the accessibility ledger
 * (`e2e/a11y/routes.ts`, run by `playwright.a11y.config.ts`); `tests/ci-gates.test.ts` fails on a
 * spec that is in none of them, so a new spec cannot silently run nowhere.
 *
 * - {@link SIGNED_OUT_SPEC_FILES} need no session, no REST API and no Postgres: they drive the
 *   `/design-system` galleries, fixture pages mounted into `GET /login`, or the monitor site with its
 *   batch route answered in the browser. CI runs them on every
 *   pull request (`playwright.signed-out.config.ts`, `.github/workflows/apiome-ui-e2e.yml`).
 * - {@link NEEDS_BACKEND_SPEC_FILES} sign in or read data, so they need the full stack. Run them on
 *   demand with the default config (`yarn test:e2e e2e/<file>`) against a running stack.
 * - {@link FAILING_SIGNED_OUT_SPEC_FILES} need no backend but, when the gate was added
 *   (2026-12-07), some of their tests failed against the current screens. Fix a spec and move it
 *   to {@link SIGNED_OUT_SPEC_FILES}, or delete it when the surface it checks is gone.
 */

/** Signed-out specs that run on every pull request. Each passed in full on 2026-12-07. */
export const SIGNED_OUT_SPEC_FILES: readonly string[] = [
  'hive-add-repository.spec.ts',
  'hive-command-palette.spec.ts',
  'hive-connectors.spec.ts',
  'hive-control-sizes.spec.ts',
  'hive-dependency-graph.spec.ts',
  'hive-dialogs.spec.ts',
  'hive-import-wizard.spec.ts',
  'hive-mcp-analytics.spec.ts',
  'hive-mcp-catalog.spec.ts',
  'hive-mcp-endpoint.spec.ts',
  'hive-members-import.spec.ts',
  'hive-mock-correlation.spec.ts',
  'hive-page-header.spec.ts',
  'hive-primitive-detail.spec.ts',
  'hive-primitives.spec.ts',
  'hive-published.spec.ts',
  'hive-repositories.spec.ts',
  'hive-repository-bring-in.spec.ts',
  'hive-shortcut-sheet.spec.ts',
  'hive-status-vocabulary.spec.ts',
  'hive-sunset-timeline.spec.ts',
  'hive-z-index-scale.spec.ts',
  'monitor-operations.spec.ts',
  'ops-charts.spec.ts',
  'project-discussion.spec.ts',
  'rem-audit.spec.ts',
  'security-headers.spec.ts',
  'theme-parity.spec.ts',
];

/** Specs that sign in or read data: on demand, against the full stack. */
export const NEEDS_BACKEND_SPEC_FILES: readonly string[] = [
  'accessibility.spec.ts',
  'authenticated.spec.ts',
  'change-report.spec.ts',
  'components.spec.ts',
  'hive-one-chrome.spec.ts',
  'lint-apply-fix.spec.ts',
  'login.spec.ts',
  'navigation.spec.ts',
  'preferences-pane.spec.ts',
  'rail-user-menu.spec.ts',
  'versions-import.spec.ts',
  // Compares against screenshots no one has committed; it writes fresh baselines on each run.
  'visual-regression.spec.ts',
];

/** Signed-out specs with tests that fail against the current screens; not run until fixed. */
export const FAILING_SIGNED_OUT_SPEC_FILES: readonly string[] = [
  'hive-catalog-item.spec.ts',
  'hive-catalog.spec.ts',
  'hive-data-table.spec.ts',
  'hive-export-studio.spec.ts',
  'hive-feedback.spec.ts',
  'hive-metrics.spec.ts',
  'hive-primitives-registry.spec.ts',
  'hive-repository-detail.spec.ts',
  'hive-version-dialogs.spec.ts',
  'hive-versions.spec.ts',
  'preferences.spec.ts',
];
