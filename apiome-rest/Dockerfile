# Dockerfile for Apiome REST (FastAPI)
# Supports: linux/amd64, linux/arm64
#
# Build from the repository ROOT so the apiome-ui workspace is in the build context
# (the REST spec-import worker is a TypeScript script in apiome-ui, run via tsx):
#   docker build -f apiome-rest/Dockerfile .

# ── Stage 1: install the apiome-ui workspace deps (provides tsx + the worker's libs) ──
# `node:slim` is the newest Node release on Debian trixie-slim — the same Debian as the
# python:3.12-slim runtime below, which runs this stage's node binary and the native modules it
# builds. This stage is also where the tools stage gets its node and npm.
FROM node:slim AS uideps
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0
WORKDIR /repo
# Node 25+ no longer bundles Corepack; install it (pinned) to get the repo's packageManager yarn.
RUN npm install -g corepack@0.36.0 && corepack enable

# Root workspace metadata + every workspace manifest: yarn needs the whole graph to resolve,
# even though we only install (focus) the apiome-ui workspace below.
COPY package.json yarn.lock .yarnrc.yml ./
COPY apiome-cli/package.json ./apiome-cli/package.json
COPY apiome-db/package.json ./apiome-db/package.json
COPY apiome-mcp/package.json ./apiome-mcp/package.json
COPY apiome-ui/package.json ./apiome-ui/package.json
COPY apiome-browse/package.json ./apiome-browse/package.json
COPY apiome-rest/package.json ./apiome-rest/package.json

# Install only apiome-ui's dependency tree (includes the tsx dev dependency).
RUN --mount=type=cache,target=/root/.yarn/berry/cache \
    yarn workspaces focus apiome-ui

# The worker script and the lib modules it imports (node_modules above is preserved;
# .dockerignore keeps any local node_modules/.next out of the build context).
COPY apiome-ui/ ./apiome-ui/

# ── Stage 1b: polyglot toolchain binaries (MFI-5.2, #3751) ──────────────────────────────
# Bundle the pinned external parser/linter/diff CLIs the multi-format import roadmap shells
# out to via app.toolchain_runner. Everything lands under /opt/apiome-tools so the
# runtime can copy ONE tree and put its bin/ on PATH. Versions are build args whose defaults
# MUST stay in sync with BUNDLED_TOOLS in src/app/toolchain_packaging.py (the single source
# of truth) — see apiome-rest/docs/toolchain_packaging.md. The tools are *optional* at
# runtime: if any are absent the service degrades that format to "unavailable" rather than
# failing, but pinning them here is what makes the image reproducible.
FROM debian:bookworm-slim AS tools

# Pinned versions (mirror src/app/toolchain_packaging.py:BUNDLED_TOOLS).
ARG BUF_VERSION=1.72.0
ARG TSP_VERSION=0.65.0
ARG SMITHY_VERSION=1.53.0
ARG DRAFTER_VERSION=4.0.0
ARG AMF_VERSION=5.7.1
ARG FHIR_VALIDATOR_VERSION=6.10.4
# cb2xml (MFX-23.4, #4142) — optional: it parses an emitted COBOL copybook.
ARG CB2XML_VERSION=1.01.08
# Liquibase CLI (MFX-35.3, #4313) — optional: `validate` checks an emitted formatted-SQL changelog.
# 4.33.0 is the last Apache-2.0 release (Liquibase 5 changed its license).
ARG LIQUIBASE_VERSION=4.33.0
# jing (MFX-22.3) — RELAX NG validator jar from Maven Central, with the two libraries it loads.
ARG JING_VERSION=20220510
ARG ISORELAX_VERSION=20030108
ARG XERCES_VERSION=2.9.1
ARG ASYNCAPI_VERSION=2.16.0
# NOTE: @asyncapi/parser, typescript, zod and @trpc/server are deliberately absent from this list.
# They are HARD dependencies (FMT-1.3, #5414; FMT-8.1, #5462; FMT-8.2, #5463; FMT-8.3, #5464) and
# their exact pins live in apiome-rest/toolchain/package.json — the toolchain manifest this build
# installs from — so the versions cannot be overridden per build and drift away from what the
# startup self-check expects.
ARG ASYNCAPI_DIFF_VERSION=0.5.0
ARG ROVER_VERSION=0.27.0
ARG GRAPHQL_INSPECTOR_VERSION=6.2.0
ARG GRAPHQL_JS_VERSION=16.9.0
ARG SPECTRAL_VERSION=6.16.1
ARG VACUUM_VERSION=0.29.9
ARG REDOCLY_VERSION=2.39.0
ARG OASDIFF_VERSION=1.23.0
# Typed configuration evaluators (FMT-8.5, #5466) — REQUIRED tools: CUE, Pkl and Dhall import read
# each language with its own evaluator and have no fallback reader.
ARG CUE_VERSION=0.17.1
ARG PKL_VERSION=0.32.2
ARG DHALL_VERSION=1.42.2
# Cap'n Proto compiler (MFX-30.2, #4179) — optional: it re-validates an emitted .capnp schema.
ARG CAPNP_VERSION=1.0.1
# Apache Thrift compiler (MFX-25.1, #4151) — optional: it compiles an emitted .thrift IDL.
ARG THRIFT_VERSION=0.21.0
# FlatBuffers compiler (MFX-30.1, #4178) — optional: it compiles an emitted .fbs schema.
ARG FLATC_VERSION=25.12.19
# kubeconform (MFX-21.6, #4345) — optional: it checks an emitted CustomResourceDefinition manifest.
ARG KUBECONFORM_VERSION=0.7.0
# buildx populates TARGETARCH ("amd64"/"arm64"); fall back to amd64 for a plain `docker build`.
ARG TARGETARCH=amd64

ENV TOOLS_PREFIX=/opt/apiome-tools
ENV DEBIAN_FRONTEND=noninteractive

# Build/download toolchain: curl+unzip for release archives, git+cmake+g++ to build drafter (no
# official static release), default-jre for the AMF jar. node and npm for the JS CLIs come from the
# uideps stage (below), not Debian's nodejs package; libatomic1 is the library that node links.
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl unzip xz-utils tar \
      git cmake build-essential \
      libatomic1 \
      default-jre-headless \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p ${TOOLS_PREFIX}/bin ${TOOLS_PREFIX}/lib

# Normalize arch names once: buf uses x86_64/aarch64; rover uses the Rust triple.
RUN case "${TARGETARCH}" in \
      amd64) echo "x86_64" > /tmp/arch_gnu; echo "x86_64-unknown-linux-gnu" > /tmp/arch_rust ;; \
      arm64) echo "aarch64" > /tmp/arch_gnu; echo "aarch64-unknown-linux-gnu" > /tmp/arch_rust ;; \
      *) echo "unsupported TARGETARCH=${TARGETARCH}" >&2; exit 1 ;; \
    esac

# buf — single static binary from the GitHub release.
RUN ARCH="$(cat /tmp/arch_gnu)"; \
    curl -fsSL "https://github.com/bufbuild/buf/releases/download/v${BUF_VERSION}/buf-Linux-${ARCH}" \
      -o ${TOOLS_PREFIX}/bin/buf \
    && chmod +x ${TOOLS_PREFIX}/bin/buf

# vacuum — OpenAPI linter static binary (CLX-2.2 / #4852).
# Release assets use linux_x86_64 / linux_arm64 (not aarch64).
RUN case "${TARGETARCH}" in \
      amd64) VACUUM_ARCH=x86_64 ;; \
      arm64) VACUUM_ARCH=arm64 ;; \
      *) echo "unsupported TARGETARCH=${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL "https://github.com/daveshanley/vacuum/releases/download/v${VACUUM_VERSION}/vacuum_${VACUUM_VERSION}_linux_${VACUUM_ARCH}.tar.gz" \
      | tar -xz -C /tmp \
    && mv /tmp/vacuum ${TOOLS_PREFIX}/bin/vacuum \
    && chmod +x ${TOOLS_PREFIX}/bin/vacuum

# oasdiff — OpenAPI compatibility changelog (CLX-2.3 / #4853).
# Release assets use linux_amd64 / linux_arm64.
RUN case "${TARGETARCH}" in \
      amd64) OASDIFF_ARCH=amd64 ;; \
      arm64) OASDIFF_ARCH=arm64 ;; \
      *) echo "unsupported TARGETARCH=${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL "https://github.com/oasdiff/oasdiff/releases/download/v${OASDIFF_VERSION}/oasdiff_${OASDIFF_VERSION}_linux_${OASDIFF_ARCH}.tar.gz" \
      | tar -xz -C /tmp \
    && mv /tmp/oasdiff ${TOOLS_PREFIX}/bin/oasdiff \
    && chmod +x ${TOOLS_PREFIX}/bin/oasdiff

# rover — Apollo GraphQL CLI, prebuilt tarball per Rust target triple.
RUN TRIPLE="$(cat /tmp/arch_rust)"; \
    curl -fsSL "https://github.com/apollographql/rover/releases/download/v${ROVER_VERSION}/rover-v${ROVER_VERSION}-${TRIPLE}.tar.gz" \
      | tar -xz -C /tmp \
    && mv /tmp/dist/rover ${TOOLS_PREFIX}/bin/rover \
    && chmod +x ${TOOLS_PREFIX}/bin/rover

# cue — static Go binary from the cue-lang release (FMT-8.5). Assets use linux_amd64 / linux_arm64.
RUN case "${TARGETARCH}" in \
      amd64) CUE_ARCH=amd64 ;; \
      arm64) CUE_ARCH=arm64 ;; \
      *) echo "unsupported TARGETARCH=${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL "https://github.com/cue-lang/cue/releases/download/v${CUE_VERSION}/cue_v${CUE_VERSION}_linux_${CUE_ARCH}.tar.gz" \
      | tar -xz -C /tmp cue \
    && mv /tmp/cue ${TOOLS_PREFIX}/bin/cue \
    && chmod +x ${TOOLS_PREFIX}/bin/cue

# pkl — native (GraalVM) binary from the apple/pkl release (FMT-8.5). Assets use amd64 / aarch64.
RUN case "${TARGETARCH}" in \
      amd64) PKL_ARCH=amd64 ;; \
      arm64) PKL_ARCH=aarch64 ;; \
      *) echo "unsupported TARGETARCH=${TARGETARCH}" >&2; exit 1 ;; \
    esac; \
    curl -fsSL "https://github.com/apple/pkl/releases/download/${PKL_VERSION}/pkl-linux-${PKL_ARCH}" \
      -o ${TOOLS_PREFIX}/bin/pkl \
    && chmod +x ${TOOLS_PREFIX}/bin/pkl

# dhall — the dhall-haskell interpreter (FMT-8.5). dhall-haskell publishes an x86_64 Linux build
# only, so an arm64 image fails here, loudly, rather than shipping without a required tool.
RUN if [ "${TARGETARCH}" != "amd64" ]; then \
      echo "dhall ${DHALL_VERSION} has no linux/${TARGETARCH} release; Dhall import is required (FMT-8.5)" >&2; \
      exit 1; \
    fi; \
    curl -fsSL "https://github.com/dhall-lang/dhall-haskell/releases/download/${DHALL_VERSION}/dhall-${DHALL_VERSION}-x86_64-linux.tar.bz2" \
      | tar -xj -C /tmp bin/dhall \
    && mv /tmp/bin/dhall ${TOOLS_PREFIX}/bin/dhall \
    && chmod +x ${TOOLS_PREFIX}/bin/dhall

# smithy — official CLI zip ships its own bundled runtime (no separate JRE needed for it).
RUN ARCH="$(cat /tmp/arch_gnu)"; \
    curl -fsSL "https://github.com/smithy-lang/smithy/releases/download/${SMITHY_VERSION}/smithy-cli-linux-${ARCH}.zip" \
      -o /tmp/smithy.zip \
    && unzip -q /tmp/smithy.zip -d /tmp/smithy \
    && mv /tmp/smithy/smithy-cli-linux-${ARCH} ${TOOLS_PREFIX}/lib/smithy \
    && ln -s ${TOOLS_PREFIX}/lib/smithy/bin/smithy ${TOOLS_PREFIX}/bin/smithy \
    && rm -rf /tmp/smithy.zip /tmp/smithy

# smithy-linters (MFI-17.3) — the CLI does not ship the CamelCase / MissingPaginatedTrait / ...
# validators. Keep the jar and the two artifacts it depends on in a local Maven-layout folder; at
# import, app.smithy_ast writes a smithy-build.json naming only this file:// repository, so the
# linters resolve with no network access.
RUN for artifact in smithy-linters smithy-model smithy-utils; do \
      dir="${TOOLS_PREFIX}/lib/smithy-m2/software/amazon/smithy/${artifact}/${SMITHY_VERSION}"; \
      mkdir -p "${dir}"; \
      for ext in jar pom; do \
        curl -fsSL "https://repo1.maven.org/maven2/software/amazon/smithy/${artifact}/${SMITHY_VERSION}/${artifact}-${SMITHY_VERSION}.${ext}" \
          -o "${dir}/${artifact}-${SMITHY_VERSION}.${ext}" || exit 1; \
      done; \
    done

# AMF — JVM assembly (fat) jar invoked through a thin wrapper so it looks like a native `amf`
# on PATH. aml-org publishes amf-cli to MuleSoft's Nexus (not Maven Central), and only the
# `-assembly` classifier is the self-contained runnable jar; the plain artifact omits its
# dependencies. Needs a JRE at runtime (copied into the runtime stage below).
RUN curl -fsSL "https://repository-master.mulesoft.org/nexus/content/repositories/releases/com/github/amlorg/amf-cli_2.12/${AMF_VERSION}/amf-cli_2.12-${AMF_VERSION}-assembly.jar" \
      -o ${TOOLS_PREFIX}/lib/amf.jar \
    && printf '#!/bin/sh\nexec java -jar %s/lib/amf.jar "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/amf \
    && chmod +x ${TOOLS_PREFIX}/bin/amf

# HL7 FHIR validator (MFX-26.1, #4157) — the official validator_cli.jar, invoked through a
# `fhir-validator` wrapper that pins its package cache under the tools prefix (-Duser.home) so the
# FHIR R4 and R5 core packages fetched here at build time are what the runtime validates against,
# with no download at export time. Terminology is validated offline (`-tx n/a` is passed by
# app.fhir_validation). The cache stays writable: the validator takes lock files in it.
RUN mkdir -p ${TOOLS_PREFIX}/share/fhir \
    && curl -fsSL "https://github.com/hapifhir/org.hl7.fhir.core/releases/download/${FHIR_VALIDATOR_VERSION}/validator_cli.jar" \
      -o ${TOOLS_PREFIX}/lib/fhir-validator.jar \
    && printf '#!/bin/sh\nexec java -Duser.home=%s/share/fhir -jar %s/lib/fhir-validator.jar "$@"\n' "${TOOLS_PREFIX}" "${TOOLS_PREFIX}" \
      > ${TOOLS_PREFIX}/bin/fhir-validator \
    && chmod +x ${TOOLS_PREFIX}/bin/fhir-validator \
    && printf '{"resourceType":"Basic","code":{"text":"warm-up"}}' > /tmp/fhir-warmup.json \
    && (${TOOLS_PREFIX}/bin/fhir-validator /tmp/fhir-warmup.json -version 4.0.1 -tx n/a || true) \
    && (${TOOLS_PREFIX}/bin/fhir-validator /tmp/fhir-warmup.json -version 5.0.0 -tx n/a || true) \
    && ls ${TOOLS_PREFIX}/share/fhir/.fhir/packages | grep -q '^hl7.fhir.r4.core#4.0.1$' \
    && ls ${TOOLS_PREFIX}/share/fhir/.fhir/packages | grep -q '^hl7.fhir.r5.core#5.0.0$' \
    && rm /tmp/fhir-warmup.json \
    && chmod -R a+rwX ${TOOLS_PREFIX}/share/fhir

# cb2xml (MFX-23.4, #4142) — the bmTas/cb2xml release jar, invoked through a `cb2xml` wrapper. The jar
# has no Main-Class, so the wrapper names the command-line class (net.sf.cb2xml.Cb2Xml). It checks an
# emitted COBOL copybook (app.cobolcopybook_cb2xml); the smoke test parses a one-record copybook.
RUN curl -fsSL "https://github.com/bmTas/cb2xml/releases/download/${CB2XML_VERSION}/cb2xml.jar" \
      -o ${TOOLS_PREFIX}/lib/cb2xml.jar \
    && printf '#!/bin/sh\nexec java -cp %s/lib/cb2xml.jar net.sf.cb2xml.Cb2Xml "$@"\n' "${TOOLS_PREFIX}" \
      > ${TOOLS_PREFIX}/bin/cb2xml \
    && chmod +x ${TOOLS_PREFIX}/bin/cb2xml \
    && printf '       01  SMOKE.\n           05  SMOKE-ID PIC X(4).\n' > /tmp/smoke.cpy \
    && ${TOOLS_PREFIX}/bin/cb2xml -cobol /tmp/smoke.cpy -xml /tmp/smoke.xml \
    && grep -q 'name="SMOKE-ID"' /tmp/smoke.xml \
    && rm /tmp/smoke.cpy /tmp/smoke.xml

# Liquibase (MFX-35.3, #4313) — the official CLI tarball, unpacked under the tools prefix behind a
# `liquibase` wrapper (it runs on the JRE above). The commercial extensions and the JDBC drivers an offline
# `validate` never loads (~330 MB of the tarball) are removed. It checks an emitted formatted-SQL changelog with
# `validate` against an offline database (app.liquibase_validation); the smoke test validates a
# one-changeset changelog the same way. Analytics and the banner are off for every run.
RUN mkdir -p ${TOOLS_PREFIX}/lib/liquibase \
    && curl -fsSL "https://github.com/liquibase/liquibase/releases/download/v${LIQUIBASE_VERSION}/liquibase-${LIQUIBASE_VERSION}.tar.gz" \
      | tar -xz -C ${TOOLS_PREFIX}/lib/liquibase \
    && rm -rf ${TOOLS_PREFIX}/lib/liquibase/internal/extensions/* ${TOOLS_PREFIX}/lib/liquibase/examples \
      ${TOOLS_PREFIX}/lib/liquibase/internal/lib/snowflake-jdbc.jar ${TOOLS_PREFIX}/lib/liquibase/internal/lib/sqlite-jdbc.jar \
      ${TOOLS_PREFIX}/lib/liquibase/internal/lib/jcc.jar ${TOOLS_PREFIX}/lib/liquibase/internal/lib/ojdbc8.jar \
      ${TOOLS_PREFIX}/lib/liquibase/internal/lib/mssql-jdbc.jar ${TOOLS_PREFIX}/lib/liquibase/internal/lib/jaybird.jar \
    && printf '#!/bin/sh\nexport LIQUIBASE_ANALYTICS_ENABLED=false LIQUIBASE_SHOW_BANNER=false\nexec %s/lib/liquibase/liquibase "$@"\n' "${TOOLS_PREFIX}" \
      > ${TOOLS_PREFIX}/bin/liquibase \
    && chmod +x ${TOOLS_PREFIX}/bin/liquibase \
    && mkdir -p /tmp/lb-smoke \
    && printf -- '--liquibase formatted sql\n\n--changeset smoke:1\nCREATE TABLE smoke (id INTEGER);\n' \
      > /tmp/lb-smoke/smoke.changelog.sql \
    && (cd /tmp/lb-smoke && HOME=/tmp/lb-smoke ${TOOLS_PREFIX}/bin/liquibase --changelog-file=smoke.changelog.sql \
      --url=offline:postgresql --search-path=/tmp/lb-smoke validate) \
    && rm -rf /tmp/lb-smoke

# jing (MFX-22.3, #4134) — the relaxng/jing-trang validator, from Maven Central, behind a `jing` wrapper
# (com.thaiopensource.relaxng.util.Driver; `-c` reads the compact syntax). Given a grammar and no
# instance it checks the grammar itself (app.relaxng_jing). isorelax and Xerces are the libraries jing
# loads for that; Saxon is only for Schematron, which the check does not use. The smoke test checks one
# grammar in each syntax.
RUN curl -fsSL "https://repo1.maven.org/maven2/org/relaxng/jing/${JING_VERSION}/jing-${JING_VERSION}.jar" \
      -o ${TOOLS_PREFIX}/lib/jing.jar \
    && curl -fsSL "https://repo1.maven.org/maven2/isorelax/isorelax/${ISORELAX_VERSION}/isorelax-${ISORELAX_VERSION}.jar" \
      -o ${TOOLS_PREFIX}/lib/isorelax.jar \
    && curl -fsSL "https://repo1.maven.org/maven2/xerces/xercesImpl/${XERCES_VERSION}/xercesImpl-${XERCES_VERSION}.jar" \
      -o ${TOOLS_PREFIX}/lib/xercesImpl.jar \
    && printf '#!/bin/sh\nexec java -cp %s/lib/jing.jar:%s/lib/isorelax.jar:%s/lib/xercesImpl.jar com.thaiopensource.relaxng.util.Driver "$@"\n' "${TOOLS_PREFIX}" "${TOOLS_PREFIX}" "${TOOLS_PREFIX}" \
      > ${TOOLS_PREFIX}/bin/jing \
    && chmod +x ${TOOLS_PREFIX}/bin/jing \
    && printf '<element name="smoke" xmlns="http://relaxng.org/ns/structure/1.0" datatypeLibrary="http://www.w3.org/2001/XMLSchema-datatypes"><data type="int"><param name="minInclusive">0</param></data></element>\n' > /tmp/smoke.rng \
    && ${TOOLS_PREFIX}/bin/jing /tmp/smoke.rng \
    && printf 'datatypes xsd = "http://www.w3.org/2001/XMLSchema-datatypes"\nstart = element smoke { xsd:int { minInclusive = "0" } }\n' > /tmp/smoke.rnc \
    && ${TOOLS_PREFIX}/bin/jing -c /tmp/smoke.rnc \
    && rm /tmp/smoke.rng /tmp/smoke.rnc

# The toolchain manifest (FMT-1.3, #5414): the exact pins of every HARD Node dependency. It is
# copied in first so the `npm install` below installs its `dependencies` (currently
# `@asyncapi/parser`, `typescript`, `zod`, `@trpc/server`, `@dbml/core` and `prisma`) alongside the
# optional CLIs.
# Vendoring them this way is what makes AsyncAPI, TypeScript types and Zod formats the image
# cannot ship without: the build smoke-tests all three a few lines down, and
# app.toolchain_selfcheck refuses to start without them.
COPY apiome-rest/toolchain/package.json ${TOOLS_PREFIX}/lib/node/package.json

# Install and smoke-test the toolchain with the node (and npm) the runtime stage ships, copied from
# uideps: the image runs these tools on that node, and `prisma` (a hard dependency since MFX-35.2)
# refuses to install on an old Node (its preinstall checks the version). The links mirror the
# official node image's layout.
COPY --from=uideps /usr/local/bin/node /usr/local/bin/node
COPY --from=uideps /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && node --version && npm --version

# tsp (TypeSpec compiler, with the @typespec/http, rest, openapi3 and versioning libraries a
# compile resolves through the staged project's node_modules link — MFI-14.1) + asyncapi CLI +
# @graphql-inspector/core — Node packages installed
# into the tools prefix and wrapped so the runtime invokes them with its own node (no global npm
# needed at runtime). `@asyncapi/parser` (from the manifest above) backs the MFI-8.1
# parse/validate/dereference wrapper below; `@graphql-inspector/core` (+ its `graphql` peer)
# backs the MFI-10.5 breaking-change wrapper.
RUN npm install --prefix ${TOOLS_PREFIX}/lib/node --no-audit --no-fund \
      "@typespec/compiler@${TSP_VERSION}" "@typespec/http@${TSP_VERSION}" "@typespec/rest@${TSP_VERSION}" \
      "@typespec/openapi3@${TSP_VERSION}" "@typespec/versioning@${TSP_VERSION}" \
      "@asyncapi/cli@${ASYNCAPI_VERSION}" \
      "@asyncapi/diff@${ASYNCAPI_DIFF_VERSION}" \
      "graphql@${GRAPHQL_JS_VERSION}" "@graphql-inspector/core@${GRAPHQL_INSPECTOR_VERSION}" \
      "@stoplight/spectral-cli@${SPECTRAL_VERSION}" "@redocly/cli@${REDOCLY_VERSION}" \
    && printf '#!/bin/sh\nexec node %s/lib/node/node_modules/@typespec/compiler/cmd/tsp.js "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/tsp \
    && printf '#!/bin/sh\nexec node %s/lib/node/node_modules/@asyncapi/cli/bin/run.js "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/asyncapi \
    && printf '#!/bin/sh\nexec node %s/lib/node/node_modules/@stoplight/spectral-cli/dist/index.js "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/spectral \
    && printf '#!/bin/sh\nexec node %s/lib/node/node_modules/@redocly/cli/bin/cli.js "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/redocly \
    && chmod +x ${TOOLS_PREFIX}/bin/tsp ${TOOLS_PREFIX}/bin/asyncapi \
       ${TOOLS_PREFIX}/bin/spectral ${TOOLS_PREFIX}/bin/redocly

# AsyncAPI parse/validate/dereference wrapper (MFI-8.1, #3759), diff/breaking wrapper (MFI-8.4,
# #3762), and the GraphQL breaking-change wrapper (MFI-10.5, #3774). Each Node script lives
# beside the installed node_modules so it resolves `@asyncapi/parser` / `@asyncapi/diff` /
# `@graphql-inspector/core` by bare specifier; a thin wrapper on PATH lets app.toolchain_runner
# invoke each by bare name exactly like the other tools.
COPY apiome-rest/toolchain/asyncapi-parse.mjs ${TOOLS_PREFIX}/lib/node/asyncapi-parse.mjs
COPY apiome-rest/toolchain/asyncapi-diff.mjs ${TOOLS_PREFIX}/lib/node/asyncapi-diff.mjs
COPY apiome-rest/toolchain/graphql-inspector-diff.mjs ${TOOLS_PREFIX}/lib/node/graphql-inspector-diff.mjs
# TypeScript type-declaration extractor (FMT-8.1, #5462): resolves `typescript` from the
# manifest's node_modules beside it, exactly like the AsyncAPI parser wrapper.
COPY apiome-rest/toolchain/typescript-types-extract.mjs ${TOOLS_PREFIX}/lib/node/typescript-types-extract.mjs
# Zod schema extractor (FMT-8.2, #5463): evaluates user modules, so it re-executes itself under
# Node's permission model with read access to this directory only (see the script's header).
COPY apiome-rest/toolchain/zod-extract.mjs ${TOOLS_PREFIX}/lib/node/zod-extract.mjs
# DBML and Prisma validators (MFX-35.2, #4312): check the SQL DDL export's DBML and Prisma outputs
# with the manifest's `@dbml/core` and `prisma`, resolved from the node_modules beside them.
COPY apiome-rest/toolchain/dbml-validate.mjs ${TOOLS_PREFIX}/lib/node/dbml-validate.mjs
COPY apiome-rest/toolchain/prisma-validate.mjs ${TOOLS_PREFIX}/lib/node/prisma-validate.mjs
RUN printf '#!/bin/sh\nexec node %s/lib/node/asyncapi-parse.mjs "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/asyncapi-parser \
    && printf '#!/bin/sh\nexec node %s/lib/node/typescript-types-extract.mjs "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/typescript-types-extract \
    && printf '#!/bin/sh\nexec node %s/lib/node/zod-extract.mjs "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/zod-extract \
    && printf '#!/bin/sh\nexec node %s/lib/node/asyncapi-diff.mjs "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/asyncapi-diff \
    && printf '#!/bin/sh\nexec node %s/lib/node/graphql-inspector-diff.mjs "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/graphql-inspector-diff \
    && printf '#!/bin/sh\nexec node %s/lib/node/dbml-validate.mjs "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/dbml-validate \
    && printf '#!/bin/sh\nexec node %s/lib/node/prisma-validate.mjs "$@"\n' "${TOOLS_PREFIX}" > ${TOOLS_PREFIX}/bin/prisma-validate \
    && chmod +x ${TOOLS_PREFIX}/bin/asyncapi-parser ${TOOLS_PREFIX}/lib/node/asyncapi-parse.mjs \
       ${TOOLS_PREFIX}/bin/typescript-types-extract ${TOOLS_PREFIX}/lib/node/typescript-types-extract.mjs \
       ${TOOLS_PREFIX}/bin/zod-extract ${TOOLS_PREFIX}/lib/node/zod-extract.mjs \
       ${TOOLS_PREFIX}/bin/asyncapi-diff ${TOOLS_PREFIX}/lib/node/asyncapi-diff.mjs \
       ${TOOLS_PREFIX}/bin/graphql-inspector-diff ${TOOLS_PREFIX}/lib/node/graphql-inspector-diff.mjs \
       ${TOOLS_PREFIX}/bin/dbml-validate ${TOOLS_PREFIX}/lib/node/dbml-validate.mjs \
       ${TOOLS_PREFIX}/bin/prisma-validate ${TOOLS_PREFIX}/lib/node/prisma-validate.mjs

# Hard-dependency smoke test (FMT-1.3, #5414). The AsyncAPI, TypeScript-types and Zod adapters
# have no fallback reader, so a broken or missing `asyncapi-parser`, `typescript-types-extract`
# or `zod-extract` costs the image a shipped format. Prove *at build time*
# that the wrapper loads `@asyncapi/parser` and parses a document, instead of discovering it on
# the first import in production. A failure here fails the build — which is the point.
# The smoke test runs on the runtime stage's node (copied in above the toolchain install), whose
# permission model `zod-extract` sandboxes itself with.
RUN ${TOOLS_PREFIX}/bin/asyncapi-parser --version \
    && echo '{"asyncapi":"2.6.0","info":{"title":"toolchain smoke test","version":"1.0.0"},"channels":{}}' \
       | ${TOOLS_PREFIX}/bin/asyncapi-parser > /tmp/asyncapi-smoke.json \
    && grep -q '"ok":true' /tmp/asyncapi-smoke.json \
    && rm -f /tmp/asyncapi-smoke.json \
    && ${TOOLS_PREFIX}/bin/typescript-types-extract --version \
    && echo '{"files":{"smoke.d.ts":"export interface Smoke { id: string }"},"root":"smoke.d.ts"}' \
       | ${TOOLS_PREFIX}/bin/typescript-types-extract > /tmp/typescript-smoke.json \
    && grep -q '"ok":true' /tmp/typescript-smoke.json \
    && rm -f /tmp/typescript-smoke.json \
    && ${TOOLS_PREFIX}/bin/zod-extract --version \
    && echo '{"files":{"smoke.ts":"import { z } from \"zod\"; export const Smoke = z.object({ id: z.string() });"},"root":"smoke.ts"}' \
       | ${TOOLS_PREFIX}/bin/zod-extract > /tmp/zod-smoke.json \
    && grep -q '"ok":true' /tmp/zod-smoke.json \
    && echo '{"files":{"r.ts":"import { initTRPC } from \"@trpc/server\"; import { z } from \"zod\"; const t = initTRPC.create(); export const appRouter = t.router({ ping: t.procedure.input(z.string()).query(() => 1) });"},"root":"r.ts","routers":true}' \
       | ${TOOLS_PREFIX}/bin/zod-extract > /tmp/trpc-smoke.json \
    && grep -q '"path":"ping"' /tmp/trpc-smoke.json \
    && rm -f /tmp/zod-smoke.json /tmp/trpc-smoke.json \
    && ${TOOLS_PREFIX}/bin/dbml-validate --version \
    && printf 'Table smoke {\n  id int [pk]\n}\n' \
       | ${TOOLS_PREFIX}/bin/dbml-validate > /tmp/dbml-smoke.json \
    && grep -q '"ok":true' /tmp/dbml-smoke.json \
    && ${TOOLS_PREFIX}/bin/prisma-validate --version \
    && printf 'datasource db {\n  provider = "postgresql"\n}\nmodel Smoke {\n  id Int @id\n}\n' \
       | ${TOOLS_PREFIX}/bin/prisma-validate > /tmp/prisma-smoke.json \
    && grep -q '"ok":true' /tmp/prisma-smoke.json \
    && rm -f /tmp/dbml-smoke.json /tmp/prisma-smoke.json

# Typed configuration smoke test (FMT-8.5, #5466): each evaluator runs and evaluates a one-line
# schema, so a broken download fails the build instead of the first CUE, Pkl or Dhall import.
RUN ${TOOLS_PREFIX}/bin/cue version \
    && printf 'package smoke\n#Smoke: {id: string}\n' > /tmp/smoke.cue \
    && ${TOOLS_PREFIX}/bin/cue export --out jsonschema -e '#Smoke' /tmp/smoke.cue | grep -q '"id"' \
    && ${TOOLS_PREFIX}/bin/pkl --version \
    && printf 'class Smoke { id: String }\n' > /tmp/smoke.pkl \
    && ${TOOLS_PREFIX}/bin/pkl eval --no-cache -x 'import("pkl:reflect").Class(Smoke).properties.keys' /tmp/smoke.pkl | grep -q id \
    && ${TOOLS_PREFIX}/bin/dhall version \
    && echo '{ Smoke = { id : Text } }' | ${TOOLS_PREFIX}/bin/dhall --plain | ${TOOLS_PREFIX}/bin/dhall encode --json | grep -q '"id"' \
    && rm -f /tmp/smoke.cue /tmp/smoke.pkl

# drafter — API Blueprint parser; no official static binary, so build the pinned tag from
# source and install just the resulting CLI. The `drafter` CMake target is the static library
# (libdrafter.a); the command-line tool is the `drafter-cli` target, whose executable is named
# `drafter` (OUTPUT_NAME) and lands in the `src/` subdir of the build tree.
RUN git clone --depth 1 --branch "v${DRAFTER_VERSION}" --recursive \
      https://github.com/apiaryio/drafter.git /tmp/drafter \
    && cmake -S /tmp/drafter -B /tmp/drafter/build -DCMAKE_BUILD_TYPE=Release \
    && cmake --build /tmp/drafter/build --target drafter-cli -j "$(nproc)" \
    && cp /tmp/drafter/build/src/drafter ${TOOLS_PREFIX}/bin/drafter \
    && chmod +x ${TOOLS_PREFIX}/bin/drafter \
    && rm -rf /tmp/drafter

# capnp — Cap'n Proto compiler (MFX-30.2). No official static binary, so build the pinned release
# tarball and install just the `capnp` tool (the `capnp_tool` CMake target). BUILD_SHARED_LIBS=OFF
# links it statically, so the runtime stage needs nothing beyond libstdc++.
RUN curl -fsSL "https://capnproto.org/capnproto-c++-${CAPNP_VERSION}.tar.gz" | tar -xz -C /tmp \
    && cmake -S /tmp/capnproto-c++-${CAPNP_VERSION} -B /tmp/capnp-build -DCMAKE_BUILD_TYPE=Release \
         -DBUILD_TESTING=OFF -DBUILD_SHARED_LIBS=OFF -DWITH_OPENSSL=OFF -DWITH_ZLIB=OFF \
    && cmake --build /tmp/capnp-build --target capnp_tool -j "$(nproc)" \
    && cp /tmp/capnp-build/src/capnp/capnp ${TOOLS_PREFIX}/bin/capnp \
    && chmod +x ${TOOLS_PREFIX}/bin/capnp \
    && rm -rf /tmp/capnproto-c++-${CAPNP_VERSION} /tmp/capnp-build \
    && printf '@0x8f1d5c3a2b4e6d70;\nstruct Smoke { id @0 :Text; }\n' > /tmp/smoke.capnp \
    && ${TOOLS_PREFIX}/bin/capnp compile -o- /tmp/smoke.capnp > /dev/null \
    && rm -f /tmp/smoke.capnp

# kubeconform — Kubernetes manifest validator (MFX-21.6). Static release binary under lib/, plus the
# apiextensions.k8s.io/v1 CustomResourceDefinition JSON Schema cached under share/kubeconform so the
# check needs no network; the bin/ wrapper points -schema-location at that cache (app.k8s_kubeconform).
# yannh/kubernetes-json-schema no longer publishes a standalone schema for the CRD kind itself (only
# its sub-objects), so the strict standalone file is built from the kind's schema and
# `_definitions.json`, which it still publishes, by toolchain/k8s-standalone-schema.mjs.
COPY apiome-rest/toolchain/k8s-standalone-schema.mjs ${TOOLS_PREFIX}/lib/node/k8s-standalone-schema.mjs
RUN mkdir -p ${TOOLS_PREFIX}/share/kubeconform/master-standalone-strict /tmp/k8s-schema \
    && curl -fsSL "https://github.com/yannh/kubeconform/releases/download/v${KUBECONFORM_VERSION}/kubeconform-linux-${TARGETARCH}.tar.gz" \
      | tar -xz -C ${TOOLS_PREFIX}/lib kubeconform \
    && curl -fsSL "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/master/master/customresourcedefinition-apiextensions-v1.json" \
      -o /tmp/k8s-schema/customresourcedefinition-apiextensions-v1.json \
    && curl -fsSL "https://raw.githubusercontent.com/yannh/kubernetes-json-schema/master/master/_definitions.json" \
      -o /tmp/k8s-schema/_definitions.json \
    && node ${TOOLS_PREFIX}/lib/node/k8s-standalone-schema.mjs \
      /tmp/k8s-schema/customresourcedefinition-apiextensions-v1.json /tmp/k8s-schema/_definitions.json \
      ${TOOLS_PREFIX}/share/kubeconform/master-standalone-strict/customresourcedefinition-apiextensions-v1.json \
    && rm -rf /tmp/k8s-schema \
    && printf '#!/bin/sh\nexec %s/lib/kubeconform -schema-location "%s/share/kubeconform/{{ .NormalizedKubernetesVersion }}-standalone{{ .StrictSuffix }}/{{ .ResourceKind }}{{ .KindSuffix }}.json" "$@"\n' "${TOOLS_PREFIX}" "${TOOLS_PREFIX}" \
      > ${TOOLS_PREFIX}/bin/kubeconform \
    && chmod +x ${TOOLS_PREFIX}/lib/kubeconform ${TOOLS_PREFIX}/bin/kubeconform \
    && printf 'apiVersion: apiextensions.k8s.io/v1\nkind: CustomResourceDefinition\nmetadata: {name: widgets.example.com}\nspec: {group: example.com, scope: Namespaced, names: {kind: Widget, plural: widgets}, versions: [{name: v1, served: true, storage: true, schema: {openAPIV3Schema: {type: object}}}]}\n' \
      | ${TOOLS_PREFIX}/bin/kubeconform -strict -summary -

# thrift — Apache Thrift compiler (MFX-25.1). No official Linux binary, so build only the compiler from
# the pinned release tarball (BUILD_LIBRARIES=OFF: no language runtimes); it needs flex and bison.
RUN apt-get update && apt-get install -y --no-install-recommends flex bison && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL "https://archive.apache.org/dist/thrift/${THRIFT_VERSION}/thrift-${THRIFT_VERSION}.tar.gz" \
       | tar -xz -C /tmp \
    && cmake -S /tmp/thrift-${THRIFT_VERSION} -B /tmp/thrift-build -DCMAKE_BUILD_TYPE=Release \
         -DBUILD_COMPILER=ON -DBUILD_LIBRARIES=OFF -DBUILD_TESTING=OFF -DBUILD_TUTORIALS=OFF \
         -DCMAKE_EXE_LINKER_FLAGS="-static-libstdc++ -static-libgcc" \
    && cmake --build /tmp/thrift-build --target thrift-compiler -j "$(nproc)" \
    && cp "$(find /tmp/thrift-build -type f -name thrift -perm -u+x | head -n 1)" ${TOOLS_PREFIX}/bin/thrift \
    && chmod +x ${TOOLS_PREFIX}/bin/thrift \
    && rm -rf /tmp/thrift-${THRIFT_VERSION} /tmp/thrift-build \
    && printf 'struct Smoke {\n  1: required string id,\n}\n' > /tmp/smoke.thrift \
    && ${TOOLS_PREFIX}/bin/thrift -o /tmp --gen json /tmp/smoke.thrift \
    && rm -rf /tmp/smoke.thrift /tmp/gen-json

# flatc — FlatBuffers compiler (MFX-30.1). Official release binaries are x86_64 only, so build just the
# `flatc` target from the pinned source tag (no flatlib, flathash or tests) for every TARGETARCH.
RUN curl -fsSL "https://github.com/google/flatbuffers/archive/refs/tags/v${FLATC_VERSION}.tar.gz" \
       | tar -xz -C /tmp \
    && cmake -S /tmp/flatbuffers-${FLATC_VERSION} -B /tmp/flatc-build -DCMAKE_BUILD_TYPE=Release \
         -DFLATBUFFERS_BUILD_TESTS=OFF -DFLATBUFFERS_BUILD_FLATLIB=OFF -DFLATBUFFERS_BUILD_FLATHASH=OFF \
         -DCMAKE_EXE_LINKER_FLAGS="-static-libstdc++ -static-libgcc" \
    && cmake --build /tmp/flatc-build --target flatc -j "$(nproc)" \
    && cp /tmp/flatc-build/flatc ${TOOLS_PREFIX}/bin/flatc \
    && chmod +x ${TOOLS_PREFIX}/bin/flatc \
    && rm -rf /tmp/flatbuffers-${FLATC_VERSION} /tmp/flatc-build \
    && printf 'table Smoke {\n  id: string (id: 0);\n}\nroot_type Smoke;\n' > /tmp/smoke.fbs \
    && ${TOOLS_PREFIX}/bin/flatc --binary --schema -o /tmp /tmp/smoke.fbs \
    && rm -f /tmp/smoke.fbs /tmp/smoke.bfbs

# ── Stage 2: runtime — Python REST API + a Node runtime to execute the TS import worker ──
FROM python:3.12-slim

WORKDIR /app

# libpq5 for psycopg; nodejs to run the tsx-based spec-import worker. Create the non-root
# user up front so the workspace copies below can be chowned in a single layer.
# libpq5 for psycopg; libstdc++6 for native tools (buf/rover/drafter); libatomic1 for node, which
# links libatomic.so.1 (Node 26+); libgmp10 for dhall (FMT-8.5); default-jre-headless
# for the AMF jar wrapper (MFI-5.2). smithy's CLI ships its own runtime, so it needs no JRE.
# omniidl + cyclonedds-tools (idlc): the OMG IDL compilers that check an emitted .idl (MFX-28.3) — the
# Debian packages, smoke-tested below; both are optional tools (without them the reader re-parses).
RUN apt-get update && apt-get install -y --no-install-recommends \
      libpq5 \
      libstdc++6 \
      libatomic1 \
      libgmp10 \
      default-jre-headless \
      omniidl \
      cyclonedds-tools \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir /tmp/idl-smoke && printf 'module Smoke { struct S { long id; }; };\n' > /tmp/idl-smoke/s.idl \
    && (cd /tmp/idl-smoke && omniidl s.idl && idlc s.idl) \
    && rm -rf /tmp/idl-smoke \
    && useradd --create-home --uid 1000 appuser

# Node.js runtime for the tsx spec-import worker. Copy the binary from the Node build stage
# (a real /usr/local/bin/node) rather than relying on Debian's nodejs package, whose layout
# (e.g. /usr/bin/nodejs vs /usr/bin/node) broke the worker's `#!/usr/bin/env node` shebang.
# Run it once here, so a shared library the binary needs and this base lacks fails the build rather
# than the container's startup self-check.
COPY --from=uideps /usr/local/bin/node /usr/local/bin/node
RUN node --version

# Python dependencies (requirements.txt + extras from pyproject.toml)
COPY apiome-rest/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    bcrypt==4.2.0 \
    email-validator==2.2.0

# Lay the apiome-ui workspace out at "/" so it matches what spec_import_engine resolves:
# _REPO_ROOT = parents[3] of /app/src/app/spec_import_engine.py == "/", so ui_root == /apiome-ui.
# /node_modules holds the hoisted deps (incl. tsx); /apiome-ui/node_modules holds the
# workspace-local .bin/tsx symlink that the worker invocation below points at.
COPY --from=uideps --chown=appuser:appuser /repo/node_modules /node_modules
COPY --from=uideps --chown=appuser:appuser /repo/apiome-ui /apiome-ui

# Polyglot toolchain binaries (MFI-5.2, #3751). Copy the whole bundled-tools tree and put its
# bin/ on PATH so the toolchain runner resolves
# buf/tsp/smithy/drafter/amf/asyncapi/asyncapi-parser/typescript-types-extract/zod-extract/cue/pkl/dhall/asyncapi-diff/rover/graphql-inspector-diff/
# spectral/vacuum/redocly/kubeconform by name. The tree is read-only to the app user (owned by root); the
# runner never writes to it.
COPY --from=tools /opt/apiome-tools /opt/apiome-tools

# Application
COPY --chown=appuser:appuser apiome-rest/src/ /app/src/

USER appuser

ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    NODE_ENV=production \
    # Put the bundled toolchain (MFI-5.2) ahead of the system path so the runner resolves
    # buf/tsp/smithy/drafter/amf/asyncapi/asyncapi-parser/typescript-types-extract/zod-extract/cue/pkl/dhall/asyncapi-diff/rover/graphql-inspector-diff/
    # spectral/vacuum/redocly/kubeconform by bare name. A deployment can still point any
    # APIOME_<TOOL>_BIN at a custom binary; an absent tool degrades that format to
    # "unavailable" (surfaced by GET /v1/ops/toolchain) rather than failing the service.
    PATH=/opt/apiome-tools/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    # The worker runs with cwd "/", so tsx can't auto-discover apiome-ui/tsconfig.json;
    # point it there explicitly so the workspace path aliases (@/* -> ./src/*, @lib/* -> ./lib/*)
    # used by the import lib chain resolve.
    TSX_TSCONFIG_PATH=/apiome-ui/tsconfig.json \
    # Pin the spec-import worker invocation (resolver's #1 choice) so it does not depend on
    # yarn/npm being on PATH or on workspace .bin symlink hoisting. cwd for this override is the
    # repo root ("/"): node resolves the bare `tsx` loader from /node_modules, and tsx resolves
    # the worker's relative imports against /apiome-ui and its tsconfig paths.
    SPEC_IMPORT_WORKER_ARGV='["node","--import","tsx","apiome-ui/scripts/rest-spec-import-worker.ts"]' \
    # Hard-dependency enforcement (FMT-1.3, #5414). This image *ships* the required toolchain,
    # so a container where `asyncapi-parser`, `typescript-types-extract`, `zod-extract`, `cue`, `pkl` or
    # `dhall` cannot run is broken,
    # not merely degraded: the startup self-check logs the resolved versions and refuses to
    # start rather than serving with a shipped format silently missing. Set
    # APIOME_REQUIRE_TOOLCHAIN=0 only for a deliberately slimmed deployment that accepts losing
    # AsyncAPI, TypeScript-types, Zod, CUE, Pkl and Dhall import.
    APIOME_REQUIRE_TOOLCHAIN=1

EXPOSE 8000

# Process roles (JOB-1.3, #7901). This command serves the REST API in the role APIOME_ROLE names:
# `all` (default — the API plus every background sweep, for a single container) or `api` (the API
# only). The same image runs the background roles with a different command and no published port:
#   python -m app worker      # drains the work queues; health + metrics on APIOME_ROLE_HEALTH_PORT (8001)
#   python -m app scheduler   # runs the timed sweeps; health + metrics on 8001
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
