# apiome-cli

Command-line client for the [Apiome](https://github.com/KenSuenobu/apiome) REST API. Import OpenAPI, Arazzo, and JSON Schema documents, list tenant resources, and manage configuration from the terminal.

Follows [clig.dev](https://clig.dev/) guidelines: structured help (`help`, `-h` / `--help`), sensible exit codes, human-readable tables on stdout, and diagnostics on stderr.

## Install

On Linux or macOS (Windows: WSL), install the `apiome` command with one line:

```bash
curl -fsSL https://get.apiome.dev -o get-apiome.sh
sh ./get-apiome.sh
```

The script is [`install.sh`](install.sh) in this folder, served at `get.apiome.dev`; it is POSIX `sh`
(dash on Debian/Ubuntu). It installs [uv](https://docs.astral.sh/uv/) if needed, then installs `apiome`
as an isolated uv tool (its own Python 3.12+) with the exact dependency versions in `uv.lock`, and checks
that the command starts. By default the install is system-wide — the tool in `/opt/apiome`, the command
in `/usr/bin` (`/usr/local/bin` on macOS) — using `sudo` unless run as root; `--user` installs into
`~/.local/bin` instead. Re-run it to upgrade. Options — `--version <tag|branch|commit>`, `--repo <url>`,
`--user`, `--bin-dir <dir>`, `--no-modify-path`, `--uninstall` — go after the script name, or after
`sh -s --` when piped (for example `curl -fsSL https://get.apiome.dev | sh -s -- --uninstall`); see
`--help`.

### From the monorepo (development)

**Requirements:** Python ≥ 3.12, [uv](https://docs.astral.sh/uv/) (recommended).

```bash
cd apiome-cli
uv sync
uv run apiome --version
```

`uv sync` installs the `apiome` console script into `.venv/bin`. Use `uv run apiome …`, `.venv/bin/apiome …`, or activate the virtual environment before calling `apiome` directly.

From the repository root via Turborepo:

```bash
yarn cli:build
yarn cli:test
```

### Run script

`run.sh` loads `.env` from this package, ensures the local `.venv` exists, and runs the CLI:

```bash
cd packages/apiome-cli
./run.sh --version
./run.sh doctor
./run.sh projects list
```

With **no arguments**, `run.sh` starts an interactive prompt (`apiome>`) when stdin is a TTY, or reads **one command per line** from stdin (batch mode):

```bash
./run.sh
apiome> doctor
apiome> projects list
apiome> exit

printf '%s\n' "doctor" "projects list" | ./run.sh
```

Equivalent via Yarn: `yarn run` from `packages/apiome-cli`.

## Configuration

Settings resolve in this order (highest wins first):

1. CLI flags (`--base-url`, `--tenant`, `--api-key`, `--session-token`, `--env-file`)
2. Environment variables (`APIOME_*`)
3. A dotenv file, only when you name one with `--env-file` (no `.env` is read implicitly: a `.env` in a cloned repository must not be able to redirect your saved key)
4. User config file (`$XDG_CONFIG_HOME/apiome/config.toml`, default `~/.config/apiome/config.toml`)
5. Built-in defaults (`base_url` → `http://localhost:8000`)

### Environment variables

| Variable | Description |
|----------|-------------|
| `APIOME_BASE_URL` | REST API base URL (default `http://localhost:8000`) |
| `APIOME_TENANT_ID` | Tenant UUID (optional; some operations need tenant scope) |
| `APIOME_API_KEY` | API key sent as `X-API-Key` (required for Tier 2 API-key-authenticated commands/routes, including list/import and `api-keys`) |
| `APIOME_SESSION_TOKEN` | UI session bearer token from `POST /auth/login` (required for `auth`, `tokens`, and `integrations` commands) |
| `PACT_BROKER_BASE_URL` | `apiome pact` only: the broker base URL `https://<api>/v1/tenants/<tenant>/pact-broker` (names the API and the workspace); wins over `APIOME_BASE_URL` / `APIOME_TENANT_ID`, loses to the root `--base-url` and the command's `--broker-base-url` |
| `PACT_BROKER_TOKEN` | `apiome pact` only: the workspace API key; wins over `APIOME_API_KEY`, loses to `--api-key` and `--broker-token` |
| `NO_COLOR` | Set to any non-empty value to disable colour ([no-color.org](https://no-color.org)) |
| `APIOME_NO_COLOR` | Disable colour for this tool only |
| `FORCE_COLOR` | Emit colour even when stdout is not a terminal (CI log viewers that render ANSI) |
| `TERM=dumb` | Treated as "no colour", like every other well-behaved terminal program |

Copy the package template and edit values:

```bash
cd packages/apiome-cli
cp .env.example .env
# edit APIOME_BASE_URL, APIOME_TENANT_ID, APIOME_API_KEY
```

Or export variables for a single shell session:

```bash
export APIOME_BASE_URL=https://api.example.com
export APIOME_API_KEY=obj_your_key_here
```

Use a dotenv file for one invocation:

```bash
apiome --env-file /path/to/staging.env doctor
```

### Where the saved key may go

`apiome login` and `apiome config set api-key` record the server the key was issued for
(`api_key_base_url` in `config.toml`). If the resolved base URL has a different origin, the CLI
refuses to send the saved key unless you pass `--yes`. Plain `http://` to a non-loopback host is
refused unless you pass `--insecure-http`, and `--insecure` prints a warning on stderr.

### Credentials without putting them in `argv`

A secret passed as a flag is visible to every other process on the machine through `ps`,
and it lands in shell history and CI logs. Prefer the file forms, which also accept `-`
to read stdin:

```bash
# from a file
apiome --api-key-file ~/.secrets/apiome.key projects list

# from a pipe, so the value never touches the filesystem either
pass show apiome/api-key | apiome --api-key-file - projects list
```

`--api-key` and `--session-token` still work and are unchanged. When both forms are given,
the file wins.

### Terminal behaviour

The CLI adapts to where its output is going, and every part of that is overridable:

| Flag | Effect |
|------|--------|
| `--no-color` | Never emit ANSI colour. Also honoured: `NO_COLOR`, `APIOME_NO_COLOR`, `TERM=dumb`, and any non-terminal stdout |
| `-q`, `--quiet` | Suppress non-essential messages. Errors on stderr and `--json` on stdout are unaffected |
| `--no-input` | Never prompt. A command that would ask for confirmation fails instead, naming the flag (`--yes`, `--force`) that proceeds non-interactively |
| `-d`, `--debug` | Show tracebacks on unexpected failures (`-v`/`--verbose` remain as aliases) |
| `--json` | Machine-readable output on stdout |
| `--no-progress` | Disable the stderr progress spinner |

Colour is off automatically when stdout is a pipe or a file, so `apiome ... | grep` and
redirected CI logs never receive escape codes.

Shell completion is available for bash, zsh, fish and PowerShell:

```bash
apiome --install-completion     # install for the current shell
apiome --show-completion        # print the script instead, to install it yourself
```

### User config file

Persist defaults with `apiome config` (writes `~/.config/apiome/config.toml`):

```bash
apiome config set base-url https://api.example.com
apiome config set api-key obj_your_key_here
apiome config show
apiome config unset tenant
```

You can also edit the file directly. Top-level keys or an `[apiome]` table are supported:

```toml
base_url = "https://api.example.com"
tenant_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
api_key = "obj_your_key_here"
```

```toml
[apiome]
base_url = "https://api.example.com"
api_key = "obj_your_key_here"
```

`config show` masks `api-key` and `session-token` values; commands other than `tokens create` do not print full secret values.

### Identity and personal access tokens

Auth commands use a session bearer token (from dashboard login or `POST /auth/login`), not the workspace API key:

```bash
export APIOME_SESSION_TOKEN=obj_sess_your_token_here

apiome config set session-token obj_sess_your_token_here
apiome auth whoami
apiome auth status
apiome auth tenants
apiome tokens list
apiome tokens create my-cli-token --scope read --scope write --ttl-days 30
apiome tokens revoke <pat-uuid>
```

`tokens create` prints the full PAT secret once in human mode; list and revoke never expose it.

### Workspace API keys and integrations

API key lifecycle commands use the workspace API key (`X-API-Key`). Integration status uses a session bearer token like `auth` and `tokens`:

```bash
export APIOME_API_KEY=obj_your_key_here
export APIOME_SESSION_TOKEN=obj_sess_your_token_here

apiome api-keys list
apiome list-api-keys
apiome api-keys list --type mcp --output json
apiome api-keys create --type browser --label "CI reader" --scope read,write --yes
apiome api-keys create --type mcp --label "Agent" --transport streamable_http --tools spec.list --yes
apiome api-keys show <key-uuid>
apiome api-keys rotate <key-uuid>
apiome api-keys revoke <key-uuid>
apiome integrations list
apiome integrations show github
```

`api-keys create` and `api-keys rotate` print the one-time secret once in human mode (`--output json` includes `secret`); list and show only show masked key prefixes. Use `--yes` to skip the create or revoke confirmation prompt in CI. `integrations show` flags re-auth when status is `expired`.

### Repository Store credentials

`repos` commands require a workspace API key (`X-API-Key`) and tenant scope (`APIOME_TENANT_ID` or `--tenant`). Registering via a linked Git account also requires a session bearer token (`APIOME_SESSION_TOKEN` or `--session-token`) to resolve `GET /dashboard/linked-accounts` and `GET /dashboard/linked-accounts/{id}/repositories`.

```bash
export APIOME_BASE_URL=http://localhost:8000
export APIOME_API_KEY=obj_dev_key
export APIOME_TENANT_ID=acme-corp
export APIOME_SESSION_TOKEN=obj_sess_your_token_here
```

## Examples

Replace placeholders such as `<uuid>` with values from your tenant. Tier 2 commands (list, import, get) require an API key via flag, env, `.env`, or `config set`.

### Help

```bash
apiome help
apiome help projects list
apiome --help
```

In interactive mode (`./run.sh`), type `help` or `help <subcommand>` at the `apiome>` prompt.

### Verify connectivity

```bash
# Anonymous health check (no API key)
apiome --base-url http://localhost:8000 health

# Probe reachability before configuring credentials
apiome doctor
```

### Configure once, reuse everywhere

```bash
export APIOME_BASE_URL=http://localhost:8000
export APIOME_API_KEY=obj_dev_key

apiome config set base-url http://localhost:8000
apiome config set api-key obj_dev_key
apiome config show
```

Override saved defaults for one invocation:

```bash
apiome --base-url http://localhost:8000 --api-key obj_dev_key projects list
```

### Format matrix (`apiome formats`)

One authoritative answer to *"what formats does this deployment support, in which directions, at
which versions?"*. `apiome formats` prints `GET /v1/formats/matrix` — one row per format, with the
direction, whether an import becomes a publishable Project or a catalog item, the accepted input
kinds, the declared version coverage, the file extensions, and whether the format's toolchain is
actually installed here:

```bash
apiome formats                          # every format, as a table
apiome formats --direction import       # only what Apiome can read (round-trips included)
apiome formats --direction export       # only what it can write
apiome formats --direction both         # only the formats that round-trip
apiome formats --paradigm event         # rest | rpc | event | graph | data_schema | agent
apiome formats --json                   # the endpoint's response, verbatim, for scripting
```

The `Runtime` column keeps two facts apart: a format Apiome does not support, and a format **this
deployment** is missing a binary for. Only the first is about the product — the second names the
tool. The generated `apiome-docs/docs/bring-in/supported-formats.md` page is rendered from the same response, so
the documentation, the API and this command cannot disagree.

`--json` prints the response unchanged, so a script piping it receives exactly what a partner
calling the endpoint receives.

### Import sources (registry dispatch)

List every import format the server has registered, then import any of them by
key — including formats that have no dedicated verb yet — with no new CLI code:

```bash
# List the registered import sources (formats)
apiome import --list
apiome --json import --list        # machine-readable

# Import by registry format key: apiome import <format> <input>
apiome import sample ./catalog.json
apiome import graphql ./schema.graphql        # GraphQL SDL (graph paradigm)
apiome import graphql --url https://example.com/schema.graphql
apiome import asyncapi ./asyncapi.yaml        # AsyncAPI 2.x/3.x event API
apiome import asyncapi --url https://example.com/asyncapi.yaml
apiome import grpc ./echo.proto               # gRPC / Protobuf .proto (rpc paradigm)
apiome import grpc --url https://example.com/echo.proto
apiome import har ./session.har               # HAR capture (inferred REST surface)
apiome import insomnia ./collection.yaml      # Insomnia v4 (JSON) / v5 (YAML) export
apiome import bruno ./my-collection.zip       # zipped Bruno folder (bruno.json + .bru files)
apiome import typespec ./shop-api/            # TypeSpec project directory (.tsp + tspconfig.yaml)
apiome import typespec ./shop-api.zip --root main.tsp
apiome import smithy ./weather.smithy           # Smithy IDL, a JSON AST (.json), an archive, or a model directory
apiome import smithy ./weather-model/
apiome import odata --discover https://services.example.com/odata/trippin/   # live OData service: imports its $metadata
apiome import wsdl --discover https://soap.example.com/Calculator.svc        # live SOAP service: ?singleWsdl, else ?wsdl
apiome import openrpc --discover https://rpc.example.com/                   # live JSON-RPC service: calls rpc.discover
apiome import sample - < ./payload.json     # read from stdin

# Shared flags: --dry-run previews without persisting; --import-timeout bounds
# the async job wait (and per-request HTTP timeout while polling).
apiome import sample ./catalog.json --dry-run --import-timeout 240
```

`<format>` is resolved against the import-source registry
(`GET /v1/import/sources`); an unknown key fails with the list of available
formats. Provide the document as an `INPUT` argument (path, `http(s)` URL, or `-`
for stdin) **or** via `--file` / `--url` — exactly one. The dedicated verbs below
(`openapi`, `arazzo`, …) keep their format-specific flags and take precedence
over this generic seam.

A **directory** `INPUT` is packed into a `.zip` in memory and sent as one archive
upload (MFI-14.5): `node_modules`, `tsp-output`, `dist`, `build` and hidden folders are
left out, and the root is `--root` when given. For `typespec` it otherwise defaults to
`package.json`'s `tspMain`, then `main.tsp`; other formats let the server rank the
members. A TypeSpec project's `tspconfig.yaml` travels with it, and the server applies
its safe settings (OpenAPI version, `omit-unreachable-types`, …).

For `grpc`, the `INPUT` / `--file` / `--url` paths import a single `.proto`
document (the REST service compiles it with `buf`); a proto that `import`s sibling
files needs those resolved server-side. Importing from a **live gRPC Server
Reflection endpoint** is a server-side crawl (not an HTTP document fetch), surfaced
through the `grpc` source card's *discovery* input rather than this document seam.

### Pre-flight and CI quality gates

Score a payload **before** anything is created. `apiome import preflight` runs the same
detect → parse → normalize → fingerprint → lint pipeline a real import runs (with dry-run
semantics, nothing persisted) and reports the verdict; `apiome export preflight` lints the
source revision and ranks every export target by readiness before a job exists. Both emit
the API's report verbatim under the global `--json` flag, and a readable table without it.

```bash
# Score a candidate document — no catalog item, project, version, or job is created:
apiome import preflight ./payments.json
apiome import preflight --url https://example.com/openapi.yaml --format openapi
apiome --json import preflight ./payments.json > preflight.json

# Turn it into a CI gate (exit 4 when the threshold is missed):
apiome import preflight ./payments.json --min-grade B
apiome import preflight ./payments.json --fail-on error

# Rank every export target for a revision before emitting anything:
apiome export preflight --project payments-api --version 1.0.0
apiome export preflight --project payments-api --to openapi --min-grade B
apiome --json export preflight --project payments-api > targets.json

# The same flags gate the real commands and short-circuit before the job is created:
apiome import openapi ./payments.json --min-grade B
apiome import graphql ./schema.graphql --fail-on error
apiome export openapi --project payments-api --version 1.0.0 -o openapi.json --min-grade B
apiome export protobuf my-grpc-api --out ./proto/ --fail-on warning
```

`--min-grade A..F` fails when the lint grade is worse than the given letter. `--fail-on
error|warning|info` fails when the report has any finding at or above that severity.
Independently of both, the tenant's import/export quality policy carries its own verdict,
and a policy **block** fails whether or not you asked for a threshold.

**Exit codes (pre-flight surface only).** These are deliberately distinct from transport
and auth failures so a pipeline can tell a bad spec apart from a bad network:

| Code | Meaning |
|------|---------|
| `0` | The pre-flight passed every gate. |
| `1` | Transport failure or server error — unrelated to quality. |
| `2` | Bad invocation, or a rejected request (any 4xx, **including authentication**). |
| `3` | The tenant's quality policy **blocks** this payload. |
| `4` | A `--min-grade` / `--fail-on` threshold you supplied was missed. |
| `5` | Nothing gradable: the candidate cannot be imported, or no export target is usable. |

**Waivers.** A tenant waiver (recorded in the Control Panel) downgrades a blocking policy
verdict server-side, so a waived payload passes the policy gate — but never silently: the
waiver id and expiry are printed and every covered floor is listed as a *waived floor*
rather than dropped from the report. A waiver does **not** relax `--min-grade` /
`--fail-on`; a tenant-side waiver cannot lower a bar your pipeline set for itself.

**Without the flags nothing changes.** `import` and `export` only spend the extra
pre-flight round trip when you pass `--min-grade` or `--fail-on`; the server still enforces
its own policy at commit time either way.

### Import auto-detect

Detect the document format from top-level headers (``openapi``, ``swagger``, ``arazzo``, ``$schema``) and run the matching importer:

```bash
apiome import auto ./spec.json
apiome import auto https://example.com/openapi.json
apiome import auto ./schema.json --dry-run

# Filename hint: a *.arazzo.{yaml,yml,json} document routes to the Arazzo
# importer even when its `arazzo:` version line is missing or it would
# otherwise sniff as generic YAML.
apiome import auto ./checkout.arazzo.yaml
```

Content markers always win; the ``*.arazzo.{yaml,yml,json}`` extension hint is a
last resort applied only when no header matches (mirrors the REST repository
scanner). Stdin (``-``) has no filename, so pipe Arazzo documents that omit the
``arazzo:`` line through ``import arazzo`` explicitly.

### Bulk import a folder of specs

A `specs/` folder usually holds several **unrelated** documents. `--bulk` imports all of
them in one command: the server auto-detects each one, groups the files that compile
together (a proto tree with cross-directory imports stays one spec), and starts one
import per spec.

```bash
# A directory of independent specs — packed and sent as one payload
apiome import auto --bulk ./specs

# Or an archive of the same
apiome import auto --bulk ./specs.zip

# Validate everything without persisting
apiome import auto --bulk ./specs --dry-run

# Start the imports and return immediately
apiome import auto --bulk ./specs --no-wait
```

Each spec is reported as its own row — where it landed (Catalog or Projects), what it
created, or why it failed. **A failure never aborts the batch:** the specs that can
import still do, and the exit code reflects the failures (`3` when the tenant's quality
policy blocked one, `2` for a caller-fault failure such as an unparseable document, `1`
for transport errors or items still running when the wait gave up). Files that are part
of no importable spec — READMEs, binaries, dotfiles — are listed, never silently dropped.

### Import OpenAPI

```bash
# Create project + version from info.title / info.version
apiome import openapi ./openapi.yaml

# Resolve the project name from another OpenAPI field
apiome import openapi ./openapi.yaml --project-name-field info.summary

# Or embed the field path in the document itself
# info:
#   x-apiome-project-name-field: info.summary

# Import from a public HTTP(S) URL
apiome import openapi https://example.com/openapi.json

# Plan without persisting
apiome import openapi ./openapi.yaml --dry-run

# Update an existing project
apiome import openapi ./openapi.yaml --project-id <uuid> --version 2.0.0

# Publish immediately after import (default leaves the version as draft)
apiome import openapi ./openapi.yaml --publish public
apiome import openapi ./openapi.yaml --publish private
```

### Import Arazzo

Import an [Arazzo](https://spec.openapis.org/arazzo/latest.html) 1.0.x or 1.1.x workflow document (validated locally against the schema for the version it declares before upload):

```bash
apiome import arazzo ./checkout.arazzo.yaml
apiome import arazzo https://example.com/workflows/checkout.json
apiome import arazzo ./checkout.yaml --dry-run
apiome import arazzo ./checkout.yaml --project-id <uuid> --version-id <uuid>
apiome import arazzo ./checkout.yaml --no-wait
apiome import arazzo ./checkout.yaml --publish public
apiome --json import arazzo ./checkout.yaml
```

Import a workflow together with the OpenAPI/AsyncAPI files its `sourceDescriptions` name by passing a `.zip`/`.tar.gz` archive or a directory. The server picks the workflow as the root (use `--root` to name it), resolves each relative source from the set, then from the catalog, and lists every source it could not resolve with a reason code:

```bash
apiome import arazzo ./adopt-a-pet.zip --dry-run
apiome import arazzo ./adopt-a-pet/ --root flow.arazzo.yaml
```

Use `import openapi` for OpenAPI API descriptions and `import json-schema` for standalone JSON Schema files.

### OpenAPI/Arazzo path workflow (import → inspect → export)

After importing a spec, inspect normalized paths and operations, then export a reconstructed document for CI or review. Replace placeholders with values from your tenant.

```bash
export APIOME_BASE_URL=http://localhost:8000
export APIOME_API_KEY=obj_dev_key
export APIOME_TENANT_ID=acme-corp

# 1. Import (OpenAPI or Arazzo)
apiome import openapi ./payments-openapi.json
apiome import arazzo ./checkout.arazzo.yaml

# 2. Inspect stored paths and operations (project slug + version from import output)
apiome paths list --project payments-api --version 1.0.0
apiome paths show /payments --project payments-api --version 1.0.0
apiome operations show createPayment --project payments-api --version 1.0.0

# Score schema quality (server-computed, deterministic) and gate CI.
# If the score persisted at import time is out of date, the report also prints the
# stored "Stored score: N/100 (grade X)" line alongside the live recompute.
apiome lint --project payments-api --version 1.0.0
apiome lint --project payments-api --version 1.0.0 --base-version 0.9.0
apiome lint --project payments-api --version 1.0.0 --min-grade B

# Deterministic lint fixes (GVM-3.3): preview as a unified diff, then apply as a new revision.
# Exit 3 when breaking or conflicting fixes remain for a person (never with --dry-run).
apiome lint --project payments-api --version 1.0.0 --fix --dry-run
apiome lint --project payments-api --version 1.0.0 --fix --only structure.empty-required

# Suggested fixes of a spec file for a PR comment (GVM-3.4): Markdown, or JSON with the line
# range of each single-region fix; --format patch|overlay writes the full change. Never rewrites.
apiome lint suggest api/openapi.yaml
apiome lint suggest api/openapi.yaml --format patch -o fixes.patch.json

# Independent oasdiff compatibility evidence (normalized JSON / SARIF / JUnit)
apiome compat --project payments-api --version 1.1.0 --base-version 1.0.0
apiome compat --project payments-api --version 1.1.0 --base-version 1.0.0 --format sarif
apiome compat --project payments-api --version 1.1.0 --base-version 1.0.0 --fail-on dangerous

# Executable contract suite (ECA-1.1): deterministic cases compiled from a version
# --out writes the canonical bytes the digest covers, and the digest is re-derived locally
apiome contract suite --project payments-api --version 1.0.0
apiome contract suite --project payments-api --version 1.0.0 --out ./artifacts/contract-suite.json
apiome contract suite --project payments-api --version 1.0.0 --no-negative --operation "GET /payments"

# Check recorded exchanges against a version (SCT-5.1): stores nothing
# Exit 0 passed, 9 an exchange failed, 8 unchecked (with --fail-on-unchecked), 1 could not run, 2 usage
apiome contract check exchange.json --project payments-api --version 1.0.0
apiome contract check session.har --project payments-api --version latest --har-filter url=*/v1/* --har-filter status=2xx
curl -si https://api.example.com/v1/payments/42 | apiome contract check - --project payments-api --version 1.0.0 --from http
apiome contract check --response-body payment.json --status 200 --operation getPayment --project payments-api --version 1.0.0
apiome contract check ./captures/*.json --project payments-api --version 1.0.0 --format junit --out ./artifacts/contract-check.xml

# Run a suite of contract files (SCT-5.2): one summary, JUnit for CI, exit 9 when a case fails
apiome contract test ./contracts --junit ./artifacts/contract-tests.xml
apiome contract test ./contracts --version 2.1.0-draft --format md > contract-tests.md
apiome contract test ./contracts --profile strict    # every contract checked strictly, whatever its own profile
apiome contract test ./contracts --record            # also store a cli run of each file's saved contract
apiome contract test --all --project payments-api    # run the saved contracts on the server

# Check a recorded Arazzo workflow run (SCT-5.4): a trace file or a HAR; exit 9 when a step fails
apiome contract trace checkout.trace.json --project checkout-flows --version 1.0.0 --workflow checkout-flow --format junit --out trace.xml

# Saved contracts (SCT-5.3): keep contract files in the repository and sync them with the workspace
apiome contract list --project payments-api --verdict failed
apiome contract show checkout
apiome contract pull checkout --out ./contracts                 # writes ./contracts/checkout.contract.yaml
apiome contract push ./contracts --dry-run                      # what would change: settings and cases (+ ~ -)
apiome contract push ./contracts --message "Add the refund cases"
apiome contract runs checkout --verdict failed
apiome contract runs show checkout 4 --format junit --out ./artifacts/run-4.xml
apiome contract delete legacy-invoices --yes && apiome contract restore legacy-invoices

# Contract verification against a registered target (ECA-2.2): run + JUnit/JSON CI artifacts
# Exit 0 only when the stored outcome is passed; evidence id and failure codes print on failure
# Target auth is env/stored on the server — never pasted on the CLI
apiome verify contract --project payments-api --version 1.0.0 --target mock
apiome verify contract --project payments-api --version 1.0.0 --target mock --format junit --out ./artifacts/contract.xml
apiome verify contract --project payments-api --version 1.0.0 --target staging --context commit=$GITHUB_SHA --idempotency-key build-$GITHUB_RUN_ID
apiome --json verify contract --project payments-api --version 1.0.0 --target mock

# Classified diff CI gate (inline candidate vs published contract)
# Exit 0 = pass, 1 = threshold met, 2 = auth/network/parse/oversize
apiome diff ./openapi.yaml --against payments-api@latest --fail-on breaking
apiome diff ./openapi.yaml --against payments-api@1.0.0 --fail-on warn --format json
apiome diff ./openapi.yaml --against payments-api@latest --format md
apiome diff ./openapi.yaml --against payments-api@latest --consumers

# API change check suite (GNC-3.1): one verdict for a pull request, reported on it
# Exit 0 = pass or skipped, 7 = failed, 8 = pending (no verdict yet), 1 = unreachable, 2 = rejected
apiome checks run --project payments-api --version 2.0.0 --commit $GITHUB_SHA --pr 42
apiome checks run --project payments-api --version 2.0.0 --format md >> $GITHUB_STEP_SUMMARY
apiome checks show --project payments-api --version 2.0.0
apiome checks show --project payments-api --run <evaluation-id> --format json

# Arazzo workflows (after arazzo import)
apiome arazzo list --project checkout-flow --version 1.0.0
apiome arazzo show checkout --project checkout-flow --version 1.0.0
apiome arazzo validate --project checkout-flow --version 1.0.0
# Exit 0 = every step passed, 7 = a step failed, 3 = a mutating step was refused
apiome arazzo run checkout --project checkout-flow --version 1.0.0 --target checkout-mock --input cartId=42

# 3. Export reconstructed spec or download the original upload bytes
apiome spec export \
  --project payments-api \
  --version 1.0.0 \
  --format openapi \
  --output ./artifacts/openapi.json

apiome spec download-original \
  --import-id <version-uuid> \
  --output ./artifacts/original.yaml
```

Machine-readable inspection (`--json` on stdout):

```bash
apiome --json paths list --project <uuid> --version <uuid>
apiome --json paths show <path-uuid> --project <uuid> --version <uuid>
apiome --json operations show createPayment --project payments-api --version 1.0.0
apiome --json arazzo list --project <uuid> --version <uuid>
```

Post-MVP verification commands (`spec fidelity`, `spec verify-attestation`) are documented when they land in the CLI.

### Classified diff CI gate

Compare a local OpenAPI file to a published project version (`POST /v1/diff/{tenant}/classified` inline mode). Useful in PR pipelines:

```bash
apiome diff ./openapi.yaml --against payments-api@latest
apiome diff ./openapi.yaml --against payments-api@1.0.0 --fail-on warn
apiome diff ./openapi.yaml --against payments-api@latest --format json
apiome diff ./openapi.yaml --against payments-api@latest --format md
apiome diff ./openapi.yaml --against payments-api@latest --consumers
```

| Flag | Default | Meaning |
|------|---------|---------|
| `--fail-on` | `breaking` | Exit `1` when `maxSeverity` is at least this level. `warn` also fails on `non-breaking`. `docs-only` alone never fails. |
| `--format` | `text` | `text` human summary, `json` ClassifiedDiffResponse, `md` CTG-1.3 markdown changelog (`Accept: text/markdown`). |
| `--consumers` | off | Add the CTG-4.2 per-consumer analysis. Needs `consumer_contracts:view`. |

#### Who does this break? (`--consumers`)

A whole-spec verdict says *something* broke; `--consumers` says *whose build*. Every change is
intersected with what each registered consumer of the baseline project declared it uses
(CTG-4.1), so the report names handles:

```
Classified diff maxSeverity: breaking
Counts — breaking: 1, non-breaking: 0, docs-only: 0, unclassified: 0, total: 1
  [breaking] ctg.property_removed /components/schemas/Pet/properties/name — breaks billing-service

Consumer impact: breaks 1 of 2 consumers: billing-service
  breaks billing-service
    [breaking] GET /pets — 200 response `name` (ctg.property_removed)
  mobile-app: unaffected
```

Removing a field nobody declared reads breaks nobody, and is reported as
`N change(s) affect no registered consumer` rather than as silence. Consumers registered without
a declared surface are listed as `no declared surface` and kept **out** of the "N of M"
denominator, so the fraction never reads as reassurance about a service nobody has heard from.

A saved contract (Contracts) that names the consumer is listed under it
(`Contract: Pets (checkout-pets) — breaking, surface from run 7 on 1.4.0`), and each change names the
contracts whose cases touch it. Without `contracts:view` their surfaces count unnamed.

`--format json` carries the same thing under `consumers` (plus the touched handles on each
change), and `--format md` gains a "Consumer impact" section. **The exit code is unchanged** — the
gate still grades the whole specification, so a build never passes merely because no one has
registered yet.

**Exit codes (this command only):** `0` = gate passed, `1` = threshold met (breaking/warn findings), `2` = auth/network/parse/oversize. Requires API key + tenant scope. Read-only CI tokens with `diff:read` (CTG-2.3) are supported.

For GitHub pull requests, prefer the copy-paste Action
[`apiome/apiome/diff-action`](../diff-action/) — it runs this command, fails the check on
exit `1`, surfaces exit `2` distinctly, and upserts one sticky PR comment with `--format md`.
See [CI contract gate](../apiome-docs/docs/reference/ci/ci-diff-gate.md).

### Pact Broker commands (`apiome pact`)

`pact-broker`'s commands with the same flags, sentences and exit codes (`0` success, `1` any
failure — inside `apiome pact` a bad flag or a refused request is `1`, not `2`). They read
`PACT_BROKER_BASE_URL` / `PACT_BROKER_TOKEN` as well as `APIOME_*`; `--output table|json|markdown`
(`-o`) picks the format. See `apiome-docs/docs/ship/pact-broker/cli.mdx`.

```bash
export PACT_BROKER_BASE_URL=https://api.apiome.dev/v1/tenants/acme/pact-broker
export PACT_BROKER_TOKEN=obj_your_key_here

apiome pact publish ./pacts --consumer-app-version "$GIT_COMMIT" --auto-detect-version-properties
apiome pact can-i-deploy -a "Billing Service" -e "$GIT_COMMIT" --to-environment production \
  --retry-while-unknown 6 --retry-interval 10
apiome pact record-deployment -a "Billing Service" -e "$GIT_COMMIT" --environment production
apiome pact record-undeployment -a "Billing Service" --environment production --application-instance eu-west
apiome pact record-release -a "Mobile App" -e 1.9.3 --environment production
apiome pact record-support-ended -a "Mobile App" -e 1.8.7 --environment production
apiome pact create-environment --name production --production
apiome pact create-webhook https://ci.example.com/hook --provider "Ledger API" \
  --contract-requiring-verification-published
apiome pact verify --provider "Ledger API" -a "$GIT_COMMIT" --target ledger-staging \
  --consumer-version-selector '{"mainBranch": true}'
apiome pact list-pacticipants -o markdown
apiome pact describe-version -a "Billing Service" --latest
apiome pact create-version-tag -a "Billing Service" -e "$GIT_COMMIT" -t prod
apiome pact delete-version -a "Billing Service" -e 3.3.1 --reason "bad build"
apiome pact restore-version -a "Billing Service" -e 3.3.1
apiome pact retention show
apiome pact retention preview --main-branch-latest 5 --other-branch-latest 1 --other-branch-days 90
apiome pact retention set --main-branch-latest 5 --other-branch-latest 1 --other-branch-days 90 \
  --keep-tag keep --nightly --restore-days 30
```

`apiome pact record` (PFX-9.4) records a pact from a test run against the hosted mock. It runs the
command after `--` (as given, not through a shell) with three variables added to its environment —
`APIOME_MOCK_URL` (the mock's address), `APIOME_MOCK_CAPTURE_HEADER` (`X-Mock-Capture`) and
`APIOME_MOCK_CAPTURE` (`<consumer>@<version>`) — so the tests point their HTTP client at the mock and
send the header. `--capture-url` also exports `APIOME_MOCK_CAPTURE_URL`, a private capture URL revoked
when the run ends. Afterwards it waits for the mock to store the calls (`--settle-timeout`, default 15 s),
generates the pact (`POST …/pact-broker/pacts/generate`, `--matching exact|type|spec`), writes it to
`--pact-dir` (default `pacts/<consumer>-<provider>.json`) and, with `--publish`, hands it to the mock's
standing recording policy (`POST …/pact-broker/pacts/record`, PFX-9.6) with the command's result, branch,
tags and build URL. The policy is set per mock and consumer on **Generate a pact from a mock → Keep it
current from CI**: publish only when the tests pass (default) or always, and, when the pact no longer
expects something the last one did, publish it and tell the owners (default) or hold it for review. The
report prints the policy's reason; a held or skipped pact is not a failure. The version defaults to the commit (CI variables, then
`git rev-parse HEAD`) and the branch to the CI's or git's. An earlier capture of the same consumer version
is deleted first (`--append` keeps it). Exit code: the command's own when it failed (even `2`), else `1`
when nothing was recorded or the generation or publish was refused, else `0`.

```bash
apiome pact record --mock billing-api/2.7.0 --consumer "Orders UI" --matching type --publish -- npm test
apiome pact record --mock billing-api/2.7.0 --consumer "Orders UI" -a 3.4.0 -- pytest tests/contract
```

`apiome pact stub` (PFX-9.7) serves a provider's published pacts as a hosted mock (`PUT
/v1/tenants/{t}/pact-stubs/{provider}/{name}`). `--pacts` chooses them — `main` (each consumer's latest pact
from its main branch), `deployed` or `deployed:<environment>`, `<consumer>@<version>`; comma-separated or
repeated. The mock then answers `{mock}/{tenant}/~pacts/{provider}/{name}/…` with the example of the
interaction each request matches; `X-Mock-Scenario: <provider state>` picks the state. A request no interaction
matches is answered by the spec mock (`--fallback spec`, the default, with `--fallback-mock <project>/<version>`)
or with a 501 (`--fallback not-implemented`); every answer carries `X-Mock-Stub: pact | fallback-spec | no-match`.
The command prints the URL, the pacts and interactions served, the provider states, and everything not served
with the reason. `--name` sets the URL's last segment (default: from `--pacts`); re-running replaces the stub;
`--delete` stops serving it. Needs `pacts:create` (`pacts:delete` to delete). Callers of the stub send a
workspace API key as `X-Api-Key`.

```bash
apiome pact stub --provider "Billing Service" --pacts main,deployed --fallback-mock billing-api/2.7.0
apiome pact stub --provider "Billing Service" --pacts "Orders UI@3.4.0" --fallback not-implemented
```

`delete-version` is soft: `restore-version` brings the version back with its pacts, results and
deployments until it is purged (`APIOME_PACT_DELETION_GRACE_DAYS`, default 30). A version that is
deployed or released is refused — record its undeployment first; the CLI never forces it (PFX-8.11).
How long a deleted item stays restorable is the workspace's restore window (`retention set --restore-days`).

`apiome pact retention show|set|preview` (PFX-8.14) reads and changes the Pacts clean-up rules
(`/v1/tenants/{t}/pact-retention/policy`): every deployed or released version is always kept; then the
latest N versions of each main branch (`--main-branch-latest`), the latest N of every other branch
(`--other-branch-latest`, optionally only for `--other-branch-days`), and anything tagged `--keep-tag`.
`--nightly` turns on the nightly clean-up (after 02:00 UTC); `--restore-days` sets how long deleted items stay
restorable. `set` changes only the flags it is given (`0` removes a rule). `preview` prints what the saved
rules — or, with flags, a draft that is not saved — would remove if the clean-up ran now. `set` needs
`pacts:delete`; `show` and `preview` need `pacts:view`.

`record-undeployment` ends the deployment in the instance named by `--application-instance` (alias
`--target`), or the environment's unnamed instance; when nothing matches it exits `1` and lists what is
deployed. `record-support-ended` ends support for one released version, so can-i-deploy stops holding its
counterparts to it. Both keep the record in the Environments history (PFX-8.13).

`apiome pact migrate --from https://acme.pactflow.io` (PFX-6.7) imports a Pact Broker or PactFlow
workspace — pacticipants and labels, versions with branches and tags, pacts, verification results,
environments, current deployments and releases, webhooks — into the workspace `PACT_BROKER_BASE_URL`
names, keeping the source's timestamps (`POST /v1/tenants/{t}/pact-migration/import`, batches of
≤ 100 records). The source token comes from `--token` or `PACT_SOURCE_BROKER_TOKEN` (basic auth:
`--username` / `--password`). `--dry-run` checks every record (`…/pact-migration/check`) and writes
nothing. Progress is kept in `--state` (default `apiome-pact-migrate.state.json`), so a second run
resumes; `--restart` sends everything again. The report lists what is not portable (PactFlow
secrets for re-entry, redacted webhook credentials — imported disabled, unknown events, display
names) and every refused record with its reason; exit `1` when any record was refused.

### API change check suite (`checks`)

One verdict about an API change instead of a wall of separate checks. The server evaluates seven
components from evidence it already has — the stored **lint** report, the **breaking**
classification against the previous published revision and its **consumers** (both judged by the
CTG-4.5 deploy gate's own rules and thresholds), the newest **contract** run of this revision,
whether the **SDK** kit still generates, the **maturity** level, and **contract-tests**: the latest run of
every saved contract bound to the version, failing ones listed — and the tenant's suite policy says which of them are
required. When the version is bound to a repository ref, the verdict is reported on the pull
request as the `apiome/api-change` check.

```bash
apiome checks run --project payments-api --version 2.0.0
apiome checks run --project payments-api --version 2.0.0 --commit $GITHUB_SHA --pr 42
apiome checks run --project payments-api --version 2.0.0 --no-publish --format json
apiome checks run --project payments-api --version 2.0.0 --format md >> $GITHUB_STEP_SUMMARY
apiome checks show --project payments-api --version 2.0.0 --commit $GITHUB_SHA
apiome checks show --project payments-api --run <evaluation-id>
```

| Flag | Default | Meaning |
|------|---------|---------|
| `--commit` | the draft's synchronized commit | The commit to report against. A newer commit on the branch reads `pending` until the draft catches up (or `skipped` when it does not touch the specification). Only a bound version takes one. |
| `--pr` | — | The pull request the commit belongs to. |
| `--publish/--no-publish` | `--publish` | Report the verdict on the pull request as well as recording it. |
| `--format` | `text` | `text` summary, `json` API response, `md` the markdown the pull request shows. |
| `--run` (`show`) | — | Read one evaluation by id — the drill-down a pull request links to. |

**Re-runs are idempotent.** Running the suite again over unchanged inputs returns the same
evaluation (`replayed`) with the same evidence ids, and does not report to the provider again.

**Exit codes (this command only):** `0` = pass or skipped, `7` = failed, `8` = pending (a required
component has no verdict yet), `1` = the API could not be reached, `2` = rejected (auth, unknown
project/version, a commit the binding never saw). `checks show` exits with the evaluation's verdict
and warns on stderr when it is stale (the draft or the policy moved since). Running needs a
full-access API key; `checks show --version` also works with a CI key holding `diff:read` or
`lint:read`.

### Upload a HAR file to the usage index (`usage upload`)

`apiome usage upload FILE.har --project <slug|uuid> --environment <env>` turns a browser devtools or
proxy recording into usage events (RDG-1.4). The file is streamed and checked end to end first; then
each entry becomes an event **on this machine** — field presence is computed from the bodies, which
are then discarded, and header and query values are never sent. Events go up in batches of at most
5,000 (`POST …/usage/ingest`), and the server's counts and scrub summary are printed.

```bash
export APIOME_API_KEY=<a usage:ingest key>   # the "Usage source" preset
apiome usage upload session.har --project payments-api --environment staging
apiome usage upload session.har --project payments-api --environment prod --source 6f1c9a52-...
apiome --json usage upload session.har --project payments-api --environment staging
```

Without `--source`, the project's `har` source for the environment is found or created
(`POST …/usage/sources/har`). `--sample-bodies` sends redacted samples only when the source's body
window is open (refused before anything is sent otherwise). `.http` / `.rest` files are refused:
they hold no responses. Exit 0 uploaded; 2 parse error or rejected request (auth included); 1
unreachable.

### Open the browse app (`browse open`)

`apiome browse open PATH` opens a page of the `apiome-browse` app in the default browser, like
`gh repo view --web`. PATH is `tenant`, `tenant/project`, `tenant/project/version`, or a longer
browse path (`'tenant/project/compare?v1=2.0.0&v2=2.1.0'`); a leading `/` is from the browse root.

```bash
apiome browse open acme-corp/payments-api/2.1.0
apiome browse open acme-corp --print-url          # headless / CI: print, don't open
apiome browse open acme-corp --browser firefox
```

The browse address is `APIOME_BROWSE_URL`, else `[browse] url` in `~/.config/apiome/config.toml`,
else derived from the base URL (`api.` → `browse.`; `localhost` → port 3001). Exit 2 for a bad
PATH, no browse address or an unknown `--browser`; 1 when no browser could be launched.

### Download published Arazzo workflows and JSON Schema (`schema arazzo`, `schema json`)

Fetch a **published** version's Arazzo workflow document by its slugs
(`GET /v1/arazzo/{tenant}/{project}/{version}`, or `…/{class}` with `--class`). YAML to stdout is
the default; no tenant configuration is needed, and `APIOME_API_KEY` is sent for private versions.

```bash
apiome schema arazzo acme-corp/payments-api/2.1.0 > workflows.arazzo.yaml
apiome schema arazzo acme-corp/payments-api/2.1.0 --class Charge > charge.arazzo.yaml
apiome schema arazzo acme-corp/payments-api/2.1.0 --format json -o workflows.arazzo.json
apiome schema arazzo acme-corp/payments-api/2.1.0 -o w.yaml --expect-sha256 <hex>
```

`schema json` (`GET /v1/json/…[/{class}]`) takes the same flags but defaults to `--format json`,
and streams the server's JSON Schema 2020-12 unchanged — pipe it into a code generator:

```bash
apiome schema json acme-corp/payments-api/2.1.0 > schema.json
apiome schema json acme-corp/payments-api/2.1.0 --class Charge | npx quicktype --src-lang schema --lang go > charge.go
```

The bytes are written as served; a summary with `Checksum: sha256:…` goes to stderr (global
`--json`: one JSON object, on stdout when `--output` is a file). `--expect-sha256` that does not
match exits **6** (`EXIT_CHECKSUM_MISMATCH`) and writes nothing; an unknown, unpublished or
private version or class exits 2.

### Compare two published versions (`schema diff`)

Fetch both versions from the public `GET /v1/schema/{tenant}/{project}/{version}` (no login) and
diff them client-side: operations (`METHOD /path`), classes (`components.schemas`) and properties
(`Class.property`), each added / removed / changed. It does not grade severity — that is
`versions compatibility`.

```bash
apiome schema diff acme-corp/payments-api 2.0.0 2.1.0                      # summary
apiome schema diff acme-corp/payments-api 2.0.0 2.1.0 --format unified | less
apiome schema diff acme-corp/payments-api 2.0.0 2.1.0 --format sarif -o diff.sarif
apiome schema diff acme-corp/payments-api 2.0.0 2.1.0 --exit-code --ignore description-only
```

`--format summary|unified|sarif|json` (global `--json` = json), `--scope paths|schemas|all`,
`--ignore description-only` (repeatable), `--output`. `--exit-code` is git-like: **1** when the
versions differ, 0 when identical; under it, transport/5xx errors exit 2 so 1 is unambiguous.
`v2.1.0` that is not found is retried as `2.1.0`.

### Schema tests in CI (`schema test`)

Run the Schema Test Bench's validation (IXH-5.1/5.2) from a pipeline, against the same
path-shaped schema reference the bench and the REST API use: a Project revision
(`project/{slug}/{version}/{type}`), a Catalog revision (`catalog/{item}/{version}/{type}`),
or a type-registry type (`registry/{namespace}/{name}`). The trailing `/{type}` segment is
optional when the revision defines exactly one type; `{version}` is a version label, a
revision id, or `latest`. Validation runs server-side — the CLI never re-implements it.

```bash
# Validate one payload (expected valid); *.xml files are sent as XML:
apiome schema test --schema project/payments-api/1.0.0/Payment --payload ./payment.json

# Run the generated set: valid instances + single-constraint mutants, verified server-side.
# The same schema and seed generate byte-identical payloads:
apiome schema test --schema catalog/billing-events/latest/Invoice --generate --seed 7

# Suite mode: run a saved payload set exported from the Test Bench (a directory of
# payload files, or an IXH-1.1 corpus manifest whose instance-payload entries are run),
# plus the generated set (skip it with --no-generate):
apiome schema test --schema project/payments-api/1.0.0/Payment --suite ./payload-suite/
apiome schema test --schema registry/acme/Money --suite ./corpus.manifest.json --no-generate

# CI artifacts: stable JSON on stdout, JUnit XML to a file (or '-' for stdout):
apiome --json schema test --schema project/payments-api/1.0.0/Payment --generate > report.json
apiome schema test --schema project/payments-api/1.0.0/Payment --generate --junit report.xml
```

**Case sources and expectations.** `--payload` files and directory-suite files are
expected **valid**. A corpus-manifest suite takes each entry's expectation from its
`validity_class` (`valid` → expected valid; `invalid` / `adversarial` → expected invalid)
and runs only entries carrying the `instance-payload` feature — the shape the Test
Bench's *copy as fixture* action exports. Generated instances carry their own
expectation, and every generated **mutant** is reported with the keyword it was intended
to violate and whether it did (`intended to violate 'type' — violated (reported 'type')`);
mutant candidates the server rejected for failing with the wrong keyword are surfaced as
a `rejected_mutants` count, never hidden.

**`--json` report (stable).** One object: `command`, `schema_ref`, `seed`, `summary`
(`total`/`passed`/`failed`/`errors`), `cases`, `rejected_mutants`, `source` (what the
reference resolved to), and `diagnostics`. Each case carries `id`, `name`, `source`
(`payload` | `suite` | `generated`), `kind` (`payload` | `minimal` | `full` | `branch` |
`mutant`), `path`, `expected_valid`, `valid`, `validated`, `status`
(`passed` | `failed` | `error`), `message`, `findings` (the server's findings, verbatim),
and `mutation` (mutants only: `kind`, `keyword`, `reported_keyword`, `pointer`,
`description`).

**`--junit` artifact (stable).** One `<testsuite name="apiome.schema-test">` with
`tests`/`failures`/`errors`/`skipped` counts, `schema_ref` and `seed` as suite
properties, and one `<testcase>` per case (`classname` = `{schema_ref}.{source}`,
`name` = the case id). A failed case carries a `<failure>` with the verdict message and
one line per finding; a case that could not be checked carries an `<error>`. Nothing is
ever emitted as skipped.

**Exit codes (this command only).** A case *fails* when a validator ran and its verdict
did not match the expectation; it is an *error* when no verdict exists (`ok: false`, or
`valid: null` because no validator ran — an unchecked payload is never a pass):

| Code | Meaning |
|------|---------|
| `0` | Every case passed. |
| `1` | Transport failure or server error, a case that could not be checked, or an empty run. |
| `2` | Bad invocation, rejected credentials, or a schema reference the server refused (any 4xx). |
| `6` | At least one case **failed** — a wrong verdict, or a mutant that did not violate its intended constraint. |

Requires API key + tenant scope.

### Inspect paths and operations

List flattened path/operation rows for a project version (filters: `--method`, `--tag`, `--q`):

```bash
apiome paths list --project payments-api --version 1.0.0
apiome paths list --project payments-api --version 1.0.0 --method POST --tag payments
apiome paths show /payments --project payments-api --version 1.0.0
apiome paths show <path-uuid> --project <uuid> --version <uuid>
apiome operations show createPayment --project payments-api --version 1.0.0
apiome --json operations show <operation-uuid> --project <uuid> --version <uuid>
```

### Inspect Arazzo workflows

An Arazzo import stores each workflow and its ordered steps. `apiome arazzo` reads them back,
with each step's `operationRef` / `operationId` resolution state (`resolved`, `unresolved`,
`not_applicable` for a step that calls another workflow, or `parse_error`):

```bash
apiome arazzo list --project checkout-flow --version 1.0.0
apiome arazzo show checkout --project checkout-flow --version 1.0.0
apiome arazzo list --catalog <item-uuid>                         # latest revision
apiome arazzo list --catalog <item-uuid> --revision <version-uuid>
apiome --json arazzo show checkout --project <uuid> --version <uuid>
```

`apiome arazzo validate` checks a local document against the Arazzo JSON Schema for the version
it declares, or — given a revision instead of a file — fails (exit 7) when a stored step did not
resolve or a source description is missing:

```bash
apiome arazzo validate checkout.arazzo.yaml
apiome arazzo validate --project checkout-flow --version 1.0.0
```

`apiome arazzo run` executes a stored workflow end to end against a verification target (a
deployment, or a `mock` target pointing at an Apiome mock). Steps run in order; each request reads
`--input` values and earlier steps' outputs, each step's `successCriteria` are checked, and the
report prints every criterion with its expected value — and, when it fails, the actual one. Only
`GET`/`HEAD`/`OPTIONS` steps run by default: a `POST`/`PUT`/`PATCH`/`DELETE` step needs a target
policy that allows mutating methods, `--allow-mutating` **and** a `--fixtures` entry naming its
operation, or the whole run is refused before anything is sent (exit 3). A failing or erroring
step exits 7; every executed run is recorded as verification evidence.

```bash
apiome arazzo run checkout --project checkout-flow --version 1.0.0 --target checkout-mock \
  --input cartId=42 --inputs ./inputs.yaml
apiome arazzo run checkout --catalog <item-uuid> --target staging \
  --allow-mutating --fixtures ./fixtures.yaml       # [{operation_key: "POST /carts"}]
apiome --json arazzo run checkout --project checkout-flow --version 1.0.0 --target checkout-mock
```

### Import JSON Schema

Import a standalone [JSON Schema 2020-12](https://json-schema.org/draft/2020-12/json-schema-core.html) file as a tenant property or schema:

```bash
apiome import json-schema ./email.json
apiome import json-schema https://example.com/schemas/email.json
apiome import json-schema ./user.json --as schema --version-id <uuid>
apiome import json-schema ./field.json --project-id <uuid> --link-project-property
```

`--link-project-property` requires `--project-id`. Use `import openapi` for full OpenAPI specifications.

**`$ref` resolution (MVP):** Only the schema document in the given file is imported. External or relative `$ref` targets are not resolved or inlined; bundle multi-file schemas before import if you need a self-contained definition.

### Convert a catalog item to OpenAPI

A *catalog item* is a non-OpenAPI import (gRPC, GraphQL, AsyncAPI, …) held in the catalog rather than
as a publishable Project. `convert` turns one into a publishable OpenAPI project, or previews how
faithful that conversion would be:

```bash
# Preview only — print the server-computed fidelity report + warning, create nothing:
apiome convert <artifact-id> --to openapi --dry-run

# Preview and save the would-be OpenAPI document (dry-run only; '-' writes to stdout):
apiome convert <artifact-id> --dry-run --out converted.openapi.json

# Commit — create the OpenAPI project/version from the conversion:
apiome convert <artifact-id> --to openapi

# Fill cheap gaps the source did not carry (applied only where the source is empty):
apiome convert <artifact-id> --title "Widgets API" --api-version 1.0.0 --server https://api.example.com

# Write the machine-readable projection manifest ('-' writes to stdout):
apiome convert <artifact-id> --dry-run --projection-out projection.json

# Machine-readable report/result:
apiome --json convert <artifact-id> --dry-run
```

`<artifact-id>` is the catalog item id (its project id). `--to openapi` is the only target today (the
verb is target-generic for future emitters). The command prints the fidelity **grade + score + tier**,
the mandatory warning, and the gaps OpenAPI favors but the conversion lacks.

**Projection manifest.** Where the fidelity report says *how much* a conversion loses, the projection
manifest says **which source construct became which OpenAPI JSON Pointer, and why anything did not**.
Every response carries its bounded summary — the snapshot hash, the converter tool versions, and the
per-status tallies — and `--projection-out` writes the whole graph:

```jsonc
{
  "summary": { "manifest_hash": "…", "status_counts": { "retained": 12, "dropped": 1, … } },
  "nodes":   [ { "id": "source:construct:GET /widgets", "kind": "source", … },
               { "id": "target:/paths/~1widgets/get",   "kind": "target", … } ],
  "edges":   [ { "id": "construct:operation:GET /widgets", "scope": "construct",
                 "status": "retained" },
               { "id": "construct:channel:user/signedup", "scope": "construct",
                 "status": "dropped", "reason": "destination_unsupported",
                 "remediation": "OpenAPI has no equivalent construct; …" } ]
}
```

Edge statuses are `retained` / `transformed` / `inferred` / `dropped` / `unavailable` /
`not-applicable`; every one except `retained` carries a `reason` code and a `remediation`. `dropped`
means apiome *established* the construct is absent; `unavailable` means it could not determine where
the construct went, or that the source analysis never saw it — the two are never conflated. The
manifest is deterministic: the same source revision converted with the same `--title` /
`--api-version` / `--server` defaults yields the same `manifest_hash`.

**Exit codes.** A **low** fidelity tier exits non-zero — a CI-friendly hint that the converted spec
will be substantially incomplete. Pass `--force` to accept a low-fidelity result and exit `0`, or
supply `--title` / `--api-version` / `--server` to close gaps and lift the tier. `--out` is valid only
with `--dry-run` (the commit path creates the project instead of writing a file); `--projection-out`
works with both, since the projection read has no side effects. Requires a workspace API key and
tenant scope.

### Export a version to a target format

`export` is the inverse of `import` — it emits a stored version to a registered target format and
reports how faithful that export is. `export targets` lists the emitters available for a version;
`export openapi` and `export asyncapi` write the document and its fidelity report;
`export grpc` writes a proto3 `.proto` document and its fidelity report;
`export graphql` writes GraphQL SDL and its fidelity report;
`export avro` writes Avro `.avsc` schema JSON and its fidelity report.
Any other registered target (or a format key like `openapi-3.1` / `protobuf`) is also exportable
via the async job pipeline: `apiome export <format> <artifact> [--version] [--out file|dir]`.

`export evidence` pages the source→target projection evidence for a configured export
(EFP-2.1): one row per source construct with its status, reason category, and reviewed
explanation, for exactly the snapshot hash a preview of the same source, target, and
options references. Use `--json` for the machine-readable page: a `summary` (snapshot
hash, emitter/registry versions, status + reason counts) plus a bounded `page` of rows
with `next_cursor` for paging. `--option key=value` folds per-target emit options into
the snapshot — different options are a different snapshot. Source-native values are
always redacted server-side (`[redacted]`); statuses, reasons, and target locations
remain. How to interpret the statuses, reason categories, and destination-documentation
links is documented in [`apiome-docs/docs/ship/export-fidelity.md`](../apiome-docs/docs/ship/export-fidelity.md).

`export preflight` ranks every target for a revision *before* a job exists — source lint
grade, projected fidelity, capability fit, policy verdict, and a composite readiness band —
and doubles as a CI gate; see
[Pre-flight and CI quality gates](#pre-flight-and-ci-quality-gates).

```bash
# List the emitter targets + per-source fidelity for a version:
apiome export targets --project payments-api --version 1.0.0

# Rank targets by readiness before emitting anything (blocked targets are shown, not hidden):
apiome export preflight --project payments-api --version 1.0.0

# Page the projection evidence for one configured export (JSON for automation):
apiome export evidence --project payments-api --version 1.0.0 --target avro
apiome --json export evidence --project payments-api --target avro --limit 25

# Generic async export (submit job → poll → download → write/unzip):
apiome export openapi-3.1 payments-api --version 1.0.0 --out openapi.json
apiome export protobuf my-grpc-api --version 1.0.0 --out ./proto-bundle/
apiome export sample payments-api --out report.json --force

# Export a version as OpenAPI and write the document to a file:
apiome export openapi --project payments-api --version 1.0.0 --output openapi.json

# Export a version as AsyncAPI 3 (event sources are lossless; REST sources reframe onto channels):
apiome export asyncapi --project user-events --version 1.0.0 --output asyncapi.json

# Export a version as proto3 (native gRPC sources are lossless; REST/OpenAPI sources are lossy):
apiome export grpc --project echo-api --version 1.0.0 --output v1.proto

# Export a version as GraphQL SDL (native Graph sources are lossless; REST/OpenAPI sources are lossy):
apiome export graphql --project blog-api --version 1.0.0 --output schema.graphql

# Export a version as Avro .avsc (native data-schema sources are lossless; REST/OpenAPI sources are types-only):
apiome export avro --project users-schema --version 1.0.0 --output User.avsc

# Write the document to stdout (fidelity summary + metadata go to stderr):
apiome export openapi --project payments-api --version 1.0.0 --output -

# YAML serialization, and a machine-readable metadata envelope:
apiome export asyncapi --project user-events --version 1.0.0 --yaml --output asyncapi.yaml
apiome --json export openapi --project payments-api --version 1.0.0 --output openapi.json
```

OpenAPI document bytes come from the OpenAPI reconstruction (the same source as `spec export`);
every other target — AsyncAPI, protobuf/gRPC, GraphQL SDL, and Avro `.avsc` included — is emitted through the Emitter SPI
(`POST /v1/export/{tenant}/document`). The fidelity **tier + preserved-%**, the server advisory (MFX-2.4),
and a concise per-construct loss table always come from the emitter registry's dry-run preview (printed on stderr).

**Exit codes.** A **lossy** or **types-only** export exits non-zero — a CI-friendly gate that the
emitted document does not carry every source construct (e.g. an event-driven source loses its channels).
The document is written regardless; pass `--force` to accept the loss and exit `0`, or confirm at the
interactive prompt when stdin is a TTY. Requires a workspace API key and tenant scope.

**Stale previews.** The dispatch path submits the preview's snapshot hash as the job's
`acknowledged_snapshot` (EFP-3.1). If the source revision, options, emitter version, or capability
registry changed between preview and generate, the job fails with a structured `STALE_PREVIEW` error
(exit `1`) naming both the acknowledged and the current hash — nothing is silently exported that
differs from what was accepted. Re-run the export (which re-previews) or re-fetch
`export evidence` to see what changed, then acknowledge the current snapshot.

### Repository Store

Connect Git repositories, scan branches for spec files, sniff importability, and import into projects or versions. The CLI mirrors the Control Panel Repositories tab (`add` → `scan` → `files` → `inspect` → `import` → `imports`).

End-to-end workflow (replace placeholders with values from your tenant):

```bash
# 1. Register a repository (public URL or linked account)
apiome repos add --url https://github.com/acme/public-specs.git
apiome repos add --url https://github.com/acme/public-specs.git --branch release
apiome repos add --account "Acme GitHub" --repo acme/api-specs

# 2. Scan the default or selected branch (--wait polls until complete)
apiome repos scan <repository-uuid>
apiome repos scan <repository-uuid> --branch release --wait

# 3. List scanned files (filters match the Files tab)
apiome repos files <repository-uuid>
apiome repos files <repository-uuid> --glob "**/openapi*.yaml, **/arazzo/*.yaml"
apiome repos files <repository-uuid> --preset openapi --importable

# 4. Sniff a file before import
apiome repos inspect <repository-uuid> <file-uuid>
apiome repos inspect <repository-uuid> <file-uuid> --format json
apiome repos inspect <repository-uuid> <file-uuid> --closure
apiome repos inspect <repository-uuid> <file-uuid> --closure --format json
apiome repos inspect <repository-uuid> <file-uuid> --deep
apiome repos inspect <repository-uuid> <file-uuid> --deep --format json

# 4b. Verify integrity + signature trust (CI-friendly; exits 1 on failure)
apiome repos verify <repository-uuid>
apiome repos verify <repository-uuid> <file-uuid>
apiome repos verify <repository-uuid> --format json

# 5. Import into a new or existing project/version
apiome repos import <repository-uuid> <file-uuid> --new-project
apiome repos import <repository-uuid> --files "**/openapi*.yaml" --new-project
apiome repos import <repository-uuid> <file-uuid> --project <project-uuid> --version-name 2.0.0
apiome repos import <repository-uuid> <file-uuid> --project <project-uuid> --version-id <version-uuid>
apiome repos import <repository-uuid> <file-uuid> --new-project --dry-run

# 6. Review import provenance
apiome repos imports <repository-uuid>
apiome repos imports <repository-uuid> --project <project-uuid> --format json
apiome repos imports <repository-uuid> --since 2026-06-01T00:00:00Z --until 2026-06-30T23:59:59Z
```

#### `repos list`

List registered repositories for the tenant. Filters: `--provider` (`github`, `gitlab`, `bitbucket`, `public_url`), `--status` (`pending`, `scanning`, `ready`, `error`, `archived`), `--name` (substring). Use `--format json` or global `--json` for machine output.

```bash
apiome repos list
apiome repos list --tenant <uuid-or-slug>
apiome repos list --provider github --status ready
apiome repos list --name api-specs --all --format json
```

#### `repos add`

Register a repository via public HTTPS clone URL or a linked account. Public URLs are pre-flighted with `POST /tenants/{id}/repositories/test-public-url`. Linked-account mode requires `--account` (display name from `integrations list`) and `--repo` (`OWNER/NAME` slug).

```bash
apiome repos add --url https://github.com/acme/public-specs.git
apiome repos add --url https://github.com/acme/public-specs.git --branch release
apiome repos add --account "Acme GitHub" --repo acme/api-specs
apiome repos add --account "Acme GitHub" --repo acme/api-specs --branch develop --format json
```

#### `repos scan`

Enqueue a branch scan (`POST /tenants/{id}/repositories/{repository_id}/scans`). Omit `--branch` to use the repository default. `--wait` polls `GET …/scans/{scan_id}` until the scan finishes and prints file counts.

```bash
apiome repos scan <repository-uuid>
apiome repos scan <repository-uuid> --branch release
apiome repos scan <repository-uuid> --wait
apiome repos scan <repository-uuid> --branch main --wait --poll-interval 2
```

#### `repos files`

List files discovered by the latest scan (`GET …/files`). `--glob` accepts comma-separated patterns; `--regex` is mutually exclusive with `--glob`. `--preset` values: `all_importable`, `openapi`, `arazzo`, `asyncapi`, `json_schema`, `graphql`, `protobuf`, `avro`, `postman`, `sql_ddl`. Use `--importable` or `--not-importable` to filter by sniff verdict; omit both to include unsniffed rows. `--closure` adds a closure indicator column showing resolved and missing `$ref` targets per file.

```bash
apiome repos files <repository-uuid>
apiome repos files <repository-uuid> --glob "**/openapi*.yaml"
apiome repos files <repository-uuid> --regex 'openapi.*\.ya?ml$'
apiome repos files <repository-uuid> --preset openapi --importable
apiome repos files <repository-uuid> --detected-kind openapi-candidate --all
apiome repos files <repository-uuid> --closure
apiome repos files <repository-uuid> --closure --format json
```

#### `repos inspect`

Run content sniff on a cached file (`POST …/files/{file_id}/sniff`). Prints importable verdict, detected kind, version, and reasons. Sniff before import when the Files table shows a pending verdict. Use `--closure` to print the resolved `$ref` closure and flag unresolved targets. Use `--deep` to run the deep pre-import verdict (`POST …/files/{file_id}/verify`) and print validation, lint, fidelity, and secrets findings; exits with code `1` when blocking findings are reported.

```bash
apiome repos inspect <repository-uuid> <file-uuid>
apiome repos inspect <repository-uuid> <file-uuid> --format json
apiome repos inspect <repository-uuid> <file-uuid> --closure
apiome repos inspect <repository-uuid> <file-uuid> --closure --format json
apiome repos inspect <repository-uuid> <file-uuid> --deep
apiome repos inspect <repository-uuid> <file-uuid> --deep --format json
```

#### `repos verify`

Check repository file integrity and commit signature metadata (`GET …/files` or `GET …/files/{file_id}`). Prints per-file integrity and signature status. Exits with code `1` when any file has failed git blob verification or an invalid signature. Omit the file UUID to verify all files (fetches all pages by default).

```bash
apiome repos verify <repository-uuid>
apiome repos verify <repository-uuid> <file-uuid>
apiome repos verify <repository-uuid> --format json
apiome --json repos verify <repository-uuid>
```

#### `repos import`

Import a repository file into the catalog (`POST …/files/{file_id}/import`), many files in one batch run (`POST …/imports:batch`), or per a GitOps manifest (`POST …/imports:manifest`). Single-file mode requires a file UUID argument. Batch mode selects files with `--files` (comma-separated globs) or `--regex`, then applies either global target flags or a `--map` YAML/JSON file with per-path mappings. Manifest mode uses `--manifest` to import from the repository's scanned `.apiome.yaml`, or `--manifest-file PATH` to validate and import from a local manifest file (resolved against scanned repository files). Use exactly one target mode per file: `--new-project` (create project + version from document metadata), or `--project` with optional `--version-id` (existing version) or `--version-name` (new version under the project). `--resume-run-id` retries a prior batch or manifest run without re-selecting files. Reuses the same `ImportResult` output as `import openapi` / `import arazzo` for single imports; batch and manifest modes print an aggregate summary. `--dry-run` plans without persisting.

```bash
apiome repos import <repository-uuid> <file-uuid> --new-project
apiome repos import <repository-uuid> <file-uuid> --new-project --version-name 1.0.0
apiome repos import <repository-uuid> <file-uuid> --project <project-uuid> --version-name 2.0.0
apiome repos import <repository-uuid> <file-uuid> --project <project-uuid> --version-id <version-uuid>
apiome repos import <repository-uuid> <file-uuid> --new-project --dry-run
apiome repos import <repository-uuid> --files "**/openapi*.yaml" --new-project
apiome repos import <repository-uuid> --files "**/*.yaml" --map ./import-map.yaml
apiome repos import <repository-uuid> --regex 'openapi' --project <project-uuid> --version-id <version-uuid>
apiome repos import <repository-uuid> --resume-run-id <batch-run-uuid>
apiome repos import <repository-uuid> --manifest
apiome repos import <repository-uuid> --manifest-file ./.apiome.yaml
apiome repos import <repository-uuid> --manifest --dry-run
apiome --json repos import <repository-uuid> --files "**/*.yaml" --new-project
```

#### `repos imports`

List import provenance for a repository (`GET …/imports`). Filters: `--project`, `--version-id`, `--actor` (user UUID), `--since` / `--until` (ISO-8601). Table columns: file path, project, version, importer, `imported_at`, blob SHA.

```bash
apiome repos imports <repository-uuid>
apiome repos imports <repository-uuid> --project <project-uuid>
apiome repos imports <repository-uuid> --version-id <version-uuid> --format json
apiome repos imports <repository-uuid> --actor <user-uuid> --since 2026-06-01T00:00:00Z
```

### Repository auto-refresh

Trigger and inspect the repository auto-refresh loop from the CLI — the same "Refresh now" action and per-file state the Repositories → Specs tab shows. `REPO` is a repository UUID **or** a repository name (`acme/api` is matched against the repository's full name, then its display name).

#### `repository refresh`

Run a **spec-faithful** refresh (`POST …/repositories/{id}/refresh`): every enqueued job replays that file's stored import spec instead of importer defaults, only files newer than the last import are enqueued (freshness gate), and a hand-edited version is held rather than clobbered (divergence guard). It runs even when scheduled auto-refresh is switched off. Omit `--path` to refresh the whole repository; add `--branch` to scope one branch.

By default the command waits until the refreshed files settle, then prints their final state and any recorded refresh cycles. It exits `1` when a file ends in the `failed` state or a refresh cycle failed; a file held by the divergence guard is reported prominently but is **not** a failure.

```bash
apiome repository refresh acme/api
apiome repository refresh acme/api --path openapi.yaml
apiome repository refresh acme/api --path openapi.yaml --branch release
apiome repository refresh acme/api --no-wait
apiome repository refresh acme/api --poll-interval 2 --refresh-timeout 300
apiome --json repository refresh acme/api
apiome repository refresh <repository-uuid> --format json
```

#### `repository refresh status`

List per-file refresh state for a repository: each imported file lineage with its materialized status — `up-to-date`, `stale`, `refreshing`, `failed`, `diverged`, or `unknown` when no stored spec could be read. Reads the discovered-spec catalog for the repository and each lineage's stored import spec (`GET …/repository-imports/{id}/spec?path=`).

```bash
apiome repository refresh status acme/api
apiome repository refresh status acme/api --path openapi.yaml
apiome repository refresh status acme/api --all-branches
apiome repository refresh status acme/api --branch release --limit 200
apiome repository refresh status acme/api --format json
```

### MCP catalog

Register, list, and inspect external MCP servers in your tenant's catalog. These commands
require an API key and a tenant scope (`--tenant` or `APIOME_TENANT_ID`); the server
re-scopes from the token, so you only ever see your own catalog.

Register a server (`POST /v1/mcp/{tenant}/endpoints`). `--name` and `--url` are required;
`--transport` defaults to `streamable_http` (`sse` and `stdio` are also accepted):

```bash
apiome mcp register --name "Weather MCP" --url https://mcp.example.com/sse
apiome mcp register --name "Weather MCP" --url https://mcp.example.com/sse --transport sse
apiome mcp register --name "Weather MCP" --url https://mcp.example.com/sse \
  --description "Weather lookups" --category tools --visibility public
```

Attach an outbound credential while registering — `--bearer` seals a bearer token, `--header`
seals a custom header secret as `Name:Value` (the two are mutually exclusive). The secret is
sealed server-side via `PUT …/credentials` and is never echoed back:

```bash
apiome mcp register --name "Weather MCP" --url https://mcp.example.com/sse --bearer "$MCP_TOKEN"
apiome mcp register --name "Weather MCP" --url https://mcp.example.com/sse --header "X-Api-Token: $MCP_TOKEN"
```

List the catalog (`GET /v1/mcp/{tenant}/endpoints`) and show one endpoint by id
(`GET /v1/mcp/{tenant}/endpoints/{id}`). Both honour the global `--json` flag and a local
`--output json`:

```bash
apiome mcp list
apiome mcp list --output json
apiome mcp show <endpoint-uuid>
apiome --json mcp show <endpoint-uuid>
```

Trigger a discovery run and follow it to completion (`POST …/endpoints/{id}/discover`, then
poll `GET …/endpoints/{id}/jobs/{job_id}`). On a terminal run the CLI prints the new version,
a change summary, and a best-effort quality score (`GET …/versions/{version_id}/lint`); a
failed run or a timeout exits non-zero:

```bash
apiome mcp discover <endpoint-uuid>
apiome mcp discover <endpoint-uuid> --no-wait
apiome mcp discover <endpoint-uuid> --import-timeout 300 --poll-interval 2
apiome mcp discover <endpoint-uuid> --output json
```

`--wait` (default) polls until the job reaches `completed` or `failed`; `--no-wait` enqueues the
run and prints the job id without blocking. `--import-timeout` caps the total wait (and the
per-request HTTP timeout) at the given seconds — like the `import` poll loop, it defaults to
120s and overrides the global `--timeout`. Concurrent discover requests on the same endpoint are
de-duplicated server-side: the existing in-flight job is returned with a "deduplicated" note.

Score a discovered surface and list its lint findings (`GET …/versions/{version_id}/lint`). This
is the MCP-catalog analogue of the project `lint` command: a deterministic 0-100 quality score,
an A-F grade, and itemized findings for one version snapshot:

```bash
apiome mcp lint <endpoint-uuid>
apiome mcp lint <endpoint-uuid> --version <version-uuid>
apiome mcp lint <endpoint-uuid> --output json
apiome mcp lint <endpoint-uuid> --min-grade B
```

`--version` targets a specific snapshot; omitted, the endpoint's current (latest discovered)
version is scored — the CLI exits with guidance when the endpoint has never been discovered.
`--min-grade` turns the report into a CI gate, exiting non-zero when the grade is worse than the
floor (A best, F worst). `--output json` (or the global `--json`) prints the raw report.

Gate a discovered surface on MCP **protocol conformance and agent-readiness**
(`GET …/versions/{version_id}/conformance`). The server evaluates a rule profile against the
snapshot, scores it, and computes the CI gate; the CLI exits non-zero when the gate fails:

```bash
apiome mcp conformance <endpoint-uuid>
apiome mcp conformance <endpoint-uuid> --version <version-uuid>
apiome mcp conformance <endpoint-uuid> --profile mcp-agent-readiness
apiome mcp conformance <endpoint-uuid> --fail-on warning --min-score 80
apiome mcp conformance <endpoint-uuid> --format sarif
apiome mcp conformance <endpoint-uuid> --format junit
```

`--profile` selects the rule set: `mcp-conformance` (default, all rules), `mcp-protocol`, or
`mcp-agent-readiness`. `--fail-on error|warning|info|none` (default `error`) and `--min-score
0..100` are passed through so the server computes the gate. `--format sarif|junit` echoes the raw
gate artifact for CI ingestion **and still exits non-zero on a failing gate** (the gate is always
read from the JSON report, never inferred from the artifact); `--output json` (or the global
`--json`) prints the report.
Rules that require a captured protocol transcript are reported as **skipped, not passing** — the
human report prints an explicit "NOT EVALUATED" note listing them.

List the rule catalog, including the MCP specification version and source reference each rule
cites (`GET /v1/mcp/conformance/rules`):

```bash
apiome mcp conformance-rules
apiome mcp conformance-rules --profile mcp-protocol
apiome mcp conformance-rules --output json
```

### MCP governance (policy & key capabilities)

Tenant MCP policy and per-key capability grants are managed with a **session bearer**
(`APIOME_SESSION_TOKEN` / `--session-token`) and tenant scope. Mutations require a
**tenant administrator** JWT — workspace API keys cannot write governance (MTG-3.4 / MTG-5.3).

Print or replace the tenant policy (`GET` / `PUT /v1/tenants/{slug}/mcp-policy`). `--json`
emits the raw document; `policy set` accepts a JSON file (or `-` for stdin) and/or field
flags. Flags alone fetch the current policy, merge, validate locally, then PUT:

```bash
apiome mcp policy get
apiome --json mcp policy get
apiome mcp policy set --file policy.json
apiome mcp policy get --output json | apiome mcp policy set --file - --allow-anonymous false
apiome mcp policy set --default-mode explicit --allow-anonymous false
```

Example `policy.json` body (matches `TenantMcpPolicyPutRequest`; response-only
`updated_at` / `updated_by` fields are stripped when piping `get` into `set`):

```json
{
  "default_mode": "all",
  "allow_anonymous_mcp": true,
  "tools": [
    {
      "tool_id": "ping",
      "in_ceiling": true,
      "default_enabled": true,
      "anonymous_enabled": true
    }
  ]
}
```

Read or replace per-key grants. `key capabilities get` projects
`GET …/mcp-keys/{id}` onto `{mode, enabled_tools}` so the shape matches
`PUT …/capabilities`:

```bash
apiome mcp key capabilities get <key-uuid>
apiome --json mcp key capabilities get <key-uuid>
apiome mcp key capabilities set <key-uuid> --mode inherit
apiome mcp key capabilities set <key-uuid> --mode explicit --tool ping --tool spec.list
apiome mcp key capabilities set <key-uuid> --file caps.json
```

### Export the agent invocation audit

Write one **finalized** UTC day of the agent invocation audit to stdout or `--out` for a SIEM
(`GET /v1/tenants/{tenant}/agent-invocations/export`, API key, ATQ-4.5). `--format` is `jsonl`
(default, one JSON object per line) or `csv`. Each row has every stored audit column, plus
`key_name` and a hashed `key_fingerprint`; the key secret never appears.

```bash
apiome mcp agent-invocations export --day 2026-11-14
apiome mcp agent-invocations export --day 2026-11-14 --format csv --out day.csv
apiome mcp agent-invocations export --day 2026-11-14 | jq -c 'select(.outcome != "success")'
```

A day that is not finalized yet (today, or less than about six hours after it ended) prints
`HTTP 409 agent-invocations-day-not-final: …` with the time it can be exported. A day past the
plan's retention prints `HTTP 410 agent-invocations-day-past-retention: …`. Both exit with code 2.

### Import JSON Schema types

Import system-wide JSON Schema type definitions (typically a `$defs` library) into the platform type table:

```bash
apiome import json-schema-type ./common-types.json
apiome import json-schema-type https://example.com/schemas/common-types.json
apiome import json-schema-type ./email.json --name contact_email --description "Primary email"
apiome import json-schema-type ./common-types.json --dry-run
apiome import json-schema-type ./common-types.json --publish public
apiome import json-schema-type ./common-types.json --publish private
```

Use `--publish public` to import into the system-wide type library (master tenant only). Use `--publish private` or omit the flag to import tenant-scoped types. `--visibility` is an alias for `--publish`.

Requires an API key (for `creator_id`) but not a tenant-scoped import target. If you run `import json-schema` on a type library file, the CLI suggests `import json-schema-type` instead.

### Update a project

`apiome projects update <slug-or-id>` changes a project's name, slug, description or domain
(`PUT /v1/projects/{tenant}/{id}`). Only the fields that change are sent.

```bash
apiome projects update payments-api \
  --description 'Charges, refunds, payouts, and disputes.' \
  --domain finance

# Preview the change as a diff; nothing is sent.
apiome projects update payments-api --rename payments-v2 --dry-run

# Change the slug. Asks for confirmation; --yes skips it (needed in scripts and CI).
apiome projects update payments-api --rename payments-v2 --yes
```

`--rename` warns that links, scripts and CLI commands using the old slug stop working: there is
no redirect from an old slug. `--domain` takes `iot`, `social`, `gaming`, `travel`, `media`,
`ecommerce`, `healthcare`, `finance`, `saas`, `education`, `realestate`, `logistics`, or `none`
to clear it. `--description ''` clears the description.

Edit a JSON dump and apply it with `--from-file`. Only `name`, `slug`, `description`, `enabled`
and `metadata` are read from the file; everything else in the dump is ignored:

```bash
apiome --json projects get <uuid> > project.json
# edit project.json …
apiome projects update <uuid> --from-file project.json --dry-run
apiome projects update <uuid> --from-file project.json
```

Every update is sent with the project's `updated_at` as a precondition — the dump's for
`--from-file`, otherwise the one read just before the write. If someone changed the project in
between, nothing is written and the command exits **6** with a hint to re-fetch.

### Delete a project

`apiome projects delete <slug-or-id>` shows what will be removed (versions — and how many are
published — classes, properties, paths), then deletes the project **permanently** once you type its
slug exactly (case-sensitive):

```bash
apiome projects delete payments-api            # type "payments-api" to confirm
apiome projects delete payments-api --yes      # scripts: the argument must be the exact slug
apiome projects delete payments-api --archive  # soft delete; restorable (Projects → Show deleted → Undelete project)
apiome --json projects delete payments-api --yes
# {"deleted":true,"slug":"payments-api","permanent":true}
```

A project with published versions is refused with exit **6** unless you pass `--force`
(`--archive` included). A permanent delete is refused when the project's versions have audit
history — archive it instead.

### Export a project

`apiome projects export <slug-or-id>` writes the whole project — versions, classes with their
properties, paths with their operations, the property library and tags — as one
document ([format](https://github.com/apiome/apiome/blob/main/apiome-docs/docs/reference/cli-export-format.md)):

```bash
apiome projects export payments-api --output ./backups/payments-api.json
apiome projects export payments-api --format yaml --gzip > backup.yaml.gz
apiome projects export payments-api --versions v2.0.0,v2.1.0 --exclude tags
```

The output is deterministic by default (sorted keys, no timestamp): the same project state gives
the same bytes, and the SHA-256 printed on stderr identifies it. Counts go to stderr, so stdout
stays clean for pipes. JSON is written one version at a time; YAML is built in memory.

### Fork a version into another project

`apiome versions fork <project> <source-version> --into <target-project> --to <new-version>` copies
a version's classes and their properties into another project as a new draft version, with its
lineage recorded for merge-back (`POST /v1/versions/{tenant}/{target}/fork`). Paths are not copied.

```bash
apiome versions fork payments-api v2.1.0 --into payments-sandbox --to 3.0.0 --dry-run
apiome versions fork payments-api stable --into payments-sandbox --to 3.0.0 \
  --notes 'Major: removes legacy /charges' --include-tags
apiome --json versions fork payments-api 2.1.0 --into payments-sandbox --to 3.0.0
```

The source is a version label (`2.1.0` or `v2.1.0`), a revision UUID or a version tag. `--to` must
be `MAJOR.MINOR.PATCH` and greater than the source unless `--allow-lesser`. A label the target
already has exits **6**. A fork always targets a different project; within one project, branch.

### Unpublish a version

`apiome versions unpublish <project> <version> --reason <text>` returns a published version to
draft (`POST /v1/versions/{tenant}/{project}/{id}/unpublish`). It first asks the server for a dry
run and prints what will happen — the spec endpoints the version disappears from, the version tags
that move back to the previous published version, the webhook subscribers notified — then asks you
to type the version.

```bash
apiome versions unpublish payments-api v2.1.0 --reason 'Security regression'
apiome versions unpublish payments-api 2.1.0 --reason 'Wrong workspace' --keep-tags --yes
apiome --json versions unpublish payments-api 2.1.0 --silent --yes   # tenant administrators only
```

`--reason` is required unless `--silent`, and is stored — `versions get` shows it. Unpublishing
the project's only published version exits **6** unless `--force`. The older form
`apiome versions unpublish <version> --project <project>` still works.

### Freeze a version's schema

`apiome versions freeze <project> <version>` stores a published version's OpenAPI document
byte-for-byte (`POST /v1/versions/{tenant}/{project}/{id}/freeze-schema`). While frozen,
`/v1/schema/{tenant}/{project}/{version}` serves exactly that snapshot, even after the version's
classes change. The command shows the class / property / path counts, SHA-256 and size, then asks.

```bash
apiome versions freeze payments-api v2.1.0
apiome --json versions freeze payments-api 2.1.0 --yes     # {frozen, sha256, size_bytes, snapshot_url, …}
apiome versions freeze payments-api 2.1.0 --unfreeze        # exit 6 once the snapshot was downloaded
apiome versions freeze payments-api 2.1.0 --force-unfreeze  # tenant administrators
```

### Check two versions for breaking changes (CI gate)

`apiome versions compatibility <project>` compares two stored versions with the native
compatibility engine (`POST /v1/versions/{tenant}/{project}/compatibility`). `--head` defaults to
the latest version and `--base` to the most recent published version before it. Exit `0` = no
unsuppressed breaking change, `6` = at least one, `8` = the server could not answer.

```bash
apiome versions compatibility payments-api                               # latest vs previous published
apiome versions compatibility payments-api --base v2.0.0 --head v2.1.0 --allow-removals
apiome versions compatibility payments-api --ignore path_removed --severity warn
apiome versions compatibility payments-api --sarif > compatibility.sarif  # GitHub code scanning
apiome --json versions compatibility payments-api
```

See the docs site's *Version compatibility gate in CI* page for GitHub Actions and GitLab recipes.
To gate a local OpenAPI file against a published version, use `apiome diff`; for independent
oasdiff evidence, `apiome compat`.

### Delete a version

`apiome versions delete <project> <version>` deletes a version after you type it to confirm
(`DELETE /v1/versions/{tenant}/{project}/{id}`; the version leaves every list and spec URL). It is
meant for drafts:

```bash
apiome versions delete payments-api v2.2.0
apiome versions delete payments-api 2.2.0 --detach-tags --yes            # remove its tags first
apiome versions delete payments-api 2.1.0 --force --reason 'Abandoned'   # published / frozen
```

Version tags pointing at it, or a published / frozen state, exit **6** unless `--detach-tags` /
`--force`. `--force` unpublishes (with `--reason`) and unfreezes the version before deleting it.

### Version tags

`apiome tags list <project>` lists a project's version tags — the version each points to, its
channel, when it was last updated and who created it (`GET /v1/version-tags/{tenant}/{project}`).
`apiome tags show <project> <tag>` shows one tag (by name or id). The server keeps only a tag's
current pointer, so there is no move history.

```bash
apiome tags list payments-api              # first 50; --limit N or --all
apiome tags show payments-api stable
apiome --json tags list payments-api --all  # {total, items: [...]}
```

`apiome tags create <project> <tag> --version <version>` points a new tag at a version
(`POST /v1/version-tags/{tenant}/{project}`). Names are lower-cased and must match
`^[a-z][a-z0-9-]{1,40}$`; a name the project already uses exits **6** (move that tag instead).

```bash
apiome tags create payments-api stable --version v2.1.0
apiome tags create payments-api prod-eu --version v2.0.0 --description 'Pinned for compliance review'
apiome tags create payments-api --from-file tag.json        # flags win over the file
```

`apiome tags update <project> <tag> --version <version>` moves a tag
(`PATCH /v1/version-tags/{tenant}/{project}/{tag_id}`). Before asking, it shows a best-effort blast
radius for the version the tag points at now: mock requests in the last 7 days, frozen-snapshot
downloads and the other tags on it. An immutable tag exits **6**.

```bash
apiome tags update payments-api stable --version v2.1.0
apiome tags update payments-api stable --version 2.1.0 --dry-run
apiome tags update payments-api stable --version 2.1.0 --description 'Promoted for GA' --yes
```

`apiome tags delete <project> <tag>` deletes a tag after you type its name (`--yes` skips). Only
the tag goes, never the version; an immutable tag exits **6**.

### List a project's properties

`apiome properties list <project>` lists the project's property library: name, **type** (the JSON
Schema `format`, else its `type`), whether its schema marks it required, and the classes that use it
(`GET /v1/properties/{tenant}/{project}`, which reports `used_by`).

```bash
apiome properties list payments-api
apiome properties list payments-api --type uuid            # --primitive works too
apiome properties list payments-api --search customer
apiome properties list payments-api --unused               # no class uses them
apiome --json properties list payments-api --all
```

Properties have no tags, so there is no tag column or `--tag` filter. The older
`apiome properties list --project-id <uuid>` still works.

### Show one property

`apiome properties show <project> <property>` shows one property in a single pane: type,
required, constraints (`minimum`, `multipleOf`, `pattern`, `enum` …), examples, description and
every class attribute that uses it, marked required or optional
(`GET /v1/properties/{tenant}/{project}/{id}`, which reports `usage` from apiome-rest 1.354.0).

```bash
apiome properties show payments-api amount
apiome properties show payments-api 5f0c9a8e-1b7d-4c3e-9a51-2d6f8e4b7c10
apiome --json properties show payments-api amount   # the property plus usage[]
```

The name is matched exactly, then ignoring case; a miss exits **2** with "Did you mean: …?".
`--json` prints the full property with `usage` — `[{class_name, attribute_name, required}]`.

### Create a property

`apiome properties create <project>` creates a library property from a primitive
(`POST /v1/properties/{tenant}/{project}`). The primitive's JSON Schema is copied into the
property's `data` (without `$id` / `$schema`) and the examples are added. On a terminal, missing
fields are prompted for; typing part of a primitive's name lists the matches. The prompts, the flags
and `--from-file` (JSON or YAML: `name`, `primitive`, `description`, `examples`; a flag wins) send
identical bodies.

```bash
apiome properties create payments-api                       # prompts
apiome properties create payments-api --name amount --primitive iso4217-money \
  --description 'Monetary amount in smallest unit.' --example 19.99 --example 1000.00 --yes
apiome properties create payments-api --from-file ./props/amount.yaml --yes
```

Each example is validated locally against the primitive's schema (formats included; `multipleOf`
in decimal). Any field-level problem — a taken name, an unknown primitive (with "Did you mean"), a
rejected example, a `tags` key — is printed as `field: message` and exits **7**; nothing is
created. The tenant's primitive list is cached for 5 minutes in `$XDG_CACHE_HOME/apiome/`
(`~/.cache/apiome/`). Properties have no tags, so there is no `--tag`.

### Update a property

`apiome properties update <project> <property>` changes a property
(`PUT /v1/properties/{tenant}/{project}/{id}`). Only changed fields are sent, always with the
property's `updated_at` as `expectedUpdatedAt` — the dump's for `--from-file`, otherwise the one just
read — so a concurrent edit exits **6** instead of being overwritten.

```bash
apiome properties update payments-api amount --description 'Monetary amount.' --add-example 1234.56
apiome properties update payments-api amount --remove-example 19.99 --name total
apiome properties update payments-api amount --primitive decimal --allow-breaking --yes
apiome properties update payments-api amount --required-everywhere --yes
apiome properties show payments-api amount --json > amount.json   # edit, then:
apiome properties update payments-api amount --from-file amount.json --dry-run
```

- `--primitive` re-copies the schema (keeping `examples` and `required`); classes keep their own
  copies, so nothing cascades. It exits **6** listing the class attributes that require the
  property, unless `--allow-breaking`.
- `--required-everywhere` / `--optional-everywhere` sends `requiredEverywhere`: the server sets
  `required` on every class attribute using the property in unpublished versions (published ones
  are counted, not touched) in the same transaction.
- `--dry-run` prints a `-`/`+` diff (schema keys as `data.<key>`); with `--json`,
  `{dryRun, propertyId, changes, request}`.
- A taken name or rejected example exits **7**; `--from-file` cannot be combined with field flags.

### Delete a property

`apiome properties delete <project> <property>` reads the property's `usage` first. Unused, it asks
you to type the name (`--yes` skips) and deletes it. In use, it lists the class attributes and exits
**6**. `--force --yes` sends `DELETE …?force=true`: the server removes those class attributes (with
nested ones) in unpublished versions and soft-deletes the property in one transaction, answering
`detached`; any use in a published version refuses it (409 `property_in_published_version`, exit
**6**, listing class, attribute and version).

```bash
apiome properties delete payments-api unused_prop
apiome properties delete payments-api amount --force --yes
apiome --json properties delete payments-api unused_prop --yes
```

### List a version's classes

`apiome classes list <project> <version>` lists a version's classes: NAME, #PROPS (top-level
properties), TAGS and DESCRIPTION, from `GET /v1/classes/{tenant}?version_id=…` (which reports
`property_count` and `tags` from apiome-rest 1.357.0). `--with-properties` uses the hydrated
`GET /v1/classes/{tenant}/version/{id}/with-properties-tags` — one call for the whole version — and
prints each class's properties (name, type, required; nested ones indented).

```bash
apiome classes list payments-api v2.1.0
apiome classes list payments-api stable --tag financial --search charge
apiome classes list payments-api 2.1.0 --with-properties
apiome --json classes list payments-api 2.1.0 --all      # the raw API payload
```

The version is a label (with or without `v`), a UUID or a version tag. `--json` prints the classes
exactly as the API returns them, after `--tag`, `--search` and `--limit`.

### Create a class

`apiome classes create <project> <version>` creates a class in a **draft** version:
`POST /v1/classes/{tenant}`, then `POST …/{class_id}/properties` per property (the library
property's `data` with `required` set, linked by `property_id`), then the tags
(`POST /v1/project-tags/{tenant}/classes/{class_id}`; a missing project tag is created first).

```bash
apiome classes create payments-api v2.2.0-rc.1                        # prompts
apiome classes create payments-api v2.2.0-rc.1 --name Refund --description 'Reversal of a charge.' \
  --tag financial --property amount:required --property currency:required --property reason --yes
apiome classes create payments-api v2.2.0-rc.1 --from-file ./classes/refund.yaml --yes
```

- The class spec (JSON or YAML): `name`, `description`, `tags` (list), `properties` — each
  `name`, `name:required` or `{name, required}`. Flags win over the file.
- A published version, or one whose OpenAPI is frozen, exits **6**. Field problems — name missing
  or taken, a property listed twice or not in the library — exit **7** before anything is written.
- `--create-missing` (terminal only) creates missing library properties, asking for each one's
  primitive like `properties create`.
- If attaching a property or tag fails, the class is deleted again (exit **1**) so the same name can
  be retried — class names are unique among a version's live classes (apiome-db V280).

### Copy properties to another project

`apiome properties copy <src-project> <names> --to <dst-project>` composes the existing endpoints:
both property lists, then one `POST` per new property (or a `PUT` with `expectedUpdatedAt` per
overwrite) — there is no bulk endpoint. Same tenant only.

```bash
apiome properties copy payments-api amount --to billing-api
apiome properties copy payments-api amount --to billing-api --rename gross_amount
apiome properties copy payments-api 'amount,currency,customer_id' --to billing-api
apiome properties copy payments-api --all --to billing-api --update --yes
apiome properties copy payments-api --all --to billing-api --dry-run
```

- Conflicts (same name in the destination) are skipped by default (`--skip-conflicts`); `--update`
  overwrites after a confirmation (`--yes` skips). Identical definitions are always skipped.
- Before any write, every `$ref` in the copied schemas is checked against the tenant's primitives
  (cached list): a registry URL must equal a primitive `$id`, a relative path must end one; `#…`
  and non-registry URLs are not checked. Any miss exits **7**, listing property → ref.
- `--to <tenant>/<project>` naming another tenant exits **4**.
- More than one write shows `[i/N] name: outcome` progress; a failed write is listed and exits
  **1** after the rest are tried.

### Import primitives in bulk

`apiome primitives import <file>` sends a file of primitives to
`POST /v1/primitives/{tenant}/import` as one type-definition bundle, after a dry run through
`POST …/import/review`.

```bash
apiome primitives import ./acme-primitives.yaml --dry-run
apiome primitives import ./acme-primitives.yaml --yes
apiome primitives import ./acme-primitives.yaml --update --yes --report report.json
apiome --json types list | apiome primitives import --update --yes
```

```yaml
- name: acme-loyalty-id
  base: string                 # a JSON Schema type; every other key is a schema keyword
  pattern: ^LM-[0-9]{8}$
  examples: [LM-00000001, LM-12345678]
```

- The file (JSON or YAML; stdin when omitted or `-`) holds one row, an array of rows, or
  `{"items": [...]}`. A row is `name` + `base` + schema keywords, or `name` + `schema` (the shape
  `types list --json` prints; its `description` / `tags` are copied into the schema, and
  `is_system` rows are skipped).
- Rows are checked locally first (name, `base`, `pattern`, JSON Schema 2020-12, examples); a file
  of more than 50 rows shows a progress bar on a terminal.
- Nothing is written with `--dry-run`, before the confirmation, or — without a terminal — unless
  `--yes` is passed.
- Conflicts (same identity, different schema) are kept by default (`--skip-conflicts`); `--update`
  overwrites them. Identical primitives are always left alone.
- A failed row (local check, review, or the import itself) exits **7**; nothing is written when it
  is found before the import. `--continue-on-error` imports the other rows and exits **0**.
- `--report <path>` writes the per-row JSON report (`rows[].row|name|status|message`, `summary`,
  `importId`, `dryRun`); `--json` prints it on stdout and moves the text to stderr.

### List resources

Human-readable tables (default):

```bash
apiome projects list
apiome projects list --limit 50 --all
apiome properties list payments-api
apiome schemas list
apiome versions list --project-id <uuid>
apiome types list
apiome types show email
apiome types search phone
```

Machine-readable JSON:

```bash
apiome --json projects list
apiome --json schemas get <uuid>
apiome --json types list
apiome --json types show email
```

Fetch a single record:

```bash
apiome projects get <uuid>
apiome properties get <uuid>
```

### Publish and unpublish types

Requires the master tenant API key (Tier 2). Publishing promotes a tenant-owned
type to the system-wide library (`system: true`). Unpublishing demotes a
system-wide type to tenant scope under the master tenant.

```bash
# Publish a tenant-owned type by slug
apiome types publish email

# Publish by UUID
apiome types publish <type-uuid>

# Unpublish a system-wide type
apiome types unpublish email

# Machine-readable result
apiome --json types publish email
```

### Publish and unpublish versions

Requires an API key (Tier 2). Publishing records `published_on` and makes the
version discoverable: `public` adds it to the public catalog, while `private`
publishes it as tenant-protected (visible only within your tenant).

Pass a version UUID directly, or use `--project` to publish by version slug or
label. The default visibility is `public`.

```bash
# Publish a version to the public catalog (by UUID)
apiome versions publish <version-uuid>

# Publish privately (tenant-protected), resolving by project + label
apiome versions publish 1.0.0 --project payments-api --visibility private

# Return a published version to draft (removes it from the catalog)
apiome versions unpublish 1.0.0 --project payments-api

# Machine-readable result
apiome --json versions publish <version-uuid>
```

### Manage hosted mocks

Requires an API key (Tier 2) and tenant scope (`APIOME_TENANT_ID` or
`--tenant`). Mirrors the SIM-2.1 REST control plane: the mock can only be
enabled on a **published** version (drafts are rejected by REST with a
readable error and a non-zero exit), and toggling requires the version
creator or a tenant-administrator role. `mock status` prints the enabled
flag, the stable mock base URL, and — when the usage endpoint is available —
a usage summary for the version.

Pass the project as a UUID or slug and the version as a UUID, slug, or label.

```bash
# Show mock state, base URL, and usage for a version
apiome mock status payments-api 1.0.0

# Widen or narrow the usage rollup window (default 30 days)
apiome mock status payments-api 1.0.0 --days 7

# Enable the hosted mock (published versions only)
apiome mock enable payments-api 1.0.0

# Disable it again
apiome mock disable payments-api 1.0.0

# Machine-readable status: {"version": <VersionSchema>, "usage": <MockUsageResponse|null>}
apiome --json mock status payments-api 1.0.0

# Machine-readable toggle result (raw updated VersionSchema)
apiome --json mock enable payments-api 1.0.0
```

### Run a portable mock (local / CI)

`mock run` needs **no API key and no tenant scope**: it launches a
version-pinned [mock bundle](../apiome-docs/docs/reference/mock-runtime/mock-bundle-format.md), which is the
whole configuration. It prefers a locally installed `apiome-mock` and otherwise
launches the official container image; both execute the same runtime, so both
answer the same mock conformance corpus.

```bash
# Serve a bundle at http://127.0.0.1:8775/{tenant}/{project}/{version}/...
apiome mock run petstore-1.0.0-mock-bundle.json

# Pick the runtime and the port explicitly
apiome mock run petstore-1.0.0-mock-bundle.json --runtime docker --port 9000

# Serve spec paths at the root instead of the hosted URL shape
apiome mock run petstore-1.0.0-mock-bundle.json --base-path root

# Show the command that would run, without launching anything
apiome mock run petstore-1.0.0-mock-bundle.json --dry-run
apiome --json mock run petstore-1.0.0-mock-bundle.json --dry-run

# Verify a signed bundle (the secret is passed via the environment, never argv)
APIOME_MOCK_BUNDLE_SECRET=… apiome mock run bundle.json --require-signature
```

Wait on `GET /ready` (not `/health`) before sending traffic — it reports the
digest of the bundle actually being served. Full reference, including the
runtime's flags, structured log events, and exit codes:
[apiome-docs/docs/reference/mock-runtime/portable-mock-runtime.md](../apiome-docs/docs/reference/mock-runtime/portable-mock-runtime.md).

### Mock configuration as a file (`mock config`)

Requires an API key (Tier 2) and tenant scope. The settings that decide what a mock *returns* —
response correlation, scenarios, the active scenario, chaos, fixture packs — become one document
you can commit, review in a pull request, check for drift in CI, and promote from a staging version
to a production one.

```bash
# Write the version's whole mock configuration as one canonical document
apiome mock config pull payments-api 1.0.0 --out mock-config.json

# What would pushing it change? Exit 0 = in sync, 1 = drift, 2 = the check could not run
apiome mock config diff payments-api 1.0.0 --file mock-config.json

# Validate against the server's own validators and report, without writing
apiome mock config push payments-api 1.0.0 --file mock-config.json --dry-run

# Apply it
apiome mock config push payments-api 1.0.0 --file mock-config.json

# Machine-readable everywhere
apiome --json mock config diff payments-api 1.0.0 --file mock-config.json
```

The document is **whole**: a push replaces every section, and a section the document omits is
cleared rather than left alone — so the committed file is the whole truth about what the mock
returns. It declares `"configFormat": "apiome.mock.config/v1"`, which is what keeps an arbitrary
JSON file from being pushed into a version by accident, and it carries no tenant, project or
version, so the same file works against any of them. Pull output is byte-stable, so pulling a
committed file again produces no diff.

Validation is the server's, never a second copy of it here: a push checks the document through the
very routes that would store it before any of them writes, so a rejected document leaves the
version untouched and every problem is reported at once, each against the path in *your file* that
caused it:

```
mock-config.json was rejected (2 problems):
  scenarios["outage"].operations["GET /pets"]
      status 503 is not defined for GET /pets (set offSpec to allow a deliberately off-spec response).
  correlation.operations["GET /nope"]
      no operation GET /nope exists in this version's spec.
```

Callbacks and the hosted-only knobs (private-mock access mode, the proxy-capture grant) are
deliberately outside the document. Full reference:
[apiome-mock/README.md](../apiome-mock/README.md#mock-configuration-as-a-file-msc-14).

### Preview a mock response (`mock preview`)

Renders one request against a mock and prints what it would return **and why** — the status,
headers, media type and body, plus the decision trace naming which layer produced the body.
Nothing is sent and nothing is written.

```bash
# Against the hosted version (Tier 2 + tenant scope)
apiome mock preview payments-api 1.0.0 --path /pets/42

# A full request: method, headers, repeated query parameters, a body, a scenario, a pinned seed
apiome mock preview payments-api 1.0.0 \
  -X POST --path /pets \
  -H 'Accept: application/json' \
  -q tag=cat -q tag=dog \
  --body '{"name": "Milo"}' \
  --scenario outage --seed 7

# Against a local configuration document instead of the stored settings — iterate before pushing
apiome mock preview payments-api 1.0.0 --path /pets/42 --file mock-config.json

# Fully offline against a bundle: no API key, no tenant scope, no control plane
apiome mock preview --bundle petstore-1.0.0-mock-bundle.json --path /pets/42
apiome --json mock preview --bundle petstore-1.0.0-mock-bundle.json --path /pets/42
```

`--body` takes a literal value, `@FILE`, or `@-` for stdin, and is sent as structured JSON when it
is valid JSON. Both paths render through the portable runtime — the hosted one through the MSC-1.2
dry-run endpoint, `--bundle` by launching `apiome-mock` (or the official image, `--runtime docker`)
the way `mock run` does — so the two give the same answer in the same shape.

Chaos is *reported*, not applied: a preview that slept for a configured latency, or that randomly
answered 500, would be answering a different question. The exit code reports whether the preview
ran, not what the mock would answer — a previewed 404 exits 0.

### Export reconstructed specs (CI artifacts)

Requires tenant scope (`APIOME_TENANT_ID` or `--tenant`). Sends `X-API-Key` when configured so protected published versions are visible. Document bytes go to `--output`; diagnostics and metadata go to stderr. With global `--json`, metadata is JSON on stdout when `--output` is a file, and on stderr when `--output -` so stdout stays byte-safe for pipelines.

```bash
export APIOME_TENANT_ID=acme-corp

# Write OpenAPI JSON to a CI artifact path
apiome spec export \
  --project payments-api \
  --version 1.0.0 \
  --format openapi \
  --output ./artifacts/openapi.json

# Stream YAML to stdout (metadata on stderr)
apiome spec export \
  --project payments-api \
  --version 1.0.0 \
  --format arazzo \
  --yaml \
  --output -

# Machine-readable metadata (document still written to --output file)
apiome --json spec export \
  --project payments-api \
  --version 1.0.0 \
  --format openapi \
  --output ./artifacts/openapi.json
```

### Download original import artifact

`--import-id` is the project version UUID that owns the active import provenance row (`GET /versions/{id}/import-source`). Requires an API key.

```bash
apiome spec download-original \
  --import-id <version-uuid> \
  --output ./artifacts/original.yaml

apiome spec download-original \
  --import-id <version-uuid> \
  --output -
```

## Development

```bash
cd packages/apiome-cli
uv venv --allow-existing
uv sync
uv run pytest tests/ -v
uv run ruff check src/ tests/
```

```bash
yarn cli:lint
```

### Releases

Versions come from [changesets](https://github.com/changesets/changesets). With your change, run
`npx changeset` in this folder, pick `@apiome/cli` and the bump, and commit the
`.changeset/<name>.md` it writes. To ship, a maintainer runs `yarn workspace @apiome/cli
release:version`, merges the result as a `Release: apiome-cli vX.Y.Z` pull request (it bumps the
version and [`CHANGELOG.md`](CHANGELOG.md)) and publishes a GitHub release tagged `cli-vX.Y.Z`. See
*Release the CLI* in the docs site (`apiome-docs/docs/admin/release-the-cli.md`).

See [`AGENTS.md`](AGENTS.md) for contributor conventions, layout, and review checklist.

See the [CLI roadmap](../../docs/ROADMAP_APIOME_CLI.md) for planned commands.
