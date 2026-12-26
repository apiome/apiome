import type { Metadata } from "next";
import "./globals.css";
import { ClientLayout } from "./components/ClientLayout";
import { getDirectoryStats } from "../../lib/db/helper";
import { renderNow } from "../../lib/relativeTime";
import { NowProvider } from "./components/NowProvider";

/**
 * Site-wide metadata. It reads nothing from the request, so pages stay cacheable (RCB-30, #7609); a page
 * with relative metadata URLs sets its own `metadataBase` (see the changelog page).
 */
export const metadata: Metadata = {
  title: "Apiome Browse - API Specification Browser",
  description: "Enterprise API specification browser for OpenAPI, Arazzo, and JSON Schema",
};

/**
 * Every page is cached for this many seconds unless it reads the request: its query, a cookie or a
 * header (RCB-30, #7609). Next needs a literal here; `PAGE_REVALIDATE_SECONDS` in
 * `lib/cached-routes.ts` is the same number. A route with parameters also needs `generateStaticParams`.
 */
export const revalidate = 60;

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const stats = await getDirectoryStats();

  return (
    <html lang="en" suppressHydrationWarning>
      <body className="antialiased">
        {/* One render time for relative labels, so server HTML and hydration agree (#7593). */}
        <NowProvider now={renderNow()}>
          <ClientLayout stats={stats}>{children}</ClientLayout>
        </NowProvider>
      </body>
    </html>
  );
}
