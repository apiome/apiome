/**
 * Format maturities for component tests and docs fixtures (FMT-2, #8018).
 *
 * The app shell loads every format's maturity from `GET /api/formats/maturity` once; a suite that
 * renders a surface on its own seeds the store with these rows instead. They follow the server's
 * FMT-1 decision (#8017): the eight stable formats, and a few of the beta ones the fixtures show.
 */

import type { FormatMaturityRow } from '../../src/app/utils/format-maturity';

/** The stable import keys, with the export target keys and version keys the fixtures use. */
const STABLE: FormatMaturityRow[] = [
  {
    key: 'openapi',
    maturity: 'stable',
    version_coverage: ['openapi-3.0', 'openapi-3.1', 'openapi-3.2', 'swagger-2.0'],
    export_support: { target_key: 'openapi' },
  },
  { key: 'asyncapi', maturity: 'stable', version_coverage: ['asyncapi-2.6', 'asyncapi-3.0'], export_support: { target_key: 'asyncapi' } },
  { key: 'graphql', maturity: 'stable', version_coverage: ['graphql'], export_support: { target_key: 'graphql' } },
  { key: 'grpc', maturity: 'stable', version_coverage: ['protobuf'], export_support: { target_key: 'proto' } },
  { key: 'json-schema', maturity: 'stable', version_coverage: ['jsonschema'], export_support: { target_key: 'json-schema' } },
  { key: 'avro', maturity: 'stable', version_coverage: ['avro-1.12'], export_support: { target_key: 'avro' } },
  { key: 'arazzo', maturity: 'stable', version_coverage: ['arazzo-1.0'], export_support: { target_key: 'arazzo' } },
  { key: 'postman', maturity: 'stable', version_coverage: ['postman-2.1'], export_support: { target_key: 'postman' } },
];

/** Beta formats the fixtures show. */
const BETA: FormatMaturityRow[] = [
  { key: 'raml', maturity: 'beta', version_coverage: ['raml-1.0'], export_support: { target_key: 'raml' } },
  { key: 'edix12', maturity: 'beta', version_coverage: ['x12'], export_support: { target_key: null } },
  { key: 'insomnia', maturity: 'beta', version_coverage: ['insomnia-4'], export_support: { target_key: 'insomnia' } },
  { key: 'bruno', maturity: 'beta', version_coverage: ['bruno'], export_support: { target_key: 'bruno' } },
  { key: 'hoppscotch', maturity: 'beta', version_coverage: ['hoppscotch'], export_support: { target_key: 'hoppscotch' } },
  { key: 'wsdl', maturity: 'beta', version_coverage: ['wsdl-1.1'], export_support: { target_key: 'wsdl' } },
];

/** Every row, stable first, as `GET /v1/formats/matrix` orders them by key within each group. */
export const FIXTURE_FORMAT_MATURITY: FormatMaturityRow[] = [...STABLE, ...BETA];
