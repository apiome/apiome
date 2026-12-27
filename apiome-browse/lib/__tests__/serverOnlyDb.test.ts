/**
 * RCB-12 (#7591): the `lib/db` modules are server-only, and none of them is a Server Action module.
 *
 * `'use server'` does not mean "runs on the server": it makes every export callable by a POST from
 * the browser as soon as a client component imports one. `import 'server-only'` is the marker that
 * fails the build instead.
 */

import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ESLint } from 'eslint';
import { describe, expect, it } from 'vitest';

const APP_DIR = fileURLToPath(new URL('../../', import.meta.url));
const DB_DIR = path.join(APP_DIR, 'lib', 'db');

/** SQL text only, shared with modules that client components import too (`lib/cardFacts.ts`). */
const SHARED_WITH_CLIENT = ['gates.ts'];

const USE_SERVER = /^\s*(['"])use server\1/m;
const SERVER_ONLY = /^import 'server-only';$/m;
const ANY_IMPORT = /^\s*import\b/m;

const modules = readdirSync(DB_DIR).filter((name) => name.endsWith('.ts'));

/** The source of one `lib/db` module. */
function source(name: string): string {
  return readFileSync(path.join(DB_DIR, name), 'utf8');
}

describe('lib/db modules', () => {
  it.each(modules)('%s is not a Server Action module', (name) => {
    expect(source(name)).not.toMatch(USE_SERVER);
  });

  it.each(modules.filter((name) => !SHARED_WITH_CLIENT.includes(name)))('%s imports server-only', (name) => {
    expect(source(name)).toMatch(SERVER_ONLY);
  });

  it.each(SHARED_WITH_CLIENT)('%s, which client modules share, imports nothing', (name) => {
    expect(source(name)).not.toMatch(ANY_IMPORT);
  });
});

describe('the lint rule for lib/db', () => {
  const eslint = new ESLint({ cwd: APP_DIR });

  /** The `no-restricted-syntax` messages the project's own ESLint config gives for a file. */
  async function restrictedSyntax(code: string, file: string): Promise<string[]> {
    const [result] = await eslint.lintText(code, { filePath: path.join(APP_DIR, file) });
    return result.messages.filter((m) => m.ruleId === 'no-restricted-syntax').map((m) => m.message);
  }

  it("rejects 'use server' at the top of a module and inside a function", async () => {
    const top = await restrictedSyntax("'use server';\nexport async function read() {}\n", 'lib/db/example.ts');
    const inline = await restrictedSyntax("export async function read() {\n  'use server';\n}\n", 'lib/db/example.ts');
    expect(top).toEqual([expect.stringContaining('server-only')]);
    expect(inline).toEqual(top);
  }, 30_000);

  it('keeps the base-path rule in lib/db, and allows Server Actions elsewhere', async () => {
    const fetchCall = "export const load = () => fetch('/api/try-it');\n";
    expect(await restrictedSyntax(fetchCall, 'lib/db/example.ts')).toEqual([expect.stringContaining('apiPath()')]);
    expect(await restrictedSyntax("'use server';\nexport async function act() {}\n", 'src/app/actions.ts')).toEqual([]);
  }, 30_000);
});
