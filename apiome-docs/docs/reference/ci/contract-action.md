---
title: "contract-action (GitHub Action)"
description: "Inputs, outputs and behaviour of the apiome/contract-action contract test step."
sidebar_position: 6
tags: [ci, reference]
generated: apiome-docs/scripts/sync-action-pages.mjs from contract-action/README.md
---

> This page is `contract-action/README.md`, copied by `yarn workspace apiome-docs sync:action-pages` — edit the README, not this page.

GitHub Action that runs your repository's contract files against your Apiome workspace on every
pull request (SCT-5.5 / #7400), with [`apiome contract test`](../../ship/contracts/contracts-cli.mdx#run-a-suite-of-contracts):

- **Runs the suite**: every contract file under `contracts/` (or the `path` you give), or saved
  contracts on the server (`contracts`, or every saved contract of a `project`)
- **Fails the step** when a contract fails, with the CLI's exit code
- **Uploads the JUnit file** as a workflow artifact, pass or fail: one test per case
- **Writes the job summary** and keeps **one sticky PR comment**. Both list the failing cases by
  file, case and finding

The runner needs `bash`, `curl` and `jq`; GitHub-hosted runners have all three. Wrong or missing
inputs are refused with the reason before anything is sent.

## Usage

Keep the contract files beside the code that relies on them:

```text
web-app/
  src/…
  contracts/
    checkout.contract.yaml
    pets.contract.yaml
    cases/
      create-pet.http
```

```yaml
name: contracts
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read
  pull-requests: write
jobs:
  contracts:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: apiome/apiome/contract-action@main
        with:
          path: contracts
          api-key: ${{ secrets.APIOME_CONTRACTS_KEY }}
          tenant: acme
```

`APIOME_CONTRACTS_KEY` is an Apiome API key with the **CI: contract tests** preset: it can check
payloads and run saved contracts, and nothing else. When the job already sets `APIOME_API_KEY` and
`APIOME_TENANT_ID` in `env:`, leave `api-key` and `tenant` out.

### Check the pull request's draft

```yaml
      - uses: apiome/apiome/contract-action@main
        with:
          version: 2.1.0-draft          # instead of each contract's versionPolicy
          profile: strict               # instead of each contract's profile
          fail-on-unchecked: "true"
          api-key: ${{ secrets.APIOME_CONTRACTS_KEY }}
          tenant: acme
```

### Check fixtures and payloads against a schema

A contract file also holds **schema cases**: payloads with no request or response around them, checked
against a schema of the spec. The step needs no other input and no other key:

```yaml
# contracts/fixtures.contract.yaml
format: apiome.contract/v1
name: Fixtures
project: shop
cases:
  - name: The order fixture
    kind: schema
    schema: Order
    file: fixtures/order.json      # beside the contract file
  - name: An order without an id
    kind: schema
    schema: Order
    expect: invalid
    body:
      json: {total: 12.5}
```

The workflow of this action runs such a file: `tests/stack/passing/pet-payloads.contract.yaml`.

### Keep the result in Apiome

`record: "true"` also stores a run (trigger **cli**) of each file's saved contract (same project,
same name) with the commit and a link to the workflow run. `contracts: pets` or
`project: petstore` runs saved contracts on the server instead of files; those runs are always
stored.

Full guide: [Contracts in CI](../../ship/contracts/contracts-ci.mdx). It also has
the GitLab CI, Bitbucket Pipelines, Jenkins and Azure Pipelines [recipes](../../ship/contracts/contracts-ci.mdx)
([bitbucket-pipelines.yml](../../ship/contracts/contracts-ci.mdx), [Jenkinsfile](../../ship/contracts/contracts-ci.mdx),
[azure-pipelines.yml](../../ship/contracts/contracts-ci.mdx)), which run the same command in the
`ghcr.io/apiome/diff-action` image.

## Inputs

| Input | Default | Description |
|-------|---------|-------------|
| `path` | `contracts` | Contract files (`*.contract.yaml`, `.yml` or `.json`) or folders of them, one per line, relative to the repository. A path that does not exist is refused |
| `contracts` | — | Saved contracts to run on the server instead of files, by handle, one per line |
| `project` | — | Run every saved contract of this project on the server instead of files |
| `version` | each contract's policy | Check this version instead: a label (drafts included), a revision id, `latest` or `latest-published` |
| `profile` | each contract's own | `strict`, `balanced` or `lenient` |
| `fail-on-unchecked` | `false` | `true` fails the step (exit `8`) when a case could not be checked and none failed |
| `record` | `false` | `true` also stores a run of each file's saved contract. Files only |
| `api-key` | `APIOME_API_KEY` | API key with the **CI: contract tests** preset. Passed to the CLI in the environment, never on its command line |
| `tenant` | `APIOME_TENANT_ID` | Your workspace's slug or id |
| `base-url` | `APIOME_BASE_URL`, else `https://api.apiome.dev` | Apiome REST base URL (http or https) |
| `junit` | `apiome-contract-tests.xml` | Where to write the JUnit file, relative to the workspace |
| `upload-junit` | `true` | Upload the JUnit file as a workflow artifact, pass or fail |
| `artifact-name` | `contract-tests` | The artifact's name. Give each step its own when a job runs the action more than once |
| `comment` | `true` | `false` skips the sticky PR comment |
| `comment-id` | — | Tells comments apart when one pull request runs several suites (a monorepo) |
| `github-token` | `${{ github.token }}` | Token for the sticky comment (needs `pull-requests: write`) |
| `install` | `true` | Install the Apiome CLI unless `apiome` is already on `PATH`; `false` when an earlier step installs it |
| `cli-version` | `main` | Git tag, branch or commit of the CLI to install. Pin a tag in real pipelines |

## Outputs

| Output | Description |
|--------|-------------|
| `exit-code` | `0` passed, `9` a case failed, `8` a case was unchecked (with `fail-on-unchecked`), `1` a contract could not run, `2` a usage, input or credential problem |
| `verdict` | `passed`, `failed`, `unchecked` or `error` |
| `report-path` | `apiome-contract-test.md` in the workspace: the command's Markdown output |
| `comment-path` | `apiome-contract-comment.md` in the workspace: the job summary and PR comment text |
| `junit-path` | The JUnit file; empty when the command stopped before writing it |

## What it does

1. **Installs the CLI** with the installer from `https://get.apiome.dev` for the runner user
   (`~/.local/bin`, no sudo), unless `apiome` is already on `PATH`.
2. **Runs `apiome contract test`** in the workspace with `--junit` and `--format md`, and prints
   the Markdown in the log. A stored run (`record`, `contracts`, `project`) names the pull request's
   head commit and links the workflow run.
3. **Writes the job summary**: the verdict, a table of contracts, the **Failures** list (file ›
   case › finding), what was checked (commit, version, profile), what a non-zero exit means, and any
   messages the command printed.
4. **Upserts one sticky PR comment** with the same text. The comment is found again by a hidden
   marker (plus `comment-id`), so a pull request keeps one comment however many times it is pushed.
   A comment that cannot be posted is a warning; it never changes the step's result. Outside a pull
   request no comment is posted.
5. **Uploads the JUnit file**, pass or fail.

The step exits with the command's code, so a failing contract fails the job.

## What it refuses

Each refusal is an error annotation with the reason, exits `2`, and sends nothing:

| Refused | Why |
|---------|-----|
| A `path` that does not exist (the default `contracts` included) | Usually the checkout is missing, or the contracts live elsewhere |
| `path` with `contracts` or `project`, or `contracts` with `project` | One suite per step: files, saved contracts by handle, or a whole project |
| `record` with `contracts` or `project` | A saved contract's run is stored already |
| A `profile` other than `strict`, `balanced` or `lenient` | No guessing what was meant |
| `fail-on-unchecked`, `record` or `comment` with a value other than `true` / `false` | No guessing what was meant |
| No API key or workspace, or a `base-url` that is not http(s) | The step cannot reach your workspace |

## Tests

```bash
bash contract-action/tests/run.sh                              # every test
bash contract-action/tests/test_ci_recipes.sh --recipe gitlab  # or bitbucket, jenkins, azure
```

`test_ci_recipes.sh` runs the job of each GitLab, Bitbucket, Jenkins and Azure recipe against a
stub CLI and checks that the guide embeds each recipe byte for byte. The `contract-action`
workflow also runs the action itself against a fresh Apiome stack: a passing suite passes, and a
failing contract fails the step with the failing case in the comment text.
