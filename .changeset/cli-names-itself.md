---
"@apiome/cli": patch
---

The CLI names itself to the server: `User-Agent: apiome-cli/<version>`, with ` (ci)` after it where `CI` is `true` or `1`. Operators see how many requests come from the command line and from CI jobs. Nothing about the user, the workspace or the machine is in it.
