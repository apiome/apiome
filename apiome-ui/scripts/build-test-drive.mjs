#!/usr/bin/env node
/**
 * Build the test-drive bundles the sandboxed Export studio pages load — MFX-44.2, MFX-44.3 (#4368, #4369).
 *
 * - **GraphiQL** (`/test-drive/graphql`): `lib/test-drive/graphiql-app.tsx` (React, GraphiQL, `graphql`,
 *   `@graphql-tools/mock`) becomes `public/test-drive/graphiql/graphiql-test-drive.{js,css}`, and the three
 *   workers of its editor `{editor,json,graphql}.worker.js` beside it.
 * - **ReDoc** (`/test-drive/openapi?viewer=redoc`): Redoc ships as an ES module only. The page has an opaque
 *   origin, where a module loads only with CORS headers, so it becomes a plain script here
 *   (`public/test-drive/redoc/redoc.js`), which sets `window.Redoc`.
 *
 * The output is generated, not committed (see `.gitignore`); `yarn build`, `scripts/run.sh dev` and the test
 * stack run this first.
 *
 * Usage: node scripts/build-test-drive.mjs
 */

import { createRequire } from 'node:module';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { build } from 'esbuild';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const OUT = path.join(ROOT, 'public/test-drive');
const require = createRequire(path.join(ROOT, 'package.json'));

/** What every bundle shares. */
const common = {
  bundle: true,
  format: 'iife',
  platform: 'browser',
  target: ['es2020'],
  minify: true,
  legalComments: 'linked',
  define: { 'process.env.NODE_ENV': '"production"' },
  logLevel: 'warning',
};

await build({
  ...common,
  entryPoints: { 'graphiql-test-drive': path.join(ROOT, 'lib/test-drive/graphiql-app.tsx') },
  outdir: path.join(OUT, 'graphiql'),
  jsx: 'automatic',
  // GraphiQL's stylesheet embeds its fonts and icons; keep them inline (the page allows data: URLs).
  loader: { '.woff': 'dataurl', '.woff2': 'dataurl', '.ttf': 'dataurl', '.svg': 'dataurl', '.png': 'dataurl' },
});

// GraphiQL's editor has its own Monaco version, so the workers are resolved from GraphiQL's package.
const graphiqlReact = path.dirname(require.resolve('@graphiql/react/package.json'));
const WORKERS = {
  editor: 'monaco-editor/editor/editor.worker.js',
  json: 'monaco-editor/languages/features/json/json.worker.js',
  graphql: 'monaco-graphql/esm/graphql.worker.js',
};
for (const [name, module] of Object.entries(WORKERS)) {
  await build({
    ...common,
    stdin: { contents: `import ${JSON.stringify(module)};`, resolveDir: graphiqlReact },
    outfile: path.join(OUT, 'graphiql', `${name}.worker.js`),
  });
}

await build({
  ...common,
  stdin: { contents: "export { init } from 'redoc/bundles/redoc.standalone.js';", resolveDir: ROOT },
  globalName: 'Redoc',
  outfile: path.join(OUT, 'redoc', 'redoc.js'),
});

console.log('Built public/test-drive/{graphiql,redoc}');
