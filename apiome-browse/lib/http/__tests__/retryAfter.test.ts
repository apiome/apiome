import { describe, expect, it } from 'vitest';
import { retryAfterMs } from '../retryAfter';

describe('retryAfterMs', () => {
  it.each([
    ['5', 5_000],
    ['3600', 60_000],
    ['0', 1_000],
    ['-3', 1_000],
    ['Wed, 21 Oct 2026 07:28:00 GMT', 1_000],
    [null, 1_000],
  ])('reads %j as %i ms', (value, expected) => {
    expect(retryAfterMs(value)).toBe(expected);
  });
});
