/**
 * @jest-environment node
 */
/** Reading a proxied JSON body — RCU-23 (#7827). */

import { NextResponse } from 'next/server';

import { jsonBodyOr400, optionalJsonBodyOr400 } from '@lib/json-body';

/** A POST carrying `body` as it is. */
const post = (body?: string) => new Request('http://ui.test/api/x', { method: 'POST', body });

/** The status a reader refused with, or the body it read. */
const outcome = (result: Record<string, unknown> | NextResponse) =>
  result instanceof NextResponse ? result.status : result;

describe.each([
  ['jsonBodyOr400', jsonBodyOr400],
  ['optionalJsonBodyOr400', optionalJsonBodyOr400],
])('%s', (_name, read) => {
  it('reads an object', async () => {
    expect(outcome(await read(post('{"a":1}')))).toEqual({ a: 1 });
    expect(outcome(await read(post('{}')))).toEqual({});
  });

  it.each(['{"a":', 'a=1', '[1]', '"text"', '42', 'null'])('refuses %s', async (text) => {
    const result = await read(post(text));
    expect(outcome(result)).toBe(400);
    expect(await (result as NextResponse).json()).toMatchObject({ success: false });
  });
});

it('only the optional reader takes a missing body, as {}', async () => {
  expect(outcome(await jsonBodyOr400(post()))).toBe(400);
  expect(outcome(await optionalJsonBodyOr400(post()))).toEqual({});
  expect(outcome(await optionalJsonBodyOr400(post(' \n')))).toEqual({});
});
