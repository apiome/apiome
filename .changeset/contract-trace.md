---
"@apiome/cli": minor
---

`apiome contract trace FILE --project P --version V --workflow ID` (or `--catalog`) checks a recorded Arazzo workflow run — a trace file or a HAR (`--from trace|har`, `--inputs`, `--har-filter`) — and prints a step table (step, operation, criteria, data flow, verdict). It takes the profile, mode, ignore and format options of `contract check`, exits `9` when a step fails and `8` for unchecked steps with `--fail-on-unchecked`, and its JUnit has one test per step.
