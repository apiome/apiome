---
"@apiome/cli": patch
---

`apiome projects export` exports the whole project again. A project with more versions, classes, properties, paths or tags than one server page was cut short without a word; every page is now read, and the document records its `counts` so a partial file can be detected. The same fix makes `classes`, `tags`, `versions`, `teams list`, `mcp list`, `mcp source list`, `api-sources list`, `registry subjects` / `versions`, `export presets` / `profiles` / `auto list` and `pact record` read past the first page.
