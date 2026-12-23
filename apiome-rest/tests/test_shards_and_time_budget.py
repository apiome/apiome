"""The CI helpers of the REST suite — REL-2 (#8082).

* :mod:`shards` splits the suite: every test on exactly one shard, a module never split, shards
  close in size, the same split everywhere, and a malformed ``APIOME_TEST_SHARD`` refused loudly.
* :mod:`time_budget` scales a timing test's budget on a shared runner, never below the budget the
  test wrote.
"""

from __future__ import annotations

from typing import List

import pytest

from tests.shards import assign_modules, module_of, parse_shard, select_shard
from tests.time_budget import SCALE_ENV, budget, time_scale


def _suite() -> List[str]:
    """Node ids of a made-up suite: modules of 1 to 40 tests."""
    return [f"tests/test_m{m:02d}.py::test_{t}" for m in range(1, 31) for t in range((m * 7) % 40 + 1)]


# --------------------------------------------------------------------------- parse_shard


@pytest.mark.parametrize("value", [None, "", "   "])
def test_no_shard_means_the_whole_suite(value) -> None:
    assert parse_shard(value) is None


def test_a_shard_reads_index_and_count() -> None:
    assert parse_shard("3/8") == (3, 8)
    assert parse_shard(" 1 / 1 ") == (1, 1)


@pytest.mark.parametrize("value", ["0/8", "9/8", "2", "a/b", "2/0", "-1/4"])
def test_a_malformed_shard_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="APIOME_TEST_SHARD"):
        parse_shard(value)


# --------------------------------------------------------------------------- the split


def test_module_of_strips_the_test_and_its_parameters() -> None:
    assert module_of("tests/test_x.py::TestA::test_b[1-2]") == "tests/test_x.py"


@pytest.mark.parametrize("count", [1, 2, 5, 8])
def test_every_test_runs_on_exactly_one_shard(count: int) -> None:
    nodeids = _suite()
    picks = [select_shard(nodeids, index, count) for index in range(1, count + 1)]
    for position in range(len(nodeids)):
        assert sum(pick[position] for pick in picks) == 1


def test_a_module_stays_on_one_shard() -> None:
    nodeids = _suite()
    assigned = assign_modules(nodeids, 6)
    for index in range(1, 7):
        kept = [n for n, keep in zip(nodeids, select_shard(nodeids, index, 6)) if keep]
        assert {assigned[module_of(n)] for n in kept} <= {index}


def test_shards_are_close_in_size() -> None:
    nodeids = _suite()
    sizes = [sum(select_shard(nodeids, index, 4)) for index in range(1, 5)]
    largest_module = 40
    assert max(sizes) - min(sizes) <= largest_module


def test_the_split_does_not_depend_on_collection_order() -> None:
    nodeids = _suite()
    assert assign_modules(nodeids, 5) == assign_modules(list(reversed(nodeids)), 5)


# --------------------------------------------------------------------------- time_budget


def test_an_unset_scale_keeps_the_written_budget(monkeypatch) -> None:
    monkeypatch.delenv(SCALE_ENV, raising=False)
    assert time_scale() == 1.0
    assert budget(1.5) == 1.5


def test_the_scale_multiplies_the_budget(monkeypatch) -> None:
    monkeypatch.setenv(SCALE_ENV, "3")
    assert budget(1.5) == pytest.approx(4.5)


@pytest.mark.parametrize("value", ["0.5", "0", "-2", "fast"])
def test_a_budget_is_never_made_stricter_or_unreadable(monkeypatch, value: str) -> None:
    monkeypatch.setenv(SCALE_ENV, value)
    assert time_scale() == 1.0
