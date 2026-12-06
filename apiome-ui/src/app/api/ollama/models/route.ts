/**
 * API route to fetch available Ollama models.
 * Filters out embedding/vectorization models to only show generative models.
 *
 * Signed-in workspace members only (RCU-31, #7835): the list describes the server's own
 * Ollama instance.
 */

import { NextRequest, NextResponse } from 'next/server';
import { listGenerativeModels, ollamaJsonError, requireOllamaCaller } from '../guard';

export const dynamic = 'force-dynamic';

/**
 * GET /api/ollama/models — the installed generative models.
 *
 * @param request The incoming request (its signal cancels the upstream call).
 * @returns `{ success: true, models }`, 401/400/404 without a session or workspace, or 500.
 */
export async function GET(request: NextRequest) {
  const guard = await requireOllamaCaller();
  if (!guard.ok) return guard.response;

  try {
    const models = await listGenerativeModels(request.signal);
    return NextResponse.json({ success: true, models });
  } catch (error: unknown) {
    const errorMessage = error instanceof Error ? error.message : 'Failed to fetch models';
    console.error('Error fetching Ollama models:', error);
    return ollamaJsonError(500, errorMessage);
  }
}
