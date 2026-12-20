---
"@apiome/cli": patch
---

`apiome import auto -` imports an OpenAPI or Swagger document piped on stdin: it read stdin once to detect the format and again to import, so the second read was empty and the command exited 2 with a parse error. A URL is now fetched once, so the document imported is the one detected, and a file is read once.
