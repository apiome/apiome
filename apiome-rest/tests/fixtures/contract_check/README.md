# Contract check conformance corpus (SCT-2.7, #7384)

The edge cases of the **Contracts** check engine (`app/contract_check_*.py`), pinned so a fix to
parameter styles or `oneOf` reporting cannot quietly change a verdict users depend on.

| Path | What it holds |
| --- | --- |
| `oas30/`, `oas31/`, `swagger20/` | One fixture per feature and dialect: a small spec and its cases. |
| `golden/<dialect>/<feature>.json` | The report entry of every case: verdict, findings (code, severity, both pointers, message, expected / actual), unchecked parts. |
| `crosscheck-allowlist.json` | Every case side on which the engine and an independent validator disagree, each with the reason. |

The harness is `tests/contract_check_corpus.py` and the tests are
`tests/test_contract_check_corpus.py`.

## Features

Every dialect has a fixture for each of these (the list is `FEATURES` in the harness; a test fails
when a dialect misses one):

`styles` · `composition` (`allOf` / `oneOf` / `anyOf`) · `discriminator` · `nullable` · `formats` ·
`additional-properties` · `recursive-ref` · `content-negotiation` · `security` · `parameters` ·
`bodies` · `responses`

The last three hold the rules none of the first nine reach: parameter locations, body handling and
responses. A fixture covers what its dialect can say: Swagger 2.0 has no `oneOf`, cookies,
`deepObject`, `writeOnly`, `encoding` or status ranges, so its fixtures leave those out, and the
description of each fixture says what it pins.

What the corpus pins that may surprise you:

- **`format` is an annotation, not an assertion.** A malformed `uuid` or `date-time` of the right
  type passes; the wrong type fails.
- **`oneOf` decides validity; a discriminator only chooses which branch's errors are reported.** A
  body that fits exactly one branch passes, whatever its discriminator value says.
- **OpenAPI 3.1 reads `readOnly` and `writeOnly` as 3.0 does,** and `nullable: true` is not a 3.1
  keyword (it admits nothing).

## A fixture

```json
{
  "description": "What the fixture pins, in one or two sentences.",
  "mode": "provider",
  "spec": { "openapi": "3.0.3", "...": "..." },
  "cases": [
    { "name": "unique within the fixture", "verdict": "passed", "exchange": { "request": {}, "response": {} } }
  ]
}
```

- `verdict` is what the case must come out as: `passed` or `failed` (a warning alone passes).
  Every fixture has at least one of each.
- `exchange` is an exchange of the `apiome.contract.exchange/v1` format, without its `name` (the
  case name is used). Use a full `url` on `https://api.example.com`.
- `mode` is optional: `provider` (the default) or `consumer`.
- Every case runs through the whole engine (`check_exchanges`) at the `balanced` profile, with no
  ignore rules, on a fixed day.

## Adding or changing a case

1. Edit or add the fixture; keep it about one feature.
2. Regenerate the goldens and review the diff:

   ```bash
   cd apiome-rest
   uv run pytest tests/test_contract_check_corpus.py --update-golden
   ```

3. A new rule code in `RULES` fails `test_every_rule_code_is_produced_by_a_fixture` until a case
   reports it.

## The cross-check lane

Where [openapi-core](https://pypi.org/project/openapi-core/) is installed, the same exchanges go
through it as well (Swagger 2.0 specs as the engine's OpenAPI 3.0 rewrite). Each request and
response side the engine resolved and fully checked is compared: did both find it invalid?
Disagreements are **reported, never failed**: the lane warns about any that
`crosscheck-allowlist.json` does not list (or lists the other way round) and about entries that no
longer disagree. The `contract-check-corpus` workflow runs it on every change to the engine and
publishes the report in the job summary.

Run it locally without changing `uv.lock`:

```bash
cd apiome-rest
uv run --with openapi-core==0.23.1 pytest tests/test_contract_check_corpus.py
```

Verdicts move with the validator's dependencies as well, so use that command (it resolves the
versions the allowlist records in its `validator` field) rather than a hand-installed openapi-core.
After a change, rewrite the allowlist with `--update-golden` (add `--with openapi-core==0.23.1` as
above). Entries that still disagree the same way keep their reason; new ones are written with
the reason `untriaged`, which `test_allowlist_entries_are_triaged_and_point_at_cases` refuses
until you replace it. Each reason says which side is right and why: a documented engine
behaviour (with its page) or a limit of the validator.

## Performance fixture

`perf_spec()` and `perf_exchanges()` generate 2,000 operations and 5,000 exchanges (the most one
check takes) instead of committing them. `test_corpus_and_performance_fixture_run_within_budget`
runs the whole corpus plus that batch and fails above 60 seconds; locally it takes a few seconds.
