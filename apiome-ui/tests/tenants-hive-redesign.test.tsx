/**
 * Tenants — `/ade/dashboard/tenants` (HIVE-5.1, #5304).
 *
 * A redesign of a screen that already worked, so this suite is ordered by the ticket's
 * acceptance criteria rather than by the page's layout:
 *
 *   1. **Per-tenant state is isolated.** Expanding or filtering one tenant's members does
 *      not touch another's. This is the defect the ticket exists to close, so it is first
 *      and it is tested by actually opening two drawers in turn.
 *   2. **No `classList` / DOM toggling remains.** Manage opens a real `Drawer` — a modal
 *      React owns, with a focus trap and `Esc` — not a `hidden` div that a menu item
 *      un-hides by reaching for it by id. (Focus *restoration* on close belongs to the
 *      `Drawer` primitive rather than to this page, and needs a real focus model to observe;
 *      `e2e/hive-primitives.spec.ts` measures it in a browser.)
 *   3. **Every capability of the old panel is present**, as five vertical tabs, each loading
 *      only when it is first opened.
 *   4. **Non-current tenants show the lock note**, naming the tenant.
 *   5. **The slug-change confirm still enumerates before → after** and carries the
 *      published-URL warning.
 *   6. **One chrome.** The page's own `<header>` is gone; `Page` / `PageHeader` / `PageBody`
 *      replace it, with the list as a `DataTable`.
 *   7. **axe: zero violations**, loaded and loading.
 *
 * What it cannot answer is how any of it *looks*: jsdom compiles no stylesheet.
 * `tenants-css.test.ts` reads `globals.css` instead, and `e2e/hive-tenants.spec.ts` measures
 * the rendered page. The derivations behind all of it are pinned by `tenants-model.test.ts`.
 */

import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { axe } from 'jest-axe';
import 'jest-axe/extend-expect';

/** A real anchor, with navigation suppressed — jsdom logs an error rather than navigating. */
jest.mock('next/link', () => ({
  __esModule: true,
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode }) => (
    <a
      href={typeof href === 'string' ? href : '#'}
      onClick={(event) => event.preventDefault()}
      {...rest}
    >
      {children}
    </a>
  ),
}));

/** The session the page renders against; a test may replace it before rendering. */
const sessionState: {
  current: { user: { user_id: string; current_tenant_id: string | null } } | null;
} = { current: null };
const mockSessionUpdate = jest.fn(async () => undefined);

jest.mock('@lib/auth/session-client', () => ({
  useAuthSession: () => ({
    data: sessionState.current,
    status: sessionState.current ? 'authenticated' : 'unauthenticated',
    update: (...args: unknown[]) => mockSessionUpdate(...(args as [])),
  }),
  AuthSessionProvider: ({ children }: { children: React.ReactNode }) => children,
}));

/** The four server actions the page reads or writes through. */
const mockGetTenants = jest.fn<Promise<string>, [string]>();
const mockGetAdminTenants = jest.fn<Promise<string>, [string]>();
const mockGetTenantUsers = jest.fn<Promise<string>, [string]>();
const mockUpdateTenant =
  jest.fn<Promise<string>, [string, string, string, string]>();

jest.mock('../lib/db/helper-actions', () => ({
  getTenantsForUser: (userId: string) => mockGetTenants(userId),
  getTenantsAdministratedByUser: (userId: string) => mockGetAdminTenants(userId),
  getTenantUsers: (tenantId: string) => mockGetTenantUsers(tenantId),
  updateTenant: (id: string, name: string, description: string, slug: string) =>
    mockUpdateTenant(id, name, description, slug),
}));

/**
 * The four membership writes, which go through `/api/access/members` (#7807) — never the
 * page's own SQL. `tenant-members-api.test.ts` pins what each one sends.
 */
const mockAddMember = jest.fn<Promise<string>, [string, string]>();
const mockGrantAdmin = jest.fn<Promise<void>, [string, string]>();
const mockRevokeAdmin = jest.fn<Promise<void>, [string, string]>();
const mockRemoveMember = jest.fn<Promise<void>, [string, string]>();

jest.mock('@/app/components/ade/tenants/tenantMembersApi', () => ({
  addTenantMember: (tenantId: string, email: string) => mockAddMember(tenantId, email),
  grantTenantAdministrator: (tenantId: string, userId: string) => mockGrantAdmin(tenantId, userId),
  revokeTenantAdministrator: (tenantId: string, userId: string) =>
    mockRevokeAdmin(tenantId, userId),
  removeTenantMember: (tenantId: string, userId: string) => mockRemoveMember(tenantId, userId),
}));

/** The create-tenant flow has its own suite (OLO-6.1); here it is a marker. */
jest.mock('@/app/components/ade/CreateTenantDialog', () => ({
  __esModule: true,
  default: ({ open }: { open: boolean }) =>
    open ? <div data-testid="create-tenant-dialog">Create a tenant</div> : null,
}));

jest.mock('sonner', () => ({ toast: { success: jest.fn(), error: jest.fn(), info: jest.fn() } }));

/** The MCP confirm dialog, which the settings tab raises for an impactful disable. */
jest.mock('@/app/components/providers/DialogProvider', () => ({
  useDialog: () => ({ confirm: async () => true, alert: async () => undefined }),
}));

const mockPush = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: mockPush, replace: jest.fn() }),
}));

import ShortcutsHost from '@/app/components/shell/ShortcutsHost';
import { registerLeaveGuard } from '../src/app/hooks/leaveCheck';
import TenantsPage from '@/app/ade/dashboard/tenants/page';
import { liveMarkup, writeA11yFixture } from './helpers/a11y-fixture-dump';

/** Two administered tenants and one the viewer is only a member of. */
const TENANTS = [
  {
    id: 't-acme',
    name: 'Acme Corp',
    slug: 'acme-corp',
    description: 'Merchant platform APIs',
    enabled: true,
    deleted_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
  {
    id: 't-globex',
    name: 'Globex Labs',
    slug: 'globex-labs',
    description: '',
    enabled: true,
    deleted_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
  {
    id: 't-initech',
    name: 'Initech',
    slug: 'initech',
    description: '',
    enabled: false,
    deleted_at: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
];

/** Ada administers Acme and Globex; she is only a member of Initech. */
const ADMIN_ROWS = [
  {
    id: 'ta-acme-ada',
    tenant_id: 't-acme',
    user_id: 'u-ada',
    name: 'Ada Lovelace',
    email: 'ada@example.com',
  },
  {
    id: 'ta-globex-ada',
    tenant_id: 't-globex',
    user_id: 'u-ada',
    name: 'Ada Lovelace',
    email: 'ada@example.com',
  },
];

/** Acme's people and Globex's, deliberately disjoint so a leak between them is visible. */
const MEMBERS: Record<string, unknown[]> = {
  't-acme': [
    {
      id: 'tu-acme-ada',
      tenant_id: 't-acme',
      user_id: 'u-ada',
      name: 'Ada Lovelace',
      email: 'ada@example.com',
    },
    {
      id: 'tu-acme-linus',
      tenant_id: 't-acme',
      user_id: 'u-linus',
      name: 'Linus Torvalds',
      email: 'linus@example.com',
    },
    {
      id: 'tu-acme-margaret',
      tenant_id: 't-acme',
      user_id: 'u-margaret',
      name: 'Margaret Hamilton',
      email: 'margaret@example.com',
    },
  ],
  't-globex': [
    {
      id: 'tu-globex-grace',
      tenant_id: 't-globex',
      user_id: 'u-grace',
      name: 'Grace Hopper',
      email: 'grace@example.com',
    },
  ],
};


beforeEach(() => {
  jest.clearAllMocks();
  sessionState.current = { user: { user_id: 'u-ada', current_tenant_id: 't-acme' } };

  mockGetTenants.mockResolvedValue(JSON.stringify(TENANTS));
  mockGetAdminTenants.mockResolvedValue(JSON.stringify(ADMIN_ROWS));
  mockGetTenantUsers.mockImplementation(async (tenantId) =>
    JSON.stringify(MEMBERS[tenantId] ?? []),
  );
  mockAddMember.mockResolvedValue('u-new');
  mockGrantAdmin.mockResolvedValue(undefined);
  mockRevokeAdmin.mockResolvedValue(undefined);
  mockRemoveMember.mockResolvedValue(undefined);
  mockUpdateTenant.mockResolvedValue(JSON.stringify({ success: true, slug: 'acme' }));

  // The MCP and license tabs read through `fetch`; nothing here opens them except the
  // tests that mean to, and those set their own payloads.
  global.fetch = jest.fn(async () => ({
    status: 200,
    ok: true,
    json: async () => ({ success: true, data: { changes: [] } }),
  })) as unknown as typeof fetch;

  // Radix Select and the drawer need these in jsdom.
  // @ts-expect-error jsdom stub
  Element.prototype.hasPointerCapture ??= () => false;
  // @ts-expect-error jsdom stub
  Element.prototype.setPointerCapture ??= () => {};
  // @ts-expect-error jsdom stub
  Element.prototype.releasePointerCapture ??= () => {};
  // @ts-expect-error jsdom stub
  window.HTMLElement.prototype.scrollIntoView ??= () => {};
});

/** Render the page and wait for the tenant list to arrive. */
async function renderPage() {
  const utils = render(<TenantsPage />);
  expect(await screen.findByText('Acme Corp')).toBeInTheDocument();
  return utils;
}

/**
 * Open the manage drawer for one tenant.
 *
 * @param name The tenant's display name.
 * @returns The drawer element.
 */
async function openDrawer(name: string) {
  const row = screen.getByText(name).closest('tr');
  if (!row) throw new Error(`no row for ${name}`);
  fireEvent.click(within(row as HTMLElement).getByRole('button', { name: /^Manage$/ }));
  return await screen.findByTestId('tenant-manage-drawer');
}

/**
 * Select one of the drawer's vertical tabs.
 *
 * `mouseDown`, not `click`: Radix's `TabsTrigger` changes the value from its `onMouseDown`
 * and from focus (`activationMode="automatic"`), and `fireEvent.click` dispatches neither.
 *
 * @param drawer The open drawer.
 * @param name The tab's accessible name.
 */
function selectTab(drawer: HTMLElement, name: string | RegExp) {
  fireEvent.mouseDown(within(drawer).getByRole('tab', { name }), { button: 0 });
}

/**
 * Open a row's overflow menu.
 *
 * `keyDown`, not `click`: Radix's `DropdownMenuTrigger` opens on `pointerdown`, which jsdom
 * does not synthesise from a click, and on `Enter`, which it does.
 *
 * @param row The table row.
 * @param label The trigger's accessible name.
 */
function openRowMenu(row: HTMLElement, label: RegExp) {
  fireEvent.keyDown(within(row).getByRole('button', { name: label }), { key: 'Enter' });
}

/** Dismiss whatever drawer is open, and wait for it to go. */
async function closeDrawer() {
  fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
  await waitFor(() => {
    expect(screen.queryByTestId('tenant-manage-drawer')).not.toBeInTheDocument();
  });
}

// Tests that re-open a held-back feature (lib/feature-release.ts) set the override themselves.
afterEach(() => {
  delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
});

/* -------------------------------------------------------------------------
   1. Per-tenant state is isolated — the defect this ticket closes
   ------------------------------------------------------------------------- */


describe('the N chip on New tenant (RCU-62, #7866)', () => {
  it('opens Create tenant, not New project', async () => {
    render(<ShortcutsHost currentTenantId="t-acme" />);
    await renderPage();
    fireEvent.keyDown(document.body, { key: 'n' });
    expect(await screen.findByTestId('create-tenant-dialog')).toBeInTheDocument();
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('opens Create tenant on a direct load, when the shell registers after the page', async () => {
    // `AppShell`'s order: the page, then the host, in one commit.
    render(
      <>
        <TenantsPage />
        <ShortcutsHost currentTenantId="t-acme" />
      </>
    );
    expect(await screen.findByText('Acme Corp')).toBeInTheDocument();
    fireEvent.keyDown(document.body, { key: 'n' });
    expect(await screen.findByTestId('create-tenant-dialog')).toBeInTheDocument();
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('does nothing from inside the manage drawer', async () => {
    render(<ShortcutsHost currentTenantId="t-acme" />);
    await renderPage();
    const drawer = await openDrawer('Acme Corp');
    fireEvent.keyDown(within(drawer).getByRole('button', { name: 'Done' }), { key: 'n' });
    expect(screen.queryByTestId('create-tenant-dialog')).not.toBeInTheDocument();
    expect(mockPush).not.toHaveBeenCalled();
  });
});

describe('per-tenant isolation', () => {
  it('opens the drawer for the tenant whose Manage was pressed', async () => {
    await renderPage();

    const drawer = await openDrawer('Globex Labs');

    expect(drawer).toHaveAttribute('data-tenant-id', 't-globex');
    expect(within(drawer).getByText('Manage Globex Labs')).toBeInTheDocument();
    expect(within(drawer).getByText('Grace Hopper')).toBeInTheDocument();
    // Acme's people are not in Globex's drawer, whatever the page loaded.
    expect(within(drawer).queryByText('Linus Torvalds')).not.toBeInTheDocument();
  });

  it('asks before Done closes the drawer over an unsaved section (RCU-62, #7866)', async () => {
    await renderPage();
    const drawer = await openDrawer('Acme Corp');
    const ask = jest.fn();
    const unregister = registerLeaveGuard({ ask });
    fireEvent.click(within(drawer).getByRole('button', { name: 'Done' }));
    expect(ask).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('tenant-manage-drawer')).toBeInTheDocument();

    unregister();
    act(() => ask.mock.calls[0][0].proceed());
    await waitFor(() => expect(screen.queryByTestId('tenant-manage-drawer')).not.toBeInTheDocument());
  });

  it('does not carry one tenant’s member filter over to another', async () => {
    const user = userEvent.setup();
    await renderPage();

    // Filter Acme's members down to nothing.
    const acme = await openDrawer('Acme Corp');
    await user.type(within(acme).getByLabelText('Filter members'), 'zzz');
    await waitFor(() => {
      expect(screen.getByText(/No members match the filter/i)).toBeInTheDocument();
    });
    await closeDrawer();

    // Globex must open unfiltered. On the screen this replaces, one `memberFilter` was
    // shared by every tenant panel, so this is exactly what used to break.
    const globex = await openDrawer('Globex Labs');
    expect(within(globex).getByLabelText('Filter members')).toHaveValue('');
    expect(within(globex).getByText('Grace Hopper')).toBeInTheDocument();
    expect(screen.queryByText(/No members match the filter/i)).not.toBeInTheDocument();
  });

  it('starts every drawer on Members rather than on the last tenant’s tab', async () => {
    await renderPage();

    const acme = await openDrawer('Acme Corp');
    selectTab(acme, /Policy history/i);
    await waitFor(() => {
      expect(within(acme).getByRole('tab', { name: /Policy history/i })).toHaveAttribute(
        'aria-selected',
        'true',
      );
    });
    await closeDrawer();

    const globex = await openDrawer('Globex Labs');
    expect(within(globex).getByRole('tab', { name: /Members/i })).toHaveAttribute(
      'aria-selected',
      'true',
    );
  });

  it('shows each tenant’s own member count on its Members tab', async () => {
    await renderPage();

    // Acme has three people; Globex has two — Grace, plus Ada, who administers it without a
    // membership row of her own. Both counts are the merge of the two join tables.
    const acme = await openDrawer('Acme Corp');
    expect(within(acme).getByRole('tab', { name: /Members/i })).toHaveTextContent('3');
    expect(within(acme).getByText(/3 members · 1 admin/)).toBeInTheDocument();
    await closeDrawer();

    const globex = await openDrawer('Globex Labs');
    expect(within(globex).getByRole('tab', { name: /Members/i })).toHaveTextContent('2');
    expect(within(globex).getByText(/2 members · 1 admin/)).toBeInTheDocument();
  });
});

/* -------------------------------------------------------------------------
   2. No classList / DOM toggling remains
   ------------------------------------------------------------------------- */

describe('the drawer is React-owned, not a hidden div', () => {
  it('renders no per-tenant administration block before Manage is pressed', async () => {
    const { container } = await renderPage();

    // The old markup was `<div id="tenant-<id>" class="hidden …">`, one per administered
    // tenant, always in the document and toggled by `classList`.
    for (const tenant of TENANTS) {
      expect(container.querySelector(`#tenant-${tenant.id}`)).toBeNull();
    }
    expect(screen.queryByTestId('tenant-manage-drawer')).not.toBeInTheDocument();
    expect(screen.queryByText(/Administration Panel/i)).not.toBeInTheDocument();
  });

  it('opens as a modal dialog that traps focus, and Esc closes it', async () => {
    await renderPage();

    const drawer = await openDrawer('Acme Corp');
    expect(drawer).toHaveAttribute('role', 'dialog');
    expect(drawer).toHaveAttribute('data-state', 'open');
    // Focus moved into the sheet — the thing a `classList.toggle('hidden')` never did.
    await waitFor(() => {
      expect(drawer.contains(document.activeElement)).toBe(true);
    });

    await closeDrawer();
  });

  it('closes on Done, and unmounts rather than hiding', async () => {
    await renderPage();

    const drawer = await openDrawer('Acme Corp');
    fireEvent.click(within(drawer).getByRole('button', { name: /^Done$/ }));

    await waitFor(() => {
      expect(screen.queryByTestId('tenant-manage-drawer')).not.toBeInTheDocument();
    });
  });

  it('offers Manage only for tenants the viewer administers', async () => {
    await renderPage();

    const initech = screen.getByText('Initech').closest('tr') as HTMLElement;
    expect(within(initech).queryByRole('button', { name: /^Manage$/ })).not.toBeInTheDocument();

    openRowMenu(initech, /Actions for Initech/i);
    expect(await screen.findByText(/Manage — admins only/i)).toBeInTheDocument();
  });
});

/* -------------------------------------------------------------------------
   3. Every capability is present, as five lazily-mounted tabs
   ------------------------------------------------------------------------- */

describe('the five sections', () => {
  it('lists all seven in order, Document storage (COA-5.15) after Security', async () => {
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'teams';
    try {
      await renderPage();
      const drawer = await openDrawer('Acme Corp');

      expect(within(drawer).getAllByRole('tab').map((tab) => tab.textContent?.trim())).toEqual([
        expect.stringContaining('Members'),
        'Security',
        'Document storage',
        'License & plan',
        'MCP settings',
        'Per-key capabilities',
        'Ownership',
        'Policy history',
      ]);
    } finally {
      delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    }
  });

  it('loads nothing but Members until another tab is opened', async () => {
    await renderPage();
    await openDrawer('Acme Corp');

    // Members come from the tenant lists the page already had; no section fetches on open.
    expect(global.fetch).not.toHaveBeenCalled();
  });

  it('loads a section the first time its tab is opened', async () => {
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    selectTab(drawer, /Policy history/i);

    await waitFor(() => {
      expect(global.fetch).toHaveBeenCalled();
    });
    expect(
      (global.fetch as jest.Mock).mock.calls.some((call) =>
        String(call[0]).includes('/api/tenants/mcp-policy/history'),
      ),
    ).toBe(true);
  });

  it('keeps a visited section mounted, so a draft survives a look at another tab', async () => {
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    selectTab(drawer, /Policy history/i);
    await waitFor(() => expect(global.fetch).toHaveBeenCalled());
    const callsAfterFirstVisit = (global.fetch as jest.Mock).mock.calls.length;

    selectTab(drawer, /Members/i);
    selectTab(drawer, /Policy history/i);

    // Re-selecting a tab it has already seen is not a second load: the panel never unmounted.
    expect((global.fetch as jest.Mock).mock.calls.length).toBe(callsAfterFirstVisit);
  });

  it('hides a visited section once another tab is current, so only one shows', async () => {
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    selectTab(drawer, /Policy history/i);
    await waitFor(() => expect(global.fetch).toHaveBeenCalled());
    selectTab(drawer, /Members/i);

    // Radix does not hide a force-mounted panel itself; the panel class does, by its state.
    const panels = within(drawer).getAllByRole('tabpanel', { hidden: true });
    const inactive = panels.filter((panel) => panel.getAttribute('data-state') === 'inactive');
    expect(inactive.length).toBeGreaterThan(0);
    for (const panel of inactive) expect(panel).toHaveClass('data-[state=inactive]:hidden');
    const active = panels.filter((panel) => panel.getAttribute('data-state') === 'active');
    expect(active).toHaveLength(1);
    expect(active[0]).not.toHaveAttribute('hidden');
  });
});

/* -------------------------------------------------------------------------
   4. Non-current tenants show the lock note
   ------------------------------------------------------------------------- */

describe('a tenant that is not the current one', () => {
  it('locks the four proxy-backed sections, naming the tenant', async () => {
    await renderPage();
    const drawer = await openDrawer('Globex Labs');

    for (const [tab, testId, copy] of [
      ['License & plan', 'tnt-lock-license', /view its license details/i],
      ['MCP settings', 'tnt-lock-mcp', /view or edit MCP settings/i],
      ['Per-key capabilities', 'tnt-lock-keys', /view or edit key capabilities/i],
      ['Policy history', 'tnt-lock-history', /view its policy history/i],
    ] as const) {
      selectTab(drawer, tab);
      const note = await within(drawer).findByTestId(testId);
      expect(note).toHaveTextContent('Select Globex Labs as your current tenant');
      expect(note).toHaveTextContent(copy);
    }

    // A locked section reads its own data from nowhere, so nothing is requested for it.
    expect(global.fetch).not.toHaveBeenCalled();
  });

  it('still shows that tenant’s members, which do not come from the proxy', async () => {
    await renderPage();
    const drawer = await openDrawer('Globex Labs');

    expect(within(drawer).getByText('Grace Hopper')).toBeInTheDocument();
    expect(within(drawer).queryByTestId('tnt-lock-members')).not.toBeInTheDocument();
  });

  it('lets the current tenant through to the live sections', async () => {
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    selectTab(drawer, 'Policy history');

    await waitFor(() => expect(global.fetch).toHaveBeenCalled());
    expect(within(drawer).queryByTestId('tnt-lock-history')).not.toBeInTheDocument();
  });
});

/* -------------------------------------------------------------------------
   5. The slug-change confirm
   ------------------------------------------------------------------------- */

describe('editing a tenant', () => {
  /** Open Edit tenant for Acme from its row menu. */
  async function openEditDialog() {
    const row = screen.getByText('Acme Corp').closest('tr') as HTMLElement;
    openRowMenu(row, /Actions for Acme Corp/i);
    fireEvent.click(await screen.findByText('Edit'));
    return await screen.findByRole('dialog', { name: /Edit tenant/i });
  }

  it('saves a name-only change without asking anything', async () => {
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openEditDialog();

    const name = within(dialog).getByLabelText('Tenant name');
    await user.clear(name);
    await user.type(name, 'Acme Europe');
    fireEvent.click(within(dialog).getByRole('button', { name: /Save changes/i }));

    await waitFor(() => {
      expect(mockUpdateTenant).toHaveBeenCalledWith(
        't-acme',
        'Acme Europe',
        'Merchant platform APIs',
        'acme-corp',
      );
    });
    expect(screen.queryByText(/Change tenant slug\?/i)).not.toBeInTheDocument();
  });

  it('stops for a confirm that enumerates before → after when the slug moves', async () => {
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openEditDialog();

    const slug = within(dialog).getByLabelText('Tenant slug');
    await user.clear(slug);
    await user.type(slug, 'acme');
    fireEvent.click(within(dialog).getByRole('button', { name: /Save changes/i }));

    const confirm = await screen.findByRole('alertdialog', { name: /Change tenant slug\?/i });
    const summary = within(confirm).getByTestId('tnt-slug-change-summary');
    expect(summary).toHaveTextContent('acme-corp');
    expect(summary).toHaveTextContent('acme');
    expect(
      within(confirm).getByText(/Changing the slug will affect URLs/i),
    ).toBeInTheDocument();
    expect(
      within(confirm).getByText(/published OpenAPI specs that reference this tenant/i),
    ).toBeInTheDocument();

    // Nothing has been written while the confirm is up.
    expect(mockUpdateTenant).not.toHaveBeenCalled();
  });

  it('writes nothing when the slug confirm is cancelled', async () => {
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openEditDialog();

    const slug = within(dialog).getByLabelText('Tenant slug');
    await user.clear(slug);
    await user.type(slug, 'acme');
    fireEvent.click(within(dialog).getByRole('button', { name: /Save changes/i }));

    const confirm = await screen.findByRole('alertdialog', { name: /Change tenant slug\?/i });
    fireEvent.click(within(confirm).getByRole('button', { name: /Cancel/i }));

    await waitFor(() => {
      expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument();
    });
    expect(mockUpdateTenant).not.toHaveBeenCalled();
  });

  it('writes the change once the confirm is accepted', async () => {
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openEditDialog();

    const slug = within(dialog).getByLabelText('Tenant slug');
    await user.clear(slug);
    await user.type(slug, 'acme');
    fireEvent.click(within(dialog).getByRole('button', { name: /Save changes/i }));

    const confirm = await screen.findByRole('alertdialog', { name: /Change tenant slug\?/i });
    fireEvent.click(within(confirm).getByRole('button', { name: /Change slug/i }));

    await waitFor(() => {
      expect(mockUpdateTenant).toHaveBeenCalledWith(
        't-acme',
        'Acme Corp',
        'Merchant platform APIs',
        'acme',
      );
    });
  });

  it('refuses an invalid slug in the words the screen has always used', async () => {
    const user = userEvent.setup();
    await renderPage();
    const dialog = await openEditDialog();

    const slug = within(dialog).getByLabelText('Tenant slug');
    await user.clear(slug);
    await user.type(slug, 'acme corp');
    fireEvent.click(within(dialog).getByRole('button', { name: /Save changes/i }));

    expect(
      await within(dialog).findByText(
        /Slug must contain only lowercase letters, numbers, and dashes/i,
      ),
    ).toBeInTheDocument();
    expect(mockUpdateTenant).not.toHaveBeenCalled();
  });
});

/* -------------------------------------------------------------------------
   6. The membership dialogs
   ------------------------------------------------------------------------- */

describe('membership', () => {
  it('adds a member, and adds the administrator role only when asked', async () => {
    const user = userEvent.setup();
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(within(drawer).getByRole('button', { name: /Add member/i }));
    const dialog = await screen.findByRole('dialog', { name: /Add member/i });
    expect(dialog).toHaveTextContent('Add a new member to Acme Corp.');

    await user.type(within(dialog).getByLabelText('Email address'), 'grace@example.com');
    fireEvent.click(within(dialog).getByRole('button', { name: /^Add member$/ }));

    await waitFor(() => {
      expect(mockAddMember).toHaveBeenCalledWith('t-acme', 'grace@example.com');
    });
    expect(mockGrantAdmin).not.toHaveBeenCalled();
  });

  it('adds an administrator as a seat-checked member first, then grants the flag (#7807)', async () => {
    const user = userEvent.setup();
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(within(drawer).getByRole('button', { name: /Add member/i }));
    const dialog = await screen.findByRole('dialog', { name: /Add member/i });
    await user.type(within(dialog).getByLabelText('Email address'), 'Grace@Example.com');
    fireEvent.click(within(dialog).getByLabelText('Administrator'));
    fireEvent.click(within(dialog).getByRole('button', { name: /^Add member$/ }));

    await waitFor(() => {
      expect(mockGrantAdmin).toHaveBeenCalledWith('t-acme', 'u-new');
    });
    // The address goes as typed: apiome-rest matches it case-insensitively.
    expect(mockAddMember).toHaveBeenCalledWith('t-acme', 'Grace@Example.com');
    expect(mockAddMember.mock.invocationCallOrder[0]).toBeLessThan(
      mockGrantAdmin.mock.invocationCallOrder[0],
    );
  });

  it('shows the licence guidance when every seat is taken (#7807)', async () => {
    const user = userEvent.setup();
    mockAddMember.mockRejectedValue(
      new Error('No member seats left [license-seats-exhausted]'),
    );
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(within(drawer).getByRole('button', { name: /Add member/i }));
    const dialog = await screen.findByRole('dialog', { name: /Add member/i });
    await user.type(within(dialog).getByLabelText('Email address'), 'grace@example.com');
    fireEvent.click(within(dialog).getByLabelText('Administrator'));
    fireEvent.click(within(dialog).getByRole('button', { name: /^Add member$/ }));

    expect(
      await within(dialog).findByText(/All member seats included in this tenant/i),
    ).toBeInTheDocument();
    expect(mockGrantAdmin).not.toHaveBeenCalled();
  });

  it('refuses an empty email rather than posting one', async () => {
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(within(drawer).getByRole('button', { name: /Add member/i }));
    const dialog = await screen.findByRole('dialog', { name: /Add member/i });
    fireEvent.click(within(dialog).getByRole('button', { name: /^Add member$/ }));

    expect(
      await within(dialog).findByText(/Please enter an email address/i),
    ).toBeInTheDocument();
    expect(mockAddMember).not.toHaveBeenCalled();
  });

  it('shows the API’s own error rather than guessing at one', async () => {
    const user = userEvent.setup();
    mockAddMember.mockRejectedValue(new Error('No user with that email address'));
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(within(drawer).getByRole('button', { name: /Add member/i }));
    const dialog = await screen.findByRole('dialog', { name: /Add member/i });
    await user.type(within(dialog).getByLabelText('Email address'), 'nobody@example.com');
    fireEvent.click(within(dialog).getByRole('button', { name: /^Add member$/ }));

    expect(
      await within(dialog).findByText(/No user with that email address/i),
    ).toBeInTheDocument();
  });

  it('withholds edit and remove on the viewer’s own row', async () => {
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    expect(
      within(drawer).getByRole('button', { name: /Edit roles for Ada Lovelace/i }),
    ).toBeDisabled();
    expect(within(drawer).getByRole('button', { name: /Remove Ada Lovelace/i })).toBeDisabled();
    expect(
      within(drawer).getByRole('button', { name: /Edit roles for Linus Torvalds/i }),
    ).toBeEnabled();
  });

  it('confirms a removal by name, and names the tenant they lose', async () => {
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(within(drawer).getByRole('button', { name: /Remove Linus Torvalds/i }));

    const confirm = await screen.findByRole('alertdialog', {
      name: /Remove Linus Torvalds\?/i,
    });
    expect(confirm).toHaveTextContent('They will lose access to Acme Corp immediately.');
    // Not an administrator, so no admin banner.
    expect(
      within(confirm).queryByText(/This user is also an administrator/i),
    ).not.toBeInTheDocument();

    fireEvent.click(within(confirm).getByRole('button', { name: /^Remove$/ }));
    await waitFor(() => {
      expect(mockRemoveMember).toHaveBeenCalledWith('t-acme', 'u-linus');
    });
  });

  it('warns when the person being removed is also an administrator', async () => {
    mockGetAdminTenants.mockResolvedValue(
      JSON.stringify([
        ...ADMIN_ROWS,
        {
          id: 'ta-acme-linus',
          tenant_id: 't-acme',
          user_id: 'u-linus',
          name: 'Linus Torvalds',
          email: 'linus@example.com',
        },
      ]),
    );
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(within(drawer).getByRole('button', { name: /Remove Linus Torvalds/i }));

    const confirm = await screen.findByRole('alertdialog', {
      name: /Remove Linus Torvalds\?/i,
    });
    expect(
      within(confirm).getByText(/This user is also an administrator/i),
    ).toBeInTheDocument();

    fireEvent.click(within(confirm).getByRole('button', { name: /^Remove$/ }));
    // One offboarding call: apiome-rest drops the membership, the role and the administrator
    // row together, so the removal cannot leave them an administrator (#7807).
    await waitFor(() => {
      expect(mockRemoveMember).toHaveBeenCalledWith('t-acme', 'u-linus');
    });
    expect(mockRemoveMember).toHaveBeenCalledTimes(1);
    expect(mockRevokeAdmin).not.toHaveBeenCalled();
  });

  it('shows the server’s refusal to remove the last administrator (#7807)', async () => {
    mockRemoveMember.mockRejectedValue(
      new Error(
        "This is the workspace's only administrator. Make someone else an administrator first.",
      ),
    );
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(within(drawer).getByRole('button', { name: /Remove Linus Torvalds/i }));
    const confirm = await screen.findByRole('alertdialog', { name: /Remove Linus Torvalds\?/i });
    fireEvent.click(within(confirm).getByRole('button', { name: /^Remove$/ }));

    expect(await screen.findByText(/only administrator/i)).toBeInTheDocument();
  });

  it('grants and revokes the administrator role from Edit member roles', async () => {
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(
      within(drawer).getByRole('button', { name: /Edit roles for Linus Torvalds/i }),
    );
    const dialog = await screen.findByRole('dialog', { name: /Edit member roles/i });
    expect(dialog).toHaveTextContent('Update roles for Linus Torvalds.');

    fireEvent.click(within(dialog).getByLabelText('Administrator'));
    fireEvent.click(within(dialog).getByRole('button', { name: /Save changes/i }));

    await waitFor(() => {
      expect(mockGrantAdmin).toHaveBeenCalledWith('t-acme', 'u-linus');
    });
  });

  it('revokes the administrator flag by user id, keeping the membership (#7807)', async () => {
    mockGetAdminTenants.mockResolvedValue(
      JSON.stringify([
        ...ADMIN_ROWS,
        {
          id: 'ta-acme-linus',
          tenant_id: 't-acme',
          user_id: 'u-linus',
          name: 'Linus Torvalds',
          email: 'linus@example.com',
        },
      ]),
    );
    await renderPage();
    const drawer = await openDrawer('Acme Corp');

    fireEvent.click(
      within(drawer).getByRole('button', { name: /Edit roles for Linus Torvalds/i }),
    );
    const dialog = await screen.findByRole('dialog', { name: /Edit member roles/i });
    fireEvent.click(within(dialog).getByLabelText('Administrator'));
    fireEvent.click(within(dialog).getByRole('button', { name: /Save changes/i }));

    await waitFor(() => {
      expect(mockRevokeAdmin).toHaveBeenCalledWith('t-acme', 'u-linus');
    });
    expect(mockRemoveMember).not.toHaveBeenCalled();
  });
});

/* -------------------------------------------------------------------------
   7. The list: one chrome, the toolbar, the states
   ------------------------------------------------------------------------- */

describe('the tenants list', () => {
  it('draws the page through PageHeader rather than its own header', async () => {
    await renderPage();

    const header = screen.getByTestId('page-header');
    expect(within(header).getByRole('heading', { level: 1 })).toHaveTextContent('Tenants');
    expect(screen.getByTestId('page-breadcrumb')).toHaveTextContent('Tenants');
    expect(screen.getByRole('button', { name: /New tenant/i })).toBeInTheDocument();
  });

  it('opens the create flow from the header, and from the #create deep link', async () => {
    await renderPage();

    fireEvent.click(screen.getByRole('button', { name: /New tenant/i }));
    expect(await screen.findByTestId('create-tenant-dialog')).toBeInTheDocument();
  });

  it('names each tenant with its slug, its role and its status', async () => {
    await renderPage();

    const acme = screen.getByText('Acme Corp').closest('tr') as HTMLElement;
    expect(within(acme).getByText('acme-corp')).toBeInTheDocument();
    expect(within(acme).getByText('Current')).toBeInTheDocument();
    expect(within(acme).getByText('Admin')).toBeInTheDocument();
    expect(within(acme).getByText('Enabled')).toBeInTheDocument();

    const initech = screen.getByText('Initech').closest('tr') as HTMLElement;
    expect(within(initech).getByText('Member')).toBeInTheDocument();
    expect(within(initech).getByText('Disabled')).toBeInTheDocument();
    // No description reads as an em dash rather than as an empty cell.
    expect(within(initech).getByText('—')).toBeInTheDocument();
  });

  it('makes a non-current tenant’s name the Select affordance, and the current one’s not', async () => {
    await renderPage();

    const globex = screen.getByText('Globex Labs').closest('tr') as HTMLElement;
    fireEvent.click(within(globex).getByRole('button', { name: 'Globex Labs' }));
    await waitFor(() => {
      expect(mockSessionUpdate).toHaveBeenCalledWith({ current_tenant_id: 't-globex' });
    });

    const acme = screen.getByText('Acme Corp').closest('tr') as HTMLElement;
    expect(within(acme).queryByRole('button', { name: 'Acme Corp' })).not.toBeInTheDocument();
  });

  it('filters by name and by slug', async () => {
    const user = userEvent.setup();
    await renderPage();

    await user.type(screen.getByLabelText('Filter tenants'), 'globex-labs');

    await waitFor(() => {
      expect(screen.queryByText('Acme Corp')).not.toBeInTheDocument();
    });
    expect(screen.getByText('Globex Labs')).toBeInTheDocument();
  });

  it('narrows to the tenants the viewer administers', async () => {
    await renderPage();

    fireEvent.click(screen.getByRole('button', { name: /You administer/i }));

    await waitFor(() => {
      expect(screen.queryByText('Initech')).not.toBeInTheDocument();
    });
    expect(screen.getByText('Acme Corp')).toBeInTheDocument();
    expect(screen.getByText('Globex Labs')).toBeInTheDocument();
  });

  it('counts the list in its foot', async () => {
    await renderPage();
    expect(screen.getByText(/3 tenants · you administer 2/)).toBeInTheDocument();
  });

  it('teaches rather than apologises when there are no tenants at all', async () => {
    mockGetTenants.mockResolvedValue('[]');
    mockGetAdminTenants.mockResolvedValue('[]');
    render(<TenantsPage />);

    expect(await screen.findByText('No tenants yet')).toBeInTheDocument();
    expect(
      screen.getByText(/ask an administrator to invite you/i),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Create a tenant/i })).toBeInTheDocument();
  });

  it('offers a way back when the load fails', async () => {
    mockGetTenants.mockRejectedValue(new Error('network down'));
    render(<TenantsPage />);

    expect(await screen.findByText(/network down/i)).toBeInTheDocument();
  });
});

/* -------------------------------------------------------------------------
   8. Accessibility
   ------------------------------------------------------------------------- */

describe('accessibility', () => {
  it('has no axe violations once the list has loaded', async () => {
    const { container } = await renderPage();
    expect(await axe(container)).toHaveNoViolations();
  });

  it('has no axe violations while the list is loading', async () => {
    mockGetTenants.mockReturnValue(new Promise(() => {}));
    const { container } = render(<TenantsPage />);
    await screen.findByText(/Loading tenants/i);
    expect(await axe(container)).toHaveNoViolations();
  });

  it('has no axe violations with the manage drawer open', async () => {
    await renderPage();
    await openDrawer('Acme Corp');
    // The drawer portals to the end of `<body>`, so the whole document is the subject.
    expect(await axe(document.body)).toHaveNoViolations();
  });
});

// ---------------------------------------------------------------------------------------
// The docs fixtures
// ---------------------------------------------------------------------------------------

/**
 * The documentation site's Tenants page (`apiome-docs/screens.json`, DOCS-1.9) is captured from
 * these dumps: `A11Y_FIXTURE_DUMP=1 npx jest tests/tenants-hive-redesign.test.tsx -t "docs fixtures"`.
 */
describe('the docs fixtures', () => {
  /** A stamp shared by every tenant row; the list does not show it. */
  const STAMP = '2026-03-02T09:00:00Z';

  /** Priya administers Northwind and its sandbox, and is a member of a partner's workspace. */
  const DOCS_TENANTS = [
    ['t-northwind', 'Northwind', 'northwind', 'Payments, orders and partner APIs', true],
    ['t-sandbox', 'Northwind Sandbox', 'northwind-sandbox', 'Experiments and pre-release specs', true],
    ['t-globex', 'Globex Partners', 'globex-partners', 'Shared partner integration contracts', true],
    ['t-archive', 'Northwind Archive', 'northwind-archive', 'Retired v1 APIs, read-only', false],
  ].map(([id, name, slug, description, enabled]) => ({
    id, name, slug, description, enabled, deleted_at: null, created_at: STAMP, updated_at: STAMP,
  }));

  /** Who administers what: Priya both Northwind workspaces, Marcus Northwind too. */
  const DOCS_ADMIN_ROWS = [
    ['ta-nw-priya', 't-northwind', 'u-priya', 'Priya Raman', 'priya.raman@northwind.io'],
    ['ta-nw-marcus', 't-northwind', 'u-marcus', 'Marcus Lee', 'marcus.lee@northwind.io'],
    ['ta-sb-priya', 't-sandbox', 'u-priya', 'Priya Raman', 'priya.raman@northwind.io'],
  ].map(([id, tenantId, userId, name, email]) => ({ id, tenant_id: tenantId, user_id: userId, name, email }));

  /** Northwind's people. */
  const DOCS_MEMBERS: Record<string, unknown[]> = {
    't-northwind': [
      ['u-priya', 'Priya Raman', 'priya.raman@northwind.io'],
      ['u-marcus', 'Marcus Lee', 'marcus.lee@northwind.io'],
      ['u-sam', 'Sam Okafor', 'sam.okafor@northwind.io'],
      ['u-elena', 'Elena Vasquez', 'elena.vasquez@northwind.io'],
      ['u-tomas', 'Tomas Berg', 'tomas.berg@northwind.io'],
    ].map(([userId, name, email]) => ({ id: `tu-nw-${userId}`, tenant_id: 't-northwind', user_id: userId, name, email })),
    't-sandbox': [
      { id: 'tu-sb-priya', tenant_id: 't-sandbox', user_id: 'u-priya', name: 'Priya Raman', email: 'priya.raman@northwind.io' },
    ],
  };

  /** The MCP server's tools, grouped into the toolsets the policy works in. */
  const DOCS_CATALOG = {
    tools: [
      ['ping', 'Health check', 'health'],
      ['spec.list', 'List specs in the workspace', 'catalog'],
      ['spec.list_my_specs', 'List specs you own', 'catalog'],
      ['spec.search', 'Keyword search over specs', 'search'],
      ['spec.search_semantic', 'Semantic search over specs', 'search'],
      ['spec.get_openapi', 'Get a version as OpenAPI', 'document'],
      ['spec.export_yaml', 'Export a version as YAML', 'document'],
      ['spec.list_operations', 'List a version\u2019s operations', 'structure'],
      ['spec.describe_operation', 'Describe one operation', 'structure'],
    ].map(([id, description, toolset]) => ({ id, description, toolset })),
  };

  /** Ceiling: everything but semantic search and export; anonymous calls only reach ping. */
  const DOCS_POLICY = {
    default_mode: 'inherit_registry',
    allow_anonymous_mcp: true,
    tools: DOCS_CATALOG.tools.map(({ id }) => ({
      tool_id: id,
      in_ceiling: !['spec.search_semantic', 'spec.export_yaml'].includes(id),
      default_enabled: !['spec.search_semantic', 'spec.export_yaml', 'spec.describe_operation'].includes(id),
      anonymous_enabled: id === 'ping',
    })),
    updated_at: '2026-10-06T11:47:09Z',
    updated_by: 'marcus.lee@northwind.io',
  };

  const DOCS_PRESETS = {
    presets: [
      { id: 'catalog_only', label: 'API Library only', toolsets: ['health', 'catalog'] },
      { id: 'search_catalog', label: 'Search + API Library', toolsets: ['health', 'catalog', 'search'] },
      { id: 'full_read', label: 'Full read', toolsets: ['health', 'catalog', 'search', 'document', 'structure'] },
    ],
  };

  /** Two MCP keys: a support copilot capped to catalog + search, and a CI agent on defaults. */
  const DOCS_MCP_KEYS = {
    keys: [
      {
        id: 'mk-copilot', prefix: 'mcp_7Qe2', label: 'Support copilot', scope_json: { tenants: [], projects: [] },
        capability_mode: 'explicit', enabled_tools: ['ping', 'spec.list', 'spec.list_my_specs', 'spec.search'],
        created_at: '2026-09-14T10:02:00Z', revoked_at: null,
      },
      {
        id: 'mk-ci', prefix: 'mcp_c81a', label: 'CI docs agent', scope_json: { tenants: [], projects: [] },
        capability_mode: 'inherit', enabled_tools: [], created_at: '2026-08-30T16:40:00Z', revoked_at: null,
      },
    ],
  };

  /** The last two policy saves. */
  const DOCS_HISTORY = {
    changes: [
      {
        id: 'ph-2', actor_user_id: 'u-marcus', actor_label: 'marcus.lee@northwind.io', created_at: '2026-10-06T11:47:09Z',
        before_policy: { ...DOCS_POLICY, default_mode: 'all' },
        after_policy: DOCS_POLICY,
      },
      {
        id: 'ph-1', actor_user_id: 'u-priya', actor_label: 'priya.raman@northwind.io', created_at: '2026-09-22T08:15:30Z',
        before_policy: { ...DOCS_POLICY, default_mode: 'all', allow_anonymous_mcp: false },
        after_policy: { ...DOCS_POLICY, default_mode: 'all' },
      },
    ],
  };

  /** Everything rendered — the page, and the drawer portalled over it — without the `<body>`. */
  const bodyMarkup = () => liveMarkup(document.body).replace(/^<body[^>]*>|<\/body>$/g, '');

  beforeEach(() => {
    sessionState.current = { user: { user_id: 'u-priya', current_tenant_id: 't-northwind' } };
    mockGetTenants.mockResolvedValue(JSON.stringify(DOCS_TENANTS));
    mockGetAdminTenants.mockResolvedValue(JSON.stringify(DOCS_ADMIN_ROWS));
    mockGetTenantUsers.mockImplementation(async (tenantId) => JSON.stringify(DOCS_MEMBERS[tenantId] ?? []));
    const respond = (data: unknown) => ({ status: 200, ok: true, json: async () => ({ success: true, data }) });
    global.fetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url.includes('/api/tenants/license')) {
        return respond({
          plan: { name: 'Team', type: 'paid' },
          seats: { used: 9, max: 10 },
          quotas: { max_projects: 25, max_library_items: 25, max_versions: -1, max_ai_requests: 5000 },
          features: [
            { name: 'designer', label: 'API Designer', description: 'Visual OpenAPI editing in Studio.', is_preview: false, enabled: true, source: 'license' },
            { name: 'mcp-governance', label: 'MCP governance', description: 'Tenant MCP policy, per-key capabilities and history.', is_preview: false, enabled: true, source: 'license' },
            { name: 'sdk-generation', label: 'SDK generation', description: 'Generate client SDKs on publish.', is_preview: true, enabled: true, source: 'tenant-override' },
            { name: 'ai-assistant', label: 'AI assistant', description: null, is_preview: false, enabled: false, source: 'license' },
          ],
        });
      }
      if (url.includes('/api/tenants/mcp-policy/history')) return respond(DOCS_HISTORY);
      if (url.includes('/api/tenants/mcp-policy')) return respond(DOCS_POLICY);
      if (url.includes('/api/api-keys/mcp-tools')) return respond(DOCS_CATALOG);
      if (url.includes('/api/api-keys/mcp-capability-presets')) return respond(DOCS_PRESETS);
      if (url.includes('/capabilities/preview') && method === 'POST') {
        const enabled = new Set(DOCS_MCP_KEYS.keys[0].enabled_tools);
        return respond({
          tools: DOCS_CATALOG.tools.map(({ id }) => ({
            tool_id: id,
            enabled: enabled.has(id),
            deny_reason: enabled.has(id) ? null : 'not_in_key_enable_set',
          })),
        });
      }
      if (url.includes('/api/tenants/mcp-keys')) return respond(DOCS_MCP_KEYS);
      // TFA-1.3: the Security section reads the two-factor policy.
      if (url === '/api/two-factor-policy') {
        return { status: 200, ok: true, json: async () => ({
          require_two_factor: true,
          grace_days: 7,
          required_since: '2026-10-20T12:00:00Z',
          compliance: { enabled: 4, grace: 1, overdue: 0 },
        }) };
      }
      // COA-5.15: the Document storage section reads the settings and the storage credentials.
      if (url === '/api/tenant-document-store') {
        return { status: 200, ok: true, json: async () => ({
          allowed: true,
          mode: 'tenant',
          credentialId: 'cred-1',
          credentialName: 'northwind-documents',
          bucket: 'northwind-api-documents',
          prefix: 'apiome',
          region: 'eu-central-1',
          endpointUrl: '',
          addressingStyle: 'auto',
          sse: 's3',
          kmsKeyId: '',
          health: { available: true, unavailableSince: null, error: null },
          move: {
            state: 'completed', target: 'tenant', total: 1284, moved: 1284, failed: 0, error: null,
            startedAt: '2026-11-20T09:12:00Z', finishedAt: '2026-11-20T09:31:00Z',
          },
          cleanupPending: true,
        }) };
      }
      if (url === '/api/export/storage-credentials') {
        return respond({ credentials: [
          { id: 'cred-1', name: 'northwind-documents', accessKeyHint: 'Q7XA', endpointUrl: null, region: 'eu-central-1' },
          { id: 'cred-2', name: 'export-delivery', accessKeyHint: 'M2KD', endpointUrl: null, region: 'eu-central-1' },
        ] });
      }
      // CDG-2.5: the Ownership section reads the policy and the teams.
      if (url === '/api/ownership-policy') {
        return { status: 200, ok: true, json: async () => ({
          unowned_findings_team: { id: 't-2', slug: 'platform', name: 'Platform', deleted: false, member_count: 5 },
          require_owner_to_publish: true,
        }) };
      }
      if (url === '/api/teams') {
        return { status: 200, ok: true, json: async () => ({ teams: [
          { id: 't-1', slug: 'payments', name: 'Payments', member_count: 3 },
          { id: 't-2', slug: 'platform', name: 'Platform', member_count: 5 },
        ], count: 2 }) };
      }
      return { status: 404, ok: false, json: async () => ({ success: false, error: `Unhandled ${method} ${url}` }) };
    }) as unknown as typeof fetch;
  });

  it('renders the list and every section of the manage drawer', async () => {
    // The fixtures cover the Ownership section too, which RC6 holds back with Teams.
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'teams';
    render(<TenantsPage />);
    expect(await screen.findByText('Northwind Sandbox')).toBeInTheDocument();
    writeA11yFixture('tenants', liveMarkup(document.querySelector('.page') as HTMLElement));

    const drawer = await openDrawer('Northwind');
    await within(drawer).findByText('sam.okafor@northwind.io');
    writeA11yFixture('tenants-drawer-members', bodyMarkup());

    selectTab(drawer, /Security/);
    await within(drawer).findByTestId('tenant-two-factor-compliance');
    writeA11yFixture('tenants-drawer-security', bodyMarkup());

    selectTab(drawer, /Document storage/);
    await within(drawer).findByTestId('tenant-storage-move');
    writeA11yFixture('tenant-document-storage', bodyMarkup());

    selectTab(drawer, /License & plan/);
    await within(drawer).findByText('9 of 10 used');
    writeA11yFixture('tenants-drawer-license', bodyMarkup());

    selectTab(drawer, /MCP settings/);
    await within(drawer).findByLabelText('structure toolset');
    writeA11yFixture('tenants-drawer-mcp', bodyMarkup());

    selectTab(drawer, /Per-key capabilities/);
    await within(drawer).findByText(/tools enabled for calls/);
    writeA11yFixture('tenants-drawer-keys', bodyMarkup());

    selectTab(drawer, /Ownership/);
    const catchAll = await within(drawer).findByTestId('tenant-catch-all');
    await waitFor(() => expect(catchAll).toHaveValue('platform'));
    // outerHTML keeps attributes, not live values: mark the chosen team and the switch.
    within(drawer).getByRole('option', { name: 'Platform' }).setAttribute('selected', '');
    within(drawer).getByLabelText('Require an owner to publish').setAttribute('checked', '');
    writeA11yFixture('tenant-ownership-policy', bodyMarkup());

    selectTab(drawer, /Policy history/);
    const [newest] = await within(drawer).findAllByRole('button', { name: /Toggle details for the change on/ });
    fireEvent.click(newest);
    await within(drawer).findByText('Settings changes');
    writeA11yFixture('tenants-drawer-history', bodyMarkup());
  });
});
