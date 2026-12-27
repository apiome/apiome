import type { NextConfig } from "next";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { CACHED_ROUTE_REWRITES, PAGE_EXPIRE_SECONDS, PAGE_REVALIDATE_SECONDS } from "./lib/cached-routes";
import { securityHeaderRules } from "./lib/security-headers";

// lib/tryit re-exports the shared Try-It modules in apiome-ui/lib/tryit (DWX-4.2), which sit outside
// this package. Pin Turbopack's root to the monorepo root so they resolve in a checkout and in the
// Docker image alike (the image has no root lockfile to infer it from), as apiome-ui does.
const packageRoot = path.dirname(fileURLToPath(import.meta.url));
const monorepoRoot = path.resolve(packageRoot, "..");

const nextConfig: NextConfig = {
  // RCB-10 (#7589): don't advertise the framework (`X-Powered-By: Next.js`).
  poweredByHeader: false,
  outputFileTracingRoot: monorepoRoot,
  turbopack: {
    root: monorepoRoot,
  },

  // Base path for hosting at a sub-path (e.g., /browse)
  // Set NEXT_PUBLIC_BASE_PATH environment variable to configure. It is fixed when the site is built, and
  // `next start` reads it here again: both must see the same value (the Dockerfile sets it for both).
  // Example: NEXT_PUBLIC_BASE_PATH=/browse
  basePath: process.env.NEXT_PUBLIC_BASE_PATH || "",

  // Asset prefix for CDN or sub-path hosting
  assetPrefix: process.env.NEXT_PUBLIC_BASE_PATH || "",

  // Trailing slash configuration
  trailingSlash: false,

  // RCB-30 (#7609): public pages are cached for PAGE_REVALIDATE_SECONDS (`revalidate` in
  // src/app/layout.tsx) and never served older than this. Next sends the two as
  // `Cache-Control: s-maxage=60, stale-while-revalidate=300`, so a CDN or the ingress may keep them too.
  expireTime: PAGE_EXPIRE_SECONDS,
  experimental: {
    // Keep cached pages in memory only (at most `cacheMaxMemorySize`, 50 MB): a crawler asking for
    // made-up addresses cannot fill the disk, and a restart empties the cache.
    isrFlushToDisk: false,
    // A page the visitor's browser prefetched is reused for no longer than the server would.
    staleTimes: { static: PAGE_REVALIDATE_SECONDS },
  },

  /**
   * The home page and the MCP index, whose one query parameter becomes a path segment so that Next can
   * cache them (`lib/cached-routes.ts`).
   *
   * @returns The rewrites, applied before the file system is checked.
   */
  async rewrites() {
    return { beforeFiles: CACHED_ROUTE_REWRITES, afterFiles: [], fallback: [] };
  },

  /**
   * Security headers on every page and route (RCB-10, #7589): frame denial, HSTS, nosniff,
   * referrer and permissions policies. `lib/security-headers.ts` is the one source of truth. Next stores
   * the result in the build, so the report-only CSP, which names this deployment's REST and mock
   * origins, is sent by `src/proxy.ts` instead (RCB-29, #7608).
   *
   * @returns The header rules Next applies to responses.
   */
  async headers() {
    return securityHeaderRules();
  },
};

export default nextConfig;
