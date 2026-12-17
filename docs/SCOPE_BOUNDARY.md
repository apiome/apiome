# Scope boundary

Apiome covers **APIs only**: the interfaces that programs call or exchange messages through.
A format belongs in Apiome when it describes such an interface: its operations, messages,
events or the schemas of the payloads they carry.

A format is **out of scope** when it describes how data is stored, moved between stores,
transformed or governed. Apiome is not a database for schemas or data, so it does not import,
convert or export those formats.

## What is in scope

- REST and HTTP descriptions (OpenAPI, RAML, WADL, API Blueprint, OData, gateway configurations).
- RPC interface definitions (Protocol Buffers, Thrift, Smithy, TypeSpec, CORBA IDL, ONC RPC).
- Event and messaging descriptions (AsyncAPI, CloudEvents, xRegistry).
- Graph APIs (GraphQL).
- Agent interfaces (MCP, A2A, agent manifests).
- Payload schema languages that APIs use on the wire (JSON Schema, Avro, XSD, ASN.1, CDDL).
- Message standards exchanged between systems (EDI, HL7, FIX, ISO 20022, ISO 8583).

[Supported formats](../apiome-docs/docs/bring-in/supported-formats.md) is the generated list.

## What was removed, and why

Removal follows one pattern, decided on 2026-12-13: remove, not hide.

- The adapters, emitters, tests and corpus examples are deleted.
- An item already in the API Library stays listed, read-only, and its original source can still be
  downloaded. Its detail reports `formatSupported: false`.
- An import or an export of the format fails with the `FORMAT_REMOVED` error (HTTP 422), which
  names the format.
- A saved export preset or auto-export rule that targets a removed format is disabled, with a
  message that names the format. It never starts a job.

`apiome-rest/src/app/removed_formats.py` is the one list of removed formats in the code.

### Data-platform formats (SCP-4, #8016)

| Format | Key | Why it is out of scope |
| --- | --- | --- |
| Kafka Connect | `kafka-connect` | Data integration: it configures connectors that copy data between systems. |
| dbt | `dbt` | Data transformation: it defines models built inside a warehouse. |
| ODCS data contract | `odcs` | Data governance: it states ownership and quality of a dataset. |
| Apache Iceberg | `iceberg` | Table storage: it is the schema of a stored table. |
| Apache Arrow | `arrow` | Analytics and storage: it is an in-memory and on-disk column layout. Arrow Flight is an RPC protocol, but its schemas are still table schemas, so keeping the format for Flight alone was not worth the risk of drifting back into data storage. |
| SQL DDL | `sql-ddl` | Database storage: it defines tables. The SQL DDL export (with its DBML, Prisma, Liquibase and Flyway outputs) and the BigQuery, Spark and Parquet outputs of the Arrow export are removed with it. |

The `data-contract` lint pack scored ODCS contracts and dbt projects only, so it is removed too.

Apache Avro stays: it is the payload schema of event APIs. The Kafka wire format of an AsyncAPI
description stays for the same reason.

### Mainframe record-layout formats (SCP-3, #8015)

| Format | Key | Why it is out of scope |
| --- | --- | --- |
| COBOL copybook | `cobolcopybook` | It lays out a stored record. |
| IMS DBD and PSB | `ims` | It defines a hierarchical database. |
| Natural / ADABAS DDM | `natural-ddm` | It defines a database file view. |
| PL/I structures | `pli` | It lays out a stored record. |
| VSAM cluster definitions (IDCAMS) | `vsam-idcams` | It defines a dataset. |
| CICS BMS maps | `cics-bms` | It defines a terminal screen. |

z/OS Connect stays: its descriptors define HTTP APIs.

## Deciding on a new format

Ask one question: **does a program call it, or exchange messages through it?**

- Yes: it is an API description. It is in scope.
- It is the schema of a payload an API carries: in scope as a schema language.
- It describes a table, a file, a pipeline, a transformation or a policy over stored data: out
  of scope, whatever tooling surrounds it.

## Held back for the MVP

### Contract Agreements (SCP-8, #8043)

Contract Agreements (SLA agreements, data sharing, consent, renewal and the dashboard) are **off
for the 1.0 release**, decided on 2026-12-16. Unlike the removed formats above, the feature is held
back, not deleted: it is switched off behind `FEATURE_AGREEMENTS` (server, #8041) and hidden in the
UI (#8042), and it comes back once it is finished (the Contract Agreements roadmap, CAG).

- The guide pages, their screenshots and their release notes sit in `apiome-docs/unreleased/`
  (see its README), outside the built site.
- The agreement and agreement-template operations are left out of `apiome-rest/openapi.yaml`, so the
  REST reference has none.
- The README and the release notes say agreements are not part of this release.
- The open CAG issues (#6966 and its epics, #7031, #7174, #7801) are labelled `triage:deferred`.

