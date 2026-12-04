/**
 * The negotiation rules of the Negotiate tab — CAG-1.4 (#6978): threads from flat comments, the
 * diff of two contents, the approval lines, the timeline, and the BFF's body checks.
 */

import {
  approvalSummary,
  buildThreads,
  changeLabel,
  countComments,
  diffAgreement,
  diffTerms,
  formatWhen,
  historyEntries,
  partyApprovalLine,
  pickApproveBody,
  pickCommentBody,
  pickCommentsQuery,
  pickProposeBody,
  pickTransitionBody,
  proposalOf,
  termLine,
  threadsOn,
  type AgreementComment,
  type AgreementContentLike,
  type AgreementEvent,
  type ApprovalState,
  type PartyApproval,
} from '../lib/agreement-negotiation';
import type { AgreementTerm } from '../lib/agreements';

const PARENT = '7f3f0c06-51a5-4d8c-9d3c-0d0a3e6f1b11';

const UPTIME: AgreementTerm = {
  id: 'term-1',
  type: 'uptime',
  title: 'Uptime Guarantee',
  metric: 'uptime_percent',
  target: 99.9,
  window: 'monthly',
  breach_consequence: { type: 'credit', credit_percent: 10 },
};
const LATENCY: AgreementTerm = {
  id: 'term-2',
  type: 'latency',
  metric: 'p95',
  target: 200,
  window: 'rolling_24h',
  breach_consequence: { type: 'notification' },
};
const RATE: AgreementTerm = {
  id: 'term-3',
  type: 'rate_limit',
  metric: 'requests_per_minute',
  target: 1000,
  window: 'monthly',
  breach_consequence: { type: 'notification' },
};

const CONTENT: AgreementContentLike = {
  title: 'Orders API SLA',
  description: null,
  parties: [
    { name: 'Acme', role: 'provider' },
    { name: 'Globex', role: 'consumer' },
  ],
  terms: [UPTIME, LATENCY],
  effective_start: '2027-01-01',
  effective_end: null,
  renewal_date: null,
  legal_text: null,
};

function comment(id: string, extra: Partial<AgreementComment> = {}): AgreementComment {
  return {
    id,
    term_id: null,
    parent_id: null,
    version: 1,
    body: `Comment ${id}`,
    author: 'ada@example.com',
    created_at: '2026-12-04T10:00:00Z',
    ...extra,
  };
}

describe('threads', () => {
  const comments = [
    comment('a', { term_id: 'term-1' }),
    comment('b'),
    comment('c', { term_id: 'term-1', parent_id: 'a' }),
    comment('d', { term_id: 'term-1', parent_id: 'a' }),
    comment('e', { term_id: 'term-2' }),
    comment('f', { parent_id: 'gone' }),
  ];
  const threads = buildThreads(comments);

  it('groups replies under the comment that opened their thread, in order', () => {
    expect(threads.map((thread) => [thread.root.id, thread.replies.map((r) => r.id)])).toEqual([
      ['a', ['c', 'd']],
      ['b', []],
      ['e', []],
      ['f', []],
    ]);
  });

  it('shows a reply whose opening comment was not read as a thread of its own', () => {
    expect(threads.find((thread) => thread.root.id === 'f')?.replies).toEqual([]);
  });

  it('picks one clause’s threads, or the agreement’s, and counts replies', () => {
    expect(threadsOn(threads, 'term-1').map((thread) => thread.root.id)).toEqual(['a']);
    expect(threadsOn(threads, null).map((thread) => thread.root.id)).toEqual(['b', 'f']);
    expect(threadsOn(threads, 'term-9')).toEqual([]);
    expect(countComments(threadsOn(threads, 'term-1'))).toBe(3);
    expect(countComments([])).toBe(0);
  });
});

describe('diff', () => {
  it('matches clauses by id and says which were added, removed or changed', () => {
    const raised = { ...UPTIME, target: 99.95 };
    const changes = diffTerms([UPTIME, LATENCY], [raised, RATE]);
    expect(changes.map((change) => [change.kind, (change.after ?? change.before)?.id])).toEqual([
      ['changed', 'term-1'],
      ['added', 'term-3'],
      ['removed', 'term-2'],
    ]);
    expect(changes[0].before?.target).toBe(99.9);
    expect(changes.map(changeLabel)).toEqual(['Changed', 'Added', 'Removed']);
  });

  it('treats an unset optional field and a missing one as the same', () => {
    const [change] = diffTerms([UPTIME], [{ ...UPTIME, scope: undefined, exclusions: '' }]);
    expect(change.kind).toBe('unchanged');
  });

  it('matches clauses without an id by their content', () => {
    const bare: AgreementTerm = { ...LATENCY, id: undefined };
    expect(diffTerms([bare], [bare]).map((change) => change.kind)).toEqual(['unchanged']);
    expect(diffTerms([bare], [{ ...bare, target: 300 }]).map((change) => change.kind)).toEqual([
      'added',
      'removed',
    ]);
  });

  it('says nothing differs for the same content', () => {
    const diff = diffAgreement(CONTENT, {
      ...CONTENT,
      terms: [...CONTENT.terms],
    });
    expect(diff.changed).toBe(false);
    expect(diff.fields).toEqual([]);
  });

  it('lists the other fields that differ, with the legal text as a size', () => {
    const diff = diffAgreement(CONTENT, {
      ...CONTENT,
      title: 'Orders API SLA v2',
      effective_end: '2027-12-31',
      parties: [...CONTENT.parties, { name: 'Auditor', role: 'observer' }],
      legal_text: 'One.\n\nTwo.',
    });
    expect(diff.changed).toBe(true);
    expect(diff.fields).toEqual([
      { label: 'Title', before: 'Orders API SLA', after: 'Orders API SLA v2' },
      {
        label: 'Parties',
        before: 'Acme (provider), Globex (consumer)',
        after: 'Acme (provider), Globex (consumer), Auditor (observer)',
      },
      { label: 'Ends', before: 'Not set', after: '2027-12-31' },
      {
        label: 'Legal text',
        before: 'None',
        after: '2 paragraphs, 10 characters',
      },
    ]);
  });

  it('counts a reorder as a change', () => {
    const diff = diffAgreement(CONTENT, {
      ...CONTENT,
      terms: [LATENCY, UPTIME],
    });
    expect(diff.changed).toBe(true);
    expect(diff.fields).toEqual([
      {
        label: 'Clause order',
        before: 'Uptime Guarantee, Response latency',
        after: 'Response latency, Uptime Guarantee',
      },
    ]);
  });

  it('describes a clause in a sentence, or a dash for a side without one', () => {
    expect(termLine(UPTIME)).toBe(
      '99.9% uptime measured monthly; breach triggers 10% service credit',
    );
    expect(termLine(undefined)).toBe('—');
  });
});

describe('approvals', () => {
  const row = (extra: Partial<PartyApproval>): PartyApproval => ({
    party: 'Acme',
    role: 'provider',
    required: true,
    approved: false,
    ...extra,
  });
  const state = (parties: PartyApproval[], complete = false): ApprovalState => ({
    status: 'in_review',
    version: 3,
    complete,
    missing: parties.filter((p) => p.required && !p.approved).map((p) => p.party),
    parties,
  });

  it('summarizes how many required parties approved the current version', () => {
    expect(
      approvalSummary(
        state([row({ approved: true }), row({ party: 'Globex' }), row({ required: false })]),
      ),
    ).toBe('1 of 2 required parties have approved version 3.');
    expect(approvalSummary(state([row({})]))).toBe('0 of 1 required party has approved version 3.');
    expect(approvalSummary(state([row({ approved: true })], true))).toBe(
      'Every required party has approved version 3. The agreement can be activated.',
    );
  });

  it('says who recorded an approval, what a party approved before, and that an observer does not', () => {
    const when = (iso: string) => `<${iso}>`;
    expect(
      partyApprovalLine(
        row({
          approved: true,
          approved_by: 'ada@example.com',
          approved_at: 'T',
        }),
        3,
        when,
      ),
    ).toBe('Approved version 3, recorded by ada@example.com on <T>.');
    expect(partyApprovalLine(row({ last_approved_version: 2 }), 3, when)).toBe(
      'Approved version 2; version 3 is waiting for approval.',
    );
    expect(partyApprovalLine(row({}), 3, when)).toBe('Version 3 is waiting for approval.');
    expect(partyApprovalLine(row({ required: false, role: 'observer' }), 3, when)).toBe(
      'Observer: follows the agreement and does not approve.',
    );
  });
});

describe('history', () => {
  const event = (id: string, extra: Partial<AgreementEvent>): AgreementEvent => ({
    id,
    action: 'submit',
    from_status: 'draft',
    to_status: 'in_review',
    version: 1,
    actor: 'ada@example.com',
    at: '2026-12-04T09:00:00Z',
    ...extra,
  });
  const events = [
    event('3', {
      action: 'approve',
      party: 'Globex',
      version: 2,
      at: '2026-12-04T12:00:00Z',
    }),
    event('2', {
      action: 'propose',
      version: 2,
      reason: 'Raise uptime',
      actor: 'bo@example.com',
      at: '2026-12-04T11:00:00Z',
    }),
    event('1', {}),
    event('0', {
      action: 'create',
      from_status: null,
      to_status: 'draft',
      actor: null,
    }),
  ];
  const comments = [
    comment('a', {
      term_id: 'term-1',
      created_at: '2026-12-04T10:00:00Z',
      body: 'Why 99.9?',
    }),
    comment('b', {
      parent_id: 'a',
      term_id: 'term-1',
      created_at: '2026-12-04T10:30:00Z',
    }),
    comment('c', { term_id: 'term-9', created_at: '2026-12-04T10:40:00Z' }),
    comment('d', { created_at: '2026-12-04T10:50:00Z', author: null }),
  ];

  it('merges events and comments, newest first, in words', () => {
    const entries = historyEntries(events, comments, [UPTIME, LATENCY]);
    expect(entries.map((entry) => `${entry.actor} ${entry.text}`)).toEqual([
      'ada@example.com recorded the approval of version 2 for Globex',
      'bo@example.com proposed changes (version 2)',
      'Someone commented on the agreement',
      'ada@example.com commented on a clause no longer in the agreement',
      'ada@example.com replied on Uptime Guarantee',
      'ada@example.com commented on Uptime Guarantee',
      'ada@example.com submitted version 1 for review',
      'Someone created the draft',
    ]);
    expect(entries[1].detail).toBe('Raise uptime');
    expect(entries[5].detail).toBe('Why 99.9?');
    expect(new Set(entries.map((entry) => entry.key)).size).toBe(entries.length);
  });

  it('finds the proposal that wrote a version', () => {
    expect(proposalOf(events, 2)?.reason).toBe('Raise uptime');
    expect(proposalOf(events, 1)).toBeNull();
  });

  it('shows a time the same way for every reader', () => {
    expect(formatWhen('2026-12-04T14:05:00Z')).toBe('Dec 4, 2026, 2:05 PM UTC');
    expect(formatWhen('2026-12-04T23:30:00+02:00')).toBe('Dec 4, 2026, 9:30 PM UTC');
    expect(formatWhen('soon')).toBe('soon');
  });
});

describe('the BFF checks', () => {
  it('keeps a comment’s text and its clause or thread', () => {
    expect(pickCommentBody({ body: '  Hi  ', term_id: 'term-1' })).toEqual({
      ok: true,
      body: { body: 'Hi', term_id: 'term-1' },
    });
    expect(pickCommentBody({ body: 'Hi', parent_id: PARENT, term_id: 'term-1' })).toEqual({
      ok: true,
      body: { body: 'Hi', parent_id: PARENT },
    });
    expect(pickCommentBody({ body: 'Hi', term_id: null })).toEqual({
      ok: true,
      body: { body: 'Hi' },
    });
  });

  it.each([
    [null, 'Send a JSON object.'],
    [{ body: '  ' }, 'Write a comment first.'],
    [{ body: 'x'.repeat(4001) }, 'A comment holds at most 4000 characters.'],
    [{ body: 'Hi', parent_id: 'nope' }, 'parent_id is not a comment id.'],
    [{ body: 'Hi', term_id: 7 }, 'term_id is not a clause id.'],
    [{ body: 'Hi', author: 'me' }, 'author is not a field of a comment.'],
  ])('refuses the comment %j', (body, error) => {
    expect(pickCommentBody(body)).toEqual({ ok: false, error });
  });

  it('keeps a proposal’s terms and summary, and the version for If-Match', () => {
    expect(pickProposeBody({ terms: [UPTIME], summary: ' Raise it ', version: 2 })).toEqual({
      ok: true,
      body: { terms: [UPTIME], summary: 'Raise it' },
      version: 2,
    });
    expect(pickProposeBody({ terms: [] })).toEqual({
      ok: true,
      body: { terms: [] },
      version: null,
    });
  });

  it.each([
    [{ summary: 'x' }, 'terms must be a list.'],
    [{ terms: ['x'] }, 'Each term must be an object.'],
    [{ terms: new Array(201).fill({}) }, 'An agreement holds at most 200 terms.'],
    [{ terms: [], summary: 'x'.repeat(1001) }, 'summary must be text of at most 1000 characters.'],
    [{ terms: [], version: 0 }, 'version must be a positive whole number.'],
    [{ terms: [], title: 'T' }, 'title is not a field of a proposal.'],
  ])('refuses the proposal %j', (body, error) => {
    expect(pickProposeBody(body)).toEqual({ ok: false, error });
  });

  it('keeps an approval’s party, version and note', () => {
    expect(pickApproveBody({ party: ' Globex ', version: 3, note: ' ok ' })).toEqual({
      ok: true,
      body: { party: 'Globex', version: 3, note: 'ok' },
    });
    expect(pickApproveBody({ party: 'Globex', note: '  ' })).toEqual({
      ok: true,
      body: { party: 'Globex' },
    });
  });

  it.each([
    [{}, 'party must name a party of the agreement.'],
    [{ party: 'Globex', version: 1.5 }, 'version must be a positive whole number.'],
    [{ party: 'Globex', note: 'x'.repeat(1001) }, 'note must be text of at most 1000 characters.'],
    [{ party: 'Globex', actor: 'me' }, 'actor is not a field of an approval.'],
  ])('refuses the approval %j', (body, error) => {
    expect(pickApproveBody(body)).toEqual({ ok: false, error });
  });

  it('takes a status move with or without a reason', () => {
    expect(pickTransitionBody(null)).toEqual({ ok: true, body: null });
    expect(pickTransitionBody({})).toEqual({ ok: true, body: null });
    expect(pickTransitionBody({ reason: ' ready ' })).toEqual({
      ok: true,
      body: { reason: 'ready' },
    });
    expect(pickTransitionBody({ status: 'active' })).toEqual({
      ok: false,
      error: 'status is not a field of a status move.',
    });
    expect(pickTransitionBody([])).toEqual({
      ok: false,
      error: 'Send a JSON object.',
    });
  });

  it('keeps the comment list’s cursor, limit and clause', () => {
    expect(pickCommentsQuery(new URLSearchParams('limit=200&cursor=abc&term_id=term-1'))).toEqual({
      ok: true,
      query: 'cursor=abc&limit=200&term_id=term-1',
    });
    expect(pickCommentsQuery(new URLSearchParams(''))).toEqual({
      ok: true,
      query: '',
    });
    expect(pickCommentsQuery(new URLSearchParams('limit=201'))).toEqual({
      ok: false,
      error: 'limit is 1 to 200.',
    });
    expect(pickCommentsQuery(new URLSearchParams('author=ada'))).toEqual({
      ok: false,
      error: 'author is not a parameter of this list.',
    });
    expect(pickCommentsQuery(new URLSearchParams('term_id='))).toEqual({
      ok: false,
      error: 'term_id is not a clause id.',
    });
  });
});
