/**
 * The text of a browsed spec as the version page's Code view, copy and download show it
 * (RCB-31, #7610).
 *
 * Serialising a multi-megabyte spec costs tens of milliseconds as JSON and far more as YAML, so
 * the viewer must not do it on every render. This module keeps that work out of the render path:
 *
 * - {@link createSpecTextCache} serialises a spec once per (spec, format) pair and hands back the
 *   same text until either changes.
 * - The `yaml` library is loaded on demand ({@link loadYaml}), so it stays out of the version
 *   page's initial bundle and is fetched only when the YAML view, a YAML copy or download needs it.
 * - {@link countLines} counts lines without splitting the whole string into an array.
 */

/** The text formats the Code view offers. */
export type SpecTextFormat = 'json' | 'yaml';

/** The part of the `yaml` module this file uses. */
export interface YamlModule {
  stringify: (value: unknown) => string;
}

/** Loads the `yaml` module; replaceable in tests. */
export type YamlLoader = () => Promise<YamlModule>;

/**
 * Loads `yaml` on demand, as its own chunk.
 *
 * @returns The module's default export, which carries `stringify`.
 */
export const loadYaml: YamlLoader = async () => (await import('yaml')).default;

/**
 * Serialises a spec to the given format.
 *
 * @param spec - The parsed spec. A falsy value gives the empty string, as the viewer showed before.
 * @param format - `json` (two-space indent) or `yaml`.
 * @param load - Loads the `yaml` module; called only for `yaml`. Defaults to {@link loadYaml}.
 * @returns The spec's text.
 */
export async function serialiseSpec(
  spec: unknown,
  format: SpecTextFormat,
  load: YamlLoader = loadYaml
): Promise<string> {
  if (!spec) return '';
  if (format === 'json') return JSON.stringify(spec, null, 2);
  const yaml = await load();
  return yaml.stringify(spec);
}

/**
 * Counts the lines in a text the way `text.split('\n').length` does, without allocating the
 * array: one more than the number of newlines, so the empty string has one line.
 *
 * @param text - The text to count.
 * @returns The number of lines.
 */
export function countLines(text: string): number {
  let lines = 1;
  let at = text.indexOf('\n');
  while (at !== -1) {
    lines += 1;
    at = text.indexOf('\n', at + 1);
  }
  return lines;
}

/** A spec's serialised text, with its line count. */
export interface SpecText {
  /** The spec the text was made from (compared by identity). */
  spec: unknown;
  /** The format the text is in. */
  format: SpecTextFormat;
  /** The serialised text. */
  text: string;
  /** The text's line count, from {@link countLines}. */
  lineCount: number;
}

/**
 * Memoises {@link serialiseSpec} on the last (spec, format) pair it was asked for.
 *
 * A spec is compared by identity: the viewer replaces the object when it loads a new one and never
 * mutates it. Concurrent requests for the same pair share one serialisation. A failed
 * serialisation is not kept, so the next request tries again.
 *
 * @param load - Loads the `yaml` module. Defaults to {@link loadYaml}.
 * @returns `get(spec, format)`, resolving to the pair's {@link SpecText}.
 */
export function createSpecTextCache(load: YamlLoader = loadYaml) {
  let last: { spec: unknown; format: SpecTextFormat; result: Promise<SpecText> } | null = null;

  return function get(spec: unknown, format: SpecTextFormat): Promise<SpecText> {
    if (last && last.spec === spec && last.format === format) return last.result;
    const result = serialiseSpec(spec, format, load).then((text) => ({
      spec,
      format,
      text,
      lineCount: countLines(text),
    }));
    const entry = { spec, format, result };
    last = entry;
    result.catch(() => {
      if (last === entry) last = null;
    });
    return result;
  };
}
