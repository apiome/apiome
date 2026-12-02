/**
 * The payload side of **Check a payload** — SCT-6.2 (#7404): everything the page does to what the
 * user typed, pasted or uploaded before it goes to the check call. Pure, and nothing here keeps a
 * payload: each function takes text and returns a value.
 *
 * - {@link lintJson} and {@link locatePointer} read JSON text by position, so a body editor can say
 *   where the text stops being JSON and where a finding's JSON Pointer sits.
 * - {@link buildExchange} turns the **Request and response** form into one
 *   `apiome.contract.exchange/v1` exchange, or the reasons it cannot.
 * - {@link readPaste} names what a pasted text is (exchange JSON, a HAR capture, raw HTTP or a curl
 *   command), with the same rules apiome-rest detects it by.
 * - {@link readUpload} reads uploaded files into one list of entries: one HAR capture, or one or
 *   more exchange files. {@link filterEntries} and {@link uploadPayload} filter the list and build
 *   what the check sends for the chosen entries.
 *
 * Authority: `docs/mockups/contract-testing/check.html`.
 */

/** The `format` of an exchange document. */
export const EXCHANGE_FORMAT = 'apiome.contract.exchange/v1';

/** The most exchanges one check takes (apiome-rest's limit). */
export const MAX_EXCHANGES = 5000;

/** The largest decoded body an exchange holds: 2 MiB. */
export const MAX_BODY_BYTES = 2 * 1024 * 1024;

/** The largest check request apiome-rest reads: 20 MiB. */
export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;

/** The methods the form's picker offers, in the mockup's order. */
export const FORM_METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'] as const;

/** A JSON object. */
export type Json = Record<string, unknown>;

/** Whether a value is a plain object. */
export function isObject(value: unknown): value is Json {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

// --- JSON by position ---------------------------------------------------------------------------------

/** A place in a text, 1-based. */
export interface TextPosition {
  line: number;
  column: number;
}

/** A span of a text, 1-based; `endColumn` is one past the last character. */
export interface TextRange {
  startLine: number;
  startColumn: number;
  endLine: number;
  endColumn: number;
}

/** Why a text is not JSON, and where. */
export interface JsonProblem extends TextPosition {
  /** One sentence, e.g. `Expected a value`. */
  message: string;
}

/** Thrown by {@link JsonScanner} at the first character that is not JSON. */
class ScanError extends Error {
  constructor(
    message: string,
    readonly offset: number,
  ) {
    super(message);
  }
}

/**
 * A JSON reader that knows where it is. It reads the grammar only — no values are built — and
 * calls `visit` with the path and span of every value, so a pointer can be found without parsing
 * the text into a tree a second time.
 */
class JsonScanner {
  private pos = 0;

  constructor(
    private readonly text: string,
    private readonly visit: (path: readonly string[], start: number, end: number) => boolean | void,
  ) {}

  /** Read the whole text as one JSON value. */
  run(): void {
    this.space();
    this.value([]);
    this.space();
    if (this.pos < this.text.length) throw new ScanError('Unexpected text after the JSON value', this.pos);
  }

  private space(): void {
    while (this.pos < this.text.length && ' \t\r\n'.includes(this.text[this.pos])) this.pos += 1;
  }

  private value(path: readonly string[]): void {
    const start = this.pos;
    const char = this.text[this.pos];
    if (char === undefined) throw new ScanError('The JSON ends before a value', this.pos);
    if (char === '{') this.object(path);
    else if (char === '[') this.array(path);
    else if (char === '"') this.string();
    else if (char === '-' || (char >= '0' && char <= '9')) this.number();
    else if (!['true', 'false', 'null'].some((word) => this.word(word))) throw new ScanError('Expected a value', this.pos);
    this.visit(path, start, this.pos);
  }

  private word(word: string): boolean {
    if (!this.text.startsWith(word, this.pos)) return false;
    this.pos += word.length;
    return true;
  }

  private number(): void {
    const match = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/.exec(this.text.slice(this.pos, this.pos + 400));
    if (!match) throw new ScanError('Not a number', this.pos);
    this.pos += match[0].length;
  }

  private string(): string {
    const start = this.pos;
    this.pos += 1;
    while (this.pos < this.text.length) {
      const char = this.text[this.pos];
      if (char === '"') {
        this.pos += 1;
        try {
          return JSON.parse(this.text.slice(start, this.pos)) as string;
        } catch {
          throw new ScanError('This text has a character that must be escaped', start);
        }
      }
      if (char === '\n') break;
      this.pos += char === '\\' ? 2 : 1;
    }
    throw new ScanError('This text is not closed with a quote', start);
  }

  private object(path: readonly string[]): void {
    this.pos += 1;
    this.space();
    if (this.text[this.pos] === '}') {
      this.pos += 1;
      return;
    }
    for (;;) {
      this.space();
      if (this.text[this.pos] !== '"') throw new ScanError('Expected a property name in quotes', this.pos);
      const key = this.string();
      this.space();
      if (this.text[this.pos] !== ':') throw new ScanError('Expected a colon after the property name', this.pos);
      this.pos += 1;
      this.space();
      this.value([...path, key]);
      this.space();
      const next = this.text[this.pos];
      this.pos += 1;
      if (next === '}') return;
      if (next !== ',') throw new ScanError('Expected a comma or a closing brace', this.pos - 1);
    }
  }

  private array(path: readonly string[]): void {
    this.pos += 1;
    this.space();
    if (this.text[this.pos] === ']') {
      this.pos += 1;
      return;
    }
    for (let index = 0; ; index += 1) {
      this.space();
      this.value([...path, String(index)]);
      this.space();
      const next = this.text[this.pos];
      this.pos += 1;
      if (next === ']') return;
      if (next !== ',') throw new ScanError('Expected a comma or a closing bracket', this.pos - 1);
    }
  }
}

/**
 * The line and column of a character offset.
 *
 * @param text - The text.
 * @param offset - A 0-based offset into it (clamped to its length).
 * @returns The 1-based position.
 */
export function positionAt(text: string, offset: number): TextPosition {
  const before = text.slice(0, Math.max(0, Math.min(offset, text.length)));
  const lastBreak = before.lastIndexOf('\n');
  return { line: before.split('\n').length, column: before.length - lastBreak };
}

/**
 * Say why a text is not JSON.
 *
 * @param text - The body as typed.
 * @returns `null` for JSON (or an empty text, which is no body), else the first problem.
 */
export function lintJson(text: string): JsonProblem | null {
  if (!text.trim()) return null;
  try {
    new JsonScanner(text, () => undefined).run();
    return null;
  } catch (caught) {
    if (!(caught instanceof ScanError)) throw caught;
    return { message: caught.message, ...positionAt(text, caught.offset) };
  }
}

/**
 * Split a JSON Pointer into its tokens.
 *
 * @param pointer - E.g. `/items/0/a~1b`.
 * @returns The decoded tokens (`[]` for the whole document).
 */
export function pointerTokens(pointer: string): string[] {
  if (!pointer || pointer === '/') return [];
  return pointer
    .replace(/^#/, '')
    .split('/')
    .slice(1)
    .map((token) => token.replace(/~1/g, '/').replace(/~0/g, '~'));
}

/**
 * Find where a JSON Pointer sits in a JSON text.
 *
 * A pointer to a value the text does not hold (a missing required property) lands on its nearest
 * parent that is there, so the mark is still on the object the finding is about.
 *
 * @param text - JSON text.
 * @param pointer - A JSON Pointer into the value the text holds.
 * @returns The span of the value (or of its nearest parent), or `null` when the text is not JSON.
 */
export function locatePointer(text: string, pointer: string): TextRange | null {
  const wanted = pointerTokens(pointer);
  let best: { depth: number; start: number; end: number } | null = null;
  try {
    new JsonScanner(text, (path, start, end) => {
      if (path.length > wanted.length || path.some((token, index) => token !== wanted[index])) return;
      if (!best || path.length > best.depth) best = { depth: path.length, start, end };
    }).run();
  } catch {
    return null;
  }
  const found = best as { depth: number; start: number; end: number } | null;
  if (!found) return null;
  const start = positionAt(text, found.start);
  const end = positionAt(text, found.end);
  return { startLine: start.line, startColumn: start.column, endLine: end.line, endColumn: end.column };
}

// --- the Request and response form -----------------------------------------------------------------

/** What the **Request and response** tab holds, as typed. */
export interface ExchangeForm {
  method: string;
  /** An absolute URL, or a path starting with `/` (its query included). */
  url: string;
  /** One `Name: value` per line. */
  requestHeaders: string;
  requestBody: string;
  /** The response's status; empty checks the request only. */
  status: string;
  responseHeaders: string;
  responseBody: string;
}

/** An empty form. */
export const EMPTY_FORM: ExchangeForm = {
  method: 'GET',
  url: '',
  requestHeaders: '',
  requestBody: '',
  status: '',
  responseHeaders: '',
  responseBody: '',
};

/** An operation picked by hand: an operationId, or a method and a path template. */
export type OperationHint = { operationId: string } | { method: string; path: string };

/** A header or query pair of an exchange. */
export interface Pair {
  name: string;
  value: string;
}

/** A header name apiome-rest accepts (an HTTP token). */
const HEADER_NAME = /^[!#$%&'*+.^_`|~0-9A-Za-z-]+$/;

/**
 * Read a headers box: one `Name: value` per line, blank lines skipped.
 *
 * @param text - The box as typed.
 * @param side - `request` or `response`, for the wording of a problem.
 * @returns The pairs in order, and one sentence per line that is not a header.
 */
export function parseHeaders(text: string, side: 'request' | 'response'): { pairs: Pair[]; problems: string[] } {
  const pairs: Pair[] = [];
  const problems: string[] = [];
  text.split(/\r?\n/).forEach((line, index) => {
    if (!line.trim()) return;
    const colon = line.indexOf(':');
    const name = colon < 0 ? '' : line.slice(0, colon).trim();
    if (!HEADER_NAME.test(name)) {
      problems.push(`Line ${index + 1} of the ${side} headers is not “Name: value”.`);
      return;
    }
    pairs.push({ name, value: line.slice(colon + 1).trim() });
  });
  return { pairs, problems };
}

/**
 * The `Content-Type` a list of headers names.
 *
 * @param pairs - The headers.
 * @returns The value of the first `Content-Type`, or `null`.
 */
export function contentTypeOf(pairs: readonly Pair[]): string | null {
  return pairs.find((pair) => pair.name.toLowerCase() === 'content-type')?.value || null;
}

/** Whether a media type is JSON (`application/json`, `application/problem+json`, …). */
export function isJsonMediaType(mediaType: string): boolean {
  return /(^|[/+])json\b/i.test(mediaType.split(';')[0].trim());
}

/**
 * A body box as an exchange body.
 *
 * A body with a JSON `Content-Type` must parse. A body with no `Content-Type` is read as JSON when
 * it parses (and is then sent as `application/json`), otherwise as text.
 *
 * @param text - The box as typed.
 * @param pairs - The message's headers.
 * @param side - `request` or `response`, for the wording of a problem.
 * @returns The body (`null` for an empty box), or the problem.
 */
export function buildBody(
  text: string,
  pairs: readonly Pair[],
  side: 'request' | 'response',
): { body: Json | null; problem: string | null } {
  if (!text.trim()) return { body: null, problem: null };
  if (new TextEncoder().encode(text).length > MAX_BODY_BYTES) {
    return { body: null, problem: `The ${side} body is larger than 2 MiB.` };
  }
  const contentType = contentTypeOf(pairs);
  const lint = lintJson(text);
  if (contentType && !isJsonMediaType(contentType)) return { body: { contentType, text }, problem: null };
  if (lint) {
    if (!contentType) return { body: { text }, problem: null };
    return {
      body: null,
      problem: `The ${side} body is not JSON: ${lint.message} (line ${lint.line}, column ${lint.column}).`,
    };
  }
  return { body: { contentType: contentType ?? 'application/json', json: JSON.parse(text) as unknown }, problem: null };
}

/**
 * Whether the form holds anything to check.
 *
 * @param form - The form.
 * @returns `false` for a form nobody typed in (the method alone is not a payload).
 */
export function formHasPayload(form: ExchangeForm): boolean {
  return [form.url, form.requestHeaders, form.requestBody, form.status, form.responseHeaders, form.responseBody].some(
    (value) => value.trim() !== '',
  );
}

/**
 * Build one exchange from the form.
 *
 * - A URL (absolute, or a path starting with `/`) makes a request with its method.
 * - A request body or headers with no URL is a request on its own: it needs the operation.
 * - A status makes a response; a response body or headers need one. A response with no request
 *   needs the operation too.
 *
 * @param form - The form as typed.
 * @param operation - The operation picked by hand, or `null` to detect it from the request.
 * @returns The exchange, or every reason it cannot be built (in the order of the form).
 */
export function buildExchange(
  form: ExchangeForm,
  operation: OperationHint | null,
): { exchange: Json | null; problems: string[] } {
  const problems: string[] = [];
  const requestHeaders = parseHeaders(form.requestHeaders, 'request');
  const responseHeaders = parseHeaders(form.responseHeaders, 'response');
  problems.push(...requestHeaders.problems);
  const requestBody = buildBody(form.requestBody, requestHeaders.pairs, 'request');
  if (requestBody.problem) problems.push(requestBody.problem);

  const url = form.url.trim();
  const hasRequest = url !== '' || requestHeaders.pairs.length > 0 || form.requestBody.trim() !== '';
  let request: Json | null = null;
  if (hasRequest) {
    request = {};
    if (url) {
      const method = form.method.trim().toUpperCase();
      if (!HEADER_NAME.test(method)) problems.push('Choose the request’s method.');
      request.method = method;
      if (/^https?:\/\//i.test(url)) request.url = url;
      else if (url.startsWith('/')) {
        const mark = url.indexOf('?');
        request.path = mark < 0 ? url : url.slice(0, mark);
        const query = mark < 0 ? [] : [...new URLSearchParams(url.slice(mark + 1))].map(([name, value]) => ({ name, value }));
        if (query.length) request.query = query;
      } else problems.push('The URL must start with http://, https:// or a “/”.');
    } else if (!operation) {
      problems.push('Give the request’s method and URL, or pick the operation it belongs to.');
    }
    if (requestHeaders.pairs.length) request.headers = requestHeaders.pairs;
    if (requestBody.body) request.body = requestBody.body;
  }

  problems.push(...responseHeaders.problems);
  const responseBody = buildBody(form.responseBody, responseHeaders.pairs, 'response');
  if (responseBody.problem) problems.push(responseBody.problem);
  const status = form.status.trim();
  const hasResponse = status !== '' || responseHeaders.pairs.length > 0 || form.responseBody.trim() !== '';
  let response: Json | null = null;
  if (hasResponse) {
    const code = /^\d{3}$/.test(status) ? Number(status) : NaN;
    if (status === '') problems.push('Give the response’s status, or clear the response to check the request only.');
    else if (!(code >= 100 && code <= 599)) problems.push('The status must be a number from 100 to 599.');
    response = { status: code };
    if (responseHeaders.pairs.length) response.headers = responseHeaders.pairs;
    if (responseBody.body) response.body = responseBody.body;
    if (!request && !operation) problems.push('Pick the operation: a response on its own names none.');
  }

  if (!request && !response) problems.push('Type a request or a response first.');
  if (problems.length) return { exchange: null, problems };
  return {
    exchange: { ...(operation ? { operation } : {}), ...(request ? { request } : {}), ...(response ? { response } : {}) },
    problems: [],
  };
}

// --- exchange JSON --------------------------------------------------------------------------------------

/**
 * The exchanges a parsed JSON value holds: a document, one exchange, or an array of exchanges.
 *
 * @param value - Parsed JSON.
 * @returns The exchanges, or `null` when the value is none of the three.
 */
export function exchangesOf(value: unknown): Json[] | null {
  const looksLikeExchange = (item: unknown): item is Json =>
    isObject(item) && (isObject(item.request) || isObject(item.response) || (item.protocol === 'message' && isObject(item.message)));
  if (isObject(value) && Array.isArray(value.exchanges)) {
    return value.exchanges.length > 0 && value.exchanges.every(looksLikeExchange) ? (value.exchanges as Json[]) : null;
  }
  if (Array.isArray(value)) return value.length > 0 && value.every(looksLikeExchange) ? (value as Json[]) : null;
  return looksLikeExchange(value) ? [value] : null;
}

/**
 * Set the operation picked by hand on every exchange that names none (as `--operation` does).
 *
 * @param exchanges - The exchanges.
 * @param operation - The operation, or `null` to leave them as they are.
 * @returns The exchanges to send.
 */
export function withOperation(exchanges: readonly Json[], operation: OperationHint | null): Json[] {
  if (!operation) return [...exchanges];
  // A message names its channel and a GraphQL document its fields: the hint is for HTTP exchanges only.
  const isHttp = (exchange: Json) => exchange.protocol === undefined || exchange.protocol === 'http';
  return exchanges.map((exchange) => (isObject(exchange.operation) || !isHttp(exchange) ? exchange : { ...exchange, operation }));
}

// --- event messages (SCT-8.1) ---------------------------------------------------------------------------

/**
 * Whether an exchange is an event message (`protocol: message`), checked against the version's
 * AsyncAPI document rather than an HTTP operation.
 *
 * @param exchange - Any exchange.
 * @returns `true` for a message exchange.
 */
export function isMessageExchange(exchange: unknown): boolean {
  return isObject(exchange) && exchange.protocol === 'message';
}

/** The keys a message has when written plainly (apiome-rest's `message` source). */
const MESSAGE_KEYS = ['name', 'expect', 'channel', 'topic', 'messageId', 'key', 'correlationId', 'headers', 'contentType', 'payload', 'payloadBase64'];

/** Keys that say a JSON object is something else: an exchange, a document or a HAR capture. */
const NOT_A_MESSAGE = ['format', 'exchanges', 'protocol', 'request', 'response', 'message', 'operation', 'log'];

/** Whether a JSON value reads as one message written plainly: a channel or message id, and no exchange keys. */
function looksLikeMessage(value: unknown): value is Json {
  return isObject(value) && ('channel' in value || 'topic' in value || 'messageId' in value) && !NOT_A_MESSAGE.some((key) => key in value);
}

/** One plainly written message as a canonical `protocol: message` exchange, or what is wrong with it. */
function messageExchange(value: Json): Json | string {
  const unknown = Object.keys(value)
    .filter((key) => !MESSAGE_KEYS.includes(key))
    .sort()[0];
  if (unknown) return `unknown field “${unknown}”`;
  if ('topic' in value && 'channel' in value) return 'give “channel” or “topic”, not both: they name the same thing';
  if ('payload' in value && 'payloadBase64' in value) return 'give “payload” or “payloadBase64”, not both';
  const message: Json = {};
  if ('channel' in value || 'topic' in value) message.channel = value.channel ?? value.topic;
  for (const key of ['messageId', 'key', 'correlationId']) if (key in value) message[key] = value[key];
  for (const key of ['channel', 'messageId', 'key', 'correlationId']) {
    if (key in message && typeof message[key] !== 'string') return `“${key}” must be text`;
  }
  if (isObject(value.headers)) {
    const pairs: Pair[] = [];
    for (const [name, item] of Object.entries(value.headers)) {
      if (typeof item !== 'string' && typeof item !== 'number' && typeof item !== 'boolean') {
        return `the header “${name}” must be a string, a number or a boolean`;
      }
      pairs.push({ name, value: typeof item === 'string' ? item : JSON.stringify(item) });
    }
    message.headers = pairs;
  } else if (Array.isArray(value.headers)) message.headers = value.headers;
  else if ('headers' in value) return '“headers” must be a map of header names to values, or a list of {name, value} pairs';
  else message.headers = [];

  const body: Json = {};
  if ('contentType' in value) body.contentType = value.contentType;
  if ('payloadBase64' in value) message.payload = { ...body, base64: value.payloadBase64 };
  else if ('payload' in value) {
    const payload = value.payload;
    let parsed: { json: unknown } | null = null;
    if (typeof payload === 'string' && typeof body.contentType === 'string' && isJsonMediaType(body.contentType)) {
      try {
        parsed = { json: JSON.parse(payload) as unknown };
      } catch {
        // Declared JSON but not JSON: kept as text, so the check can say so.
      }
    }
    message.payload = typeof payload === 'string' && !parsed ? { ...body, text: payload } : { ...body, json: parsed ? parsed.json : payload };
  } else if ('contentType' in value) return '“contentType” describes a payload, and the message has none';

  return {
    ...(typeof value.name === 'string' && value.name ? { name: value.name } : {}),
    protocol: 'message',
    expect: value.expect === 'invalid' ? 'invalid' : 'valid',
    message,
  };
}

/**
 * The event messages a parsed JSON value holds when they are written plainly — one message, an
 * array, or `{"messages": [...]}` of `{channel, messageId, key, correlationId, headers, contentType,
 * payload | payloadBase64}` — as canonical `protocol: message` exchanges. It reads them the way
 * apiome-rest's `message` source does, so a check from the page and one from the CLI send the same.
 *
 * @param value - Parsed JSON.
 * @returns The exchanges; a sentence naming what is wrong with a message; or `null` when the value
 *   is not messages at all.
 */
export function messagesOf(value: unknown): Json[] | string | null {
  const items =
    isObject(value) && Object.keys(value).length === 1 && Array.isArray(value.messages) ? value.messages : Array.isArray(value) ? value : [value];
  if (items.length === 0 || !items.every(looksLikeMessage)) return null;
  const exchanges: Json[] = [];
  for (const [index, item] of items.entries()) {
    const read = messageExchange(item);
    if (typeof read === 'string') return items.length > 1 ? `Message ${index + 1}: ${read}.` : `This message cannot be read: ${read}.`;
    exchanges.push(read);
  }
  return exchanges;
}

// --- Paste ---------------------------------------------------------------------------------------------

/** What a pasted text is. */
export type PasteSource = 'json' | 'har' | 'http' | 'curl' | 'message';

/** How each source reads in the **Detected** badge. */
export const PASTE_LABEL: Record<PasteSource, string> = {
  json: 'exchange JSON',
  har: 'HAR',
  http: 'raw HTTP',
  curl: 'curl',
  message: 'event messages',
};

/** What the Paste tab holds, read. */
export interface PasteReading {
  /** The detected source, or `null` when the text looks like none of them. */
  source: PasteSource | null;
  /** For exchange JSON that parses: its exchanges. */
  exchanges: Json[] | null;
  /** Why the text cannot be checked as it is, or `null`. */
  problem: string | null;
  /** One line under the box: what was detected and what it holds. */
  note: string;
}

/**
 * Name what a pasted text is, by the rules apiome-rest detects it with: a HAR capture starts
 * `{"log":`, other JSON is exchange JSON, a curl command starts `curl` (after an optional `$`
 * prompt), and raw HTTP starts with a request line that has its version, or a status line.
 *
 * @param text - The pasted text.
 * @returns The source, or `null`.
 */
export function detectPaste(text: string): PasteSource | null {
  const stripped = text.replace(/^﻿/, '').trimStart();
  if (/^\{\s*"log"\s*:/.test(stripped)) return 'har';
  if (stripped.startsWith('{') || stripped.startsWith('[')) return 'json';
  if (/^(?:\$\s+)?curl(?:\.exe)?\s/.test(`${stripped} `)) return 'curl';
  const first = stripped.split(/\r?\n/, 1)[0].trim();
  if (/^HTTP\/\d(?:\.\d)? +\d{3}(?: +.*)?$/.test(first)) return 'http';
  if (/^[!#$%&'*+.^_`|~0-9A-Za-z-]+ +\S+ +HTTP\/\d(?:\.\d)?$/.test(first)) return 'http';
  return null;
}

/**
 * Read the Paste tab.
 *
 * @param text - The pasted text.
 * @returns What it is, its exchanges when it is exchange JSON, and what to say under the box.
 */
export function readPaste(text: string): PasteReading {
  if (!text.trim()) return { source: null, exchanges: null, problem: 'Paste a request, a response or both.', note: '' };
  const source = detectPaste(text);
  if (source === null) {
    return {
      source,
      exchanges: null,
      problem: 'This is not exchange JSON, a HAR capture, raw HTTP or a curl command.',
      note: 'Raw HTTP starts with a line such as “POST /payments HTTP/1.1” or “HTTP/1.1 201 Created”.',
    };
  }
  if (source === 'json') {
    const lint = lintJson(text);
    if (lint) {
      return {
        source,
        exchanges: null,
        problem: `This is not JSON: ${lint.message} (line ${lint.line}, column ${lint.column}).`,
        note: '',
      };
    }
    const parsed = JSON.parse(text) as unknown;
    const messages = messagesOf(parsed);
    if (typeof messages === 'string') return { source: 'message', exchanges: null, problem: messages, note: '' };
    const exchanges = messages ?? exchangesOf(parsed);
    if (!exchanges) {
      return {
        source,
        exchanges: null,
        problem: 'This JSON is not an exchange: it needs a “request”, a “response” or an “exchanges” list — or, for an event message, a “channel”.',
        note: 'To check a body on its own, use Request and response and pick the operation.',
      };
    }
    if (exchanges.length > MAX_EXCHANGES) {
      return { source, exchanges: null, problem: `A check takes at most ${count(MAX_EXCHANGES, 'exchange')}.`, note: '' };
    }
    if (messages) {
      return { source: 'message', exchanges, problem: null, note: `${count(exchanges.length, 'message')}, checked against the version’s AsyncAPI channels.` };
    }
    return { source, exchanges, problem: null, note: `${count(exchanges.length, 'exchange')}.` };
  }
  const note =
    source === 'curl'
      ? 'Request only. Add a response on Request and response to check both.'
      : source === 'http'
        ? 'A request, a response, or a request followed by its response.'
        : 'Every entry of the capture is checked. Upload the file to choose entries.';
  return { source, exchanges: null, problem: null, note };
}

/**
 * A count with its noun: `1 entry`, `5,000 exchanges`.
 *
 * @param value - The count.
 * @param noun - The singular noun (`entry` becomes `entries`).
 * @returns The phrase.
 */
export function count(value: number, noun: string): string {
  const plural = noun.endsWith('y') ? `${noun.slice(0, -1)}ies` : `${noun}s`;
  return `${value.toLocaleString('en-US')} ${value === 1 ? noun : plural}`;
}

// --- Upload --------------------------------------------------------------------------------------------

/** One uploaded file, read as text. */
export interface UploadedFile {
  name: string;
  text: string;
}

/** One row of the upload list: a HAR entry, or an exchange of an exchange file. */
export interface UploadEntry {
  /** Its position in the upload (the row's key, and what a selection holds). */
  index: number;
  /** The request's method, or `null` for a response on its own. */
  method: string | null;
  /** The request's URL or path, or the exchange's name when it has no request. */
  target: string;
  /** The response's status, or `null` when there is none. */
  status: number | null;
}

/** What the Upload tab holds, read. */
export interface Upload {
  kind: 'har' | 'exchanges';
  /** The file's name, or `3 files`. */
  label: string;
  entries: UploadEntry[];
  /** HAR: the capture without its entries (`log.entries` is put back for the chosen ones). */
  har: Json | null;
  /** The HAR entries or the exchanges, by {@link UploadEntry.index}. */
  items: Json[];
}

/** How an exchange reads as a row. */
function exchangeEntry(exchange: Json, index: number): UploadEntry {
  if (isMessageExchange(exchange)) {
    const message = isObject(exchange.message) ? exchange.message : {};
    const target = [message.channel, message.messageId, exchange.name].find((item): item is string => typeof item === 'string' && item !== '');
    return { index, method: 'MESSAGE', target: target ?? 'A message', status: null };
  }
  const request = isObject(exchange.request) ? exchange.request : null;
  const response = isObject(exchange.response) ? exchange.response : null;
  const target =
    (typeof request?.url === 'string' && request.url) ||
    (typeof request?.path === 'string' && request.path) ||
    (typeof exchange.name === 'string' && exchange.name) ||
    'A response on its own';
  return {
    index,
    method: typeof request?.method === 'string' ? request.method.toUpperCase() : null,
    target,
    status: typeof response?.status === 'number' ? response.status : null,
  };
}

/** How a HAR entry reads as a row. */
function harEntry(entry: unknown, index: number): UploadEntry {
  const request = isObject(entry) && isObject(entry.request) ? entry.request : null;
  const response = isObject(entry) && isObject(entry.response) ? entry.response : null;
  return {
    index,
    method: typeof request?.method === 'string' ? request.method.toUpperCase() : null,
    target: typeof request?.url === 'string' && request.url ? request.url : 'An entry with no URL',
    status: typeof response?.status === 'number' && response.status > 0 ? response.status : null,
  };
}

/**
 * Read uploaded files: one HAR capture, or one or more exchange files.
 *
 * @param files - The files, as text.
 * @returns The list to choose from, or why the files cannot be used (naming the file).
 */
export function readUpload(files: readonly UploadedFile[]): { upload: Upload | null; problem: string | null } {
  if (files.length === 0) return { upload: null, problem: null };
  const bytes = files.reduce((sum, file) => sum + new TextEncoder().encode(file.text).length, 0);
  if (bytes > MAX_UPLOAD_BYTES) return { upload: null, problem: 'These files are larger than 20 MiB together, the most one check reads.' };

  const parsed: { name: string; value: unknown }[] = [];
  for (const file of files) {
    const lint = lintJson(file.text);
    if (lint || !file.text.trim()) {
      const where = lint ? `: ${lint.message} (line ${lint.line}, column ${lint.column})` : ': it is empty';
      return { upload: null, problem: `${file.name} is not JSON${where}. Upload a HAR capture or exchange files.` };
    }
    parsed.push({ name: file.name, value: JSON.parse(file.text) as unknown });
  }

  const hars = parsed.filter((file) => isObject(file.value) && isObject(file.value.log));
  if (hars.length > 0) {
    if (parsed.length > 1) return { upload: null, problem: 'Upload one HAR capture at a time, or exchange files without a HAR.' };
    const har = hars[0].value as Json;
    const log = har.log as Json;
    if (!Array.isArray(log.entries) || log.entries.length === 0) {
      return { upload: null, problem: `${hars[0].name} has no entries.` };
    }
    const items = log.entries as Json[];
    return {
      upload: {
        kind: 'har',
        label: hars[0].name,
        entries: items.map(harEntry),
        har: { ...har, log: { ...log, entries: [] } },
        items,
      },
      problem: null,
    };
  }

  const items: Json[] = [];
  for (const file of parsed) {
    const messages = messagesOf(file.value);
    if (typeof messages === 'string') return { upload: null, problem: `${file.name}: ${messages}` };
    const exchanges = messages ?? exchangesOf(file.value);
    if (!exchanges) {
      return {
        upload: null,
        problem: `${file.name} is not a HAR capture, an exchange file or event messages (it has no “request”, “response”, “exchanges” or “channel”).`,
      };
    }
    items.push(...exchanges);
  }
  return {
    upload: {
      kind: 'exchanges',
      label: files.length === 1 ? files[0].name : `${files.length} files`,
      entries: items.map(exchangeEntry),
      har: null,
      items,
    },
    problem: null,
  };
}

/**
 * Filter the upload list by URL, method or status.
 *
 * Every word of the filter must be found: in the URL, as the method (`get`), or at the start of
 * the status (`4` finds every 4xx; `2xx` reads the same as `2`).
 *
 * @param entries - The list.
 * @param filter - The filter box as typed.
 * @returns The entries that match, in order (all of them for an empty filter).
 */
export function filterEntries(entries: readonly UploadEntry[], filter: string): UploadEntry[] {
  const words = filter.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return [...entries];
  return entries.filter((entry) =>
    words.every((word) => {
      const status = entry.status === null ? '' : String(entry.status);
      const statusWord = word.replace(/x+$/, '');
      return (
        entry.target.toLowerCase().includes(word) ||
        (entry.method ?? '').toLowerCase() === word ||
        (/^\d{1,3}x{0,2}$/.test(word) && statusWord !== '' && status.startsWith(statusWord))
      );
    }),
  );
}

/** What the check sends for a payload: exchanges, or raw text with how to read it. */
export type CheckPayload = { exchanges: Json[] } | { input: string; source: PasteSource | null };

/**
 * What the check sends for the chosen entries of an upload.
 *
 * @param upload - The upload.
 * @param selected - The chosen {@link UploadEntry.index} values.
 * @param operation - The operation picked by hand (set on exchanges that name none; a HAR entry
 *   names its own method and URL).
 * @returns Exchanges for exchange files; for a HAR, the capture holding only the chosen entries.
 */
export function uploadPayload(upload: Upload, selected: ReadonlySet<number>, operation: OperationHint | null): CheckPayload {
  const chosen = upload.items.filter((_, index) => selected.has(index));
  if (upload.kind === 'exchanges') return { exchanges: withOperation(chosen, operation) };
  const har = upload.har as Json;
  return { input: JSON.stringify({ ...har, log: { ...(har.log as Json), entries: chosen } }), source: 'har' };
}
