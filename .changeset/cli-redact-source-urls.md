---
"@apiome/cli": minor
---

Secrets in source URLs are no longer printed or forwarded. `apiome import` shows a URL as its scheme, host and at most first path segment, so a password, a query token or an API key in the path stays out of messages and CI logs, and out of the pre-flight request. `import openrpc --discover` no longer sends the endpoint URL to Apiome. `import avro --registry` takes `--header` and `APIOME_REGISTRY_AUTHORIZATION`, and a URL fetch reads at most 64 MiB.
