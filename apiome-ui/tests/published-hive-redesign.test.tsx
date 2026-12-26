/**
 * The Published versions redesign, rendered (HIVE-8.1, #5327).
 *
 * `published-model.test.ts` holds the decisions and `published-css.test.ts` pins the
 * declarations; this holds the screen that makes them, mounted against a mocked
 * `getPublishedVersionsForTenant` returning the mockup's four rows. What it pins is the
 * ticket's four acceptance criteria and the mockup's **Notes → Keeps (1:1)** list:
 *
 *   1. **The visibility toggle disables while the change is in flight and reflects failure** —
 *      the button is `disabled` and `aria-busy` between the confirm and the round-trip's
 *      answer, and a rejected write leaves the row where it was and raises the danger banner
 *      carrying the server's own words.
 *   2. **Private-version viewing still requires and offers a key** — the View fly-out is inert
 *      with the one reason while the workspace holds no live key; the row's key button always
 *      opens the dialog; and a submitted key is exchanged for a short-lived preview token, so the
 *      opened URL never holds the key (RCU-61, #7865).
 *   3. **Access URLs are copyable and correct per tenant slug** — the cell prints the schema
 *      path and copies the absolute URL, and enters its copied state.
 *   4. **Deprecated published versions carry their badge**, which links to the sunset timeline.
 *
 * Plus the five things the screen this replaces got wrong and this ticket fixes: a failed read
 * that looked like an empty workspace, an invisible copied state, a mouse-only fly-out, a
 * failure answered with a second modal, and a search box that vanished with the rows.
 */

import * as fs from 'fs';
import * as path from 'path';
import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import '@testing-library/jest-dom';
import { jest } from '@jest/globals';

const mockConfirm = jest.fn<Promise<boolean>, [unknown]>(() => Promise.resolve(true));
const mockAlert = jest.fn<Promise<void>, [unknown]>(() => Promise.resolve());

/** The signed-in user the screen reads. Mutable so one test can sign in with no workspace. */
let sessionUser: Record<string, unknown> = {
  user_id: 'u-ada',
  current_tenant_id: 't-acme',
  email: 'ada@acme.io',
};

jest.mock('@lib/auth/session-client', () => ({
  useAuthSession: () => ({ data: { user: sessionUser }, status: 'authenticated', update: jest.fn() }),
  AuthSessionProvider: ({ children }: { children: React.ReactNode }) => children,
}));

jest.mock('next/navigation', () => ({
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => '/ade/dashboard/published',
}));

jest.mock('@/app/components/providers/DialogProvider', () => ({
  useDialog: () => ({
    confirm: (options: unknown) => mockConfirm(options),
    alert: (options: unknown) => mockAlert(options),
    prompt: jest.fn(),
  }),
}));

const mockToastSuccess = jest.fn();
const mockToastError = jest.fn();

jest.mock('sonner', () => ({
  toast: {
    success: (...args: unknown[]) => mockToastSuccess(...(args as [])),
    error: (...args: unknown[]) => mockToastError(...(args as [])),
    message: jest.fn(),
  },
}));

const mockReadVersions = jest.fn<Promise<string>, [string]>();
const mockReadApiKeys = jest.fn<Promise<string>, [string]>();
const mockUpdateVisibility = jest.fn<Promise<string>, [string, string]>();

jest.mock('@lib/db/helper-actions', () => ({
  getPublishedVersionsForTenant: (...args: unknown[]) => mockReadVersions(...(args as [string])),
  getApiKeysForTenant: (...args: unknown[]) => mockReadApiKeys(...(args as [string])),
  updateVersionVisibility: (...args: unknown[]) =>
    mockUpdateVisibility(...(args as [string, string])),
}));

/** A whole editor of its own, not under test here. */
jest.mock('@/app/components/ade/dashboard/MockScenarioEditor', () => ({
  MockScenarioEditor: ({ open }: { open: boolean }) =>
    open ? <div data-testid="scenario-editor">scenarios</div> : null,
}));

jest.mock('@/app/hooks/useMockUsage', () => ({
  useMockUsage: () => ({ seriesByVersion: new Map([['payments-api::2.3.1', [1, 2, 3]]]) }),
}));

jest.mock('@/app/utils/mock-usage-series', () => ({
  mockUsageSeriesKey: (slug: string, label: string) => `${slug}::${label}`,
  MOCK_USAGE_WINDOW_DAYS: 30,
}));

import PublishedVersions from '../src/app/ade/dashboard/published/PublishedVersions';
import { TooltipProvider } from '../src/app/components/ui/Tooltip';
import { statusTone, STATUS_TONE_SOFT_CLASS } from '../src/app/components/ui/statusVocabulary';
import { PRIVATE_NEEDS_KEY_TITLE } from '../src/app/components/ade/published/publishedModel';
import { previewApiKeyStorageKey } from '../src/app/utils/preview-api-key-storage';

// ---------------------------------------------------------------------------------------
// Fixtures — the four rows the mockup draws
// ---------------------------------------------------------------------------------------

const REST = 'https://api.example.com/v1';
const MOCK_HOST = 'https://mock.apiome.dev';
const TENANT_ID = 't-acme';

const PAYMENTS_231 = {
  id: '0f1a2b30-0000-4000-8000-000000000001',
  version_id: '2.3.1',
  description: 'Card, refund and payout endpoints.',
  visibility: 'public' as const,
  published_at: '2026-08-03T16:05:00.000Z',
  created_at: '2026-08-02T16:40:00.000Z',
  project_id: 'prj-payments',
  project_name: 'Payments API',
  project_slug: 'payments-api',
  tenant_id: TENANT_ID,
  tenant_name: 'Acme Corp',
  tenant_slug: 'acme',
  creator_name: 'Grace Hopper',
  creator_email: 'grace@acme.io',
  mock_enabled: true,
  metadata: {},
};

const PAYMENTS_220 = {
  ...PAYMENTS_231,
  id: '0f1a2b30-0000-4000-8000-000000000002',
  version_id: '2.2.0',
  description: 'Card tokenisation + 3DS challenge flow.',
  visibility: 'private' as const,
  published_at: '2026-06-11T14:30:00.000Z',
  creator_name: 'Ada Lovelace',
  creator_email: 'ada@acme.io',
  mock_enabled: false,
};

const ORDERS_192 = {
  ...PAYMENTS_231,
  id: '0f1a2b30-0000-4000-8000-000000000003',
  version_id: '1.9.2',
  description: 'Order lifecycle: cart to checkout to fulfilment.',
  project_id: 'prj-orders',
  project_name: 'Orders Service',
  project_slug: 'orders-service',
  published_at: '2026-08-12T22:40:00.000Z',
  mock_enabled: false,
};

const ORDERS_140 = {
  ...ORDERS_192,
  id: '0f1a2b30-0000-4000-8000-000000000004',
  version_id: '1.4.0',
  description: 'Legacy order flow — sunsets 27 Aug 2026.',
  visibility: 'private' as const,
  published_at: '2026-01-20T16:15:00.000Z',
  creator_name: 'Linus Torvalds',
  creator_email: 'linus@acme.io',
  metadata: { deprecated: true, sunsetAt: '2026-08-27T00:00:00Z' },
};

const ROWS = [ORDERS_192, PAYMENTS_231, PAYMENTS_220, ORDERS_140];

/** A published GraphQL schema with its mock on (#5729, XPC-1.1). */
const PEOPLE_GRAPH_100 = {
  ...PAYMENTS_231,
  id: '0f1a2b30-0000-4000-8000-000000000005',
  version_id: '1.0.0',
  description: 'People directory: users, teams and search.',
  project_id: 'prj-people',
  project_name: 'People Graph',
  project_slug: 'people-graph',
  published_at: '2026-08-14T09:00:00.000Z',
  mock_enabled: true,
  source_format: 'graphql',
};

/** A published AsyncAPI version with its mock on and no broker bound (#5735, XPC-2.1). */
const SIGNUPS_EVENTS_100 = {
  ...PAYMENTS_231,
  id: '0f1a2b30-0000-4000-8000-000000000006',
  version_id: '1.0.0',
  description: 'User lifecycle events: user/signedup, user/deleted.',
  project_id: 'prj-user-events',
  project_name: 'User Events',
  project_slug: 'user-events',
  published_at: '2026-11-10T09:00:00.000Z',
  mock_enabled: true,
  source_format: 'asyncapi-3',
  mock_broker_bound: false,
};

/** The same events API bound to a Kafka broker. */
const SIGNUPS_EVENTS_110 = {
  ...SIGNUPS_EVENTS_100,
  id: '0f1a2b30-0000-4000-8000-000000000007',
  version_id: '1.1.0',
  published_at: '2026-11-12T09:00:00.000Z',
  mock_broker_bound: true,
};

/** One live key, so the View fly-out is open by default. */
const LIVE_KEY = [{ id: 'key-1', enabled: true, expires_at: null }];

// ---------------------------------------------------------------------------------------
// Harness
// ---------------------------------------------------------------------------------------

let openedUrls: string[] = [];
/** The features string of each `window.open`, in the order of {@link openedUrls}. */
let openedFeatures: (string | undefined)[] = [];
/** The bodies sent to the preview-token route. */
let tokenRequests: unknown[] = [];
/** What the preview-token route answers. */
let tokenReply: { status: number; body: unknown };
const originalFetch = global.fetch;

/** Answer the preview-token route with {@link tokenReply}; every other read is an empty refusal. */
function installPreviewTokenRoute(): void {
  tokenRequests = [];
  tokenReply = { status: 200, body: { success: true, token: 'tok.1', expiresAt: 1 } };
  global.fetch = jest.fn(async (input: unknown, init?: RequestInit) => {
    const isToken = String(input) === '/api/published/preview-token';
    if (isToken) tokenRequests.push(JSON.parse(String(init?.body)));
    const reply = isToken ? tokenReply : { status: 404, body: { success: false } };
    return {
      ok: reply.status < 400,
      status: reply.status,
      json: async () => reply.body,
    } as Response;
  }) as unknown as typeof fetch;
}

/** The storage key of the signed-in reader's remembered key. */
const STORED_KEY = previewApiKeyStorageKey('u-ada', 't-acme');

/** Open the key dialog of the private Payments 2.2.0 row and type a key. */
async function typeKey(key: string): Promise<HTMLElement> {
  await act(async () => {
    fireEvent.click(screen.getByTestId(`published-row-key-${PAYMENTS_220.id}`));
  });
  const input = await screen.findByTestId('published-api-key-input');
  fireEvent.change(input, { target: { value: key } });
  return input;
}

/** Click *Open with key* and let the exchange settle. */
async function submitKey(): Promise<void> {
  await act(async () => {
    fireEvent.click(screen.getByTestId('published-api-key-open'));
  });
}

/**
 * Put a spy on the clipboard.
 *
 * `userEvent.setup()` installs a clipboard stub of its own, so any test that drives Radix
 * through `userEvent` has to re-install this afterwards to be able to read the write.
 */
function installClipboard(): void {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText: jest.fn(async () => undefined) },
  });
}

/**
 * Mount the screen with the reads it makes already answered.
 *
 * @param options Which rows and which keys the workspace holds.
 * @returns Nothing; the screen is on the document once its first read has landed.
 */
async function renderPublished(
  options: {
    rows?: unknown[];
    keys?: unknown[];
    readPayload?: unknown;
  } = {}
): Promise<void> {
  const { rows = ROWS, keys = LIVE_KEY, readPayload } = options;
  mockReadVersions.mockResolvedValue(
    JSON.stringify(readPayload ?? { success: true, versions: rows })
  );
  mockReadApiKeys.mockResolvedValue(JSON.stringify(keys));

  render(
    <TooltipProvider>
      <PublishedVersions restApiBaseUrl={REST} mockApiBaseUrl={MOCK_HOST} />
    </TooltipProvider>
  );

  await waitFor(() => expect(mockReadVersions).toHaveBeenCalled());
  await act(async () => {
    await Promise.resolve();
  });
  // One microtask is not always enough for the read to land; wait until the table has
  // stopped loading rather than racing it.
  await waitFor(() => expect(document.querySelector('[aria-busy="true"]')).toBeNull());
}

/** One row's `<tr>`, found by the row id the table stamps on it. */
function row(id: string): HTMLElement {
  const node = document.querySelector(`tr[data-row-id="${id}"]`);
  if (!node) throw new Error(`no row for ${id}`);
  return node as HTMLElement;
}

/**
 * Open one row's kebab and return its menu.
 *
 * Radix opens a `DropdownMenu` on `pointerdown`, which `fireEvent.click` alone never sends;
 * `userEvent` dispatches the whole pointer sequence, which is also what makes the arrow keys
 * work afterwards.
 *
 * @param id The row's id.
 * @returns The open menu.
 */
async function openRowMenu(id: string): Promise<HTMLElement> {
  const user = userEvent.setup();
  await user.click(screen.getByTestId(`published-row-menu-${id}`));
  return await screen.findByTestId(`published-row-menu-content-${id}`);
}

beforeEach(() => {
  jest.clearAllMocks();
  sessionUser = { user_id: 'u-ada', current_tenant_id: 't-acme', email: 'ada@acme.io' };
  mockConfirm.mockResolvedValue(true);
  mockUpdateVisibility.mockResolvedValue(JSON.stringify({ success: true }));
  openedUrls = [];
  openedFeatures = [];
  window.localStorage.clear();
  window.sessionStorage.clear();
  installPreviewTokenRoute();
  Object.defineProperty(window, 'open', {
    configurable: true,
    writable: true,
    value: (url?: string | URL, _target?: string, features?: string) => {
      openedUrls.push(String(url));
      openedFeatures.push(features);
      return null;
    },
  });
  installClipboard();
});

afterEach(() => {
  global.fetch = originalFetch;
});

// ---------------------------------------------------------------------------------------
// The page frame
// ---------------------------------------------------------------------------------------

describe('the page frame', () => {
  it('draws the Hive page header with the Ship trail and one action', async () => {
    await renderPublished();

    expect(screen.getByRole('heading', { level: 1, name: 'Published versions' })).toBeInTheDocument();
    const crumbs = screen.getByTestId('page-breadcrumb');
    expect(within(crumbs).getByText('Ship')).toBeInTheDocument();
    expect(within(crumbs).getByText('Published')).toBeInTheDocument();

    const apiKeys = screen.getByTestId('published-api-keys');
    expect(apiKeys).toHaveAttribute('href', '/ade/dashboard/api-keys');
  });

  it('describes what the workspace has published', async () => {
    await renderPublished();
    expect(
      screen.getByText('4 published versions · 2 public · 1 with a hosted mock')
    ).toBeInTheDocument();
  });

  // The Owner column (CDG-2.4) came with Teams in RC8.
  it('draws the six columns the mockup names, with Owner after the project', async () => {
    await renderPublished();
    const headers = screen.getAllByRole('columnheader').map((cell) => cell.textContent?.trim());
    expect(headers).toEqual([
      'Project / Version',
      'Owner',
      'Visibility',
      'Access URL',
      'Mock',
      'Published',
      'Actions',
    ]);
  });

  it('offers no sorting — the mockup says this screen has none', async () => {
    await renderPublished();
    for (const header of screen.getAllByRole('columnheader')) {
      expect(header).not.toHaveAttribute('aria-sort');
    }
  });
});

// ---------------------------------------------------------------------------------------
// The rows
// ---------------------------------------------------------------------------------------

describe('the rows', () => {
  it('draws every published version with its project, label and note', async () => {
    await renderPublished();

    const payments = row(PAYMENTS_231.id);
    expect(within(payments).getByText('Payments API')).toBeInTheDocument();
    expect(within(payments).getByText('v2.3.1')).toBeInTheDocument();
    expect(within(payments).getByText('Card, refund and payout endpoints.')).toBeInTheDocument();
  });

  it('marks every published revision Locked, in the shared vocabulary', async () => {
    await renderPublished();
    const chips = screen.getAllByText('Locked');
    expect(chips).toHaveLength(ROWS.length);
    expect(chips[0].closest('[data-status]')).toHaveAttribute('data-status', 'locked');
    expect(chips[0].closest('[data-status]')).toHaveClass(
      STATUS_TONE_SOFT_CLASS[statusTone('locked')].split(' ')[0]
    );
  });

  it('carries the Deprecated badge on a sunsetting row, and only there', async () => {
    await renderPublished();

    const pills = screen.getAllByText('Deprecated');
    expect(pills).toHaveLength(1);
    expect(within(row(ORDERS_140.id)).getByText('Deprecated')).toBeInTheDocument();
  });

  it('links the Deprecated badge to the sunset timeline and names the sunset', async () => {
    await renderPublished();

    const link = screen.getByTestId(`published-lifecycle-${ORDERS_140.id}`);
    expect(link).toHaveAttribute('href', '/ade/dashboard/versions/sunset-timeline');
    expect(link).toHaveAttribute('title', expect.stringContaining('27 Aug 2026 00:00 UTC'));
  });

  it('prints the published stamp and its author', async () => {
    await renderPublished();
    expect(within(row(PAYMENTS_231.id)).getByText('by Grace Hopper')).toBeInTheDocument();
    expect(within(row(ORDERS_140.id)).getByText('by Linus Torvalds')).toBeInTheDocument();
  });

  it('draws the shared mock cell, enabled only where the row says so', async () => {
    await renderPublished();
    expect(
      within(row(PAYMENTS_231.id)).getByRole('switch', { name: 'Mock for version 2.3.1' })
    ).toBeChecked();
    expect(
      within(row(PAYMENTS_220.id)).getByRole('switch', { name: 'Mock for version 2.2.0' })
    ).not.toBeChecked();
  });
});

// ---------------------------------------------------------------------------------------
// Access URLs
// ---------------------------------------------------------------------------------------

describe('the access URL', () => {
  it('prints the tenant-slug path', async () => {
    await renderPublished();
    expect(
      within(row(PAYMENTS_231.id)).getByText('schema/acme/payments-api/2.3.1')
    ).toBeInTheDocument();
  });

  it('copies the absolute URL and enters its copied state', async () => {
    await renderPublished();

    const button = screen.getByTestId(`published-access-url-${PAYMENTS_231.id}`);
    expect(button).not.toHaveAttribute('data-copied');

    await act(async () => {
      fireEvent.click(button);
    });

    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      'https://api.example.com/v1/schema/acme/payments-api/2.3.1'
    );
    await waitFor(() => expect(button).toHaveAttribute('data-copied'));
    expect(mockToastSuccess).toHaveBeenCalledWith('Published API URL copied to clipboard.');
  });

  it('says so when the clipboard refused', async () => {
    await renderPublished();
    (navigator.clipboard.writeText as jest.Mock).mockRejectedValueOnce(new Error('denied'));
    const consoleError = jest.spyOn(console, 'error').mockImplementation(() => undefined);

    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-access-url-${PAYMENTS_231.id}`));
    });

    expect(mockToastError).toHaveBeenCalledWith('Failed to copy URL to clipboard — try again.');
    consoleError.mockRestore();
  });
});

// ---------------------------------------------------------------------------------------
// Visibility
// ---------------------------------------------------------------------------------------

describe('the visibility toggle', () => {
  it('confirms in the mockup’s words before changing anything', async () => {
    await renderPublished();

    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`));
    });

    expect(mockConfirm).toHaveBeenCalledWith(
      expect.objectContaining({
        title: 'Change Visibility to PRIVATE',
        confirmLabel: 'Change Visibility',
      })
    );
  });

  it('writes nothing when the confirm is declined', async () => {
    await renderPublished();
    mockConfirm.mockResolvedValueOnce(false);

    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`));
    });

    expect(mockUpdateVisibility).not.toHaveBeenCalled();
  });

  it('disables the toggle while the change is in flight', async () => {
    await renderPublished();

    let settle: (value: string) => void = () => undefined;
    mockUpdateVisibility.mockReturnValueOnce(
      new Promise<string>((resolve) => {
        settle = resolve;
      })
    );

    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`));
    });

    const toggle = screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`);
    expect(toggle).toBeDisabled();
    expect(toggle).toHaveAttribute('aria-busy', 'true');

    await act(async () => {
      settle(JSON.stringify({ success: true }));
      await Promise.resolve();
    });

    expect(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`)).not.toBeDisabled();
  });

  it('flips the badge and confirms with a toast when the write lands', async () => {
    await renderPublished();

    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`));
    });

    expect(mockUpdateVisibility).toHaveBeenCalledWith(PAYMENTS_231.id, 'private');
    await waitFor(() =>
      expect(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`)).toHaveAttribute(
        'data-status',
        'private'
      )
    );
    expect(mockToastSuccess).toHaveBeenCalledWith('Visibility changed to private.');
  });

  it('reflects failure as a banner carrying the server’s words, and leaves the row alone', async () => {
    await renderPublished();
    mockUpdateVisibility.mockResolvedValueOnce(
      JSON.stringify({ success: false, error: '503 Service Unavailable' })
    );

    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`));
    });

    const banner = await screen.findByTestId('published-visibility-error');
    expect(banner).toHaveTextContent('Failed to update visibility: 503 Service Unavailable');
    // The failure is a banner, not a second modal over the first.
    expect(mockAlert).not.toHaveBeenCalled();
    expect(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`)).toHaveAttribute(
      'data-status',
      'public'
    );
  });

  it('lets the reader dismiss the failure banner', async () => {
    await renderPublished();
    mockUpdateVisibility.mockResolvedValueOnce(JSON.stringify({ success: false, error: 'nope' }));

    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`));
    });
    const banner = await screen.findByTestId('published-visibility-error');

    await act(async () => {
      fireEvent.click(within(banner).getByRole('button', { name: 'Dismiss' }));
    });

    expect(screen.queryByTestId('published-visibility-error')).not.toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------
// The row menu
// ---------------------------------------------------------------------------------------

describe('the row menu', () => {
  it('offers the fly-out, Swagger UI, Copy URL and the visibility verb', async () => {
    await renderPublished();
    const menu = await openRowMenu(PAYMENTS_231.id);

    expect(within(menu).getByTestId(`published-row-view-${PAYMENTS_231.id}`)).toBeInTheDocument();
    expect(within(menu).getByText('Swagger UI')).toBeInTheDocument();
    expect(within(menu).getByText('Copy URL')).toBeInTheDocument();
    expect(within(menu).getByText('Make Private')).toBeInTheDocument();
    expect(within(menu).queryByText('Unpublish')).not.toBeInTheDocument();
    expect(within(menu).queryByText('Delete')).not.toBeInTheDocument();
  });

  it('opens the View fly-out from the keyboard', async () => {
    const user = userEvent.setup();
    await renderPublished();
    await openRowMenu(PAYMENTS_231.id);

    await user.keyboard('{ArrowDown}');
    await user.keyboard('{ArrowRight}');

    const flyout = await screen.findByTestId(`published-row-view-content-${PAYMENTS_231.id}`);
    expect(within(flyout).getByText('OpenAPI')).toBeInTheDocument();
    expect(within(flyout).getByText('Arazzo')).toBeInTheDocument();
    expect(within(flyout).getByText('JSON Schema')).toBeInTheDocument();
  });

  it('opens a public revision’s spec in a new tab with no key', async () => {
    const user = userEvent.setup();
    await renderPublished();
    await openRowMenu(PAYMENTS_231.id);
    await user.keyboard('{ArrowDown}');
    await user.keyboard('{ArrowRight}');
    const flyout = await screen.findByTestId(`published-row-view-content-${PAYMENTS_231.id}`);

    await act(async () => {
      fireEvent.click(within(flyout).getByText('OpenAPI'));
    });

    expect(openedUrls).toEqual(['https://api.example.com/v1/schema/acme/payments-api/2.3.1']);
    expect(openedFeatures).toEqual(['noopener']);
    expect(tokenRequests).toEqual([]);
  });

  it('opens Swagger UI without gating it, even on a private revision', async () => {
    await renderPublished({ keys: [] });
    const menu = await openRowMenu(PAYMENTS_220.id);

    await act(async () => {
      fireEvent.click(within(menu).getByText('Swagger UI'));
    });

    // No key in the workspace and none saved, so the dialog asks rather than opening blind.
    expect(await screen.findByTestId('published-api-key-dialog')).toBeInTheDocument();
  });

  it('copies the access URL from the menu', async () => {
    await renderPublished();
    const menu = await openRowMenu(PAYMENTS_231.id);
    installClipboard();

    await act(async () => {
      fireEvent.click(within(menu).getByText('Copy URL'));
    });

    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      'https://api.example.com/v1/schema/acme/payments-api/2.3.1'
    );
  });

  it('changes visibility from the menu', async () => {
    await renderPublished();
    const menu = await openRowMenu(PAYMENTS_231.id);

    await act(async () => {
      fireEvent.click(within(menu).getByText('Make Private'));
    });

    await waitFor(() => expect(mockUpdateVisibility).toHaveBeenCalledWith(PAYMENTS_231.id, 'private'));
  });

  it('makes the fly-out inert, with the reason, when a private row has no key to offer', async () => {
    const user = userEvent.setup();
    await renderPublished({ keys: [{ id: 'k', enabled: false, expires_at: null }] });
    await openRowMenu(PAYMENTS_220.id);
    await user.keyboard('{ArrowDown}');
    await user.keyboard('{ArrowRight}');

    const flyout = await screen.findByTestId(`published-row-view-content-${PAYMENTS_220.id}`);
    for (const label of ['OpenAPI', 'Arazzo', 'JSON Schema']) {
      const item = within(flyout).getByText(label).closest('[role="menuitem"]');
      expect(item).toHaveAttribute('data-disabled');
      expect(item).toHaveAttribute('title', PRIVATE_NEEDS_KEY_TITLE);
    }
  });
});

// ---------------------------------------------------------------------------------------
// The API-key dialog
// ---------------------------------------------------------------------------------------

describe('the API key dialog', () => {
  it('is offered from the private row’s key button', async () => {
    await renderPublished();
    expect(screen.queryByTestId(`published-row-key-${PAYMENTS_231.id}`)).not.toBeInTheDocument();

    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-row-key-${PAYMENTS_220.id}`));
    });

    expect(await screen.findByTestId('published-api-key-dialog')).toBeInTheDocument();
  });

  it('keeps Open with key inert until a key is typed', async () => {
    await renderPublished();
    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-row-key-${PAYMENTS_220.id}`));
    });

    expect(await screen.findByTestId('published-api-key-open')).toBeDisabled();

    fireEvent.change(screen.getByTestId('published-api-key-input'), {
      target: { value: 'sk_live_1' },
    });

    expect(screen.getByTestId('published-api-key-open')).not.toBeDisabled();
  });

  it('opens the private spec with a preview token, never the key, and does not remember it', async () => {
    await renderPublished();
    await typeKey('sk_live_1');
    expect(screen.getByTestId('published-api-key-remember')).not.toBeChecked();
    await submitKey();

    expect(tokenRequests).toEqual([
      { projectSlug: 'payments-api', version: '2.2.0', apiKey: 'sk_live_1' },
    ]);
    expect(openedUrls).toEqual([
      'https://api.example.com/v1/schema/acme/payments-api/2.2.0?preview_token=tok.1',
    ]);
    expect(openedFeatures).toEqual(['noopener']);
    expect(window.localStorage).toHaveLength(0);
    expect(window.sessionStorage).toHaveLength(0);
    expect(screen.queryByTestId('published-api-key-dialog')).not.toBeInTheDocument();
  });

  it('submits on Enter', async () => {
    await renderPublished();
    const input = await typeKey('sk_live_2');
    await act(async () => {
      fireEvent.keyDown(input, { key: 'Enter' });
    });

    expect(openedUrls).toEqual([
      'https://api.example.com/v1/schema/acme/payments-api/2.2.0?preview_token=tok.1',
    ]);
  });

  it('remembers the key for this tab only when the reader ticks the box', async () => {
    await renderPublished();
    await typeKey('sk_live_3');
    await act(async () => {
      fireEvent.click(screen.getByTestId('published-api-key-remember'));
    });
    await submitKey();

    expect(window.sessionStorage.getItem(STORED_KEY)).toBe('sk_live_3');
    expect(window.localStorage).toHaveLength(0);
  });

  it('keeps the dialog open with the reason when the key is refused, and stores nothing', async () => {
    await renderPublished();
    tokenReply = { status: 401, body: { success: false, error: 'Invalid or expired API key' } };
    await typeKey('sk_wrong');
    await act(async () => {
      fireEvent.click(screen.getByTestId('published-api-key-remember'));
    });
    await submitKey();

    expect(screen.getByRole('alert')).toHaveTextContent('Invalid or expired API key');
    expect(openedUrls).toEqual([]);
    expect(window.sessionStorage).toHaveLength(0);

    // Typing again takes the message away.
    fireEvent.change(screen.getByTestId('published-api-key-input'), { target: { value: 'sk_2' } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('opens nothing when the dialog is cancelled while the key is being checked', async () => {
    await renderPublished();
    let answer: () => void = () => undefined;
    global.fetch = jest.fn(
      () =>
        new Promise<Response>((resolve) => {
          answer = () =>
            resolve({ ok: true, status: 200, json: async () => tokenReply.body } as Response);
        })
    ) as unknown as typeof fetch;
    await typeKey('sk_live_4');
    await submitKey();
    expect(screen.getByTestId('published-api-key-open')).toBeDisabled();

    await act(async () => {
      fireEvent.click(screen.getByTestId('published-api-key-cancel'));
    });
    await act(async () => {
      answer();
    });
    expect(openedUrls).toEqual([]);
  });

  /** Choose View → Arazzo on the private row. */
  async function viewArazzo(): Promise<void> {
    const user = userEvent.setup();
    await openRowMenu(PAYMENTS_220.id);
    await user.keyboard('{ArrowDown}');
    await user.keyboard('{ArrowRight}');
    const flyout = await screen.findByTestId(`published-row-view-content-${PAYMENTS_220.id}`);
    await act(async () => {
      fireEvent.click(within(flyout).getByText('Arazzo'));
    });
  }

  it('skips the prompt when this tab already remembers a key', async () => {
    window.sessionStorage.setItem(STORED_KEY, 'sk_saved');
    await renderPublished();
    await viewArazzo();

    expect(screen.queryByTestId('published-api-key-dialog')).not.toBeInTheDocument();
    expect(tokenRequests).toEqual([
      { projectSlug: 'payments-api', version: '2.2.0', apiKey: 'sk_saved' },
    ]);
    expect(openedUrls).toEqual([
      'https://api.example.com/v1/arazzo/acme/payments-api/2.2.0?preview_token=tok.1',
    ]);
  });

  it('asks again, with the reason, when the remembered key no longer works', async () => {
    window.sessionStorage.setItem(STORED_KEY, 'sk_revoked');
    await renderPublished();
    tokenReply = { status: 401, body: { success: false, error: 'Invalid or expired API key' } };
    await viewArazzo();

    expect(await screen.findByTestId('published-api-key-dialog')).toHaveTextContent(
      'Invalid or expired API key'
    );
    expect(openedUrls).toEqual([]);
  });

  it('does not use a key another user of this tab remembered', async () => {
    window.sessionStorage.setItem(previewApiKeyStorageKey('u-grace', 't-acme'), 'sk_grace');
    await renderPublished();
    await viewArazzo();

    expect(await screen.findByTestId('published-api-key-dialog')).toBeInTheDocument();
    expect(tokenRequests).toEqual([]);
  });

  it('removes the keys earlier releases left in local storage', async () => {
    window.localStorage.setItem('apiome.previewApiKey.v1:t-acme', 'sk_old');
    window.localStorage.setItem('unrelated', 'kept');
    await renderPublished();

    expect(window.localStorage.getItem('apiome.previewApiKey.v1:t-acme')).toBeNull();
    expect(window.localStorage.getItem('unrelated')).toBe('kept');
  });

  it('offers the clear escape hatch only when a key is saved, and forgets it', async () => {
    window.sessionStorage.setItem(STORED_KEY, 'sk_saved');
    await renderPublished();

    // The key button always prompts, which is how a remembered key can be replaced.
    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-row-key-${PAYMENTS_220.id}`));
    });
    await screen.findByTestId('published-api-key-dialog');

    await act(async () => {
      fireEvent.click(screen.getByTestId('published-api-key-clear'));
    });

    expect(window.sessionStorage.getItem(STORED_KEY)).toBeNull();
    expect(mockToastSuccess).toHaveBeenCalledWith('Saved API key removed from this tab.');
    await waitFor(() =>
      expect(screen.queryByTestId('published-api-key-clear')).not.toBeInTheDocument()
    );
  });
});

// ---------------------------------------------------------------------------------------
// Search, the foot, and the states with no rows
// ---------------------------------------------------------------------------------------

describe('search and the foot', () => {
  it('narrows the table and marks the count filtered', async () => {
    await renderPublished();
    expect(screen.getByTestId('published-foot')).toHaveTextContent(
      'Showing 4 of 4 published versions'
    );

    fireEvent.change(screen.getByTestId('published-search'), { target: { value: 'orders' } });

    await waitFor(() =>
      expect(screen.getByTestId('published-foot')).toHaveTextContent(
        'Showing 2 of 4 published versions'
      )
    );
    expect(screen.getByTestId('published-foot')).toHaveTextContent('(filtered)');
  });

  it('keeps the search box on screen when the search matches nothing', async () => {
    await renderPublished();

    fireEvent.change(screen.getByTestId('published-search'), { target: { value: 'zzz' } });

    expect(await screen.findByText('No matching versions')).toBeInTheDocument();
    expect(screen.getByTestId('published-search')).toBeInTheDocument();

    await act(async () => {
      fireEvent.click(screen.getByTestId('published-clear-search'));
    });
    expect(await screen.findAllByText('Payments API')).toHaveLength(2);
  });
});

describe('paging (DBP-1.13)', () => {
  /** The read's third argument: the page asked for. */
  const pageAsked = (call: number) =>
    (mockReadVersions.mock.calls[call] as unknown as [string, unknown, unknown])[2];

  it('asks for one page, and draws no "Load more" when that is everything', async () => {
    await renderPublished();

    expect(pageAsked(0)).toEqual({ limit: 50 });
    expect(screen.queryByTestId('published-load-more')).not.toBeInTheDocument();
    expect(screen.getByTestId('published-foot')).toHaveTextContent(
      'Showing 4 of 4 published versions'
    );
  });

  it('loads the next page after the cursor and appends it', async () => {
    await renderPublished({
      readPayload: {
        success: true,
        versions: ROWS.slice(0, 2),
        hasMore: true,
        nextCursor: 'cursor-after-2',
      },
    });

    expect(screen.getByTestId('published-foot')).toHaveTextContent(
      'Showing 2 of the first 2 published versions'
    );
    expect(document.querySelectorAll('tr[data-row-id]')).toHaveLength(2);

    mockReadVersions.mockResolvedValue(
      JSON.stringify({ success: true, versions: ROWS.slice(2), hasMore: false, nextCursor: null })
    );
    await act(async () => {
      fireEvent.click(screen.getByTestId('published-load-more'));
    });

    await waitFor(() => expect(document.querySelectorAll('tr[data-row-id]')).toHaveLength(4));
    expect(pageAsked(1)).toEqual({ limit: 50, cursor: 'cursor-after-2' });
    expect(screen.queryByTestId('published-load-more')).not.toBeInTheDocument();
    expect(screen.getByTestId('published-foot')).toHaveTextContent(
      'Showing 4 of 4 published versions'
    );
  });

  it('keeps the loaded rows and offers a retry when the next page cannot be read', async () => {
    await renderPublished({
      readPayload: { success: true, versions: ROWS.slice(0, 2), hasMore: true, nextCursor: 'c1' },
    });

    mockReadVersions.mockResolvedValue(JSON.stringify({ success: false, error: 'connection refused' }));
    await act(async () => {
      fireEvent.click(screen.getByTestId('published-load-more'));
    });

    expect(await screen.findByTestId('published-load-more-error')).toHaveTextContent(
      'connection refused'
    );
    expect(document.querySelectorAll('tr[data-row-id]')).toHaveLength(2);
    expect(screen.getByTestId('published-load-more')).toBeInTheDocument();
  });

  it('says a search with no match only covered what is loaded', async () => {
    await renderPublished({
      readPayload: { success: true, versions: ROWS.slice(0, 2), hasMore: true, nextCursor: 'c1' },
    });

    fireEvent.change(screen.getByTestId('published-search'), { target: { value: 'zzz' } });

    expect(await screen.findByText('No matching versions loaded')).toBeInTheDocument();
    expect(screen.getByTestId('published-load-more')).toBeInTheDocument();
  });
});

describe('the states with no rows', () => {
  it('asks for a workspace when none is chosen', async () => {
    sessionUser = { user_id: 'u-ada', email: 'ada@acme.io' };

    render(
      <TooltipProvider>
        <PublishedVersions restApiBaseUrl={REST} mockApiBaseUrl={MOCK_HOST} />
      </TooltipProvider>
    );

    expect(await screen.findByText('No tenant selected')).toBeInTheDocument();
    expect(
      screen.getByText('Please select a tenant before managing publications.')
    ).toBeInTheDocument();
    expect(mockReadVersions).not.toHaveBeenCalled();
  });

  it('sends a workspace with nothing published to Versions', async () => {
    await renderPublished({ rows: [] });

    expect(await screen.findByText('No published versions')).toBeInTheDocument();
    expect(screen.getByTestId('published-empty-versions')).toHaveAttribute(
      'href',
      '/ade/dashboard/versions'
    );
    // A foot counting zero of zero says nothing an empty state has not already said.
    expect(screen.queryByTestId('published-foot')).not.toBeInTheDocument();
  });

  it('draws a failed read as an error with a retry, not as an empty workspace', async () => {
    await renderPublished({ readPayload: { success: false, error: 'connection refused' } });

    expect(await screen.findByText('Could not load published versions')).toBeInTheDocument();
    expect(screen.getByText('connection refused')).toBeInTheDocument();
    expect(screen.queryByText('No published versions')).not.toBeInTheDocument();

    mockReadVersions.mockResolvedValueOnce(JSON.stringify({ success: true, versions: ROWS }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /try again/i }));
    });
    expect(await screen.findAllByText('Payments API')).toHaveLength(2);
  });

  it('names the content while the first read is in flight', async () => {
    mockReadVersions.mockReturnValue(new Promise<string>(() => undefined));
    mockReadApiKeys.mockResolvedValue('[]');

    render(
      <TooltipProvider>
        <PublishedVersions restApiBaseUrl={REST} mockApiBaseUrl={MOCK_HOST} />
      </TooltipProvider>
    );

    expect(await screen.findByText('Loading published versions...')).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------
// The browser fixtures
// ---------------------------------------------------------------------------------------

/**
 * The browser fixtures.
 *
 * `e2e/hive-published.spec.ts` measures computed layout, which jsdom cannot do. Rather than
 * hand-writing HTML that would drift from the components, this renders the real screen and
 * writes what it rendered into `e2e/fixtures/hive-published/` when `PUBLISHED_FIXTURE_DUMP=1`
 * is set:
 *
 *     PUBLISHED_FIXTURE_DUMP=1 npx jest tests/published-hive-redesign.test.tsx -t fixtures
 *
 * Without the variable the test still runs — it renders every surface and checks each is there
 * — so a change that would leave the fixtures stale fails loudly here before it fails quietly
 * in the browser.
 */
describe('the browser fixtures', () => {
  const OUT = path.join(__dirname, '..', 'e2e', 'fixtures', 'hive-published');
  const dump = process.env.PUBLISHED_FIXTURE_DUMP === '1';

  /** Write one fixture, or just assert it could be. */
  const write = (name: string, html: string) => {
    expect(html.length).toBeGreaterThan(0);
    if (!dump) return;
    fs.mkdirSync(OUT, { recursive: true });
    fs.writeFileSync(path.join(OUT, `${name}.html`), html);
  };

  /** The page column the shell would put this screen in. */
  const page = () => document.querySelector('.page') as HTMLElement;

  it('renders the table (and writes its fixture on request)', async () => {
    await renderPublished();
    await screen.findAllByText('Payments API');
    write('table', page().outerHTML);
  });

  it('renders the empty state (and writes its fixture on request)', async () => {
    await renderPublished({ rows: [] });
    await screen.findByText('No published versions');
    write('empty', page().outerHTML);
  });

  it('renders the failure banner over the table (and writes its fixture on request)', async () => {
    await renderPublished();
    mockUpdateVisibility.mockResolvedValueOnce(
      JSON.stringify({ success: false, error: '503 Service Unavailable' })
    );
    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-visibility-${PAYMENTS_231.id}`));
    });
    await screen.findByTestId('published-visibility-error');
    write('error', page().outerHTML);
  });

  /* The docs site's GraphQL mock page (#5729) captures a GraphQL version's Mock cell: the
     /graphql endpoint and the subscriptions note. */
  it('renders a GraphQL row (and writes its fixture on request)', async () => {
    await renderPublished({ rows: [PEOPLE_GRAPH_100, PAYMENTS_231] });
    await screen.findByText(`${MOCK_HOST}/acme/people-graph/1.0.0/graphql`);
    expect(screen.getByTestId(`version-mock-graphql-note-${PEOPLE_GRAPH_100.id}`)).toBeInTheDocument();
    // The REST row beside it keeps its base URL and has no note.
    expect(screen.getByText(`${MOCK_HOST}/acme/payments-api/2.3.1`)).toBeInTheDocument();
    expect(screen.queryByTestId(`version-mock-graphql-note-${PAYMENTS_231.id}`)).toBeNull();
    write('graphql-mock-cell', page().outerHTML);
  });

  /* The docs site's event mock brokers page (#5735) captures AsyncAPI rows' Mock cells: one bound to
     a Kafka broker, one served over WebSocket/SSE only ("no broker bound"). */
  it('renders AsyncAPI rows with their broker state (and writes its fixture on request)', async () => {
    await renderPublished({ rows: [SIGNUPS_EVENTS_110, SIGNUPS_EVENTS_100, PAYMENTS_231] });
    expect(await screen.findByTestId(`version-mock-broker-note-${SIGNUPS_EVENTS_100.id}`)).toHaveTextContent(
      'no broker bound'
    );
    expect(screen.getByTestId(`version-mock-broker-note-${SIGNUPS_EVENTS_110.id}`)).toHaveTextContent(
      'Kafka broker bound'
    );
    // The REST row beside them has no broker note.
    expect(screen.queryByTestId(`version-mock-broker-note-${PAYMENTS_231.id}`)).toBeNull();
    write('mock-broker-binding', page().outerHTML);
  });

  /* The docs site's Published page (DOCS-1.7) captures the dialog a private row's key button
     opens. */
  it('renders the API key dialog (and writes its fixture on request)', async () => {
    await renderPublished();
    await act(async () => {
      fireEvent.click(screen.getByTestId(`published-row-key-${PAYMENTS_220.id}`));
    });
    write('api-key-dialog', (await screen.findByTestId('published-api-key-dialog')).outerHTML);
  });
});

// ---------------------------------------------------------------------------------------
// Sunset readiness (RDG-5.3, #5788)
// ---------------------------------------------------------------------------------------

describe('sunset readiness on a deprecated row', () => {
  const realFetch = global.fetch;
  const timelineCalls: string[] = [];

  /** Answer the sunset-timeline read with `stillUsed` for the deprecated Orders 1.4.0. */
  function installTimeline(ok = true): void {
    timelineCalls.length = 0;
    global.fetch = jest.fn(async (input: unknown) => {
      // The owner filter reads the workspace's teams (released in RC8); only the timeline is counted.
      if (!String(input).startsWith('/api/teams')) timelineCalls.push(String(input));
      return {
        ok,
        json: async () =>
          ok
            ? {
                success: true,
                entries: [
                  {
                    revisionId: ORDERS_140.id,
                    projectId: 'prj-orders',
                    versionLine: '1.4.0',
                    timelineStatus: 'imminent',
                    lifecyclePhase: 'deprecated',
                    published: true,
                    deprecationWarnings: [],
                    stillUsed: {
                      windowDays: 7,
                      environment: 'prod',
                      state: 'bound',
                      summary: 'Still used by 2 consumers (1,240 calls, 7-day)',
                      calls: 1240,
                      boundCalls: 1240,
                      anonymousCalls: 0,
                      consumerCount: 2,
                      consumers: null,
                      consumersVisible: false,
                      consumersHref: '/ade/dashboard/projects/prj-orders/consumers',
                    },
                  },
                ],
              }
            : { success: false, error: 'down' },
      } as Response;
    }) as unknown as typeof fetch;
  }

  afterEach(() => {
    global.fetch = realFetch;
  });

  it('says who still calls it, from the sunset timeline’s read', async () => {
    installTimeline();
    await renderPublished();
    const line = await screen.findByTestId(`published-still-used-${ORDERS_140.id}`);
    expect(line).toHaveTextContent('Still used by 2 consumers (1,240 calls, 7-day)');
    // Names hidden from this reader: the count, no handles, still the link.
    expect(line.querySelector('.stl-usage__handles')).toBeNull();
    expect(within(line).getByRole('link', { name: 'Consumers' })).toHaveAttribute(
      'href',
      '/ade/dashboard/projects/prj-orders/consumers'
    );
    expect(timelineCalls).toEqual(['/api/versions/sunset-timeline']);
  });

  it('draws the line on deprecated rows only', async () => {
    installTimeline();
    await renderPublished();
    await screen.findByTestId(`published-still-used-${ORDERS_140.id}`);
    expect(screen.queryByTestId(`published-still-used-${ORDERS_192.id}`)).not.toBeInTheDocument();
  });

  it('skips the read when no row is deprecated', async () => {
    installTimeline();
    await renderPublished({ rows: [ORDERS_192, PAYMENTS_231] });
    expect(timelineCalls).toEqual([]);
  });

  it('leaves the rows as they were when the read fails', async () => {
    installTimeline(false);
    await renderPublished();
    await waitFor(() => expect(timelineCalls).toHaveLength(1));
    expect(screen.queryByTestId(`published-still-used-${ORDERS_140.id}`)).not.toBeInTheDocument();
    expect(row(ORDERS_140.id)).toHaveTextContent('1.4.0');
  });
});
