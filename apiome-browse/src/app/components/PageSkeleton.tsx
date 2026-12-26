/**
 * What a page shows while its data is read (RCB-30, #7609): the outline of a header and a list.
 * The `loading.tsx` of every page that is rendered per request is this component.
 */
export function PageSkeleton() {
  return (
    <div className="page-skeleton" role="status" data-testid="page-skeleton">
      <span className="sr-only">Loading…</span>
      <div className="skeleton page-skeleton-title" />
      <div className="skeleton page-skeleton-line" />
      {Array.from({ length: 5 }, (_, row) => (
        <div key={row} className="skeleton page-skeleton-row" />
      ))}
    </div>
  );
}
