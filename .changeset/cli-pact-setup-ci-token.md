---
"@apiome/cli": patch
---

`apiome pact setup --write-secrets` no longer writes the key the command runs with into every linked repository. It now needs `--ci-token <key>`, the key your pipelines will use, refuses the running key and the one saved in the config file, lists the repositories and asks first (`--yes` skips the question). Scripts that use `--write-secrets` must add `--ci-token` and `--yes`.
