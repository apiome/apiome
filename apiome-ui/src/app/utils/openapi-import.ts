/**
 * OpenAPI Import Utilities
 *
 * Handles parsing and validation of OpenAPI specifications for import
 * into the Apiome platform
 */

import YAML from 'yaml';
import { extractDirectProperties } from './openapi-schema-direct-properties';
import { convertSwaggerToOpenAPI, isSwagger2 } from './swagger-converter';
import { convertJsonSchemaToOpenAPI, isJsonSchema } from './jsonschema-converter';
import { convertGraphQLToOpenAPI, isGraphQL, isGraphQLIntrospection, convertGraphQLIntrospectionToOpenAPI } from './graphql-converter';
import { convertOpenAPI30ToOpenAPI31, isOpenAPI30 } from './openapi30-converter';
import { convertOpenAPI32ToOpenAPI31, isOpenAPI32 } from './openapi32-converter';
import { listPathItemOperations } from './openapi-path-operations';
import { buildTagTaxonomy, type ParsedTag, type TagTreeNode } from './openapi-tag-taxonomy';
import { applyRefSiblingOverrides, describeExternalSelfReferences, resolveSelfReferences } from './openapi-self-references';
import {
  collectExternalRefs,
  describeExternalRefs,
  resolveLocalPointer,
  resolvePathItem,
  resolveRefs,
  schemaNameFromRef,
} from './openapi-refs';
import { applyStreamItemSchemas, getMediaTypeItemSchema, getStreamKind, type StreamKind } from './openapi-stream-media-types';
import { convertRAMLToOpenAPI, isRAML } from './raml-converter';
import { convertProtobufToOpenAPI, isProtobuf } from './protobuf-converter';
import { convertAvroToOpenAPI, isAvroSchemaObject } from './avro-converter';
import { convertThriftToOpenAPI, isThrift } from './thrift-converter';

export interface ParsedProperty {
  name: string;
  data: any;
  description?: string;
  children?: ParsedProperty[]; // For nested properties
}

export interface ParsedClass {
  name: string;
  description?: string;
  properties: ParsedProperty[];
  selected: boolean;
  warnings: string[];
  isSupported: boolean;
  schema?: any; // Original schema structure (may include allOf/anyOf/oneOf)
}

/**
 * A parsed Parameter Object. `contentMediaType` is set when the parameter declares `content`
 * instead of `schema` (always so for an OpenAPI 3.2 `in: querystring` parameter, #7048); `schema` is
 * then that media type's schema.
 */
export interface ParsedParameter {
  name: string;
  in: string;
  required?: boolean;
  description?: string;
  schema?: Record<string, unknown>;
  contentMediaType?: string;
}

/** Parsed OpenAPI path item: path pattern + operations (#425) */
export interface ParsedPath {
  path: string;
  summary?: string;
  description?: string;
  parameters?: ParsedParameter[];
  operations: ParsedOperation[];
  /** Method tokens declared more than once on the path item; only the first was imported (OA4). */
  duplicateMethods?: string[];
  /** Local `$ref`s of the path's parameters, bodies, responses or headers that lead nowhere (#7872). */
  unresolvedRefs?: string[];
}

/**
 * One media type of a parsed request body or response: a `$ref` to a class or an
 * inline schema. `streamKind` is set when the schema came from `itemSchema` and so
 * describes each element of a stream rather than the whole body (OA3, #3500).
 */
export interface ParsedMediaTypeContent {
  schema?: Record<string, unknown>;
  $ref?: string;
  streamKind?: StreamKind;
}

/** Parsed OpenAPI operation (get, post, etc.) */
export interface ParsedOperation {
  /** Upper-cased HTTP method (`GET`, `QUERY`, `REPORT`). */
  method: string;
  /**
   * Original method token, set only for an OpenAPI 3.2 `query` / `additionalOperations`
   * operation (e.g. `QUERY`, `Report`), preserved for round-trip/export (OA4, #3501).
   */
  httpMethod?: string;
  /** Where a 3.2 operation was declared; unset for the fixed verbs (OA4, #3501). */
  methodSource?: 'query' | 'additionalOperations';
  operationId?: string;
  summary?: string;
  description?: string;
  tags?: string[];
  deprecated?: boolean;
  parameters: ParsedParameter[];
  requestBody?: {
    required?: boolean;
    description?: string;
    content: Record<string, ParsedMediaTypeContent>;
  };
  responses: Record<string, { description?: string; content?: Record<string, ParsedMediaTypeContent>; headers?: Record<string, unknown>; links?: Record<string, unknown> }>;
  /**
   * Security requirements, any one of which is enough. `[]` makes the operation public; unset, it
   * inherits the document's.
   */
  security?: Record<string, string[]>[];
}

/** Parsed OpenAPI security scheme (components.securitySchemes) */
export interface ParsedSecurityScheme {
  scheme_name: string;
  scheme_type: 'apiKey' | 'http' | 'oauth2' | 'openIdConnect' | 'mutualTLS';
  in_location?: 'header' | 'query' | 'cookie';
  param_name?: string;
  http_scheme?: string;
  description?: string;
  data?: Record<string, unknown>;
}

/** OpenAPI info object (title, version, description, etc.) */
export interface ParsedOpenAPIInfo {
  title?: string;
  version?: string;
  description?: string;
  termsOfService?: string;
  contact?: { name?: string; url?: string; email?: string };
  license?: { name: string; identifier?: string; url?: string };
}

/** OpenAPI server entry */
export interface ParsedOpenAPIServer {
  url: string;
  description?: string;
  variables?: Record<string, { default: string; enum?: string[]; description?: string }>;
}

export interface OpenAPIParseResult {
  success: boolean;
  classes: ParsedClass[];
  error?: string;
  warnings: string[];
  version?: string;
  title?: string;
  description?: string;
  /** OpenAPI 3.1 paths (pathing) - #425 */
  paths?: ParsedPath[];
  /** OpenAPI 3.1 components.securitySchemes - #425 */
  securitySchemes?: ParsedSecurityScheme[];
  /** Full info object for import */
  info?: ParsedOpenAPIInfo;
  /** Servers array for import */
  servers?: ParsedOpenAPIServer[];
  /** Top-level tags, with the 3.2 summary / parent / kind and externalDocs (OA5, #3502) */
  tags?: ParsedTag[];
  /** Tag hierarchy resolved from `parent` links; cycles and unknown parents are flattened (OA5) */
  tagHierarchy?: TagTreeNode[];
}

/**
 * Extracts all $ref references from a schema
 */
function extractReferences(obj: any, refs: Set<string> = new Set()): Set<string> {
  if (!obj || typeof obj !== 'object') return refs;

  const name = schemaNameFromRef(obj.$ref);
  if (name) refs.add(name);

  // Recursively check nested objects and arrays
  for (const key in obj) {
    if (obj.hasOwnProperty(key)) {
      extractReferences(obj[key], refs);
    }
  }

  return refs;
}

/**
 * Finds unresolved $ref references in a schema
 */
function findUnresolvedReferences(schema: any, allSchemaNames: Set<string>): string[] {
  const refs = extractReferences(schema);
  const unresolved: string[] = [];

  for (const ref of refs) {
    if (!allSchemaNames.has(ref)) {
      unresolved.push(ref);
    }
  }

  return unresolved;
}

/**
 * Resolves a $ref reference to the actual schema object
 */
function resolveReference(ref: string, schemas: any): any {
  return resolveLocalPointer({ components: { schemas } }, ref) || null;
}

/**
 * Resolves allOf compositions by merging all schemas together.
 * Tracks visited $refs so circular allOf chains do not cause infinite recursion
 * (which previously surfaced as "Maximum call stack size exceeded" and aborted
 * the entire import).
 */
function resolveAllOf(schema: any, schemas: any, seen: Set<string> = new Set()): any {
  if (!schema || typeof schema !== 'object') return schema;
  if (!schema.allOf || !Array.isArray(schema.allOf)) {
    return schema;
  }

  const merged: any = {
    type: 'object',
    properties: {},
    required: []
  };

  // Preserve description from the parent schema if present
  if (schema.description) {
    merged.description = schema.description;
  }

  // Merge each schema in allOf
  for (const item of schema.allOf) {
    if (!item || typeof item !== 'object') continue;
    let itemSchema: any;

    // Resolve $ref if present
    if (item.$ref) {
      if (seen.has(item.$ref)) {
        // Circular reference - skip to avoid infinite recursion
        continue;
      }
      itemSchema = resolveReference(item.$ref, schemas);
      if (!itemSchema) {
        continue; // Skip unresolved references
      }
      const nextSeen = new Set(seen);
      nextSeen.add(item.$ref);
      // Recursively resolve allOf in referenced schema
      itemSchema = resolveAllOf(itemSchema, schemas, nextSeen);
      // summary/description beside the $ref override the target's (OA6, #3503).
      itemSchema = applyRefSiblingOverrides(itemSchema, item);
    } else {
      itemSchema = resolveAllOf(item, schemas, seen);
    }

    // Merge properties
    if (itemSchema.properties) {
      merged.properties = { ...merged.properties, ...itemSchema.properties };
    }

    // Merge required arrays
    if (itemSchema.required && Array.isArray(itemSchema.required)) {
      merged.required = [...merged.required, ...itemSchema.required];
    }

    // Merge type (prefer object if any schema specifies it)
    if (itemSchema.type) {
      merged.type = itemSchema.type;
    }

    // Use description from first schema that has one
    if (!merged.description && itemSchema.description) {
      merged.description = itemSchema.description;
    }
  }

  // Remove empty required array
  if (merged.required.length === 0) {
    delete merged.required;
  }

  return merged;
}

export { extractDirectProperties };

/**
 * Converts an OpenAPI schema property to a property data object with nested children.
 * Hardened to tolerate malformed inputs (null/non-object property schemas, non-array
 * `required`) so a single bad property does not abort the entire import.
 */
function convertSchemaProperty(propName: string, propSchema: any, required: string[] = []): ParsedProperty {
  // Defensive: tolerate null / non-object property schemas (some real-world specs
  // emit `properties: { foo: null }` or boolean schemas from JSON Schema 2020-12).
  const safeSchema: any = propSchema && typeof propSchema === 'object' ? propSchema : {};
  const data: any = { ...safeSchema };

  // Remove description from data (it's stored separately)
  const description = data.description;
  delete data.description;

  // Handle required flag — `required` from caller may be a non-array if the spec
  // is malformed; treat anything other than an array of strings as "no requireds".
  const requiredList = Array.isArray(required) ? required.filter((r) => typeof r === 'string') : [];
  if (requiredList.includes(propName)) {
    data.required = true;
  }

  const result: ParsedProperty = {
    name: propName,
    data,
    description
  };

  // Handle inline object properties with nested properties
  if (safeSchema.type === 'object' && safeSchema.properties && typeof safeSchema.properties === 'object') {
    const nestedRequired = Array.isArray(safeSchema.required) ? safeSchema.required : [];
    const children: ParsedProperty[] = [];

    // Remove properties and required from data (they'll be stored as children)
    delete data.properties;
    delete data.required;

    // Recursively convert nested properties
    for (const childName in safeSchema.properties) {
      const childSchema = safeSchema.properties[childName];
      children.push(convertSchemaProperty(childName, childSchema, nestedRequired));
    }

    result.children = children;
  }

  // Handle arrays of objects with inline properties
  if (
    safeSchema.type === 'array' &&
    safeSchema.items && typeof safeSchema.items === 'object' &&
    safeSchema.items.type === 'object' &&
    safeSchema.items.properties && typeof safeSchema.items.properties === 'object'
  ) {
    const nestedRequired = Array.isArray(safeSchema.items.required) ? safeSchema.items.required : [];
    const children: ParsedProperty[] = [];

    // Remove properties and required from items in data
    const items = { ...safeSchema.items };
    delete items.properties;
    delete items.required;
    data.items = items;

    // Recursively convert nested properties from items
    for (const childName in safeSchema.items.properties) {
      const childSchema = safeSchema.items.properties[childName];
      children.push(convertSchemaProperty(childName, childSchema, nestedRequired));
    }

    result.children = children;
  }

  return result;
}

/**
 * Parses an OpenAPI specification and extracts classes/schemas
 */
export function parseOpenAPISpec(specContent: string): OpenAPIParseResult {
  try {
    let spec: any;

    // Check GraphQL first so that schemas with enum/union/type are not misdetected as Protobuf or Thrift
    if (isGraphQL(specContent)) {
      const conversionResult = convertGraphQLToOpenAPI(specContent);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `GraphQL conversion failed: ${conversionResult.error}`
        };
      }

      spec = conversionResult.document;

      const globalWarnings = conversionResult.warnings.length > 0
        ? [`Converted from GraphQL Schema to OpenAPI 3.1.x with ${conversionResult.warnings.length} conversion notes`]
        : ['Successfully converted from GraphQL Schema to OpenAPI 3.1.x'];

      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Check if this is Protobuf (.proto) content (#238)
    if (isProtobuf(specContent)) {
      const conversionResult = convertProtobufToOpenAPI(specContent);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `Protobuf conversion failed: ${conversionResult.error}`
        };
      }

      spec = conversionResult.document;

      const globalWarnings = conversionResult.warnings.length > 0
        ? [`Converted from Protocol Buffers to OpenAPI 3.1.x with ${conversionResult.warnings.length} conversion notes`]
        : ['Successfully converted from Protocol Buffers to OpenAPI 3.1.x'];

      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Thrift IDL (.thrift) — after GraphQL so enum/union-heavy GraphQL is not misdetected
    if (isThrift(specContent)) {
      const conversionResult = convertThriftToOpenAPI(specContent);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `Thrift conversion failed: ${conversionResult.error}`
        };
      }

      spec = conversionResult.document;

      const globalWarnings = conversionResult.warnings.length > 0
        ? [`Converted from Apache Thrift to OpenAPI 3.1.x with ${conversionResult.warnings.length} conversion notes`]
        : ['Successfully converted from Apache Thrift to OpenAPI 3.1.x'];

      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Try to parse as JSON first, then YAML
    try {
      spec = JSON.parse(specContent);
    } catch {
      // If JSON parsing fails, try YAML
      spec = YAML.parse(specContent);
    }

    // Check for Apache Avro (.avsc) and convert if needed (#239)
    if (isAvroSchemaObject(spec)) {
      const conversionResult = convertAvroToOpenAPI(spec);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `Avro conversion failed: ${conversionResult.error}`
        };
      }

      spec = conversionResult.document;

      const globalWarnings = conversionResult.warnings.length > 0
        ? [`Converted from Apache Avro to OpenAPI 3.1.x with ${conversionResult.warnings.length} conversion notes`]
        : ['Successfully converted from Apache Avro to OpenAPI 3.1.x'];

      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Check for RAML and convert if needed (#237)
    if (isRAML(spec)) {
      const conversionResult = convertRAMLToOpenAPI(spec);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `RAML conversion failed: ${conversionResult.error}`
        };
      }

      spec = conversionResult.document;

      const globalWarnings = conversionResult.warnings.length > 0
        ? [`Converted from RAML to OpenAPI 3.1.x with ${conversionResult.warnings.length} conversion notes`]
        : ['Successfully converted from RAML to OpenAPI 3.1.x'];

      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Check for Swagger 2.x and convert if needed
    if (isSwagger2(spec)) {
      const conversionResult = convertSwaggerToOpenAPI(spec);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `Swagger conversion failed: ${conversionResult.error}`
        };
      }

      // Use the converted spec
      spec = conversionResult.document;

      // Add conversion warnings to global warnings
      const globalWarnings = conversionResult.warnings.length > 0
        ? [`Converted from Swagger 2.x to OpenAPI 3.1.x with ${conversionResult.warnings.length} conversion notes`]
        : ['Successfully converted from Swagger 2.x to OpenAPI 3.1.x'];

      // Continue with the converted spec
      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Check for OpenAPI 3.0.x and convert if needed
    if (isOpenAPI30(spec)) {
      const originalVersion = spec.openapi || '3.0';
      const conversionResult = convertOpenAPI30ToOpenAPI31(spec);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `OpenAPI 3.0 conversion failed: ${conversionResult.error}`
        };
      }

      // Use the converted spec
      spec = conversionResult.document;

      // Add conversion warnings to global warnings
      const globalWarnings = conversionResult.warnings.length > 0
        ? [`Converted from OpenAPI ${originalVersion} to OpenAPI 3.1.x with ${conversionResult.warnings.length} conversion notes`]
        : [`Successfully converted from OpenAPI ${originalVersion} to OpenAPI 3.1.x`];

      // Continue with the converted spec
      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Check for OpenAPI 3.2.0 and normalize to 3.1.x if needed (OA2, #3499).
    // Runs after the OA1 routing decision (3.2.x is accepted) so 3.2-only constructs
    // are transformed/stashed rather than silently dropped by the 3.1 importer.
    if (isOpenAPI32(spec)) {
      const originalVersion = spec.openapi || '3.2.0';
      const conversionResult = convertOpenAPI32ToOpenAPI31(spec);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `OpenAPI 3.2 conversion failed: ${conversionResult.error}`
        };
      }

      // Use the normalized spec.
      spec = conversionResult.document;

      // Surface conversion notes plus any carried-forward 3.2-only constructs.
      const constructNotes = conversionResult.unsupportedConstructs.map(
        (c) => `${c.label}: ${c.description} (${c.count} occurrence${c.count === 1 ? '' : 's'})`
      );
      const globalWarnings = [
        `Normalized OpenAPI ${originalVersion} to OpenAPI 3.1.x for import`,
        ...conversionResult.warnings,
        ...constructNotes
      ];

      // Continue with the normalized spec.
      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Check for JSON Schema and convert if needed
    if (isJsonSchema(spec)) {
      const conversionResult = convertJsonSchemaToOpenAPI(spec);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `JSON Schema conversion failed: ${conversionResult.error}`
        };
      }

      // Use the converted spec
      spec = conversionResult.document;

      // Add conversion warnings to global warnings
      const globalWarnings = conversionResult.warnings.length > 0
        ? [`Converted from JSON Schema to OpenAPI 3.1.x with ${conversionResult.warnings.length} conversion notes`]
        : ['Successfully converted from JSON Schema to OpenAPI 3.1.x'];

      // Continue with the converted spec
      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Check for GraphQL introspection result and convert if needed
    if (isGraphQLIntrospection(spec)) {
      const conversionResult = convertGraphQLIntrospectionToOpenAPI(spec);

      if (!conversionResult.success) {
        return {
          success: false,
          classes: [],
          warnings: conversionResult.warnings,
          error: `GraphQL introspection conversion failed: ${conversionResult.error}`
        };
      }

      // Use the converted spec
      spec = conversionResult.document;

      // Add conversion warnings to global warnings
      const globalWarnings = conversionResult.warnings.length > 0
        ? [`Converted from GraphQL introspection to OpenAPI 3.1.x with ${conversionResult.warnings.length} conversion notes`]
        : ['Successfully converted from GraphQL introspection to OpenAPI 3.1.x'];

      // Continue with the converted spec
      return parseOpenAPISpecInternal(spec, globalWarnings);
    }

    // Validate parsed spec is a plain object before reading properties on it
    if (!spec || typeof spec !== 'object' || Array.isArray(spec)) {
      return {
        success: false,
        classes: [],
        warnings: [],
        error: 'Invalid specification: expected an OpenAPI document object'
      };
    }

    // Validate OpenAPI version
    if (!spec.openapi || typeof spec.openapi !== 'string' || !spec.openapi.startsWith('3.')) {
      // Check if this might be GraphQL SDL that wasn't parsed yet
      // (This shouldn't normally happen as YAML.parse would fail on GraphQL SDL)
      return {
        success: false,
        classes: [],
        warnings: [],
        error: 'Only OpenAPI 3.x specifications are supported'
      };
    }

    return parseOpenAPISpecInternal(spec, []);
  } catch (error: any) {
    return {
      success: false,
      classes: [],
      warnings: [],
      error: `Failed to parse OpenAPI specification: ${error.message}`
    };
  }
}

/**
 * Normalize a Media Type Object's schema for storage (inline or $ref).
 *
 * `schema` wins; without it, the 3.2 `itemSchema` (raw, or stashed by OA2 on
 * `x-apiome-item-schema`) is used as an equivalent schema source and the entry is
 * marked with its stream kind (OA3, #3500).
 *
 * @param mediaType - the media type key (used to classify a stream).
 * @param mediaObj - the Media Type Object.
 * @returns the normalized content entry, or undefined when it has no schema.
 */
function normalizeContentSchema(mediaType: string, mediaObj: any): ParsedMediaTypeContent | undefined {
  if (!mediaObj || typeof mediaObj !== 'object') return undefined;
  let s = mediaObj.schema;
  let streamKind: StreamKind | undefined;
  if (!s) {
    s = getMediaTypeItemSchema(mediaObj);
    if (s) streamKind = getStreamKind(mediaType, true) ?? undefined;
  }
  if (!s || typeof s !== 'object') return undefined;
  const entry: ParsedMediaTypeContent = s.$ref ? { $ref: s.$ref } : { schema: s };
  if (streamKind) entry.streamKind = streamKind;
  return entry;
}

/**
 * Read one Parameter Object.
 *
 * A parameter with `content` (one media type) and no `schema` keeps that media type and its
 * schema, so an OpenAPI 3.2 `in: querystring` parameter round-trips (#7048).
 *
 * @param p - the Parameter Object.
 * @returns the parsed parameter; `in` is lower-cased, defaulting to `query`.
 */
function parseParameterObject(p: any): ParsedParameter {
  const parsed: ParsedParameter = {
    name: p?.name || '',
    in: (p?.in || 'query').toLowerCase(),
    required: p?.required === true,
    description: p?.description,
    schema: p?.schema,
  };
  if (!p?.schema && p?.content && typeof p.content === 'object') {
    const [mediaType, mediaObj] = Object.entries<any>(p.content)[0] ?? [];
    if (mediaType) {
      parsed.contentMediaType = mediaType;
      if (mediaObj?.schema && typeof mediaObj.schema === 'object') parsed.schema = mediaObj.schema;
    }
  }
  return parsed;
}

/** Read the component a node is or references; undefined when its `$ref` leads nowhere. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- components are walked untyped
type Dereference = (node: unknown) => Record<string, any> | undefined;

/**
 * Replace the referenced headers of a response with the headers they point at.
 *
 * @param headers - the response's `headers` map.
 * @param dereference - reads the component a node is or references.
 * @returns the map with its `$ref`s resolved; a header that cannot be resolved stays as written.
 */
function resolveHeaders(headers: unknown, dereference: Dereference): Record<string, unknown> | undefined {
  if (!headers || typeof headers !== 'object') return undefined;
  return Object.fromEntries(Object.entries(headers).map(([name, header]) => [name, dereference(header) ?? header]));
}

/**
 * Read an operation's `security`.
 *
 * @param security - the operation's `security` value.
 * @returns every requirement; `[]` only when the operation declares exactly that (public), and
 *   undefined when it declares none or nothing readable.
 */
function parseSecurity(security: unknown): ParsedOperation['security'] {
  if (!Array.isArray(security)) return undefined;
  const requirements = security.filter((r) => r && typeof r === 'object' && !Array.isArray(r));
  return requirements.length > 0 || security.length === 0 ? requirements : undefined;
}

/**
 * Extract paths from OpenAPI spec.paths (OpenAPI 3.1 pathing - #425).
 *
 * Referenced path items, parameters, request bodies, responses and response headers are read from
 * where their `$ref` points (#7872). A parameter whose `$ref` leads nowhere has no name to import
 * and is left out; every such local `$ref` is listed in the path's `unresolvedRefs`.
 * Exported for use by import-helper when importing OpenAPI via startImport.
 */
export function extractPaths(spec: any): ParsedPath[] {
  // Same-document $refs written against $self become local fragments (OA6).
  spec = resolveSelfReferences(spec).document;
  // Inline stream element schemas become component $refs, matching the classes (OA3).
  spec = applyStreamItemSchemas(spec);
  const pathObj = spec?.paths;
  if (!pathObj || typeof pathObj !== 'object') return [];

  const result: ParsedPath[] = [];

  for (const path of Object.keys(pathObj)) {
    if (path.startsWith('/') === false) continue;
    if (!pathObj[path] || typeof pathObj[path] !== 'object') continue;

    const unresolvedRefs = new Set<string>();
    /** Note a `$ref` that leads nowhere; one to another document is reported for the whole document. */
    const noteUnresolved = (ref: unknown): void => {
      if (typeof ref === 'string' && ref.startsWith('#')) unresolvedRefs.add(ref);
    };
    const dereference: Dereference = (node) => {
      const resolved = resolveRefs(spec, node);
      if (!resolved) noteUnresolved((node as { $ref?: unknown } | null)?.$ref);
      return resolved;
    };
    const parseParameters = (parameters: unknown): ParsedParameter[] =>
      Array.isArray(parameters)
        ? parameters.map((p) => dereference(p)).filter(Boolean).map(parseParameterObject)
        : [];

    const { pathItem, unresolved } = resolvePathItem(spec, pathObj[path]);
    noteUnresolved(unresolved);

    const pathParams = parseParameters(pathItem.parameters);

    const operations: ParsedOperation[] = [];
    // Fixed verbs plus the 3.2 `query` and `additionalOperations`, raw or stashed by OA2 (OA4, #3501).
    const walk = listPathItemOperations(pathItem);

    for (const { method, normalizedMethod, source, operation: op } of walk.operations) {

      const opParams = parseParameters(op.parameters);

      const allParams = [...pathParams];
      for (const p of opParams) {
        const existing = allParams.findIndex((x: { name: string; in: string }) => x.name === p.name && x.in === p.in);
        if (existing >= 0) allParams[existing] = p;
        else allParams.push(p);
      }

      let requestBody: ParsedOperation['requestBody'] | undefined;
      const body = op.requestBody ? dereference(op.requestBody) : undefined;
      if (body) {
        const content = body.content;
        if (content && typeof content === 'object') {
          const contentMap: Record<string, ParsedMediaTypeContent> = {};
          for (const [mediaType, mediaObj] of Object.entries(content)) {
            const norm = normalizeContentSchema(mediaType, mediaObj as any);
            if (norm) contentMap[mediaType] = norm;
          }
          if (Object.keys(contentMap).length > 0) {
            requestBody = {
              required: body.required === true,
              description: body.description,
              content: contentMap,
            };
          }
        }
      }

      const responses: ParsedOperation['responses'] = {};
      if (op.responses && typeof op.responses === 'object') {
        for (const [status, res] of Object.entries(op.responses)) {
          if (!res || typeof res !== 'object') continue;
          // A response whose $ref leads nowhere still says the operation answers with that status.
          const r = dereference(res) ?? { description: (res as { description?: string }).description };
          const content: Record<string, ParsedMediaTypeContent> = {};
          if (r.content && typeof r.content === 'object') {
            for (const [mediaType, mediaObj] of Object.entries(r.content)) {
              const norm = normalizeContentSchema(mediaType, mediaObj as any);
              if (norm) content[mediaType] = norm;
            }
          }
          responses[status] = {
            description: r.description,
            content: Object.keys(content).length > 0 ? content : undefined,
            headers: resolveHeaders(r.headers, dereference),
            links: r.links,
          };
        }
      }

      operations.push({
        method: normalizedMethod,
        ...(source === 'fixed' ? {} : { httpMethod: method, methodSource: source }),
        operationId: op.operationId,
        summary: op.summary,
        description: op.description,
        tags: Array.isArray(op.tags) ? op.tags : undefined,
        deprecated: op.deprecated === true,
        parameters: allParams,
        requestBody,
        responses,
        security: parseSecurity(op.security),
      });
    }

    if (operations.length > 0) {
      result.push({
        path,
        summary: pathItem.summary,
        description: pathItem.description,
        parameters: pathParams.length > 0 ? pathParams : undefined,
        operations,
        ...(walk.duplicates.length > 0 ? { duplicateMethods: walk.duplicates } : {}),
        ...(unresolvedRefs.size > 0 ? { unresolvedRefs: [...unresolvedRefs] } : {}),
      });
    }
  }

  return result;
}

/**
 * Extract security schemes from OpenAPI spec.components.securitySchemes (#425).
 * Exported for use by import-helper when importing OpenAPI via startImport.
 */
export function extractSecuritySchemes(spec: any): ParsedSecurityScheme[] {
  const schemes = spec.components?.securitySchemes;
  if (!schemes || typeof schemes !== 'object') return [];

  const result: ParsedSecurityScheme[] = [];

  for (const name of Object.keys(schemes)) {
    const def = schemes[name];
    if (!def || typeof def !== 'object') continue;

    const rawType = (def.type || (def.scheme ? 'http' : 'apiKey')).toString().toLowerCase();
    const schemeType: ParsedSecurityScheme['scheme_type'] =
      rawType === 'apikey' ? 'apiKey'
      : rawType === 'http' ? 'http'
      : rawType === 'oauth2' ? 'oauth2'
      : rawType === 'openidconnect' ? 'openIdConnect'
      : rawType === 'mutualtls' ? 'mutualTLS'
      : 'apiKey';

    const parsed: ParsedSecurityScheme = {
      scheme_name: name,
      scheme_type: schemeType,
      description: def.description,
    };

    if (schemeType === 'apiKey') {
      parsed.in_location = (def.in || 'header') as 'header' | 'query' | 'cookie';
      parsed.param_name = def.name || name;
    } else if (schemeType === 'http') {
      parsed.http_scheme = (def.scheme || 'bearer').toString().toLowerCase();
      parsed.data = {};
      if (def.bearerFormat) (parsed.data as any).bearerFormat = def.bearerFormat;
    } else if (schemeType === 'oauth2') {
      parsed.data = { flows: def.flows || {} };
    } else if (schemeType === 'openIdConnect') {
      parsed.data = { openIdConnectUrl: def.openIdConnectUrl || '' };
    } else if (schemeType === 'mutualTLS') {
      parsed.data = {};
    }

    result.push(parsed);
  }

  return result;
}

/**
 * Internal function that parses an already-validated OpenAPI 3.x specification
 * Supports full OpenAPI 3.1.0: schemas, paths, securitySchemes, info, servers, tags (#425)
 */
function parseOpenAPISpecInternal(spec: any, initialWarnings: string[]): OpenAPIParseResult {
  const globalWarnings: string[] = [...initialWarnings];

  // $refs are resolved against a declared $self; same-document refs become local (OA6, #3503).
  const selfResolution = resolveSelfReferences(spec);
  spec = selfResolution.document;
  const externalSelfRefs = describeExternalSelfReferences(selfResolution);
  // Without a $self, a reference to another document is found by its spelling alone.
  const externalRefs = externalSelfRefs ?? describeExternalRefs(collectExternalRefs(spec));
  if (externalRefs) globalWarnings.push(externalRefs);

  // Stream element schemas (3.2 itemSchema) import as classes tagged x-apiome-stream-kind (OA3, #3500).
  spec = applyStreamItemSchemas(spec);

  const schemas = spec.components?.schemas;
  const hasSchemas = schemas && typeof schemas === 'object' && Object.keys(schemas).length > 0;
  const classes: ParsedClass[] = [];

  if (hasSchemas) {
    const allSchemaNames = new Set(Object.keys(schemas));

    for (const schemaName in schemas) {
      const originalSchema = schemas[schemaName];
      const warnings: string[] = [];
      let isSupported = true;
      let properties: ParsedProperty[] = [];
      let resolvedDescription: string | undefined;

      // Isolate per-schema parse work so a single malformed schema does not
      // abort the entire import (e.g. circular allOf, null property values).
      try {
        if (!originalSchema || typeof originalSchema !== 'object') {
          warnings.push('Schema is not an object; skipping.');
          isSupported = false;
        } else {
          const resolvedSchema = resolveAllOf(originalSchema, schemas);
          resolvedDescription = resolvedSchema?.description;
          const unresolvedRefs = findUnresolvedReferences(resolvedSchema, allSchemaNames);
          if (unresolvedRefs.length > 0) {
            warnings.push(
              `References undefined schemas: ${unresolvedRefs.join(', ')}. ` +
              `These referenced schemas do not exist in the specification.`
            );
            isSupported = false;
          }

          const { properties: directProperties, required: directRequired } = extractDirectProperties(originalSchema);
          for (const propName in directProperties) {
            const propSchema = directProperties[propName];
            properties.push(convertSchemaProperty(propName, propSchema, directRequired));
          }
        }
      } catch (err: any) {
        warnings.push(`Failed to parse schema: ${err?.message ?? String(err)}`);
        isSupported = false;
        properties = [];
      }

      classes.push({
        name: schemaName,
        description: (originalSchema && typeof originalSchema === 'object' ? originalSchema.description : undefined) || resolvedDescription,
        properties,
        selected: isSupported,
        warnings,
        isSupported,
        schema: originalSchema,
      });

      if (!isSupported) {
        globalWarnings.push(`${schemaName}: ${warnings.join(' ')}`);
      }
    }
  }

  const supportedClasses = classes.filter(c => c.isSupported);
  const hasPaths = spec.paths && typeof spec.paths === 'object' && Object.keys(spec.paths).length > 0;
  const paths = hasPaths ? extractPaths(spec) : [];
  for (const p of paths) {
    if (p.duplicateMethods?.length) {
      globalWarnings.push(
        `${p.path}: method${p.duplicateMethods.length === 1 ? '' : 's'} ${p.duplicateMethods.join(', ')} ` +
        'declared more than once; only the first declaration was imported.'
      );
    }
    if (p.unresolvedRefs?.length) {
      globalWarnings.push(
        `${p.path}: ${p.unresolvedRefs.length} reference${p.unresolvedRefs.length === 1 ? '' : 's'} ` +
        `could not be resolved (${p.unresolvedRefs.join(', ')}) and what ` +
        `${p.unresolvedRefs.length === 1 ? 'it names' : 'they name'} was left out.`
      );
    }
  }
  // A path that is only a `$ref` leading nowhere has no operations, so it is not among `paths`.
  for (const [path, item] of Object.entries(hasPaths ? spec.paths : {})) {
    if (!path.startsWith('/') || !item || typeof item !== 'object' || paths.some((p) => p.path === path)) continue;
    const { unresolved } = resolvePathItem(spec, item as Record<string, unknown>);
    if (unresolved?.startsWith('#')) {
      globalWarnings.push(`${path}: the path item reference ${unresolved} could not be resolved; the path was not imported.`);
    }
  }
  const securitySchemes = extractSecuritySchemes(spec);
  const hasSecuritySchemes = securitySchemes.length > 0;

  const hasImportableContent = supportedClasses.length > 0 || paths.length > 0 || hasSecuritySchemes;
  if (!hasImportableContent) {
    return {
      success: false,
      classes,
      warnings: globalWarnings,
      error: hasSchemas
        ? 'No supported schemas found to import. All schemas have unresolved references.'
        : 'No schemas, paths, or security schemes found in OpenAPI specification.',
    };
  }

  const info: ParsedOpenAPIInfo | undefined = spec.info && typeof spec.info === 'object'
    ? {
        title: spec.info.title,
        version: spec.info.version,
        description: spec.info.description,
        termsOfService: spec.info.termsOfService,
        contact: spec.info.contact,
        license: spec.info.license,
      }
    : undefined;

  const servers: ParsedOpenAPIServer[] = Array.isArray(spec.servers)
    ? spec.servers.map((s: any) => ({
        url: s.url || '',
        description: s.description,
        variables: s.variables,
      })).filter((s: ParsedOpenAPIServer) => s.url)
    : [];

  // Full Tag Objects and their parent hierarchy (OA5, #3502).
  const taxonomy = buildTagTaxonomy(spec);
  globalWarnings.push(...taxonomy.warnings);
  const tags = Array.isArray(spec.tags) ? taxonomy.tags : undefined;

  return {
    success: true,
    classes,
    warnings: globalWarnings,
    version: spec.info?.version,
    title: spec.info?.title,
    description: spec.info?.description,
    paths: paths.length > 0 ? paths : undefined,
    securitySchemes: securitySchemes.length > 0 ? securitySchemes : undefined,
    info,
    servers: servers.length > 0 ? servers : undefined,
    tags,
    tagHierarchy: taxonomy.roots.length > 0 ? taxonomy.roots : undefined,
  };
}

/**
 * Validates that imported classes don't have duplicate property names
 */
export function validateImportedClasses(classes: ParsedClass[]): { valid: boolean; errors: string[] } {
  const errors: string[] = [];

  for (const cls of classes) {
    if (!cls.selected) continue;

    const propNames = new Set<string>();
    for (const prop of cls.properties) {
      if (propNames.has(prop.name)) {
        errors.push(`Class "${cls.name}" has duplicate property: ${prop.name}`);
      }
      propNames.add(prop.name);
    }

    if (cls.properties.length === 0) {
      errors.push(`Class "${cls.name}" has no properties`);
    }
  }

  return {
    valid: errors.length === 0,
    errors
  };
}
