---
"@apiome/cli": patch
---

`apiome export` keeps only the last part of a server-sent file name and builds the download address itself, so a response cannot write outside `--out` or send your API key to another host.
