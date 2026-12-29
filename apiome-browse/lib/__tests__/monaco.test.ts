import { mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, describe, expect, it, vi } from 'vitest';
import monacoPackage from 'monaco-editor/package.json';
import {
  configureSelfHostedMonaco,
  MONACO_VERSION,
  monacoVsPath,
} from '../monaco/selfHostedMonaco';
import { findInNodeModules, monacoAssetRequest, readMonacoAsset } from '../monaco/vendor';

/**
 * RCB-10 (#7589): Monaco is served from Browse itself, never from jsDelivr.
 */

const browseRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const componentsDir = path.join(browseRoot, 'src', 'app', 'components');

const tempDirs: string[] = [];
function tempDir(): string {
  tempDirs.push(mkdtempSync(path.join(os.tmpdir(), 'browse-monaco-')));
  return tempDirs.at(-1)!;
}
afterEach(() => {
  for (const dir of tempDirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe('selfHostedMonaco', () => {
  it('names the installed monaco-editor version', () => {
    expect(MONACO_VERSION).toBe(monacoPackage.version);
  });

  it('builds the vs path under the base path', () => {
    expect(monacoVsPath('0.55.1', '')).toBe('/monaco-editor/0.55.1/vs');
    expect(monacoVsPath('0.55.1', '/browse/')).toBe('/browse/monaco-editor/0.55.1/vs');
  });

  it('points the loader at this site, not the CDN', () => {
    const config = vi.fn();
    configureSelfHostedMonaco({ config }, '/monaco-editor/0.55.1/vs');
    expect(config).toHaveBeenCalledWith({ paths: { vs: '/monaco-editor/0.55.1/vs' } });

    config.mockClear();
    configureSelfHostedMonaco({ config });
    const vs = config.mock.calls[0][0].paths.vs as string;
    expect(vs).toBe(`/monaco-editor/${MONACO_VERSION}/vs`);
    expect(vs).not.toContain('jsdelivr');
  });
});

describe('monacoAssetRequest', () => {
  it('accepts editor files and gives their content type', () => {
    expect(monacoAssetRequest(['loader.js'])).toEqual({
      relative: 'loader.js',
      contentType: 'text/javascript; charset=utf-8',
    });
    expect(monacoAssetRequest(['editor', 'editor.main.css'])).toEqual({
      relative: 'editor/editor.main.css',
      contentType: 'text/css; charset=utf-8',
    });
    expect(monacoAssetRequest(['language', 'json', 'monaco.contribution.js'])).not.toBeNull();
  });

  it('refuses paths that could leave vs/ or are not editor files', () => {
    expect(monacoAssetRequest([])).toBeNull();
    expect(monacoAssetRequest(['..', 'package.json'])).toBeNull();
    expect(monacoAssetRequest(['.', 'loader.js'])).toBeNull();
    expect(monacoAssetRequest(['..%2Floader.js'])).toBeNull();
    expect(monacoAssetRequest(['a/b.js'])).toBeNull();
    expect(monacoAssetRequest(['.hidden.js'])).toBeNull();
    expect(monacoAssetRequest(['README.md'])).toBeNull();
    expect(monacoAssetRequest(['loader'])).toBeNull();
    expect(monacoAssetRequest(['a', 'b', 'c', 'd', 'e.js'])).toBeNull();
  });
});

describe('readMonacoAsset', () => {
  it('reads the loader the CDN used to serve, from node_modules', async () => {
    const found = await readMonacoAsset(MONACO_VERSION, ['loader.js'], browseRoot);
    expect(found?.contentType).toBe('text/javascript; charset=utf-8');
    expect(found!.bytes.length).toBeGreaterThan(0);
  });

  it('serves the editor and its workers', async () => {
    expect(await readMonacoAsset(MONACO_VERSION, ['editor', 'editor.main.js'], browseRoot)).not.toBeNull();
    expect(await readMonacoAsset(MONACO_VERSION, ['editor', 'editor.main.css'], browseRoot)).not.toBeNull();
  });

  it('refuses another version, a refused path and a missing file', async () => {
    expect(await readMonacoAsset('0.0.1', ['loader.js'], browseRoot)).toBeNull();
    expect(await readMonacoAsset(MONACO_VERSION, ['..', '..', 'package.json'], browseRoot)).toBeNull();
    expect(await readMonacoAsset(MONACO_VERSION, ['no-such-file.js'], browseRoot)).toBeNull();
  });

  it('returns null when no node_modules holds the editor', async () => {
    const empty = tempDir();
    expect(await findInNodeModules('monaco-editor/min/vs/loader.js', empty)).toBeNull();
  });

  it('finds the nearest node_modules walking up', async () => {
    const root = tempDir();
    mkdirSync(path.join(root, 'node_modules', 'x'), { recursive: true });
    writeFileSync(path.join(root, 'node_modules', 'x', 'f.js'), '1');
    mkdirSync(path.join(root, 'app', 'sub'), { recursive: true });
    expect(await findInNodeModules('x/f.js', path.join(root, 'app', 'sub'))).toBe(
      path.join(root, 'node_modules', 'x', 'f.js'),
    );
  });
});

describe('Monaco call sites', () => {
  /** Every .ts/.tsx source under `src/app/components`, tests excluded. */
  function sources(dir: string): string[] {
    return readdirSync(dir).flatMap((name) => {
      const full = path.join(dir, name);
      if (statSync(full).isDirectory()) return sources(full);
      return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [full] : [];
    });
  }

  it('load the editor through SelfHostedMonacoEditor, never @monaco-editor/react directly', () => {
    const offenders = sources(componentsDir).filter((file) => {
      if (file.endsWith(path.join('monaco', 'SelfHostedMonacoEditor.tsx'))) return false;
      // Type-only imports (`import type { Monaco }`) load nothing at runtime.
      const code = readFileSync(file, 'utf8').replace(/import\s+type\s+[^;]+;/g, '');
      return /(?:import\s*\(\s*|from\s+)['"]@monaco-editor\/react['"]/.test(code);
    });
    expect(offenders).toEqual([]);
  });

  it('cover the Code view, the Try It body editor and the response viewer, loaded lazily', () => {
    for (const file of ['SpecViewer.tsx', 'tryit/TryItPanel.tsx', 'tryit/ResponseViewer.tsx']) {
      expect(readFileSync(path.join(componentsDir, file), 'utf8')).toMatch(
        /dynamic\(\(\) => import\('\.\.?\/monaco\/SelfHostedMonacoEditor'\), \{\s*ssr: false/,
      );
    }
  });

  it('configure the loader before exporting the editor', () => {
    const code = readFileSync(path.join(componentsDir, 'monaco', 'SelfHostedMonacoEditor.tsx'), 'utf8');
    expect(code).toContain('configureSelfHostedMonaco(loader);');
  });
});
