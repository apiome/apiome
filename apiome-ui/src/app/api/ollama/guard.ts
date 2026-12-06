/**
 * Request guards shared by the Ollama BFF routes (`/api/ollama/chat`, `/api/ollama/models`) —
 * RCU-31 (#7835).
 *
 * Both routes drive the server's own Ollama instance, so every call must come from a signed-in
 * member of a workspace, and the chat route must not let a caller turn that instance into a
 * free, unbounded LLM:
 *
 * - {@link requireOllamaCaller} — a session with a selected workspace, or a JSON refusal.
 * - {@link listGenerativeModels} — the installed models a caller may pick (embedding models
 *   left out); the chat route allowlists `model` against it.
 * - {@link sanitizeChatMessages} — only `user` / `assistant` turns with string content, capped
 *   in count and total characters. A client-supplied `system` turn is dropped: the route owns
 *   the system prompt.
 * - {@link checkOllamaChatBudget} — a per-user fixed-window request budget.
 * - {@link ollamaUpstreamSignal} — the client's abort signal combined with an upstream timeout.
 */

import { NextResponse } from 'next/server';
import { getAuthenticatedTenantContext } from '@lib/primitives-api-proxy';
import { checkRequestBudget } from '@lib/auth/login-rate-limit';

/** Base URL of the server's Ollama instance. */
export const OLLAMA_BASE_URL = process.env.OLLAMA_BASE_URL || 'http://localhost:11434';

/** Most chat turns one request may carry. */
export const OLLAMA_CHAT_MAX_MESSAGES = 50;

/** Most characters (summed over every turn's content) one request may carry. */
export const OLLAMA_CHAT_MAX_TOTAL_CHARS = 200_000;

/** Chat requests one user may send per {@link OLLAMA_CHAT_RATE_WINDOW_MS}. */
export const OLLAMA_CHAT_RATE_LIMIT = 30;

/** Length of the per-user chat budget window (one minute). */
export const OLLAMA_CHAT_RATE_WINDOW_MS = 60 * 1000;

/** Default ceiling on one upstream chat call, stream included (five minutes). */
export const OLLAMA_CHAT_DEFAULT_TIMEOUT_MS = 5 * 60 * 1000;

/** Ceiling on the upstream model listing (ten seconds). */
export const OLLAMA_MODELS_TIMEOUT_MS = 10 * 1000;

/** Roles a client may send; `system` is the route's own. */
const CLIENT_ROLES = new Set(['user', 'assistant']);

/**
 * Model-name fragments that mark an embedding / vectorization model, which cannot generate text.
 */
const EMBEDDING_MODEL_PATTERNS = [
  'embed', // nomic-embed-text, mxbai-embed-large, etc.
  'minilm', // all-minilm
  'bge-', // bge-small, bge-base, bge-large
  'e5-', // e5-small, e5-base, e5-large
  'gte-', // gte-small, gte-base, gte-large
  'arctic-embed', // snowflake-arctic-embed
  'paraphrase', // paraphrase-multilingual
  'sentence-', // sentence-transformers based models
  'text2vec', // text2vec models
  'instructor', // instructor embeddings
];

/** The identity a guarded Ollama call runs as. */
export interface OllamaCaller {
  /** The signed-in user's id. */
  userId: string;
  /** The user's current workspace (tenant) id. */
  tenantId: string;
}

/** One chat turn after sanitizing. */
export interface OllamaChatMessage {
  role: 'user' | 'assistant';
  content: string;
}

/** An installed model as Ollama's `/api/tags` lists it (only `name` is relied on). */
export interface OllamaModel {
  name: string;
  [key: string]: unknown;
}

/**
 * Build a JSON error response.
 *
 * @param status HTTP status.
 * @param error Human-readable message.
 * @param headers Optional extra headers (e.g. `Retry-After`).
 * @returns The response.
 */
export function ollamaJsonError(
  status: number,
  error: string,
  headers?: Record<string, string>
): NextResponse {
  return NextResponse.json({ success: false, error }, { status, headers });
}

/**
 * Resolve the signed-in caller and their workspace.
 *
 * @returns `{ ok: true, caller }`, or `{ ok: false, response }` carrying 401 (signed out),
 *   400 (no workspace selected) or 404 (workspace not found).
 */
export async function requireOllamaCaller(): Promise<
  { ok: true; caller: OllamaCaller } | { ok: false; response: NextResponse }
> {
  const ctx = await getAuthenticatedTenantContext();
  if (!ctx.ok) {
    return { ok: false, response: ollamaJsonError(ctx.status, ctx.error) };
  }
  // getAuthenticatedTenantContext has already proved both ids are present.
  return {
    ok: true,
    caller: { userId: String(ctx.user.user_id), tenantId: String(ctx.user.current_tenant_id) },
  };
}

/**
 * Whether a model name marks an embedding model.
 *
 * @param modelName The installed model's name.
 * @returns True for embedding / vectorization models.
 */
export function isEmbeddingModel(modelName: string): boolean {
  const lowerName = modelName.toLowerCase();
  return EMBEDDING_MODEL_PATTERNS.some((pattern) => lowerName.includes(pattern));
}

/**
 * List the installed generative models (embedding models left out).
 *
 * @param signal Optional abort signal; combined with {@link OLLAMA_MODELS_TIMEOUT_MS}.
 * @returns The models Ollama reports.
 * @throws Error when Ollama answers non-2xx, or on timeout / network failure.
 */
export async function listGenerativeModels(signal?: AbortSignal): Promise<OllamaModel[]> {
  const timeout = AbortSignal.timeout(OLLAMA_MODELS_TIMEOUT_MS);
  const response = await fetch(`${OLLAMA_BASE_URL}/api/tags`, {
    method: 'GET',
    headers: { 'Content-Type': 'application/json' },
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  });
  if (!response.ok) {
    throw new Error(`Ollama API error: ${response.statusText}`);
  }
  const data = (await response.json()) as { models?: unknown };
  const all = Array.isArray(data.models) ? data.models : [];
  return all.filter(
    (m): m is OllamaModel =>
      !!m && typeof (m as OllamaModel).name === 'string' && !isEmbeddingModel((m as OllamaModel).name)
  );
}

/**
 * Validate and trim the client's chat turns.
 *
 * Turns with a role other than `user` / `assistant` (notably `system`) are dropped; every kept
 * turn must carry string content. Extra fields (images, tool calls) are stripped.
 *
 * @param messages The request body's `messages`.
 * @returns `{ ok: true, messages }` (at least one turn), or `{ ok: false, status, error }` —
 *   400 for a malformed or empty list, 413 when over {@link OLLAMA_CHAT_MAX_MESSAGES} or
 *   {@link OLLAMA_CHAT_MAX_TOTAL_CHARS}.
 */
export function sanitizeChatMessages(
  messages: unknown
):
  | { ok: true; messages: OllamaChatMessage[] }
  | { ok: false; status: number; error: string } {
  if (!Array.isArray(messages)) {
    return { ok: false, status: 400, error: 'Invalid request: messages must be an array' };
  }
  if (messages.length > OLLAMA_CHAT_MAX_MESSAGES) {
    return {
      ok: false,
      status: 413,
      error: `Too many messages: at most ${OLLAMA_CHAT_MAX_MESSAGES} are allowed`,
    };
  }
  const kept: OllamaChatMessage[] = [];
  let totalChars = 0;
  for (const raw of messages) {
    if (!raw || typeof raw !== 'object') {
      return { ok: false, status: 400, error: 'Invalid request: each message must be an object' };
    }
    const { role, content } = raw as { role?: unknown; content?: unknown };
    if (typeof role !== 'string' || !CLIENT_ROLES.has(role)) continue;
    if (typeof content !== 'string') {
      return { ok: false, status: 400, error: 'Invalid request: message content must be a string' };
    }
    totalChars += content.length;
    if (totalChars > OLLAMA_CHAT_MAX_TOTAL_CHARS) {
      return {
        ok: false,
        status: 413,
        error: `Messages too long: at most ${OLLAMA_CHAT_MAX_TOTAL_CHARS} characters are allowed`,
      };
    }
    kept.push({ role: role as OllamaChatMessage['role'], content });
  }
  if (kept.length === 0) {
    return { ok: false, status: 400, error: 'Invalid request: at least one user message is required' };
  }
  return { ok: true, messages: kept };
}

/**
 * Count one chat request against the caller's budget.
 *
 * @param caller The guarded caller.
 * @param now Current epoch millis; injectable for tests.
 * @returns `null` when allowed, else a 429 response with `Retry-After` (seconds).
 */
export function checkOllamaChatBudget(caller: OllamaCaller, now: number = Date.now()): NextResponse | null {
  const budget = checkRequestBudget(
    `ollama-chat:user:${caller.userId}`,
    OLLAMA_CHAT_RATE_LIMIT,
    OLLAMA_CHAT_RATE_WINDOW_MS,
    now
  );
  if (budget.allowed) return null;
  const retryAfter = Math.max(1, Math.ceil(budget.retryAfterMs / 1000));
  return ollamaJsonError(429, 'Too many chat requests; try again shortly', {
    'Retry-After': String(retryAfter),
  });
}

/**
 * The upstream chat timeout, from `OLLAMA_CHAT_TIMEOUT_MS` when set to a positive integer.
 *
 * @returns Milliseconds.
 */
export function ollamaChatTimeoutMs(): number {
  const raw = process.env.OLLAMA_CHAT_TIMEOUT_MS;
  const n = raw ? Number.parseInt(raw, 10) : NaN;
  return Number.isFinite(n) && n > 0 ? n : OLLAMA_CHAT_DEFAULT_TIMEOUT_MS;
}

/**
 * The signal an upstream Ollama call runs under: aborts when the client disconnects or the
 * timeout elapses (the latter with a `TimeoutError`).
 *
 * @param clientSignal The incoming request's signal.
 * @param timeoutMs Timeout in milliseconds.
 * @returns The combined signal.
 */
export function ollamaUpstreamSignal(clientSignal: AbortSignal, timeoutMs: number): AbortSignal {
  return AbortSignal.any([clientSignal, AbortSignal.timeout(timeoutMs)]);
}

/**
 * Whether an error is the upstream timeout firing (rather than the client going away).
 *
 * @param error The caught error.
 * @param clientSignal The incoming request's signal.
 * @returns True when the timeout aborted the call.
 */
export function isUpstreamTimeout(error: unknown, clientSignal: AbortSignal): boolean {
  if (clientSignal.aborted) return false;
  return (
    typeof error === 'object' && error !== null && (error as { name?: string }).name === 'TimeoutError'
  );
}
