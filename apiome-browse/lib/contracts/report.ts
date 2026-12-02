/**
 * Re-export of the payload check's report model — SCT-7.5 (#7416).
 *
 * `apiome-ui/lib/contracts-check-report.ts` owns how a check report is read and grouped, so a
 * published page and the workspace's Check page show the same findings view.
 */

export * from '../../../apiome-ui/lib/contracts-check-report';
