import { looksLikeStructuredDocument } from './document-markers';
/**
 * Protobuf (.proto) to OpenAPI 3.1.x Converter (for Import) — #238
 *
 * Converts Protocol Buffer definition files to an OpenAPI 3.1–shaped document
 * so the existing import pipeline (components.schemas, $ref) can be reused.
 *
 * - message definitions → object schemas
 * - enum definitions → string schemas with enum array
 * - repeated → array of item type
 * - map<K,V> → object with additionalProperties
 * - nested messages and enums → their own schemas, named `Outer_Inner`
 * - `google.protobuf.*` well-known types → their proto3 JSON mapping (Timestamp → date-time string)
 * - field numbers → `x-proto-field-numbers` on the message schema; `package` → `x-proto-package`
 * - field options: `deprecated = true` → `deprecated`, `json_name` → `x-proto-json-name`
 * - services, `extend` blocks and proto2 groups are not imported; each is named in a warning
 * - oneof → each member stays an (optional) property tagged `x-proto-oneof: <group>`; the message schema
 *   lists its groups under `x-proto-oneofs` (`{ group: [member, …] }`) — at most one member is set (#2776)
 */

/** The property extension naming the `oneof` group a field belongs to (#2776). */
export const PROTO_ONEOF_EXTENSION = 'x-proto-oneof';

/** The message-schema extension listing each `oneof` group and its members, in declaration order (#2776). */
export const PROTO_ONEOFS_EXTENSION = 'x-proto-oneofs';

export interface ProtobufConversionResult {
  success: boolean;
  document: any;
  error?: string;
  warnings: string[];
}

const PROTO_SCALAR_TO_JSON: Record<string, { type: string; format?: string }> = {
  double: { type: 'number', format: 'double' },
  float: { type: 'number', format: 'float' },
  int32: { type: 'integer', format: 'int32' },
  int64: { type: 'integer', format: 'int64' },
  uint32: { type: 'integer', format: 'int32' },
  uint64: { type: 'integer', format: 'int64' },
  sint32: { type: 'integer', format: 'int32' },
  sint64: { type: 'integer', format: 'int64' },
  fixed32: { type: 'integer', format: 'int32' },
  fixed64: { type: 'integer', format: 'int64' },
  sfixed32: { type: 'integer', format: 'int32' },
  sfixed64: { type: 'integer', format: 'int64' },
  bool: { type: 'boolean' },
  string: { type: 'string' },
  bytes: { type: 'string', format: 'byte' },
};

/**
 * Detect if the content looks like a Protocol Buffers (.proto) definition.
 */
export function isProtobuf(content: string): boolean {
  if (!content || typeof content !== 'string') return false;
  const trimmed = content.trim();
  // A JSON or YAML document is never Protobuf, whatever words its descriptions use.
  if (looksLikeStructuredDocument(trimmed)) return false;
  // syntax = "proto2" or "proto3"
  if (/^\s*syntax\s*=\s*["']proto(2|3)["']\s*;/.test(trimmed)) return true;
  // Common .proto patterns: message X { or enum X {
  if (/\bmessage\s+[\w.]+\s*\{/.test(trimmed)) return true;
  if (/\benum\s+[\w.]+\s*\{/.test(trimmed)) return true;
  return false;
}

/** The message-schema extension mapping each field name to its field number. */
export const PROTO_FIELD_NUMBERS_EXTENSION = 'x-proto-field-numbers';

/** The property extension carrying a field's `json_name` option. */
export const PROTO_JSON_NAME_EXTENSION = 'x-proto-json-name';

/** The document extension carrying the file's `package`. */
export const PROTO_PACKAGE_EXTENSION = 'x-proto-package';

/** The property extension naming a type the file uses but does not define (an imported type). */
export const PROTO_UNRESOLVED_TYPE_EXTENSION = 'x-proto-type';

/**
 * JSON Schema for the well-known types of `google/protobuf/*.proto`, by their name inside the
 * `google.protobuf` package. They follow the proto3 JSON mapping, so no `$ref` to a schema the
 * file does not define is written.
 */
const WELL_KNOWN_TYPES: Record<string, Record<string, unknown>> = {
  Timestamp: { type: 'string', format: 'date-time' },
  Duration: { type: 'string', format: 'duration' },
  FieldMask: { type: 'string' },
  Empty: { type: 'object' },
  Any: { type: 'object', additionalProperties: true },
  Struct: { type: 'object', additionalProperties: true },
  Value: {},
  ListValue: { type: 'array', items: {} },
  NullValue: { type: 'null' },
  DoubleValue: { type: ['number', 'null'], format: 'double' },
  FloatValue: { type: ['number', 'null'], format: 'float' },
  Int64Value: { type: ['integer', 'null'], format: 'int64' },
  UInt64Value: { type: ['integer', 'null'], format: 'int64' },
  Int32Value: { type: ['integer', 'null'], format: 'int32' },
  UInt32Value: { type: ['integer', 'null'], format: 'int32' },
  BoolValue: { type: ['boolean', 'null'] },
  StringValue: { type: ['string', 'null'] },
  BytesValue: { type: ['string', 'null'], format: 'byte' },
};

/** One lexical token of a .proto file. */
interface ProtoToken {
  /** `ident` (may contain dots), `number`, `string` (unquoted value) or `symbol` (one character). */
  kind: 'ident' | 'number' | 'string' | 'symbol';
  value: string;
}

/**
 * Split .proto text into tokens. Comments and whitespace are dropped; a string literal is one
 * token, so a brace or semicolon inside a string never ends a block or a statement.
 *
 * @param text - The .proto source.
 * @returns The tokens, in order.
 */
function tokenizeProto(text: string): ProtoToken[] {
  const tokens: ProtoToken[] = [];
  const length = text.length;
  let i = 0;
  while (i < length) {
    const c = text[i];
    if (c === ' ' || c === '\t' || c === '\n' || c === '\r') {
      i++;
    } else if (c === '/' && text[i + 1] === '/') {
      const end = text.indexOf('\n', i);
      i = end === -1 ? length : end;
    } else if (c === '/' && text[i + 1] === '*') {
      const end = text.indexOf('*/', i + 2);
      i = end === -1 ? length : end + 2;
    } else if (c === '"' || c === "'") {
      let j = i + 1;
      let value = '';
      while (j < length && text[j] !== c) {
        if (text[j] === '\\' && j + 1 < length) {
          value += text[j + 1];
          j += 2;
        } else {
          value += text[j];
          j++;
        }
      }
      tokens.push({ kind: 'string', value });
      i = j + 1;
    } else if (/[A-Za-z_]/.test(c) || (c === '.' && /[A-Za-z_]/.test(text[i + 1] ?? ''))) {
      let j = i + 1;
      while (j < length && /[\w.]/.test(text[j])) j++;
      tokens.push({ kind: 'ident', value: text.slice(i, j) });
      i = j;
    } else if (/[0-9]/.test(c) || ((c === '-' || c === '+') && /[0-9]/.test(text[i + 1] ?? ''))) {
      let j = i + 1;
      while (j < length && /[\w.]/.test(text[j])) j++;
      tokens.push({ kind: 'number', value: text.slice(i, j) });
      i = j;
    } else {
      tokens.push({ kind: 'symbol', value: c });
      i++;
    }
  }
  return tokens;
}

/** A parsed field of a message. */
interface ProtoField {
  name: string;
  modifier?: 'optional' | 'required' | 'repeated';
  /** The field's type as written (`string`, `Inner`, `google.protobuf.Timestamp`); a map's value type. */
  typeName: string;
  /** A map field's key type; absent for every other field. */
  mapKeyType?: string;
  number: number;
  /** The `oneof` group the field is declared in, when it is (#2776). */
  oneof?: string;
  /** The field's options (`[deprecated = true, json_name = "x"]`), by option name. */
  options: Record<string, string>;
}

/** A parsed message. `path` is its dotted name inside the file, such as `Outer.Inner`. */
interface ProtoMessage {
  name: string;
  path: string;
  fields: ProtoField[];
}

/** A parsed enum. `path` is its dotted name inside the file. */
interface ProtoEnum {
  name: string;
  path: string;
  values: string[];
}

/** Everything read from one .proto file. */
interface ProtoFile {
  syntax: string;
  packageName?: string;
  /** Messages and enums by dotted path, in declaration order. */
  messages: Map<string, ProtoMessage>;
  enums: Map<string, ProtoEnum>;
  /** Names of the constructs that are not imported, for the warnings. */
  services: string[];
  extensions: string[];
  groups: string[];
}

/**
 * A recursive-descent parser over the tokens of a .proto file.
 *
 * It reads each block at its own nesting level only: a nested message's fields belong to the
 * nested message, a nested type is registered once under its full path, and statements that are
 * not fields (`option`, `reserved`, `extensions`) are skipped whole.
 */
class ProtoParser {
  private pos = 0;
  readonly file: ProtoFile = {
    syntax: 'proto2',
    messages: new Map(),
    enums: new Map(),
    services: [],
    extensions: [],
    groups: [],
  };

  constructor(private readonly tokens: ProtoToken[]) {}

  /** Parse the whole file into {@link ProtoParser.file}. */
  parse(): ProtoFile {
    while (this.pos < this.tokens.length) {
      const token = this.tokens[this.pos];
      if (token.kind !== 'ident') {
        this.pos++;
      } else if (token.value === 'syntax' || token.value === 'edition') {
        const value = this.tokens[this.pos + 2];
        if (this.isSymbol(this.pos + 1, '=') && value?.kind === 'string' && /^proto\d$/.test(value.value)) {
          this.file.syntax = value.value;
        }
        this.skipStatement();
      } else if (token.value === 'package') {
        const name = this.tokens[this.pos + 1];
        if (name?.kind === 'ident') this.file.packageName = name.value;
        this.skipStatement();
      } else if (this.startsBlock('message')) {
        this.parseMessage('');
      } else if (this.startsBlock('enum')) {
        this.parseEnum('');
      } else if (this.startsBlock('service')) {
        this.file.services.push(this.tokens[this.pos + 1].value);
        this.skipStatement();
      } else if (this.startsBlock('extend')) {
        this.file.extensions.push(this.tokens[this.pos + 1].value);
        this.skipStatement();
      } else {
        // import, option, and anything not understood: one statement.
        this.skipStatement();
      }
    }
    return this.file;
  }

  /** Whether the token at `index` is the given one-character symbol. */
  private isSymbol(index: number, symbol: string): boolean {
    const token = this.tokens[index];
    return token !== undefined && token.kind === 'symbol' && token.value === symbol;
  }

  /** Whether the tokens at the cursor are `<keyword> <Name> {`. */
  private startsBlock(keyword: string): boolean {
    const token = this.tokens[this.pos];
    return (
      token?.kind === 'ident' &&
      token.value === keyword &&
      this.tokens[this.pos + 1]?.kind === 'ident' &&
      this.isSymbol(this.pos + 2, '{')
    );
  }

  /**
   * Skip one statement: up to and including its `;`, or its whole `{ … }` block when it has one
   * (a block needs no `;`). Brackets and braces inside it are skipped as a unit.
   */
  private skipStatement(): void {
    let depth = 0;
    while (this.pos < this.tokens.length) {
      const token = this.tokens[this.pos];
      this.pos++;
      if (token.kind !== 'symbol') continue;
      if (token.value === '{' || token.value === '[' || token.value === '(') depth++;
      else if (token.value === '}' || token.value === ']' || token.value === ')') {
        if (depth === 0) {
          // A stray `]` or `)` is passed over; `}` is the enclosing block's own closing brace
          // and is left for the caller.
          if (token.value !== '}') continue;
          this.pos--;
          return;
        }
        depth--;
        if (depth === 0 && token.value === '}') {
          if (this.isSymbol(this.pos, ';')) this.pos++;
          return;
        }
      } else if (token.value === ';' && depth === 0) return;
    }
  }

  /**
   * Parse `message Name { … }` at the cursor and register it, with everything nested in it.
   *
   * @param scope - The dotted path of the enclosing message, or `''` at the top level.
   */
  private parseMessage(scope: string): void {
    const name = this.tokens[this.pos + 1].value;
    const path = scope ? `${scope}.${name}` : name;
    const message: ProtoMessage = { name, path, fields: [] };
    this.file.messages.set(path, message);
    this.pos += 3;
    this.parseMessageBody(message, undefined);
  }

  /**
   * Parse a message body (or a `oneof` body) up to and including its closing brace.
   *
   * @param message - The message the fields belong to.
   * @param oneof - The `oneof` group being read, when the body is a `oneof`'s.
   */
  private parseMessageBody(message: ProtoMessage, oneof: string | undefined): void {
    while (this.pos < this.tokens.length) {
      const token = this.tokens[this.pos];
      if (token.kind === 'symbol' && token.value === '}') {
        this.pos++;
        return;
      }
      if (token.kind !== 'ident') {
        this.pos++;
        continue;
      }
      const next = this.tokens[this.pos + 1];
      if (this.startsBlock('message')) {
        this.parseMessage(message.path);
      } else if (this.startsBlock('enum')) {
        this.parseEnum(message.path);
      } else if (this.startsBlock('oneof') && oneof === undefined) {
        const group = this.tokens[this.pos + 1].value;
        this.pos += 3;
        this.parseMessageBody(message, group);
      } else if (this.startsBlock('extend')) {
        this.file.extensions.push(this.tokens[this.pos + 1].value);
        this.skipStatement();
      } else if (
        (token.value === 'reserved' || token.value === 'extensions') &&
        (next?.kind === 'number' || next?.kind === 'string')
      ) {
        this.skipStatement();
      } else if (token.value === 'option' && (next?.kind === 'ident' || this.isSymbol(this.pos + 1, '('))) {
        this.skipStatement();
      } else {
        this.parseField(message, oneof);
      }
    }
  }

  /**
   * Parse one field statement at the cursor and add it to the message. A statement that is not a
   * field is skipped.
   *
   * @param message - The message the field belongs to.
   * @param oneof - The `oneof` group the field is declared in, if any.
   */
  private parseField(message: ProtoMessage, oneof: string | undefined): void {
    let modifier: ProtoField['modifier'];
    const first = this.tokens[this.pos];
    const second = this.tokens[this.pos + 1];
    // `optional string x = 1;` has a modifier; `optional = 1;`-style names do not occur as types.
    if (
      (first.value === 'optional' || first.value === 'repeated' || first.value === 'required') &&
      second?.kind === 'ident'
    ) {
      modifier = first.value;
      this.pos++;
    }

    let typeName: string;
    let mapKeyType: string | undefined;
    const typeToken = this.tokens[this.pos];
    if (typeToken?.kind === 'ident' && typeToken.value === 'map' && this.isSymbol(this.pos + 1, '<')) {
      const key = this.tokens[this.pos + 2];
      const value = this.tokens[this.pos + 4];
      if (
        key?.kind !== 'ident' ||
        !this.isSymbol(this.pos + 3, ',') ||
        value?.kind !== 'ident' ||
        !this.isSymbol(this.pos + 5, '>')
      ) {
        this.skipStatement();
        return;
      }
      mapKeyType = key.value;
      typeName = value.value;
      this.pos += 6;
    } else if (typeToken?.kind === 'ident') {
      typeName = typeToken.value;
      this.pos++;
    } else {
      this.skipStatement();
      return;
    }

    const nameToken = this.tokens[this.pos];
    const numberToken = this.tokens[this.pos + 2];
    if (nameToken?.kind !== 'ident' || !this.isSymbol(this.pos + 1, '=') || numberToken?.kind !== 'number') {
      this.skipStatement();
      return;
    }
    this.pos += 3;

    // proto2 `optional group Name = 1 { … }`: the group's fields are not imported.
    if (typeName === 'group') {
      this.file.groups.push(`${message.path}.${nameToken.value}`);
      this.skipStatement();
      return;
    }

    const options = this.isSymbol(this.pos, '[') ? this.parseFieldOptions() : {};
    this.skipStatement();

    message.fields.push({
      name: nameToken.value,
      modifier,
      typeName,
      mapKeyType,
      number: parseInt(numberToken.value, 10),
      oneof,
      options,
    });
  }

  /**
   * Parse a field's `[name = value, …]` options at the cursor, leaving the cursor after the `]`.
   *
   * @returns Option name → its value as written (`true`, a string's contents, a number). A custom
   * option (`(my.option) = …`) or a message-literal value is read past, not returned.
   */
  private parseFieldOptions(): Record<string, string> {
    const options: Record<string, string> = {};
    this.pos++;
    let depth = 0;
    while (this.pos < this.tokens.length) {
      const token = this.tokens[this.pos];
      if (token.kind === 'symbol') {
        if (token.value === ']' && depth === 0) {
          this.pos++;
          break;
        }
        if (token.value === '{' || token.value === '(' || token.value === '[') depth++;
        else if (token.value === '}' || token.value === ')' || token.value === ']') depth = Math.max(0, depth - 1);
        else if (token.value === ';' && depth === 0) break;
      } else if (depth === 0 && token.kind === 'ident' && this.isSymbol(this.pos + 1, '=')) {
        const value = this.tokens[this.pos + 2];
        if (value && value.kind !== 'symbol') {
          options[token.value] = value.value;
          this.pos += 2;
        }
      }
      this.pos++;
    }
    return options;
  }

  /**
   * Parse `enum Name { … }` at the cursor and register it.
   *
   * Only `NAME = number` statements are values: `option allow_alias = true;` and `reserved …;`
   * are not.
   *
   * @param scope - The dotted path of the enclosing message, or `''` at the top level.
   */
  private parseEnum(scope: string): void {
    const name = this.tokens[this.pos + 1].value;
    const path = scope ? `${scope}.${name}` : name;
    const parsed: ProtoEnum = { name, path, values: [] };
    this.file.enums.set(path, parsed);
    this.pos += 3;
    while (this.pos < this.tokens.length) {
      const token = this.tokens[this.pos];
      if (token.kind === 'symbol' && token.value === '}') {
        this.pos++;
        return;
      }
      const next = this.tokens[this.pos + 1];
      const isStatementKeyword =
        token.kind === 'ident' &&
        ((token.value === 'option' && (next?.kind === 'ident' || this.isSymbol(this.pos + 1, '('))) ||
          (token.value === 'reserved' && (next?.kind === 'number' || next?.kind === 'string')));
      if (
        token.kind === 'ident' &&
        !isStatementKeyword &&
        this.isSymbol(this.pos + 1, '=') &&
        this.tokens[this.pos + 2]?.kind === 'number'
      ) {
        parsed.values.push(token.value);
      }
      if (token.kind === 'symbol' && token.value === ';') this.pos++;
      else this.skipStatement();
    }
  }
}

/**
 * The name a message or enum gets in `components.schemas`: its dotted path with `_` for each dot
 * (`Outer.Inner` → `Outer_Inner`).
 *
 * @param path - The type's dotted path inside the file.
 * @returns The schema name.
 */
function schemaNameOf(path: string): string {
  return path.replace(/\./g, '_');
}

/**
 * Resolve a type name the way protoc does: from the innermost enclosing scope outwards.
 *
 * `Inner` used inside `Outer.Mid` is looked up as `Outer.Mid.Inner`, then `Outer.Inner`, then
 * `Inner`. A leading dot, or the file's own package prefix, is removed first.
 *
 * @param typeName - The type as written in the field.
 * @param scope - The dotted path of the message the field is in.
 * @param file - The parsed file.
 * @returns The dotted path of the message or enum, or `null` when the file does not define it.
 */
function resolveProtoType(typeName: string, scope: string, file: ProtoFile): string | null {
  let name = typeName.startsWith('.') ? typeName.slice(1) : typeName;
  const defined = (path: string) => file.messages.has(path) || file.enums.has(path);
  if (file.packageName && name.startsWith(`${file.packageName}.`)) {
    const local = name.slice(file.packageName.length + 1);
    if (defined(local)) return local;
  }
  if (typeName.startsWith('.')) return defined(name) ? name : null;
  const parts = scope ? scope.split('.') : [];
  for (let depth = parts.length; depth >= 0; depth--) {
    const candidate = [...parts.slice(0, depth), name].join('.');
    if (defined(candidate)) return candidate;
  }
  name = name.replace(/^\./, '');
  return null;
}

/**
 * The JSON Schema of one value of a field's type (before `repeated` or `map` wrap it).
 *
 * @param typeName - The type as written.
 * @param scope - The dotted path of the message the field is in.
 * @param file - The parsed file.
 * @param unresolved - Collects the names of types the file does not define.
 * @returns A scalar schema, an inline string enum, a `$ref` to a message of the file, a well-known
 * type's schema, or an untyped object marked with {@link PROTO_UNRESOLVED_TYPE_EXTENSION}.
 */
function protoValueSchema(typeName: string, scope: string, file: ProtoFile, unresolved: Set<string>): Record<string, unknown> {
  const scalar = PROTO_SCALAR_TO_JSON[typeName];
  if (scalar) return { ...scalar };

  const path = resolveProtoType(typeName, scope, file);
  if (path !== null) {
    const protoEnum = file.enums.get(path);
    if (protoEnum) return { type: 'string', enum: protoEnum.values.length ? [...protoEnum.values] : [protoEnum.name] };
    return { $ref: `#/components/schemas/${schemaNameOf(path)}` };
  }

  const bare = typeName.replace(/^\./, '');
  if (bare.startsWith('google.protobuf.')) {
    const wellKnown = WELL_KNOWN_TYPES[bare.slice('google.protobuf.'.length)];
    if (wellKnown) return JSON.parse(JSON.stringify(wellKnown));
  }

  // A type from an imported file: no schema to point at, so no `$ref` is written.
  unresolved.add(bare);
  return { type: 'object', [PROTO_UNRESOLVED_TYPE_EXTENSION]: bare };
}

/**
 * The JSON Schema of a field: its value schema, wrapped for `repeated` and `map`, with its
 * `oneof` group and its `deprecated` and `json_name` options.
 *
 * @param field - The parsed field.
 * @param scope - The dotted path of the message the field is in.
 * @param file - The parsed file.
 * @param unresolved - Collects the names of types the file does not define.
 * @returns The property schema.
 */
function protoFieldSchema(field: ProtoField, scope: string, file: ProtoFile, unresolved: Set<string>): Record<string, unknown> {
  const value = protoValueSchema(field.typeName, scope, file, unresolved);
  let schema: Record<string, unknown>;
  if (field.mapKeyType !== undefined) {
    schema = { type: 'object', additionalProperties: value };
  } else if (field.modifier === 'repeated') {
    schema = { type: 'array', items: value };
  } else {
    schema = value;
  }
  if (field.oneof) schema[PROTO_ONEOF_EXTENSION] = field.oneof;
  if (field.options.deprecated === 'true') schema.deprecated = true;
  if (field.options.json_name !== undefined) schema[PROTO_JSON_NAME_EXTENSION] = field.options.json_name;
  return schema;
}

/**
 * Convert Protobuf content to an OpenAPI 3.1–like document for import.
 */
export function convertProtobufToOpenAPI(content: string, _fileName?: string): ProtobufConversionResult {
  const warnings: string[] = [];

  if (!content || typeof content !== 'string') {
    return {
      success: false,
      document: null,
      error: 'Invalid or empty Protobuf content',
      warnings: [],
    };
  }

  if (!isProtobuf(content)) {
    return {
      success: false,
      document: null,
      error: 'Content does not appear to be a Protocol Buffers definition',
      warnings: [],
    };
  }

  const file = new ProtoParser(tokenizeProto(content)).parse();
  const protoVersion = file.syntax;
  warnings.push(`Imported from Protocol Buffers (${protoVersion}). Services and RPCs are not imported; only message and enum definitions become schemas.`);
  if (file.services.length > 0) {
    warnings.push(`Dropped ${file.services.length} service(s): ${file.services.join(', ')}.`);
  }
  if (file.extensions.length > 0) {
    warnings.push(`Dropped ${file.extensions.length} extend block(s): ${file.extensions.join(', ')}.`);
  }
  if (file.groups.length > 0) {
    warnings.push(`Dropped ${file.groups.length} proto2 group field(s): ${file.groups.join(', ')}.`);
  }

  const schemas: Record<string, any> = {};
  /** Register a schema; two types whose names join to the same schema name are reported. */
  const addSchema = (path: string, schema: Record<string, unknown>) => {
    const name = schemaNameOf(path);
    if (name in schemas) {
      warnings.push(`Dropped ${path}: another type already uses the schema name ${name}.`);
      return;
    }
    schemas[name] = schema;
  };

  for (const [path, e] of file.enums) {
    addSchema(path, {
      type: 'string',
      enum: e.values.length ? e.values : ['UNSPECIFIED'],
      description: `Enum: ${e.name}`,
    });
  }

  const unresolved = new Set<string>();
  for (const [path, msg] of file.messages) {
    const properties: Record<string, any> = {};
    const required: string[] = [];
    const oneofs: Record<string, string[]> = {};
    const fieldNumbers: Record<string, number> = {};
    for (const f of msg.fields) {
      properties[f.name] = protoFieldSchema(f, path, file, unresolved);
      fieldNumbers[f.name] = f.number;
      if (f.oneof) {
        (oneofs[f.oneof] ??= []).push(f.name);
      } else if (protoVersion === 'proto2' && f.modifier === 'required') {
        required.push(f.name);
      }
    }
    addSchema(path, {
      type: 'object',
      properties,
      ...(required.length ? { required } : {}),
      ...(Object.keys(oneofs).length ? { [PROTO_ONEOFS_EXTENSION]: oneofs } : {}),
      ...(Object.keys(fieldNumbers).length ? { [PROTO_FIELD_NUMBERS_EXTENSION]: fieldNumbers } : {}),
      description: `Message: ${msg.name}`,
    });
  }
  if (unresolved.size > 0) {
    warnings.push(
      `${unresolved.size} type(s) are not defined in this file (imported from another .proto) and were imported as untyped objects: ${Array.from(unresolved).join(', ')}.`
    );
  }

  if (Object.keys(schemas).length === 0) {
    return {
      success: false,
      document: null,
      error: 'No message or enum definitions found in the .proto file',
      warnings,
    };
  }

  const openApiDoc = {
    openapi: '3.1.0',
    ...(file.packageName ? { [PROTO_PACKAGE_EXTENSION]: file.packageName } : {}),
    info: {
      title: 'Imported from Protocol Buffers',
      version: '1.0.0',
      description: `Converted from ${protoVersion} definition. Only message and enum types are imported.`,
    },
    components: {
      schemas,
    },
  };

  return {
    success: true,
    document: openApiDoc,
    warnings,
  };
}
