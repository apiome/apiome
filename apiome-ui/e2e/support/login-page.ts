import type { Page } from '@playwright/test';

/**
 * Open `/login` and wait until React runs it.
 *
 * Suites that need the real `globals.css` without a session load `/login` and replace its body with
 * a fixture. The network can be idle before React has taken over the server's HTML, on a busy machine
 * above all. React then finds the fixture instead of its page and draws the login page over it.
 *
 * @param page The page to load it into.
 */
export async function openLoginPage(page: Page): Promise<void> {
  await page.goto('/login');
  await page.waitForLoadState('networkidle');
  await page.waitForFunction(() => {
    // React's own marks: the root it was started on, and one on every element it has taken over.
    // No named function in here: tsx, which runs the docs screenshots, wraps one in a helper the page lacks.
    const rootMark = Object.keys(document).find((key) => key.startsWith('__reactContainer$'));
    const form = document.querySelector('form');
    if (!rootMark || !form || !Object.keys(form).some((key) => key.startsWith('__reactFiber$'))) return false;
    const { stateNode } = (document as unknown as Record<string, { stateNode: HydrationRoot }>)[rootMark];
    return stateNode.current.memoizedState?.isDehydrated === false;
  });
  // What React had already begun is on the page two frames later.
  await page.evaluate(
    () => new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())))
  );
}

/** The part of React's root that says whether it still has to take over the server's HTML. */
interface HydrationRoot {
  current: { memoizedState: { isDehydrated?: boolean } | null };
}
