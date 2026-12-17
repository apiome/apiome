![Apiome Logo](docs/apiome.png)

# Apiome

Apiome works on API descriptions: it designs, imports, converts, lints, versions, publishes, mocks and
contract-tests them.  It provides a visual editor for creating and editing Schema Objects and Properties
on OpenAPI 3.2.0 documents, and keeps every other description format in its own shape rather than
forcing it into OpenAPI's.

**8<!--format-count:stable--> stable formats, tested in CI, and 84<!--format-count:beta--> more in
beta** — 92<!--format-count:total--> formats in all, converted any-to-any, spanning all
6<!--format-count:paradigms--> canonical paradigms — REST, RPC, event-driven, graph, data schema and
agent:

- Imports 89<!--format-count:importable--> formats.
- Exports 60<!--format-count:exportable--> formats.
- Round-trips 57<!--format-count:round_trip--> of them — import *and* export.
- Introspects a live endpoint, rather than reading a file, for
  11<!--format-count:live_discovery--> of them.

A **stable** format is round-trip tested in CI: import, export, re-import, compare. A **beta**
format works, but makes no fidelity promise yet; feedback is welcome. See
**[Format maturity](apiome-docs/docs/bring-in/format-maturity.md)**.

Those numbers are measured from the adapter registries rather than maintained by hand, and so is the
full list:

- **[Supported formats](apiome-docs/docs/bring-in/supported-formats.md)** — every format, its registry key,
  direction, version coverage, file extensions and boundaries, generated and drift-checked in CI.
- `GET /v1/formats/matrix` — the same answer, machine-readable.
- `apiome formats` — the same answer, at a terminal.

## Documentation

The documentation site is **<https://docs.apiome.dev/>** — built with Docusaurus from
[`apiome-docs/`](apiome-docs/README.md) and deployed from `main`. Run it locally with `yarn docs:dev`.
The guides that used to live in `docs/guide/` are on the site now; [`docs/guide/README.md`](docs/guide/README.md)
maps each old file to its new page.

## Goals

The Apiome application is a work in progress.

The goals of the project are:

- Design APIs with a visual editor for OpenAPI 3.2.0 descriptions, their classes and properties
- Import API descriptions from, and convert them between, many formats
- Lint descriptions against style guides, and version them
- Publish descriptions, and mock and contract-test the APIs they describe
- Provide user and group tenancy for API descriptions and sharing

## Scope

Apiome works on API descriptions. It does not store, move, transform or catalog the data those APIs carry.

**Contract Agreements are not part of this release (1.0).** They are switched off and left out of the docs until they are finished; see [the scope boundary](docs/SCOPE_BOUNDARY.md#contract-agreements-scp-8-8043).

## The Story

This is the 5th iteration of the project, effectively started in 2001 with Webplasm (see Webplasm
database, now defunct.)  Official work on this project started in 2021.

## LLMs Used

LLMs are used in conjunction with development.  They do not replace development, they simply augment the
engineering tasks.

This is a list of the LLMs used, and their purposes.

| Model       | Purpose                                          |
|-------------|--------------------------------------------------|
| qwen3.6     | Pull request code reviews                        |
| opus4.8     | UI/UX component improvements, issue completeness |
| Cursor Auto | Most trivial development tasks                   |
| gpt-5.6-sol | Planning, Roadmaps, Ticket Implementation        |
| fable5      | UI/UX improvements, gap analysis                 |

## Development Tools Used

Engineering tools all vary, but the primary ones used are:

- Cursor
- Copilot CLI
- Claude CLI

## Skills

See the .github/skills directory.

## Contributing

Fork the project, and off you go.  Please feel free to contribute to the project in the form of pull requests,
bug reports, fixes, and so on.  We encourage users to contribute!

Adding an example to the import corpus (`apiome-ui/examples/`)?  Read the
[corpus contributor guide](docs/CORPUS_CONTRIBUTOR_GUIDE.md) first — it covers the manifest fields,
the licensing rules for documents derived from third-party specs, the anonymization rule for
captured payloads, and the review checklist.

Every change updates the documentation site in the same pull request — see
[`apiome-docs/README.md`](apiome-docs/README.md) for how to run it, write a page and pass
`yarn docs:check`.

## Donations

Donations to help with the Anthropic Claude, Cursor, and GitHub Copilot token budget are always appreciated.

## License

Apache 2.0 Licensed!

