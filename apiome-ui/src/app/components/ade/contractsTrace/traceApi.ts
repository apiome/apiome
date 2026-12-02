/**
 * Browser calls of **Check a workflow trace** (SCT-6.6, #7408). None of them throws: every answer is the
 * value or a {@link CallFailure} the page shows where it belongs.
 */

import { isObject, type Json } from '@lib/contracts-check-payload';
import { readTraceReport, type TraceCall, type TraceReport } from '@lib/contracts-trace';
import { failureOf, send, type CallFailure } from '../contractsCheck/checkApi';
import { parseArazzoWorkflows, type ArazzoWorkflowView } from '../workflows/arazzoWorkflowModel';

/**
 * The Arazzo workflows stored with a version (the COA-1.5 read).
 *
 * @param versionId - The revision's id.
 * @returns The workflows in the document's order, or the failure.
 */
export async function fetchWorkflows(versionId: string): Promise<ArazzoWorkflowView[] | CallFailure> {
  const answer = await send(`/api/workflows/versions/${encodeURIComponent(versionId)}`);
  if (!answer || answer.status >= 400 || !isObject(answer.body) || !isObject(answer.body.workflows)) {
    return failureOf(answer, 'Could not read the workflows');
  }
  return parseArazzoWorkflows(answer.body.workflows).workflows;
}

/**
 * Check a trace. It goes to this one call and nowhere else.
 *
 * @param body - The request body (`traceBody`).
 * @param calls - The calls it holds, in order.
 * @returns The report, or apiome-rest's refusal.
 */
export async function runTraceCheck(body: Json, calls: readonly TraceCall[]): Promise<TraceReport | CallFailure> {
  const answer = await send('/api/contracts/check-trace', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!answer || answer.status >= 400) return failureOf(answer, 'The trace check could not run');
  return readTraceReport(answer.body, calls) ?? { failure: 'The trace check answered in a shape this page cannot read.', status: 502, code: null };
}
