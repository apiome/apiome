import type { NextConfig } from "next";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { securityHeaderRules } from "./lib/security-headers";

// Yarn workspaces hoist dependencies to the repo root; Turbopack must use the
// same root (not infer it from stray package-lock.json files in the monorepo).
const packageRoot = path.dirname(fileURLToPath(import.meta.url));
const monorepoRoot = path.resolve(packageRoot, "..");

// Comma-separated hostnames/IPs allowed to load dev assets (/_next/webpack-hmr, etc.)
// when the UI is opened from a non-localhost origin (e.g. http://10.0.0.96:3000 on LAN).
// Example: NEXT_ALLOWED_DEV_ORIGINS=10.0.0.96,192.168.1.42
const allowedDevOrigins = (process.env.NEXT_ALLOWED_DEV_ORIGINS ?? "")
  .split(",")
  .map((origin) => origin.trim())
  .filter(Boolean);

// Server actions carry whole documents: the import wizard sends the parsed spec to `startImport`
// (lib/db/import-actions.ts), so Next's 1 MB default refused any spec over ~1 MB with a 413.
// Override with APIOME_SERVER_ACTION_BODY_LIMIT (Next's size syntax, e.g. "50mb").
const serverActionBodySizeLimit = (process.env.APIOME_SERVER_ACTION_BODY_LIMIT?.trim() ||
  "25mb") as `${number}mb`;

const nextConfig: NextConfig = {
  reactCompiler: true,
  // RCU-15 (#7819): don't advertise the framework (`X-Powered-By: Next.js`).
  poweredByHeader: false,
  // The import wizard refuses a larger file before reading it (`utils/spec-source-limit.ts`, #7860).
  env: { APIOME_SPEC_SOURCE_LIMIT: serverActionBodySizeLimit },
  // Enable standalone output for Docker
  output: "standalone",
  outputFileTracingRoot: monorepoRoot,
  // MFX-44.2 / MFX-44.4: the test-drive viewers serve these bundles from node_modules at runtime.
  outputFileTracingIncludes: {
    '/test-drive/vendor/[asset]': [
      '../node_modules/swagger-ui-dist/swagger-ui-bundle.js',
      '../node_modules/swagger-ui-dist/swagger-ui.css',
      '../node_modules/redoc/bundles/redoc.standalone.js',
      '../node_modules/@asyncapi/react-component/browser/standalone/index.js',
      '../node_modules/@asyncapi/react-component/styles/default.min.css',
    ],
  },
  ...(allowedDevOrigins.length > 0 ? { allowedDevOrigins } : {}),
  turbopack: {
    root: monorepoRoot,
  },
  experimental: {
    serverActions: {
      bodySizeLimit: serverActionBodySizeLimit,
    },
    cpus: 4,
    memoryBasedWorkersCount: true,
  },
  /**
   * Security headers on every page and API route (RCU-15, #7819): frame denial, HSTS, nosniff,
   * referrer and permissions policies, and a report-only CSP. `lib/security-headers.ts` is the one
   * source of truth; the `/test-drive/*` viewers keep the headers their route handlers set.
   *
   * @returns The header rules Next applies to responses.
   */
  async headers() {
    return securityHeaderRules({ dev: process.env.NODE_ENV === "development" });
  },
  /**
   * Permanent redirects for renamed screens. ENF-1.3 (#7989): Connectors became API Sources, so
   * bookmarks and links to `/ade/dashboard/connectors…` land on the matching `/ade/dashboard/api-sources…` page.
   * SCP-2 (#8021): Catalog became API Library, so `/ade/dashboard/catalog…` lands on
   * `/ade/dashboard/api-library…` the same way (query strings are kept).
   *
   * @returns The redirect rules Next applies before routing.
   */
  async redirects() {
    return [
      { source: "/ade/dashboard/connectors", destination: "/ade/dashboard/api-sources", permanent: true },
      { source: "/ade/dashboard/connectors/:path*", destination: "/ade/dashboard/api-sources/:path*", permanent: true },
      { source: "/ade/dashboard/catalog", destination: "/ade/dashboard/api-library", permanent: true },
      { source: "/ade/dashboard/catalog/:path*", destination: "/ade/dashboard/api-library/:path*", permanent: true },
    ];
  },
};

export default nextConfig;
