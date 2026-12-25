![Apiome Logo](docs/apiome.png)

# Apiome

**Apiome is where teams know where all of their latest APIs are, how good they are, and whether they are
getting better or worse.**

Apiome works on API descriptions:

- **Find them.** Import descriptions from where they already live, keep them current when the source
  changes, and search all of them in one place.
- **Know how good they are.** Every API is linted and graded against your style guide, with the findings
  behind the grade.
- **See where they are heading.** Every version is kept, with its score, so you can see what changed and
  whether quality is holding or slipping.

Around that core is a suite for working on them: publish, mock and contract-test an API, convert it to
another format, or edit it in a visual editor for OpenAPI 3.2.0 documents. Every other format keeps its
own shape rather than being forced into OpenAPI's.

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

- Import API descriptions from, and convert them between, many formats, and find them all in one place
- Lint descriptions against style guides, version them, and show their quality over time
- Publish descriptions, and mock and contract-test the APIs they describe
- Provide user and group tenancy for API descriptions and sharing
- Edit OpenAPI 3.2.0 descriptions, their classes and properties, in a visual editor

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

Bug reports and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first: it says what a bug report needs,
and what to do about a security problem.

To try a change in the running app, `scripts/test-stack.sh up` starts the database, the REST API
and the app, migrated and seeded, and prints the URLs, the sign-in and the API key;
`scripts/test-stack.sh down` removes it all. It needs Docker, or a PostgreSQL 16 with pgvector named
by `APIOME_TEST_STACK_PG_URL`. See
[Try a change on a seeded stack](apiome-docs/docs/admin/test-a-change.mdx).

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

Apiome is licensed under the [Apache License 2.0](LICENSE): you may use, change and share it, commercially
too, with a patent grant from its contributors, and it comes as is, without warranty. Apache 2.0 means
free to use, not free support: whoever hosts Apiome themselves supports it themselves.

