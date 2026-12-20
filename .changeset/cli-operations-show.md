---
"@apiome/cli": patch
---

`apiome operations show` works again and shows the operation you asked for. It called REST routes that do not exist, so it failed for any path with a request body or a response, could not find an operation by its `operationId`, and listed the parameters, body and responses of the whole path. It now prints only those linked to the operation, and `--method` / `--tag` narrow the lookup. In `--json`, `request_body` and each entry of `responses` are the API's own objects, with their `content_types`.
