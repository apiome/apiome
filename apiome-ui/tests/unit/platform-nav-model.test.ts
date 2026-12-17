/**
 * The Hive navigation model (HIVE-3.2, #5288).
 *
 * These tests are the contract `lib/platform-nav.ts` owes every surface that
 * renders navigation — the sidebar today, the `AppShell` rail (HIVE-3.1), the
 * command palette (HIVE-3.6) — so the four acceptance criteria are pinned here
 * rather than in any one component:
 *
 *   1. the model *is* the navigation (shape, grouping, labels, icons);
 *   2. active-state resolution is unchanged from the pre-Hive sidebar, route by
 *      route, for every destination the model carries;
 *   3. workspace gating produces exactly the disabled set it produced before;
 *   4. no Api-DB tool route and no commercial-product route is hard-coded anywhere.
 */
import {
  DEFAULT_PLATFORM_NAV_ICON,
  PLATFORM_NAV_GROUPS,
  PLATFORM_NAV_GROUP_IDS,
  PLATFORM_NAV_LEGACY_SDK_SETTINGS_HREF,
  PLATFORM_NAV_SDK_SETTINGS_HREF,
  PLATFORM_NAV_SUNSET_TIMELINE_HREF,
  PLATFORM_NAV_VERSIONS_HREF,
  PLATFORM_OFF_RAIL_ITEMS,
  PLATFORM_USER_MENU_ITEMS,
  findPlatformNavItem,
  getPlatformNavGroups,
  getPlatformOffRailItems,
  getPlatformUserMenuItems,
  isPlatformNavHrefActive,
  isPlatformNavItemActive,
  platformNavGatedReason,
  platformNavSectionLabel,
  toPlatformNavInjections,
  toSuiteLinkInjection,
  PLATFORM_NAV_SUITE_LINK_ID,
  type PlatformNavItem,
} from '../../lib/platform-nav';
import { PLATFORM_NAV_ICONS, resolvePlatformNavIcon } from '../../lib/platform-nav-icons';
import {
  UNRELEASED_FEATURE_IDS,
  ENABLE_PROJECTS,
  isFeatureReleased,
  parsePreviewFeatures,
} from '../../lib/feature-release';

/** Every modelled destination — rail groups, the user menu and the off-rail destinations. */
const ALL_ITEMS: PlatformNavItem[] = [
  ...PLATFORM_NAV_GROUPS.flatMap((group) => group.items),
  ...PLATFORM_USER_MENU_ITEMS,
  ...PLATFORM_OFF_RAIL_ITEMS,
];

/** Look a destination up by id, failing loudly rather than returning undefined. */
function item(id: string): PlatformNavItem {
  const found = findPlatformNavItem(id);
  if (!found) throw new Error(`No nav item with id "${id}"`);
  return found;
}

const TENANT = 't-1';

describe('platform-nav model — shape', () => {
  it('groups destinations by job to be done, in DESIGN.md §6 order', () => {
    expect(PLATFORM_NAV_GROUPS.map((group) => group.id)).toEqual([
      'home',
      'build',
      'bring-in',
      'ship',
      'govern',
      'workspace',
    ]);
    expect(PLATFORM_NAV_GROUPS.map((group) => group.label)).toEqual([
      undefined,
      'Build',
      'Bring in',
      'Ship',
      'Govern',
      'Workspace',
    ]);
    // Every declared group id is actually used, and vice versa.
    expect([...PLATFORM_NAV_GROUP_IDS].sort()).toEqual(
      PLATFORM_NAV_GROUPS.map((group) => group.id).sort()
    );
  });

  it('carries every destination §6 lists, in its group', () => {
    const byGroup = Object.fromEntries(
      PLATFORM_NAV_GROUPS.map((group) => [group.id, group.items.map((navItem) => navItem.id)])
    );

    expect(byGroup).toEqual({
      home: ['home'],
      build: ['projects', 'primitives'],
      'bring-in': ['catalog', 'repositories', 'api-sources', 'mcp'],
      ship: ['published', 'products', 'contracts', 'pacts', 'agreements', 'sunset-timeline', 'export-studio'],
      govern: ['style-guides', 'lint-workspace', 'shadow-apis', 'dependency-graph', 'audit'],
      workspace: ['members', 'roles', 'teams', 'sso', 'api-keys', 'schema-registry'],
    });
    expect(PLATFORM_USER_MENU_ITEMS.map((navItem) => navItem.id)).toEqual([
      'profile',
      'linked-accounts',
    ]);
  });

  it('labels every destination the way the mockup does', () => {
    expect(ALL_ITEMS.map((navItem) => navItem.label)).toEqual([
      'Home',
      'Projects',
      'Primitives & types',
      'API Library',
      'Repositories',
      'API Sources',
      'MCP servers',
      'Published',
      'Products',
      'Contracts',
      'Pacts',
      'Agreements',
      'Sunset timeline',
      'Export studio',
      'Style guides',
      'Lint posture',
      'Shadow APIs',
      'Dependency graph',
      'Access audit',
      'Members',
      'Roles',
      'Teams',
      'Single sign-on',
      'API keys',
      'Schema registry',
      'Profile',
      'Linked accounts',
      'Tenants',
      'SDK settings',
    ]);
  });

  it('gives ids and hrefs that are unique', () => {
    const ids = ALL_ITEMS.map((navItem) => navItem.id);
    const hrefs = ALL_ITEMS.map((navItem) => navItem.href);
    expect(new Set(ids).size).toBe(ids.length);
    expect(new Set(hrefs).size).toBe(hrefs.length);
  });

  it('marks only Lint posture as a preview', () => {
    expect(ALL_ITEMS.filter((navItem) => navItem.pill).map((navItem) => [navItem.id, navItem.pill]))
      .toEqual([['lint-workspace', 'Preview']]);
  });

  it('names only icons the icon map can resolve', () => {
    for (const navItem of ALL_ITEMS) {
      expect(PLATFORM_NAV_ICONS[navItem.icon]).toBeDefined();
      expect(resolvePlatformNavIcon(navItem.icon)).toBe(PLATFORM_NAV_ICONS[navItem.icon]);
    }
  });

  it('falls back to the generic icon for a name it does not know', () => {
    expect(resolvePlatformNavIcon('no-such-glyph')).toBe(
      PLATFORM_NAV_ICONS[DEFAULT_PLATFORM_NAV_ICON]
    );
  });

  it('finds a destination by id, and reports an unknown id as undefined', () => {
    expect(item('catalog').href).toBe('/ade/dashboard/api-library');
    expect(findPlatformNavItem('nope')).toBeUndefined();
  });
});

describe('platform-nav model — nothing commercial is hard-coded', () => {
  /** The Api-DB tools' old routes: the Data browser and Migrations left this application. */
  const API_DB_ROUTES = ['/ade/database', '/ade/migration'];

  it('contains no studio route and no Api-DB tool', () => {
    for (const navItem of ALL_ITEMS) {
      expect(navItem.href.startsWith('/ade/studio')).toBe(false);
      for (const prefix of API_DB_ROUTES) expect(navItem.href.startsWith(prefix)).toBe(false);
    }
  });

  it('routes every rail and account destination through /ade/dashboard', () => {
    for (const navItem of ALL_ITEMS) {
      expect(navItem.href.startsWith('/ade/dashboard')).toBe(true);
      expect(navItem.external).toBeUndefined();
    }
  });
});

describe('platform-nav model — active-state resolution', () => {
  /**
   * Every route the model can be asked about, and the one destination that owns
   * it. Transcribed from the pre-Hive `DashboardSideNav.isActive`, so a change
   * to the resolver that changes behaviour fails here.
   */
  const ROUTES: ReadonlyArray<[pathname: string, ownerId: string]> = [
    ['/ade/dashboard', 'home'],
    ['/ade/dashboard/projects', 'projects'],
    [PLATFORM_NAV_VERSIONS_HREF, 'projects'],
    [`${PLATFORM_NAV_VERSIONS_HREF}/v-1`, 'projects'],
    [PLATFORM_NAV_SUNSET_TIMELINE_HREF, 'sunset-timeline'],
    ['/ade/dashboard/primitives', 'primitives'],
    ['/ade/dashboard/primitives/p-1', 'primitives'],
    ['/ade/dashboard/api-library', 'catalog'],
    ['/ade/dashboard/api-library/c-1', 'catalog'],
    ['/ade/dashboard/repositories', 'repositories'],
    ['/ade/dashboard/repositories/new', 'repositories'],
    ['/ade/dashboard/repositories/r-1/preview', 'repositories'],
    ['/ade/dashboard/mcp', 'mcp'],
    ['/ade/dashboard/mcp/capabilities', 'mcp'],
    ['/ade/dashboard/mcp/e-1', 'mcp'],
    ['/ade/dashboard/published', 'published'],
    // SCT-6.1 (#7403): Contracts and Pacts each light only on their own routes.
    ['/ade/dashboard/contracts', 'contracts'],
    ['/ade/dashboard/contracts/check', 'contracts'],
    ['/ade/dashboard/contracts/contracts/checkout-flow', 'contracts'],
    ['/ade/dashboard/pacts', 'pacts'],
    ['/ade/dashboard/agreements', 'agreements'],
    ['/ade/dashboard/agreements/00000000-0000-4000-8000-000000000001/terms', 'agreements'],
    ['/ade/dashboard/pacts/pacticipants', 'pacts'],
    ['/ade/dashboard/pacts/pacticipants/billing-service', 'pacts'],
    ['/ade/dashboard/pacts/provider-states', 'pacts'],
    ['/ade/dashboard/pacts/publish', 'pacts'],
    ['/ade/dashboard/export/studio', 'export-studio'],
    ['/ade/dashboard/style-guides', 'style-guides'],
    ['/ade/dashboard/lint-workspace', 'lint-workspace'],
    ['/ade/dashboard/lint-workspace/findings', 'lint-workspace'],
    ['/ade/dashboard/audit', 'audit'],
    ['/ade/dashboard/api-sources', 'api-sources'],
    ['/ade/dashboard/api-sources/new', 'api-sources'],
    ['/ade/dashboard/api-sources/3f1c', 'api-sources'],
    ['/ade/dashboard/api-sources/shadow', 'shadow-apis'],
    ['/ade/dashboard/graph', 'dependency-graph'],
    ['/ade/dashboard/members', 'members'],
    ['/ade/dashboard/roles', 'roles'],
    ['/ade/dashboard/teams', 'teams'],
    ['/ade/dashboard/teams/payments', 'teams'],
    ['/ade/dashboard/sso', 'sso'],
    ['/ade/dashboard/api-keys', 'api-keys'],
    ['/ade/dashboard/schema-registry', 'schema-registry'],
    ['/ade/dashboard/tenants', 'tenants'],
    ['/ade/dashboard/profile', 'profile'],
    ['/ade/dashboard/linked-accounts', 'linked-accounts'],
  ];

  it.each(ROUTES)('%s activates exactly one destination', (pathname, ownerId) => {
    const active = ALL_ITEMS.filter((navItem) => isPlatformNavItemActive(navItem, pathname));
    expect(active.map((navItem) => navItem.id)).toEqual([ownerId]);
    expect(isPlatformNavHrefActive(item(ownerId).href, pathname)).toBe(true);
  });

  it('keeps Projects and Sunset timeline from claiming each other', () => {
    expect(isPlatformNavHrefActive(item('projects').href, PLATFORM_NAV_SUNSET_TIMELINE_HREF)).toBe(
      false
    );
    expect(
      isPlatformNavHrefActive(item('sunset-timeline').href, `${PLATFORM_NAV_VERSIONS_HREF}/v-1`)
    ).toBe(false);
  });

  it('matches leaf destinations exactly, never by prefix', () => {
    // `published` has no children today; a lookalike route must not light it up.
    expect(isPlatformNavHrefActive(item('published').href, '/ade/dashboard/published/x')).toBe(
      false
    );
    // `/export` is a page of its own; only `/export/studio` is the nav entry.
    expect(isPlatformNavHrefActive(item('export-studio').href, '/ade/dashboard/export')).toBe(false);
    // Carried over verbatim from the pre-Hive sidebar: a style-guide detail page
    // highlights nothing. DESIGN.md §6 lists `/[guideId]` under Style guides, so
    // this is a candidate for the ticket that owns that page — but changing it
    // here would break "active-state rules preserved exactly".
    expect(isPlatformNavHrefActive(item('style-guides').href, '/ade/dashboard/style-guides/g-1')).toBe(
      false
    );
  });

  it('never matches a sibling route that merely shares a prefix', () => {
    expect(isPlatformNavHrefActive(item('catalog').href, '/ade/dashboard/api-library-archive')).toBe(
      false
    );
    expect(isPlatformNavHrefActive(item('mcp').href, '/ade/dashboard/mcpx')).toBe(false);
  });

  it('is inactive before hydration, when the pathname is not known yet', () => {
    expect(isPlatformNavHrefActive(item('home').href, null)).toBe(false);
    expect(isPlatformNavHrefActive(item('home').href, undefined)).toBe(false);
    expect(isPlatformNavItemActive(item('home'), null)).toBe(false);
  });

  it('matches an unmodelled href exactly unless it declares its own rule', () => {
    const contributed = { href: '/ade/dashboard/anything' };
    expect(isPlatformNavHrefActive(contributed.href, contributed.href)).toBe(true);
    expect(isPlatformNavHrefActive(contributed.href, `${contributed.href}/child`)).toBe(false);

    const subtree = { href: '/ade/dashboard/anything', match: 'subtree' as const };
    expect(isPlatformNavItemActive(subtree, `${subtree.href}/child`)).toBe(true);
  });
});

describe('platform-nav model — workspace gating', () => {
  /** Exactly the entries the pre-Hive sidebar greyed out with no tenant. */
  const GATED = [
    'projects',
    'primitives',
    'catalog',
    'repositories',
    'api-sources',
    'mcp',
    'published',
    'products',
    'contracts',
    'pacts',
    'agreements',
    'sunset-timeline',
    'export-studio',
    'style-guides',
    'lint-workspace',
    'shadow-apis',
    'dependency-graph',
    'audit',
    'members',
    'roles',
    'teams',
    'sso',
    'api-keys',
    'schema-registry',
  ];

  it('disables exactly the workspace-scoped destinations when there is no tenant', () => {
    const disabled = getPlatformNavGroups({ currentTenantId: null })
      .flatMap((group) => group.items)
      .filter((navItem) => navItem.disabled)
      .map((navItem) => navItem.id);

    expect(disabled.sort()).toEqual(GATED.filter((id) => isFeatureReleased(id)).sort());
  });

  it('leaves Home, Tenants and the account destinations reachable without a tenant', () => {
    const enabled = getPlatformNavGroups({ currentTenantId: undefined })
      .flatMap((group) => group.items)
      .filter((navItem) => !navItem.disabled)
      .map((navItem) => navItem.id);

    expect(enabled).toEqual(['home']);
    expect(
      getPlatformOffRailItems({ currentTenantId: undefined })
        .filter((navItem) => !navItem.disabled)
        .map((navItem) => navItem.id)
    ).toEqual(['tenants']);
    expect(
      getPlatformUserMenuItems({ currentTenantId: undefined }).every((navItem) => !navItem.disabled)
    ).toBe(true);
  });

  it('enables everything released once a workspace is selected', () => {
    const groups = getPlatformNavGroups({ currentTenantId: TENANT });
    for (const group of groups) {
      for (const navItem of group.items) {
        if (!isFeatureReleased(navItem.id)) continue;
        expect(navItem.disabled).toBe(false);
        expect(navItem.disabledReason).toBeUndefined();
      }
    }
  });

  it('explains each gated destination by name', () => {
    const projects = getPlatformNavGroups({ currentTenantId: null })
      .flatMap((group) => group.items)
      .find((navItem) => navItem.id === 'projects');

    expect(projects?.disabledReason).toBe('Select a workspace to use Projects.');
    expect(platformNavGatedReason('API Library')).toBe('Select a workspace to use API Library.');
  });

  it('treats an empty tenant id as no tenant', () => {
    const projects = getPlatformNavGroups({ currentTenantId: '' })
      .flatMap((group) => group.items)
      .find((navItem) => navItem.id === 'projects');

    expect(projects?.disabled).toBe(true);
  });

  it('does not mutate the model when resolving', () => {
    getPlatformNavGroups({ currentTenantId: null });
    expect(
      PLATFORM_NAV_GROUPS.flatMap((group) => group.items).every(
        (navItem) => !('disabled' in navItem)
      )
    ).toBe(true);
  });
});

describe('platform-nav model — runtime injection', () => {
  const contributed = {
    id: 'suite-designer',
    label: 'Designer',
    href: 'https://suite.example.com/editor',
    external: true,
  };

  it('appends a contributed destination after the group it was addressed to', () => {
    const [injection] = toPlatformNavInjections([contributed], 'build');
    const build = getPlatformNavGroups({ currentTenantId: TENANT, injected: [injection] }).find(
      (group) => group.id === 'build'
    );

    expect(build?.items.map((navItem) => navItem.id)).toEqual(
      ['projects', 'primitives', 'suite-designer'].filter((id) => isFeatureReleased(id))
    );
    expect(build?.items.at(-1)).toMatchObject({
      href: contributed.href,
      external: true,
      icon: DEFAULT_PLATFORM_NAV_ICON,
      disabled: false,
    });
  });

  it('puts the licensed Suite link under Home, after Home itself', () => {
    const home = getPlatformNavGroups({
      currentTenantId: TENANT,
      injected: [toSuiteLinkInjection('https://suite.apiome.dev/')],
    }).find((group) => group.id === 'home');

    expect(home?.items.map((navItem) => navItem.id)).toEqual(['home', PLATFORM_NAV_SUITE_LINK_ID]);
    expect(home?.items[1]).toMatchObject({
      label: 'Suite',
      href: 'https://suite.apiome.dev/',
      external: true,
      icon: 'layers',
      disabled: false,
    });
    expect(PLATFORM_NAV_ICONS.layers).toBeDefined();
  });

  it('draws no Suite link unless the host injects one', () => {
    const home = getPlatformNavGroups({ currentTenantId: TENANT }).find((group) => group.id === 'home');
    expect(home?.items.map((navItem) => navItem.id)).toEqual(['home']);
  });

  it('defaults contributions to Build and honours an explicit icon', () => {
    const [injection] = toPlatformNavInjections([{ ...contributed, icon: 'shapes' }]);
    expect(injection.group).toBe('build');
    expect(injection.item.icon).toBe('shapes');
  });

  it('places contributions in Bring in or Ship when the host asks', () => {
    const injected = [
      ...toPlatformNavInjections([contributed], 'bring-in'),
      ...toPlatformNavInjections([{ ...contributed, id: 'suite-paths' }], 'ship'),
    ];
    const groups = getPlatformNavGroups({ currentTenantId: TENANT, injected });

    expect(groups.find((group) => group.id === 'bring-in')?.items.at(-1)?.id).toBe('suite-designer');
    expect(groups.find((group) => group.id === 'ship')?.items.at(-1)?.id).toBe('suite-paths');
  });

  it('drops a contribution addressed to a group that does not exist', () => {
    const groups = getPlatformNavGroups({
      currentTenantId: TENANT,
      injected: [
        // A host built against a later model, naming a group this build lacks.
        { group: 'tools' as never, item: { ...contributed, icon: 'box' } },
      ],
    });

    expect(groups.flatMap((group) => group.items).map((navItem) => navItem.id)).not.toContain(
      'suite-designer'
    );
  });

  it('renders the first-party model unchanged when nothing is contributed', () => {
    expect(
      getPlatformNavGroups({ currentTenantId: TENANT }).flatMap((group) =>
        group.items.map((navItem) => navItem.id)
      )
    ).toEqual(
      PLATFORM_NAV_GROUPS.flatMap((group) => group.items.map((navItem) => navItem.id)).filter(
        (id) => isFeatureReleased(id)
      )
    );
  });
});

describe('platform-nav model — release gate', () => {
  const ORIGINAL = process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;

  afterEach(() => {
    if (ORIGINAL === undefined) delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    else process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = ORIGINAL;
  });

  /** Modelled rail ids the session's rail leaves out — only the release gate drops any. */
  function hiddenWithTenant(): string[] {
    const shown = new Set(
      getPlatformNavGroups({ currentTenantId: TENANT })
        .flatMap((group) => group.items)
        .map((navItem) => navItem.id)
    );
    for (const navItem of getPlatformOffRailItems({ currentTenantId: TENANT })) shown.add(navItem.id);
    return [...PLATFORM_NAV_GROUPS.flatMap((group) => group.items), ...PLATFORM_OFF_RAIL_ITEMS]
      .map((navItem) => navItem.id)
      .filter((id) => !shown.has(id));
  }

  const HELD_BACK = [
    'dependency-graph',
    'schema-registry',
    'api-sources',
    'shadow-apis',
    'products',
    'agreements',
  ];

  it('holds back exactly the five features RC8 releases one at a time, and Contract Agreements (SCP-7)', () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    expect([...UNRELEASED_FEATURE_IDS].sort()).toEqual([...HELD_BACK].sort());
    expect(hiddenWithTenant().sort()).toEqual([...HELD_BACK].sort());
  });

  it('names an Enable project for every held-back feature', () => {
    for (const id of UNRELEASED_FEATURE_IDS) {
      // Contract Agreements have no Enable project: their roadmap's umbrella issue tracks them.
      expect(ENABLE_PROJECTS[id].url).toMatch(
        /^https:\/\/github\.com\/(orgs\/apiome\/projects|apiome\/apiome\/issues)\/\d+$/
      );
    }
  });

  it('keeps everything else RC6 and the MVP focus had held back released (RC8)', () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    for (const id of ['sdk-settings', 'style-guides', 'audit', 'teams', 'catalog-entities', 'consumers']) {
      expect(isFeatureReleased(id)).toBe(true);
    }
    for (const id of HELD_BACK) expect(isFeatureReleased(id)).toBe(false);
  });

  it('keeps Catalog and Projects open', () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    expect(isFeatureReleased('catalog')).toBe(true);
    expect(isFeatureReleased('projects')).toBe(true);
  });

  it('leaves Agreements out of the rail, and lets the preview variable open them alone (SCP-7)', () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    const railIds = () =>
      getPlatformNavGroups({ currentTenantId: TENANT })
        .flatMap((group) => group.items)
        .map((navItem) => navItem.id);
    expect(railIds()).not.toContain('agreements');
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'agreements';
    expect(railIds()).toContain('agreements');
    expect(isFeatureReleased('agreements')).toBe(true);
    expect(isFeatureReleased('products')).toBe(false);
  });

  it('reads the preview override only for an id the gate lists', () => {
    expect(isFeatureReleased('audit', '')).toBe(true);
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'ALL';
    expect(hiddenWithTenant()).toEqual([]);
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'api-sources';
    expect(isFeatureReleased('api-sources')).toBe(true);
    expect(isFeatureReleased('shadow-apis')).toBe(false);
  });

  it('parses the override, dropping blanks', () => {
    expect(parsePreviewFeatures(undefined)).toEqual(new Set());
    expect(parsePreviewFeatures('  ')).toEqual(new Set());
    expect(parsePreviewFeatures('all')).toBe('all');
    expect(parsePreviewFeatures('mcp,,audit,')).toEqual(new Set(['mcp', 'audit']));
  });

  it('never gates an id it does not list, whatever the override says', () => {
    expect(isFeatureReleased('members', '')).toBe(true);
    expect(isFeatureReleased('some-commercial-item', null)).toBe(true);
  });
});

describe('platform-nav model — off-rail destinations (HIVE-12.2)', () => {
  const releasedRailCount = () =>
    getPlatformNavGroups({ currentTenantId: TENANT }).flatMap((group) => group.items).length;

  afterEach(() => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
  });

  it('leaves 19 of the 25 modelled destinations in the rail while six features are held back; the preview override restores them', () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    expect(releasedRailCount()).toBe(19);
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'all';
    expect(releasedRailCount()).toBe(25);
  });

  it('takes Tenants and SDK settings out of the rail and gives every off-rail item a home', () => {
    const railIds = PLATFORM_NAV_GROUPS.flatMap((group) => group.items).map((navItem) => navItem.id);
    expect(railIds).not.toContain('tenants');
    expect(railIds).not.toContain('sdk-settings');
    expect(PLATFORM_OFF_RAIL_ITEMS.map((navItem) => [navItem.id, navItem.home, navItem.section])).toEqual([
      ['tenants', 'workspace-switcher', 'Workspace'],
      ['sdk-settings', 'export-studio-tab', 'Ship'],
    ]);
  });

  it('points SDK settings at the Export studio tab, and keeps the old route as its redirect', () => {
    expect(item('sdk-settings').href).toBe(PLATFORM_NAV_SDK_SETTINGS_HREF);
    expect(PLATFORM_NAV_SDK_SETTINGS_HREF).toBe('/ade/dashboard/export/studio?tab=sdk');
    expect(PLATFORM_NAV_LEGACY_SDK_SETTINGS_HREF).toBe('/ade/dashboard/sdk-settings');
    // The tab's address is not a second owner of the Export studio route.
    expect(isPlatformNavItemActive(item('sdk-settings'), '/ade/dashboard/export/studio')).toBe(false);
    expect(isPlatformNavItemActive(item('export-studio'), '/ade/dashboard/export/studio')).toBe(true);
  });

  it('keeps Tenants ungated and SDK settings workspace-scoped', () => {
    process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES = 'all';
    const byId = new Map(
      getPlatformOffRailItems({ currentTenantId: null }).map((navItem) => [navItem.id, navItem])
    );
    expect(byId.get('tenants')?.disabled).toBe(false);
    expect(byId.get('sdk-settings')).toMatchObject({
      disabled: true,
      disabledReason: platformNavGatedReason('SDK settings'),
    });
  });

  it('filters the off-rail destinations by home', () => {
    delete process.env.NEXT_PUBLIC_APIOME_PREVIEW_FEATURES;
    expect(getPlatformOffRailItems({ currentTenantId: TENANT }).map((navItem) => navItem.id)).toEqual([
      'tenants',
      'sdk-settings',
    ]);
    expect(getPlatformOffRailItems({}, 'workspace-switcher').map((navItem) => navItem.id)).toEqual([
      'tenants',
    ]);
    expect(getPlatformOffRailItems({}, 'export-studio-tab').map((navItem) => navItem.id)).toEqual([
      'sdk-settings',
    ]);
  });

  it('names each destination\'s section — rail group or off-rail section', () => {
    expect(platformNavSectionLabel('catalog')).toBe('Bring in');
    expect(platformNavSectionLabel('sdk-settings')).toBe('Ship');
    expect(platformNavSectionLabel('tenants')).toBe('Workspace');
    expect(platformNavSectionLabel('home')).toBeUndefined();
    expect(platformNavSectionLabel('nope')).toBeUndefined();
  });

  it('resolves an icon for every off-rail destination', () => {
    for (const navItem of PLATFORM_OFF_RAIL_ITEMS) {
      expect(PLATFORM_NAV_ICONS[navItem.icon]).toBeDefined();
    }
  });
});
