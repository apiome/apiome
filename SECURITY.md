# Security policy

## Reporting a security problem

**Never describe it in a public issue.** Report it privately:

1. Open the repository's [**Security** tab](https://github.com/apiome/apiome/security).
2. Choose **Report a vulnerability**.
3. Describe the problem, the version, and the steps to reproduce it. Say whether you saw it on apiome.app or on a copy that you
   host yourself.

Test with your own account and your own data only. If you come across somebody else's data, stop, and say so in the report.

## What we promise

- **A security problem goes first,** ahead of new features and ordinary bugs.
- **You get an answer from a person within one day,** weekends included, because Apiome holds other people's data.
- **If somebody's data can be seen by others, the service is closed first** and fixed second.
- **You are told what was decided, and why:** accepted, not enough information, or not a security problem.
- **You are told when the fix is out,** and you are credited unless you ask not to be.

There is no promised date for a fix, because that depends on the problem. If it takes long, ask, and you will be told
where it stands. Please keep the details private until the fix is out.

## Known advisories in dependencies

Every critical or high advisory in a production dependency is either fixed by an upgrade or listed, with the reason
Apiome cannot be reached through it and an expiry date, in
[.github/dependency-allowlist.toml](.github/dependency-allowlist.toml). A check on pull requests and every night
enforces it; see [docs/security/DEPENDENCY_ADVISORIES.md](docs/security/DEPENDENCY_ADVISORIES.md).

## Which versions are fixed

The service that we host, and the latest release. If you host Apiome yourself, upgrade to the latest release to get a fix.
