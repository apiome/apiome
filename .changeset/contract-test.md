---
"@apiome/cli": minor
---

`apiome contract test [PATH…]` runs a suite of contracts as one: every `apiome.contract/v1` file (folders searched recursively, `$file` cases read locally) is checked against the version its policy names — or `--version` — through `POST …/contracts/check` and `…/check-trace`, storing nothing; `--contract SLUG…` / `--all --project P` instead start stored runs of saved contracts (trigger `cli`) and wait for them. `--tag` and `--case` choose cases; `--junit FILE` writes a JUnit file whose test names are stable across runs; `--json` and `--format md` print the results for scripts and pull-request comments; `--record` also stores a `cli` run of each file's saved contract with the commit and build URL. Exit codes as `apiome contract check`.
