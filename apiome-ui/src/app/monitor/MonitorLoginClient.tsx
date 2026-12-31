'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Activity, AlertCircle, Lock } from 'lucide-react';
import { BrandMark } from '@/app/components/brand';

/**
 * The monitor site's password screen (OPS-1.26, #8383).
 *
 * The admin console's sign-in screen (`src/app/admin/AdminLoginClient.tsx`) with one password
 * field, posting to `/api/monitor/auth`. On success the page reloads and the gate in
 * `layout.tsx` lets it through.
 *
 * @returns The sign-in form.
 */
export default function MonitorLoginClient() {
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const router = useRouter();

  /**
   * Send the password; show the server's message when it is refused.
   *
   * @param e The form's submit event.
   */
  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setIsLoading(true);
    try {
      const response = await fetch('/api/monitor/auth', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password }),
      });
      if (response.ok) {
        router.refresh();
      } else {
        const data = await response.json().catch(() => ({}));
        setError(data.error || 'Sign-in failed');
        setPassword('');
      }
    } catch (err) {
      setError('An unexpected error occurred. Please try again.');
      console.error('Monitor sign-in error:', err);
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div
      className="min-h-screen bg-canvas flex items-center justify-center p-4"
      data-testid="monitor-sign-in"
    >
      <div className="w-full max-w-md">
        <div className="bg-surface rounded-lg shadow-2xl p-8 border border-border">
          <div className="text-center mb-8">
            <div className="inline-flex items-center justify-center mb-4">
              <BrandMark variant="glyph" size={44} />
            </div>
            <h1 className="text-3xl font-bold text-fg mb-2">Monitor</h1>
            <p className="text-fg-muted text-sm">Apiome Operations and Adoption dashboards</p>
          </div>

          {error && (
            <div
              role="alert"
              className="mb-6 p-4 bg-danger-soft border border-danger rounded-lg flex items-start gap-3"
            >
              <AlertCircle className="w-5 h-5 text-danger-fg flex-shrink-0 mt-0.5" />
              <div>
                <h3 className="text-danger-fg font-semibold text-sm mb-1">Sign-in failed</h3>
                <p className="text-danger-fg text-sm">{error}</p>
              </div>
            </div>
          )}

          <form onSubmit={handleSubmit}>
            <div className="mb-6">
              <label htmlFor="password" className="block text-sm font-medium text-fg mb-2">
                Monitor password
              </label>
              <div className="relative">
                <Lock className="absolute left-3 top-1/2 transform -translate-y-1/2 w-5 h-5 text-fg-subtle" />
                <input
                  id="password"
                  type="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full pl-10 pr-4 py-3 bg-subtle border border-border rounded-lg text-fg placeholder:text-fg-faint focus:outline-none focus:ring-2 focus:ring-accent focus:border-transparent"
                  placeholder="Enter the monitor password"
                  autoComplete="current-password"
                  required
                  disabled={isLoading}
                  autoFocus
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={isLoading || !password}
              title={isLoading ? 'Signing in…' : !password ? 'Enter the monitor password first' : undefined}
              className="w-full py-3 px-4 bg-accent hover:bg-accent-hover disabled:opacity-50 disabled:cursor-not-allowed text-fg-on-accent font-semibold rounded-lg transition-colors duration-[var(--dur-base)] flex items-center justify-center gap-2"
            >
              <Activity className="w-5 h-5" />
              {isLoading ? 'Signing in…' : 'Open the monitor'}
            </button>
          </form>

          <div className="mt-6 p-4 bg-subtle border border-border rounded-lg">
            <p className="text-fg-muted text-xs text-center">
              Read-only. This password does not open the admin console.
            </p>
          </div>
        </div>

        <div className="mt-6 text-center">
          <Link href="/" className="text-fg-muted hover:text-fg text-sm transition-colors">
            ← Back to Apiome
          </Link>
        </div>
      </div>
    </div>
  );
}
