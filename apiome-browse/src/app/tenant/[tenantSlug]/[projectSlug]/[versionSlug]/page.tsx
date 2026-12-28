import { notFound } from 'next/navigation';
import { loadVersionPage } from '../../../../../../lib/db/routeLoaders';
import { reportHref } from '../../../../../../lib/contact';
import { buildMockBaseUrl } from '../../../../../../lib/mock/mockUrl';
import { publicConfig } from '../../../../../../lib/publicConfig';
import { readTryItRelaySettings } from '../../../../../../lib/tryit/relayGuard';
import { mintRelayToken } from '../../../../../../lib/tryit/relayToken';
import { VersionClient } from './VersionClient';

/** Nothing is rendered at build time; each page is cached from its first visit (RCB-30, #7609). */
export function generateStaticParams() {
  return [];
}

/**
 * One version's page. It does not read its query: `?tab=` and `?find=` are read in the browser
 * (`VersionClient`), and so is the signed-in reader, so one cached page serves everybody. The Try It
 * token in it lasts two hours, far longer than the page is cached.
 */
export default async function VersionPage({
  params,
}: {
  params: Promise<{ tenantSlug: string; projectSlug: string; versionSlug: string }>;
}) {
  const { tenantSlug, projectSlug, versionSlug } = await params;
  // One statement (DBP-1.27): the version, its facts, the sidebar's versions and the changelog's
  // summary. The Changes tab fetches the entries from `changes.json` when it is opened.
  const data = await loadVersionPage(tenantSlug, projectSlug, versionSlug);

  if (!data) {
    notFound();
  }
  const { version, versions, changelog } = data;

  const { restApiBaseUrl, mockBaseUrl: mockServerUrl } = publicConfig();

  // Public mock base URL for this version — only when its mock is enabled (SIM-2.3, #4444) and the
  // site has a mock server. The Try It relay reads the same setting.
  const mockBaseUrl = version.mock_enabled
    ? buildMockBaseUrl(mockServerUrl, tenantSlug, projectSlug, version.version_id)
    : null;

  // RCB-3 (#7582): the Try It relay serves only visitors of this page, for this version.
  const tryItAccess = {
    relayToken: mintRelayToken({ tenantSlug, projectSlug, versionSlug }),
    customHosts: readTryItRelaySettings().customHosts,
  };

  return (
    <VersionClient
      version={version}
      versions={versions}
      changelog={changelog}
      tenantSlug={tenantSlug}
      projectSlug={projectSlug}
      versionSlug={versionSlug}
      restApiBaseUrl={restApiBaseUrl}
      mockBaseUrl={mockBaseUrl}
      tryItAccess={tryItAccess}
      reportHref={reportHref(`/tenant/${tenantSlug}/${projectSlug}/${versionSlug}`)}
    />
  );
}
