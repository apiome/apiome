import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import YAML from 'yaml';
import { describe, expect, it, vi } from 'vitest';
import { countLines, createSpecTextCache, loadYaml, serialiseSpec, type YamlLoader } from '../specText';

/** A small spec; the cache compares specs by identity, so tests reuse or copy it on purpose. */
const spec = { openapi: '3.1.0', info: { title: 'Pets', version: '1.0.0' }, paths: { '/pets': { get: {} } } };

/** A yaml loader that counts its calls and serialises with the real library. */
const countingLoader = () => vi.fn<YamlLoader>(async () => YAML);

const viewerSource = readFileSync(join(__dirname, '../../../src/app/components/SpecViewer.tsx'), 'utf8');

describe('the spec viewer (RCB-31, #7610)', () => {
  it('does not import yaml statically, so it stays out of the version page bundle', () => {
    expect(viewerSource).not.toMatch(/^import\s[^;]*from\s+['"]yaml['"]/m);
  });

  it('does not serialise the spec or split its text in the render body', () => {
    expect(viewerSource).not.toContain('JSON.stringify(spec');
    expect(viewerSource).not.toContain('YAML.stringify');
    expect(viewerSource).not.toContain(".split('\\n')");
  });
});

describe('serialiseSpec', () => {
  it('writes JSON with a two-space indent, without loading yaml', async () => {
    const load = countingLoader();
    expect(await serialiseSpec(spec, 'json', load)).toBe(JSON.stringify(spec, null, 2));
    expect(load).not.toHaveBeenCalled();
  });

  it('loads yaml only for YAML', async () => {
    const load = countingLoader();
    expect(await serialiseSpec(spec, 'yaml', load)).toBe(YAML.stringify(spec));
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('gives the empty string for no spec', async () => {
    const load = countingLoader();
    expect(await serialiseSpec(null, 'yaml', load)).toBe('');
    expect(load).not.toHaveBeenCalled();
  });

  it('loads the real yaml module on demand', async () => {
    expect(await serialiseSpec(spec, 'yaml', loadYaml)).toBe(YAML.stringify(spec));
  });
});

describe('countLines', () => {
  it.each(['', 'one', 'one\n', 'a\nb\nc', '\n\n\n', JSON.stringify(spec, null, 2)])(
    'matches split("\\n").length for %j',
    (text) => {
      expect(countLines(text)).toBe(text.split('\n').length);
    }
  );
});

describe('createSpecTextCache', () => {
  it('serialises once per spec and format, however often it is asked', async () => {
    const stringify = vi.spyOn(JSON, 'stringify');
    const get = createSpecTextCache(countingLoader());
    const first = await get(spec, 'json');
    for (let i = 0; i < 5; i += 1) expect(await get(spec, 'json')).toBe(first);
    expect(stringify).toHaveBeenCalledTimes(1);
    expect(first.lineCount).toBe(first.text.split('\n').length);
    stringify.mockRestore();
  });

  it('serialises again when the format or the spec changes', async () => {
    const load = countingLoader();
    const get = createSpecTextCache(load);
    const json = await get(spec, 'json');
    const yaml = await get(spec, 'yaml');
    expect(yaml.text).toBe(YAML.stringify(spec));
    expect(yaml.format).toBe('yaml');
    const other = await get({ ...spec }, 'json');
    expect(other).not.toBe(json);
    expect(other.text).toBe(json.text);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('shares one serialisation between concurrent requests', async () => {
    const load = countingLoader();
    const get = createSpecTextCache(load);
    const [a, b] = await Promise.all([get(spec, 'yaml'), get(spec, 'yaml')]);
    expect(a).toBe(b);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('forgets a failed serialisation, so the next request tries again', async () => {
    const load = vi
      .fn<YamlLoader>()
      .mockRejectedValueOnce(new Error('chunk failed'))
      .mockResolvedValue(YAML);
    const get = createSpecTextCache(load);
    await expect(get(spec, 'yaml')).rejects.toThrow('chunk failed');
    expect((await get(spec, 'yaml')).text).toBe(YAML.stringify(spec));
    expect(load).toHaveBeenCalledTimes(2);
  });
});
