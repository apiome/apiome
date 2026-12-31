/**
 * The accessibility gate's route ledger — HIVE-10.2 (#5338).
 *
 * Every redesigned page mockup must name what the axe gate runs for it, so "all redesigned
 * routes" is a list on the record rather than a hope. `tests/a11y-routes.test.ts` fails when a
 * redesigned mockup (one in the visual-parity ledger, or uncovered there for any reason but
 * `awaiting-redesign`) has no entry here.
 *
 * A route is checked in one of three ways, none of which needs a database or a session:
 *
 * - **`fixtures`** — committed jsdom dumps of the page (`e2e/fixtures/<dir>/`), mounted into
 *   `/login` (which compiles the real `globals.css`). `gate.spec.ts` runs axe over *every* file in
 *   the directory, or only `files` when listed, in light, dark and high contrast.
 * - **`route`** — a page that renders without a session (`/login`, the `/design-system`
 *   galleries); `gate.spec.ts` loads it and runs axe in the three gate themes.
 * - **`spec`** — a page whose browser suite builds its markup inline. The a11y Playwright config
 *   runs that spec file as is; its axe tests import `e2e/support/a11y` and cover the gate themes.
 */

import { PARITY_ROUTES } from '../visual/routes';

/** How the gate checks one route. */
export type A11ySubject =
  | { kind: 'fixtures'; dir: string; files?: readonly string[] }
  | { kind: 'route'; path: string }
  | { kind: 'spec'; file: string };

/** One ledger entry. */
export interface A11yRoute {
  /** Stable id, used in test titles. */
  id: string;
  /** The page mockup under `docs/mockups/` this checks, or `null` for a surface with none. */
  mockup: string | null;
  /** What the gate runs. */
  subject: A11ySubject;
}

/** Pages the visual-parity harness already mounts from fixtures: gate the whole fixture directory. */
const FROM_PARITY: A11yRoute[] = PARITY_ROUTES.map((route) => {
  if (route.subject.kind !== 'fixture') {
    return { id: route.id, mockup: route.mockup, subject: { kind: 'route', path: route.route } };
  }
  return { id: route.id, mockup: route.mockup, subject: { kind: 'fixtures', dir: route.subject.dir } };
});

/** The rest of the redesign, and surfaces that have no page mockup of their own. */
const ADDITIONAL: A11yRoute[] = [
  // Auth and shells outside the app frame.
  { id: 'login', mockup: 'auth/login.html', subject: { kind: 'route', path: '/login' } },
  { id: 'two-factor', mockup: 'auth/two-factor.html', subject: { kind: 'spec', file: 'two-factor-a11y.spec.ts' } },
  {
    id: 'signup-oauth',
    mockup: 'auth/signup-oauth.html',
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['signup-oauth.html'] },
  },
  {
    // `/signup` (SGN-1.2): open and closed, the email form, check-your-email (SGN-1.1), and the
    // confirmation page's states.
    id: 'signup-email',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'signup.html',
        'signup-closed.html',
        'signup-form.html',
        'signup-check-email.html',
        'signup-verify-confirm.html',
        'signup-verified.html',
        'signup-verify-expired.html',
      ],
    },
  },
  {
    id: 'onboarding',
    mockup: 'auth/onboarding.html',
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['onboarding-welcome.html', 'onboarding-organization.html', 'onboarding-two-factor.html'] },
  },
  { id: 'admin-login', mockup: 'admin/login.html', subject: { kind: 'route', path: '/admin/dashboard' } },
  { id: 'launcher', mockup: 'home/launcher.html', subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['launcher.html'] } },
  { id: 'shell', mockup: 'foundations/shell.html', subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['shell.html'] } },
  {
    id: 'settings-pane',
    mockup: 'foundations/settings-pane.html',
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['settings-pane.html'] },
  },
  { id: 'design-system', mockup: 'foundations/design-system.html', subject: { kind: 'route', path: '/design-system' } },

  // Overlays drawn over a page.
  { id: 'import-wizard', mockup: 'build/import-wizard.html', subject: { kind: 'fixtures', dir: 'hive-import-wizard' } },
  { id: 'version-dialogs', mockup: 'build/version-dialogs.html', subject: { kind: 'fixtures', dir: 'hive-version-dialogs' } },
  { id: 'repository-new', mockup: 'sources/repository-new.html', subject: { kind: 'fixtures', dir: 'hive-add-repository' } },

  // Pages whose browser suites build their markup inline.
  { id: 'home', mockup: 'home/overview.html', subject: { kind: 'spec', file: 'hive-home.spec.ts' } },
  { id: 'help', mockup: 'foundations/help.html', subject: { kind: 'spec', file: 'hive-help.spec.ts' } },
  { id: 'lint-posture', mockup: 'govern/lint-posture.html', subject: { kind: 'spec', file: 'hive-lint-workspace.spec.ts' } },
  { id: 'style-guides', mockup: 'govern/style-guides.html', subject: { kind: 'spec', file: 'hive-style-guides.spec.ts' } },
  {
    id: 'style-guide-detail',
    mockup: 'govern/style-guide-detail.html',
    subject: { kind: 'spec', file: 'hive-style-guide-detail.spec.ts' },
  },
  { id: 'api-keys', mockup: 'workspace/api-keys.html', subject: { kind: 'spec', file: 'hive-api-keys.spec.ts' } },
  { id: 'audit', mockup: 'workspace/audit.html', subject: { kind: 'spec', file: 'hive-audit.spec.ts' } },
  { id: 'members', mockup: 'workspace/members.html', subject: { kind: 'spec', file: 'hive-members.spec.ts' } },
  { id: 'roles', mockup: 'workspace/roles.html', subject: { kind: 'spec', file: 'hive-roles.spec.ts' } },
  { id: 'tenants', mockup: 'workspace/tenants.html', subject: { kind: 'spec', file: 'hive-tenants.spec.ts' } },

  // Redesigned ahead of their mockup's roadmap slot, or with no page mockup at all.
  // TFA-1.3 (#5657): the blocking enrolment screen of a workspace that requires two-factor.
  {
    id: 'two-factor-required',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['two-factor-required.html'] },
  },
  { id: 'projects', mockup: null, subject: { kind: 'spec', file: 'hive-projects.spec.ts' } },
  {
    // RC6-H2 (#6209): the Projects page as the components render it — `hive-projects.spec.ts`
    // above checks hand-written copies of its markup — plus the New and Edit project dialogs,
    // dumped by `tests/projects-hive-redesign.test.tsx`.
    id: 'projects-rendered',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['projects-cards.html', 'projects-table.html', 'projects-create-dialog.html', 'projects-edit-dialog.html'],
    },
  },
  {
    // RC6-H2 (#6209): the Catalog and Versions dialogs no page suite dumps — Convert to OpenAPI,
    // Import to catalog, the version Export dialog and the Unpublish confirm — dumped by
    // `tests/rc6-dialog-fixtures.test.tsx`.
    id: 'rc6-dialogs',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-rc6-dialogs' },
  },
  { id: 'profile', mockup: null, subject: { kind: 'spec', file: 'hive-profile.spec.ts' } },
  { id: 'linked-accounts', mockup: null, subject: { kind: 'spec', file: 'hive-linked-accounts.spec.ts' } },
  { id: 'project-discussion', mockup: null, subject: { kind: 'fixtures', dir: 'project-discussion' } },
  { id: 'mock-correlation', mockup: null, subject: { kind: 'fixtures', dir: 'hive-mock-correlation' } },
  {
    id: 'connectors',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'connectors.html',
        'connector-add.html',
        'connector-add-mcp-registry.html',
        'connector-add-registry.html',
        'connector-add-schema-registry.html',
        'connector-detail.html',
        'connector-runs.html',
      ],
    },
  },
  {
    // CDG-2.4 (#5963): the teams list and a team page, dumped by `tests/teams-pages.test.tsx`.
    id: 'teams',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['teams.html', 'team-detail.html'] },
  },
  {
    // EID-1.2 (#5012): Workspace → Single sign-on — the provider list and the drawer's Configure
    // and Domains tabs (`tests/workspace-sso-page.test.tsx`), and the sign-in form once an email
    // routes to SSO (`tests/login-email-first-sso.test.tsx`).
    id: 'workspace-sso',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'sso-providers.html',
        'sso-provider-configure.html',
        'sso-domain-verify.html',
        'login-sso-routed.html',
        // EID-1.3 (#5013): where a sign-in lands when the workspace has no seat left
        // (`tests/login-out-of-seats.test.tsx`).
        'login-out-of-seats.html',
      ],
    },
  },
  {
    // CDG-3.4 (#5969): the graph page, the Dependencies tab and the blast-radius drawer, dumped by
    // `tests/dependency-graph-ui.test.tsx`.
    id: 'dependency-graph',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'dependency-graph.html',
        'dependency-graph-truncated.html',
        'dependencies-tab.html',
        'dependencies-runtime.html',
        'blast-radius.html',
      ],
    },
  },
  {
    // CDG-4.5 (#5977): the catalog item's Subjects tab and the Workspace → Schema registry page,
    // dumped by `tests/schema-registry-ui.test.tsx`.
    id: 'schema-registry',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['catalog-item-subjects.html', 'schema-registry.html'] },
  },
  {
    // CDG-5.1 (#5979): the catalog home's kind tiles, callouts and cross-kind list, dumped by
    // `tests/catalog-entities-ui.test.tsx`.
    id: 'catalog-kinds',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['catalog-kinds.html'] },
  },
  {
    // CDG-5.2 (#5980): an agent's page and a model's page, dumped by `tests/catalog-agents-ui.test.tsx`.
    id: 'catalog-agents',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['agent-entity.html', 'model-entity.html'] },
  },
  {
    // CDG-5.3 (#5981): a gateway config page and the push-back fidelity report, dumped by
    // `tests/gateway-config-ui.test.tsx`.
    id: 'gateway-configs',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['gateway-config-entity.html', 'export-studio-gateway.html'] },
  },
  {
    // CDG-5.4 (#5982): the Facts checklist of a catalog item and of an MCP server, dumped by
    // `tests/catalog-facts-ui.test.tsx`.
    id: 'catalog-facts',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['entity-facts.html', 'scorecard-kind.html'] },
  },
  {
    // CDG-5.5 (#5983): a Backstage import report and the Import to catalog wizard's Compass step,
    // dumped by `tests/catalog-migrations-ui.test.tsx`.
    id: 'catalog-migrations',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['backstage-import-report.html', 'import-wizard-compass.html'] },
  },
  {
    // PFX-2.5 (#6929): a bi-directional comparison's fidelity report, dumped by
    // `tests/pact-comparison-fidelity-ui.test.tsx`.
    id: 'pact-comparison-fidelity',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['pact-comparison-fidelity.html'] },
  },
  {
    // PFX-3.3 (#6933): a provider's registered provider states and the pre-run check of its pacts,
    // dumped by `tests/pact-provider-states-ui.test.tsx`.
    id: 'pact-provider-states',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['pact-provider-states.html'] },
  },
  {
    // PFX-5.1 (#6945): the Pacticipants list and one pacticipant's page (versions, branches, tags,
    // environments), dumped by `tests/pact-pacticipants-ui.test.tsx`.
    id: 'pact-pacticipants',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['pact-pacticipants.html', 'pact-pacticipant-detail.html'],
    },
  },
  {
    // PFX-5.2 (#6946): one integration's pact — interactions, verification status, changes since
    // the previous pact, history — dumped by `tests/pact-detail-ui.test.tsx`.
    id: 'pact-detail',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['pact-detail.html'] },
  },
  {
    // PFX-5.3 (#6947): a pacticipant's integration network — the diagram with each integration's
    // verdict and the integrations table — dumped by `tests/pact-network-ui.test.tsx`.
    id: 'pact-network',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['pact-network.html'] },
  },
  {
    // PFX-5.4 (#6948): the matrix — query builder, verdict explained, grid and rows — and the
    // can-i-deploy console, dumped by `tests/pact-matrix-ui.test.tsx`.
    id: 'pact-matrix',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['pact-matrix.html', 'pact-can-i-deploy.html'] },
  },
  {
    // PFX-5.5 (#6949): a provider's Verification page (KPI strip, pacts with Re-run, history) and
    // one result (expected vs actual, requests, raw log), dumped by `tests/pact-verification-ui.test.tsx`.
    id: 'pact-verification',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['pact-verification.html', 'pact-verification-result.html'],
    },
  },
  {
    // PFX-6.2 (#6954): Verification settings (defaults and overrides), the Re-publish requests list
    // and one request, dumped by `tests/pact-remediation-ui.test.tsx`.
    id: 'pact-remediation',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['pact-verification-settings.html', 'pact-republish-requests.html', 'pact-republish-request.html'],
    },
  },
  {
    // PFX-8.16 (#7313): the Migration wizard on Choose (a finished dry run) and on Copy (a running
    // copy with two failures); PFX-8.17 (#7314) on Switch over (every answer agrees, keep-in-sync on).
    // Dumped by `tests/pact-migrate-wizard-ui.test.tsx`.
    id: 'pact-migrate',
    mockup: 'contracts/migrate.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['pact-migrate-choose.html', 'pact-migrate-copy.html', 'pact-migrate-switch.html'],
    },
  },
  {
    // PFX-8.18 (#7315): the Export page on A pact from a project (a derived pact with its checklist),
    // dumped by `tests/pact-export-ui.test.tsx`.
    id: 'pact-export',
    mockup: 'contracts/export.html',
    // PFX-8.19 (#7316): Provider test scaffolding, with a flagged state.
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['pact-export.html', 'pact-export-scaffold.html'] },
  },
  {
    // PFX-8.20 (#7317): Set up pacts — six sections, the next one (Connect your pipelines) open,
    // dumped by `tests/pact-setup-ui.test.tsx`.
    id: 'pact-setup',
    mockup: 'contracts/setup.html',
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['pact-setup.html'] },
  },
  {
    // CAG-1.2 (#6976): an agreement's Terms editor (cards, the first open), the Add clause dialog
    // over it, and the legal-style Preview. Dumped by `tests/agreements-terms-ui.test.tsx`. No page
    // mockup in this repository (the CAG mockups live with the private roadmap).
    id: 'agreements',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['agreement-terms.html', 'agreement-term-dialog.html', 'agreement-preview.html'],
    },
  },
  {
    // CAG-1.6 (#6980): the agreements dashboard — the summary bar, the view tabs and the table —
    // on All agreements, Expiring soon and Violations. Dumped by
    // `tests/agreement-dashboard-ui.test.tsx`. No page mockup in this repository.
    id: 'agreements-dashboard',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'agreements-dashboard.html',
        'agreements-dashboard-expiring.html',
        'agreements-dashboard-violations.html',
      ],
    },
  },
  {
    // CAG-1.3 (#6977): the agreement template gallery, its Use template dialog, and an agreement's
    // Save as template and Edit legal text dialogs. Dumped by `tests/agreement-templates-ui.test.tsx`.
    // No page mockup in this repository (the CAG mockups live with the private roadmap).
    id: 'agreement-templates',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'agreement-templates.html',
        'agreement-template-use.html',
        'agreement-save-template.html',
        'agreement-legal-text.html',
      ],
    },
  },
  {
    // CAG-1.4 (#6978): an agreement's Negotiate tab — the approval checklist, what a proposal
    // changed, the clauses and the history — with a clause's comment popover and the Propose
    // changes dialog over it. Dumped by `tests/agreement-negotiation-ui.test.tsx`. No page mockup
    // in this repository (the CAG mockups live with the private roadmap).
    id: 'agreement-negotiation',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'agreement-negotiate.html',
        'agreement-negotiate-comments.html',
        'agreement-negotiate-propose.html',
      ],
    },
  },
  {
    // CAG-1.5 (#6979): an agreement's Sign tab — the signing checklist, the agreement read-only and
    // the signature block with its acknowledgment ticked; and the same tab once the last signature
    // activated the agreement (Download signed PDF, the signature record). Dumped by
    // `tests/agreement-signing-ui.test.tsx`. No page mockup in this repository (the CAG mockups
    // live with the private roadmap).
    id: 'agreement-signing',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['agreement-sign.html', 'agreement-sign-active.html'],
    },
  },
  {
    // CAG-2.1 (#6981): an agreement's Data sharing tab — a shared class's property tree, access level
    // and handling requirements — and the Add schema picker over it. Dumped by
    // `tests/agreement-data-sharing-ui.test.tsx`. No page mockup in this repository (the CAG
    // mockups live with the private roadmap).
    id: 'agreement-data-sharing',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['agreement-data-sharing.html', 'agreement-schema-picker.html'],
    },
  },
  {
    // CAG-2.2 (#6982): an agreement's Consent tab — the consent summary, the shared classes and the
    // consent log — with the Record consent dialog and a grant's dialog (evidence, log, revoke).
    // CAG-2.5 (#6985) adds the Data recall section, the Revoke consent confirm (also the
    // `/consent/revoke?grant=` route) and the Confirm deletion dialog.
    // Dumped by `tests/agreement-consent-ui.test.tsx`. No page mockup in this repository (the CAG
    // mockups live with the private roadmap).
    id: 'agreement-consent',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'agreement-consent.html',
        'agreement-consent-record.html',
        'agreement-consent-grant.html',
        'agreement-consent-revoke.html',
        'agreement-recall-confirm.html',
      ],
    },
  },
  {
    // CAG-2.3 (#6983): an agreement's Renewal tab — the dates, a scheduled automatic renewal, the
    // settings and the renewal history — with the Opt out and Renew now dialogs. Dumped by
    // `tests/agreement-renewal-ui.test.tsx`. No page mockup in this repository (the CAG mockups live
    // with the private roadmap).
    id: 'agreement-renewal',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['agreement-renewal.html', 'agreement-renewal-opt-out.html', 'agreement-renewal-renew.html'],
    },
  },
  {
    // CAG-2.4 (#6984): an agreement's Usage tab — the compliance summary, the deviations, a bar chart
    // per shared class against its daily limit, the access log and the retention form. Dumped by
    // `tests/agreement-usage-ui.test.tsx`. No page mockup in this repository (the CAG mockups live
    // with the private roadmap).
    id: 'agreement-usage',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['agreement-usage.html'] },
  },
  {
    // PFX-9.3 (#7321): Generate a pact from a mock — a recording with its grouped calls, and the
    // review dialog — dumped by `tests/pact-from-mock-ui.test.tsx`; PFX-9.5 (#7323): operations ×
    // scenarios, dumped by `tests/pact-from-mock-sources-ui.test.tsx`; PFX-9.6 (#7324): Keep it
    // current from CI, dumped by `tests/pact-recording-ui.test.tsx`; PFX-9.7 (#7325): Serve pacts as
    // a mock, dumped by `tests/pact-stub-ui.test.tsx`.
    id: 'pact-from-mock',
    mockup: 'contracts/pact-from-mock.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'pact-from-mock.html',
        'pact-from-mock-review.html',
        'pact-from-mock-scenarios.html',
        'pact-from-mock-ci.html',
        'pact-stub-dialog.html',
      ],
    },
  },
  {
    // PFX-8.15 (#7312): Pacts settings → Secrets, CI and commit statuses, Agents, dumped by
    // `tests/pact-settings-tabs-ui.test.tsx`.
    id: 'pact-settings-tabs',
    mockup: 'contracts/settings.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['pact-settings-secrets.html', 'pact-settings-ci.html', 'pact-settings-agents.html'],
    },
  },
  {
    // RMK-6 (#7730): Pacts settings → Mock capture, dumped by `tests/pact-settings-capture-ui.test.tsx`.
    id: 'pact-settings-capture',
    mockup: 'contracts/settings.html',
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['pact-settings-capture.html'] },
  },
  {
    // PFX-8.14 (#7311): Pacts settings → Clean-up (keep-rules, If it ran now, Recently deleted),
    // dumped by `tests/pact-settings-cleanup-ui.test.tsx`.
    id: 'pact-settings-cleanup',
    mockup: 'contracts/settings.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['pact-settings-cleanup.html'],
    },
  },
  {
    // SCT-6.1 (#7403): the Contracts landing (strip, facts, contracts table, ways in, the same
    // from anywhere) and an empty workspace with its explainer, dumped by
    // `tests/contracts-overview-ui.test.tsx`.
    id: 'contracts-overview',
    mockup: 'contract-testing/overview.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['contracts-overview.html', 'contracts-overview-empty.html'],
    },
  },
  {
    // SCT-6.2 (#7404): Check a payload — the form filled in, a failed result (findings grouped by
    // part, the spec beside what was sent) and the Upload tab listing a HAR capture's entries,
    // dumped by `tests/contracts-check-ui.test.tsx`.
    id: 'contracts-check',
    mockup: 'contract-testing/check.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['contracts-check.html', 'contracts-check-result.html', 'contracts-check-har.html'],
    },
  },
  {
    // SCT-6.6 (#7408): Check a workflow trace — a HAR chosen, and a failed result (mapping, step rail,
    // data flow) — dumped by `tests/contracts-trace-ui.test.tsx`.
    id: 'contracts-workflow-trace',
    mockup: 'contract-testing/workflow-trace.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['contracts-workflow-trace.html', 'contracts-workflow-trace-result.html'],
    },
  },
  {
    // SCT-6.3 (#7405): All contracts (two rows chosen, the bulk bar open), the New contract dialog
    // filled in, and Import contract files showing what each file does, dumped by
    // `tests/contracts-list-ui.test.tsx`.
    id: 'contracts-list',
    mockup: 'contract-testing/contracts.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['contracts-list.html', 'contracts-new.html', 'contracts-import.html'],
    },
  },
  {
    // SCT-6.4 (#7406): one contract — the Cases tab under the facts line and verdict tiles, the
    // case editor drawer open on a case, and the Revisions tab with a case diff, dumped by
    // `tests/contracts-detail-ui.test.tsx` — and the editor on a payload for a schema (SCT-9.8, #7483),
    // dumped by `tests/contracts-schema-cases-ui.test.tsx`.
    id: 'contract-detail',
    mockup: 'contract-testing/contract.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['contract-detail.html', 'contract-case-editor.html', 'contract-case-schema.html', 'contract-revisions.html'],
    },
  },
  {
    // SCT-6.5 (#7407): one run of a contract — banner, stamps, cases worst first and the worst case
    // open in the Check page's result view — dumped by `tests/contracts-runs-ui.test.tsx`;
    // and a run whose version lost a schema (SCT-9.8, #7483), by `tests/contracts-schema-cases-ui.test.tsx`.
    id: 'contract-run',
    mockup: 'contract-testing/run.html',
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['contract-run.html', 'contract-run-schema.html'] },
  },
  {
    // SCT-6.5 (#7407): every contract run of the workspace with its filters, dumped by
    // `tests/contracts-runs-ui.test.tsx`.
    id: 'contract-runs',
    mockup: 'contract-testing/runs.html',
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['contract-runs.html'] },
  },
  {
    // SCT-7.1 (#7412): the Publish dialog with a blocking Contracts card, dumped by
    // `tests/versions-hive-redesign.test.tsx`.
    id: 'publish-contracts-card',
    mockup: 'contract-testing/publish-card.html',
    subject: { kind: 'fixtures', dir: 'hive-versions', files: ['publish-contracts.html'] },
  },
  {
    // PFX-8.1 (#7298): the Pacts landing (strip, facts, integrations, ways in) and an empty
    // workspace with the first-run checklist, dumped by `tests/pact-overview-ui.test.tsx`.
    id: 'pact-overview',
    mockup: 'contracts/overview.html',
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['pact-overview.html', 'pact-overview-empty.html'],
    },
  },
  {
    // PFX-6.3 (#6955): Pact health (every pair worst first) and one pair's health with its
    // signals and trends, dumped by `tests/pact-health-ui.test.tsx`.
    id: 'pact-health',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['pact-health.html', 'pact-pair-health.html'],
    },
  },
  {
    // PFX-5.6 (#6950): the Webhooks page (webhooks with their newest delivery, recent deliveries),
    // one webhook (overview, request, delivery log) and one delivery (each attempt's log), dumped
    // by `tests/pact-webhooks-ui.test.tsx`.
    id: 'pact-webhooks',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: ['pact-webhooks.html', 'pact-webhook-detail.html', 'pact-webhook-delivery.html'],
    },
  },
  {
    // PFX-5.7 (#6951): the Environments dashboard — since PFX-8.13 (#7310) the what-is-where board
    // and its History view — one environment (overview, deployed now, released, deployment history)
    // and the deploy simulator (verdict, what else changes, CLI), dumped by
    // `tests/pact-environments-ui.test.tsx`.
    id: 'pact-environments',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'pact-environments-board.html',
        'pact-environments-history.html',
        'pact-environment-detail.html',
        'pact-deploy-simulator.html',
      ],
    },
  },
  {
    // X3 (#6224): the released export surfaces of E1. The Source and Target steps (the target grid),
    // the several-targets Verify and the bulk dialog after a run are gated with the whole
    // `hive-export-studio` directory under the parity entry `export-studio`; this entry adds the
    // other three steps, dumped by `tests/ExportStudio.test.tsx`, the source picker (both of its
    // lists), dumped by `tests/export-source-picker.test.tsx`, and the bulk Export… dialog with a
    // target picked, dumped by `tests/export-multi.test.tsx`. No file is exempt.
    id: 'export-e1',
    mockup: null,
    subject: {
      kind: 'fixtures',
      dir: 'hive-a11y',
      files: [
        'export-studio-options.html',
        'export-studio-verify.html',
        'export-studio-review.html',
        'export-source-picker.html',
        'export-source-picker-versions.html',
        'export-bulk-pick.html',
      ],
    },
  },
  {
    // APX-1.1 (#6098): Ship → Products and one product's editor, dumped by
    // `tests/api-products-ui.test.tsx`.
    id: 'api-products',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['api-products-list.html', 'api-product-editor.html'] },
  },
  {
    // APX-1.2 (#6099): the product editor with the plan editor open, dumped by
    // `tests/api-plans-ui.test.tsx`.
    id: 'api-plans',
    mockup: null,
    subject: { kind: 'fixtures', dir: 'hive-a11y', files: ['api-plan-editor.html'] },
  },
  { id: 'command-palette', mockup: null, subject: { kind: 'route', path: '/design-system/command-palette' } },
  { id: 'page-header', mockup: null, subject: { kind: 'route', path: '/design-system/page-header' } },
  { id: 'shortcut-sheet', mockup: null, subject: { kind: 'route', path: '/design-system/shortcuts' } },
  // OPS-1.7 (#8178): the operations chart kit's gallery. Its design is
  // `docs/mockups/ops-dashboard/index.html`, which is not a Hive parity mockup, so `mockup` is null.
  { id: 'ops-charts', mockup: null, subject: { kind: 'route', path: '/design-system/ops-charts' } },
  // #6274: the Hive Monaco theme, which no other gated page renders. A spec rather than a route,
  // so axe runs only after Monaco has painted the code and the gutter.
  { id: 'code-editor', mockup: null, subject: { kind: 'spec', file: 'hive-code-editor-a11y.spec.ts' } },
];

/** The ledger. */
export const A11Y_ROUTES: readonly A11yRoute[] = [...FROM_PARITY, ...ADDITIONAL];

/** The inline-markup spec files the a11y Playwright config runs alongside `gate.spec.ts`. */
export const A11Y_SPEC_FILES: readonly string[] = [
  ...new Set(
    A11Y_ROUTES.flatMap((route) => (route.subject.kind === 'spec' ? [route.subject.file] : [])),
  ),
];
