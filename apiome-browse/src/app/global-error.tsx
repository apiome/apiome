'use client';

import { useEffect } from 'react';
import './globals.css';
import { ErrorPanel } from './components/ErrorPanel';

/**
 * The error page for a failure in the root layout itself, which `error.tsx` cannot catch
 * (RCB-30, #7609). It replaces the layout, so it renders its own document.
 */
export default function GlobalError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  useEffect(() => {
    console.error('[browse] layout error:', error.digest ?? error.message);
  }, [error]);

  return (
    <html lang="en">
      <body className="antialiased">
        <title>Something went wrong · Apiome Browse</title>
        <ErrorPanel
          title="The API Library could not be loaded."
          body="It is temporarily unavailable. Try again in a moment."
          onRetry={reset}
        />
      </body>
    </html>
  );
}
