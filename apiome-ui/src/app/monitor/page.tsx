import MonitorSignOutButton from './MonitorSignOutButton';

/**
 * The monitor site (OPS-1.26, #8383): what a signed-in reader sees at `/monitor`.
 *
 * The gate is `layout.tsx`. The Operations page (#8179) and the pages after it fill this; until
 * they do, it says that nothing is collected yet. Read-only: the only control is signing out.
 *
 * @returns The monitor site's page.
 */
export default function MonitorPage() {
  return (
    <div className="min-h-screen bg-canvas text-fg" data-testid="monitor-site">
      <header className="flex items-baseline gap-4 px-6 pt-5 pb-4 border-b border-border">
        <div className="flex-1">
          <h1 className="text-2xl font-semibold">Operations</h1>
          <p className="text-fg-muted text-sm mt-1">Apiome monitor · read-only</p>
        </div>
        <MonitorSignOutButton />
      </header>
      <main className="px-6 py-8">
        <p className="text-fg-muted" data-testid="monitor-empty">
          Nothing is collected yet.
        </p>
      </main>
    </div>
  );
}
