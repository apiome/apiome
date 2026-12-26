import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["test/**/*.test.ts"],
    // Hooks create and drop scratch databases, which can take longer than the default 10 s on a
    // busy shared runner (#8259).
    hookTimeout: 60_000,
  },
});
