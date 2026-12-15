---
title: "Convert a library item to OpenAPI"
description: "Preview the projection, its reason codes and evidence, then convert to OpenAPI."
sidebar_position: 5
tags: [api-library, export]
---

Converting a library item to an OpenAPI project is an **evidence-first** operation:
before anything is created, apiome computes a deterministic **projection manifest** —
which source construct becomes which OpenAPI construct, and *why anything does not* —
and renders it as a graph, a fidelity report, and an evidence drawer. Approving the
conversion freezes that evidence into the item's history. This page is the walkthrough
plus the reference for the graph legend, status and reason vocabulary, safe defaults,
and historical-versus-fresh evidence.

> **Rule of thumb:** `dropped` means "this construct exists in the source and is not in
> the OpenAPI document". It never means "the source lacked it" (`not-applicable`) and
> never means "apiome couldn't tell" (`unavailable`). The legend keeps those three
> apart — read it before judging a conversion.

```mermaid
flowchart LR
  R[Captured source revision] --> A[Payload analysis]
  R --> E[OpenAPI emitter]
  A --> M[Projection manifest]
  E --> M
  M --> G[Projection graph + evidence drawer]
  M --> F[Fidelity report]
  G --> K[Acknowledged conversion]
  F --> K
  K --> H[Provenance + evidence snapshot]
```

---

## Walkthrough: in the UI

1. Go to **Bring in → API Library**, open the item, and **click “Convert to OpenAPI Project”** — the
   primary action in its header (**“Convert to Project”** for an OpenAPI or Arazzo item,
   **“Re-convert…”** once it has been converted). The preview opens (dialog title **Convert to
   OpenAPI Project — _item_**). Nothing is created until you convert.
2. The header shows the **fidelity score** (`Fidelity n/100`), tier pill, and a banner.
   Every preview carries the same caution: *"The fidelity of the original API may not be
   complete enough to create a fully defined OpenAPI Specification — review the gaps
   below before converting."*
3. The dialog has three tabs — **Summary**, **Projection graph**, **Conversion**:
   - **Summary** lists *What the source provides* and *What OpenAPI favors but is
     missing*, with coverage badges (`from source`, `inferred`, `partial`, `missing`,
     `no OpenAPI form`). **Source OpenAPI version** appears only for an OpenAPI 3.2 source,
     which is written as OpenAPI 3.1. Other sources don't list it.
   - **Projection graph** is the per-construct evidence (next section).
   - **Conversion** shows the OpenAPI document the conversion would create. The **Fill cheap
     gaps** fields (**Title**, **Version**, **Servers**) are on **Summary**.
4. **Select any graph node or table row** to open the evidence drawer; use the safe
   defaults it offers (**Apply & recompute**) to close cheap gaps.
5. Tick the acknowledgement if the tier requires it, then **click “Convert & create
   Project”** — or **Cancel**, which persists nothing. For an item that has been converted
   before, the button reads **“Re-convert”**: it adds a new version to the Project the item
   already produced instead of creating another one.

The new Project is named after the item, and its **description** reads _Converted from the RAML
library item “Bookstore API”._ (the format's own label and the item's name) — or the item's own
description when it has one. Its **slug** is the item's slug plus `-openapi` (for example
`bookstore-api-openapi`), with a short suffix added only when that slug is already taken. Both can
be changed later in **Edit project**.

## The projection graph

The graph shows three lanes — **In the OpenAPI document**, **Omitted from OpenAPI**, and
**Unavailable or not applicable** — from source/native construct to OpenAPI outcome. The
**table below it is the accessible source of truth**: every graph node has one row with
the same status, construct, landing location, scope, and reason, and both are rendered
from the same server manifest, so their counts always agree.

The legend (status is always readable without color — label plus symbol, distinct dash
patterns on edges):

| Status | UI label | Symbol | Meaning |
|---|---|---|---|
| `retained` | **Retained** | `✓` | Carried onto OpenAPI faithfully. |
| `transformed` | **Transformed** | `⇄` | Carried, partly faithful and partly derived. |
| `inferred` | **Inferred** | `∴` | Emitted, but derived rather than read from the source (e.g. a placeholder version). |
| `dropped` | **Dropped** | `×` | In the source; not in the emitted OpenAPI document. |
| `unavailable` | **Unavailable** | `⊘` | apiome cannot determine the construct's fate (analysis was missing, bounded, or failed). |
| `not-applicable` | **Not applicable** | `—` | The source has no such construct — nothing was lost. |

Every row also carries a **scope** — `checklist` (a fidelity-checklist item),
`construct` (an emitted-document construct), `loss` (a recorded loss), or `analysis`
(what the payload analysis could or could not contribute) — and a severity (`info`,
`warn`, `critical`).

Graph mechanics worth knowing:

- **Zoom / reset / keyboard**: scroll to pan, arrow keys move between constructs, Enter
  selects, Escape resets the view.
- **Copy Mermaid** copies (and the download button saves) the graph as sanitized
  Mermaid flowchart text (`conversion-projection.mmd`) — handy for design docs and
  reviews.
- **Aggregation is honesty-preserving**: clean rows may collapse into expandable
  aggregate rows to keep the graph readable, but `dropped`, `unavailable`, and
  `inferred` evidence is **never** aggregated away.
- **Bounds are stated, worst-first**: very large manifests are bounded (construct and
  analysis edges have server-side limits, worst outcomes admitted first) and the graph
  says how many edges were left out. Checklist and loss evidence is never bounded.
- The **snapshot chip** (`snapshot <hash>`) names the manifest hash; the graph warns if
  the report and graph describe different snapshots (the source changed mid-preview).

The manifest is **deterministic**: the same source revision, defaults, and tool
versions produce a byte-identical manifest and hash — what the API and CLI return is
what the UI draws.

## Reason codes: why, and what to do

Every status except `retained` carries exactly one reason code. The drawer shows the
reason's category label, its explanation, and a remediation. The wording is reviewed so
an OpenAPI limit is never blamed for an apiome-side gap (and vice versa):

| Reason code | Category label | What to do |
|---|---|---|
| `destination_unsupported` | **Format limit** | OpenAPI has no equivalent construct; keep the source artifact as the system of record for this detail. |
| `emitter_unsupported` | **Emitter gap** | apiome's converter does not yet place this construct in the OpenAPI document; the source detail is intact and a later converter version can carry it. |
| `source_incomplete` | **Source incomplete** | Supply the missing detail — re-convert with `--title` / `--api-version` / `--server`, or complete the source artifact and re-import it. |
| `source_parse_limit` | **Source incomplete** (parser limit) | apiome's analyzer could not fully read this from the source; the source data itself may be intact. Re-import once analyzer support lands. |
| `option_excluded` | **Excluded by option** | A conversion option excluded this construct; change the option and preview again. |
| `security_redacted` | **Redacted** | A redaction policy withheld this construct; adjust the policy if it should be converted. |
| `target_tool_unavailable` | **Toolchain unavailable** | The toolchain this conversion path needs is unavailable; install or enable it and re-convert. |
| `not_applicable` | **Not applicable** | No action needed — the source has no such construct. |

The `analysis`-scope lane is where parser honesty lives: when the payload analysis was
missing, bounded, or failed, those rows are `unavailable` with `source_incomplete` or
`source_parse_limit` — a parser limit is surfaced as *unknown*, never claimed as a
conversion drop. (See
[Read a library item's format details](./library-item-format-details.md) for what each format's analyzer
can and cannot read.)

## The evidence drawer

Selecting a node or row shows, for that construct: the status chip and severity, the
reason category and raw reason code, the related **fidelity finding** (checklist or
loss), the **canonical object**, the source path/range (**From the source**), the target
JSON Pointer (**In the OpenAPI document**), further evidence references
(file:line/offset), the remediation (**What you can do**), and the provenance line —
which tool versions produced the evidence, under which snapshot hash.

## Safe defaults: title, version, servers

Exactly three gaps can be closed from the preview — **API title**, **API version**, and
**server URLs**. Each fills its OpenAPI location (`/info/title`, `/info/version`,
`/servers`) **only where the source left it empty** — a default never overwrites a
source-declared value, and no other default exists.

Applying recomputes the fidelity report and the graph **together** and re-asks for
acknowledgement, so what you accept is always the recomputed state. Defaults are
normalized into the snapshot hash (a blank default is the same snapshot as no default),
and the same values can be supplied in the CLI, so the manifest is reproducible.

## Severity and the acknowledgement

| Fidelity tier | Banner | Acknowledgement |
|---|---|---|
| `high` | High fidelity — a near-lossless conversion | None — **Convert & create Project** (or **Re-convert**) is enabled. |
| `medium` | Partial fidelity — some constructs had to be inferred | None — **Convert & create Project** (or **Re-convert**) is enabled. |
| `low` | Low fidelity — this conversion will be substantially incomplete | **Required** — the button stays disabled until you tick *"I understand the converted spec will be incomplete and want to convert anyway."* |

Recomputing (changed defaults, changed source) always resets the acknowledgement.
**Cancel produces no persisted conversion state** — no project, no history entry.

## Per-format conversion packs

Each source format converts through its own **conversion pack**, which refines the
generic projection for that format and says what to expect from it. The dry-run response
(API and CLI) names the pack that ran: `conversionPack` gives its key, the changes it made
(`refinements`), the losses the format is known to have (`documented_losses`), and its
expected tier. There is no separate "migrate to OpenAPI" path for RAML, API Blueprint or
WADL: converting a library item *is* the migration, through the pack below.

| Source format | What the pack does | Expected tier | Authoritative converter (when installed) |
|---|---|---|---|
| **OData** | Entity sets, singletons, actions and functions convert to their own paths. | `high` | Microsoft.OpenApi.OData — OASIS OData → OpenAPI mapping (`odata-openapi`) |
| **Smithy** | Honors each operation's `@http` trait (`method`, `uri`); `@endpoint` and `@hostLabel` are reported as losses. | `high` or `medium` | Smithy `smithy-openapi` plugin (`smithy-openapi`) |
| **gRPC / Protobuf** | Honors `option (google.api.http)` — the method, path and `body` of each rule's primary binding; `additional_bindings` are reported. | `medium` — capped at **`low`** when no method is annotated | grpc-gateway `protoc-gen-openapiv2` (`protoc-gen-openapiv2`) |
| **GraphQL** | Queries become `GET`, mutations `POST` (SOFA-style); subscriptions have no OpenAPI form. | `medium` | SOFA (`sofa-openapi`) |
| **AsyncAPI**, **CloudEvents** | Schemas-only: the message schemas convert faithfully; channel operations are illustrative `POST` paths. | always **`low`** | — |
| **WSDL / SOAP** | Each operation becomes a JSON `POST`; the SOAP envelope, headers and faults are not modelled. | `medium` | — |
| **Avro** (and Avro IDL) | Record schemas become `components.schemas`. | `high` | — |
| **RAML** | Resources and methods convert directly; resource types and traits are applied. | `high` | — |
| **API Blueprint** | Resources and actions convert directly; example transactions are not carried. | `high` | — |
| **WADL** | Resources and methods convert directly; each method `id` becomes its `operationId` (see [Import WADL descriptions](./wadl-import.md#migrate-to-openapi)). | `high` or `medium` | — |

What every pack does:

- **Schema names are made valid.** OpenAPI only allows letters, digits, `.`, `_` and `-` in
  a schema name, so an XML-qualified name such as `http://example.com/orders.Order`
  (WSDL, WADL) becomes `orders.Order`, and every reference follows. The preview lists each
  rename.
- **A capped tier says why.** When a pack holds a conversion to `low` — an unannotated
  gRPC service, any AsyncAPI or CloudEvents document — the fidelity report carries a loss
  explaining it (`grpc-no-http-annotations`, `event-schemas-only`), so the required
  acknowledgement is never a surprise.
- **Authoritative converters are optional.** None ships with apiome today, so every pack
  converts natively and `external_converter.fallback_reason` says the converter is not
  installed. An operator who installs one registers it under the tool key above (it reads
  the source on stdin and prints the OpenAPI document as JSON); the pack then uses its
  document, keeps apiome's own fidelity report, and falls back natively if it fails.

To get a REST surface from a gRPC service, annotate its methods before importing:

```proto
import "google/api/annotations.proto";

service OrderService {
  rpc GetOrder(GetOrderRequest) returns (Order) {
    option (google.api.http) = { get: "/v1/orders/{id}" };
  }
}
```

apiome supplies `google/api/annotations.proto` and `google/api/http.proto` itself when an
import references them, so a single `.proto` file is enough.

## Historical evidence vs a fresh preview

The item's **Conversions** tab lists every conversion, newest first, each with the exact
evidence it was approved with:

- Selecting an entry replays its graph **from the stored snapshot — it is never
  rebuilt**, so what you see is what was approved: *"Historic evidence captured
  \<date\> · snapshot \<hash\>. This is the evidence this conversion was approved
  with."*
- If the item's captured source has changed since, the entry is badged **Source changed
  since** and the panel says so: *"The source has changed since this conversion was
  approved. Open the Convert preview to compute fresh evidence."* Historical evidence is
  never silently passed off as current.
- A conversion that predates stored snapshots (or whose snapshot is missing or no
  longer readable) degrades safely: the recorded fidelity grade and tool versions
  remain authoritative, and the panel states that the graph cannot be replayed.
- The converted project's **Versions** page shows the same history from the project's
  side, linking each project revision back to the conversion that created it.

Snapshots are content-addressed and write-once; a snapshot referenced by any conversion
is never purged.

## With the CLI

```bash
# 1. Preview only — no project is created; the full manifest JSON goes to a file (or - for stdout):
apiome convert my-x12-item --to openapi --dry-run --projection-out manifest.json

# 2. Close the cheap gaps the graph showed, exactly like the UI's safe defaults:
apiome convert my-x12-item --to openapi \
  --title "Claims API" --api-version 1.0.0 --server https://api.example.com \
  --projection-out manifest.json

# 3. Convert. A low-fidelity conversion exits non-zero unless you --force:
apiome convert my-x12-item --to openapi --out openapi.yaml --force
```

The manifest JSON contains the same nodes, edges, statuses, reasons, and
`manifest_hash` the UI renders — same source revision and defaults, same bytes.

The CLI's summary also names the [conversion pack](#per-format-conversion-packs) that ran, with
its refinements and documented losses, for example
`Conversion pack: RAML (native projection).`

## With the REST API

| Purpose | Route |
|---|---|
| Convert, or dry-run preview | `POST /v1/catalog/{tenant}/{item_id}/convert?dryRun=true` |
| A conversion's answer, when the convert call answered `202` | `GET /v1/jobs/{job_id}/result` |
| Projection manifest, cursor-paginated (read-only despite POST) | `POST /v1/catalog/{tenant}/{item_id}/projection` |
| Conversion history | `GET /v1/catalog/{tenant}/{item_id}/conversions` |
| Historical evidence page | `GET /v1/catalog/{tenant}/{item_id}/conversions/{provenance_id}/evidence` |
| Project-side history | `GET /v1/projects/{tenant}/{project_id}/conversions` |

All routes require `imports:view` for the evidence surfaces; item lookups are
tenant-scoped.

The conversion itself runs in a worker. The convert call waits briefly (`Prefer: wait=N`, up to
10 s) and answers `200` with the preview or the created Project, as before. A conversion that takes
longer answers `202` with its `job_id` and `result_path`: poll `GET /v1/jobs/{job_id}` until it is
`done`, then read the answer — the same body, or the same refusal — from
`GET /v1/jobs/{job_id}/result`. The app and `apiome convert` do this for you. See
[Background jobs](../admin/background-jobs.mdx#how-a-conversion-or-a-round-trip-runs).

## Verify

- **UI:** run a dry-run preview on a multi-transaction X12 item and confirm the graph's
  legend counts equal the table's rows, and that the extra transaction sets appear as
  evidence rather than silently vanishing.
- **CLI:** `apiome convert … --dry-run --projection-out -` twice; the `manifest_hash`
  is identical both times.
- **History:** convert, then open **Conversions** and confirm the replayed graph carries
  the snapshot hash you approved.

## Related

- [Read a library item's format details](./library-item-format-details.md) — the payload analysis feeding the graph's `analysis` lane
- [Understand export fidelity](../ship/export-fidelity.md) — the export-side projection map (shared status vocabulary)
- [Import a specification](./import-a-spec.md) — getting the source into the API Library
- [`apiome convert`](../reference/cli/convert.md) — full `convert` flag reference
- [OpenAPI Specification](https://spec.openapis.org/oas/latest.html) — the conversion target
