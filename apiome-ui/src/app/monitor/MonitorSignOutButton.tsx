'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { LogOut } from 'lucide-react';

/**
 * Sign out of the monitor site (OPS-1.26, #8383): `DELETE /api/monitor/auth`, then show the
 * password screen again. The session is refused from that moment on, on the server.
 *
 * @returns The sign-out button.
 */
export default function MonitorSignOutButton() {
  const [busy, setBusy] = useState(false);
  const router = useRouter();

  /** End the session and reload the gate. */
  const signOut = async () => {
    setBusy(true);
    try {
      await fetch('/api/monitor/auth', { method: 'DELETE' });
    } finally {
      setBusy(false);
      router.refresh();
    }
  };

  return (
    <button
      type="button"
      onClick={signOut}
      disabled={busy}
      title={busy ? 'Signing out…' : undefined}
      className="inline-flex items-center gap-2 px-3 py-1.5 text-sm text-fg-muted hover:text-fg border border-border rounded-md disabled:opacity-50"
    >
      <LogOut className="w-4 h-4" />
      Sign out
    </button>
  );
}
