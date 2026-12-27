// @vitest-environment jsdom
/**
 * Feedback actions when the network fails (RCB-20, #7599): a rejected `fetch` (offline, proxy reset)
 * shows the panel's error, frees the buttons and keeps what the reader typed, so they can try again.
 */

import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// The reader is signed in; who they are is not what these tests are about.
vi.mock('../components/ReaderProvider', () => ({ useReaderEmail: () => 'ada@example.com' }));

import { feedbackErrorCopy, type FeedbackThread } from '../../../lib/portal/feedback';
import { FeedbackPanel } from '../tenant/[tenantSlug]/[projectSlug]/[versionSlug]/FeedbackPanel';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** What the panel says when a request never got an answer. */
const NETWORK_ERROR = feedbackErrorCopy(0, null);

/** A thread of the reader's, as the list and every action return it. */
const thread = (status: FeedbackThread['status']): FeedbackThread => ({
  id: '00000000-0000-4000-8000-000000000001',
  target: 'version',
  status,
  created_at: '2026-12-01T10:00:00Z',
  last_activity_at: '2026-12-01T10:00:00Z',
  comments: [{ id: 'c1', body: 'The 404 has no schema.', from_team: false, created_at: '2026-12-01T10:00:00Z' }],
});

let container: HTMLDivElement;
let root: Root;
/** What the next `POST` does; the list load (`GET`) always answers. */
let post: () => Promise<Response>;

/** Mount the panel with a list of one thread of the given status. */
async function open(status: FeedbackThread['status'] = 'open') {
  vi.stubGlobal('fetch', (_url: string, init?: RequestInit) =>
    init?.method === 'POST' ? post() : Promise.resolve(Response.json({ threads: [thread(status)] }))
  );
  await act(async () =>
    root.render(
      <FeedbackPanel tenantSlug="acme" projectSlug="payments" versionSlug="2.0.0" tenantName="Acme" spec={null} />
    )
  );
}

beforeEach(() => {
  post = () => Promise.reject(new TypeError('Failed to fetch'));
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
  container.remove();
  vi.unstubAllGlobals();
});

const field = <T extends HTMLInputElement | HTMLTextAreaElement>(selector: string) =>
  container.querySelector<T>(selector)!;

const message = () => field<HTMLTextAreaElement>('#feedback-message');
const reply = () => field<HTMLInputElement>('.feedback-reply input');
const alertText = () => container.querySelector('[role="alert"]')?.textContent;

/** The button labelled `label`. */
function button(label: string): HTMLButtonElement {
  const found = [...container.querySelectorAll('button')].find((b) => b.textContent === label);
  if (!found) throw new Error(`no button ${label}`);
  return found;
}

const click = (label: string) => act(async () => button(label).click());

/** Type into a field the way React notices it. */
const type = (element: HTMLInputElement | HTMLTextAreaElement, value: string) =>
  act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(element), 'value')!.set!.call(element, value);
    element.dispatchEvent(new Event('input', { bubbles: true }));
  });

describe('sending feedback when the network fails', () => {
  beforeEach(async () => {
    await open();
    await type(message(), 'The example is out of date.');
    await click('Send feedback');
  });

  it('shows the error and keeps the draft', () => {
    expect(alertText()).toBe(NETWORK_ERROR);
    expect(message().value).toBe('The example is out of date.');
  });

  it('frees the button, and the next try goes through', async () => {
    expect(button('Send feedback').disabled).toBe(false);
    post = () => Promise.resolve(Response.json({ ...thread('open'), id: 'second' }));
    await click('Send feedback');
    expect(alertText()).toBeUndefined();
    expect(message().value).toBe('');
    expect(container.querySelectorAll('[data-testid="feedback-thread"]')).toHaveLength(2);
  });
});

describe('a thread action when the network fails', () => {
  it('keeps the reply, shows the error and frees both buttons', async () => {
    await open();
    await type(reply(), 'Any news?');
    await click('Reply');
    expect(alertText()).toBe(NETWORK_ERROR);
    expect(reply().value).toBe('Any news?');
    expect(button('Reply').disabled).toBe(false);
    expect(button('Resolve').disabled).toBe(false);
  });

  it.each([
    ['open', 'Resolve'],
    ['resolved', 'Reopen'],
  ] as const)('frees the button when a %s thread fails to %s', async (status, label) => {
    await open(status);
    await click(label);
    expect(alertText()).toBe(NETWORK_ERROR);
    expect(button(label).disabled).toBe(false);
  });
});

describe('an answer that cannot be read', () => {
  // A proxy that answers 200 with its own page: the request succeeded, reading it throws.
  beforeEach(() => {
    post = () => Promise.resolve(new Response('<html>Bad gateway</html>', { status: 200 }));
  });

  it('is an error too, for a new message', async () => {
    await open();
    await type(message(), 'Hello');
    await click('Send feedback');
    expect(alertText()).toBe(NETWORK_ERROR);
    expect(message().value).toBe('Hello');
    expect(button('Send feedback').disabled).toBe(false);
  });

  it('is an error too, for a reply', async () => {
    await open();
    await type(reply(), 'Hello');
    await click('Reply');
    expect(alertText()).toBe(NETWORK_ERROR);
    expect(reply().value).toBe('Hello');
    expect(button('Reply').disabled).toBe(false);
  });
});
