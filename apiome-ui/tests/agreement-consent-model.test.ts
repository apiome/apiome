/**
 * Consent tracking's pure rules — CAG-2.2 (#6982): the Record consent form's checks and the body
 * it sends, the words the tab shows, and the BFF's body and query pickers.
 */

import {
  AGGREGATE_CONSENT,
  CONSENT_STATUSES,
  checkConsentForm,
  consentClassLine,
  evidenceLines,
  formatConsentDay,
  grantTimeline,
  isConsentGrantId,
  isEvidenceUrl,
  pickConsentGrant,
  pickConsentListQuery,
  pickRevokeBody,
  toConsentBody,
  type ConsentForm,
  type ConsentGrant,
} from '../lib/agreement-consent';

const CS = 'c5000000-0000-4000-8000-000000000001';
const TODAY = '2026-12-04';

const FORM: ConsentForm = {
  classSchemaId: CS,
  party: 'Northwind',
  kind: 'organization',
  reference: '',
  method: 'explicit_opt_in',
  grantedOn: '',
  expiresOn: '',
  evidence: '',
  note: '',
};

const GRANT: ConsentGrant = {
  id: 'g1',
  class_schema_id: CS,
  project_slug: 'crm',
  version_label: '2.1.0',
  class_name: 'Customer',
  granting_party: 'Northwind',
  granting_party_kind: 'organization',
  collection_method: 'explicit_opt_in',
  granted_at: '2026-01-05T00:00:00Z',
  expires_at: '2027-12-31T23:59:59Z',
  evidence_urls: [],
  recorded_at: '2026-01-05T09:00:00Z',
  status: 'active',
  expiring_soon: false,
};

describe('the Record consent form', () => {
  it('passes a minimal form and sends a minimal body', () => {
    expect(checkConsentForm(FORM, TODAY)).toEqual({});
    expect(toConsentBody(FORM, TODAY)).toEqual({
      class_schema_id: CS,
      granting_party: 'Northwind',
      granting_party_kind: 'organization',
      collection_method: 'explicit_opt_in',
      evidence_urls: [],
    });
  });

  it('sends a past grant day from its start and an expiry through its end', () => {
    const body = toConsentBody(
      {
        ...FORM,
        party: '  Ada Byron ',
        kind: 'data_subject',
        reference: ' CRM-1 ',
        grantedOn: '2026-11-01',
        expiresOn: '2027-11-01',
        evidence: 'https://a.example/1\n\n https://a.example/1 \nhttps://a.example/2',
        note: '  signed form ',
      },
      TODAY,
    );
    expect(body).toEqual({
      class_schema_id: CS,
      granting_party: 'Ada Byron',
      granting_party_kind: 'data_subject',
      granting_party_reference: 'CRM-1',
      collection_method: 'explicit_opt_in',
      granted_at: '2026-11-01T00:00:00Z',
      expires_at: '2027-11-01T23:59:59Z',
      evidence_urls: ['https://a.example/1', 'https://a.example/2'],
      note: 'signed form',
    });
    // Granted today: the server's now, not midnight.
    expect(toConsentBody({ ...FORM, grantedOn: TODAY }, TODAY).granted_at).toBeUndefined();
  });

  it.each([
    [{ classSchemaId: '' }, 'classSchemaId'],
    [{ party: '  ' }, 'party'],
    [{ grantedOn: '2026-12-05' }, 'grantedOn'],
    [{ expiresOn: TODAY }, 'expiresOn'],
    [{ grantedOn: '2026-11-01', expiresOn: '2026-11-01' }, 'expiresOn'],
    [{ evidence: 'javascript:alert(1)' }, 'evidence'],
    [
      { evidence: Array.from({ length: 11 }, (_, n) => `https://a.example/${n}`).join('\n') },
      'evidence',
    ],
  ])('flags %j', (change, field) => {
    expect(Object.keys(checkConsentForm({ ...FORM, ...change }, TODAY))).toEqual([field]);
  });

  it('reads evidence links one per line', () => {
    expect(evidenceLines(' a \n\nb\na')).toEqual(['a', 'b']);
    expect(isEvidenceUrl('https://docs.example.com/x.pdf')).toBe(true);
    expect(isEvidenceUrl('ftp://docs.example.com/x.pdf')).toBe(false);
    expect(isEvidenceUrl('not a link')).toBe(false);
  });
});

describe('the words', () => {
  it('names every status and aggregate', () => {
    expect(CONSENT_STATUSES.revoked).toEqual({ label: 'Revoked', badge: 'revoked' });
    expect(AGGREGATE_CONSENT.partial.label).toBe('Partial');
    expect(AGGREGATE_CONSENT.no_data_sharing.label).toBe('No data shared');
  });

  it('formats days in UTC and lines', () => {
    expect(formatConsentDay('2027-12-31T23:59:59Z')).toBe('Dec 31, 2027');
    expect(formatConsentDay(null)).toBe('—');
    expect(consentClassLine(GRANT)).toBe('crm · 2.1.0 · Customer');
  });

  it('says when a grant expires or how it ended', () => {
    expect(grantTimeline(GRANT)).toBe('Expires Dec 31, 2027');
    expect(grantTimeline({ ...GRANT, expires_at: null })).toBe('Never expires');
    expect(grantTimeline({ ...GRANT, status: 'revoked', ended_at: '2026-12-04T10:00:00Z' })).toBe(
      'Revoked Dec 4, 2026',
    );
    expect(grantTimeline({ ...GRANT, status: 'expired' })).toBe('Expired Dec 31, 2027');
  });
});

describe('the BFF pickers', () => {
  const BODY = {
    class_schema_id: CS,
    granting_party: 'Northwind',
    granting_party_kind: 'organization',
    collection_method: 'implied',
  };

  it('passes a grant body through', () => {
    expect(pickConsentGrant({ ...BODY, evidence_urls: ['https://a'], note: 'n' })).toEqual({
      ok: true,
      body: { ...BODY, evidence_urls: ['https://a'], note: 'n' },
    });
  });

  it.each([
    [null, 'Send a JSON object.'],
    [{ ...BODY, status: 'active' }, 'status is not a field of a consent grant.'],
    [{ ...BODY, class_schema_id: 'x' }, 'class_schema_id must be a class schema id.'],
    [{ ...BODY, granting_party: ' ' }, 'granting_party is required.'],
    [
      { ...BODY, granting_party_kind: 'person' },
      'granting_party_kind is organization or data_subject.',
    ],
    [
      { ...BODY, collection_method: 'verbal' },
      'collection_method is explicit_opt_in, implied or contractual_obligation.',
    ],
    [{ ...BODY, expires_at: 5 }, 'expires_at must be text.'],
    [{ ...BODY, evidence_urls: 'https://a' }, 'evidence_urls must be a list of links.'],
  ])('refuses %j', (body, error) => {
    expect(pickConsentGrant(body)).toEqual({ ok: false, error });
  });

  it('checks a revocation', () => {
    expect(pickRevokeBody({ reason: ' gone ' })).toEqual({ ok: true, reason: 'gone' });
    expect(pickRevokeBody({ reason: '' })).toEqual({
      ok: false,
      error: 'Say why consent is revoked.',
    });
    expect(pickRevokeBody({ reason: 'x', force: true })).toEqual({
      ok: false,
      error: 'force is not a field of a revocation.',
    });
    expect(pickRevokeBody({ reason: 'x'.repeat(1001) }).ok).toBe(false);
  });

  it('checks the list query', () => {
    expect(
      pickConsentListQuery(
        new URLSearchParams(`status=active&class_schema_id=${CS}&limit=200&cursor=abc&x=1`),
      ),
    ).toEqual({ ok: true, query: `status=active&class_schema_id=${CS}&limit=200&cursor=abc` });
    expect(pickConsentListQuery(new URLSearchParams('status=pending')).ok).toBe(false);
    expect(pickConsentListQuery(new URLSearchParams('limit=0')).ok).toBe(false);
    expect(pickConsentListQuery(new URLSearchParams('class_schema_id=x')).ok).toBe(false);
  });

  it('knows a grant id', () => {
    expect(isConsentGrantId(CS)).toBe(true);
    expect(isConsentGrantId('status')).toBe(false);
  });
});
