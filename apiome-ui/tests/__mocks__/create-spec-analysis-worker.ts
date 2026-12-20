/**
 * Stub for `src/app/utils/create-spec-analysis-worker.ts`: no worker, so specifications are analyzed
 * in the test's own thread. `spec-analysis-client.test.ts` mocks it with a fake worker.
 */
export function createSpecAnalysisWorker(): Worker | null {
  return null;
}
