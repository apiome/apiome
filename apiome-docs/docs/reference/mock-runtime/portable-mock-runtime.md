---
title: "Portable mock runtime"
description: "Run a mock bundle with apiome mock run or the official image."
sidebar_position: 3
tags: [mocks, cli]
---

A **portable mock** is a [mock bundle](./mock-bundle-format.md) served by the same runtime the hosted
mock uses — on a laptop, in CI, or inside an air-gapped network. There is no database, no control
plane connection, and no tenant credential anywhere in the picture: the bundle is the whole
configuration.

| | |
|---|---|
| CLI | `apiome mock run BUNDLE` |
| Runtime | `apiome-mock run --bundle BUNDLE` (apiome-mock ≥ 0.3.0) |
| Image | `ghcr.io/apiome/apiome-mock` — [how it is published](#publishing) |
| Liveness | `GET /health` |
| Readiness | `GET /ready` |
| Conformance | `apiome-mock selftest` · `apiome-mock conformance --base-url URL` |
| Serverless | [Serverless mock adapter](./serverless-mock-adapter.md) — the same runtime as a function |

Both the CLI and the image execute the **identical runtime**, and both are held to the same
[mock conformance corpus](#conformance) — that is what "portable" is allowed to mean here.

---

## Quick start

Export a bundle for a mock-enabled version, then run it:

```bash
curl -sS -H "Authorization: Bearer $APIOME_TOKEN" \
  "http://localhost:8000/v1/versions/acme-corp/$PROJECT_ID/$VERSION_RECORD_ID/mock/bundle" \
  -o petstore-1.0.0-mock-bundle.json

apiome mock run petstore-1.0.0-mock-bundle.json
```

```
Starting mock (local) at http://127.0.0.1:8775/acme-corp/petstore/1.0.0
  readiness  http://127.0.0.1:8775/ready
  command    apiome-mock run --bundle /home/you/petstore-1.0.0-mock-bundle.json --host 127.0.0.1 --port 8775 --base-path version
```

```bash
curl http://127.0.0.1:8775/acme-corp/petstore/1.0.0/pets
```

`apiome mock run` prefers a locally installed `apiome-mock`, and otherwise launches the official
image. Force either one with `--runtime local` / `--runtime docker`, and preview the exact command
with `--dry-run`.

### Docker directly

```bash
docker run --rm -p 8775:8775 \
  -v "$PWD/petstore-1.0.0-mock-bundle.json:/bundle/mock-bundle.json:ro" \
  ghcr.io/apiome/apiome-mock:latest run
```

The image defaults `APIOME_MOCK_BUNDLE=/bundle/mock-bundle.json` and
`APIOME_MOCK_HTTP_HOST=0.0.0.0`, so mounting a bundle at that path is all `run` needs. The same
image still runs the hosted, database-backed mock as its default command (`serve`).

### Publishing

CI builds the image on every pull request and runs `selftest` in it. It publishes `linux/amd64` only,
to the project's own registry as `<registry>/apiome-mock`:

| Push to | Tags |
|---|---|
| `main` | `<version>`, `latest`, `<commit sha>` |
| `develop` | `develop`, `<version>-dev.<12-character sha>`, `<commit sha>` |

A `<version>` tag is published once and never overwritten. `latest` moves with `main`.

CI does not publish a multi-architecture image or the `ghcr.io/apiome/apiome-mock` name. Build both
architectures by hand:

```bash
apiome-mock/scripts/build-image.sh --push ghcr.io/apiome/apiome-mock:0.7.0
# PLATFORMS=linux/amd64 apiome-mock/scripts/build-image.sh --load apiome-mock:dev   # local testing
```

---

## URL shape

By default the runtime serves the spec under the **hosted URL shape**, so a request that works
against the hosted mock works against the portable one by changing only the host:

```
http://127.0.0.1:8775/{tenant}/{project}/{version}/{spec path}
```

Pass `--base-path root` to serve spec paths directly at `/` instead
(`http://127.0.0.1:8775/pets`). `/health` and `/ready` are reserved in both modes and are never
routed to the spec, and the `__mock__` segment under the mounted prefix is reserved for the data
lifecycle control plane (fixture packs, session reset — see
[Mock fixture packs](./mock-fixture-packs.md)).

Anything outside the mounted prefix answers `404` as `application/problem+json`, naming the prefix
that *is* mounted.

## Readiness

| Endpoint | Meaning | Codes |
|---|---|---|
| `GET /health` | **Liveness.** The process is up and serving HTTP. | `200` |
| `GET /ready` | **Readiness.** The bundle is verified, compiled, and mounted. | `200`, `503` while starting |

Wait on `/ready`, not `/health`: a bundle that fails verification never reaches ready (the process
exits instead), and `/health` cannot tell you *which* bundle answered.

```json
{
  "status": "ready",
  "runtime": {
    "name": "apiome-mock",
    "version": "0.7.0",
    "mode": "portable",
    "basePath": "version",
    "mount": "/acme-corp/petstore/1.0.0"
  },
  "bundle": {
    "digest": "sha256:90591f2f…",
    "tenant": "acme-corp",
    "project": "petstore",
    "version": "1.0.0",
    "signed": true,
    "operations": 5,
    "scenarios": ["quota-exceeded"],
    "fixtures": []
  },
  "protocols": {
    "http":    { "served": true, "path": "" },
    "graphql": { "served": false, "reason": "this runtime serves HTTP only: GraphQL routes are not in mock bundle format v1, …" },
    "connect": { "served": false, "reason": "…" },
    "grpc":    { "served": false, "reason": "…" },
    "events":  { "served": false, "reason": "…" }
  }
}
```

`bundle.digest` is the bundle's stable identity — assert it in CI to prove the job ran against the
artifact it thinks it did.

`protocols` has one entry per protocol — `http`, `graphql`, `connect`, `grpc`, `events` — and
every entry is always present. Branch on `served` only. A served HTTP-carried protocol carries
`path`, relative to the mount (`""` is the mount itself). A served native listener carries `port`.
An unserved one carries `reason`, one sentence you can act on. Today the portable runtime serves
HTTP only. The [mock-action](../ci/mock-action.md) reads this object to hand a job its
per-protocol URLs, or to fail the step with the reason.

The container image's `HEALTHCHECK` polls `/health`. In a Compose or Kubernetes deployment, wire
`/health` to the liveness probe and `/ready` to the readiness probe.

## Structured logs

Every line on stdout is a single JSON object — including uvicorn's own lifecycle lines — so a log
collector needs exactly one parser. Common keys: `event`, `level`, `timestamp` (ISO-8601 UTC).

| `event` | When | Notable fields |
|---|---|---|
| `portable_runtime_starting` | Before the bundle is loaded | `runtime_version`, `host`, `port`, `config` (secrets redacted), `digest` |
| `portable_runtime_ready` | Application startup complete | `digest`, `tenant`, `project`, `version`, `mount`, `operations`, `scenarios`, `signed` |
| `mock_request` | One per served request | `method`, `path`, `status`, `duration_ms`, `digest` |
| `mock_callback_attempt` | One per callback delivery attempt | `callback`, `destination` (query redacted), `attempt`, `delay_ms`, `status`, `error`, `duration_ms` |
| `mock_callback_delivery` | One per callback delivery, terminal | `callback`, `digest`, `outcome`, `destination`, `trigger`, `status`, `attempts`, `detail` |
| `portable_runtime_stopped` | Application shutdown | `digest` |
| `bundle_invalid` / `bundle_incompatible` | The bundle was rejected at startup | `problems[]` with stable `code`s |

```json
{"method": "GET", "path": "/acme-corp/petstore/1.0.0/pets", "status": 200, "duration_ms": 0.4, "digest": "sha256:90591f2f…", "event": "mock_request", "level": "info", "timestamp": "2026-07-28T03:18:42.876956Z"}
```

Turn the per-request line off with `--no-access-log` (lifecycle events still emit). Raise or lower
verbosity with `--log-level`.

## Configuration

Configuration comes from **declared flags and declared environment variables only**. No
configuration file is read, and no `.env` file is picked up from the working directory — a laptop
and a container given the same flags and environment resolve to identical configuration. A flag
always wins over its environment variable; omitting a flag leaves the environment in charge.

| Flag | Environment variable | Default | Meaning |
|---|---|---|---|
| `--bundle PATH` | `APIOME_MOCK_BUNDLE` | *(none)* | Bundle document to serve. Required. |
| `--host ADDR` | `APIOME_MOCK_HTTP_HOST` | `127.0.0.1` (`0.0.0.0` in the image) | Bind address. |
| `--port PORT` | `APIOME_MOCK_HTTP_PORT` | `8775` | TCP port. |
| `--base-path {version,root}` | `APIOME_MOCK_BASE_PATH` | `version` | URL shape (see above). |
| `--require-signature` | `APIOME_MOCK_REQUIRE_SIGNATURE` | `false` | Refuse to start on an unsigned bundle. |
| *(none — env only)* | `APIOME_MOCK_BUNDLE_SECRET` | *(none)* | Shared HMAC secret the signature must verify against. |
| `--log-level LEVEL` | `APIOME_MOCK_LOG_LEVEL` | `INFO` | Structured log level. |
| `--no-access-log` | `APIOME_MOCK_ACCESS_LOG` | `true` | Per-request `mock_request` line. |
| `--callbacks` | `APIOME_MOCK_CALLBACKS_ENABLED` | `false` | Deliver the bundle's contract callbacks/webhooks outbound. Off by default: a portable mock makes no network connections unless it is told to. |
| `--callback-allow-private` | `APIOME_MOCK_CALLBACK_ALLOW_PRIVATE` | `false` | Permit callback destinations on loopback/private addresses, for a CI job whose receiver runs beside the mock. |
| `--callback-timeout SECONDS` | `APIOME_MOCK_CALLBACK_TIMEOUT_SECONDS` | `5` | Ceiling on one callback delivery attempt. |
| `--max-request-body-bytes BYTES` | `APIOME_MOCK_MAX_REQUEST_BODY_BYTES` | `1048576` | Largest request body the runtime reads. A bigger one is refused with `413` before it is read. |
| `--session-ttl SECONDS` | `APIOME_MOCK_SESSION_TTL_SECONDS` | `3600` | Sliding TTL for `X-Mock-Session` state. |
| `--session-max-resources COUNT` | `APIOME_MOCK_SESSION_MAX_RESOURCES` | `200` | Resources per session. |
| `--session-max-bytes BYTES` | `APIOME_MOCK_SESSION_MAX_BYTES` | `1048576` | JSON bytes per session. |
| `--session-max-sessions COUNT` | `APIOME_MOCK_SESSION_MAX_SESSIONS` | `10000` | Concurrent sessions. |
| `--session-max-total-bytes BYTES` | `APIOME_MOCK_SESSION_MAX_TOTAL_BYTES` | `268435456` | JSON bytes of all sessions together. |

The signing secret is deliberately **environment-only**: a value on a command line is readable by
every user on the machine through `ps`. `apiome mock run --runtime docker` forwards it by name
(`--env APIOME_MOCK_BUNDLE_SECRET`), so the value passes through the daemon without ever appearing
in an argument list.

Print exactly what a given invocation resolved to:

```bash
apiome-mock run --bundle ./mock-bundle.json --port 9000 --print-config
```

## Exit codes

| Code | Meaning |
|---|---|
| `0` | Success. |
| `2` | Configuration error — a missing or invalid flag/environment value. |
| `3` | Bundle verification failed — malformed, tampered, unsigned when required, or credential-bearing. |
| `4` | Bundle is well-formed but incompatible with this runtime version. |
| `5` | Conformance failures. |

Check a bundle before a job depends on it:

```bash
apiome-mock verify --bundle ./mock-bundle.json --json
```

## Conformance

The runtime ships a shared conformance corpus: a declarative set of requests and expected
responses, run against a *running* mock. Passing it is what lets the CLI and the image claim
identical behavior.

```bash
apiome-mock selftest                                    # serve the packaged bundle, run the corpus
docker run --rm ghcr.io/apiome/apiome-mock:latest selftest
apiome-mock conformance --base-url http://127.0.0.1:8775  # run it against a mock you started
```

`selftest` needs no mount, no published port, and no external corpus, so "this image passes the
corpus" is one reproducible command. Both commands exit `5` on any failure and print (or, with
`--json`, emit) the failing case, the reason, and what the case exists to pin down.

The corpus covers example-first responses, path parameters, request validation, `405`/`404`/`406`
handling, forced statuses (`Prefer: code=`), scenarios and scenario sequences, declarative match
rules and bounded templates, chaos injection and delay reporting, session-scoped CRUD and its
isolation, fixture packs and the session-reset lifecycle, seeded deterministic synthesis, the
synthesis and validation limits below, the [security headers](#security-headers), and the two
operational endpoints.

The corpus document declares a `corpusVersion` and resolves a content digest over its canonical
JSON, both reported in `--json` output under `corpus`. That identity is what a release-proof mock
attestation records, so "which corpus proved this" survives long after the job's logs are gone.

## Attesting a run

`attest` turns what `verify` and `conformance` proved into the record a release proof attaches
(PMR-3.2): the bundle digest, this runtime's version, the corpus identity and result, and every
fixture-pack digest.

```bash
apiome-mock conformance --base-url http://127.0.0.1:8775 --json > conformance.json
apiome-mock attest --bundle ./mock-bundle.json --conformance conformance.json --out mock-attestation.json
```

A record is always written — a failing corpus produces one saying `failed`, and no corpus at all
produces one saying `missing`, never silence. The exit code is what fails the job (`5` on
conformance failure). See
[Release-proof mock attestation](./mock-release-attestation.md).

## Hosted/portable parity

Passing the corpus proves each deployment is correct on its own. `parity` proves the two *agree* —
it runs the same corpus against both and diffs every response, which catches drift that per-side
pass/fail hides (two runtimes can each satisfy the corpus while disagreeing on something the corpus
does not assert):

```bash
apiome-mock parity \
  --hosted-url https://mock.apiome.dev --hosted-mount /acme/petstore/1.0.0 \
  --portable-url http://127.0.0.1:8775
```

```
[MATCH] scenario-header-serves-the-canned-response
[DIFF]  chaos-delay-is-reported-on-the-response
        header x-mock-chaos-delay-ms: hosted '5', portable None
39/39 cases match between hosted and portable (2 deployment-shape cases skipped)
```

Compared: status, the mock's own semantic headers (`X-Mock-*`, `Content-Type`, `Allow`,
`Retry-After`, `X-Content-Type-Options`, `Content-Security-Policy`), and the body — structurally when both sides return JSON, so key order and
whitespace never register as a difference. Not compared: transport headers (`date`, `server`,
`content-length`), which differ between a container and a hosted service without any *behavior*
differing, and the reserved operational endpoints (`/health`, `/ready`), which describe the
deployment rather than the contract and are reported as skipped. Exit code is `6` on any
difference.

## In CI

The [mock action](../ci/mock-action.md) starts a pinned runtime for the rest of a job,
hands back a loopback-only service URL, and removes the container automatically when the job ends:

```yaml
- uses: apiome/apiome/mock-action@v1
  id: mock
  with:
    bundle: petstore-1.0.0-mock-bundle.json
    image: ghcr.io/apiome/apiome-mock:0.7.0   # pin a version or a digest
    conformance: "true"

- run: npm test
  env:
    API_BASE_URL: ${{ steps.mock.outputs.service-url }}
```

The action publishes `bundle-digest` and `runtime-version` as outputs and writes them to the job
summary. Record or assert them: a green suite proves nothing if nobody can tell which artifact
answered it.

## As a serverless function

The same runtime answers a bundle from inside an AWS Lambda, a Google Cloud Run function, or an
Azure Function — no container and no open port. It is the same ASGI application this page
describes, reached through a narrow event adapter, and the corpus above is run through each
provider's real event shape to prove it.

```bash
apiome-mock serverless --provider aws-lambda --bundle petstore-1.0.0-mock-bundle.json
```

Preflight reports the provider's published package, payload, and timeout limits, measures what a
cold start actually costs against the provider's budget, and refuses a bundle carrying a cloud
credential. Full guide: [Serverless mock adapter](./serverless-mock-adapter.md).

## Synthesis and validation limits

A published spec decides how much work one request does, so the runtime — hosted, portable and
serverless alike — bounds it. A request never waits on a spec that would otherwise hang the mock or
exhaust its memory:

| Limit | Value | What happens past it |
| --- | --- | --- |
| Array items synthesized | 5 | A larger `minItems` still gets 5 items. |
| String length synthesized | 4,096 characters | A larger `minLength`, or a `pattern` that repeats, is cut to 4,096. |
| Nesting depth | 8 levels | Deeper required properties, such as a schema that refers to itself, are left `null`. |
| Work per response | 2,000 schema nodes, 1 MiB of text | The rest of the body is left `null`. |
| Time per request | 5 seconds for validation, 5 for synthesis | The request answers `503` with problem type `spec-work-timeout`. |

A body cut short by a limit does not match its schema. The runtime serves it anyway, and the
[response preview](./mock-response-preview.md) reports `schemaValid: false` for it.

A `pattern` that could backtrack badly is **not enforced** on requests. Such a pattern has a repeat
inside a repeat, such as `^(a+)+$`, alternation inside a repeat, a back-reference, more than two
open-ended repeats, or more than 512 characters. A pattern with two open-ended repeats is checked
only on values up to 512 characters. Every other keyword is still checked, and your real API still
enforces the pattern.

The same holds for a scenario rule's `matches` condition. Saving a rule whose `matches` pattern has
a repeat inside a repeat, alternation inside a repeat or a back-reference is refused with a message
that says the pattern can backtrack exponentially. A rule already stored with such a pattern is
dropped when the scenario loads, so it never matches and never runs. Write the pattern without the
nested repeat, for example `^a+$` instead of `^(a+)+$`.

## What the hosted mock counts against a tenant's quota

On the hosted mock, only a request that reaches a published, enabled version counts toward the
tenant's monthly request quota, its usage rows and its sampled access audit. The rows use the
project and version names stored with the spec, never the text of the URL. A request for a project
or version that does not exist, a rejected API key, or a version with its mock disabled is not
counted or audited. Those requests share one rate limit per client address, so probing made-up
names cannot use up a tenant's quota or fill its usage and audit tables. Behind a reverse proxy, the
mock must be told [which proxies to trust](../../admin/operating-apiome.mdx#mock-rate-limits), or every
caller has the proxy's address. A request that reaches a
real version but asks for an operation it does not have still counts.

## Request body limit

Every runtime — hosted, portable and serverless — refuses a request body larger than
`APIOME_MOCK_MAX_REQUEST_BODY_BYTES` (1 MiB by default, 1,024 B to 100 MiB). The check uses the
`Content-Length` header first, so an oversized request is turned away without reading a byte, and
counts the bytes of a chunked request as they arrive. The answer is `413` with a
`application/problem+json` body that names the limit. On the hosted runtime, capture keeps at most
`APIOME_MOCK_CAPTURE_MAX_BODY_BYTES` of a request body, and the token-gated internal bundle routes
(`/__sandbox__`, `/__preview__`) accept up to `APIOME_MOCK_MAX_INTERNAL_BODY_BYTES` (16 MiB by
default). Those routes check `X-Internal-Service-Token` **before** reading the body, so a caller
without the token gets `401` or `403` (or `503` when the token is not configured) and nothing is
parsed.

## Security headers

A specification chooses the media type of its responses, so a mock may answer with `text/html` or
`image/svg+xml` that has script in it. Every runtime — hosted, portable and serverless — therefore
sends two headers with every HTTP response, errors included:

```http
X-Content-Type-Options: nosniff
Content-Security-Policy: sandbox; default-src 'none'
```

The status, the body and the `Content-Type` are the ones the specification declares. Calls from code
(`fetch`, an SDK, `curl`) work as before. A browser that opens the address as a page shows it without
running scripts, submitting forms or loading images and styles. A specification or a scenario that
sets either header itself does not change it. Sandboxes at `/v1/mock/{id}` on the REST API send the
same headers.

## What the portable runtime does not do

Everything that is inherently hosted stays hosted, because it needs the control-plane database:

* API-key authentication, private-draft access, per-tenant quotas, and usage accounting;
* gRPC, SSE, and WebSocket transports (the portable runtime serves HTTP);
* live publish invalidation — a bundle is a pin, and re-pinning means exporting a new bundle.

Everything else — routing, request validation, example-first resolution, schema synthesis,
scenarios, chaos, and stateful CRUD — is literally the same code as the hosted runtime.
