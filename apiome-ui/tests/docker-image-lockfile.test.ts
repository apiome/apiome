/**
 * @jest-environment node
 */
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';

// REL-3 (#8083): the apiome-ui image installs from the root yarn.lock with Yarn 4 (the same install
// as apiome-browse, RCB-41), where it used to run `npm install` against package.json alone and
// resolve fresh versions on every build. Building the image needs Docker, which a unit suite cannot
// assume; these tests pin the contract the Dockerfile, its context rules and the workflow must keep.

const UI_ROOT = path.resolve(__dirname, '..');
const REPO_ROOT = path.resolve(UI_ROOT, '..');

/**
 * Reads a repository file.
 *
 * @param rel - Path relative to the repository root.
 * @returns The file's text.
 */
const read = (rel: string): string => readFileSync(path.join(REPO_ROOT, rel), 'utf8');

const dockerfile = read('apiome-ui/Dockerfile');
const dockerignore = read('apiome-ui/Dockerfile.dockerignore');
const workflow = read('.github/workflows/apiome-ui-publish.yml');
const compose = read('apiome-ui/docker-compose.yml');
const rootManifest = JSON.parse(read('package.json')) as {
  workspaces: string[];
  packageManager: string;
};

/** The Dockerfile's instructions with comments dropped, so prose cannot satisfy an assertion. */
const instructions = dockerfile
  .split('\n')
  .filter((line) => !line.trimStart().startsWith('#'))
  .join('\n');

/**
 * The package names yarn.lock has an entry for (`"next@npm:^16.5.3":` → `next`).
 *
 * @param lock - Contents of yarn.lock.
 * @returns Every package name that opens a lockfile entry.
 */
function lockedNames(lock: string): Set<string> {
  const names = new Set<string>();
  for (const match of lock.matchAll(/^"?((?:@[^@/"\s]+\/)?[^@"\s]+)@/gm)) names.add(match[1]);
  return names;
}

describe('apiome-ui image install', () => {
  it('uses the Yarn version the root package.json pins, through corepack', () => {
    const yarn = rootManifest.packageManager; // e.g. yarn@4.12.0
    expect(yarn).toMatch(/^yarn@4\./);
    expect(instructions).toContain(`corepack prepare ${yarn} --activate`);
  });

  it('never runs npm install or a lockfile-less yarn install', () => {
    expect(instructions).not.toMatch(/npm (install|i|ci)\b(?! -g corepack@)/);
    expect(instructions).not.toContain('--legacy-peer-deps');
    expect(instructions).not.toMatch(/^\s*RUN\s+yarn install\s*$/m);
  });

  it('copies the root manifest, lockfile and Yarn config', () => {
    expect(instructions).toMatch(/^COPY package\.json yarn\.lock \.yarnrc\.yml \.\/$/m);
  });

  it('copies every workspace manifest, so Yarn can validate the lockfile', () => {
    for (const workspace of rootManifest.workspaces) {
      expect(instructions).toContain(`COPY ${workspace}/package.json ${workspace}/`);
    }
  });

  it('fails the build when yarn.lock would change, then installs only apiome-ui', () => {
    const gate = instructions.indexOf('yarn install --mode=update-lockfile');
    const focus = instructions.indexOf('yarn workspaces focus apiome-ui');
    expect(gate).toBeGreaterThan(-1);
    expect(instructions).toContain('cmp -s yarn.lock /tmp/yarn.lock.committed');
    expect(focus).toBeGreaterThan(gate);
  });

  it('builds on top of the installed workspace and ships the standalone output', () => {
    expect(instructions).toMatch(/^FROM deps AS builder$/m);
    expect(instructions).toContain('COPY apiome-ui/ /app/apiome-ui/');
    expect(instructions).toContain('COPY --from=builder --chown=nextjs:nodejs /app/apiome-ui/.next/standalone ./');
  });
});

describe('apiome-ui image context', () => {
  it('sends the root manifest, lockfile, Yarn config and every workspace manifest', () => {
    const allowed = new Set(
      dockerignore
        .split('\n')
        .filter((line) => line.startsWith('!'))
        .map((line) => line.slice(1).trim()),
    );
    for (const file of ['package.json', 'yarn.lock', '.yarnrc.yml']) {
      expect(allowed).toContain(file);
    }
    for (const workspace of rootManifest.workspaces) {
      if (workspace === 'apiome-ui') continue; // apiome-ui/** is sent whole
      expect(allowed).toContain(`${workspace}/package.json`);
    }
    expect(allowed).toContain('apiome-ui/**');
  });

  it('keeps local dependencies and build output out of the context', () => {
    expect(dockerignore).toMatch(/^apiome-ui\/node_modules$/m);
    expect(dockerignore).toMatch(/^apiome-ui\/\.next$/m);
  });

  it("sends public/WHATS_NEW.md, which What's new reads, by leaving out only the notes at the root", () => {
    expect(existsSync(path.join(REPO_ROOT, 'apiome-ui/public/WHATS_NEW.md'))).toBe(true);
    const rules = dockerignore.split('\n').filter((line: string) => line && !line.startsWith('#'));
    expect(rules.filter((rule: string) => rule.endsWith('.md'))).toEqual(['apiome-ui/*.md']);
  });

  it('is built from the repository root by every caller', () => {
    expect(workflow).toMatch(/context: \.\n\s+file: apiome-ui\/Dockerfile/);
    expect(compose).toMatch(/context: \.\.\n\s+dockerfile: apiome-ui\/Dockerfile/);
  });
});

describe('apiome-ui lockfile', () => {
  it('locks every direct dependency in the root yarn.lock', () => {
    const manifest = JSON.parse(read('apiome-ui/package.json')) as {
      dependencies: Record<string, string>;
      devDependencies: Record<string, string>;
    };
    const locked = lockedNames(read('yarn.lock'));
    for (const name of Object.keys({ ...manifest.dependencies, ...manifest.devDependencies })) {
      expect(locked.has(name)).toBe(true);
    }
    expect(read('yarn.lock')).toContain('"apiome-ui@workspace:apiome-ui"');
  });

  it('pins nothing with npm overrides, which Yarn ignores', () => {
    const manifest = JSON.parse(read('apiome-ui/package.json')) as { overrides?: unknown };
    expect(manifest.overrides).toBeUndefined();
  });
});

describe('apiome-ui publish workflow', () => {
  it('checks the built image against yarn.lock before pushing it', () => {
    const check = workflow.indexOf('image-lockfile-check.mjs compare');
    const push = workflow.indexOf('docker-push-with-retry.sh');
    expect(workflow).toContain('--input-type=module - list /app/node_modules');
    expect(check).toBeGreaterThan(-1);
    expect(check).toBeLessThan(push);
  });

  it('runs when the root lockfile changes', () => {
    expect(workflow).toContain("- 'yarn.lock'");
  });
});
