/**
 * One detector for the text formats (IDL sources) the importer reads: GraphQL SDL, Protocol
 * Buffers and Apache Thrift.
 *
 * The Import wizard's analysis (`openapi-analyzer.ts`), the spec parser (`openapi-import.ts`) and
 * URL import (`url-import.ts`) each used to ask `isGraphQL`, `isProtobuf` and `isThrift` in an
 * order of their own. Those checks overlap (all three formats have `enum Name {`; Thrift and
 * GraphQL both have `union`), so the same file could be analysed as Protobuf and then imported as
 * GraphQL. {@link detectTextFormat} is the only place that decides, so every step agrees.
 */

import { looksLikeStructuredDocument } from './document-markers';

/** A text (non-JSON, non-YAML) format the importer converts. */
export type TextFormat = 'graphql' | 'protobuf' | 'thrift';

/**
 * Blank out comments and string literals, so that a keyword in prose (a GraphQL description that
 * says "the message type", a Thrift comment that says "struct") is never read as a definition.
 *
 * `#`, `//` and block comments, `"…"`, `'…'` and GraphQL `"""…"""` block strings are each replaced
 * by a space; line breaks are kept so that line-anchored checks still work.
 *
 * @param text - The raw source.
 * @returns The source with comments and strings blanked.
 */
function blankCommentsAndStrings(text: string): string {
  let out = '';
  let i = 0;
  const length = text.length;
  /** Append the line breaks of a skipped span, so line numbers and anchors survive. */
  const keepLineBreaks = (from: number, to: number) => {
    out += ' ';
    for (let k = from; k < to; k++) {
      if (text[k] === '\n') out += '\n';
    }
  };
  while (i < length) {
    const c = text[i];
    if (c === '"' && text.startsWith('"""', i)) {
      const end = text.indexOf('"""', i + 3);
      const stop = end === -1 ? length : end + 3;
      keepLineBreaks(i, stop);
      i = stop;
    } else if (c === '"' || c === "'") {
      let j = i + 1;
      while (j < length && text[j] !== c && text[j] !== '\n') {
        if (text[j] === '\\') j++;
        j++;
      }
      out += ' ';
      i = Math.min(j + 1, length);
    } else if (c === '/' && text[i + 1] === '*') {
      const end = text.indexOf('*/', i + 2);
      const stop = end === -1 ? length : end + 2;
      keepLineBreaks(i, stop);
      i = stop;
    } else if (c === '#' || (c === '/' && text[i + 1] === '/')) {
      const end = text.indexOf('\n', i);
      out += ' ';
      i = end === -1 ? length : end;
    } else {
      out += c;
      i++;
    }
  }
  return out;
}

/** Constructs only a .proto file has. */
const PROTOBUF_MARKERS = [
  /\bmessage\s+\w+\s*\{/,
  /\brpc\s+\w+\s*\(/,
  /^\s*package\s+[\w.]+\s*;/m,
  /^\s*option\s+[\w.()]+\s*=/m,
];

/** Constructs only a Thrift IDL file has. */
const THRIFT_MARKERS = [
  /\b(?:struct|exception)\s+\w+\s*(?:xsd_all\s*)?\{/,
  /\bunion\s+\w+\s*\{/,
  /^\s*typedef\s+\S+/m,
  /^\s*namespace\s+(?:\*|[A-Za-z_][\w.]*)\s+[A-Za-z_][\w.]*\s*;?\s*$/m,
  /^\s*const\s+[\w.<>, ]+\s+\w+\s*=/m,
  /\bservice\s+\w+\s*(?:extends\s+[\w.]+\s*)?\{/,
];

/** Constructs only GraphQL SDL has. */
const GRAPHQL_MARKERS = [
  /^\s*(?:extend\s+)?(?:type|input|interface)\s+\w+[^{};=]*\{/m,
  // A type with no body (`type Query`, later extended).
  /^\s*(?:type|input|interface)\s+\w+(?:\s+implements\s+[\w\s&,]+?)?\s*(?:@\w+.*)?$/m,
  /^\s*(?:extend\s+)?scalar\s+\w+/m,
  /^\s*(?:extend\s+)?union\s+\w+[^{};=]*=/m,
  /^\s*(?:extend\s+)?schema\b[^{};=]*\{/m,
  /^\s*directive\s+@\w+/m,
  /^\s*extend\s+enum\s+\w+/m,
];

/**
 * Classify a file whose only definitions are `enum Name { … }` blocks, by how its values are
 * written: `NAME = 1;` is Protobuf, `NAME = 1,` or `NAME,` is Thrift, bare names are GraphQL.
 *
 * @param code - The source with comments and strings blanked.
 * @returns The format, or `null` when the text has no enum block.
 */
function classifyEnumOnly(code: string): TextFormat | null {
  const match = /\benum\s+\w+[^{};]*\{([^{}]*)\}/.exec(code);
  if (!match) return null;
  const body = match[1];
  if (/=\s*-?\w+\s*(?:\[[^\]]*\]\s*)?;/.test(body)) return 'protobuf';
  if (/=\s*-?\w+/.test(body) || body.includes(',')) return 'thrift';
  // `enum Empty {}` is valid in Protobuf and Thrift, not in GraphQL (which needs a value).
  if (!body.trim()) return 'protobuf';
  return 'graphql';
}

/**
 * Decide which text format a document is in.
 *
 * A JSON or YAML document is none of them. Otherwise the first rule that applies wins:
 *
 * 1. a `syntax = "proto2|proto3";` line → Protobuf;
 * 2. a construct only one format has (`message X {` or `rpc`; `struct X {`, `typedef`,
 *    `namespace py x`; `type X {`, `scalar X`, `union X = …`, `directive @x`). When constructs of
 *    several formats are present, the format with the most distinct ones wins, and a tie goes to
 *    Protobuf, then Thrift, then GraphQL;
 * 3. a file with only `enum` blocks is classified by how the values are written (see
 *    {@link classifyEnumOnly}).
 *
 * @param content - The raw document text.
 * @returns The format, or `null` when the text is JSON, YAML or none of the three.
 */
export function detectTextFormat(content: string | null | undefined): TextFormat | null {
  if (!content || typeof content !== 'string') return null;
  const trimmed = content.trim();
  if (!trimmed || looksLikeStructuredDocument(trimmed)) return null;

  const code = blankCommentsAndStrings(trimmed);
  // The syntax line's value is a string, so it is checked on the raw text.
  if (/^\s*syntax\s*=\s*["']proto[23]["']\s*;/m.test(trimmed) && /^\s*syntax\s*=/m.test(code)) return 'protobuf';
  if (/^\s*edition\s*=\s*["']\d{4}["']\s*;/m.test(trimmed) && /^\s*edition\s*=/m.test(code)) return 'protobuf';
  // Thrift `include "file.thrift"`: the path is a string, so check the raw text too.
  const hasThriftInclude = /^[ \t]*include\s+["'][^"'\n]+["']/m.test(trimmed) && /^[ \t]*include\s/m.test(code);

  const count = (markers: RegExp[]) => markers.filter((marker) => marker.test(code)).length;
  const scores: Array<[TextFormat, number]> = [
    ['protobuf', count(PROTOBUF_MARKERS)],
    ['thrift', count(THRIFT_MARKERS) + (hasThriftInclude ? 1 : 0)],
    ['graphql', count(GRAPHQL_MARKERS)],
  ];
  const best = Math.max(...scores.map(([, score]) => score));
  if (best > 0) {
    // `scores` is in tie-break order: the first format with the best score wins.
    return scores.find(([, score]) => score === best)![0];
  }

  return classifyEnumOnly(code);
}
