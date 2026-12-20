import { Kind, parse, print } from 'graphql';
import type {
  ConstDirectiveNode,
  ConstValueNode,
  DefinitionNode,
  EnumValueDefinitionNode,
  FieldDefinitionNode,
  InputValueDefinitionNode,
  TypeNode,
} from 'graphql';
import { looksLikeStructuredDocument } from './document-markers';
/**
 * GraphQL Schema to OpenAPI 3.1.x Converter
 *
 * Converts GraphQL Schema Definition Language (SDL) documents to OpenAPI 3.1.x format
 * for compatibility with the Apiome import system.
 *
 * Supports:
 * - Type definitions (type, input, interface, enum, union, scalar) and their `extend` forms,
 *   read with the reference parser (`graphql`'s `parse`)
 * - Input field defaults (`limit: Int = 10` → `default: 10`)
 * - Field arguments
 * - Nullability (nullable vs non-null)
 * - Lists/Arrays
 * - Descriptions/Comments
 * - Directives (as extensions): every applied directive on a type, field or enum value is kept as
 *   `x-graphql-directive` (`[{ name, arguments? }]`) on the schema or property it became; enum values'
 *   directives are mapped under `x-graphql-enum-value-directives` on the enum schema (#2775)
 */

/**
 * Result of a GraphQL to OpenAPI conversion
 */
export interface GraphQLConversionResult {
  success: boolean;
  document: any;
  error?: string;
  warnings: string[];
}

/**
 * GraphQL type kinds
 */
type GraphQLTypeKind = 'SCALAR' | 'OBJECT' | 'INTERFACE' | 'UNION' | 'ENUM' | 'INPUT_OBJECT' | 'LIST' | 'NON_NULL';

/**
 * Parsed GraphQL type reference
 */
interface GraphQLTypeRef {
  kind: GraphQLTypeKind;
  name?: string;
  ofType?: GraphQLTypeRef;
}

/**
 * Parsed GraphQL field
 */
interface GraphQLField {
  name: string;
  description?: string;
  type: GraphQLTypeRef;
  arguments?: GraphQLArgument[];
  directives?: GraphQLDirective[];
  /** Whether an input field declares a default (`limit: Int = 10`); the default may be `null`. */
  hasDefault?: boolean;
  defaultValue?: unknown;
}

/**
 * Parsed GraphQL argument
 */
interface GraphQLArgument {
  name: string;
  description?: string;
  type: GraphQLTypeRef;
  defaultValue?: any;
}

/**
 * Parsed GraphQL directive
 */
interface GraphQLDirective {
  name: string;
  arguments?: Record<string, any>;
}

/**
 * Parsed GraphQL type definition
 */
interface GraphQLTypeDef {
  kind: 'type' | 'input' | 'interface' | 'enum' | 'union' | 'scalar';
  name: string;
  description?: string;
  fields?: GraphQLField[];
  enumValues?: Array<{ name: string; description?: string; directives?: GraphQLDirective[] }>;
  interfaces?: string[];
  possibleTypes?: string[];
  directives?: GraphQLDirective[];
}

/**
 * Built-in GraphQL scalar types and their OpenAPI equivalents
 */
const GRAPHQL_SCALAR_MAPPINGS: Record<string, any> = {
  'String': { type: 'string' },
  'Int': { type: 'integer', format: 'int32' },
  'Float': { type: 'number', format: 'double' },
  'Boolean': { type: 'boolean' },
  'ID': { type: 'string', description: 'GraphQL ID scalar' },
  // Common custom scalars
  'DateTime': { type: 'string', format: 'date-time' },
  'Date': { type: 'string', format: 'date' },
  'Time': { type: 'string', format: 'time' },
  'JSON': { type: 'object', additionalProperties: true },
  'JSONObject': { type: 'object', additionalProperties: true },
  'BigInt': { type: 'integer', format: 'int64' },
  'Long': { type: 'integer', format: 'int64' },
  'UUID': { type: 'string', format: 'uuid' },
  'URL': { type: 'string', format: 'uri' },
  'Email': { type: 'string', format: 'email' },
  'Decimal': { type: 'string', pattern: '^-?\\d+\\.?\\d*$' },
  'Currency': { type: 'string', pattern: '^[A-Z]{3}$' },
  'Void': { type: 'null' },
  'Upload': { type: 'string', format: 'binary' },
};

/**
 * Converts a GraphQL SDL document to OpenAPI 3.1.x format
 *
 * @param graphqlContent - The GraphQL SDL content as a string
 * @param filename - Optional filename to derive schema name from
 * @returns The converted OpenAPI 3.1.x document with conversion metadata
 */
export function convertGraphQLToOpenAPI(
  graphqlContent: string,
  filename?: string
): GraphQLConversionResult {
  const warnings: string[] = [];

  try {
    // Validate input
    if (!graphqlContent || typeof graphqlContent !== 'string') {
      return {
        success: false,
        document: null,
        error: 'Invalid GraphQL content: expected a string',
        warnings: []
      };
    }

    const trimmedContent = graphqlContent.trim();
    if (!trimmedContent) {
      return {
        success: false,
        document: null,
        error: 'Empty GraphQL content',
        warnings: []
      };
    }

    // A document of comments only has nothing to parse.
    if (!trimmedContent.replace(/^[ \t]*#.*$/gm, '').trim()) {
      return {
        success: false,
        document: null,
        error: 'No type definitions found in GraphQL schema',
        warnings
      };
    }

    // Parse the GraphQL SDL
    let parsed: ParsedGraphQLSDL;
    try {
      parsed = parseGraphQLSDL(trimmedContent, warnings);
    } catch (error) {
      return {
        success: false,
        document: null,
        error: `GraphQL schema could not be parsed: ${error instanceof Error ? error.message : String(error)}`,
        warnings
      };
    }
    const { types, rootTypes } = parsed;

    if (types.length === 0) {
      return {
        success: false,
        document: null,
        error: 'No type definitions found in GraphQL schema',
        warnings
      };
    }

    // Create OpenAPI 3.1.0 base structure
    const title = extractTitle(types, rootTypes, filename);
    const openApiDoc: any = {
      openapi: '3.1.0',
      info: {
        title,
        version: '1.0.0',
        description: 'Converted from GraphQL Schema'
      },
      components: {
        schemas: {}
      }
    };

    // Track custom scalars
    const customScalars = new Set<string>();

    // First pass: collect custom scalars
    for (const typeDef of types) {
      if (typeDef.kind === 'scalar' && !GRAPHQL_SCALAR_MAPPINGS[typeDef.name]) {
        customScalars.add(typeDef.name);
        warnings.push(`Custom scalar "${typeDef.name}" will be treated as string`);
      }
    }

    // Second pass: convert types to OpenAPI schemas
    const droppedRoots: string[] = [];
    for (const typeDef of types) {
      // The root operation types hold operations, not data: they are not imported as classes.
      if (rootTypes.has(typeDef.name)) {
        droppedRoots.push(`${typeDef.name} (${typeDef.fields?.length ?? 0} field(s))`);
        continue;
      }

      const schema = convertTypeToSchema(typeDef, types, customScalars, warnings);
      if (schema) {
        openApiDoc.components.schemas[typeDef.name] = schema;
      }
    }
    if (droppedRoots.length > 0) {
      warnings.push(
        `Dropped ${droppedRoots.length} root operation type(s): ${droppedRoots.join(', ')}. Queries, mutations and subscriptions are not imported; only the types they use become classes.`
      );
    }

    if (Object.keys(openApiDoc.components.schemas).length === 0) {
      return {
        success: false,
        document: null,
        error: 'No convertible types found in GraphQL schema',
        warnings
      };
    }

    return {
      success: true,
      document: openApiDoc,
      warnings
    };
  } catch (error) {
    return {
      success: false,
      document: null,
      error: `Conversion failed: ${error instanceof Error ? error.message : String(error)}`,
      warnings
    };
  }
}

/**
 * Check if a type of an introspection result is a root operation type or an introspection type.
 */
function isBuiltInType(name: string): boolean {
  return ['Query', 'Mutation', 'Subscription', '__Schema', '__Type', '__TypeKind',
          '__Field', '__InputValue', '__EnumValue', '__Directive', '__DirectiveLocation'].includes(name);
}

/**
 * Extract a title from the types or filename
 */
function extractTitle(types: GraphQLTypeDef[], rootTypes: Set<string>, filename?: string): string {
  // The description of the query root type, when it has one
  for (const type of types) {
    if (type.kind === 'type' && rootTypes.has(type.name) && type.description) {
      return type.description.split('\n')[0].trim();
    }
  }

  if (filename) {
    const name = filename
      .replace(/\.(graphql|gql|graphqls)$/i, '')
      .replace(/[-_]/g, ' ')
      .replace(/\b\w/g, c => c.toUpperCase());
    return name;
  }

  return 'GraphQL Schema';
}

/** What {@link parseGraphQLSDL} reads from a schema document. */
interface ParsedGraphQLSDL {
  /** Every type the document defines, extensions merged in, in declaration order. */
  types: GraphQLTypeDef[];
  /** The names of the root operation types (`Query`, `Mutation`, `Subscription`, or as `schema { … }` names them). */
  rootTypes: Set<string>;
}

/** The default root operation type names, used when the document has no `schema { … }` definition. */
const DEFAULT_ROOT_TYPES = ['Query', 'Mutation', 'Subscription'];

/**
 * Parse GraphQL SDL into type definitions, with the reference parser (`graphql`'s `parse`).
 *
 * - Every `type`, `input`, `interface`, `enum`, `union` and `scalar` definition is returned.
 * - `extend …` adds its fields, values, members, interfaces and directives to the type it extends;
 *   extending a type the document does not define (as in a federation subgraph) defines it.
 * - `directive @x on …` definitions, `schema { … }` and operations or fragments are not types:
 *   they are named in a warning. `schema { … }` only tells which types are the roots.
 *
 * @param content - The SDL text.
 * @param warnings - Collects one warning per kind of construct that is not imported.
 * @returns The types and the root operation type names.
 * @throws GraphQLError when the text is not valid GraphQL SDL (the message names line and column).
 */
function parseGraphQLSDL(content: string, warnings: string[]): ParsedGraphQLSDL {
  const document = parse(content, { noLocation: true });
  const byName = new Map<string, GraphQLTypeDef>();
  const rootTypes = new Set<string>();
  const directiveDefinitions: string[] = [];
  let executableCount = 0;
  let hasSchemaDefinition = false;

  /** The type a definition or extension adds to, created on first sight. */
  const typeFor = (kind: GraphQLTypeDef['kind'], name: string): GraphQLTypeDef => {
    let typeDef = byName.get(name);
    if (!typeDef) {
      typeDef = { kind, name };
      byName.set(name, typeDef);
    }
    return typeDef;
  };

  /** Add a node's directives and (for a definition) its description to the type. */
  const addCommon = (typeDef: GraphQLTypeDef, node: DefinitionNode): void => {
    const described = node as { description?: { value: string } };
    const description = described.description?.value.trim();
    if (description) typeDef.description = description;
    const directives = convertDirectiveNodes((node as { directives?: readonly ConstDirectiveNode[] }).directives);
    if (directives.length > 0) typeDef.directives = [...(typeDef.directives ?? []), ...directives];
  };

  for (const node of document.definitions) {
    switch (node.kind) {
      case Kind.OBJECT_TYPE_DEFINITION:
      case Kind.OBJECT_TYPE_EXTENSION:
      case Kind.INTERFACE_TYPE_DEFINITION:
      case Kind.INTERFACE_TYPE_EXTENSION: {
        const isObject = node.kind === Kind.OBJECT_TYPE_DEFINITION || node.kind === Kind.OBJECT_TYPE_EXTENSION;
        const typeDef = typeFor(isObject ? 'type' : 'interface', node.name.value);
        addCommon(typeDef, node);
        const interfaces = (node.interfaces ?? []).map((named) => named.name.value);
        if (interfaces.length > 0) {
          typeDef.interfaces = Array.from(new Set([...(typeDef.interfaces ?? []), ...interfaces]));
        }
        const fields = (node.fields ?? []).map(convertFieldNode);
        if (fields.length > 0) typeDef.fields = [...(typeDef.fields ?? []), ...fields];
        break;
      }
      case Kind.INPUT_OBJECT_TYPE_DEFINITION:
      case Kind.INPUT_OBJECT_TYPE_EXTENSION: {
        const typeDef = typeFor('input', node.name.value);
        addCommon(typeDef, node);
        const fields = (node.fields ?? []).map(convertInputFieldNode);
        if (fields.length > 0) typeDef.fields = [...(typeDef.fields ?? []), ...fields];
        break;
      }
      case Kind.ENUM_TYPE_DEFINITION:
      case Kind.ENUM_TYPE_EXTENSION: {
        const typeDef = typeFor('enum', node.name.value);
        addCommon(typeDef, node);
        const values = (node.values ?? []).map(convertEnumValueNode);
        if (values.length > 0) typeDef.enumValues = [...(typeDef.enumValues ?? []), ...values];
        break;
      }
      case Kind.UNION_TYPE_DEFINITION:
      case Kind.UNION_TYPE_EXTENSION: {
        const typeDef = typeFor('union', node.name.value);
        addCommon(typeDef, node);
        const members = (node.types ?? []).map((named) => named.name.value);
        if (members.length > 0) {
          typeDef.possibleTypes = Array.from(new Set([...(typeDef.possibleTypes ?? []), ...members]));
        }
        break;
      }
      case Kind.SCALAR_TYPE_DEFINITION:
      case Kind.SCALAR_TYPE_EXTENSION:
        addCommon(typeFor('scalar', node.name.value), node);
        break;
      case Kind.SCHEMA_DEFINITION:
      case Kind.SCHEMA_EXTENSION:
        hasSchemaDefinition = hasSchemaDefinition || node.kind === Kind.SCHEMA_DEFINITION;
        for (const operation of node.operationTypes ?? []) rootTypes.add(operation.type.name.value);
        break;
      case Kind.DIRECTIVE_DEFINITION:
        directiveDefinitions.push(`@${node.name.value}`);
        break;
      default:
        // Operations and fragments: a schema document should have none.
        executableCount++;
    }
  }

  // Without `schema { … }` the roots are the types with the default names.
  if (!hasSchemaDefinition) {
    for (const name of DEFAULT_ROOT_TYPES) rootTypes.add(name);
  }

  if (directiveDefinitions.length > 0) {
    warnings.push(
      `Dropped ${directiveDefinitions.length} directive definition(s): ${directiveDefinitions.join(', ')}. Applied directives are kept as x-graphql-directive.`
    );
  }
  if (executableCount > 0) {
    warnings.push(`Dropped ${executableCount} operation or fragment definition(s): only type definitions are imported.`);
  }

  return { types: Array.from(byName.values()), rootTypes };
}

/**
 * Convert a type node (`[String!]!`) to a {@link GraphQLTypeRef}.
 *
 * @param node - The AST type node.
 * @returns The structured reference; a named type's kind is settled during conversion.
 */
function convertTypeNode(node: TypeNode): GraphQLTypeRef {
  if (node.kind === Kind.NON_NULL_TYPE) return { kind: 'NON_NULL', ofType: convertTypeNode(node.type) };
  if (node.kind === Kind.LIST_TYPE) return { kind: 'LIST', ofType: convertTypeNode(node.type) };
  return { kind: 'SCALAR', name: node.name.value };
}

/**
 * Convert a constant value (a default, a directive argument) to a plain value.
 *
 * @param node - The AST value node.
 * @returns Strings, numbers, booleans and `null` as themselves; an enum value as its name; a list
 * or an input object as its SDL text (`[1, 2]`, `{a: 1}`).
 */
function convertValueNode(node: ConstValueNode): unknown {
  switch (node.kind) {
    case Kind.NULL:
      return null;
    case Kind.BOOLEAN:
      return node.value;
    case Kind.INT:
      return parseInt(node.value, 10);
    case Kind.FLOAT:
      return parseFloat(node.value);
    case Kind.STRING:
    case Kind.ENUM:
      return node.value;
    default:
      return print(node);
  }
}

/**
 * Convert applied directives (`@key(fields: "id") @deprecated`) to {@link GraphQLDirective}s.
 *
 * @param nodes - The AST directive nodes of a type, field, argument or enum value.
 * @returns The directives in order, each with its arguments when it has any.
 */
function convertDirectiveNodes(nodes: readonly ConstDirectiveNode[] | undefined): GraphQLDirective[] {
  return (nodes ?? []).map((node) => {
    const directive: GraphQLDirective = { name: node.name.value };
    const args = Object.fromEntries(
      (node.arguments ?? []).map((argument) => [argument.name.value, convertValueNode(argument.value)])
    );
    if (Object.keys(args).length > 0) directive.arguments = args;
    return directive;
  });
}

/**
 * Convert a field of an object or interface type, with its arguments.
 *
 * @param node - The AST field definition.
 * @returns The parsed field.
 */
function convertFieldNode(node: FieldDefinitionNode): GraphQLField {
  const field: GraphQLField = {
    name: node.name.value,
    description: node.description?.value.trim() || undefined,
    type: convertTypeNode(node.type)
  };
  const directives = convertDirectiveNodes(node.directives);
  if (directives.length > 0) field.directives = directives;
  if (node.arguments && node.arguments.length > 0) {
    field.arguments = node.arguments.map((argument) => ({
      name: argument.name.value,
      description: argument.description?.value.trim() || undefined,
      type: convertTypeNode(argument.type),
      defaultValue: argument.defaultValue ? convertValueNode(argument.defaultValue) : undefined
    }));
  }
  return field;
}

/**
 * Convert a field of an input type. Its default value (`limit: Int = 10`) is kept.
 *
 * @param node - The AST input value definition.
 * @returns The parsed field.
 */
function convertInputFieldNode(node: InputValueDefinitionNode): GraphQLField {
  const field: GraphQLField = {
    name: node.name.value,
    description: node.description?.value.trim() || undefined,
    type: convertTypeNode(node.type)
  };
  const directives = convertDirectiveNodes(node.directives);
  if (directives.length > 0) field.directives = directives;
  if (node.defaultValue) {
    field.hasDefault = true;
    field.defaultValue = convertValueNode(node.defaultValue);
  }
  return field;
}

/**
 * Convert one value of an enum.
 *
 * @param node - The AST enum value definition.
 * @returns The value's name, description and applied directives.
 */
function convertEnumValueNode(node: EnumValueDefinitionNode): {
  name: string;
  description?: string;
  directives?: GraphQLDirective[];
} {
  const directives = convertDirectiveNodes(node.directives);
  return {
    name: node.name.value,
    description: node.description?.value.trim() || undefined,
    ...(directives.length > 0 ? { directives } : {})
  };
}

/**
 * The OpenAPI extension that carries a type's, field's or enum value's applied GraphQL directives (#2775).
 */
export const GRAPHQL_DIRECTIVE_EXTENSION = 'x-graphql-directive';

/**
 * The enum-schema extension mapping each enum value to its applied directives (#2775) — an enum value has
 * no schema of its own to carry {@link GRAPHQL_DIRECTIVE_EXTENSION}.
 */
export const GRAPHQL_ENUM_VALUE_DIRECTIVES_EXTENSION = 'x-graphql-enum-value-directives';

/**
 * Put a construct's applied directives on its OpenAPI schema as {@link GRAPHQL_DIRECTIVE_EXTENSION}.
 *
 * @param schema - The schema (or property) the construct became; returned as is when it has no directives.
 * @param directives - The construct's applied directives.
 * @returns The schema, with the extension when there is at least one directive.
 */
function withDirectives<T extends object | null>(schema: T, directives?: GraphQLDirective[]): T {
  if (!schema || !directives || directives.length === 0) return schema;
  return { ...schema, [GRAPHQL_DIRECTIVE_EXTENSION]: directives.map((d) => ({ ...d })) } as T;
}

/**
 * Convert a GraphQL type definition to an OpenAPI schema
 */
function convertTypeToSchema(
  typeDef: GraphQLTypeDef,
  allTypes: GraphQLTypeDef[],
  customScalars: Set<string>,
  warnings: string[]
) {
  return withDirectives(convertTypeKindToSchema(typeDef, allTypes, customScalars, warnings), typeDef.directives);
}

/**
 * Convert a GraphQL type definition to an OpenAPI schema by its kind (without its applied directives).
 */
function convertTypeKindToSchema(
  typeDef: GraphQLTypeDef,
  allTypes: GraphQLTypeDef[],
  customScalars: Set<string>,
  warnings: string[]
): any {
  switch (typeDef.kind) {
    case 'type':
    case 'input':
      return convertObjectType(typeDef, allTypes, customScalars, warnings);

    case 'interface':
      return convertInterfaceType(typeDef, allTypes, customScalars, warnings);

    case 'enum':
      return convertEnumType(typeDef);

    case 'union':
      return convertUnionType(typeDef, warnings);

    case 'scalar':
      return convertScalarType(typeDef, customScalars);

    default:
      warnings.push(`Unknown type kind: ${typeDef.kind}`);
      return null;
  }
}

/**
 * Convert object/input type to OpenAPI schema
 */
function convertObjectType(
  typeDef: GraphQLTypeDef,
  allTypes: GraphQLTypeDef[],
  customScalars: Set<string>,
  warnings: string[]
): any {
  const schema: any = {
    type: 'object',
    description: typeDef.description
  };

  // Handle interfaces (allOf)
  if (typeDef.interfaces && typeDef.interfaces.length > 0) {
    const allOf: any[] = typeDef.interfaces.map(intf => ({
      $ref: `#/components/schemas/${intf}`
    }));

    // Add the type's own properties
    const ownSchema: any = { type: 'object' };
    if (typeDef.fields && typeDef.fields.length > 0) {
      const { properties, required } = convertFields(typeDef.fields, allTypes, customScalars, warnings);
      if (Object.keys(properties).length > 0) {
        ownSchema.properties = properties;
      }
      if (required.length > 0) {
        ownSchema.required = required;
      }
    }

    allOf.push(ownSchema);

    return {
      description: typeDef.description,
      allOf
    };
  }

  // No interfaces - simple object
  if (typeDef.fields && typeDef.fields.length > 0) {
    const { properties, required } = convertFields(typeDef.fields, allTypes, customScalars, warnings);
    if (Object.keys(properties).length > 0) {
      schema.properties = properties;
    }
    if (required.length > 0) {
      schema.required = required;
    }
  }

  return schema;
}

/**
 * Convert interface type to OpenAPI schema
 */
function convertInterfaceType(
  typeDef: GraphQLTypeDef,
  allTypes: GraphQLTypeDef[],
  customScalars: Set<string>,
  warnings: string[]
): any {
  const schema: any = {
    type: 'object',
    description: typeDef.description,
    'x-graphql-interface': true
  };

  if (typeDef.fields && typeDef.fields.length > 0) {
    const { properties, required } = convertFields(typeDef.fields, allTypes, customScalars, warnings);
    if (Object.keys(properties).length > 0) {
      schema.properties = properties;
    }
    if (required.length > 0) {
      schema.required = required;
    }
  }

  return schema;
}

/**
 * Convert enum type to OpenAPI schema
 */
function convertEnumType(typeDef: GraphQLTypeDef): any {
  const schema: any = {
    type: 'string',
    description: typeDef.description
  };

  if (typeDef.enumValues && typeDef.enumValues.length > 0) {
    schema.enum = typeDef.enumValues.map(v => v.name);

    // Add descriptions as x-enum-descriptions if any values have descriptions
    const descriptions = typeDef.enumValues
      .filter(v => v.description)
      .map(v => ({ value: v.name, description: v.description }));

    if (descriptions.length > 0) {
      schema['x-enum-descriptions'] = descriptions;
    }

    // Applied directives per enum value (#2775), e.g. `RETIRED @deprecated(reason: "…")`.
    const valueDirectives = Object.fromEntries(
      typeDef.enumValues
        .filter((v) => v.directives && v.directives.length > 0)
        .map((v) => [v.name, v.directives!.map((d) => ({ ...d }))])
    );
    if (Object.keys(valueDirectives).length > 0) {
      schema[GRAPHQL_ENUM_VALUE_DIRECTIVES_EXTENSION] = valueDirectives;
    }
  }

  return schema;
}

/**
 * Convert union type to OpenAPI schema
 */
function convertUnionType(typeDef: GraphQLTypeDef, warnings: string[]): any {
  if (!typeDef.possibleTypes || typeDef.possibleTypes.length === 0) {
    warnings.push(`Union "${typeDef.name}" has no possible types`);
    return { type: 'object' };
  }

  return {
    description: typeDef.description,
    oneOf: typeDef.possibleTypes.map(t => ({
      $ref: `#/components/schemas/${t}`
    }))
  };
}

/**
 * Convert scalar type to OpenAPI schema
 */
function convertScalarType(typeDef: GraphQLTypeDef, customScalars: Set<string>): any {
  // Check if it's a known scalar
  if (GRAPHQL_SCALAR_MAPPINGS[typeDef.name]) {
    return {
      ...GRAPHQL_SCALAR_MAPPINGS[typeDef.name],
      description: typeDef.description
    };
  }

  // Custom scalar - treat as string
  return {
    type: 'string',
    description: typeDef.description || `Custom GraphQL scalar: ${typeDef.name}`,
    'x-graphql-scalar': typeDef.name
  };
}

/**
 * Convert fields to OpenAPI properties
 */
function convertFields(
  fields: GraphQLField[],
  allTypes: GraphQLTypeDef[],
  customScalars: Set<string>,
  warnings: string[]
): { properties: Record<string, any>; required: string[] } {
  const properties: Record<string, any> = {};
  const required: string[] = [];

  for (const field of fields) {
    const { schema, isRequired } = convertTypeRef(field.type, allTypes, customScalars, warnings);

    const property: any = { ...schema };
    if (field.description) {
      property.description = field.description;
    }
    if (field.hasDefault) {
      property.default = field.defaultValue;
    }

    // Add argument info as extension if present
    if (field.arguments && field.arguments.length > 0) {
      property['x-graphql-arguments'] = field.arguments.map(arg => ({
        name: arg.name,
        description: arg.description,
        type: typeRefToString(arg.type),
        defaultValue: arg.defaultValue
      }));
    }

    properties[field.name] = withDirectives(property, field.directives);

    if (isRequired) {
      required.push(field.name);
    }
  }

  return { properties, required };
}

/**
 * Convert a type reference to an OpenAPI schema
 */
function convertTypeRef(
  typeRef: GraphQLTypeRef,
  allTypes: GraphQLTypeDef[],
  customScalars: Set<string>,
  warnings: string[]
): { schema: any; isRequired: boolean } {
  let isRequired = false;

  // Handle non-null wrapper
  if (typeRef.kind === 'NON_NULL') {
    isRequired = true;
    if (typeRef.ofType) {
      const result = convertTypeRef(typeRef.ofType, allTypes, customScalars, warnings);
      return { schema: result.schema, isRequired: true };
    }
  }

  // Handle list
  if (typeRef.kind === 'LIST') {
    if (typeRef.ofType) {
      const innerResult = convertTypeRef(typeRef.ofType, allTypes, customScalars, warnings);
      return {
        schema: {
          type: 'array',
          items: innerResult.schema
        },
        isRequired
      };
    }
  }

  // Named type
  if (typeRef.name) {
    // A type the schema itself defines (other than as a scalar) is referenced, even when a
    // well-known scalar has the same name (`type Date { … }`, `enum Currency { … }`).
    const defined = allTypes.find((t) => t.name === typeRef.name);
    if (defined && defined.kind !== 'scalar') {
      return {
        schema: { $ref: `#/components/schemas/${typeRef.name}` },
        isRequired
      };
    }

    // Check if it's a built-in scalar
    if (GRAPHQL_SCALAR_MAPPINGS[typeRef.name]) {
      return {
        schema: { ...GRAPHQL_SCALAR_MAPPINGS[typeRef.name] },
        isRequired
      };
    }

    // Check if it's a custom scalar
    if (customScalars.has(typeRef.name)) {
      return {
        schema: {
          type: 'string',
          'x-graphql-scalar': typeRef.name
        },
        isRequired
      };
    }

    // Reference to another type
    return {
      schema: { $ref: `#/components/schemas/${typeRef.name}` },
      isRequired
    };
  }

  // Fallback
  return { schema: { type: 'string' }, isRequired };
}

/**
 * Convert type reference back to string for display
 */
function typeRefToString(typeRef: GraphQLTypeRef): string {
  if (typeRef.kind === 'NON_NULL' && typeRef.ofType) {
    return typeRefToString(typeRef.ofType) + '!';
  }
  if (typeRef.kind === 'LIST' && typeRef.ofType) {
    return '[' + typeRefToString(typeRef.ofType) + ']';
  }
  return typeRef.name || 'Unknown';
}

/**
 * Check if content looks like a GraphQL schema
 */
export function isGraphQL(content: string): boolean {
  if (!content || typeof content !== 'string') {
    return false;
  }

  const trimmed = content.trim();

  // A JSON or YAML document is never GraphQL SDL, whatever words its descriptions use.
  if (looksLikeStructuredDocument(trimmed)) return false;

  // Check for common GraphQL keywords
  const graphqlPatterns = [
    /^\s*type\s+\w+/m,
    /^\s*input\s+\w+/m,
    /^\s*interface\s+\w+/m,
    /^\s*enum\s+\w+/m,
    /^\s*union\s+\w+/m,
    /^\s*scalar\s+\w+/m,
    /^\s*schema\s*\{/m,
    /^\s*extend\s+type\s+/m,
    /^\s*directive\s+@/m,
  ];

  return graphqlPatterns.some(pattern => pattern.test(trimmed));
}

/**
 * Check if content is a GraphQL document (parsed object)
 * This handles the case where content has been parsed as JSON/YAML
 * but is actually a GraphQL introspection result
 */
export function isGraphQLIntrospection(doc: any): boolean {
  if (!doc || typeof doc !== 'object') {
    return false;
  }

  // Check for introspection query result
  if (doc.__schema && doc.__schema.types) {
    return true;
  }

  // Check for data wrapper
  if (doc.data && doc.data.__schema && doc.data.__schema.types) {
    return true;
  }

  return false;
}

/**
 * Convert GraphQL introspection result to OpenAPI
 */
export function convertGraphQLIntrospectionToOpenAPI(
  introspectionResult: any,
  filename?: string
): GraphQLConversionResult {
  const warnings: string[] = [];

  try {
    const schema = introspectionResult.__schema || introspectionResult.data?.__schema;

    if (!schema || !schema.types) {
      return {
        success: false,
        document: null,
        error: 'Invalid GraphQL introspection result',
        warnings: []
      };
    }

    // Create OpenAPI document
    const openApiDoc: any = {
      openapi: '3.1.0',
      info: {
        title: filename ? filename.replace(/\.(json|graphql)$/i, '') : 'GraphQL Schema',
        version: '1.0.0',
        description: 'Converted from GraphQL introspection result'
      },
      components: {
        schemas: {}
      }
    };

    // Convert types
    for (const type of schema.types) {
      // Skip built-in types
      if (type.name.startsWith('__') || isBuiltInType(type.name)) {
        continue;
      }

      const converted = convertIntrospectionType(type, warnings);
      if (converted) {
        openApiDoc.components.schemas[type.name] = converted;
      }
    }

    if (Object.keys(openApiDoc.components.schemas).length === 0) {
      return {
        success: false,
        document: null,
        error: 'No convertible types found in GraphQL introspection result',
        warnings
      };
    }

    return {
      success: true,
      document: openApiDoc,
      warnings
    };
  } catch (error) {
    return {
      success: false,
      document: null,
      error: `Conversion failed: ${error instanceof Error ? error.message : String(error)}`,
      warnings
    };
  }
}

/**
 * Convert an introspection type to OpenAPI schema
 */
function convertIntrospectionType(type: any, warnings: string[]): any {
  switch (type.kind) {
    case 'OBJECT':
    case 'INPUT_OBJECT':
      return convertIntrospectionObjectType(type, warnings);

    case 'INTERFACE':
      return convertIntrospectionInterfaceType(type, warnings);

    case 'ENUM':
      return {
        type: 'string',
        description: type.description,
        enum: type.enumValues?.map((v: any) => v.name) || []
      };

    case 'UNION':
      return {
        description: type.description,
        oneOf: type.possibleTypes?.map((t: any) => ({
          $ref: `#/components/schemas/${t.name}`
        })) || []
      };

    case 'SCALAR':
      if (GRAPHQL_SCALAR_MAPPINGS[type.name]) {
        return { ...GRAPHQL_SCALAR_MAPPINGS[type.name], description: type.description };
      }
      return {
        type: 'string',
        description: type.description || `Custom scalar: ${type.name}`,
        'x-graphql-scalar': type.name
      };

    default:
      warnings.push(`Unknown introspection type kind: ${type.kind}`);
      return null;
  }
}

/**
 * Convert introspection object type
 */
function convertIntrospectionObjectType(type: any, warnings: string[]): any {
  const schema: any = {
    type: 'object',
    description: type.description
  };

  if (type.fields && type.fields.length > 0) {
    const properties: Record<string, any> = {};
    const required: string[] = [];

    for (const field of type.fields) {
      const { schema: propSchema, isRequired } = convertIntrospectionTypeRef(field.type);
      properties[field.name] = {
        ...propSchema,
        description: field.description
      };
      if (isRequired) {
        required.push(field.name);
      }
    }

    if (Object.keys(properties).length > 0) {
      schema.properties = properties;
    }
    if (required.length > 0) {
      schema.required = required;
    }
  }

  // Handle inputFields for INPUT_OBJECT
  if (type.inputFields && type.inputFields.length > 0) {
    const properties: Record<string, any> = {};
    const required: string[] = [];

    for (const field of type.inputFields) {
      const { schema: propSchema, isRequired } = convertIntrospectionTypeRef(field.type);
      properties[field.name] = {
        ...propSchema,
        description: field.description
      };
      if (isRequired) {
        required.push(field.name);
      }
    }

    if (Object.keys(properties).length > 0) {
      schema.properties = properties;
    }
    if (required.length > 0) {
      schema.required = required;
    }
  }

  return schema;
}

/**
 * Convert introspection interface type
 */
function convertIntrospectionInterfaceType(type: any, warnings: string[]): any {
  const schema = convertIntrospectionObjectType(type, warnings);
  schema['x-graphql-interface'] = true;
  return schema;
}

/**
 * Convert introspection type reference
 */
function convertIntrospectionTypeRef(typeRef: any): { schema: any; isRequired: boolean } {
  if (!typeRef) {
    return { schema: { type: 'string' }, isRequired: false };
  }

  if (typeRef.kind === 'NON_NULL') {
    const result = convertIntrospectionTypeRef(typeRef.ofType);
    return { schema: result.schema, isRequired: true };
  }

  if (typeRef.kind === 'LIST') {
    const innerResult = convertIntrospectionTypeRef(typeRef.ofType);
    return {
      schema: { type: 'array', items: innerResult.schema },
      isRequired: false
    };
  }

  // Named type
  if (typeRef.name) {
    if (GRAPHQL_SCALAR_MAPPINGS[typeRef.name]) {
      return { schema: { ...GRAPHQL_SCALAR_MAPPINGS[typeRef.name] }, isRequired: false };
    }
    return { schema: { $ref: `#/components/schemas/${typeRef.name}` }, isRequired: false };
  }

  return { schema: { type: 'string' }, isRequired: false };
}

