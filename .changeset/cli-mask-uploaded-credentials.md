---
"@apiome/cli": minor
---

Recorded credentials no longer leave your machine by default. `apiome usage upload --sample-bodies` masks `Authorization`, `Cookie`, `Set-Cookie`, `X-API-Key` and the other credential header values in every sample before it is sent, and drops a query piece with no `=` (`/reset?<token>`) instead of sending it as a parameter name. `apiome contract check` masks the same headers in HAR, curl, raw HTTP and exchange JSON inputs (the `Authorization` scheme word and cookie names are kept, so security checks still pass); pass `--keep-credentials` to send them as recorded. Both commands' `--help` now say what is uploaded.
