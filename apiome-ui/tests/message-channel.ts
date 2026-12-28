/**
 * jsdom has no `MessageChannel`, which every browser has and `diff` 10 needs to run a diff in the
 * background. Call this from `beforeAll`, not at import: React's scheduler picks its timer when it
 * loads, and must not find the Node class, whose open port would keep Jest running.
 */
import { MessageChannel as NodeMessageChannel } from 'node:worker_threads';

export function installMessageChannel(): void {
  if (typeof globalThis.MessageChannel === 'undefined') {
    Object.defineProperty(globalThis, 'MessageChannel', { value: NodeMessageChannel, configurable: true, writable: true });
  }
}
