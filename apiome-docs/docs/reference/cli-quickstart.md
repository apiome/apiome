---
title: "CLI quick-start"
description: "Import, inspect, lint and export specs from the terminal with apiome."
sidebar_position: 4
tags: [cli]
---

`apiome` is the command-line client for the Apiome REST API: import documents, inspect
tenant resources, lint, and export specs from the terminal. It follows [clig.dev](https://clig.dev/)
conventions — structured `--help`, sensible exit codes, tables on stdout, diagnostics on stderr.

Full details live in the [CLI reference](./cli/index.mdx); this page is the
30-second start.

---

## Install & run

On Linux or macOS, install the `apiome` command with one line — see [Install the CLI](./install-the-cli.md)
for the options, upgrading and uninstalling:

```bash
curl -fsSL https://get.apiome.dev -o get-apiome.sh
sh ./get-apiome.sh
apiome --version
```

### From a clone of the repository

To work on the CLI itself, run it from source. **Requirements:** Python ≥ 3.12 and
[uv](https://docs.astral.sh/uv/).

```bash
cd apiome-cli
uv sync
uv run apiome --version
```

Convenience runner (ensures the venv):

```bash
./run.sh doctor
./run.sh projects list
./run.sh                 # interactive prompt (TTY) or one-command-per-line (piped)
```

## Sign in

Point the CLI at your server, then sign in through your browser — it saves a 14-day API key and the
workspace you choose. See [Sign in the CLI](./sign-in-the-cli.mdx):

```bash
apiome config set base-url https://api.apiome.example   # skip for a local server
apiome login
```

`apiome logout` revokes the key. For a key that does not expire (CI), create one on the API Keys page
and set `APIOME_API_KEY`, as below.

## Configure

Resolution order is **flags > env vars > `--env-file` > config file > defaults**. No `.env` file is read unless you
name it with `--env-file`.

A saved key is sent only to the server it was issued for: if the base URL points elsewhere the CLI
stops, unless you pass `--yes`. Plain `http://` to a non-loopback host needs `--insecure-http`.

| Setting | Env var | Default |
|---|---|---|
| REST base URL | `APIOME_BASE_URL` | `http://localhost:8000` |
| Tenant (slug or UUID) | `APIOME_TENANT_ID` | — |
| API key (`X-API-Key`) | `APIOME_API_KEY` | — |
| UI session token | `APIOME_SESSION_TOKEN` | — |

Persist defaults to `~/.config/apiome/config.toml` via the CLI:

```bash
apiome config set base-url http://localhost:8000
apiome config set tenant   acme-corp
apiome config set api-key  obj_your_key_here
apiome config show          # secrets masked
```

Get a permanent API key from the UI: **Dashboard → API keys** (`/ade/dashboard/api-keys`), or let
`apiome login` save a 14-day one.

## First commands

```bash
apiome doctor                      # connectivity check (no auth)
apiome health                      # REST health JSON
apiome formats                     # every supported format, direction and version coverage
apiome login                       # sign in through the browser (saves tenant + API key)
apiome projects list               # needs tenant + API key
apiome projects update payments-api --domain finance --dry-run   # preview a change
apiome projects export payments-api -o payments-api.json        # whole-project backup
apiome import openapi ./spec.yaml  # import (waits for the job)
apiome lint --project <p> --version <v> --min-grade B
apiome spec export --project <p> --version <v> -o spec.json
```

## What formats does this deployment support?

`apiome formats` prints the **format matrix** (`GET /v1/formats/matrix`): one row per format this
deployment reads or writes, with the direction, whether an import becomes a publishable Project or
a catalog item, the accepted input kinds, the declared version coverage, the file extensions, and
whether the format's toolchain is actually installed here.

```bash
apiome formats                          # every format, as a table
apiome formats --direction import       # only what Apiome can read (round-trips included)
apiome formats --direction both         # only the formats that round-trip
apiome formats --paradigm event         # one paradigm: rest, rpc, event, graph, data_schema, agent
apiome formats --json                   # the endpoint's response, verbatim, for scripting
```

The `Runtime` column separates two facts a bare "unsupported" would collapse: a format Apiome does
not support, and a format **this deployment** is missing a binary for. Only the first is about the
product. [Supported formats](../bring-in/supported-formats.md) is rendered from the same response, so the
docs, the API and this command cannot disagree.

## Cross-format export & projection evidence

`export` emits a version to another format (AsyncAPI, GraphQL SDL, Proto3, Avro, …) and
predicts its fidelity first. Before trusting a lossy export, page the **machine-readable
projection evidence** — one row per source construct with its status, cause category,
and reviewed explanation, tied to a stable snapshot hash:

```bash
apiome export targets  --project <p> --version <v>              # emitters + fidelity tier
apiome export evidence --project <p> --version <v> --target avro
apiome --json export evidence --project <p> --target avro       # summary + rows + next_cursor
apiome export avro --project <p> --version <v> --output User.avsc   # the export itself
```

**Non-zero exits are deliberate CI gates:** a `lossy`/`types-only` export exits `1`
unless you pass `--force` (or confirm at a TTY), and an export job submitted with an
acknowledged snapshot that no longer matches the current preview fails with a
`STALE_PREVIEW` error (exit `1`) telling you to re-preview and re-acknowledge. See
[Understand export fidelity](../ship/export-fidelity.md) for how to read the evidence.

## Every command

The [CLI reference](./cli/index.mdx) is generated from the command tree itself: a page per
top-level command with every subcommand's usage, arguments and options, plus the
[exit codes](./cli/exit-codes.md) a script can branch on. Run `apiome help` or
`apiome <group> --help` for the same text in the terminal.

## Related

- [Import a specification](../bring-in/import-a-spec.md), [Lint and check quality](../build/lint-and-quality.md),
  [Export a spec](../ship/export-a-spec.md) — the spine, from the CLI
- [CI contract gate on GitHub](./ci/ci-diff-gate.md) — GitHub Action wrapping `apiome diff` for PR gates
- [REST API reference](./rest/index.mdx) — the routes behind these commands
