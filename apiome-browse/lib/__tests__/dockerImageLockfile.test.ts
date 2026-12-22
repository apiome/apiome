import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';

import { parseYarnLock } from '../../scripts/image-lockfile-check.mjs';

// RCB-41 (#7620): the apiome-browse image installs from the root yarn.lock with Yarn 4, on a base
// image pinned to a Node major and a digest, and CI checks the result against the lockfile. Building
// the image needs Docker, which a unit suite cannot assume; these tests pin the contract the
// Dockerfile, its context rules and the workflow must keep.

const BROWSE_ROOT = path.resolve(__dirname, '..', '..');
const REPO_ROOT = path.resolve(BROWSE_ROOT, '..');

const read = (rel: string) => readFileSync(path.join(REPO_ROOT, rel), 'utf8');
const dockerfile = read('apiome-browse/Dockerfile');
const dockerignore = read('apiome-browse/Dockerfile.dockerignore');
const workflow = read('.github/workflows/apiome-browse.yml');
const rootManifest = JSON.parse(read('package.json')) as {
  workspaces: string[];
  packageManager: string;
};

/** The Dockerfile's instructions with comments dropped, so prose cannot satisfy an assertion. */
const instructions = dockerfile
  .split('\n')
  .filter((line) => !line.trimStart().startsWith('#'))
  .join('\n');

describe('apiome-browse image base', () => {
  const froms = [...instructions.matchAll(/^FROM\s+(?:--platform=\S+\s+)?(\S+)/gm)].map((m) => m[1]);

  it('has three stages', () => {
    expect(froms).toHaveLength(3);
  });

  it('pins every stage to a Node major and a digest', () => {
    for (const image of froms) {
      expect(image).toMatch(/^node:\d+-alpine@sha256:[0-9a-f]{64}$/);
    }
  });

  it('uses the same base in every stage', () => {
    expect(new Set(froms).size).toBe(1);
  });
});

describe('apiome-browse image install', () => {
  it('uses the Yarn version the root package.json pins, through corepack', () => {
    const yarn = rootManifest.packageManager; // e.g. yarn@4.12.0
    expect(yarn).toMatch(/^yarn@4\./);
    expect(instructions).toContain(`corepack prepare ${yarn} --activate`);
  });

  it('never installs Yarn classic or runs npm or a lockfile-less yarn install', () => {
    expect(instructions).not.toMatch(/yarn@1\./);
    expect(instructions).not.toMatch(/npm (install|i|ci)\b(?! -g corepack@)/);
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

  it('fails the build when yarn.lock would change, then installs only apiome-browse', () => {
    const gate = instructions.indexOf('yarn install --mode=update-lockfile');
    const focus = instructions.indexOf('yarn workspaces focus apiome-browse');
    expect(gate).toBeGreaterThan(-1);
    expect(instructions).toContain('cmp -s yarn.lock /tmp/yarn.lock.committed');
    expect(focus).toBeGreaterThan(gate);
  });

  it('ships the root node_modules the focused install produced', () => {
    expect(instructions).toContain('COPY --from=deps /app/node_modules /app/node_modules');
    expect(instructions).toContain('COPY --from=builder /app/node_modules /app/node_modules');
    expect(instructions).toContain('CMD ["node", "/app/node_modules/next/dist/bin/next", "start"');
  });
});

describe('apiome-browse image context', () => {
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
      if (workspace === 'apiome-browse') continue; // apiome-browse/** is sent whole
      expect(allowed).toContain(`${workspace}/package.json`);
    }
    expect(allowed).toContain('apiome-browse/**');
  });
});

describe('apiome-browse lockfiles', () => {
  it('has no npm lockfile beside the Yarn workspace', () => {
    expect(existsSync(path.join(BROWSE_ROOT, 'package-lock.json'))).toBe(false);
  });

  it('is locked by the root yarn.lock, which pins every direct dependency', () => {
    const manifest = JSON.parse(read('apiome-browse/package.json')) as {
      dependencies: Record<string, string>;
      devDependencies: Record<string, string>;
    };
    const locked = parseYarnLock(read('yarn.lock'));
    for (const name of Object.keys({ ...manifest.dependencies, ...manifest.devDependencies })) {
      expect(locked.has(name), `${name} in yarn.lock`).toBe(true);
    }
    expect(read('yarn.lock')).toContain('"apiome-browse@workspace:apiome-browse"');
  });
});

describe('apiome-browse workflow', () => {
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
