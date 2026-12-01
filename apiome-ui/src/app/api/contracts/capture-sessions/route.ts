/**
 * The mock capture sessions a contract can take cases from — SCT-3.6 (#7390).
 *
 * `GET ?project=<handle>` answers `{ sessions: [{ id, label }] }`: the live capture sessions of that
 * project, newest activity first. Reading them is REST's to allow.
 */

import { NextRequest } from 'next/server';
import { captureSessionChoices, captureSessionsPath } from '@lib/mock-capture-sessions';
import { CONTRACTS_UNAVAILABLE, refusal } from '@lib/contracts-proxy';
import { answerWithContractsCall, contractsError } from '@lib/contracts-rest';

export const dynamic = 'force-dynamic';

export async function GET(request: NextRequest) {
  const project = request.nextUrl.searchParams.get('project')?.trim() ?? '';
  if (!project || project.length > 200 || project.includes('/')) return contractsError(400, 'project is required.');
  return answerWithContractsCall(async (call) => {
    const answer = await call('GET', captureSessionsPath(project));
    if (!answer) return { status: 503, body: { success: false, error: CONTRACTS_UNAVAILABLE } };
    if (answer.status >= 400) return refusal(answer.status, answer.body);
    return { status: 200, body: { success: true, sessions: captureSessionChoices(answer.body) } };
  });
}
