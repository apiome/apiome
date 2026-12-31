/**
 * Constant-time comparison of a submitted password with a configured one (OPS-1.26, #8383).
 */
import { createHash, timingSafeEqual } from 'crypto';

/**
 * Compare a submitted password with the configured one in constant time.
 *
 * Both sides are hashed first, so the comparison runs over equal-length digests and neither the
 * time taken nor an early length check reveals how much of the password matched.
 *
 * @param submitted The password from the request body.
 * @param expected The configured password.
 * @returns Whether the two strings are equal.
 */
export function passwordMatches(submitted: string, expected: string): boolean {
  const a = createHash('sha256').update(submitted, 'utf8').digest();
  const b = createHash('sha256').update(expected, 'utf8').digest();
  return timingSafeEqual(a, b);
}
