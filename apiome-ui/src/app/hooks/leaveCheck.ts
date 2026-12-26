/**
 * The shared "can the reader leave this screen?" check (RCU-62, #7866).
 *
 * `useUnsavedChangesGuard` can see a link click and the browser's Back, but not a `router.push`
 * made by a component that knows nothing about the form: the shortcut host, the command palette.
 * Every dirty guard therefore registers here, and whoever moves the reader from code asks here
 * first:
 *
 * - {@link guardedPush} — go to a route, asking first when the screen is dirty;
 * - {@link requestLeave} — any other move that would drop the draft (closing the drawer it is in);
 * - {@link leaveTo} — go to a route *without* asking, for a move that follows a save or a delete.
 *
 * Only one guard answers: when two dirty guards are mounted together, the one that became dirty
 * last owns the question.
 */

import {
  isUnsavedGuardSentinel,
  leavingDestination,
  removeUnsavedGuardSentinel,
} from './unsavedChangesNavigation';

/** A move waiting on the reader's answer. */
export type PendingLeave =
  { kind: 'link'; href: string } | { kind: 'back' } | { kind: 'custom'; proceed: () => void };

/** A dirty screen's guard. */
export interface LeaveGuard {
  /** Put the question for this move to the reader. */
  ask: (move: PendingLeave) => void;
}

/** The part of the App Router's router this module uses. */
export interface PushRouter {
  /** Navigate to a route. */
  push: (href: string) => void;
}

/** The dirty guards currently mounted, newest last. */
const activeGuards: LeaveGuard[] = [];

/**
 * The guard that answers right now.
 *
 * @returns The most recently activated guard, or `undefined` when nothing on screen is dirty.
 */
export function currentLeaveGuard(): LeaveGuard | undefined {
  return activeGuards[activeGuards.length - 1];
}

/**
 * Register a guard for as long as its screen is dirty.
 *
 * @param guard The guard.
 * @returns The unregister function.
 */
export function registerLeaveGuard(guard: LeaveGuard): () => void {
  activeGuards.push(guard);
  return () => {
    const index = activeGuards.indexOf(guard);
    if (index >= 0) activeGuards.splice(index, 1);
  };
}

/**
 * Make a move that would drop a draft on screen, asking first when there is one.
 *
 * @param proceed Runs at once when nothing is dirty; after Save or Discard otherwise; never on
 *   Cancel.
 */
export function requestLeave(proceed: () => void): void {
  const guard = currentLeaveGuard();
  if (guard) guard.ask({ kind: 'custom', proceed });
  else proceed();
}

/**
 * Go to a route without asking.
 *
 * For the guard's own departures, and for a screen whose work has just been saved or deleted.
 * The guard's extra history entry is taken off first, so Back from the destination does not land
 * on a duplicate of the screen that was left.
 *
 * @param router The App Router's router.
 * @param href Where to go.
 */
export function leaveTo(router: PushRouter, href: string): void {
  if (!isUnsavedGuardSentinel(window.history.state)) {
    router.push(href);
    return;
  }
  void removeUnsavedGuardSentinel().then(() => router.push(href));
}

/**
 * Go to a route, asking first when the screen holds unsaved work.
 *
 * Use it in place of `router.push` wherever the caller cannot know whether something on the
 * screen is dirty. A destination that is the current page (or only another hash on it) loses
 * nothing, so it never asks; one on another origin leaves the document, which `beforeunload`
 * already covers.
 *
 * @param router The App Router's router.
 * @param href Where to go.
 */
export function guardedPush(router: PushRouter, href: string): void {
  const guard = currentLeaveGuard();
  if (!guard) {
    leaveTo(router, href);
    return;
  }
  const destination = leavingDestination(href);
  if (destination === null) router.push(href);
  else guard.ask({ kind: 'link', href: destination });
}
