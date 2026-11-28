---
"@apiome/cli": minor
---

`apiome pact record --publish` hands the recorded pact to the mock's standing recording policy (`POST …/pact-broker/pacts/record`) with the command's result, instead of publishing it directly. The policy, set per mock and consumer in the app, publishes only when the tests pass (default) or always, and, when the pact no longer expects something the last one did, publishes it and tells the owners (default) or holds it for review. The report prints the policy's reason and, for a held pact, where to review it; a held or skipped pact does not fail the run.
