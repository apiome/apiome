import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";
import hive from "./eslint-rules/hive.js";
import scopeWording from "./eslint-rules/scope-wording.js";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    // Generated output
    "coverage/**",
    // Import corpus fixtures: deliberately malformed by design, and never app code.
    // Also excluded from tsconfig.json, so `next build` does not type-check them.
    "examples/**",
    // The GraphiQL test-drive bundle (MFX-44.3): built by scripts/build-test-drive-graphiql.mjs,
    // gitignored, minified third-party code.
    "public/test-drive/**",
  ]),
  {
    /*
     * The CI lint gate (RCU-67, #7871): `yarn lint --max-warnings=0` runs on every pull request.
     *
     * Every rule the presets leave at "warn" is raised to "error" here, and a stale
     * `eslint-disable` comment is an error too. Errors that already existed when the gate was
     * switched on are recorded in `eslint-suppressions.json` (ESLint bulk suppressions), so the
     * gate fails only on a *new* violation. Fixing a recorded one makes ESLint report the entry
     * as unused: run `yarn lint --prune-suppressions` and commit the smaller file. Never run
     * `--suppress-all` to make a new violation pass.
     */
    linterOptions: { reportUnusedDisableDirectives: "error" },
    rules: {
      "@typescript-eslint/no-unused-vars": "error",
      "@typescript-eslint/no-unused-expressions": "error",
      "react-hooks/exhaustive-deps": "error",
      "@next/next/no-img-element": "error",
      "import/no-anonymous-default-export": "error",
    },
  },
  {
    /*
     * The `rem` audit's lint backstop (HIVE-1.6, #5279).
     *
     * Scoped to the two trees the audit swept: every user-facing surface of the app.
     * `src/app/utils/**` is deliberately outside it — the PDF exporters there measure in
     * printer points, which is a physical unit by definition.
     *
     * The rule accepts any non-literal value, so the three documented exemptions (Monaco,
     * SVG coordinate systems, react-flow nodes) satisfy it simply by importing their size
     * from the module that owns it.
     */
    files: ["src/app/components/**/*.{ts,tsx}", "src/app/ade/**/*.{ts,tsx}"],
    plugins: { hive },
    rules: { "hive/no-px-typography": "error" },
  },
  {
    /*
     * The native-dialog backstop (HIVE-2.7, #5286).
     *
     * Scoped to the whole of `src` rather than the two design trees: `window.confirm` was
     * last found in the admin console, which is outside them, and the acceptance criterion
     * is that the *app* has none left.
     */
    files: ["src/**/*.{ts,tsx}"],
    plugins: { hive },
    rules: { "hive/no-native-dialog": "error" },
  },
  {
    /*
     * The scope wordlist (SCP-5, #8022): app copy is about APIs, never a data product.
     * Tests and fixtures are outside it.
     */
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["src/**/*.test.{ts,tsx}", "src/**/__tests__/**"],
    plugins: { "scope-wording": scopeWording },
    rules: { "scope-wording/no-data-product-wording": "error" },
  },
]);

export default eslintConfig;
