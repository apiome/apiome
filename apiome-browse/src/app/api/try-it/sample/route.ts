/**
 * `POST /api/try-it/sample` — schema-driven request-body synthesis — SIM-3.4 (#4450).
 *
 * REST exposure of the SIM-1.3 synthesis engine for the Try It panel. The browser posts the
 * operation's request schema (plus the parts of the spec its `$ref`s reach) and receives a
 * schema-valid sample body. Repeated calls with different seeds produce different samples.
 *
 * Public, and the work runs on the event loop, so each address has a budget
 * (`BROWSE_TRY_IT_SAMPLE_PER_MINUTE`; REL-9, #8097): over it, `429` before the body is read.
 */

import { readBodyCapped } from '../../../../../lib/http/readBodyCapped';
import { DEFAULT_SAMPLE_PER_MINUTE, tooManyRequests, visitorLimiterFromEnv } from '../../../../../lib/http/visitorLimit';
import { generateExample, parseMockSeed } from '../../../../../lib/tryit/synthesis';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const MAX_BODY_BYTES = 256 * 1024;

/** Samples per minute from one address. */
const limiter = visitorLimiterFromEnv('BROWSE_TRY_IT_SAMPLE_PER_MINUTE', DEFAULT_SAMPLE_PER_MINUTE);

function problem(status: number, detail: string): Response {
  return Response.json({ detail }, { status });
}

export async function POST(request: Request): Promise<Response> {
  const decision = limiter.take(request.headers);
  if (!decision.allowed) {
    return tooManyRequests(
      decision.retryAfterSeconds,
      'Too many samples were generated from your address. Wait a moment and try again.'
    );
  }

  let raw: unknown;
  try {
    const text = await readBodyCapped(request, MAX_BODY_BYTES);
    if (text === null) return problem(413, 'The synthesis request is too large.');
    raw = JSON.parse(text);
  } catch {
    return problem(400, 'The synthesis request body is not valid JSON.');
  }

  if (raw == null || typeof raw !== 'object' || Array.isArray(raw)) {
    return problem(400, 'The synthesis request must be a JSON object.');
  }
  const body = raw as { schema?: unknown; spec?: unknown; seed?: unknown; field?: unknown };
  if (body.schema == null || typeof body.schema !== 'object') {
    return problem(400, 'A request `schema` object is required.');
  }

  const seed = parseMockSeed(
    typeof body.seed === 'number' || typeof body.seed === 'string' ? body.seed : null
  );
  const field = typeof body.field === 'string' && body.field.trim() !== '' ? body.field : 'root';
  const specRoot = body.spec ?? body.schema;

  try {
    const value = generateExample(body.schema, specRoot, { seed, field });
    return Response.json({ value, seed });
  } catch (err) {
    // Budgets in synthesis.ts bound the work; anything thrown here is still answered, not crashed.
    console.error('[try-it/sample] synthesis error:', err instanceof Error ? err.message : String(err));
    return problem(500, 'Request-body synthesis failed.');
  }
}
