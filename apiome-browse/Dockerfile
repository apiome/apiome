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

# Copy application code (including .env.production) and the shared Try-It modules it re-exports
COPY apiome-browse/ ./
COPY apiome-ui/lib/tryit/ /app/apiome-ui/lib/tryit/
# The payload check's shared model, re-exported by lib/contracts/ (SCT-7.5)
COPY apiome-ui/lib/contracts-check-payload.ts apiome-ui/lib/contracts-check-report.ts /app/apiome-ui/lib/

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

# `next start` reads the base path from next.config.ts again; it must be the one the site was built with.
ARG NEXT_PUBLIC_BASE_PATH=""
ENV NEXT_PUBLIC_BASE_PATH=$NEXT_PUBLIC_BASE_PATH

# Create non-root user for security
RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs

# Dependencies, at the versions yarn.lock names (the CI lockfile check reads /app/node_modules)
COPY --from=builder /app/node_modules /app/node_modules

# Copy package file
COPY --from=builder /app/apiome-browse/package.json ./package.json

# Copy Next.js build output
COPY --from=builder /app/apiome-browse/.next ./.next

# Copy public directory
COPY --from=builder /app/apiome-browse/public ./public

# Copy next.config.ts and the module it imports: `next start` compiles and loads the config again, so
# every relative import in it must exist here too (dockerImageLockfile.test.ts checks this).
COPY --from=builder /app/apiome-browse/next.config.ts ./next.config.ts
COPY --from=builder /app/apiome-browse/lib/cached-routes.ts ./lib/cached-routes.ts
COPY --from=builder /app/apiome-browse/lib/security-headers.ts ./lib/security-headers.ts

# Set ownership to non-root user
RUN chown -R nextjs:nodejs /app

# Switch to non-root user
USER nextjs

# Expose port
EXPOSE 3003

# Set hostname to allow external connections
ENV HOSTNAME="0.0.0.0"
ENV PORT=3003

# Start the application (the image carries no package manager; Next runs from the root node_modules)
CMD ["node", "/app/node_modules/next/dist/bin/next", "start", "-p", "3003", "-H", "0.0.0.0"]
