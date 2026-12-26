---
"@apiome/cli": patch
---

`apiome import openapi`, `swagger` and `auto` no longer lose operations or parameters through path-key rewrites. A path key with a query string keeps its literal pairs (`/items?format=json&id={id}`), keys that differ only in a literal value stay separate operations, and `/users/{id}` and `/users/{userId}` are no longer merged, so every `$ref` parameter is kept.
