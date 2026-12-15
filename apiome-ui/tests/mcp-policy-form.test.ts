/**
 * Tenant MCP policy form helpers — MTG-4.1 (#4780) / MTG-4.2 (#4781) / MTG-5.1 (#4785).
 */

import {
  applyCapabilityPreset,
  buildMcpPolicyPutBody,
  defaultFlagsForMode,
  groupToolsByToolset,
  hasMcpPolicyChanges,
  matchCapabilityPreset,
  mcpPolicyFormFromSources,
  MCP_CUSTOM_PRESET_ID,
  patchToolFlag,
  patchToolsetCeiling,
  validateMcpPolicyForm,
  type McpCapabilityPresetDef,
  type McpPolicyFormState,
  type McpPolicyToolRow,
} from '../src/app/ade/dashboard/tenants/mcpPolicyForm';
import type {
  McpToolCatalogItem,
  TenantMcpPolicyResponse,
} from '../src/app/ade/dashboard/tenants/mcpPolicyApi';

const CATALOG: McpToolCatalogItem[] = [
  { id: 'ping', description: 'Health check', toolset: 'health' },
  { id: 'spec.list', description: 'List specs', toolset: 'catalog' },
];

const PRESETS: McpCapabilityPresetDef[] = [
  { id: 'catalog_only', label: 'API Library only', toolsets: ['health', 'catalog'] },
  {
    id: 'search_catalog',
    label: 'Search + API Library',
    toolsets: ['health', 'catalog', 'search'],
  },
  {
    id: 'full_read',
    label: 'Full read',
    toolsets: ['health', 'catalog', 'search', 'document', 'structure'],
  },
];

const WIDE_CATALOG: McpToolCatalogItem[] = [
  { id: 'ping', description: 'Health', toolset: 'health' },
  { id: 'spec.list', description: 'List', toolset: 'catalog' },
  { id: 'spec.search', description: 'Search', toolset: 'search' },
  { id: 'spec.get_openapi', description: 'OpenAPI', toolset: 'document' },
  { id: 'spec.list_operations', description: 'Ops', toolset: 'structure' },
];

function policy(overrides: Partial<TenantMcpPolicyResponse> = {}): TenantMcpPolicyResponse {
  return {
    default_mode: 'all',
    allow_anonymous_mcp: true,
    tools: [],
    updated_at: null,
    updated_by: null,
    ...overrides,
  };
}

function form(overrides: Partial<McpPolicyFormState> = {}): McpPolicyFormState {
  return {
    ...mcpPolicyFormFromSources(policy(), CATALOG),
    ...overrides,
  };
}

describe('defaultFlagsForMode', () => {
  it('treats all and inherit_registry as fully enabled defaults', () => {
    expect(defaultFlagsForMode('all')).toEqual({
      in_ceiling: true,
      default_enabled: true,
      anonymous_enabled: true,
    });
    expect(defaultFlagsForMode('inherit_registry')).toEqual({
      in_ceiling: true,
      default_enabled: true,
      anonymous_enabled: true,
    });
  });

  it('treats explicit missing rows as out of ceiling', () => {
    expect(defaultFlagsForMode('explicit')).toEqual({
      in_ceiling: false,
      default_enabled: false,
      anonymous_enabled: true,
    });
  });
});

describe('mcpPolicyFormFromSources', () => {
  it('fills missing rows from default_mode when policy tools are empty', () => {
    const f = mcpPolicyFormFromSources(policy({ default_mode: 'explicit' }), CATALOG);
    expect(f.tools).toHaveLength(2);
    expect(f.tools[0]).toMatchObject({
      tool_id: 'ping',
      in_ceiling: false,
      default_enabled: false,
      anonymous_enabled: true,
    });
    expect(f.tools[1].tool_id).toBe('spec.list');
  });

  it('prefers stored policy rows over defaults', () => {
    const f = mcpPolicyFormFromSources(
      policy({
        default_mode: 'explicit',
        tools: [
          {
            tool_id: 'ping',
            in_ceiling: true,
            default_enabled: true,
            anonymous_enabled: false,
          },
        ],
      }),
      CATALOG,
    );
    expect(f.tools[0]).toMatchObject({
      tool_id: 'ping',
      in_ceiling: true,
      default_enabled: true,
      anonymous_enabled: false,
      description: 'Health check',
      toolset: 'health',
    });
    expect(f.tools[1]).toMatchObject({
      tool_id: 'spec.list',
      in_ceiling: false,
      default_enabled: false,
    });
  });
});

describe('validateMcpPolicyForm', () => {
  it('accepts a valid form', () => {
    expect(validateMcpPolicyForm(form())).toBeNull();
  });

  it('rejects default_enabled without in_ceiling', () => {
    const bad = form({
      tools: [
        {
          tool_id: 'ping',
          description: 'Health check',
          toolset: 'health',
          in_ceiling: false,
          default_enabled: true,
          anonymous_enabled: true,
        },
      ],
    });
    expect(validateMcpPolicyForm(bad)).toMatch(/default_enabled requires in_ceiling/);
  });

  it('rejects duplicate tool ids', () => {
    const row = {
      tool_id: 'ping',
      description: 'Health check',
      toolset: 'health',
      in_ceiling: true,
      default_enabled: true,
      anonymous_enabled: true,
    };
    expect(validateMcpPolicyForm(form({ tools: [row, { ...row }] }))).toMatch(/Duplicate/);
  });
});

describe('buildMcpPolicyPutBody / hasMcpPolicyChanges / patchToolFlag', () => {
  it('builds a full replace-all PUT body', () => {
    const f = mcpPolicyFormFromSources(
      policy({
        default_mode: 'inherit_registry',
        allow_anonymous_mcp: false,
      }),
      CATALOG,
    );
    expect(buildMcpPolicyPutBody(f)).toEqual({
      default_mode: 'inherit_registry',
      allow_anonymous_mcp: false,
      tools: [
        {
          tool_id: 'ping',
          in_ceiling: true,
          default_enabled: true,
          anonymous_enabled: true,
        },
        {
          tool_id: 'spec.list',
          in_ceiling: true,
          default_enabled: true,
          anonymous_enabled: true,
        },
      ],
    });
  });

  it('detects dirty state', () => {
    const baseline = form();
    const dirty = { ...baseline, allow_anonymous_mcp: false };
    expect(hasMcpPolicyChanges(dirty, baseline)).toBe(true);
    expect(hasMcpPolicyChanges(baseline, baseline)).toBe(false);
  });

  it('clears default_enabled when in_ceiling is turned off', () => {
    const baseline = form({
      tools: [
        {
          tool_id: 'ping',
          description: 'Health check',
          toolset: 'health',
          in_ceiling: true,
          default_enabled: true,
          anonymous_enabled: true,
        },
      ],
    });
    const next = patchToolFlag(baseline, 'ping', 'in_ceiling', false);
    expect(next.tools[0]).toMatchObject({ in_ceiling: false, default_enabled: false });
  });
});

describe('groupToolsByToolset / patchToolsetCeiling', () => {
  const rows: McpPolicyToolRow[] = [
    {
      tool_id: 'spec.list',
      description: 'List specs',
      toolset: 'catalog',
      in_ceiling: true,
      default_enabled: true,
      anonymous_enabled: true,
    },
    {
      tool_id: 'ping',
      description: 'Health check',
      toolset: 'health',
      in_ceiling: true,
      default_enabled: true,
      anonymous_enabled: false,
    },
    {
      tool_id: 'spec.search',
      description: 'Search',
      toolset: 'search',
      in_ceiling: false,
      default_enabled: false,
      anonymous_enabled: true,
    },
  ];

  it('orders known toolsets and reports ceiling state', () => {
    const groups = groupToolsByToolset(rows);
    expect(groups.map((g) => g.toolset)).toEqual(['health', 'catalog', 'search']);
    expect(groups[0].ceilingState).toBe('all');
    expect(groups[2].ceilingState).toBe('none');
  });

  it('reports mixed when only some tools are in ceiling', () => {
    const mixed = groupToolsByToolset([
      { ...rows[1], in_ceiling: true },
      { ...rows[1], tool_id: 'ping2', in_ceiling: false },
    ]);
    expect(mixed[0].ceilingState).toBe('mixed');
    expect(mixed[0].inCeilingCount).toBe(1);
  });

  it('enables or disables every tool in a toolset without touching anonymous', () => {
    const baseline = form({ tools: rows });
    const off = patchToolsetCeiling(baseline, 'catalog', false);
    expect(off.tools.find((t) => t.tool_id === 'spec.list')).toMatchObject({
      in_ceiling: false,
      default_enabled: false,
      anonymous_enabled: true,
    });
    expect(off.tools.find((t) => t.tool_id === 'ping')).toMatchObject({
      in_ceiling: true,
      anonymous_enabled: false,
    });

    const on = patchToolsetCeiling(off, 'search', true);
    expect(on.tools.find((t) => t.tool_id === 'spec.search')).toMatchObject({
      in_ceiling: true,
      default_enabled: true,
      anonymous_enabled: true,
    });
  });
});

describe('applyCapabilityPreset / matchCapabilityPreset', () => {
  function wideForm(enabled: string[]): McpPolicyFormState {
    return applyCapabilityPreset(
      mcpPolicyFormFromSources(
        {
          default_mode: 'explicit',
          allow_anonymous_mcp: true,
          tools: [],
          updated_at: null,
          updated_by: null,
        },
        WIDE_CATALOG,
      ),
      enabled,
    );
  }

  it('applies the catalog_only matrix without touching anonymous flags', () => {
    const baseline = wideForm(['health', 'catalog', 'search', 'document', 'structure']);
    const withAnon = {
      ...baseline,
      tools: baseline.tools.map((t) =>
        t.tool_id === 'ping' ? { ...t, anonymous_enabled: false } : t,
      ),
    };
    const next = applyCapabilityPreset(withAnon, ['health', 'catalog']);
    expect(next.default_mode).toBe('explicit');
    expect(next.allow_anonymous_mcp).toBe(true);
    expect(next.tools.find((t) => t.tool_id === 'ping')).toMatchObject({
      in_ceiling: true,
      default_enabled: true,
      anonymous_enabled: false,
    });
    expect(next.tools.find((t) => t.tool_id === 'spec.list')).toMatchObject({
      in_ceiling: true,
      default_enabled: true,
    });
    expect(next.tools.find((t) => t.tool_id === 'spec.search')).toMatchObject({
      in_ceiling: false,
      default_enabled: false,
    });
    expect(next.tools.find((t) => t.tool_id === 'spec.get_openapi')).toMatchObject({
      in_ceiling: false,
    });
  });

  it('matches named packs and falls back to custom', () => {
    expect(matchCapabilityPreset(wideForm(['health', 'catalog']), PRESETS)).toBe(
      'catalog_only',
    );
    expect(
      matchCapabilityPreset(wideForm(['health', 'catalog', 'search']), PRESETS),
    ).toBe('search_catalog');
    expect(
      matchCapabilityPreset(
        wideForm(['health', 'catalog', 'search', 'document', 'structure']),
        PRESETS,
      ),
    ).toBe('full_read');
    expect(matchCapabilityPreset(wideForm(['catalog']), PRESETS)).toBe(
      MCP_CUSTOM_PRESET_ID,
    );

    const mixed = wideForm(['health', 'catalog']);
    mixed.tools = mixed.tools.map((t) =>
      t.tool_id === 'ping' ? { ...t, in_ceiling: false, default_enabled: false } : t,
    );
    expect(matchCapabilityPreset(mixed, PRESETS)).toBe(MCP_CUSTOM_PRESET_ID);
  });
});
