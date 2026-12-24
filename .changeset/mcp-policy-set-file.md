---
"@apiome/cli": patch
---

`apiome mcp policy set --file` no longer fails open: keys the file leaves out keep their current value, a Before/After summary is shown, and the write needs confirmation or `--yes`.
