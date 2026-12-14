/**
 * Saved export presets and auto-export rules that target a removed format (#8016).
 *
 * Apiome removed the data-platform formats (Kafka Connect, dbt, ODCS, Apache Iceberg, Apache Arrow
 * and SQL DDL). apiome-rest marks a preset that still targets one — and every auto-export rule that
 * runs it — `disabled`, with a `disabledReason` naming the format. Against a mocked `fetch` these
 * tests pin what the UI does with that flag: the row shows a **Disabled** badge and the reason, it
 * cannot be applied, opened in the Studio, switched on or subscribed to, and **Edit**, **Delete**,
 * **Turn off** and **Remove** stay.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';

jest.mock('next/navigation', () => ({
  usePathname: () => '/ade/dashboard/export/studio',
  useSearchParams: () => new URLSearchParams('tab=presets'),
}));

import ExportPresetsClient from '@/app/components/ade/export-studio/presets/ExportPresetsClient';
import { ExportPresetPicker } from '@/app/components/ade/export-studio/presets/ExportPresetControls';
import { AutoExportPanel } from '@/app/components/ade/export-studio/presets/AutoExportPanel';
import { StudioAutoExportToggle } from '@/app/components/ade/export-studio/presets/StudioAutoExportToggle';
import {
  DISABLED_REASON_FALLBACK,
  disabledPresetNotice,
  disabledReasonOf,
  type ExportPreset,
} from '@/app/components/ade/export-studio/presets/exportPresetsModel';

/** The sentence apiome-rest sends for a preset that exports to SQL DDL. */
const REASON =
  'Disabled: it exports to SQL DDL (`sql-ddl`), which is no longer supported. Apiome covers APIs only. Edit it to remove that target, or delete it.';

const WAREHOUSE: ExportPreset = {
  id: 'x9', name: 'warehouse-ddl', description: null,
  targets: [{ target: 'openapi', options: null }, { target: 'sql-ddl', options: { dialect: 'postgres' } }],
  deliveryProfileId: null, deliveryProfileName: null,
  disabled: true, disabledReason: REASON,
};
const RELEASE: ExportPreset = {
  id: 'x2', name: 'release-graphql', description: null, targets: [{ target: 'graphql', options: null }],
  deliveryProfileId: null, deliveryProfileName: null,
  disabled: false, disabledReason: null,
};

const DISABLED_RULE = {
  id: 's9', projectId: 'pr1', projectName: 'Orders API', presetId: 'x9', presetName: 'warehouse-ddl',
  haltAt: 'critical', approveLoss: false, active: false, disabled: true, disabledReason: REASON,
};
const LIVE_RULE = {
  id: 's2', projectId: 'pr1', projectName: 'Orders API', presetId: 'x2', presetName: 'release-graphql',
  haltAt: 'critical', approveLoss: false, active: false, disabled: false, disabledReason: null,
};

let calls: { url: string; init?: RequestInit }[] = [];

/**
 * Serve the presets, the auto-export rules and what the screens around them read.
 *
 * @param options `subscriptions` — the rules `/api/export/auto-exports` lists (none by default).
 */
function mockFetch(options: { subscriptions?: unknown[] } = {}) {
  global.fetch = jest.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    const json = (body: unknown, status = 200) =>
      ({ ok: status < 400, status, json: async () => body }) as unknown as Response;
    const path = String(url);
    if (path.startsWith('/api/access/permissions/me')) {
      return json({ success: true, data: { is_admin: false, permissions: ['projects:edit'] } });
    }
    if (path.startsWith('/api/export/delivery-profiles')) return json({ success: true, data: { profiles: [] } });
    if (path.startsWith('/api/projects')) {
      return json({ success: true, projects: [{ id: 'pr1', name: 'Orders API' }, { id: 'pr2', name: 'Payments API' }] });
    }
    if (path.startsWith('/api/export/auto-export-runs')) return json({ success: true, data: { runs: [] } });
    if (path.startsWith('/api/export/auto-exports') && init?.method && init.method !== 'GET') {
      return json({ success: true, data: null });
    }
    if (path.startsWith('/api/export/auto-exports')) {
      return json({ success: true, data: { subscriptions: options.subscriptions ?? [] } });
    }
    if (path.startsWith('/api/export/presets') && init?.method && init.method !== 'GET') {
      return json({ success: true, data: null });
    }
    if (path.startsWith('/api/export/presets')) return json({ success: true, data: { presets: [WAREHOUSE, RELEASE] } });
    return json({ success: false, error: `unmocked ${path}` }, 500);
  }) as unknown as typeof fetch;
}

/** Every request that changed something. */
const writes = () => calls.filter((c) => c.init?.method && c.init.method !== 'GET');

beforeEach(() => {
  calls = [];
});

describe('the helpers', () => {
  it('reads only an explicit disabled: true, and falls back when the server sent no reason', () => {
    expect(disabledReasonOf(WAREHOUSE)).toBe(REASON);
    expect(disabledReasonOf(RELEASE)).toBeNull();
    // A response from a REST build that predates the flag reads as enabled.
    expect(disabledReasonOf({})).toBeNull();
    expect(disabledReasonOf(null)).toBeNull();
    expect(disabledReasonOf({ disabled: false, disabledReason: REASON })).toBeNull();
    expect(disabledReasonOf({ disabled: true, disabledReason: null })).toBe(DISABLED_REASON_FALLBACK);
    expect(disabledReasonOf({ disabled: true, disabledReason: '  ' })).toBe(DISABLED_REASON_FALLBACK);
  });

  it('words the notice a refused apply shows', () => {
    expect(disabledPresetNotice(WAREHOUSE)).toBe(`Did not apply warehouse-ddl. ${REASON}`);
    expect(disabledPresetNotice(RELEASE)).toBeNull();
  });
});

describe('a disabled preset on the Presets tab', () => {
  it('shows the badge and the reason naming the format, and cannot be opened in the Studio', async () => {
    mockFetch();
    render(<ExportPresetsClient />);
    const [warehouse, release] = await screen.findAllByTestId('xprs-preset');

    expect(warehouse).toHaveAttribute('data-disabled', 'true');
    expect(within(warehouse).getByTestId('xprs-preset-disabled')).toHaveTextContent('Disabled');
    const reason = within(warehouse).getByTestId('xprs-preset-disabled-reason');
    expect(reason).toHaveTextContent('SQL DDL');
    expect(reason).toHaveTextContent('sql-ddl');
    expect(reason).toHaveTextContent('no longer supported');

    // Open in Studio is a disabled button — not a link — whose description is the reason.
    const open = within(warehouse).getByTestId('xprs-open-studio');
    expect(open.tagName).toBe('BUTTON');
    expect(open).toBeDisabled();
    expect(open).not.toHaveAttribute('href');
    expect(open).toHaveAccessibleDescription(REASON);
    expect(within(warehouse).queryByRole('link', { name: 'Open in Studio' })).not.toBeInTheDocument();

    // A preset that is not disabled is untouched.
    expect(release).not.toHaveAttribute('data-disabled');
    expect(within(release).queryByTestId('xprs-preset-disabled')).not.toBeInTheDocument();
    expect(within(release).getByTestId('xprs-open-studio')).toHaveAttribute('href', '/ade/dashboard/export/studio?preset=x2');
  });

  it('keeps Edit and Delete, so the target can be removed or the preset dropped', async () => {
    mockFetch();
    render(<ExportPresetsClient />);
    const [warehouse] = await screen.findAllByTestId('xprs-preset');
    await waitFor(() => expect(within(warehouse).getByRole('button', { name: 'Edit' })).toBeEnabled());
    fireEvent.click(within(warehouse).getByRole('button', { name: 'Edit' }));
    expect(await screen.findByRole('heading', { name: 'Edit warehouse-ddl' })).toBeInTheDocument();
    expect(screen.getAllByTestId('xprs-target-row')).toHaveLength(2);

    fireEvent.click(within(warehouse).getByRole('button', { name: 'Delete' }));
    fireEvent.click(within(warehouse).getByRole('button', { name: 'Delete warehouse-ddl' }));
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'DELETE' && c.url.endsWith('/x9'))).toBe(true));
  });
});

describe('a disabled preset in Apply a preset', () => {
  it('is listed as disabled, shows the reason once chosen, and cannot be applied', async () => {
    mockFetch();
    const onApply = jest.fn();
    render(<ExportPresetPicker onApply={onApply} manageHref="/ade/dashboard/export/studio?tab=presets" />);
    const select = await screen.findByLabelText('Export preset');
    expect(screen.getByRole('option', { name: 'warehouse-ddl (disabled)' })).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'release-graphql' })).toBeInTheDocument();

    fireEvent.change(select, { target: { value: 'x9' } });
    const reason = screen.getByTestId('export-preset-picker-disabled');
    expect(reason).toHaveTextContent('SQL DDL');
    const apply = screen.getByRole('button', { name: 'Apply' });
    expect(apply).toBeDisabled();
    expect(apply).toHaveAccessibleDescription(REASON);
    fireEvent.click(apply);
    expect(onApply).not.toHaveBeenCalled();

    // Choosing a supported preset clears the reason and applies as before.
    fireEvent.change(select, { target: { value: 'x2' } });
    expect(screen.queryByTestId('export-preset-picker-disabled')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(onApply).toHaveBeenCalledWith(RELEASE);
  });
});

describe('a disabled auto-export rule', () => {
  it('shows the badge and the reason naming the format, cannot be turned on, and can be removed', async () => {
    mockFetch({ subscriptions: [DISABLED_RULE, LIVE_RULE] });
    render(<AutoExportPanel scope={{ kind: 'project', projectId: 'pr1' }} canEdit />);
    const [disabled, live] = await screen.findAllByTestId('auto-export-subscription');

    expect(disabled).toHaveAttribute('data-disabled', 'true');
    expect(within(disabled).getByTestId('auto-export-subscription-disabled')).toHaveTextContent('Disabled');
    const reason = within(disabled).getByTestId('auto-export-subscription-disabled-reason');
    expect(reason).toHaveTextContent('SQL DDL');
    expect(reason).toHaveTextContent('no longer supported');

    const turnOn = within(disabled).getByRole('button', { name: 'Turn on' });
    expect(turnOn).toBeDisabled();
    expect(turnOn).toHaveAccessibleDescription(REASON);
    fireEvent.click(turnOn);
    expect(writes()).toHaveLength(0);

    // The rule beside it, on a supported preset, still turns on.
    expect(live).not.toHaveAttribute('data-disabled');
    expect(within(live).queryByTestId('auto-export-subscription-disabled')).not.toBeInTheDocument();
    expect(within(live).getByRole('button', { name: 'Turn on' })).toBeEnabled();

    fireEvent.click(within(disabled).getByRole('button', { name: 'Remove' }));
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'DELETE' && c.url.endsWith('/s9'))).toBe(true));
  });

  it('can still be turned off while it is on', async () => {
    mockFetch({ subscriptions: [{ ...DISABLED_RULE, active: true }] });
    render(<AutoExportPanel scope={{ kind: 'project', projectId: 'pr1' }} canEdit />);
    const rule = await screen.findByTestId('auto-export-subscription');
    expect(within(rule).getByTestId('auto-export-subscription-disabled')).toBeInTheDocument();
    fireEvent.click(within(rule).getByRole('button', { name: 'Turn off' }));
    await waitFor(() => expect(calls.some((c) => c.init?.method === 'PATCH')).toBe(true));
    expect(JSON.parse(String(calls.find((c) => c.init?.method === 'PATCH')!.init!.body))).toEqual({ active: false });
  });

  it('adds no rule for a disabled preset chosen on a project', async () => {
    mockFetch();
    render(<AutoExportPanel scope={{ kind: 'project', projectId: 'pr1' }} canEdit />);
    await screen.findByRole('option', { name: 'warehouse-ddl (disabled)' });
    fireEvent.change(screen.getByLabelText('Export preset'), { target: { value: 'x9' } });
    expect(screen.getByTestId('auto-export-add-disabled-reason')).toHaveTextContent('SQL DDL');
    const add = screen.getByTestId('auto-export-add-button');
    expect(add).toBeDisabled();
    expect(add).toHaveAccessibleDescription(REASON);
    fireEvent.click(add);
    expect(writes()).toHaveLength(0);

    fireEvent.change(screen.getByLabelText('Export preset'), { target: { value: 'x2' } });
    expect(screen.queryByTestId('auto-export-add-disabled-reason')).not.toBeInTheDocument();
    expect(screen.getByTestId('auto-export-add-button')).toBeEnabled();
  });

  it('adds no project to a disabled preset on the Presets tab', async () => {
    mockFetch();
    render(<AutoExportPanel scope={{ kind: 'preset', preset: WAREHOUSE }} canEdit />);
    await screen.findByRole('option', { name: 'Payments API' });
    expect(screen.getByTestId('auto-export-add-disabled-reason')).toHaveTextContent('SQL DDL');
    fireEvent.change(screen.getByLabelText('Project'), { target: { value: 'pr2' } });
    const add = screen.getByTestId('auto-export-add-button');
    expect(add).toBeDisabled();
    fireEvent.click(add);
    expect(writes()).toHaveLength(0);
  });
});

describe('the Studio toggle for a disabled preset', () => {
  it('shows the reason and cannot be ticked', async () => {
    mockFetch();
    render(<StudioAutoExportToggle projectId="pr1" preset={WAREHOUSE} presetsHref="/ade/dashboard/export/studio?tab=presets" />);
    await waitFor(() => expect(calls.some((c) => c.url.startsWith('/api/export/auto-exports'))).toBe(true));
    expect(await screen.findByTestId('studio-auto-export-disabled-reason')).toHaveTextContent('SQL DDL');
    const toggle = screen.getByTestId('studio-auto-export-toggle');
    expect(toggle).toBeDisabled();
    expect(toggle).not.toBeChecked();
    expect(toggle).toHaveAccessibleDescription(REASON);
    expect(writes()).toHaveLength(0);
  });
});
