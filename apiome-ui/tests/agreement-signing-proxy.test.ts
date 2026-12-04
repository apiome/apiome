/**
 * @jest-environment node
 */
/**
 * The signing BFF — CAG-1.5 (#6979): what reaches apiome-rest, and how its answers come back.
 */

import { AGREEMENTS_UNAVAILABLE, readSignatures, signAgreement } from '../lib/agreements-proxy';
import type { RestCall } from '../lib/contracts-proxy';

const ID = '00000000-0000-4000-8000-000000000001';
const BODY = { party: 'Acme', version: 3, signer_name: 'Ada Lovelace', acknowledged: true };

/** A REST double that records its calls and answers `answer`. */
function rest(answer: { status: number; body: unknown } | null) {
  const calls: { method: string; path: string; body: unknown; headers: unknown }[] = [];
  const call: RestCall = async (method, path, body, headers) => {
    calls.push({ method, path, body, headers });
    return answer;
  };
  return { call, calls };
}

describe('the signing calls', () => {
  it('reads the signing state', async () => {
    const { call, calls } = rest({ status: 200, body: { status: 'in_review', can_sign: true } });
    const answer = await readSignatures(call, ID);
    expect(calls).toEqual([
      { method: 'GET', path: `agreements/${ID}/signatures`, body: undefined, headers: undefined },
    ]);
    expect(answer).toEqual({
      status: 200,
      body: { success: true, status: 'in_review', can_sign: true },
    });
  });

  it('signs with the signer’s address for REST to record', async () => {
    const { call, calls } = rest({ status: 200, body: { status: 'active', complete: true } });
    const answer = await signAgreement(call, ID, BODY, { 'X-Forwarded-For': '203.0.113.7' });
    expect(calls).toEqual([
      {
        method: 'POST',
        path: `agreements/${ID}/sign`,
        body: BODY,
        headers: { 'X-Forwarded-For': '203.0.113.7' },
      },
    ]);
    expect(answer.body).toEqual({ success: true, status: 'active', complete: true });

    await signAgreement(call, ID, BODY);
    expect(calls[1].headers).toBeUndefined();
  });

  it('keeps the parties a signature is waiting for the approval of', async () => {
    const { call } = rest({
      status: 409,
      body: {
        detail: {
          code: 'approvals_incomplete',
          message: 'Version 3 is not approved by every required party; waiting for Globex.',
          status: 'in_review',
          missing: ['Globex'],
        },
      },
    });
    expect(await signAgreement(call, ID, BODY)).toEqual({
      status: 409,
      body: {
        success: false,
        code: 'approvals_incomplete',
        error: 'Version 3 is not approved by every required party; waiting for Globex.',
        missing: ['Globex'],
      },
    });
  });

  it.each([
    [409, 'already_signed'],
    [412, 'precondition_failed'],
    [422, 'party_does_not_sign'],
    [403, 'signature_needs_user'],
  ])('passes REST’s %i %s through', async (status, code) => {
    const { call } = rest({ status, body: { detail: { code, message: 'No.' } } });
    expect(await signAgreement(call, ID, BODY)).toEqual({
      status,
      body: { success: false, code, error: 'No.' },
    });
  });

  it('answers 503 when apiome-rest is unreachable', async () => {
    const { call } = rest(null);
    const unavailable = { status: 503, body: { success: false, error: AGREEMENTS_UNAVAILABLE } };
    expect(await readSignatures(call, ID)).toEqual(unavailable);
    expect(await signAgreement(call, ID, BODY)).toEqual(unavailable);
  });
});
