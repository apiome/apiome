---
"@apiome/cli": patch
---

`apiome export` no longer writes an error body as the artifact: a failed download (404, 410, 403, 500) prints the error and exits non-zero.
