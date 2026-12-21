import type { Metadata } from "next";
import "./globals.css";
import { ClientLayout } from "./components/ClientLayout";
import { getDirectoryStats } from "../../lib/db/helper";
import { renderNow } from "../../lib/relativeTime";
import { NowProvider } from "./components/NowProvider";

export const metadata: Metadata = {
  title: "Apiome Browse - API Specification Browser",
  description: "Enterprise API specification browser for OpenAPI, Arazzo, and JSON Schema",
};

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
