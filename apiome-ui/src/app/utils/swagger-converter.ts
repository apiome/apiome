/**
 * Swagger 2.x to OpenAPI 3.1.x Converter
 *
 * Converts Swagger 2.0 (OpenAPI 2.0) specifications to OpenAPI 3.1.x format
 * for compatibility with the Apiome import system.
 */

/**
 * Result of a Swagger to OpenAPI conversion
 */
export interface SwaggerConversionResult {
  success: boolean;
  document: any;
  error?: string;
  warnings: string[];
}

/**
 * Converts a Swagger 2.x specification to OpenAPI 3.1.x format
 *
 * @param swaggerDoc - The parsed Swagger 2.x document
 * @returns The converted OpenAPI 3.1.x document with conversion metadata
 */
export function convertSwaggerToOpenAPI(swaggerDoc: any): SwaggerConversionResult {
  const warnings: string[] = [];

  try {
    // Validate input
    if (!swaggerDoc || typeof swaggerDoc !== 'object') {
      return {
        success: false,
        document: null,
        error: 'Invalid Swagger document: expected an object',
        warnings: []
      };
    }

    if (!isSwagger2(swaggerDoc)) {
      const raw = swaggerDoc.swagger;
      return {
        success: false,
        document: null,
        error: `Invalid Swagger version: expected 2.x, got ${raw}`,
        warnings: []
      };
    }

    // Create OpenAPI 3.1.0 base structure
    const openApiDoc: any = {
      openapi: '3.1.0',
      info: convertInfo(swaggerDoc.info),
      components: {
        schemas: {}
      }
    };

    // Convert servers from host/basePath/schemes
    if (swaggerDoc.host || swaggerDoc.basePath) {
      openApiDoc.servers = convertServers(swaggerDoc);
    }

    // Convert security definitions to security schemes
    if (swaggerDoc.securityDefinitions) {
      openApiDoc.components.securitySchemes = convertSecurityDefinitions(
        swaggerDoc.securityDefinitions,
        warnings
      );
    }

    // Convert definitions to components/schemas
    if (isPlainObject(swaggerDoc.definitions)) {
      openApiDoc.components.schemas = convertDefinitions(swaggerDoc.definitions, warnings);
    }

    // Top-level `responses` become `components.responses`, so that a
    // `{ $ref: '#/responses/NotFound' }` (rewritten to `#/components/responses/NotFound`) resolves.
    if (isPlainObject(swaggerDoc.responses)) {
      const shared = convertResponses(
        swaggerDoc.responses,
        swaggerDoc.produces,
        warnings,
        'responses'
      );
      if (Object.keys(shared).length > 0) {
        openApiDoc.components.responses = shared;
      }
    }

    // Top-level `parameters` become `components.parameters` (path, query and header parameters) and
    // `components.requestBodies` (body parameters). Operations still get them inlined.
    if (isPlainObject(swaggerDoc.parameters)) {
      convertSharedParameters(swaggerDoc, openApiDoc.components, warnings);
    }

    // Convert paths
    if (isPlainObject(swaggerDoc.paths)) {
      openApiDoc.paths = convertPaths(swaggerDoc.paths, swaggerDoc, warnings);
    }

    // Convert global security
    if (swaggerDoc.security) {
      openApiDoc.security = swaggerDoc.security;
    }

    // Convert tags
    if (swaggerDoc.tags) {
      openApiDoc.tags = swaggerDoc.tags;
    }

    // Convert external docs
    if (swaggerDoc.externalDocs) {
      openApiDoc.externalDocs = swaggerDoc.externalDocs;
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
 * Convert info object (mostly compatible, but add contact/license if missing)
 */
function convertInfo(info: any): any {
  if (!info) {
    return {
      title: 'Converted API',
      version: '1.0.0'
    };
  }

  return {
    title: info.title || 'Converted API',
    version: info.version || '1.0.0',
    description: info.description,
    termsOfService: info.termsOfService,
    contact: info.contact,
    license: info.license
  };
}

/**
 * Whether a value is a plain (non-array) object.
 *
 * @param value - Any value read from the Swagger document.
 * @returns `true` for an object that is not `null` and not an array.
 */
function isPlainObject(value: unknown): value is Record<string, any> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * Convert host/basePath/schemes to servers array.
 *
 * A document with a `basePath` and no `host` is served from wherever the document itself is: it
 * becomes one relative server URL (the base path). No host is invented.
 *
 * @param swaggerDoc - The Swagger 2.x document.
 * @returns The OpenAPI `servers` array.
 */
function convertServers(swaggerDoc: any): any[] {
  const servers: any[] = [];
  const basePath = typeof swaggerDoc.basePath === 'string' && swaggerDoc.basePath ? swaggerDoc.basePath : '/';

  if (typeof swaggerDoc.host !== 'string' || !swaggerDoc.host) {
    return [{ url: basePath }];
  }

  const declared = Array.isArray(swaggerDoc.schemes)
    ? swaggerDoc.schemes.filter((scheme: unknown): scheme is string => typeof scheme === 'string' && scheme !== '')
    : [];
  const schemes: string[] = declared.length > 0 ? declared : ['https'];

  for (const scheme of schemes) {
    servers.push({
      url: `${scheme}://${swaggerDoc.host}${basePath}`,
      description: `${scheme.toUpperCase()} server`
    });
  }

  return servers;
}

/**
 * Convert security definitions to OpenAPI 3.x security schemes
 */
function convertSecurityDefinitions(securityDefs: any, warnings: string[]): any {
  const securitySchemes: any = {};

  if (!isPlainObject(securityDefs)) {
    warnings.push('Skipped securityDefinitions: expected an object');
    return securitySchemes;
  }

  for (const [name, def] of Object.entries<any>(securityDefs)) {
    if (!isPlainObject(def)) {
      warnings.push(`Skipped security definition '${name}': expected an object`);
      continue;
    }
    switch (def.type) {
      case 'basic':
        securitySchemes[name] = {
          type: 'http',
          scheme: 'basic',
          description: def.description
        };
        break;

      case 'apiKey':
        securitySchemes[name] = {
          type: 'apiKey',
          name: def.name,
          in: def.in,
          description: def.description
        };
        break;

      case 'oauth2':
        securitySchemes[name] = convertOAuth2(def, warnings);
        break;

      default:
        warnings.push(`Unknown security type '${def.type}' for '${name}'`);
        securitySchemes[name] = {
          type: 'apiKey',
          name: name,
          in: 'header',
          description: def.description || 'Unknown security type'
        };
    }
  }

  return securitySchemes;
}

/**
 * Convert OAuth2 security definition
 */
function convertOAuth2(def: any, warnings: string[]): any {
  const oauth2: any = {
    type: 'oauth2',
    description: def.description,
    flows: {}
  };

  switch (def.flow) {
    case 'implicit':
      oauth2.flows.implicit = {
        authorizationUrl: def.authorizationUrl,
        scopes: def.scopes || {}
      };
      break;

    case 'password':
      oauth2.flows.password = {
        tokenUrl: def.tokenUrl,
        scopes: def.scopes || {}
      };
      break;

    case 'application':
      oauth2.flows.clientCredentials = {
        tokenUrl: def.tokenUrl,
        scopes: def.scopes || {}
      };
      break;

    case 'accessCode':
      oauth2.flows.authorizationCode = {
        authorizationUrl: def.authorizationUrl,
        tokenUrl: def.tokenUrl,
        scopes: def.scopes || {}
      };
      break;

    default:
      warnings.push(`Unknown OAuth2 flow '${def.flow}'`);
      // Default to implicit
      oauth2.flows.implicit = {
        authorizationUrl: def.authorizationUrl || 'https://example.com/oauth/authorize',
        scopes: def.scopes || {}
      };
  }

  return oauth2;
}

/**
 * Convert Swagger 2.x definitions to OpenAPI 3.1 schemas
 */
function convertDefinitions(definitions: any, warnings: string[]): any {
  const schemas: any = {};

  for (const [name, schema] of Object.entries<any>(definitions)) {
    schemas[name] = convertSchema(schema, warnings, name);
  }

  return schemas;
}

/**
 * Convert a single schema from Swagger 2.x to OpenAPI 3.1 format
 */
function convertSchema(schema: any, warnings: string[], context?: string): any {
  if (!schema || typeof schema !== 'object') {
    return schema;
  }

  const converted: any = { ...schema };

  // Convert $ref paths from #/definitions/ to #/components/schemas/
  if (converted.$ref && typeof converted.$ref === 'string') {
    converted.$ref = converted.$ref.replace(
      /^#\/definitions\//,
      '#/components/schemas/'
    );
    return converted;
  }

  // Convert x-nullable to nullable (Swagger 2.x extension to OpenAPI 3.0 style)
  // Then convert to type array for OpenAPI 3.1
  if (converted['x-nullable'] === true || converted.nullable === true) {
    delete converted['x-nullable'];
    delete converted.nullable;

    // OpenAPI 3.1 uses type array for nullable
    if (converted.type && converted.type !== 'null') {
      converted.type = [converted.type, 'null'];
    }
    warnings.push(`Converted nullable type at ${context || 'unknown'}`);
  }

  // Draft-4 boolean exclusiveMinimum / exclusiveMaximum become the 2020-12 numeric form.
  convertExclusiveBounds(converted);

  // Convert properties recursively
  if (isPlainObject(converted.properties)) {
    const newProperties: any = {};
    for (const [propName, propSchema] of Object.entries<any>(converted.properties)) {
      newProperties[propName] = convertSchema(propSchema, warnings, `${context}.${propName}`);
    }
    converted.properties = newProperties;
  }

  // Convert items in array types
  if (converted.items) {
    if (Array.isArray(converted.items)) {
      converted.items = converted.items.map((item: any, index: number) =>
        convertSchema(item, warnings, `${context}.items[${index}]`)
      );
    } else {
      converted.items = convertSchema(converted.items, warnings, `${context}.items`);
    }
  }

  // Convert allOf/anyOf/oneOf schemas recursively
  for (const keyword of ['allOf', 'anyOf', 'oneOf']) {
    if (converted[keyword] && Array.isArray(converted[keyword])) {
      converted[keyword] = converted[keyword].map((subSchema: any, index: number) =>
        convertSchema(subSchema, warnings, `${context}.${keyword}[${index}]`)
      );
    }
  }

  // Convert additionalProperties
  if (converted.additionalProperties && typeof converted.additionalProperties === 'object') {
    converted.additionalProperties = convertSchema(
      converted.additionalProperties,
      warnings,
      `${context}.additionalProperties`
    );
  }

  // Handle discriminator (Swagger 2.x vs OpenAPI 3.x format difference)
  if (converted.discriminator && typeof converted.discriminator === 'string') {
    // Swagger 2.x uses discriminator as a string property name
    // OpenAPI 3.x uses an object with propertyName
    converted.discriminator = {
      propertyName: converted.discriminator
    };
  }

  // Convert file type to binary string format
  if (converted.type === 'file') {
    converted.type = 'string';
    converted.format = 'binary';
    warnings.push(`Converted 'file' type to 'string' with 'binary' format at ${context || 'unknown'}`);
  }

  // Remove Swagger 2.x specific extensions that don't apply to schemas
  delete converted['x-example']; // Use example instead

  return converted;
}

/**
 * Rewrite draft-4 `exclusiveMinimum` / `exclusiveMaximum` (booleans that modify `minimum` /
 * `maximum`) to the JSON Schema 2020-12 form OpenAPI 3.1 uses (the bound itself, as a number).
 *
 * `{ minimum: 0, exclusiveMinimum: true }` becomes `{ exclusiveMinimum: 0 }`; a `false` flag, or a
 * `true` flag with no bound to apply to, is removed. A value that is already a number is kept.
 *
 * @param schema - The schema object to rewrite in place.
 */
function convertExclusiveBounds(schema: Record<string, unknown>): void {
  for (const [flag, bound] of [
    ['exclusiveMinimum', 'minimum'],
    ['exclusiveMaximum', 'maximum']
  ] as const) {
    if (typeof schema[flag] !== 'boolean') continue;
    if (schema[flag] === true && typeof schema[bound] === 'number') {
      schema[flag] = schema[bound];
      delete schema[bound];
    } else {
      delete schema[flag];
    }
  }
}

/**
 * Copy the document's top-level `parameters` into `components`.
 *
 * Path, query and header parameters go to `components.parameters`; a body parameter goes to
 * `components.requestBodies`. A `formData` parameter has no OpenAPI 3 component of its own (it is
 * one property of an operation's form body), so it is only inlined where an operation uses it.
 *
 * @param swaggerDoc - The Swagger 2.x document.
 * @param components - The OpenAPI `components` object, written in place.
 * @param warnings - Collects conversion warnings.
 */
function convertSharedParameters(swaggerDoc: any, components: any, warnings: string[]): void {
  const parameters: Record<string, unknown> = {};
  const requestBodies: Record<string, unknown> = {};

  for (const [name, raw] of Object.entries(swaggerDoc.parameters)) {
    const param = dereferenceSwaggerParameter(raw, swaggerDoc);
    if (!isPlainObject(param) || typeof param.$ref === 'string') {
      warnings.push(`Skipped shared parameter '${name}': not a parameter object`);
      continue;
    }
    if (param.in === 'body') {
      const { requestBody } = convertParameters(
        [param],
        swaggerDoc.consumes,
        swaggerDoc,
        warnings,
        `parameters.${name}`
      );
      if (requestBody) requestBodies[name] = requestBody;
    } else if (param.in !== 'formData') {
      parameters[name] = convertParameter(param, warnings, `parameters.${name}`);
    }
  }

  if (Object.keys(parameters).length > 0) components.parameters = parameters;
  if (Object.keys(requestBodies).length > 0) components.requestBodies = requestBodies;
}

/** Resolve `#/parameters/<Name>` against `swaggerDoc.parameters`. */
function resolveSwaggerParameterRef(ref: string, swaggerDoc: any): any | null {
  const m = ref.match(/^#\/parameters\/(.+)$/);
  if (!m) return null;
  const key = m[1];
  const pool = swaggerDoc?.parameters;
  if (!pool || typeof pool !== 'object') return null;
  const resolved = pool[key];
  return resolved && typeof resolved === 'object' ? resolved : null;
}

/**
 * Expand `{ $ref: '#/parameters/...' }` entries (common in Swagger 2.0) so conversion
 * produces real OpenAPI parameter objects with `name`, `in`, and `schema`.
 */
function dereferenceSwaggerParameter(
  param: any,
  swaggerDoc: any,
  seen: Set<string> = new Set()
): any {
  if (!param || typeof param !== 'object') return param;
  const ref = param.$ref;
  if (typeof ref !== 'string') return param;
  if (seen.has(ref)) return param;
  const resolved = resolveSwaggerParameterRef(ref, swaggerDoc);
  if (!resolved) return param;
  const nextSeen = new Set(seen);
  nextSeen.add(ref);
  return dereferenceSwaggerParameter(resolved, swaggerDoc, nextSeen);
}

/**
 * Convert paths from Swagger 2.x to OpenAPI 3.x format
 */
function convertPaths(paths: any, swaggerDoc: any, warnings: string[]): any {
  const convertedPaths: any = {};

  for (const [path, pathItem] of Object.entries<any>(paths)) {
    if (!isPlainObject(pathItem)) {
      warnings.push(`Skipped path '${path}': expected an object`);
      continue;
    }
    convertedPaths[path] = convertPathItem(pathItem, swaggerDoc, warnings, path);
  }

  return convertedPaths;
}

/**
 * Convert a single path item
 */
function convertPathItem(pathItem: any, swaggerDoc: any, warnings: string[], pathContext: string): any {
  const converted: any = {};

  // Copy path-level parameters
  if (Array.isArray(pathItem.parameters)) {
    converted.parameters = pathItem.parameters
      .map((param: unknown) => dereferenceSwaggerParameter(param, swaggerDoc))
      .filter((param: unknown) => {
        if (!isPlainObject(param)) {
          warnings.push(`Skipped a parameter at ${pathContext}: expected an object`);
          return false;
        }
        if (typeof param.$ref === 'string') {
          warnings.push(`Skipped parameter ${param.$ref} at ${pathContext}: the reference does not resolve`);
          return false;
        }
        return true;
      })
      .map((param: unknown) => convertParameter(param, warnings, pathContext));
  } else if (pathItem.parameters != null) {
    warnings.push(`Skipped parameters at ${pathContext}: expected an array`);
  }

  // Convert each HTTP method
  const httpMethods = ['get', 'put', 'post', 'delete', 'options', 'head', 'patch'];

  for (const method of httpMethods) {
    if (pathItem[method] != null && !isPlainObject(pathItem[method])) {
      warnings.push(`Skipped operation ${pathContext}.${method}: expected an object`);
      continue;
    }
    if (pathItem[method]) {
      converted[method] = convertOperation(
        pathItem[method],
        swaggerDoc,
        warnings,
        `${pathContext}.${method}`
      );
    }
  }

  return converted;
}

/**
 * Convert a single operation (method)
 */
function convertOperation(operation: any, swaggerDoc: any, warnings: string[], context: string): any {
  const converted: any = {
    ...operation,
    responses: {}
  };

  // Convert parameters
  if (operation.parameters != null && !Array.isArray(operation.parameters)) {
    warnings.push(`Skipped parameters at ${context}: expected an array`);
    delete converted.parameters;
  } else if (operation.parameters) {
    const { parameters, requestBody } = convertParameters(
      operation.parameters,
      operation.consumes || swaggerDoc.consumes,
      swaggerDoc,
      warnings,
      context
    );

    if (parameters.length > 0) {
      converted.parameters = parameters;
    } else {
      delete converted.parameters;
    }

    if (requestBody) {
      converted.requestBody = requestBody;
    }
  }

  // Convert responses
  if (operation.responses != null && !isPlainObject(operation.responses)) {
    warnings.push(`Skipped responses at ${context}: expected an object`);
  } else if (operation.responses) {
    converted.responses = convertResponses(
      operation.responses,
      operation.produces || swaggerDoc.produces,
      warnings,
      context
    );
  }

  // Remove Swagger 2.x specific fields
  delete converted.consumes;
  delete converted.produces;
  delete converted.schemes;

  return converted;
}

/**
 * Convert parameters and extract body parameter to requestBody
 */
function convertParameters(
  parameters: any[],
  consumes: string[] | undefined,
  swaggerDoc: any,
  warnings: string[],
  context: string
): { parameters: any[]; requestBody: any | null } {
  const convertedParams: any[] = [];
  let requestBody: any = null;
  /** The form body's schema (one object whose properties are the `formData` parameters). */
  let formSchema: { type: 'object'; properties: Record<string, unknown>; required?: string[] } | null = null;
  let formHasFile = false;
  const declaredTypes = Array.isArray(consumes)
    ? consumes.filter((type): type is string => typeof type === 'string' && type !== '')
    : [];

  for (const raw of parameters) {
    const param = dereferenceSwaggerParameter(raw, swaggerDoc);
    if (!isPlainObject(param)) {
      warnings.push(`Skipped a parameter at ${context}: expected an object`);
      continue;
    }
    if (typeof param.$ref === 'string') {
      warnings.push(`Skipped parameter ${param.$ref} at ${context}: the reference does not resolve`);
      continue;
    }
    if (param.in === 'body') {
      // Convert body parameter to requestBody
      requestBody = {
        description: param.description,
        required: param.required,
        content: {}
      };

      const contentTypes = declaredTypes.length > 0 ? declaredTypes : ['application/json'];
      for (const contentType of contentTypes) {
        requestBody.content[contentType] = {
          schema: convertSchema(param.schema, warnings, `${context}.body`)
        };
      }
    } else if (param.in === 'formData') {
      if (typeof param.name !== 'string' || !param.name) {
        warnings.push(`Skipped a formData parameter with no name at ${context}`);
        continue;
      }
      // Collect formData parameters into one object schema; its media types are chosen below.
      if (!formSchema) {
        formSchema = { type: 'object', properties: {} };
      }
      formSchema.properties[param.name] = convertFormDataParam(param, warnings, `${context}.${param.name}`);
      if (param.type === 'file') formHasFile = true;
      if (param.required) {
        formSchema.required = formSchema.required || [];
        formSchema.required.push(param.name);
      }
    } else {
      // Regular parameter (path, query, header, cookie)
      convertedParams.push(convertParameter(param, warnings, context));
    }
  }

  if (formSchema) {
    if (requestBody) {
      warnings.push(`Operation ${context} declares both a body and formData parameters; the formData parameters were dropped`);
    } else {
      requestBody = { content: {} };
      for (const contentType of formContentTypes(declaredTypes, formHasFile)) {
        requestBody.content[contentType] = { schema: formSchema };
      }
    }
  }

  return { parameters: convertedParams, requestBody };
}

/** The two media types a Swagger 2 `formData` body can be sent as. */
const FORM_URLENCODED = 'application/x-www-form-urlencoded';
const FORM_MULTIPART = 'multipart/form-data';

/**
 * Choose the media types of a `formData` request body.
 *
 * The operation's `consumes` decides: every form media type it lists is used. A file upload cannot
 * be sent urlencoded, so a body with a `file` parameter is always `multipart/form-data`. With no
 * form media type in `consumes`, a body without files defaults to urlencoded (as Swagger 2 does).
 *
 * @param consumes - The operation's (or the document's) `consumes` list.
 * @param hasFile - Whether any `formData` parameter is of type `file`.
 * @returns The media types to emit, never empty.
 */
function formContentTypes(consumes: string[], hasFile: boolean): string[] {
  if (hasFile) return [FORM_MULTIPART];
  const declared = consumes
    .map((type) => type.split(';')[0].trim().toLowerCase())
    .filter((type) => type === FORM_URLENCODED || type === FORM_MULTIPART);
  return declared.length > 0 ? Array.from(new Set(declared)) : [FORM_URLENCODED];
}

/**
 * Convert a single parameter
 */
function convertParameter(param: any, warnings: string[], context: string): any {
  const converted: any = {
    name: param.name,
    in: param.in,
    description: param.description,
    required: param.required
  };

  // Convert schema for non-body parameters (in Swagger 2.x, these have type directly)
  if (param.type) {
    converted.schema = {
      type: param.type,
      format: param.format,
      enum: param.enum,
      default: param.default,
      minimum: param.minimum,
      maximum: param.maximum,
      exclusiveMinimum: param.exclusiveMinimum,
      exclusiveMaximum: param.exclusiveMaximum,
      multipleOf: param.multipleOf,
      minLength: param.minLength,
      maxLength: param.maxLength,
      pattern: param.pattern,
      minItems: param.minItems,
      maxItems: param.maxItems,
      uniqueItems: param.uniqueItems
    };
    convertExclusiveBounds(converted.schema);

    // Handle array type
    if (param.type === 'array' && param.items) {
      converted.schema.items = convertSchema(param.items, warnings, `${context}.${param.name}.items`);
    }

    // Clean up undefined values
    Object.keys(converted.schema).forEach(key => {
      if (converted.schema[key] === undefined) {
        delete converted.schema[key];
      }
    });
  } else if (param.schema) {
    converted.schema = convertSchema(param.schema, warnings, `${context}.${param.name}`);
  }

  // Handle allowEmptyValue
  if (param.allowEmptyValue !== undefined) {
    converted.allowEmptyValue = param.allowEmptyValue;
  }

  // Handle style/explode (from collectionFormat)
  if (param.collectionFormat) {
    switch (param.collectionFormat) {
      case 'csv':
        converted.style = 'form';
        converted.explode = false;
        break;
      case 'ssv':
        converted.style = 'spaceDelimited';
        converted.explode = false;
        break;
      case 'tsv':
        warnings.push(`Tab-separated collection format not supported at ${context}.${param.name}`);
        converted.style = 'pipeDelimited';
        converted.explode = false;
        break;
      case 'pipes':
        converted.style = 'pipeDelimited';
        converted.explode = false;
        break;
      case 'multi':
        converted.style = 'form';
        converted.explode = true;
        break;
    }
  }

  return converted;
}

/**
 * Convert a formData parameter to a property of the form body's schema.
 *
 * @param param - The Swagger 2.x `formData` parameter.
 * @param warnings - Collects conversion warnings.
 * @param context - Where the parameter is, for warnings.
 * @returns The property's schema; a `file` parameter becomes a binary string.
 */
function convertFormDataParam(param: Record<string, any>, warnings: string[], context: string): Record<string, unknown> {
  const schema: Record<string, unknown> = {
    type: param.type === 'file' ? 'string' : param.type,
    description: param.description
  };

  if (param.format) schema.format = param.format;
  if (param.type === 'file') schema.format = 'binary';
  if (param.enum) schema.enum = param.enum;
  if (param.default !== undefined) schema.default = param.default;
  if (param.type === 'array' && param.items) {
    schema.items = convertSchema(param.items, warnings, `${context}.items`);
  }
  for (const key of [
    'minimum',
    'maximum',
    'exclusiveMinimum',
    'exclusiveMaximum',
    'minLength',
    'maxLength',
    'pattern',
    'minItems',
    'maxItems'
  ]) {
    if (param[key] !== undefined) schema[key] = param[key];
  }
  convertExclusiveBounds(schema);
  if (schema.description === undefined) delete schema.description;

  return schema;
}

/**
 * Convert responses from Swagger 2.x to OpenAPI 3.x format
 */
function convertResponses(
  responses: any,
  produces: string[] | undefined,
  warnings: string[],
  context: string
): any {
  const converted: any = {};

  for (const [statusCode, response] of Object.entries<any>(responses)) {
    converted[statusCode] = convertResponse(response, produces, warnings, `${context}.responses.${statusCode}`);
  }

  return converted;
}

/**
 * Convert a single response
 */
function convertResponse(
  response: any,
  produces: string[] | undefined,
  warnings: string[],
  context: string
): any {
  if (!isPlainObject(response)) {
    warnings.push(`Response at ${context} is not an object; an empty response was written`);
    return { description: 'No description' };
  }

  // A reference to a shared response: `#/responses/X` lives at `#/components/responses/X` now.
  if (typeof response.$ref === 'string') {
    return { $ref: response.$ref.replace(/^#\/responses\//, '#/components/responses/') };
  }

  const converted: any = {
    description: response.description || 'No description'
  };

  // Convert schema to content
  if (response.schema) {
    converted.content = {};
    const declared = Array.isArray(produces)
      ? produces.filter((type): type is string => typeof type === 'string' && type !== '')
      : [];
    const contentTypes = declared.length > 0 ? declared : ['application/json'];

    for (const contentType of contentTypes) {
      converted.content[contentType] = {
        schema: convertSchema(response.schema, warnings, context)
      };
    }
  }

  // Convert headers
  if (isPlainObject(response.headers)) {
    converted.headers = {};
    for (const [headerName, headerDef] of Object.entries<any>(response.headers)) {
      if (!isPlainObject(headerDef)) {
        warnings.push(`Skipped header '${headerName}' at ${context}: expected an object`);
        continue;
      }
      converted.headers[headerName] = {
        description: headerDef.description,
        schema: {
          type: headerDef.type,
          format: headerDef.format
        }
      };
    }
  }

  // Convert examples
  if (isPlainObject(response.examples)) {
    if (!converted.content) {
      converted.content = {};
    }
    for (const [contentType, example] of Object.entries<any>(response.examples)) {
      if (!converted.content[contentType]) {
        converted.content[contentType] = {};
      }
      converted.content[contentType].example = example;
    }
  }

  return converted;
}

/**
 * Check if a document is a Swagger 2.x specification
 */
export function isSwagger2(doc: any): boolean {
  if (!doc || typeof doc !== 'object') {
    return false;
  }
  const v = doc.swagger;
  if (v == null) {
    return false;
  }
  if (typeof v === 'string') {
    return v.startsWith('2.');
  }
  if (typeof v === 'number' && Number.isFinite(v)) {
    return v >= 2 && v < 3;
  }
  return false;
}

/**
 * Get the Swagger version from a document
 */
export function getSwaggerVersion(doc: any): string | null {
  if (!doc || typeof doc !== 'object' || doc.swagger == null) {
    return null;
  }
  const v = doc.swagger;
  if (typeof v === 'string') {
    return v;
  }
  if (typeof v === 'number' && Number.isFinite(v)) {
    return String(v);
  }
  return null;
}

