import { notFound } from "next/navigation";
import { loadTenantPage } from "../../../../lib/db/routeLoaders";
import { publicConfig } from "../../../../lib/publicConfig";
import { TenantClient } from "./TenantClient";
import { ReaderProvider } from "../../components/ReaderProvider";
import { ReaderStatus } from "../../components/ReaderStatus";

/** Nothing is rendered at build time; each page is cached from its first visit (RCB-30, #7609). */
export function generateStaticParams() {
  return [];
}

export default async function TenantPage({
  params,
}: {
  params: Promise<{ tenantSlug: string }>;
}) {
  const { tenantSlug } = await params;
  // Three statements, run together (DBP-1.27): the organization, its projects, its products.
  const data = await loadTenantPage(tenantSlug);

  if (!data) {
    notFound();
  }
  const { tenant, projects, products } = data;

  return (
    <>
      <div className="mx-auto flex max-w-[1480px] justify-end px-4 pt-4 sm:px-6 lg:px-8">
        <ReaderProvider tenantSlug={tenantSlug}>
          <ReaderStatus tenantSlug={tenantSlug} returnTo={`/tenant/${tenantSlug}`} />
        </ReaderProvider>
      </div>
      <TenantClient
        tenant={tenant}
        projects={projects}
        products={products}
        tenantSlug={tenantSlug}
        restApiBaseUrl={publicConfig().restApiBaseUrl}
      />
    </>
  );
}
