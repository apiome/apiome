---
"@apiome/cli": minor
---

`apiome contract test --profile strict|balanced|lenient` checks every contract with that strictness instead of each contract's own profile, as `--version` does for the version: contract files are checked with it, and `--record` and `--contract` / `--all` runs send it as the run's profile. With `--record`, a saved contract whose profile differs from the file's is no longer reported as drifted, since the run uses `--profile`. The new `contract-action/` GitHub Action (SCT-5.5) passes its `profile` input through.
