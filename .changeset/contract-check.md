---
"@apiome/cli": minor
---

`apiome contract check [FILE…|-] --project P --version V` (or `--catalog`) checks recorded exchanges — exchange JSON, HAR captures, raw HTTP messages, curl commands, or a body on its own with `--request-body` / `--response-body --status` — against a version through `POST /v1/tenants/{tenant}/contracts/check`, and stores nothing. It prints one block per exchange with findings as *expected … but got … at …*, the report verbatim with `--json`, or the server's JUnit, Markdown or SARIF rendering with `--format junit|md|sarif [--out FILE]`. New exit codes: `9` (`EXIT_CONTRACT_FAILED`) when an exchange fails its contract, and `8` (`EXIT_CONTRACT_UNCHECKED`) when one is unchecked and `--fail-on-unchecked` is set.
