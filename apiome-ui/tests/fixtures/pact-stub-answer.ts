/** A saved stub's answer (PFX-9.7, #7325): shared by the dialog's model and page suites. */
export const STUB_ANSWER = {
  id: 's-1',
  provider: 'Billing Service',
  provider_slug: 'billing-service',
  name: 'main',
  sources: [{ kind: 'main' }],
  fallback: 'spec',
  fallback_mock: { project: 'billing-api', version: '2.7.0' },
  url: 'https://mock.apiome.dev/acme/~pacts/billing-service/main',
  created: true,
  report: {
    pacts: [
      {
        consumer: 'Orders UI',
        consumer_version: '3.4.0',
        sha: 'a'.repeat(64),
        interactions: 2,
        sources: ['main'],
      },
    ],
    interactions: [
      {
        consumer: 'Orders UI',
        consumer_version: '3.4.0',
        description: 'an invoice',
        method: 'GET',
        path: '/invoices/7',
        status: 200,
        states: ["invoice 7's here"],
      },
      {
        consumer: 'Orders UI',
        consumer_version: '3.4.0',
        description: 'no invoice',
        method: 'GET',
        path: '/invoices/7',
        status: 404,
        states: ['no invoice exists'],
      },
    ],
    skipped: [
      {
        reason: 'No consumer version with a pact for this provider is deployed anywhere.',
        source: 'deployed',
      },
      {
        reason: 'It is a message, which has no HTTP request to answer.',
        consumer: 'Orders UI',
        consumer_version: '3.4.0',
        description: 'an invoice was paid',
      },
    ],
    notes: [
      '1 interaction(s) declare response generators; the stub answers with the recorded example.',
    ],
    scenarios: ["invoice 7's here", 'no invoice exists'],
  },
};
