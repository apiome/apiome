import { createRequire } from 'node:module';
import path from 'node:path';
import { defineConfig } from 'vitest/config';

// `server-only` throws unless it is resolved as a React Server Component's import, which Next does and
// Vitest does not: the tests get the package's own empty module instead (RCB-12, #7591).
const serverOnlyDir = path.dirname(createRequire(import.meta.url).resolve('server-only'));

// Unit tests for the browse app's pure helpers (no DB, no DOM). Page/Client components are React
// Server/Client components exercised via build + manual verification; the testable logic (sort-mode
// resolution and ORDER BY composition) lives in framework-free modules under lib/. The exception is
// src/**/*.test.tsx: hydration regression tests (#7593) that server-render a component and hydrate it
// in jsdom (`// @vitest-environment jsdom` at the top of the file).
export default defineConfig({
  resolve: { alias: { 'server-only': path.join(serverOnlyDir, 'empty.js') } },
  test: {
    environment: 'node',
    setupFiles: ['./vitest.setup.ts'],
    include: ['lib/**/*.test.ts', 'src/**/*.test.tsx'],
  },
});
