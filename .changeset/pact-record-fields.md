---
"@apiome/cli": minor
---

`apiome pact record --fields read` generates a pact that expects only the response fields the tests reported reading — wrap `fetch` with the SDK's `fieldUsage` hook (`recordFieldUsage({ mockUrl: process.env.APIOME_MOCK_URL, capture: process.env.APIOME_MOCK_CAPTURE })`) or load the mock's browser recorder. Without a field-usage report the generation is refused with the reason; `--fields all` (the default) keeps every field. The report says when a pact holds only the fields read. GraphQL, gRPC and event-channel calls recorded by the mock now become GraphQL-over-HTTP, protobuf-plugin and message interactions of the same pact.
