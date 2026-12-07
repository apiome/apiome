---
"@apiome/cli": patch
---

`contract check|test|trace --spec FILE` (and `--arazzo FILE`) now sends only the files the spec reaches through relative `$ref` values, not every JSON / YAML file under its folder. It prints the file list on stderr, refuses a `$ref` that leaves the spec's folder, and refuses a closure over 200 files or 10 MB ("pass a folder or archive").
