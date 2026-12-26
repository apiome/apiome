---
"@apiome/cli": patch
---

`apiome pact migrate --from https://user:password@broker` no longer keeps the source broker's credentials. They sign in to the source (unless `--username` or `--token` is given) and are left out of the batches sent to Apiome, the state file, the report and the messages. A state file written earlier with credentials has them removed on the next run, which resumes as before.
