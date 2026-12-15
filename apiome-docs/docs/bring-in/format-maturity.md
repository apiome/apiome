---
title: "Format maturity"
description: "What stable and beta formats mean, and how a format becomes stable."
sidebar_position: 3.1
tags: [formats, import, export, reference]
---

Every format Apiome reads or writes has a **maturity**: **stable** or **beta**. Maturity tells you
how far you can trust an import, export or conversion in that format without checking it.

Apiome has 8<!--format-count:stable--> stable formats and 84<!--format-count:beta--> beta ones.
[Supported formats](./supported-formats.md) lists them, grouped by maturity.

## Stable

A stable format is **round-trip tested in CI**. Every example in its import corpus is imported,
exported back to the same format, imported again, and the two imports are compared. A change that
breaks that round trip fails the build, so it cannot ship.

The stable formats are:

<!-- format-maturity:stable-list:start — generated, do not edit. Regenerate with: cd apiome-rest && uv run python scripts/generate_format_maturity_docs.py -->
- **Arazzo** (`arazzo`)
- **AsyncAPI** (`asyncapi`)
- **Avro** (`avro`)
- **GraphQL** (`graphql`)
- **gRPC / Protobuf** (`grpc`)
- **JSON Schema** (`json-schema`)
- **OpenAPI / Swagger** (`openapi`)
- **Postman** (`postman`)
<!-- format-maturity:stable-list:end -->

A corpus example that does not round-trip yet is listed as a known gap in the test, with the
reason. The build fails if a listed gap starts to pass, so the list can only get shorter.

## Beta

A beta format **works**: it is shipped, and you can import it (and export it, where it has an
exporter). But its round trip is not tested in CI, so Apiome makes **no fidelity promise**: a conversion may
leave out detail.

- Check an import or export of a beta format before you rely on it.
- In the app, a beta format carries a **Beta** badge wherever you pick or see it, and the result of
  a beta import, export or conversion adds a one-line notice.
- Each beta format's import page starts with a **Beta format** note.
- **Feedback is welcome.** If a beta format loses or changes something, tell us through
  [Contact support](../workspace/help.mdx), with a file that shows the problem. That is how a
  format's gaps are found.

## Maturity is not Runtime

The **Runtime** column on [Supported formats](./supported-formats.md) is a different fact.
`Ready` there means this deployment has the toolchain the format needs. It does not mean the
format is tested. A stable format can be unavailable on a deployment without its toolchain, and a
beta format can be ready to run.

## How a format becomes stable

A format becomes stable when its round-trip test is added. In `apiome-rest`:

1. Add the format to `STABLE_ROUNDTRIP_TARGETS` in `tests/test_stable_format_roundtrip.py`, with
   the emit target its round trip writes through.
2. Set `maturity = FormatMaturity.STABLE` on the format's import adapter.
3. Run the gate: `uv run pytest tests/test_stable_format_roundtrip.py`. Every corpus example must
   round-trip, or be listed in `KNOWN_ROUNDTRIP_GAPS` with its reason. At least one example must
   pass.
4. Regenerate the documentation: `uv run python scripts/generate_format_counts.py`,
   `uv run python scripts/generate_supported_formats_doc.py` and
   `uv run python scripts/generate_format_maturity_docs.py`. The counts, the
   **Supported formats** page, the list above and the format's **Beta format** note follow.

The two steps must agree. CI fails when a stable adapter has no round-trip test, and when the test
names a format whose adapter is not stable.

## Where maturity is shown

- **REST:** a `maturity` field on each row of `GET /v1/formats/matrix` and each source of
  `GET /v1/import/sources`; `stable` and `beta` counts in the matrix's `counts`.
- **Counts file:** `stable` and `beta` in `docs/format-counts.json`.
- **App:** the **Beta** badge, the result notice and the **Stable formats only** filter. See
  [Import wizard](./import-wizard.mdx#beta-formats) and
  [Export dialog](../ship/export-dialog.mdx#beta-targets).
- **CLI:** `apiome formats` has a **Maturity** column and `--stable` to list only stable formats.
  An import, an export or a conversion that touches a beta format prints `Format maturity: beta`
  and a `Warning:` line.
- **Job results:** import job status, export job results and conversion results carry `maturity`
  (`stable` or `beta`) and `warnings`; a beta format adds one warning. `GET /v1/formats/matrix`
  accepts `maturity=stable` or `maturity=beta`.
- **MCP:** `export.targets` lists each target's `maturity`, and `version.export` returns `maturity`
  and `warnings`. Both tool descriptions say what beta means.
- **Documentation:** the **Maturity** column on [Supported formats](./supported-formats.md) and
  the **Beta format** note on each beta format's import page.

## Related

- [Supported formats](./supported-formats.md): every format, grouped by maturity.
- [Import a specification](./import-a-spec.md)
- [Export fidelity](../ship/export-fidelity.md): what survives a conversion between formats.
