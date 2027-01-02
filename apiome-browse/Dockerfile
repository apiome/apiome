# syntax=docker/dockerfile:1

# Dockerfile for Apiome Browse (Next.js)
# Supports: linux/amd64, linux/arm64
#
# Build from the repository root: `docker build -f apiome-browse/Dockerfile .`
# The Try-It modules in lib/tryit/ re-export the shared ones in apiome-ui/lib/tryit/ (DWX-4.2), so
# the build stages keep the monorepo layout — /app/apiome-browse beside /app/apiome-ui/lib/tryit,
# with the workspace's dependencies in /app/node_modules — and the `../../../apiome-ui/...` imports
# resolve as they do in a checkout.
# apiome-browse/Dockerfile.dockerignore limits the context to what the build needs.
#
# apiome-browse is a Yarn 4 workspace of the repository root (RCB-41, #7620): the image installs the
# exact versions in the root yarn.lock (and its `resolutions`), so the shipped bits are the tested ones
# and two builds of the same commit are the same. The build fails if yarn.lock would change.
#
# The base image is pinned to a Node major and a digest (a multi-arch index), so a rebuild of a commit
# starts from the same bytes. To move it, take the new digest from
# `docker buildx imagetools inspect node:<major>-alpine` and update every stage below.

# Stage 1: Dependencies
FROM --platform=$BUILDPLATFORM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS deps
WORKDIR /app

# Install dependencies for native modules (bcrypt, pg)
RUN apk add --no-cache libc6-compat python3 make g++

# Node 25+ no longer bundles Corepack; install it (pinned) to get the repo's packageManager Yarn.
RUN npm install -g corepack@0.36.0 && corepack enable && corepack prepare yarn@4.12.0 --activate

# Yarn validates the lockfile against every workspace, so the root manifest, lockfile and every
# workspace manifest are copied.
COPY package.json yarn.lock .yarnrc.yml ./
COPY apiome-cli/package.json apiome-cli/
COPY apiome-db/package.json apiome-db/
COPY apiome-mcp/package.json apiome-mcp/
COPY apiome-mock/package.json apiome-mock/
COPY apiome-ui/package.json apiome-ui/
COPY apiome-browse/package.json apiome-browse/
COPY apiome-rest/package.json apiome-rest/
COPY mock-action/package.json mock-action/
COPY apiome-docs/package.json apiome-docs/

# Immutable lockfile gate. `yarn workspaces focus` has no --immutable flag and ignores
# enableImmutableInstalls, so resolve the whole project without installing it and fail when yarn.lock
# would change (a manifest drifted from the lockfile).
RUN cp yarn.lock /tmp/yarn.lock.committed \
    && yarn install --mode=update-lockfile \
    && if ! cmp -s yarn.lock /tmp/yarn.lock.committed; then \
         echo "yarn.lock is out of date: run 'yarn install' at the repository root and commit it." >&2; \
         exit 1; \
       fi

# Install ALL of apiome-browse's dependencies (including dev deps) at the versions yarn.lock names.
# TypeScript is needed to transpile next.config.ts.
RUN --mount=type=cache,target=/root/.yarn/berry/cache \
    yarn workspaces focus apiome-browse

# Stage 2: Builder
FROM --platform=$BUILDPLATFORM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS builder
WORKDIR /app/apiome-browse

# Copy dependencies from deps stage (a focused install hoists them all to the root node_modules)
COPY --from=deps /app/node_modules /app/node_modules

# Copy application code (no .env file: Dockerfile.dockerignore leaves them all out) and the shared
# Try-It modules it re-exports
COPY apiome-browse/ ./
COPY apiome-ui/lib/tryit/ /app/apiome-ui/lib/tryit/
# The payload check's shared model, re-exported by lib/contracts/ (SCT-7.5)
COPY apiome-ui/lib/contracts-check-payload.ts apiome-ui/lib/contracts-check-report.ts /app/apiome-ui/lib/
# The request metrics shared with apiome-ui, re-exported by lib/metrics/ (OPS-1.3, #8174)
COPY apiome-ui/lib/metrics/http-metrics.ts /app/apiome-ui/lib/metrics/
# The browser timings shared with apiome-ui, re-exported by lib/browserTimings/ (OPS-1.15, #8188)
COPY apiome-ui/lib/browser-timings/ /app/apiome-ui/lib/browser-timings/

# Set environment variables for build
ENV NEXT_TELEMETRY_DISABLED=1

# The sub-path Browse is hosted under, such as /browse. The one public setting fixed in the image: Next
# writes it into every script and link. The addresses (NEXT_PUBLIC_REST_API_BASE_URL and
# APIOME_MOCK_PUBLIC_BASE_URL) are read when the container runs, so they are no build arguments (RCB-29, #7608).
ARG NEXT_PUBLIC_BASE_PATH=""
ENV NEXT_PUBLIC_BASE_PATH=$NEXT_PUBLIC_BASE_PATH

# Build Next.js application
RUN node /app/node_modules/next/dist/bin/next build

# Stage 3: Runner (Production)
FROM node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS runner

LABEL org.opencontainers.image.licenses="Apache-2.0"

WORKDIR /app/apiome-browse

# Set to production environment
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

# The base path the site was built with. The server has it from the build; the HEALTHCHECK reads it here.
ARG NEXT_PUBLIC_BASE_PATH=""
ENV NEXT_PUBLIC_BASE_PATH=$NEXT_PUBLIC_BASE_PATH

# Create non-root user for security
RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs

# The standalone server and only the packages it uses (RCB-44, #7623): /app/apiome-browse/server.js and
# /app/node_modules, at the versions yarn.lock names (the CI lockfile check reads /app/node_modules).
# Owned by the non-root user at COPY time: a later `chown -R` would store every file a second time.
COPY --from=builder --chown=nextjs:nodejs /app/apiome-browse/.next/standalone /app

# Next leaves the browser's files out of the standalone output; the server expects them beside it.
COPY --from=builder --chown=nextjs:nodejs /app/apiome-browse/.next/static ./.next/static
COPY --from=builder --chown=nextjs:nodejs /app/apiome-browse/public ./public

# Switch to non-root user
USER nextjs

# Expose port
EXPOSE 3003

# Where server.js listens: every interface, so that connections from outside the container are accepted
ENV HOSTNAME="0.0.0.0"
ENV PORT=3003

# Liveness only: /livez never looks at the database, so an outage there does not make the container
# unhealthy. `-Y off` keeps the request off a proxy named in the environment.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD wget -q -Y off -O /dev/null "http://127.0.0.1:${PORT}${NEXT_PUBLIC_BASE_PATH}/livez" || exit 1

# Start the server as PID 1, so it gets the stop signal (the image carries no package manager)
CMD ["node", "server.js"]
