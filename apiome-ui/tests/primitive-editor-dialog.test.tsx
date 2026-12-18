/**
 * The create / edit primitive dialog never rewrites what its form cannot show (RCU-70, #7874).
 *
 * The reported path, end to end: open Edit on a type whose schema has keys the form does not
 * model, change only the description, press Update. Before the fix the PUT carried the form's
 * reconstruction (`properties: {}`, no `required`); these pin that it carries the stored schema.
 */

import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

jest.mock('@monaco-editor/react', () => ({
  __esModule: true,
  default: (props: { value?: string; onChange?: (value: string) => void }) => (
    <textarea
      data-testid="advanced-json-editor"
      value={props.value ?? ''}
      onChange={(event) => props.onChange?.(event.target.value)}
    />
  ),
}));

import PrimitiveEditorDialog from '../src/app/ade/dashboard/primitives/PrimitiveEditorDialog';

const ORDER_SCHEMA = {
  type: 'object',
  title: 'Order',
  properties: { id: { type: 'string' }, lines: { type: 'array', items: { $ref: '#/$defs/line' } } },
  required: ['id'],
  'x-owner': 'billing',
};

/** A stored primitive, as the page hands it to the dialog. */
function primitive(schema: Record<string, unknown>, overrides: Record<string, unknown> = {}) {
  return {
    id: 'prim-1',
    name: 'Order',
    description: 'An order',
    category: 'object',
    schema,
    tags: ['billing'],
    is_system: false,
    ...overrides,
  };
}

function renderDialog(editing: ReturnType<typeof primitive> | null) {
  const props = { onClose: jest.fn(), onSave: jest.fn(), onMessage: jest.fn() };
  render(<PrimitiveEditorDialog primitive={editing} {...props} />);
  return props;
}

/** The parsed body of the save request. */
function savedBody(): { schema: Record<string, unknown>; description: string | null; name: string } {
  const call = (global.fetch as jest.Mock).mock.calls.find(([, init]) => init?.method);
  expect(call).toBeTruthy();
  return JSON.parse(call[1].body as string);
}

const tab = (name: string) => screen.getByRole('tab', { name });
const editor = () => screen.findByTestId('advanced-json-editor') as Promise<HTMLTextAreaElement>;

beforeEach(() => {
  (global as { fetch: unknown }).fetch = jest.fn(async () => ({
    ok: true,
    json: async () => ({ success: true }),
  }));
});

describe('a schema the form cannot represent', () => {
  it('opens in Advanced JSON on the stored schema, not on the form’s reading of it', async () => {
    renderDialog(primitive(ORDER_SCHEMA));

    expect(tab('Advanced JSON')).toHaveAttribute('aria-selected', 'true');
    expect(JSON.parse((await editor()).value)).toEqual(ORDER_SCHEMA);
  });

  it('saves the stored schema untouched when only the description is changed', async () => {
    const props = renderDialog(primitive(ORDER_SCHEMA));

    fireEvent.click(tab('Form'));
    expect(screen.getByTestId('primitive-form-locked')).toHaveTextContent('title, properties, required, x-owner');
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'A customer order' } });
    fireEvent.click(screen.getByRole('button', { name: 'Update' }));

    await waitFor(() => expect(props.onSave).toHaveBeenCalled());
    const body = savedBody();
    expect(body.schema).toEqual(ORDER_SCHEMA);
    expect(body.description).toBe('A customer order');
  });

  it('makes the form’s schema fields read-only and leaves name, description and tags editable', () => {
    renderDialog(primitive(ORDER_SCHEMA));
    fireEvent.click(tab('Form'));

    expect(screen.getByLabelText('Min properties')).toBeDisabled();
    expect(screen.getByLabelText('Allow additional properties')).toBeDisabled();
    expect(screen.getByLabelText('Nullable (allows null value)')).toBeDisabled();
    expect(screen.getByLabelText('Default value')).toBeDisabled();
    expect(screen.getByLabelText(/^Name/)).toBeEnabled();
    expect(screen.getByLabelText('Description')).toBeEnabled();
    expect(screen.getByLabelText('Tags')).toBeEnabled();
    // The preview shows the stored schema, not a reconstruction.
    expect(JSON.parse(screen.getByTestId('primitive-schema-preview').textContent ?? '')).toEqual(ORDER_SCHEMA);
  });

  it('saves what was typed in Advanced', async () => {
    const props = renderDialog(primitive(ORDER_SCHEMA));
    const edited = { ...ORDER_SCHEMA, required: ['id', 'lines'] };

    fireEvent.change(await editor(), { target: { value: JSON.stringify(edited) } });
    fireEvent.click(screen.getByRole('button', { name: 'Update' }));

    await waitFor(() => expect(props.onSave).toHaveBeenCalled());
    expect(savedBody().schema).toEqual(edited);
  });
});

describe('a schema the form can represent', () => {
  const EMAIL = { type: 'string', format: 'email', maxLength: 254 };

  it('opens on the form, with its fields editable', () => {
    renderDialog(primitive(EMAIL, { category: 'string', name: 'Email' }));

    expect(tab('Form')).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByTestId('primitive-form-locked')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Max length')).toBeEnabled();
    expect(screen.getByLabelText('Max length')).toHaveValue(254);
  });

  it('shows the stored schema in Advanced without rewriting it', async () => {
    renderDialog(primitive(EMAIL, { category: 'string', name: 'Email' }));

    fireEvent.click(tab('Advanced JSON'));
    expect(JSON.parse((await editor()).value)).toEqual(EMAIL);
  });

  it('writes a form change on top of the stored schema', async () => {
    const props = renderDialog(primitive(EMAIL, { category: 'string', name: 'Email' }));

    fireEvent.change(screen.getByLabelText('Max length'), { target: { value: '320' } });
    fireEvent.click(screen.getByRole('button', { name: 'Update' }));

    await waitFor(() => expect(props.onSave).toHaveBeenCalled());
    expect(savedBody().schema).toEqual({ type: 'string', format: 'email', maxLength: 320 });
  });

  it('keeps an edit made in Advanced when switching back to the form', async () => {
    const props = renderDialog(primitive(EMAIL, { category: 'string', name: 'Email' }));

    fireEvent.click(tab('Advanced JSON'));
    fireEvent.change(await editor(), {
      target: { value: JSON.stringify({ type: 'string', format: 'email', maxLength: 100 }) },
    });
    fireEvent.click(tab('Form'));

    expect(tab('Form')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByLabelText('Max length')).toHaveValue(100);

    fireEvent.click(screen.getByRole('button', { name: 'Update' }));
    await waitFor(() => expect(props.onSave).toHaveBeenCalled());
    expect(savedBody().schema).toEqual({ type: 'string', format: 'email', maxLength: 100 });
  });

  it('locks the form when Advanced adds a key it cannot represent, and keeps that key', async () => {
    const props = renderDialog(primitive(EMAIL, { category: 'string', name: 'Email' }));
    const edited = { ...EMAIL, title: 'Email address' };

    fireEvent.click(tab('Advanced JSON'));
    fireEvent.change(await editor(), { target: { value: JSON.stringify(edited) } });
    fireEvent.click(tab('Form'));

    expect(screen.getByTestId('primitive-form-locked')).toHaveTextContent('title');
    fireEvent.click(screen.getByRole('button', { name: 'Update' }));
    await waitFor(() => expect(props.onSave).toHaveBeenCalled());
    expect(savedBody().schema).toEqual(edited);
  });

  it('stays in Advanced when the JSON is invalid, instead of discarding it', async () => {
    renderDialog(primitive(EMAIL, { category: 'string', name: 'Email' }));

    fireEvent.click(tab('Advanced JSON'));
    fireEvent.change(await editor(), { target: { value: '{ "type": ' } });
    fireEvent.click(tab('Form'));

    expect(tab('Advanced JSON')).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('Fix the JSON Schema before switching to the form')).toBeInTheDocument();
    expect((await editor()).value).toBe('{ "type": ');
  });
});

describe('creating a primitive', () => {
  it('builds the schema from the form', async () => {
    const props = renderDialog(null);

    fireEvent.change(screen.getByLabelText(/^Name/), { target: { value: 'Slug' } });
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'A URL slug' } });
    fireEvent.change(screen.getByLabelText('Pattern (Regex)'), { target: { value: '^[a-z-]+$' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create' }));

    await waitFor(() => expect(props.onSave).toHaveBeenCalled());
    expect(savedBody().schema).toEqual({ type: 'string', description: 'A URL slug', pattern: '^[a-z-]+$' });
  });
});

describe('dismissal', () => {
  it('ignores Escape while a save is in flight', async () => {
    let finish: (value: unknown) => void = () => {};
    (global.fetch as jest.Mock).mockImplementation(
      () => new Promise((resolve) => { finish = resolve; }),
    );
    const props = renderDialog(primitive({ type: 'string' }, { category: 'string' }));

    fireEvent.click(screen.getByRole('button', { name: 'Update' }));
    await screen.findByRole('button', { name: 'Saving…' });
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    expect(props.onClose).not.toHaveBeenCalled();

    finish({ ok: true, json: async () => ({ success: true }) });
    await waitFor(() => expect(props.onSave).toHaveBeenCalled());
  });
});
