import type { Metadata } from "next";
import { headers } from "next/headers";
import "./globals.css";
import { ClientLayout } from "./components/ClientLayout";
import { getDirectoryStats } from "../../lib/db/helper";
import { requestOrigin } from "../../lib/basePath";
import { renderNow } from "../../lib/relativeTime";
import { NowProvider } from "./components/NowProvider";

/**
 * Site-wide metadata. RCB-13 (#7592): `metadataBase` is the origin the request was addressed to,
 * so relative metadata URLs (alternates, Open Graph images) resolve against this deployment rather
 * than Next's `localhost` fallback. It holds no path: metadata URLs carry the base path themselves
 * (`withBasePath`, `lib/basePath.ts`).
 *
 * @returns The root metadata.
 */
export async function generateMetadata(): Promise<Metadata> {
  return {
    metadataBase: requestOrigin(await headers()),
    title: "Apiome Browse - API Specification Browser",
    description: "Enterprise API specification browser for OpenAPI, Arazzo, and JSON Schema",
  };
}

export const dynamic = "force-dynamic";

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
