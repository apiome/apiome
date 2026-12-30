# Order of Execution: Apiome 1.2, prepared

The tickets of release **1.2**, *Trust it* ([NEXT_ROADMAPS.md](NEXT_ROADMAPS.md#what-is-in-12)), in the order they are built: the stable formats, import, export, then contract testing and pacts. Prepared on 2026-12-27 as the first work of 1.1, and moved here unchanged on 2026-12-30, when 1.1 became the dashboards alone.

**This file is not read yet.** `ouro list` and `ouro run` read [`OOE.md`](OOE.md). This file becomes `OOE.md` when 1.1 is tagged and its OOE has moved to `docs/finished/`. Until then, build nothing from here. Plan it again on that day with what 1.0 and 1.1 taught, the dashboard's record of real import and export failures first; the order below is the starting point.

**#** is the place in the order, **Ticket** the GitHub issue (⬜ open, ✅ closed), **Size** its estimated size (XS under half a day, S about a day, M two to three days, L about a week: split an L before building it), and **Code · area** the ticket's own code (`OPS1.4` is OPS-1.4) and the package it changes. **Parallel** `Y`: it can be built beside the other `Y` tickets of its epic; `N`: it can't. The tickets it comes after are named in *What and why*.

41 tickets: 11 for the eight stable formats, 8 for import, 8 for export, and 14 for contract testing and pacts. One part of 1.2 has no ticket yet and is listed [at the end](#not-in-the-order-yet).

**What a finished release is here** (owner, 2026-12-27, said of the release this work was then in): *"A finished 1.1 is a tested 1.0 with import and export features approaching perfection. Contract testing and pacts should be frozen, and should be offered as fully functional features."* Import and export are measured on the eight stable formats; beta formats stay beta; a stable format is hardened, and improved where that is needed. On 2026-12-30 the owner moved this work to 1.2 so that the dashboards could ship first. Nothing in it changed.

## Epic FMT: The eight stable formats keep their promise

Done when no stable format has an entry in `KNOWN_ROUNDTRIP_GAPS` (27 on 2026-12-27: OpenAPI 3, AsyncAPI 1, GraphQL 1, Protobuf editions 7, JSON Schema 3, Avro 5, Avro IDL 6, Postman 1; Arazzo has none), and each one's pass rate on real specifications is measured every week and shown. Epic [#8306](https://github.com/apiome/apiome/issues/8306). Beta formats stay beta: nothing here is for them.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 1 | ⬜ [#8307](https://github.com/apiome/apiome/issues/8307) | S | SFH1.1 · rest | Y | OpenAPI: close the three known round-trip gaps, so the format has no entry left in `KNOWN_ROUNDTRIP_GAPS`. |
| 2 | ⬜ [#8308](https://github.com/apiome/apiome/issues/8308) | S | SFH1.2 · rest | Y | AsyncAPI: close the one known round-trip gap, so the format has no entry left in `KNOWN_ROUNDTRIP_GAPS`. |
| 3 | ⬜ [#8311](https://github.com/apiome/apiome/issues/8311) | S | SFH1.5 · rest | Y | JSON Schema: close the three known round-trip gaps, so the format has no entry left in `KNOWN_ROUNDTRIP_GAPS`. |
| 4 | ⬜ [#8314](https://github.com/apiome/apiome/issues/8314) | S | SFH1.8 · rest | Y | Postman: close the one known round-trip gap, so the format has no entry left in `KNOWN_ROUNDTRIP_GAPS`. |
| 5 | ⬜ [#8309](https://github.com/apiome/apiome/issues/8309) | M | SFH1.3 · rest | Y | GraphQL: close the one known round-trip gap, so the format has no entry left in `KNOWN_ROUNDTRIP_GAPS`. |
| 6 | ⬜ [#8310](https://github.com/apiome/apiome/issues/8310) | M | SFH1.4 · rest | Y | Protobuf editions: close the seven known round-trip gaps, so the format has no entry left in `KNOWN_ROUNDTRIP_GAPS`. |
| 7 | ⬜ [#8312](https://github.com/apiome/apiome/issues/8312) | M | SFH1.6 · rest | Y | Avro: close the five known round-trip gaps, so the format has no entry left in `KNOWN_ROUNDTRIP_GAPS`. |
| 8 | ⬜ [#8313](https://github.com/apiome/apiome/issues/8313) | M | SFH1.7 · rest | Y | Avro IDL: close the six known round-trip gaps, so the format has no entry left in `KNOWN_ROUNDTRIP_GAPS`. |
| 9 | ⬜ [#8137](https://github.com/apiome/apiome/issues/8137) | M | rest | Y | Weekly load test with real specifications, several users and a small database. After #8088, #8105. |
| 10 | ⬜ [#8315](https://github.com/apiome/apiome/issues/8315) | M | SFH1.9 · rest · ci | Y | A weekly run imports, exports and round-trips a pinned set of public real-world specifications, and reports the pass rate per stable format. After #8137. |
| 11 | ⬜ [#8316](https://github.com/apiome/apiome/issues/8316) | S | SFH1.10 · rest · docs | N | Format maturity and the formats matrix show, per stable format, its known gaps and its pass rate on real specifications. After #8315. |

> **Checkpoint:** `test_stable_format_roundtrip.py` passes with an empty list of known gaps, and Format maturity shows a number beside every stable format.

## Epic IMP: Import does what it says

Done when the import faults of the 1.0 reviews are closed, and the import wizard converts the stable formats through the server's adapters, so a file imports the same way through the wizard, the CLI and REST.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 12 | ⬜ [#7837](https://github.com/apiome/apiome/issues/7837) | M | RCU.33 · ui | Y | Import pipeline: job state is never evicted, an import can finish with no paths, and each import pins a pooled connection. |
| 13 | ⬜ [#7690](https://github.com/apiome/apiome/issues/7690) | S | RCC.25 · cli | Y | Bulk import reports success for incomplete batches. |
| 14 | ⬜ [#7840](https://github.com/apiome/apiome/issues/7840) | S | RCU.36 · ui | Y | An import that makes a new version picks a label a deleted version still holds, and fails with "already exists". |
| 15 | ⬜ [#7689](https://github.com/apiome/apiome/issues/7689) | M | RCC.24 · cli | Y | `import json-schema` and single-file `import arazzo` are stubs that hide working server adapters: two stable formats the CLI cannot import. |
| 16 | ⬜ [#7691](https://github.com/apiome/apiome/issues/7691) | M | RCC.26 · cli | Y | Waiting on an import or export job: one transient error ends the command, the job id is never printed, and nothing is cancelled on Ctrl-C. |
| 17 | ⬜ [#7677](https://github.com/apiome/apiome/issues/7677) | S | RCC.12 · cli | Y | A bulk import or a suite manifest from someone else can name local files outside its folder, which are then read and uploaded. |
| 18 | ⬜ [#8317](https://github.com/apiome/apiome/issues/8317) | M | SFH1.11 · ui · rest | N | The import wizard converts Swagger 2 and JSON Schema through the server's adapters, as Postman already is, and the browser converters for them are deleted. Compare the two first. |
| 19 | ⬜ [#8318](https://github.com/apiome/apiome/issues/8318) | M | SFH1.12 · ui · rest | N | The same for Protobuf, GraphQL and Avro. Thrift and RAML are beta and wait. After #8317. |

> **Checkpoint:** One Swagger 2, JSON Schema, Protobuf, GraphQL and Avro file each import to the same result three ways.

## Epic EXP: Export does what it says

Done when the export faults of the 1.0 reviews are closed: what is delivered or downloaded is the file that was generated, once.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 20 | ⬜ [#7546](https://github.com/apiome/apiome/issues/7546) | M | RCH.23 · rest | Y | Releasing a halted auto-export twice delivers twice, and a late worker can overwrite a finished run. |
| 21 | ⬜ [#7851](https://github.com/apiome/apiome/issues/7851) | S | RCU.47 · ui | Y | Studio *Download .zip* rebuilds the archive from decoded text instead of serving the generated file, so a binary entry is damaged. |
| 22 | ⬜ [#7850](https://github.com/apiome/apiome/issues/7850) | M | RCU.46 · ui | Y | The export tracker never stops polling, and overlapping polls can show a finished job as running. Use the one job resource of #7905 (owner, 2026-12-06). |
| 23 | ⬜ [#7706](https://github.com/apiome/apiome/issues/7706) | M | RCC.41 · cli | Y | Exported files are written in place and overwritten without a word: an interrupted export leaves a truncated file under the real name. |
| 24 | ⬜ [#7649](https://github.com/apiome/apiome/issues/7649) | S | RCM.18 · mcp | Y | `spec.get_openapi` leaves out project metadata, so the document an agent reads differs from the REST export. |
| 25 | ⬜ [#7653](https://github.com/apiome/apiome/issues/7653) | S | RCM.22 · mcp | Y | `version.export` waits as long as common client timeouts, so the job id is lost. |
| 26 | ⬜ [#7605](https://github.com/apiome/apiome/issues/7605) | S | RCB.26 · browse · rest | Y | Export downloads in Browse never get the server's file name, and *try again in N seconds* never shows: REST's CORS does not expose the two headers. |
| 27 | ⬜ [#7714](https://github.com/apiome/apiome/issues/7714) | S | RCC.49 · cli · docs | Y | The generated CLI reference has no section for `export <format>` and `import <format>`. |

> **Checkpoint:** An export interrupted half way leaves no file, and a finished one is byte for byte what the server made.

## Epic CTP: Contract testing and pacts, frozen and working

**Frozen** (owner, 2026-12-27): nothing new is added to contract testing or to pacts. Done when their open faults are closed, and each is proved end to end on a clean install with a guide that matches. The PactFlow parity roadmap stops where it is.

| # | Ticket | Size | Code · area | Parallel | What and why |
| --- | --- | --- | --- | --- | --- |
| 28 | ⬜ [#7698](https://github.com/apiome/apiome/issues/7698) | M | RCC.33 · cli | Y | Gate exit codes: some gates pass when nothing was checked. |
| 29 | ⬜ [#7720](https://github.com/apiome/apiome/issues/7720) | M | RCC.55 · cli | Y | `compat`, `diff` and the pre-flight gates: `--format json` prints text, a typo exits like a failed gate, and `--fail-on` passes with no lint verdict. |
| 30 | ⬜ [#7744](https://github.com/apiome/apiome/issues/7744) | S | RMK.20 · mock | Y | `apiome-mock attest` records *verified* for an empty or unrelated conformance report. |
| 31 | ⬜ [#8319](https://github.com/apiome/apiome/issues/8319) | M | SFH1.13 · rest · cli · docs | N | Contract testing is frozen: one end-to-end run on a clean install proves every documented step, and the guide says what the run did. After the contract faults above. |
| 32 | ⬜ [#7550](https://github.com/apiome/apiome/issues/7550) | S | RCH.27 · rest | Y | Nightly Pacts clean-up: one failing workspace blocks every workspace sorted after it. |
| 33 | ⬜ [#7534](https://github.com/apiome/apiome/issues/7534) | S | RCH.11 · rest | Y | The Pact Broker base URL is built from the raw `Host` header and flows into webhook payloads and commit-status links. |
| 34 | ⬜ [#7694](https://github.com/apiome/apiome/issues/7694) | S | RCC.29 · cli | Y | `apiome pact` ignores the root `--timeout`, and `--tenant` is silently overridden by `PACT_BROKER_BASE_URL`. |
| 35 | ⬜ [#7695](https://github.com/apiome/apiome/issues/7695) | M | RCC.30 · cli | Y | `pact publish` across several consumers is not atomic, and reports nothing about the part that succeeded. |
| 36 | ⬜ [#7696](https://github.com/apiome/apiome/issues/7696) | M | RCC.31 · cli | Y | `pact migrate --follow` never copies changes to records it already imported, and one transient error ends the follower. |
| 37 | ⬜ [#7697](https://github.com/apiome/apiome/issues/7697) | M | RCC.32 · cli | Y | Gaps against the pact-broker client that change what a CI pipeline does. |
| 38 | ⬜ [#7702](https://github.com/apiome/apiome/issues/7702) | S | RCC.37 · cli | Y | `mock run` and `pact record` kill the child 0.25 s after Ctrl-C, do not forward SIGTERM, and lose exit codes. |
| 39 | ⬜ [#7743](https://github.com/apiome/apiome/issues/7743) | S | RMK.19 · mock | Y | A capture link for a consumer whose name has a character outside Latin-1 returns 500 on every call. |
| 40 | ⬜ [#7745](https://github.com/apiome/apiome/issues/7745) | M | RMK.21 · mock | Y | A cancelled load fails every request waiting on it, and a change during a compile leaves a stale pact stub. |
| 41 | ⬜ [#8320](https://github.com/apiome/apiome/issues/8320) | M | SFH1.14 · rest · cli · docs | N | Pacts are frozen: one end-to-end run on a clean install publishes, verifies, asks `can-i-deploy`, records a deployment and fires a webhook, and the guide says what the run did. After the pact faults above. |

> **Checkpoint:** A person follows the contract-testing guide and the Pact Broker guide on a clean install, and every step does what the page says.

## Not in the order yet

These are part of 1.2 and have no tickets, so they can't be built from this file. Create them before this file becomes `OOE.md`.

- **The release gate for 1.2:** every release ends with one, as 1.0 does ([#8039](https://github.com/apiome/apiome/issues/8039)). No ticket. It goes last.
