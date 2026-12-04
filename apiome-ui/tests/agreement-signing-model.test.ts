/**
 * The pure half of the Sign tab — CAG-1.5 (#6979): the sentences, the signature block's checks, and
 * what the BFF lets through to apiome-rest.
 */

import { historyEntries, type AgreementEvent } from '../lib/agreement-negotiation';
import {
  formatSize,
  nameList,
  partySignatureLine,
  pickSignBody,
  signatureBlockProblem,
  signedDocumentHref,
  signerAddressHeader,
  signingNotice,
  signingSummary,
  unsignedParties,
  type SigningState,
} from '../lib/agreement-signing';
import { agreementTabHref } from '../lib/agreements';

const ID = '00000000-0000-4000-8000-000000000001';

function state(overrides: Partial<SigningState> = {}): SigningState {
  return {
    status: 'in_review',
    version: 3,
    can_sign: true,
    approvals_missing: [],
    complete: false,
    missing: ['Acme'],
    parties: [
      { party: 'Acme', role: 'provider', required: true, signed: false },
      {
        party: 'Globex',
        role: 'consumer',
        required: true,
        signed: true,
        signer_name: 'Grace Hopper',
        signer_title: 'CTO',
        signed_at: '2026-12-04T15:10:00Z',
      },
      { party: 'Audit LLP', role: 'observer', required: false, signed: false },
    ],
    signatures: [],
    acknowledgment_text: 'I confirm.',
    signed_document: null,
    ...overrides,
  };
}

const when = (iso: string) => `<${iso}>`;

describe('where the agreement stands', () => {
  it('says nothing while the agreement can be signed', () => {
    expect(signingNotice(state())).toBeNull();
  });

  it('sends a draft to Negotiate', () => {
    const notice = signingNotice(state({ status: 'draft', can_sign: false }));
    expect(notice).toMatchObject({ tone: 'info', negotiate: true });
    expect(notice?.text).toContain('Submit it for review on the Negotiate tab');
  });

  it('names the approvals an agreement in review is waiting for', () => {
    const notice = signingNotice(
      state({ can_sign: false, approvals_missing: ['Acme', 'Globex', 'Initech'] }),
    );
    expect(notice).toEqual({
      tone: 'warn',
      negotiate: true,
      text: 'Signing opens when every required party has approved version 3. Waiting for the approval of Acme, Globex and Initech.',
    });
    expect(signingNotice(state({ can_sign: false }))?.text).toBe(
      'Signing opens when every required party has approved version 3.',
    );
  });

  it('says an activated agreement is signed, or that it predates signing', () => {
    const document = { version: 3, sha256: 'ab'.repeat(32), bytes: 34000, created_at: 'x' };
    const signed = signingNotice(
      state({ status: 'active', can_sign: false, complete: true, signed_document: document }),
    );
    expect(signed).toMatchObject({ tone: 'ok', negotiate: false });
    expect(signed?.text).toContain('Every required party signed version 3');
    const old = signingNotice(state({ status: 'terminated', can_sign: false }));
    expect(old).toMatchObject({ tone: 'info', negotiate: false });
    expect(old?.text).toContain('has no signed PDF');
  });
});

describe('the checklist', () => {
  it('counts the required parties that signed', () => {
    expect(signingSummary(state())).toBe(
      '1 of 2 required parties have signed version 3. The last signature activates the agreement.',
    );
    expect(signingSummary(state({ can_sign: false }))).toBe(
      '1 of 2 required parties have signed version 3.',
    );
    expect(signingSummary(state({ complete: true, missing: [] }))).toBe(
      'Every required party has signed version 3.',
    );
    const one = state({
      parties: [{ party: 'Acme', role: 'provider', required: true, signed: true }],
    });
    expect(signingSummary({ ...one, can_sign: false })).toBe(
      '1 of 1 required party has signed version 3.',
    );
  });

  it('says who signed, who is waited for, and that an observer does not sign', () => {
    const [acme, globex, observer] = state().parties;
    expect(partySignatureLine(acme, 3, when)).toBe(
      'Version 3 is waiting for this party’s signature.',
    );
    expect(partySignatureLine(globex, 3, when)).toBe(
      'Signed version 3 by Grace Hopper, CTO on <2026-12-04T15:10:00Z>.',
    );
    expect(partySignatureLine({ ...globex, signer_title: null, signed_at: null }, 3, when)).toBe(
      'Signed version 3 by Grace Hopper.',
    );
    expect(partySignatureLine(observer, 3, when)).toBe(
      'Observer: follows the agreement and does not sign.',
    );
  });

  it('offers the signature block to the required parties still unsigned', () => {
    expect(unsignedParties(state())).toEqual(['Acme']);
    expect(unsignedParties(state({ can_sign: false }))).toEqual([]);
  });

  it('writes names as a phrase and sizes for people', () => {
    expect(nameList([])).toBe('');
    expect(nameList(['Acme'])).toBe('Acme');
    expect(nameList(['Acme', 'Globex'])).toBe('Acme and Globex');
    expect(formatSize(900)).toBe('900 bytes');
    expect(formatSize(34000)).toBe('33 KB');
    expect(formatSize(3 * 1024 * 1024)).toBe('3.0 MB');
  });

  it('addresses the Sign tab and the signed PDF', () => {
    expect(agreementTabHref(ID, 'sign')).toBe(`/ade/dashboard/agreements/${ID}/sign`);
    expect(signedDocumentHref(ID)).toBe(`/api/agreements/${ID}/signed-document`);
  });

  it('tells a signature in the history', () => {
    const event: AgreementEvent = {
      id: 'e9',
      action: 'sign',
      from_status: 'in_review',
      to_status: 'in_review',
      version: 3,
      party: 'Globex',
      actor: 'grace@globex.example',
      at: '2026-12-04T15:10:00Z',
    };
    expect(historyEntries([event], [], [])[0].text).toBe('signed version 3 for Globex');
  });
});

describe('the signature block', () => {
  const block = { party: 'Acme', signerName: 'Ada Lovelace', signerTitle: '', acknowledged: true };

  it('is ready with a party, a name and the acknowledgment', () => {
    expect(signatureBlockProblem(block)).toBeNull();
    expect(signatureBlockProblem({ ...block, signerTitle: 'VP Engineering' })).toBeNull();
  });

  it('says what is missing, the acknowledgment last', () => {
    expect(signatureBlockProblem({ ...block, party: '' })).toBe(
      'Choose the party you are signing for.',
    );
    expect(signatureBlockProblem({ ...block, signerName: '  ' })).toBe('Enter your full name.');
    expect(signatureBlockProblem({ ...block, signerName: 'x'.repeat(201) })).toBe(
      'Your name can be at most 200 characters.',
    );
    expect(signatureBlockProblem({ ...block, signerTitle: 'x'.repeat(201) })).toBe(
      'Your title can be at most 200 characters.',
    );
    expect(signatureBlockProblem({ ...block, acknowledged: false })).toBe(
      'Tick the acknowledgment to sign.',
    );
  });
});

describe('what the BFF sends REST', () => {
  const body = {
    party: ' Acme ',
    version: 3,
    signer_name: ' Ada Lovelace ',
    signer_title: ' VP Engineering ',
    acknowledged: true,
  };

  it('passes a trimmed signature', () => {
    expect(pickSignBody(body)).toEqual({
      ok: true,
      body: {
        party: 'Acme',
        version: 3,
        signer_name: 'Ada Lovelace',
        signer_title: 'VP Engineering',
        acknowledged: true,
      },
    });
    const untitled = pickSignBody({ ...body, signer_title: '  ' });
    expect(untitled.ok && 'signer_title' in untitled.body).toBe(false);
  });

  it.each([
    [null, 'Send a JSON object.'],
    [[], 'Send a JSON object.'],
    [{ ...body, ip_address: '203.0.113.7' }, 'ip_address is not a field of a signature.'],
    [{ ...body, party: '' }, 'party must name a party of the agreement.'],
    [{ ...body, version: undefined }, 'version must be the version you are signing.'],
    [{ ...body, version: 1.5 }, 'version must be the version you are signing.'],
    [{ ...body, signer_name: ' ' }, 'signer_name must be 1 to 200 characters.'],
    [{ ...body, signer_title: 'x'.repeat(201) }, 'signer_title must be at most 200 characters.'],
    [{ ...body, acknowledged: false }, 'Tick the acknowledgment to sign.'],
    [{ ...body, acknowledged: 'true' }, 'Tick the acknowledgment to sign.'],
    [{ ...body, acknowledged: undefined }, 'Tick the acknowledgment to sign.'],
  ])('refuses %j', (sent, error) => {
    expect(pickSignBody(sent)).toEqual({ ok: false, error });
  });

  it('names the signer’s address for REST, and nothing that is not an address', () => {
    expect(signerAddressHeader('203.0.113.7')).toEqual({ 'X-Forwarded-For': '203.0.113.7' });
    expect(signerAddressHeader(' 2001:db8::1 ')).toEqual({ 'X-Forwarded-For': '2001:db8::1' });
    for (const bad of [
      'unknown',
      '',
      '203.0.113.7, 10.0.0.1',
      '1.1.1.1\r\nX-Evil: 1',
      'x'.repeat(46),
    ])
      expect(signerAddressHeader(bad)).toBeUndefined();
  });
});
