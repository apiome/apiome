# Contributing to Apiome

## Reporting a bug

Anyone can file an issue. To get it fixed, follow these rules:

- **One bug per issue,** and search the open ones first.
- **Use the [bug form](https://github.com/apiome/apiome/issues/new?template=bug.yml).** It asks for the version, the
  browser or system, the steps, what you expected, and what happened.
- **Give steps that somebody else can follow.** For an import or a lint problem, include the smallest spec that shows it.
- **Paste errors as text,** word for word, not as a picture.
- **Add a screenshot if you can.** It is required only when words can't show the problem, such as a page that is laid out
  wrong.
- **Issues are public.** Never paste a secret, an API key, or a spec that isn't yours to share.

What happens next is the maintainer's decision, and there is no promised time:

| Answer | Meaning |
| --- | --- |
| Accepted | It is a bug, and it joins the others. The maintainer decides when |
| Not enough information | Closed. Add what is missing, and it is opened again |
| Won't fix | It is clear, and the answer is no. The reason is in the issue |

Asking again, or louder, doesn't change the answer. New facts can. An idea or a question needs no form: open a plain issue.

## Reporting a security problem

**Never describe it in an issue.** If the repository's **Security** tab offers **Report a vulnerability**, use that. If it
doesn't, open an issue that says only that you have found a security problem, with no details, and you will be given a
private way to send them.

## Pull requests

- Ask in an issue before you write a big one. The work is planned in [docs/OOE.md](docs/OOE.md).
- One change per pull request, with its tests and its documentation. [AGENTS.md](AGENTS.md) has the rules, and
  [apiome-docs/README.md](apiome-docs/README.md) says how to run the documentation site.
- For an example in the import corpus (`apiome-ui/examples/`), read the
  [corpus contributor guide](docs/CORPUS_CONTRIBUTOR_GUIDE.md) first.

Apiome is under the [Apache 2.0 license](LICENSE), and so is what you contribute.
