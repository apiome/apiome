# syntax=docker/dockerfile:1

# Dockerfile for Apiome UI (Next.js)
# Supports: linux/amd64, linux/arm64
#
# Build from the repository root: `docker build -f apiome-ui/Dockerfile .`
# apiome-ui/Dockerfile.dockerignore limits the context to what the build needs.
#
# apiome-ui is a Yarn 4 workspace of the repository root (REL-3, #8083): the image installs the exact
# versions in the root yarn.lock (and its `resolutions`), so the shipped bits are the tested ones and
# two builds of the same commit are the same. The build fails if yarn.lock would change. This is the
# same install apiome-browse/Dockerfile does (RCB-41, #7620).

# Stage 1: Dependencies
FROM --platform=$BUILDPLATFORM node:alpine AS deps
WORKDIR /app

# Install dependencies for native modules (bcrypt, pg)
# Retried: a CDN or DNS blip fetching the package index otherwise fails the whole build.
RUN for attempt in 1 2 3; do \
      apk add --no-cache libc6-compat python3 make g++ && exit 0; \
      echo "apk add failed (attempt $attempt), retrying" >&2; sleep 15; \
    done; exit 1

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

# Install ALL of apiome-ui's dependencies (including dev deps, which the build needs) at the versions
# yarn.lock names. Yarn's cache is a BuildKit cache mount, kept by the self-hosted runner's builder
# between builds, so only packages not seen before are downloaded.
RUN --mount=type=cache,target=/root/.yarn/berry/cache \
    yarn workspaces focus apiome-ui


# Stage 2: Builder
FROM deps AS builder

# Copy application code over the installed workspace (a focused install hoists most dependencies to
# /app/node_modules; any it could not hoist stay in /app/apiome-ui/node_modules, which the context
# never carries: Dockerfile.dockerignore leaves out apiome-ui/node_modules).
COPY apiome-ui/ /app/apiome-ui/
WORKDIR /app/apiome-ui

# Set environment variables for build
ENV NEXT_TELEMETRY_DISABLED=1

# Build Next.js application (the GraphiQL test-drive bundle first, as `yarn build` does)
RUN yarn build

# Place static assets and public files next to server.js, so the runner copies one finished tree.
# server.js sits in a package subdirectory of the standalone output (outputFileTracingRoot is the
# monorepo root, /app), so it is found rather than assumed.
RUN SERVER="$(find /app/apiome-ui/.next/standalone -maxdepth 3 -name server.js ! -path '*/node_modules/*' | head -1)" && \
    APP_DIR="$(dirname "$SERVER")" && \
    mkdir -p "$APP_DIR/.next" && \
    cp -r /app/apiome-ui/.next/static "$APP_DIR/.next/static" && \
    cp -r /app/apiome-ui/public "$APP_DIR/public"

# Stage 3: Runner (Production)
FROM node:alpine AS runner

LABEL org.opencontainers.image.licenses="Apache-2.0"

WORKDIR /app

# Set to production environment
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1

# Create non-root user for security
RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs
# The working directory itself (not recursive: its contents arrive owned, below).
RUN chown nextjs:nodejs /app

# Copy the standalone output already owned by the non-root user. Owning it at COPY time, not with a
# later `chown -R`, matters: a recursive chown rewrites every file into a new layer, which is slow
# and stores the whole tree (node_modules included) a second time.
COPY --from=builder --chown=nextjs:nodejs /app/apiome-ui/.next/standalone ./
COPY --chown=nextjs:nodejs --chmod=755 apiome-ui/docker-entrypoint.sh /docker-entrypoint.sh

# Switch to non-root user
USER nextjs

# Expose port
EXPOSE 3000

# Set hostname to allow external connections
ENV HOSTNAME="0.0.0.0"
ENV PORT=3000

# Start the application from the standalone package directory
ENTRYPOINT ["/docker-entrypoint.sh"]
