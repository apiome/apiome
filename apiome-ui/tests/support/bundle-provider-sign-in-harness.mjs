/**
 * Bundle `provider-sign-in-harness.ts` for `provider-sign-in-real-handler.test.ts` (#8251).
 *
 * Usage: node bundle-provider-sign-in-harness.mjs <output.mjs>
 */
import { fileURLToPath } from 'node:url';
import { build } from 'esbuild';

/** Modules that open the database or read a Next.js request; the harness injects its own. */
const STUBBED = /(resolution-store|oauth-link-intent|db\/db|db\/helper)$/;

await build({
  entryPoints: [fileURLToPath(new URL('./provider-sign-in-harness.ts', import.meta.url))],
  outfile: process.argv[2],
  bundle: true,
  platform: 'node',
  format: 'esm',
  logLevel: 'error',
  // Better Auth itself is loaded as installed, so the output must lie where Node finds node_modules.
  packages: 'external',
  plugins: [
    {
      name: 'stub-app-services',
      setup(context) {
        context.onResolve({ filter: STUBBED }, (args) =>
          args.path.startsWith('.') ? { path: args.path, namespace: 'stub' } : undefined
        );
        context.onLoad({ filter: /.*/, namespace: 'stub' }, () => ({ contents: 'module.exports = {};' }));
      },
    },
  ],
});
