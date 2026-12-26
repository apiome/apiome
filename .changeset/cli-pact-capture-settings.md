---
"@apiome/cli": minor
---

`apiome pact capture-settings show|set` reads and changes which addresses may record tagged mock calls without an API key (`--allow <CIDR>`, `--no-allowed`) and how long captured calls are kept (`--retention-days`). The mock no longer records a call for its `X-Mock-Capture` header alone: `apiome pact record` says so when nothing was recorded, and `--capture-url` needs no key.
