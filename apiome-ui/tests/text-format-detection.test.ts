/**
 * One shared detector for the text formats (#7873, RCU-69): the Import wizard's analysis, the spec
 * parser and URL import all ask {@link detectTextFormat}, so they agree on what a file is.
 */

import { describe, expect, it } from '@jest/globals';
import { detectTextFormat } from '../src/app/utils/text-format-detection';
import { extractFileMetadata } from '../src/app/utils/openapi-analyzer';
import { parseOpenAPISpec } from '../src/app/utils/openapi-import';

const PROTO_WITH_TOP_LEVEL_ENUM = `syntax = "proto3";
package shop.v1;

enum Status {
  STATUS_UNSPECIFIED = 0;
  STATUS_ACTIVE = 1;
}

message Order {
  string id = 1;
  Status status = 2;
}
`;

const THRIFT_WITH_TOP_LEVEL_ENUM = `namespace py shop

enum Status {
  ACTIVE = 1,
  CLOSED = 2
}

struct Order {
  1: required string id,
  2: optional Status status
}
`;

const GRAPHQL_SDL = `"""
A message from a user. The struct of this type mirrors the proto message Order { }.
"""
type Message {
  id: ID!
  status: Status
}

enum Status {
  ACTIVE
  CLOSED
}
`;

describe('detectTextFormat', () => {
  it('classifies a .proto file with a top-level enum as Protobuf', () => {
    expect(detectTextFormat(PROTO_WITH_TOP_LEVEL_ENUM)).toBe('protobuf');
  });

  it('classifies a .thrift file with a top-level enum as Thrift', () => {
    expect(detectTextFormat(THRIFT_WITH_TOP_LEVEL_ENUM)).toBe('thrift');
  });

  it('classifies GraphQL SDL as GraphQL, whatever its descriptions say', () => {
    expect(detectTextFormat(GRAPHQL_SDL)).toBe('graphql');
  });

  it('classifies a .proto file without a syntax line by its messages', () => {
    expect(detectTextFormat('enum E { A = 0; }\nmessage M { E e = 1; }')).toBe('protobuf');
  });

  it('classifies an enum-only file by how its values are written', () => {
    expect(detectTextFormat('enum Status { UNKNOWN = 0; OK = 1; }')).toBe('protobuf');
    expect(detectTextFormat('enum Status {\n  ACTIVE = 1,\n  CLOSED = 2\n}')).toBe('thrift');
    expect(detectTextFormat('enum Status { ACTIVE, CLOSED }')).toBe('thrift');
    expect(detectTextFormat('enum Status {\n  ACTIVE\n  CLOSED\n}')).toBe('graphql');
  });

  it('recognises each format’s own constructs', () => {
    expect(detectTextFormat('scalar DateTime')).toBe('graphql');
    expect(detectTextFormat('union SearchResult = A | B')).toBe('graphql');
    expect(detectTextFormat('directive @auth on OBJECT')).toBe('graphql');
    expect(detectTextFormat('extend type Query { me: User }')).toBe('graphql');
    expect(detectTextFormat('schema { query: Root }')).toBe('graphql');
    expect(detectTextFormat('type Query\nextend type Query { me: ID }')).toBe('graphql');
    expect(detectTextFormat('type Empty @shareable')).toBe('graphql');
    expect(detectTextFormat('typedef i64 Timestamp')).toBe('thrift');
    expect(detectTextFormat('union Shape { 1: Circle c, 2: Square s }')).toBe('thrift');
    expect(detectTextFormat('include "shared.thrift"\nstruct A { 1: i32 a }')).toBe('thrift');
    expect(detectTextFormat('service Greeter { rpc Hello (Req) returns (Res); }\nmessage Req {}')).toBe('protobuf');
  });

  it('returns null for JSON, YAML, prose and empty text', () => {
    expect(detectTextFormat('{"openapi": "3.1.0"}')).toBeNull();
    expect(detectTextFormat('openapi: 3.1.0\ninfo:\n  description: type Query, struct Order { }, message X {')).toBeNull();
    expect(detectTextFormat('Just some words about a message and a type.')).toBeNull();
    expect(detectTextFormat('')).toBeNull();
    expect(detectTextFormat(null)).toBeNull();
  });

  it('ignores definitions that only appear in comments and strings', () => {
    expect(detectTextFormat('// message Fake { }\n# struct Fake { }\nscalar Real')).toBe('graphql');
    expect(detectTextFormat('struct A {\n  1: string note = "type Query { x: Int }"\n}')).toBe('thrift');
  });
});

describe('analysis and import agree on the format', () => {
  it.each([
    ['protobuf', PROTO_WITH_TOP_LEVEL_ENUM, ['Status', 'Order']],
    ['thrift', THRIFT_WITH_TOP_LEVEL_ENUM, ['Status', 'Order']],
    ['graphql', GRAPHQL_SDL, ['Message', 'Status']],
  ])('%s: the parser imports what the analysis step shows', (format, content, classNames) => {
    expect(extractFileMetadata(content).format).toBe(format);
    const parsed = parseOpenAPISpec(content);
    expect(parsed.success).toBe(true);
    // Before #7873 a .proto or .thrift file with a top-level enum was parsed as GraphQL here, and
    // only its enums were imported.
    expect(parsed.classes!.map((c) => c.name).sort()).toEqual([...classNames].sort());
  });
});
