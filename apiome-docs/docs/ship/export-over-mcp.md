---
title: Export over MCP
description: Let an AI agent export a version to any format, with its fidelity report.
sidebar_position: 5.15
---

An agent connected to Apiome's [MCP server](../getting-started/connect-an-mcp-host.mdx) can export an
artifact version to **any** format Apiome exports to — the same pipeline as the
[Export dialog](./export-dialog.mdx) and [`apiome export`](./export-from-the-cli.md). Two tools cover
every format, so a new export format is available to agents as soon as Apiome supports it:

| Tool | What it does |
| --- | --- |
| `export.targets` | Lists every export target for an artifact version, each with its fidelity tier and preserved share for this source, its options and their defaults. |
| `version.export` | Exports the version to one target and returns the files and the fidelity report. |

Both need an MCP API key. They export within the key's own workspace, and only artifacts the key's
scope includes. See [Who may export, and which versions](#who-may-export-and-which-versions).

## Who may export, and which versions

The export tools follow the same rules as every other MCP tool:

| Rule | What it means |
| --- | --- |
| **The key's role** | The key acts as the person who created it. That person needs the **View** permission on **Versions** (`versions:view`) in the workspace. Without it, both tools are refused. A key whose creator was removed from the workspace is refused too: create a new key. |
| **Published versions only** | Only a **published**, **enabled** version can be exported. A draft, an unpublished or a disabled version answers *Unknown or non-public spec.*, the same answer the `spec.*` tools give. Without `version`, the tools use the **latest published** version, even when a newer draft exists. To export a draft, use the [Export dialog](./export-dialog.mdx) or [`apiome export`](./export-from-the-cli.md). |
| **Private reads are audited** | Exporting a private version writes an entry to the MCP access audit, as reading it with a `spec.*` tool does. |
| **Scope, in every state** | `job_id` returns a job only when the key's scope includes the job's artifact, whatever the job's state (queued, running, failed or completed). A job that was not started for one published version (for example a draft exported from the app) cannot be collected over MCP. |

Both tools are read-only: they change nothing in the workspace. `version.export` starts an export job,
which uses one of the workspace's export slots while it runs, and the run is listed in the
[export history](./export-studio.mdx#export-history). The files go back to the agent: an export over MCP
cannot be sent to a delivery profile. See
[Why MCP only reads](../reference/mcp-quickstart.md#why-mcp-only-reads).

## When to use it

| You want to… | Use |
| --- | --- |
| Let an agent convert an API to another format inside a conversation or a coding task | `version.export` |
| Let an agent choose the best format for a source before exporting | `export.targets`, then `version.export` |
| Export by hand, or many formats, items or versions at once | The [Export dialog](./export-dialog.mdx), [`apiome export`](./export-from-the-cli.md) or [several at once](./export-several-at-once.mdx) |

## How the pieces fit

- **One pipeline.** The tools run the same export job as the app and the CLI. The MCP server checks the
  key and its scope, then asks apiome-rest to run the export over its internal routes
  (`POST /v1/internal/mcp/export/targets` and `…/run`, guarded by the internal service token). It sends
  the key's id, so apiome-rest applies the key creator's role and resolves only published versions.
- **The same warnings.** The fidelity report and its `advisory` are the ones a person sees. An export
  that loses anything waits for `allow_lossy: true`, as the CLI waits for `--force`.
- **No drift.** A parity check keeps the targets, options, report and advisory identical across the
  app, Browse, the CLI and MCP.

## Pick a target

Call `export.targets` with the artifact's id, and a `version` (a published revision id or label) unless
you want the latest published version:

```json
{ "artifact": "0b7c2a4e-5d1f-4e8a-9c3b-2f6d8e1a7b90", "version": "1.4.0" }
```

Each entry in `targets` has the target's `descriptor` (its `key`, format and label), its `fidelity`
(`tier`: lossless, lossy or types-only, and how much it preserves) and its `options_schema` with
`default_options`. Pass a `descriptor.key` to `version.export`.

## Export

Call `version.export` with the artifact, the target key and, optionally, `version`, `options`,
`allow_lossy` and `confirm`:

```json
{ "artifact": "0b7c2a4e-5d1f-4e8a-9c3b-2f6d8e1a7b90", "target": "graphql", "options": {} }
```

The answer carries:

| Field | What it holds |
| --- | --- |
| `state` | `completed`, `failed`, `blocked` when a lossy export was not allowed (below), or `running` / `queued` when the export outlived the wait. |
| `advisory` | The fidelity advisory, word for word what the Export dialog, the browse page and `apiome export` show. |
| `fidelity` | The structured fidelity report: `summary` (tier and preserved share), `report` (every construct the conversion drops, approximates or invents, with its severity) and `advisory` (the warning a person would see). |
| `guard` | The transcoding guard: how severe the conversion is, and whether it needs `confirm`. |
| `files` | Each emitted file's `path`, `mediaType` and `sizeBytes` — and its `content` when `contentInline` is true. |
| `downloadPath` | The REST download of the whole export, for output too large to return inline (over 256 KiB). |
| `error` | Why a `failed` export failed, with a stable `code`. |

## Lossy exports need allow_lossy

When the target cannot carry everything the source has (its tier is lossy or types-only), `version.export`
emits nothing unless you pass `"allow_lossy": true` — like `--force` on `apiome export`. Without it the
answer is `"state": "blocked"`, with no `jobId` and no `files`, carrying:

- `advisory`: what the export would lose, in the same words a person sees;
- `fidelity.report`: every construct it drops, approximates or invents, with its severity;
- `error.code`: `mcp-export-lossy-not-allowed`.

Read the advisory and the report, then call again with `"allow_lossy": true` to export anyway. A lossless
target exports without it.

```json
{ "artifact": "0b7c2a4e-5d1f-4e8a-9c3b-2f6d8e1a7b90", "target": "asyncapi", "allow_lossy": true }
```

A severe conversion (most of the source lost) also fails unless you pass `"confirm": true` — the same
acknowledgement the Export dialog asks a person for. Options are checked against the target's
`options_schema`; an unknown target or an invalid option is refused with the reason.

## Same answer as the other surfaces

For the same version, `export.targets` lists the same targets, options and defaults as the **Export**
dialog, Browse and `apiome export`. `version.export` returns the same fidelity report, and its
`advisory` is the same text, word for word. A parity check fails the build if any of them drift.
See [Every surface says the same thing](./export-fidelity.md#every-surface-says-the-same-thing).

## Long exports

`version.export` waits up to 60 seconds for the export. If it is still running, the answer is
`"state": "running"` with a `jobId`. Call `version.export` again with only `job_id` to collect it:

```json
{ "job_id": "2ffbeb4f-3187-4f82-8cbe-e8bbf5bc2075" }
```

## Set it up

The MCP server runs exports through apiome-rest. On a self-hosted install, set on the `mcp` service:

| Variable | Value |
| --- | --- |
| `APIOME_MCP_REST_INTERNAL_URL` | apiome-rest as the MCP server reaches it — `http://rest:8000` in the Docker Compose stack (the default there) |
| `APIOME_MCP_REST_INTERNAL_SERVICE_TOKEN` | apiome-rest's `INTERNAL_SERVICE_TOKEN`, byte for byte (the Compose stack passes it through) |
| `APIOME_MCP_EXPORT_WAIT_SECONDS` | How long `version.export` waits before answering `running` (default 60, at most 300) |

Without them, both tools answer that export over MCP is not configured. `APIOME_MCP_EXPORT_INLINE_MAX_BYTES`
on apiome-rest sets the inline limit (default 262144). Every argument and field is in the
[MCP tool reference](/reference/mcp/tools#export-targets).

## Where next

- [Connect an MCP host](../getting-started/connect-an-mcp-host.mdx) — give an agent an MCP API key
- [Understand export fidelity](./export-fidelity.md) — read the report and the advisory
- [How an export runs](./export-jobs.mdx) — the job behind `version.export`
- [MCP tool reference](/reference/mcp/tools#version-export) — every argument and field
