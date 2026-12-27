import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

/**
 * RCB-13 (#7592): Next prefixes only `<Link>` and the router with `basePath`, so a root-relative
 * `fetch('/api/…')` 404s when Browse is hosted under `NEXT_PUBLIC_BASE_PATH`. Build the URL with
 * `apiPath()` / `withBasePath()` from `lib/basePath.ts` instead. (`\u002F` is `/`: esquery regexes
 * cannot contain a literal slash.)
 */
export const BARE_API_FETCH_MESSAGE =
  "Root-relative fetch of an /api/ route ignores NEXT_PUBLIC_BASE_PATH: use apiPath() from lib/basePath.ts.";

export const basePathRules = {
  "no-restricted-syntax": [
    "error",
    {
      selector: "CallExpression[callee.name='fetch'][arguments.0.type='Literal'][arguments.0.value=/^\\u002Fapi\\u002F/]",
      message: BARE_API_FETCH_MESSAGE,
    },
    {
      selector:
        "CallExpression[callee.name='fetch'][arguments.0.type='TemplateLiteral'][arguments.0.quasis.0.value.raw=/^\\u002Fapi\\u002F/]",
      message: BARE_API_FETCH_MESSAGE,
    },
  ],
};

/**
 * RCB-12 (#7591): `'use server'` turns every export of a module into a Server Action, which the browser
 * can call with any arguments. A database module says `import 'server-only'` instead. A later
 * `no-restricted-syntax` replaces an earlier one, so the base-path selectors are repeated here.
 */
export const USE_SERVER_IN_DB_MESSAGE =
  "'use server' makes these functions callable from the browser: use import 'server-only' in lib/db.";

export const dbModuleRules = {
  "no-restricted-syntax": [
    ...basePathRules["no-restricted-syntax"],
    { selector: "ExpressionStatement[directive='use server']", message: USE_SERVER_IN_DB_MESSAGE },
  ],
};

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  { files: ["**/*.{js,jsx,mjs,ts,tsx}"], rules: basePathRules },
  { files: ["lib/db/**/*.{js,jsx,mjs,ts,tsx}"], rules: dbModuleRules },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
    // Generated and one-off scripts
    "coverage/**",
    "convert-mui-to-radix.js",
  ]),
]);

export default eslintConfig;
