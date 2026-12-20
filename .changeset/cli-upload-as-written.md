---
"@apiome/cli": minor
---

`apiome import openapi`, `swagger` and `auto` upload the document as written. The CLI no longer rewrites it before upload: examples, defaults, enum members, `x-*` extensions and path keys reach the server unchanged, and YAML is parsed without being edited first. The server normalises the document, the same way for every import path, and the CLI prints the warnings it reports (also under `warnings` with `--json`). A document that fails the OpenAPI schema is uploaded with a `local_validation_failed` warning instead of being refused; a document without a supported version field, with a dangling internal `$ref`, or without a usable `info` still exits 2.
