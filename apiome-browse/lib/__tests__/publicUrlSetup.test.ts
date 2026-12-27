/**
 * The scripts that set Browse up hand it BROWSE_PUBLIC_URL — RCB-9 (#7588). Without it a production
 * Browse refuses portal sign-in, so the parts of `setup.sh` and `build-docker.sh` that write its
 * environment are run here, cut out of the scripts, and their output read.
 */
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

const browseDir = resolve(__dirname, '../..');
const setup = readFileSync(resolve(browseDir, '../setup.sh'), 'utf8');
const buildDocker = readFileSync(join(browseDir, 'build-docker.sh'), 'utf8');

/** The text of `script` from the line starting with `start` up to and including the next `end` line. */
function cut(script: string, start: string, end: string): string {
  const from = script.indexOf(`\n${start}`);
  const to = script.indexOf(`\n${end}\n`, from);
  if (from < 0 || to < 0) throw new Error(`"${start}" … "${end}" is not in the script`);
  return script.slice(from, to + end.length + 2);
}

let dir: string;
beforeEach(() => {
  dir = mkdtempSync(join(tmpdir(), 'browse-setup-'));
});
afterEach(() => rmSync(dir, { recursive: true, force: true }));

/** The BROWSE_PUBLIC_URL line setup.sh writes for the two answers. */
function writtenBySetup(browseUrl: string, basePath: string): string | undefined {
  const script = [
    'set -eo pipefail',
    'ok() { :; }',
    'should_write_file() { return 0; }',
    'write_file() { cat > "$OUT"; }',
    cut(setup, 'format_env_value() {', '}'),
    cut(setup, 'browse_base_path=', 'fi'),
    cut(setup, 'write_browse_env() {', '}'),
    'write_browse_env',
  ].join('\n');
  const out = join(dir, 'env');
  execFileSync('bash', ['-c', script], {
    env: { ...process.env, OUT: out, NEXT_PUBLIC_BROWSE_URL: browseUrl, NEXT_PUBLIC_BASE_PATH: basePath },
  });
  return readFileSync(out, 'utf8').split('\n').find((line) => line.startsWith('BROWSE_PUBLIC_URL='));
}

describe('setup.sh', () => {
  it.each([
    ['https://browse.example.com', '', 'https://browse.example.com'],
    ['https://example.com', '/browse', 'https://example.com/browse'],
    ['https://example.com/', '/browse/', 'https://example.com/browse'],
    ['https://example.com/browse', '/browse', 'https://example.com/browse'],
    ['http://browse', '/browse', 'http://browse/browse'],
  ])('writes the address %s with the base path "%s" as %s', (url, base, expected) => {
    expect(writtenBySetup(url, base)).toBe(`BROWSE_PUBLIC_URL=${expected}`);
  });
});

describe('build-docker.sh', () => {
  it('passes the variable to the container in the deployment compose file', () => {
    const script = [
      'print_info() { :; }',
      'print_success() { :; }',
      'VERSION=test IMAGE_NAME=apiome-browse TAG=latest',
      cut(buildDocker, 'generate_compose_file() {', '}'),
      'generate_compose_file',
    ].join('\n');
    execFileSync('bash', ['-c', script], { cwd: dir });
    const compose = readFileSync(join(dir, 'docker-compose.deploy-test.yml'), 'utf8');
    expect(compose).toContain('      - BROWSE_PUBLIC_URL=${BROWSE_PUBLIC_URL}\n');
  });
});
