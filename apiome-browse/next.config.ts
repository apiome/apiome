import type { NextConfig } from "next";
import path from "node:path";
import { fileURLToPath } from "node:url";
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
  // Set NEXT_PUBLIC_BASE_PATH environment variable to configure
  // Example: NEXT_PUBLIC_BASE_PATH=/browse
  basePath: process.env.NEXT_PUBLIC_BASE_PATH || "",

  // Asset prefix for CDN or sub-path hosting
  assetPrefix: process.env.NEXT_PUBLIC_BASE_PATH || "",

  // Trailing slash configuration
  trailingSlash: false,

  /**
   * Security headers on every page and route (RCB-10, #7589): frame denial, HSTS, nosniff,
   * referrer and permissions policies, and a report-only CSP whose `connect-src` names the REST and
   * mock origins (plus `BROWSE_CSP_CONNECT_SRC`). `lib/security-headers.ts` is the one source of
   * truth. Next stores the result in the build, so the environment is read at build time.
   *
   * @returns The header rules Next applies to responses.
   */
  async headers() {
    return securityHeaderRules(process.env);
  },
};

export default nextConfig;
