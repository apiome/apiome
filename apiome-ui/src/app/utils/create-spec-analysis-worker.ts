/**
 * Start the specification worker.
 *
 * On its own so tests can replace it: the bundler needs `import.meta.url` spelled out here, which
 * Jest's CommonJS modules cannot compile (`jest.config.ts` maps this file to a stub).
 *
 * @returns the worker, or null where there are none (server rendering, an old browser).
 */
export function createSpecAnalysisWorker(): Worker | null {
  if (typeof Worker === 'undefined') return null;
  return new Worker(new URL('./spec-analysis.worker.ts', import.meta.url), { type: 'module' });
}
