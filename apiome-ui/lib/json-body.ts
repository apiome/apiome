/**
 * Reading the JSON object a proxy route forwards to apiome-rest — RCU-23 (#7827).
 *
 * A malformed body is refused here. Turning it into `{}` and forwarding that would let a broken
 * request change a policy, a credential or an allow-list.
 */

import { NextResponse } from 'next/server';

/**
 * Check that a parsed body is a JSON object.
 *
 * @param body - The parsed body; `null` when it could not be parsed.
 * @param error - What to tell the caller when it is not an object.
 * @returns The body, or the `400`.
 */
function objectOr400(body: unknown, error: string): Record<string, unknown> | NextResponse {
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return NextResponse.json({ success: false, error }, { status: 400 });
  }
  return body as Record<string, unknown>;
}

/**
 * Read a request's JSON object body, or answer `400`.
 *
 * @param request The incoming request.
 * @returns The body, or a `NextResponse` refusal.
 */
export async function jsonBodyOr400(request: Request): Promise<Record<string, unknown> | NextResponse> {
  return objectOr400(await request.json().catch(() => null), 'Missing request body');
}

/**
 * Read the JSON object body of a route whose every field is optional: no body at all is `{}`, and a
 * malformed one is still a `400`.
 *
 * @param request The incoming request.
 * @returns The body, or a `NextResponse` refusal.
 */
export async function optionalJsonBodyOr400(request: Request): Promise<Record<string, unknown> | NextResponse> {
  const text = await request.text();
  if (!text.trim()) return {};
  let body: unknown = null;
  try {
    body = JSON.parse(text);
  } catch {
    // Left null: refused below.
  }
  return objectOr400(body, 'The request body must be a JSON object');
}
