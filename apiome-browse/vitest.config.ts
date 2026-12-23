import { defineConfig } from 'vitest/config';

// Unit tests for the browse app's pure helpers (no DB, no DOM). Page/Client components are React
// Server/Client components exercised via build + manual verification; the testable logic (sort-mode
// resolution and ORDER BY composition) lives in framework-free modules under lib/. The exception is
// src/**/*.test.tsx: hydration regression tests (#7593) that server-render a component and hydrate it
// in jsdom (`// @vitest-environment jsdom` at the top of the file).
export default defineConfig({
  test: {
    environment: 'node',
    setupFiles: ['./vitest.setup.ts'],
    include: ['lib/**/*.test.ts', 'src/**/*.test.tsx'],
  },
});
