---
"@apiome/cli": patch
---

`apiome import openapi`, `swagger`, `arazzo`, `json-schema`, `json-schema-type` and `auto` read a document as UTF-8 and remove a leading byte-order mark, so a `.json` file saved with one now imports. Stdin is no longer decoded with the console's code page, so piping a document on Windows no longer garbles non-ASCII text.
