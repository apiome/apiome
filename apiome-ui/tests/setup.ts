/**
 * Test Setup
 *
 * This file runs before all tests and sets up the testing environment
 */

// Import React Testing Library setup
import '@testing-library/jest-dom';
import { expect, jest } from '@jest/globals';

/*
 * The signed-out session stub, for component tests only (RCU-67, #7871).
 *
 * A component test (`*.test.tsx`) renders screens whose server imports reach
 * `lib/auth/server-session`; it gets `tests/__mocks__/server-session.ts` (`getAuthSession`
 * resolves `null`) unless it mocks the module itself. A server test (`*.test.ts`) gets the real
 * module, so a guard, an action or a route that reads the session must say which session it runs
 * as — `jest.mock('../lib/auth/server-session', () => ({ getAuthSession: jest.fn() }))` — instead of
 * silently running signed out.
 */
if (expect.getState().testPath?.endsWith('.tsx')) {
  jest.mock('../lib/auth/server-session', () => jest.requireActual('./__mocks__/server-session'));
}
import { configure } from '@testing-library/react';

// The self-hosted CI runner is about ten times slower than a developer machine, so Testing Library's
// default 1 s for `findBy…` / `waitFor` fails screens that render fine (MVP launch, B3). Five seconds
// only changes how long a wait that is going to fail takes; passing waits return as soon as they pass.
configure({ asyncUtilTimeout: 5000 });
import { webcrypto } from 'node:crypto';
import { TextEncoder, TextDecoder } from 'util';

// Polyfill TextEncoder/TextDecoder for jsdom environment
// Required for pg library and other Node.js modules
global.TextEncoder = TextEncoder;
global.TextDecoder = TextDecoder as any;

// jsdom's default `globalThis.crypto` may lack `subtle` (or live on `window` only); align with browsers (#526)
const g = globalThis as typeof globalThis & { crypto?: Crypto };
if (!g.crypto?.subtle) {
  Object.defineProperty(g, 'crypto', {
    value: webcrypto as unknown as Crypto,
    configurable: true,
    enumerable: true,
    writable: true,
  });
}

/*
 * jsdom implements neither the Pointer Events capture API, `ResizeObserver`,
 * nor `scrollIntoView`. Radix primitives and cmdk call all three during normal
 * open/close behavior, so without these any test that opens a Select, a Dialog
 * or the command palette throws instead of failing on its actual assertion
 * (UXE-1.2). Each is installed only when missing, so a future jsdom that
 * supplies them wins.
 */
const elementPrototype = globalThis.Element?.prototype as
  | (Element & Record<string, unknown>)
  | undefined;

if (elementPrototype) {
  if (!elementPrototype.hasPointerCapture) {
    elementPrototype.hasPointerCapture = () => false;
  }
  if (!elementPrototype.setPointerCapture) {
    elementPrototype.setPointerCapture = () => undefined;
  }
  if (!elementPrototype.releasePointerCapture) {
    elementPrototype.releasePointerCapture = () => undefined;
  }
  if (!elementPrototype.scrollIntoView) {
    elementPrototype.scrollIntoView = () => undefined;
  }
}

if (!(globalThis as { ResizeObserver?: unknown }).ResizeObserver) {
  (globalThis as { ResizeObserver?: unknown }).ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}

// Extend Jest matchers
expect.extend({
  toBeValidSchema(received: any) {
    const pass = received && typeof received === 'object' && received.type;
    return {
      pass,
      message: () => pass
        ? `Expected schema not to be valid`
        : `Expected schema to be valid (must have a 'type' property)`,
    };
  },
});

// Set longer timeout for integration tests
jest.setTimeout(30000);

// Suppress console logs during tests (optional)
if (process.env.SUPPRESS_LOGS === 'true') {
  global.console = {
    ...console,
    log: jest.fn(),
    debug: jest.fn(),
    info: jest.fn(),
    warn: jest.fn(),
    error: jest.fn(),
  };
}

// Ensure test environment variables are set
process.env.NODE_ENV = 'test';
process.env.TEST_POSTGRES_DB = process.env.TEST_POSTGRES_DB || 'apiome_test';

console.log('Test environment initialized');
console.log(`Test database: ${process.env.TEST_POSTGRES_DB}`);

