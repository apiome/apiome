/**
 * **Report this API** (REL-20, #8110): opens an e-mail to whoever runs this site, with the page's address
 * filled in, for a visitor who sees a leaked secret, somebody else's API or something offensive.
 *
 * @param href - The `mailto:` link from `reportHref()`, or `null` when the site has no contact address.
 * @returns The link, or nothing without an address.
 */
export function ReportLink({ href }: { href: string | null }) {
  if (!href) return null;
  return (
    <a
      href={href}
      data-testid="report-link"
      title="Tell the people who run this site about a problem with this API"
      className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-3 py-1.5 text-sm font-medium text-zinc-500 transition-colors hover:bg-zinc-50 hover:text-zinc-800 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
    >
      <svg aria-hidden="true" className="h-4 w-4" fill="none" stroke="currentColor" strokeWidth={1.75} viewBox="0 0 24 24">
        <path strokeLinecap="round" strokeLinejoin="round" d="M4 21V4m0 0h13l-2.5 4.5L17 13H4" />
      </svg>
      Report this API
    </a>
  );
}
